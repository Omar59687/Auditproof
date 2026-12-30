"""AuditProof M3 Query Orchestrator.

Coordinates retrieval (via an injected ``RetrieverFn`` or ``AuditStore.search_bm25``),
iterative footnote hops, LLM structured generation, AST-sandboxed math execution,
Two-Stage Verification (deterministic + entailment), Hard Abstention, and SQLite
compliance audit logging.

Schema matches ``docs/API_CONTRACT.md`` ``/api/v1/query`` exactly.
"""

from __future__ import annotations

import ast
from datetime import datetime, timezone
import json
import re
import time
from typing import Any, Literal, Protocol
from uuid import uuid4

from pydantic import BaseModel, Field

from auditproof.engine.math_sandbox import (
    MathStep,
    SandboxEvalError,
    SandboxSecurityError,
    evaluate_math,
)
from auditproof.ingest.normalizer import parse_financial_number
from auditproof.llm_client import complete_with_options
from auditproof.retrieval.hybrid import HybridRetriever
from auditproof.retrieval.router import (
    QueryRoute,
    classify_query,
    expand_arabic_financial_terms,
)
from auditproof.storage.db import AuditStore
from auditproof.verifier.deterministic import (
    Citation,
    ConfidenceTag,
    EvidenceChunk,
    SourceType,
    Verdict,
    VerificationCheck,
    VerifiedMathResult,
    _normalize_text,
    _quote_matches_chunk,
    is_raw_dict_answer,
    verify_stage1,
)
from auditproof.verifier.entailment import parse_llm_json, verify_stage2_entailment

ABSTENTION_ANSWER = "Insufficient verified evidence to answer this question reliably."

_VALID_SOURCE_TYPES = frozenset({"text", "table", "ocr", "chart_vlm"})
_VALID_CONFIDENCE_TAGS = frozenset({"EXTRACTED", "INFERRED", "AMBIGUOUS"})

_NOTE_REF_RE = re.compile(r"\bNote\s+(\d+)\b", re.IGNORECASE)
_REFERENCE_PREFIX_RE = re.compile(r"(?:\bsee|\bin|\bper|\bto|\bof|\bunder)\s+$", re.IGNORECASE)

_DIAGRAM_REQUEST_RE = re.compile(
    r"\b(?:mermaid|diagram|flow[\s-]*chart|mind\s*map|visual\s+overview|structure\s+chart|tree\s+diagram)\b",
    re.IGNORECASE,
)

_MAX_EVIDENCE_CHARS = 14000
_MIN_REMAINING_CHUNK_CHARS = 400
_MAX_SINGLE_CHUNK_CHARS = 4000
_MAX_CITATION_QUOTE_CHARS = 300
_REPAIRABLE_STAGE1_CHECKS = frozenset(
    {"citation_existence", "evidence_coverage", "numeric_grounding"}
)

_MD_SEPARATOR_ROW_RE = re.compile(r"^[\s|:\-]+$")
_CURRENCY_SYMBOL_ONLY_RE = re.compile(r"^\s*[$€£¥]\s*$")
_NUMERIC_VALUE_TOKEN = (
    r"(?:[$€£¥]\s*\(\s*\d[\d,]*(?:\.\d+)?\s*%?\s*\)"
    r"|\(\s*[$€£¥]?\s*\d[\d,]*(?:\.\d+)?\s*%?\s*\)"
    r"|[+-]?[$€£¥]?\s*\d[\d,]*(?:\.\d+)?%?"
    r"|[$€£¥]"
    r"|[—–\-])"
)
_NUMERIC_ONLY_LINE_RE = re.compile(
    rf"^\s*{_NUMERIC_VALUE_TOKEN}(?:\s+{_NUMERIC_VALUE_TOKEN})*\s*$"
)
_INLINE_LINE_MARKER_RE = re.compile(r"\[(L\d+(?:\s*,\s*L\d+)*)\]", re.IGNORECASE)
_INLINE_LINE_RANGE_RE = re.compile(r"\[(L\d+)\s*[-–—]\s*(L\d+)\]", re.IGNORECASE)

_ORCHESTRATOR_SYSTEM_PROMPT = (
    "You are AuditProof. Use only the supplied evidence and answer the exact metric, company, "
    "geography, and fiscal year asked. Write complete English prose with metric names, years, "
    "and units in the answer string. A JSON object, Python dict, or list is invalid there.\n"
    "Cite key supporting evidence lines using matching [L#] markers in the answer and "
    'list the corresponding IDs in `"line_ids": ["L1"]`. Legacy `citations` must name the exact '
    "chunk_id and quote 5 to 25 words verbatim from that chunk, with matching `[cit_N]` markers. "
    "Cite exact data rows for numeric claims and math operands. Treat chart_vlm as "
    "INFERRED or AMBIGUOUS and require corroborating table or text evidence for audited figures.\n"
    "Never do mental math. Put every derived figure (including EBITDA, ratios, and percentages) "
    "in `math_calls` and reference its verified result as `{{math_1}}` in the answer. "
    "Use the matching placeholder in prose for each result, such as `{{math_1}}`, `{{math_2}}`, "
    "and `{{math_3}}`. Never type a calculated value like 77.9% or repeat an operand in place "
    "of its result placeholder. The sandbox supplies each result and its unit. "
    "NEVER write intermediate calculated numbers in prose unless they are produced by "
    "their own math_calls entry. Use one simple arithmetic expression per math_calls step. "
    "NEVER combine two expressions with 'and' or commas. Use Python arithmetic with numbers, "
    "snake_case variables, and helpers abs, round, min, max, sum, yoy_growth, margin, ratio, or cagr. "
    "Do not use strings, lists of text, or set(). Leave math_calls as an empty list [] when no "
    "calculation is needed and omit math placeholders.\n"
    "`ratio(a, b)` returns the decimal `a / b`. For percentage share or percent of total, use "
    '`(part / total) * 100` or `margin(part, total)` with `unit: "%"`. Use `{{math_1}}` in prose.\n'
    "Check the `unit_scale` of each operand. Use math_calls to reconcile different scales or "
    "convert to a requested different unit scale. Keep same-scale figures in their native printed "
    "units. NEVER convert to scientific notation or expand printed scale words into powers of ten.\n"
    "When checking a threshold, evaluate all segments or categories. Never abstain just because a "
    "derived financial ratio is not printed as a labeled row. When the components are available, "
    "always compute it via math_calls and cite the component [L#] rows. If the reporting structure "
    "makes the metric inapplicable, explain that with citations. If evidence confirms a negative "
    "or not material conclusion, answer No with citations and do NOT abstain.\n"
    "If evidence is missing, conflicting, or insufficient for verification, return only "
    '`{"abstain": true, "reason": "Explain what evidence was checked and why it was insufficient"}`.\n'
    "Otherwise return only valid JSON in this shape:\n"
    '{"answer": "Evidence-based answer with [L1] and {{math_1}}.", "line_ids": ["L1"], '
    '"math_calls": [{"step_id": "math_1", "description": "...", '
    '"expression": "...", "inputs": {}, "unit": "..."}]}'
)

_FORMAT_SYSTEM_PROMPT = (
    "You are AuditProof. Write a concise factual answer grounded strictly in the provided "
    "evidence and exact Python-computed math results. Do not invent any new numbers."
)

_REWRITE_SYSTEM_PROMPT = (
    "You rewrite a follow-up question into a concise standalone question for document retrieval. "
    "Resolve pronouns and ellipsis using ONLY the topic/entity/period context from prior turns. "
    "NEVER include, repeat, or invent any numeric figures from prior assistant answers "
    "(placeholders like [figure] are redacted unverified values and must NOT appear in your output). "
    'Respond ONLY with valid JSON: {"standalone_question": "..."}.'
)

_EXPLICIT_YEAR_RE = re.compile(r"\b(?:FY\s*)?(199\d|20\d{2})\b", re.IGNORECASE)
_FISCAL_YEAR_RE = re.compile(r"\bFY\s*\d{2,4}\b", re.IGNORECASE)
_ENTITY_TOKEN_RE = re.compile(r"\b(?:[A-Z][a-z]\w*|[A-Z][A-Z0-9]{1,})\b")
_NON_ENTITY_WORDS = frozenset("""
    a also and are as can chart compare could describe diagram did does draw eps ebitda
    explain find flowchart fy gaap generate give great had has how in income irs is its list
    margin mermaid net now ocr ok okay operating pdf percent please prior revenue risk sales sec
    show summarize table tell the then this total us usd was were what when where which who why
    will with would year yoy
""".split())
_ENTITY_TOPIC_RE = re.compile(
    r"\b(?:(?:net|operating|gross)\s+(?:income|sales|profit|margin)|"
    r"revenue|sales|income|earnings|profit|margins?|growth|ratios?|eps|ebitda|debt|"
    r"assets|liabilities|cash\s+flows?|equity|expenses?|capex|dividends?|risks?|segments?|"
    r"litigation|products?|markets?|operations|strategy|polic(?:y|ies)|regions?|"
    r"headcount|emissions|governance|outlook)\b",
    re.IGNORECASE,
)
_FOLLOWUP_MARKER_RE = re.compile(
    r"^(?:(?:ok|okay|cool|great|nice|thanks|got\s+it|awesome|alright|hey|oh|hmm|wait|sure|well)[,!.\s]+)*"
    r"(?:(?:what|how)\s+about|and|now|also|then)\b"
    r"|\b(?:what|how|when|where|why|which)\s+"
    r"(?:is|are|was|were|did|do|does|has|have|had|will|would|could|can)\s+"
    r"(?:it|its|they|their|those|these|that|them)\b"
    r"|\b(?:show|explain|compare|plot|break|use|summarize|chart|draw|expand|list|put)\s+"
    r"(?:me\s+)?(?:it|its|that|those|these|them|their)\b"
    r"|\b(?:the\s+(?:same|former|latter)|those\s+figures|the\s+above)\b",
    re.IGNORECASE,
)
_OUTPUT_REQUEST_RE = re.compile(
    r"\b(?:draw|generate|create|make|build|show|use|provide|produce)\b.*"
    r"\b(?:mermaid|diagram|flow[\s-]*chart|mind[\s-]*map|chart|table)\b",
    re.IGNORECASE | re.DOTALL,
)
_REWRITE_DIAGRAM_PATTERNS = tuple(
    re.compile(rf"\b{term}\b", re.IGNORECASE)
    for term in (
        "mermaid",
        "diagram",
        r"flow[\s-]*chart",
        r"mind[\s-]*map",
        r"sequence\s+diagram",
        r"pie\s+chart",
        r"er\s+diagram",
    )
)
_HISTORY_REFUSAL_RE = re.compile(
    r"\b(?:abstain(?:ed|ing|s)?|insufficient\s+(?:verified\s+)?(?:evidence|information|data)|"
    r"(?:cannot|can't|couldn't|could\s+not|unable\s+to)\s+"
    r"(?:answer|find|verify|provide|determine|confirm)|"
    r"not\s+enough\s+(?:evidence|information|data)|"
    r"sources?\s+disagree(?:d)?|conflicting\s+(?:evidence|sources|figures|data)|"
    r"contradictory\s+(?:evidence|sources|figures|data))\b",
    re.IGNORECASE,
)
_REWRITE_NUMERIC_TOKEN_RE = re.compile(r"\b\d[\d,]*(?:\.\d+)?\b")
_REWRITE_SHORT_FY_RE = re.compile(r"\bFY\s*'?(\d{2})\b(?!\d)", re.IGNORECASE)


def _extract_rewrite_years(text: str) -> set[str]:
    """Extract normalized 4-digit years from both 2024/FY2024 and FY24/'24 shorthand."""
    years = set(_EXPLICIT_YEAR_RE.findall(text))
    for match in _REWRITE_SHORT_FY_RE.finditer(text):
        yy = int(match.group(1))
        years.add(str(1900 + yy if yy >= 90 else 2000 + yy))
    return years
_ASSISTANT_REDACT_RE = re.compile(
    r"\b(?:10-[KQ]|8-K)\b"
    r"|\[\s*cit_[^\]]*\]"
    r"|[$€£¥]\s*\(?\s*\d[\d,]*(?:\.\d+)?\s*%?\s*\)?"
    r"|\(\s*[$€£¥]?\s*\d[\d,]*(?:\.\d+)?\s*%?\s*\)"
    r"|[+-]?\d[\d,]*(?:\.\d+)?\s*%"
    r"|\d[\d,]*(?:\.\d+)?",
    re.IGNORECASE,
)


def _redact_assistant_turn(content: str) -> str:
    """Strip citation markers and redact numeric figures from prior assistant turns."""

    def _replace(match: re.Match[str]) -> str:
        token = match.group(0)
        if re.fullmatch(r"10-[KQ]|8-K", token, re.IGNORECASE):
            return token
        if token.startswith("[") and "cit_" in token.lower():
            return ""
        return "[figure]"

    return re.sub(r"\s+", " ", _ASSISTANT_REDACT_RE.sub(_replace, content)).strip()


_ARABIC_SCRIPT_RE = re.compile(r"[\u0600-\u06FF]")
_ARABIC_FOLLOWUP_RE = re.compile(
    r"^(?:(?:طيب|حسناً|حسنا|تمام|أوكي|اوكي|ممتاز|شكراً|شكرا)[،,!.\s]+)*"
    r"(?:و?\s*(?:ماذا|شو)\s+عن\b"
    r"|و\s*(?:كم|ما|كيف|أين|اين|متى|هل|لماذا|ايش|شو)\b"
    r"|و(?:كم|ما|كيف|اين|أين|متى|هل)\b"
    r"|كم\s+كانت\s+في\s+(?:199\d|20\d{2})\b"
    r"|في\s+(?:199\d|20\d{2})\s*[؟?]?$)"
)


def _has_arabic_script(text: str) -> bool:
    """Return True if text contains any Arabic script characters."""
    return bool(_ARABIC_SCRIPT_RE.search(text or ""))


def _should_rewrite_followup(question: str) -> bool:
    stripped = (question or "").strip()
    if not stripped:
        return False

    has_entity = any(
        match.group().lower() not in _NON_ENTITY_WORDS
        for match in _ENTITY_TOKEN_RE.finditer(_FISCAL_YEAR_RE.sub("", stripped))
    )
    arabic_bridge = expand_arabic_financial_terms(stripped) if _has_arabic_script(stripped) else ""
    topic_text = f"{stripped} {arabic_bridge}" if arabic_bridge else stripped
    if has_entity and _ENTITY_TOPIC_RE.search(topic_text):
        return False
    if len(stripped.split()) >= 12 and (
        has_entity or _EXPLICIT_YEAR_RE.search(stripped) or _FISCAL_YEAR_RE.search(stripped)
        or _OUTPUT_REQUEST_RE.search(stripped)
    ):
        return False
    if arabic_bridge or _has_arabic_script(stripped):
        if _ARABIC_FOLLOWUP_RE.search(stripped):
            return True
    fragment = stripped.rstrip("?.!").rstrip()
    return bool(
        _FOLLOWUP_MARKER_RE.search(stripped)
        or _ENTITY_TOPIC_RE.fullmatch(fragment)
        or _EXPLICIT_YEAR_RE.fullmatch(fragment)
        or _FISCAL_YEAR_RE.fullmatch(fragment)
    )


class RetrieverFn(Protocol):
    """Callable retrieval interface decoupled from concrete retrieval implementations."""

    def __call__(
        self,
        query: str,
        *,
        company: str | None = None,
        fiscal_years: list[int] | None = None,
        doc_ids: list[str] | None = None,
        limit: int = 8,
    ) -> list[dict[str, Any]]: ...


class QueryFilters(BaseModel):
    company: str | None = None
    fiscal_years: list[int] = Field(default_factory=list)
    doc_ids: list[str] = Field(default_factory=list)
    workspace_id: str | None = None


class ConversationTurn(BaseModel):
    role: Literal["user", "assistant"]
    content: str = Field(min_length=1, max_length=2000)


def _sanitize_conversation_history(history: list[ConversationTurn]) -> list[ConversationTurn]:
    """Keep adjacent answered user turns as context, dropping orphan and refused turns."""
    sanitized: list[ConversationTurn] = []
    for user, assistant in zip(history, history[1:]):
        if user.role != "user" or assistant.role != "assistant":
            continue
        if not user.content.strip() or not assistant.content.strip():
            continue
        if _HISTORY_REFUSAL_RE.search(assistant.content) or _is_self_refusal_answer(
            assistant.content, []
        ):
            continue
        sanitized.extend((user, assistant))
    return sanitized


class QueryRequest(BaseModel):
    question: str = Field(min_length=1)
    filters: QueryFilters = Field(default_factory=QueryFilters)
    strict_mode: bool = True
    model: str | None = None
    conversation_history: list[ConversationTurn] = Field(default_factory=list)


class VerificationSummary(BaseModel):
    passed: bool
    checks: list[VerificationCheck] = Field(default_factory=list)


class QueryMetrics(BaseModel):
    query_route: QueryRoute
    retrieval_hops: int
    latency_ms: int
    model: str
    effective_question: str | None = None
    debug_trace: dict[str, Any] | None = None


class QueryResponse(BaseModel):
    run_id: str
    verdict: Verdict
    answer: str
    abstention_reason: str | None = None
    citations: list[Citation] = Field(default_factory=list)
    math_trace: list[MathStep] = Field(default_factory=list)
    verification: VerificationSummary
    metrics: QueryMetrics


def _extract_note_refs(text: str) -> list[str]:
    """Extract deduplicated footnote references such as ``['Note 14', 'Note 12']``."""
    refs: list[str] = []
    seen: set[str] = set()
    for match in _NOTE_REF_RE.finditer(text or ""):
        num = match.group(1)
        if num not in seen:
            seen.add(num)
            refs.append(f"Note {num}")
    return refs


def _is_note_in_context(note_ref: str, chunks: list[dict[str, Any]]) -> bool:
    """Return True if any chunk appears to define/contain ``note_ref`` itself."""
    num = note_ref.split()[-1]
    note_pat = re.compile(rf"\bNote\s+{re.escape(num)}\b", re.IGNORECASE)
    for chunk in chunks:
        section = str(chunk.get("section") or "")
        if note_pat.search(section):
            return True
        content = str(chunk.get("content") or "")
        for match in note_pat.finditer(content):
            prefix = content[max(0, match.start() - 12) : match.start()]
            if not _REFERENCE_PREFIX_RE.search(prefix):
                return True
    return False


def _format_math_value(step: MathStep, *, include_unit: bool) -> str:
    unit = step.unit.strip()
    is_pct_unit = unit.lower() in {"%", "percent", "percentage"}
    if is_pct_unit and (step.result == 0.0 or abs(step.result) >= 0.01):
        num_str = f"{step.result:.2f}"
    elif abs(step.result) >= 1_000_000 and step.result == int(step.result):
        num_str = f"{int(step.result):,}"
    elif abs(step.result) >= 1_000_000:
        num_str = f"{step.result:,.2f}".rstrip("0").rstrip(".")
    else:
        num_str = f"{step.result:g}"

    if not include_unit or not unit:
        return num_str
    if is_pct_unit:
        return f"{num_str}%"
    return f"{num_str} {unit}"


_MERMAID_HEADER_RE = re.compile(
    r"^(?:flowchart|graph|sequenceDiagram|classDiagram|stateDiagram(?:-v2)?|erDiagram|mindmap|pie)\b",
    re.IGNORECASE,
)
_MERMAID_BR_RE = re.compile(r"<br\s*/?>", re.IGNORECASE)
_MERMAID_HTML_TAG_RE = re.compile(r"</?[A-Za-z][A-Za-z0-9]*(?:\s+[^>]*)?/?>")
_MERMAID_NODE_PREFIX_RE = re.compile(r"(?<![A-Za-z0-9_])([A-Za-z_][A-Za-z0-9_]*)\[")


def _clean_mermaid_label(raw_label: str) -> str:
    label = raw_label.strip()
    if len(label) >= 2 and label.startswith('"') and label.endswith('"'):
        label = label[1:-1]
    label = _MERMAID_BR_RE.sub(" ", label)
    label = _MERMAID_HTML_TAG_RE.sub("", label)
    label = label.replace("[", "(").replace("]", ")")
    label = label.replace('"', "'")
    return re.sub(r"\s+", " ", label).strip()


def _normalize_mermaid_line(line: str) -> str:
    parts: list[str] = []
    pos = 0
    length = len(line)
    while pos < length:
        match = _MERMAID_NODE_PREFIX_RE.search(line, pos)
        if match is None:
            parts.append(_MERMAID_HTML_TAG_RE.sub("", _MERMAID_BR_RE.sub(" ", line[pos:])))
            break
        parts.append(line[pos : match.start()])
        node_id = match.group(1)
        open_idx = match.end() - 1
        depth = 1
        scan = open_idx + 1
        while scan < length and depth > 0:
            ch = line[scan]
            if ch == "[":
                depth += 1
            elif ch == "]":
                depth -= 1
            scan += 1
        if depth == 0:
            inner = _clean_mermaid_label(line[open_idx + 1 : scan - 1])
            parts.append(f'{node_id}["{inner}"]')
            pos = scan
        else:
            inner = _clean_mermaid_label(line[open_idx + 1 :])
            parts.append(f'{node_id}["{inner}"]')
            pos = length
    return "".join(parts)


def _normalize_mermaid_block(raw_mermaid: str) -> str:
    """Clean and quote node labels in an LLM-emitted Mermaid string for reliable SVG rendering."""
    cleaned = raw_mermaid.strip()
    cleaned = re.sub(r"^```(?:mermaid)?\s*", "", cleaned, flags=re.IGNORECASE)
    cleaned = re.sub(r"\s*```$", "", cleaned).strip()
    if not cleaned:
        return ""
    lines = [line.rstrip() for line in cleaned.splitlines() if line.strip()]
    if not lines:
        return ""
    if not _MERMAID_HEADER_RE.match(lines[0].strip()):
        lines.insert(0, "flowchart TD")

    normalized_lines = [lines[0]]
    for line in lines[1:]:
        normalized_lines.append(_normalize_mermaid_line(line))
    return "\n".join(normalized_lines)


_STRAY_PLACEHOLDER_RE = re.compile(r"\s*\{\{\s*[a-zA-Z0-9_]+\s*\}\}")
_EXPR_PLACEHOLDER_RE = re.compile(r"\{\{\s*([a-zA-Z_][a-zA-Z0-9_]*)\s*\}\}")

_SELF_REFUSAL_RE = re.compile(
    r"(?:"
    r"\b(?:does|do)\s+not\s+(?:provide|contain|report|mention|include|disclose|specify|state|detail|identify)\b"
    r"|\b(?:is|are)\s+not\s+(?:disclosed|provided|available|reported|mentioned|specified|stated)\b"
    r"|\bnot\s+explicitly\s+(?:provided|disclosed|reported|specified|stated)\b"
    r"|\bnot\s+(?:disclosed|provided|available|reported)\s+in\s+the\b"
    r"|\bdid\s+not\s+appear\s+in\s+the\s+(?:provided|evidence)\b"
    r"|\bcannot\s+be\s+determined\b"
    r"|\bunable\s+to\s+determine\b"
    r"|\binsufficient\s+verified\s+evidence\b"
    r"|\bno\s+information\s+(?:about|regarding)\b"
    r"|\bno\s+specific\s+(?:information|data|breakdown)\b"
    r"|\bno\s+breakdown\b"
    r")",
    re.IGNORECASE,
)
_NON_REFUSAL_RE = re.compile(
    r"(?:"
    r"\b(?:not\s+have\s+a\s+material"
    r"|(?:does|do)\s+not\s+(?:state|identify|report|disclose|have|indicate)\s+(?:any|a)\s+material"
    r"|no\s+material"
    r"|there\s+are\s+none"
    r"|no\s+debt\s+securities"
    r"|performance\s+is\s+not\s+measured"
    r"|not\s+a\s+useful\s+metric"
    r"|not\s+relevant\s+to\s+measure"
    r"|state\s+0)\b"
    r"|\bnot\s+(?:a\s+|an\s+)?(?:(?:standard|conventional|meaningful|useful|relevant|applicable)\s+(?:or\s+|and\s+)?){1,3}metric\b"
    r"|\bnot\s+explicitly\s+outlined[^.]{0,80}(?:\b0\b|\bzero\b)"
    r"|\brestructuring\s+costs.*(?:\b0\b|\bzero\b|\bnone\b)"
    r")",
    re.IGNORECASE,
)


_UNICODE_MATH_OP_TRANS = str.maketrans({"\u00f7": "/", "\u00d7": "*", "\u2212": "-"})
_SPACED_KEY_RE = re.compile(r"^[A-Za-z][A-Za-z0-9 _-]{0,60}$")
_DANGEROUS_MATH_EXPR_RE = re.compile(
    r"(?:__|;|\n|=|\b(?:import|eval|exec|open|compile|lambda|getattr|setattr|"
    r"delattr|globals|locals|builtins|subprocess|system|os|sys|class|bases|mro|subclasses)\b)",
    re.IGNORECASE,
)


def _unwrap_expr_placeholders(expression: str) -> str:
    return _EXPR_PLACEHOLDER_RE.sub(r"\1", expression).translate(_UNICODE_MATH_OP_TRANS)


def _normalize_spaced_math_inputs(
    expression: str, raw_inputs: Any
) -> tuple[str, Any]:
    """Rewrite benign spaced input keys like 'Operating Income' to valid snake_case identifiers."""
    if not isinstance(raw_inputs, dict) or not expression:
        return expression, raw_inputs
    has_spaced = any(
        isinstance(k, str) and not k.isidentifier() and _SPACED_KEY_RE.fullmatch(k.strip())
        for k in raw_inputs
    )
    if not has_spaced:
        return expression, raw_inputs

    normalized_expr = expression
    normalized_inputs: dict[Any, Any] = {}
    # Replace longer spaced keys first to avoid partial substring collisions.
    sorted_keys = sorted(
        (k for k in raw_inputs if isinstance(k, str)),
        key=len,
        reverse=True,
    )
    used_names: set[str] = {k for k in raw_inputs if isinstance(k, str) and k.isidentifier()}
    for key in sorted_keys:
        val = raw_inputs[key]
        if key.isidentifier():
            normalized_inputs[key] = val
            continue
        stripped_key = key.strip()
        if not _SPACED_KEY_RE.fullmatch(stripped_key):
            normalized_inputs[key] = val
            continue
        base_ident = re.sub(r"[^A-Za-z0-9]+", "_", stripped_key).strip("_").lower()
        if not base_ident or not base_ident.isidentifier():
            normalized_inputs[key] = val
            continue
        ident = base_ident
        suffix = 2
        while ident in used_names:
            ident = f"{base_ident}_{suffix}"
            suffix += 1
        used_names.add(ident)
        normalized_expr = re.sub(
            rf"(?<![A-Za-z0-9_]){re.escape(stripped_key)}(?![A-Za-z0-9_])",
            ident,
            normalized_expr,
        )
        normalized_inputs[ident] = val
    for k, v in raw_inputs.items():
        if not isinstance(k, str):
            normalized_inputs[k] = v
    return normalized_expr, normalized_inputs


def _is_bare_ratio_with_percent_unit(
    expression: str,
    unit: str,
    inputs: dict[str, Any] | None = None,
) -> bool:
    """Return True when bare ratio(a, b) or unscaled a / b is mislabeled with a '%' unit."""
    if unit.strip().lower() not in {"%", "percent", "percentage"}:
        return False
    try:
        tree = ast.parse(expression, mode="eval")
    except SyntaxError:
        return False
    body = tree.body
    if (
        isinstance(body, ast.Call)
        and isinstance(body.func, ast.Name)
        and body.func.id == "round"
        and body.args
    ):
        body = body.args[0]
    if (
        isinstance(body, ast.Call)
        and isinstance(body.func, ast.Name)
        and body.func.id == "ratio"
    ):
        return True
    if isinstance(body, ast.BinOp) and isinstance(body.op, ast.Div):
        # Catch unscaled plain division like "40540 / 77728" with unit="%" (missing "* 100")
        # while still permitting averages of percentages like "(52.16 + 47.06) / 2".
        if isinstance(body.left, (ast.Constant, ast.Name)) and isinstance(
            body.right, (ast.Constant, ast.Name)
        ):
            denom: float | None = None
            if isinstance(body.right, ast.Constant) and isinstance(body.right.value, (int, float)):
                denom = float(body.right.value)
            elif isinstance(body.right, ast.Name) and isinstance(inputs, dict):
                val = inputs.get(body.right.id)
                if isinstance(val, (int, float)) and not isinstance(val, bool):
                    denom = float(val)
            num: float | None = None
            if isinstance(body.left, ast.Constant) and isinstance(body.left.value, (int, float)):
                num = float(body.left.value)
            elif isinstance(body.left, ast.Name) and isinstance(inputs, dict):
                val = inputs.get(body.left.id)
                if isinstance(val, (int, float)) and not isinstance(val, bool):
                    num = float(val)
            if denom is not None and abs(denom) >= 10.0 and num is not None and denom != 0.0:
                if 0.0 < abs(num / denom) < 1.0:
                    return True
    return False


_NUMERIC_FORMULA_STR_RE = re.compile(r"^[\d.,\s()+\-*/]+$")
_EXPECTED_NUM_INPUT_RE = re.compile(r"^Expected numeric input '([^']+)', got str\.$")


def _is_numeric_formula_str(val: Any) -> bool:
    return (
        isinstance(val, str)
        and bool(_NUMERIC_FORMULA_STR_RE.fullmatch(val.strip()))
        and any(op in val for op in "+-*/")
        and any(ch.isdigit() for ch in val)
    )


def _is_benign_math_syntax_typo(
    expression: str,
    exc_message: str,
    inputs: dict[str, Any] | None = None,
) -> bool:
    """Return True for repairable LLM formula typos (spaces/undefined labels/arithmetic-formula-in-inputs), never security attacks."""
    is_syntax_or_ident = (
        exc_message.startswith("Invalid or disallowed expression syntax:")
        or exc_message.startswith("Unknown or disallowed identifier:")
    )
    str_match = _EXPECTED_NUM_INPUT_RE.fullmatch(exc_message)
    is_formula_str_input = False
    if str_match and isinstance(inputs, dict):
        bad_key = str_match.group(1)
        is_formula_str_input = _is_numeric_formula_str(inputs.get(bad_key)) and all(
            _is_numeric_formula_str(v)
            for v in inputs.values()
            if isinstance(v, str)
        )
    if not (is_syntax_or_ident or is_formula_str_input):
        return False
    if _DANGEROUS_MATH_EXPR_RE.search(expression or ""):
        return False
    if isinstance(inputs, dict):
        for val in inputs.values():
            if isinstance(val, str) and _DANGEROUS_MATH_EXPR_RE.search(val):
                return False
    return True


def _is_self_refusal_answer(answer: str, math_trace: list[MathStep]) -> bool:
    if not answer or math_trace:
        return False
    if _NON_REFUSAL_RE.search(answer):
        return False
    return bool(_SELF_REFUSAL_RE.search(answer))


def _substitute_math_placeholders(answer: str, math_trace: list[MathStep]) -> str:
    rendered = answer
    for step in math_trace:
        unit_text = (step.unit or "").strip()
        placeholder_pat = rf"\{{\{{\s*{re.escape(step.step_id)}\s*\}}\}}"
        if unit_text:
            unit_lower = unit_text.lower()
            full_escaped = r"\s+".join(re.escape(part) for part in unit_text.split())
            if unit_text[-1].isalnum() or unit_text[-1] == "_":
                full_escaped = rf"{full_escaped}\b"
            unit_parts = [re.sub(r"^(?:usd|\$)$", "", p).strip() for p in unit_lower.split()]
            unit_parts = [p for p in unit_parts if p]
            if unit_lower in {"%", "percent", "percentage"}:
                escaped_unit = r"(?:%|percent\b|percentage\b)"
            elif len(unit_parts) == 1 and unit_parts[0].rstrip("s") in {
                "million",
                "thousand",
                "billion",
                "trillion",
                "dollar",
                "share",
                "day",
                "month",
                "year",
            }:
                stem = re.escape(unit_parts[0].rstrip("s"))
                escaped_unit = rf"(?:{full_escaped}|(?:usd\s+|\$\s*)?{stem}s?\b)"
            else:
                escaped_unit = full_escaped
            pattern = re.compile(
                rf"{placeholder_pat}(?=(\s*{escaped_unit})?)",
                re.IGNORECASE,
            )

            def _replace(
                match: re.Match[str],
                _step: MathStep = step,
                _unit_lower: str = unit_lower,
                _rendered_ref: str = rendered,
            ) -> str:
                has_trailing_unit = match.group(1) is not None
                has_leading_currency = (
                    _unit_lower in {"$", "usd"}
                    and match.start() > 0
                    and _rendered_ref[match.start() - 1] == "$"
                )
                return _format_math_value(
                    _step, include_unit=not (has_trailing_unit or has_leading_currency)
                )

            rendered = pattern.sub(_replace, rendered)
        else:
            pattern = re.compile(placeholder_pat)
            rendered = pattern.sub(
                lambda _match, _step=step: _format_math_value(_step, include_unit=False),
                rendered,
            )
    return rendered


def _resolve_source_type(raw: Any) -> SourceType:
    val = str(raw or "text").lower().strip()
    if val in _VALID_SOURCE_TYPES:
        return val  # type: ignore[return-value]
    return "text"


def _resolve_confidence(raw: Any, source_type: SourceType) -> ConfidenceTag:
    if source_type == "chart_vlm":
        return "INFERRED"
    val = str(raw or "").upper().strip()
    if val in _VALID_CONFIDENCE_TAGS:
        return val  # type: ignore[return-value]
    return "EXTRACTED"


def _chunk_to_evidence(chunk: dict[str, Any]) -> EvidenceChunk:
    source_type = _resolve_source_type(chunk.get("source_type"))
    return EvidenceChunk(
        chunk_id=str(chunk["chunk_id"]),
        doc_id=str(chunk["doc_id"]),
        page=int(chunk["page"]),
        source_type=source_type,
        confidence=_resolve_confidence(chunk.get("confidence"), source_type),
        unit_scale=str(chunk.get("unit_scale") or "unknown"),
        content=str(chunk.get("content") or ""),
    )


def _model_name(llm_client: Any) -> str:
    settings = getattr(llm_client, "settings", None)
    if settings is not None and getattr(settings, "llm_model", None):
        return str(settings.llm_model)
    if getattr(llm_client, "model", None):
        return str(llm_client.model)
    return "unknown"


def _truncate_text(text: str, max_chars: int) -> str:
    if len(text) <= max_chars:
        return text
    marker = "\n...[truncated]"
    if max_chars <= len(marker):
        return text[:max(0, max_chars)]
    return text[: max_chars - len(marker)] + marker


def _is_numeric_only_line(text: str) -> bool:
    return bool(text) and bool(_NUMERIC_ONLY_LINE_RE.match(text))


def _is_currency_only_line(text: str) -> bool:
    return bool(text) and bool(_CURRENCY_SYMBOL_ONLY_RE.match(text))


def _format_grouped_display(raw_texts: list[str]) -> str:
    """Join a grouped label and numeric/currency lines into a clean single display line."""
    label = raw_texts[0]
    tokens: list[str] = []
    pending_currency = ""
    for part in raw_texts[1:]:
        stripped = part.strip()
        if _is_currency_only_line(stripped):
            pending_currency = stripped
            continue
        if pending_currency:
            tokens.append(f"{pending_currency}{stripped}")
            pending_currency = ""
        else:
            tokens.append(stripped)
    if pending_currency:
        tokens.append(pending_currency)
    if tokens:
        return f"{label} | " + " | ".join(tokens)
    return label


def _is_header_only_quote(quote: str) -> bool:
    """Return True for short table headers, unit notes, or currency-only lines lacking figures."""
    stripped = (quote or "").strip()
    if not stripped:
        return True
    if _is_currency_only_line(stripped):
        return True
    if (
        len(stripped) <= 45
        and not re.search(r"\d", stripped)
        and not stripped.endswith((".", "?", "!"))
        and not re.match(r"^(?:yes|no|none|zero|not\s+material)\b", stripped, re.IGNORECASE)
    ):
        return True
    if stripped.startswith("(") and stripped.endswith(")") and not re.search(r"\d", stripped):
        return True
    if len(stripped) <= 60 and re.search(
        r"\b(?:years?\s+ended|three\s+months|in\s+millions|in\s+thousands|in\s+billions)\b",
        stripped,
        re.IGNORECASE,
    ):
        if not re.search(r"\b\d{1,3}(?:,\d{3})+|\$\s*\d", stripped):
            return True
    return False


def _normalize_line_id(raw: Any) -> str:
    text = str(raw or "").strip()
    if text.startswith("[") and text.endswith("]"):
        text = text[1:-1].strip()
    return text.upper()


def _trim_verbatim_quote(text: str, max_chars: int = _MAX_CITATION_QUOTE_CHARS) -> str:
    if len(text) <= max_chars:
        return text
    cut = text[:max_chars]
    last_space = cut.rfind(" ")
    if last_space >= max_chars // 2:
        return cut[:last_space].rstrip()
    return cut.rstrip()


def _replace_inline_line_markers(answer: str, line_id_to_cit_id: dict[str, str]) -> str:
    if not line_id_to_cit_id:
        return answer

    def _replace(match: re.Match[str]) -> str:
        tokens = [t.strip().upper() for t in match.group(1).split(",")]
        if not all(t in line_id_to_cit_id for t in tokens):
            return match.group(0)
        return " ".join(f"[{line_id_to_cit_id[t]}]" for t in tokens)

    return _INLINE_LINE_MARKER_RE.sub(_replace, answer)


def _index_chunk_lines(
    content: str,
    source_type: str,
    start_idx: int,
) -> list[tuple[str, str, str]]:
    """Split a chunk into indexed ``(line_id, exact_verbatim_slice, display_text)`` tuples.

    Every ``exact_verbatim_slice`` is guaranteed to be a contiguous verbatim substring
    of ``content``.
    """
    if not content:
        return []

    result: list[tuple[str, str, str]] = []
    idx = start_idx

    if _resolve_source_type(source_type) == "table":
        for raw_line in content.split("\n"):
            stripped = raw_line.strip()
            if not stripped:
                continue
            if _MD_SEPARATOR_ROW_RE.match(stripped) and "-" in stripped:
                continue
            display = " ".join(stripped.split())
            result.append((f"L{idx}", stripped, display))
            idx += 1
        return result

    raw_lines: list[tuple[int, int, str]] = []
    for match in re.finditer(r"[^\n]+", content):
        raw = match.group(0)
        stripped = raw.strip()
        if not stripped:
            continue
        leading = len(raw) - len(raw.lstrip())
        start = match.start() + leading
        end = start + len(stripped)
        raw_lines.append((start, end, stripped))

    i = 0
    n = len(raw_lines)
    while i < n:
        group_start, group_end, text = raw_lines[i]
        # Group short label lines with up to 4 immediately following numeric/currency values
        # (handles borderless SEC statements such as 3M p.58 PP&E rows and Apple standalone `$` lines).
        if not _is_numeric_only_line(text) and len(text) <= 100:
            j = i + 1
            value_count = 0
            total_added = 0
            last_value_j = i + 1
            last_value_end = group_end
            while j < n and value_count < 4 and total_added < 8:
                cand_text = raw_lines[j][2]
                if not _is_numeric_only_line(cand_text):
                    break
                total_added += 1
                if not _is_currency_only_line(cand_text):
                    value_count += 1
                    last_value_j = j + 1
                    last_value_end = raw_lines[j][1]
                j += 1
            if value_count > 0:
                group_end = last_value_end
                exact = content[group_start:group_end].strip()
                has_currency_line = any(
                    _is_currency_only_line(raw_lines[k][2]) for k in range(i + 1, last_value_j)
                )
                if has_currency_line:
                    display = _format_grouped_display(
                        [raw_lines[k][2] for k in range(i, last_value_j)]
                    )
                else:
                    display = " ".join(exact.split())
                result.append((f"L{idx}", exact, display))
                idx += 1
                i = last_value_j
                continue

        # Merge very short broken wrapped prose lines (< 60 chars) up to ~240 chars.
        if len(text) < 60:
            j = i + 1
            while j < n:
                _, next_end, next_text = raw_lines[j]
                if _is_numeric_only_line(next_text):
                    break
                # Avoid swallowing a label that introduces its own numeric block.
                if (
                    len(next_text) <= 100
                    and j + 1 < n
                    and _is_numeric_only_line(raw_lines[j + 1][2])
                ):
                    break
                if next_end - group_start > 240:
                    break
                group_end = next_end
                j += 1
                if len(content[group_start:group_end].strip()) >= 60:
                    break
            exact = content[group_start:group_end].strip()
            display = " ".join(exact.split())
            result.append((f"L{idx}", exact, display))
            idx += 1
            i = j
            continue

        exact = content[group_start:group_end].strip()
        display = " ".join(exact.split())
        result.append((f"L{idx}", exact, display))
        idx += 1
        i += 1

    return result


def _format_indexed_evidence_chunks(
    chunks: list[dict[str, Any]],
    max_evidence_chars: int = _MAX_EVIDENCE_CHARS,
    max_single_chunk_chars: int = _MAX_SINGLE_CHUNK_CHARS,
) -> tuple[str, dict[str, tuple[str, str]]]:
    """Format evidence chunks with globally numbered ``[L#]`` lines within budget.

    Returns ``(formatted_text, lines_by_id)`` where ``lines_by_id[line_id]`` maps
    to ``(chunk_id, exact_verbatim_slice)`` strictly for lines included in the prompt.
    """
    blocks: list[str] = []
    lines_by_id: dict[str, tuple[str, str]] = {}
    used_chars = 0
    has_multiple = len(chunks) > 1
    next_line_idx = 1

    for idx, chunk in enumerate(chunks, start=1):
        sep_len = 2 if blocks else 0
        remaining = max_evidence_chars - used_chars - sep_len
        chunk_id = str(chunk["chunk_id"])
        source_type = _resolve_source_type(chunk.get("source_type"))
        is_table = source_type == "table"
        header = (
            f"[C{idx} | chunk_id={chunk_id} | doc_id={chunk['doc_id']} | page={chunk['page']} | "
            f"section={chunk.get('section') or ''} | source_type={chunk.get('source_type') or 'text'} | "
            f"unit_scale={chunk.get('unit_scale') or 'unknown'}]\n"
        )
        avail_content = remaining - len(header)
        if avail_content <= 0:
            break
        if blocks and avail_content < _MIN_REMAINING_CHUNK_CHARS:
            break

        chunk_budget = avail_content
        if not is_table and has_multiple:
            chunk_budget = min(chunk_budget, max_single_chunk_chars)

        indexed = _index_chunk_lines(
            str(chunk.get("content") or ""),
            source_type=source_type,
            start_idx=next_line_idx,
        )
        rendered_lines: list[str] = []
        chunk_chars = 0
        truncated = False
        for line_id, exact_slice, display_text in indexed:
            line_str = f"[{line_id}] {display_text}"
            line_sep = 1 if rendered_lines else 0
            needed = line_sep + len(line_str)
            if chunk_chars + needed > chunk_budget:
                if not rendered_lines:
                    # Single oversized line: include a verbatim prefix so the chunk stays usable.
                    prefix_len = len(f"[{line_id}] ")
                    marker = " ...[truncated]"
                    max_text = max(0, chunk_budget - prefix_len - len(marker))
                    if max_text > 0:
                        trimmed_exact = _trim_verbatim_quote(exact_slice, max_chars=max_text)
                        trimmed_display = " ".join(trimmed_exact.split())
                        rendered_lines.append(f"[{line_id}] {trimmed_display}{marker}")
                        lines_by_id[line_id] = (chunk_id, trimmed_exact)
                        next_line_idx += 1
                    break
                truncated = True
                break
            rendered_lines.append(line_str)
            lines_by_id[line_id] = (chunk_id, exact_slice)
            chunk_chars += needed
            next_line_idx += 1

        if not rendered_lines:
            continue
        if truncated:
            trunc_marker = "...[truncated]"
            marker_cost = 1 + len(trunc_marker)
            while len(rendered_lines) > 1 and chunk_chars + marker_cost > avail_content:
                popped = rendered_lines.pop()
                popped_lid = popped.split("]", 1)[0].lstrip("[")
                lines_by_id.pop(popped_lid, None)
                chunk_chars -= len(popped) + (1 if rendered_lines else 0)
            rendered_lines.append(trunc_marker)

        block = f"{header}" + "\n".join(rendered_lines)
        blocks.append(block)
        used_chars += sep_len + len(block)

    return "\n\n".join(blocks), lines_by_id


def _format_evidence_chunks(
    chunks: list[dict[str, Any]],
    max_evidence_chars: int = _MAX_EVIDENCE_CHARS,
    max_single_chunk_chars: int = _MAX_SINGLE_CHUNK_CHARS,
) -> str:
    """Format evidence chunks in rank order within a strict character budget.

    Table chunks are always kept full whenever they fit within the remaining budget.
    Oversized non-table chunks (> max_single_chunk_chars) are truncated when multiple
    chunks are present so later ranked chunks still fit in context.
    """
    blocks: list[str] = []
    used_chars = 0
    has_multiple = len(chunks) > 1

    for idx, chunk in enumerate(chunks, start=1):
        sep_len = 2 if blocks else 0
        remaining = max_evidence_chars - used_chars - sep_len
        header = (
            f"[C{idx} | chunk_id={chunk['chunk_id']} | doc_id={chunk['doc_id']} | page={chunk['page']} | "
            f"section={chunk.get('section') or ''} | source_type={chunk.get('source_type') or 'text'} | "
            f"unit_scale={chunk.get('unit_scale') or 'unknown'}]\n"
        )
        content = str(chunk.get("content") or "")
        is_table = _resolve_source_type(chunk.get("source_type")) == "table"

        avail_content = remaining - len(header)
        if avail_content <= 0:
            break

        if not is_table and has_multiple and len(content) > max_single_chunk_chars:
            content = _truncate_text(content, min(max_single_chunk_chars, avail_content))
        elif len(content) > avail_content:
            if blocks and avail_content < _MIN_REMAINING_CHUNK_CHARS:
                break
            content = _truncate_text(content, avail_content)

        block = f"{header}{content}"
        blocks.append(block)
        used_chars += sep_len + len(block)

    return "\n\n".join(blocks)


_UNGROUNDED_VALUES_RE = re.compile(
    r"Ungrounded (?:numeric value\(s\) not found in cited non-chart evidence "
    r"or sandbox-verified math steps|math operand\(s\) not found in cited non-chart evidence):\s*"
    r"(.+?)\.(?=\s|$)",
    re.IGNORECASE,
)


def _find_uncited_lines_for_ungrounded(
    stage1_checks: list[VerificationCheck],
    lines_by_id: dict[str, tuple[str, str]],
    chunks_by_id: dict[str, dict[str, Any]],
) -> list[str]:
    """Return [L#] line IDs in non-chart evidence containing Stage-1 flagged raw numbers."""
    flagged_vals: list[float] = []
    for check in stage1_checks:
        if check.passed or check.check_name != "numeric_grounding":
            continue
        for match in _UNGROUNDED_VALUES_RE.finditer(check.detail):
            for token in match.group(1).split(","):
                parsed = parse_financial_number(token.strip())
                if parsed is not None:
                    flagged_vals.append(parsed)
    if not flagged_vals:
        return []

    matched_lids: list[str] = []
    for lid, (cid, exact_slice) in lines_by_id.items():
        chunk = chunks_by_id.get(cid)
        if not chunk or _resolve_source_type(chunk.get("source_type")) == "chart_vlm":
            continue
        line_nums: list[float] = []
        for raw_tok in re.findall(r"[+-]?\$?\d[\d,]*(?:\.\d+)?%?", exact_slice):
            val = parse_financial_number(raw_tok)
            if val is not None:
                line_nums.append(val)
        if any(
            any(abs(ln_val - f_val) <= 1e-6 for ln_val in line_nums)
            for f_val in flagged_vals
        ):
            matched_lids.append(lid)
            if len(matched_lids) >= 4:
                break
    return matched_lids


def _build_stage1_repair_guidance(
    stage1_checks: list[VerificationCheck],
    citations: list[Citation],
    chunk_id_by_cit_id: dict[str, str],
) -> str:
    lines: list[str] = []
    for check in stage1_checks:
        if check.passed:
            continue
        if check.check_name == "citation_existence":
            failed_part = check.detail.partition("failed:")[2]
            failed_cits = [
                cit
                for cit in citations
                if re.search(rf"\b{re.escape(cit.citation_id)}\b", failed_part)
            ]
            if failed_cits:
                lines.append(
                    "Failed citation(s) — fix by returning valid \"line_ids\": [\"L...\"] "
                    "from the numbered [L#] lines above (or copying an exact verbatim substring "
                    "from the listed chunk_id):"
                )
                for cit in failed_cits:
                    cid = chunk_id_by_cit_id.get(cit.citation_id, "unknown")
                    lines.append(f'  - {cit.citation_id} (chunk_id={cid}): "{cit.quote}"')
            else:
                lines.append(
                    'Return valid "line_ids": ["L..."] referencing the numbered [L#] lines '
                    "shown in EVIDENCE CHUNKS above."
                )
        elif check.check_name == "evidence_coverage":
            lines.append(
                'Return valid "line_ids": ["L..."] referencing the numbered [L#] lines '
                "shown in EVIDENCE CHUNKS above to support your answer."
            )
        elif check.check_name == "numeric_grounding":
            lines.append(
                "If a flagged number is printed verbatim in EVIDENCE CHUNKS above, you MUST "
                "include its exact [L#] line ID in line_ids and cite it inline — only chunks "
                "cited in line_ids count toward numeric grounding."
            )
            if "math operand" in check.detail.lower():
                lines.append(
                    "Every numeric operand inside math_calls MUST appear in the [L#] lines "
                    "you list in line_ids — cite the exact data rows, not just table headers."
                )
                lines.append(
                    "NEVER pre-compute averages or sums in your head and paste them as a literal "
                    "operand — write '(a + b) / 2' directly inside math_calls using raw printed numbers."
                )
                lines.append(
                    "Keep numbers in their NATIVE printed unit scale — NEVER convert to scientific notation "
                    "or expand billions/millions into powers of ten. Use the exact printed "
                    "numeric operands and matching unit (for example, subtract or divide the printed "
                    "values directly with unit 'billion' or '%')."
                )
            lines.append(
                "Every calculated number in answer (including intermediate sums/differences) "
                "MUST have its own math_calls step or be omitted from answer."
            )
            lines.append(
                "DO NOT compute numbers in your head or write unverified totals/percentages in answer. "
                "Put the arithmetic formula using raw numbers from the evidence inside math_calls "
                "(e.g. expression: '11512 + 2763 - 5207') and reference {{math_1}} in answer."
            )
    return "\n".join(lines)


def _build_repair_prompt(
    base_prompt: str,
    previous_output: str,
    failure_detail: str,
    *,
    extra_guidance: str = "",
) -> str:
    guidance_block = f"\n{extra_guidance}\n" if extra_guidance else "\n"
    return (
        f"{base_prompt}\n\n"
        f"PREVIOUS OUTPUT (FAILED VERIFICATION):\n{previous_output[:1500]}\n\n"
        f"VERIFICATION FAILURE DETAIL:\n{failure_detail}\n"
        f"{guidance_block}"
        "Your previous response failed deterministic verification. For example, your "
        "`line_ids` may reference an unknown line, your quote may not match chunk_id verbatim, "
        "or you may have computed a number without putting it in `math_calls`. Fix it by "
        'returning valid `"line_ids": ["L..."]` from the numbered `[L#]` lines above (or exact '
        "verbatim quotes of 5 to 25 words for legacy `citations`) and putting every calculation "
        'in `math_calls`, or return `{"abstain": true, "reason": "..."}` if unsupported.\n'
        "Respond ONLY with valid JSON:"
    )


def _extract_referenced_names(expression: str) -> set[str]:
    try:
        tree = ast.parse(expression, mode="eval")
    except SyntaxError:
        return set()
    return {
        node.id
        for node in ast.walk(tree)
        if isinstance(node, ast.Name) and isinstance(node.ctx, ast.Load)
    }


def _sanitize_math_inputs(expression: str, raw_inputs: Any) -> dict[str, Any]:
    """Coerce formatted financial strings and drop unreferenced string metadata."""
    if not isinstance(raw_inputs, dict):
        return {}
    referenced = _extract_referenced_names(expression)
    sanitized: dict[str, Any] = {}
    for key, value in raw_inputs.items():
        if isinstance(value, (int, float)) and not isinstance(value, bool):
            try:
                sanitized[key] = float(value)
            except OverflowError:
                sanitized[key] = value
            continue
        if isinstance(value, str):
            parsed = parse_financial_number(value)
            if parsed is not None:
                sanitized[key] = parsed
                continue
            if not isinstance(key, str) or key in referenced:
                sanitized[key] = value
            continue
        sanitized[key] = value
    return sanitized


def _is_constant_only_expression(expression: str) -> bool:
    """Return True when expression is just a bare numeric literal with no ops or calls."""
    try:
        tree = ast.parse(expression, mode="eval")
    except SyntaxError:
        return False
    for node in ast.walk(tree):
        if isinstance(node, (ast.BinOp, ast.Call)):
            return False
    body = tree.body
    if isinstance(body, ast.UnaryOp) and isinstance(body.op, (ast.UAdd, ast.USub)):
        body = body.operand
    return (
        isinstance(body, ast.Constant)
        and isinstance(body.value, (int, float))
        and not isinstance(body.value, bool)
    )


def _merge_math_inputs(
    prior_math_results: dict[str, float],
    sanitized_inputs: dict[str, Any],
    expression: str | None = None,
) -> dict[str, Any]:
    """Merge verified prior math results with sanitized step inputs without clobbering.

    When ``expression`` is provided, only prior math step IDs referenced in
    ``expression`` (or explicitly aliased in ``sanitized_inputs``) are merged.
    """
    referenced = _extract_referenced_names(expression) if expression is not None else None
    merged: dict[str, Any] = {}
    for pk, pv in prior_math_results.items():
        if referenced is None or pk in referenced:
            merged[pk] = pv
    for k, v in sanitized_inputs.items():
        if isinstance(v, str):
            ref = _unwrap_expr_placeholders(v).strip()
            if ref in prior_math_results:
                merged[k] = prior_math_results[ref]
                continue
            if k in prior_math_results:
                if referenced is None or k in referenced:
                    merged[k] = prior_math_results[k]
                continue
        merged[k] = v
    return merged


def _new_run_id() -> str:
    ts = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
    return f"run_{ts}_{uuid4().hex[:8]}"


class AuditOrchestrator:
    """End-to-end query orchestrator enforcing AuditProof's trust boundaries."""

    def __init__(
        self,
        store: AuditStore,
        llm_client: Any,
        retriever_fn: RetrieverFn | None = None,
        max_hops: int = 2,
        max_repair_attempts: int = 1,
    ) -> None:
        self.store = store
        self.llm_client = llm_client
        self._retriever_fn = retriever_fn or self._default_retrieve
        self.max_hops = max(1, int(max_hops))
        self.max_repair_attempts = min(1, max(0, int(max_repair_attempts)))

    def _default_retrieve(
        self,
        query: str,
        *,
        company: str | None = None,
        fiscal_years: list[int] | None = None,
        doc_ids: list[str] | None = None,
        limit: int = 8,
    ) -> list[dict[str, Any]]:
        if classify_query(query) == QueryRoute.EXPLORATORY:
            return HybridRetriever(self.store).retrieve(
                query, company=company, fiscal_years=fiscal_years, doc_ids=doc_ids, top_k=limit,
            )["chunks"]
        return self.store.search_bm25(
            query,
            company=company,
            fiscal_years=fiscal_years,
            doc_ids=doc_ids,
            limit=limit,
        )

    def _rewrite_followup_question(
        self,
        question: str,
        conversation_history: list[ConversationTurn],
        model: str | None = None,
    ) -> str:
        """Rewrite a short/anaphoric follow-up into a standalone question using sanitized history."""
        if not _should_rewrite_followup(question):
            return question

        recent_turns = _sanitize_conversation_history(conversation_history)[-6:]
        if not recent_turns:
            return question
        formatted_turns: list[str] = []
        for turn in recent_turns:
            text = turn.content.strip()[:400]
            if turn.role == "assistant":
                text = _redact_assistant_turn(text)
            label = "User" if turn.role == "user" else "Assistant"
            formatted_turns.append(f"{label}: {text}")

        prompt = (
            "RECENT CONVERSATION (context only — assistant figures redacted):\n"
            + "\n".join(formatted_turns)
            + f"\n\nFOLLOW-UP QUESTION:\n{question.strip()}\n\n"
            'Rewrite as a standalone question in JSON: {"standalone_question": "..."}'
        )
        try:
            raw = complete_with_options(
                self.llm_client.complete,
                prompt,
                system_prompt=_REWRITE_SYSTEM_PROMPT,
                model=model,
                json_mode=True,
                think=False,
            )
            payload = parse_llm_json(raw)
        except Exception:
            return question

        candidate = payload.get("standalone_question")
        if not isinstance(candidate, str):
            return question
        rewritten = candidate.strip()
        if not rewritten or "[figure]" in rewritten.lower():
            return question
        original_years = _extract_rewrite_years(question)
        rewritten_years = _extract_rewrite_years(rewritten)
        if original_years and original_years != rewritten_years:
            return question
        if any(
            pattern.search(question) and not pattern.search(rewritten)
            for pattern in _REWRITE_DIAGRAM_PATTERNS
        ):
            return question
        # Reject rewrites that inject unprompted numeric figures (e.g. "$900 million")
        # not present in the user's question or in prior user turn years.
        allowed_nums = set(_REWRITE_NUMERIC_TOKEN_RE.findall(question)) | rewritten_years
        prior_user_years: set[str] = set()
        for turn in recent_turns:
            if turn.role == "user":
                prior_user_years.update(_extract_rewrite_years(turn.content))
        allowed_nums.update(prior_user_years)
        rewritten_nums = set(_REWRITE_NUMERIC_TOKEN_RE.findall(rewritten))
        if not rewritten_nums.issubset(allowed_nums):
            return question
        # Reject rewrites that drop an explicit company/entity word already named in question.
        q_lower = question.lower()
        r_lower = rewritten.lower()
        explicit_named = [
            tok
            for tok in re.findall(r"\b[a-z][a-z0-9]{2,}\b", q_lower)
            if tok not in _NON_ENTITY_WORDS
            and not _ENTITY_TOPIC_RE.fullmatch(tok)
            and tok not in {"about", "between", "from", "into", "more", "most", "much", "only", "other", "over", "same", "some", "than", "that", "their", "them", "there", "these", "they", "those", "very", "were", "what", "when", "where", "which", "while", "cool", "nice", "thanks", "okay", "alright", "wait", "sure", "well"}
        ]
        # Check if an explicit company name from prior user turns or known doc names was overwritten.
        if explicit_named:
            known_companies = {
                tok.lower()
                for doc in self.store.list_documents()
                for tok in re.findall(
                    r"[a-zA-Z0-9]{3,}",
                    f"{doc.get('company') or ''} {doc.get('ticker') or ''}",
                )
                if tok.lower() not in {"inc", "corp", "corporation", "plc", "ltd", "llc", "the", "and"}
            }
            for comp_tok in explicit_named:
                if comp_tok in known_companies and comp_tok not in r_lower:
                    return question
        return rewritten

    def _retrieve_with_footnote_hops(
        self,
        request: QueryRequest,
        *,
        query: str | None = None,
        limit: int = 8,
        scan_top_n: int = 4,
        max_note_refs: int = 2,
        note_limit: int = 2,
    ) -> tuple[list[dict[str, Any]], int]:
        company = request.filters.company
        fiscal_years = request.filters.fiscal_years or None
        doc_ids = request.filters.doc_ids or None
        if request.filters.workspace_id is not None and doc_ids is None:
            documents = self.store.list_documents(workspace_id=request.filters.workspace_id)
            doc_ids = [str(doc["doc_id"]) for doc in documents]
            if not doc_ids:
                # The retrieval APIs treat an empty doc_ids list as unrestricted.
                return [], 0

        initial = self._retriever_fn(
            query or request.question,
            company=company,
            fiscal_years=fiscal_years,
            doc_ids=doc_ids,
            limit=limit,
        )
        chunks_by_id: dict[str, dict[str, Any]] = {}
        for chunk in initial:
            chunks_by_id[str(chunk["chunk_id"])] = chunk

        hops = 1
        attempted_notes: set[str] = set()
        recent_chunks = list(chunks_by_id.values())

        while hops < self.max_hops and recent_chunks and len(attempted_notes) < max_note_refs:
            remaining_note_budget = max_note_refs - len(attempted_notes)
            pending_notes: list[str] = []
            current_pool = list(chunks_by_id.values())
            for chunk in recent_chunks[:scan_top_n]:
                for note_ref in _extract_note_refs(str(chunk.get("content") or "")):
                    if note_ref in attempted_notes or note_ref in pending_notes:
                        continue
                    if not _is_note_in_context(note_ref, current_pool):
                        pending_notes.append(note_ref)
                        if len(pending_notes) >= remaining_note_budget:
                            break
                if len(pending_notes) >= remaining_note_budget:
                    break

            if not pending_notes:
                break

            newly_added: list[dict[str, Any]] = []
            attempted_notes.update(pending_notes)
            hop_executed = False
            for note_ref in pending_notes:
                hop_executed = True
                found = self._retriever_fn(
                    note_ref,
                    company=company,
                    fiscal_years=fiscal_years,
                    doc_ids=doc_ids,
                    limit=note_limit,
                )
                for chunk in found:
                    cid = str(chunk["chunk_id"])
                    if cid not in chunks_by_id:
                        chunks_by_id[cid] = chunk
                        newly_added.append(chunk)

            if hop_executed:
                hops += 1
            recent_chunks = newly_added

        return list(chunks_by_id.values()), hops

    def _abstain(
        self,
        *,
        run_id: str,
        request: QueryRequest,
        reason: str,
        checks: list[VerificationCheck],
        metrics: QueryMetrics,
        start_time: float,
    ) -> QueryResponse:
        metrics.latency_ms = max(0, int(round((time.perf_counter() - start_time) * 1000)))
        response = QueryResponse(
            run_id=run_id,
            verdict="ABSTAINED",
            answer=ABSTENTION_ANSWER,
            abstention_reason=reason,
            citations=[],
            math_trace=[],
            verification=VerificationSummary(passed=False, checks=checks),
            metrics=metrics,
        )
        self.store.save_audit_log(
            run_id=run_id,
            question=request.question,
            filters=request.filters.model_dump(
                exclude={"workspace_id"} if request.filters.workspace_id is None else None,
            ),
            verdict=response.verdict,
            response=response.model_dump(),
            latency_ms=metrics.latency_ms,
        )
        return response

    def run(self, request: QueryRequest) -> QueryResponse:
        start_time = time.perf_counter()
        run_id = _new_run_id()
        effective_question = self._rewrite_followup_question(
            request.question,
            request.conversation_history,
            request.model,
        )
        checks: list[VerificationCheck] = []

        # 1. Retrieval + iterative footnote hops
        retrieved_chunks, retrieval_hops = self._retrieve_with_footnote_hops(
            request,
            query=effective_question,
        )
        rewritten = effective_question != request.question
        metrics = QueryMetrics(
            query_route=classify_query(effective_question),
            retrieval_hops=retrieval_hops,
            latency_ms=0,
            model=request.model or _model_name(self.llm_client),
            effective_question=effective_question if rewritten else None,
            debug_trace={
                "original_question": request.question,
                "effective_question": effective_question,
                "rewritten": rewritten,
                "retrieved_chunk_ids": [str(c["chunk_id"]) for c in retrieved_chunks],
                "repair_attempts": 0,
            },
        )
        if not retrieved_chunks:
            reason = "No matching evidence chunks found in indexed filings."
            detail = "No matching evidence chunks were retrieved for the query and filters."
            if retrieval_hops == 0:
                reason = detail = "The requested workspace has no indexed documents."
            checks.append(
                VerificationCheck(
                    stage="deterministic",
                    check_name="evidence_coverage",
                    passed=False,
                    detail=detail,
                )
            )
            return self._abstain(
                run_id=run_id,
                request=request,
                reason=reason,
                checks=checks,
                metrics=metrics,
                start_time=start_time,
            )

        chunks_by_id = {str(c["chunk_id"]): c for c in retrieved_chunks}
        handle_to_chunk_id = {
            f"C{idx}": str(c["chunk_id"])
            for idx, c in enumerate(retrieved_chunks, start=1)
        }
        evidence = [_chunk_to_evidence(c) for c in retrieved_chunks]
        evidence_by_id = {ev.chunk_id: ev for ev in evidence}

        # 2. Prompt LLM for structured draft + citations + sandbox math calls
        #    (with at most max_repair_attempts self-repair retries on parse,
        #    SandboxEvalError, or repairable Stage-1 failures; never retries
        #    explicit abstention, SandboxSecurityError, or chart_honesty failures).
        evidence_text, lines_by_id = _format_indexed_evidence_chunks(retrieved_chunks)
        diagram_requested = bool(_DIAGRAM_REQUEST_RE.search(effective_question))
        diagram_hint = (
            '\nDIAGRAM REQUESTED: In addition to "answer", you MUST include a separate JSON field '
            '"mermaid" containing a Mermaid flowchart string starting with flowchart LR (e.g. '
            '{"answer": "Summary [L1].", "mermaid": "flowchart LR\\n  A[\\"Root\\"] --> B[\\"Branch\\"]", '
            '"line_ids": ["L1"], "math_calls": []}). Use concise grouped nodes '
            "(typically 6 to 20 nodes; include every category/branch explicitly requested by the user). "
            'Use simple letter node IDs and quote each label, such as A["Business"]. Omit Markdown '
            "fences and HTML tags inside the mermaid field. Use only cited headings and facts and never "
            "invent sections, dates, or figures."
            if diagram_requested
            else ""
        )
        exploratory_hint = (
            "\nEXPLORATORY QUESTION: The user is asking for notable, surprising, red-flag, or "
            "standout disclosures in this filing. Do NOT abstain merely because the filing does "
            "not use subjective words like 'shocking' or 'red flag'. Summarize 2 to 4 concrete, "
            "material disclosures found in EVIDENCE CHUNKS (such as major antitrust/legal rulings, "
            "regulatory fines, key risk factors, or large financial shifts), citing each with "
            "its [L#] line_ids and PDF page number."
            if metrics.query_route == QueryRoute.EXPLORATORY
            else ""
        )
        language_hint = (
            '\nLANGUAGE: Write the "answer" in clear, natural Arabic prose while keeping exact '
            "printed numbers, fiscal years, and official English company/segment names grounded "
            "in the cited [L#] evidence, and placing [L#] citation markers cleanly at the end "
            "of each supported clause."
            if _has_arabic_script(effective_question)
            else ""
        )
        base_prompt = (
            f"QUESTION:\n{effective_question}\n\n"
            f"EVIDENCE CHUNKS:\n{evidence_text}\n\n"
            f"REMINDER — Answer ONLY the question above using valid JSON:{diagram_hint}{exploratory_hint}{language_hint}\n"
            f"{effective_question}"
        )

        max_attempts = 1 + self.max_repair_attempts
        current_prompt = base_prompt
        last_failure_checks: list[VerificationCheck] = []
        last_failure_reason = ""
        answer = ""
        citations: list[Citation] = []
        math_trace: list[MathStep] = []

        for attempt in range(max_attempts):
            if metrics.debug_trace is not None:
                metrics.debug_trace["repair_attempts"] = attempt
            try:
                raw_llm = complete_with_options(
                    self.llm_client.complete,
                    current_prompt,
                    system_prompt=_ORCHESTRATOR_SYSTEM_PROMPT,
                    model=request.model,
                    json_mode=True,
                )
                payload = parse_llm_json(raw_llm)
            except (IndexError, StopIteration, ValueError) as exc:
                if attempt > 0:
                    return self._abstain(
                        run_id=run_id,
                        request=request,
                        reason=last_failure_reason,
                        checks=last_failure_checks,
                        metrics=metrics,
                        start_time=start_time,
                    )
                detail = f"Failed to parse structured JSON from LLM: {exc}"
                last_failure_checks = [
                    VerificationCheck(
                        stage="deterministic",
                        check_name="llm_output_parse",
                        passed=False,
                        detail=detail,
                    )
                ]
                last_failure_reason = f"Invalid LLM output format: {exc}"
                if attempt + 1 < max_attempts:
                    current_prompt = _build_repair_prompt(base_prompt, "", detail)
                    continue
                return self._abstain(
                    run_id=run_id,
                    request=request,
                    reason=last_failure_reason,
                    checks=last_failure_checks,
                    metrics=metrics,
                    start_time=start_time,
                )

            except Exception as exc:
                if attempt > 0 and last_failure_reason:
                    return self._abstain(
                        run_id=run_id,
                        request=request,
                        reason=last_failure_reason,
                        checks=last_failure_checks,
                        metrics=metrics,
                        start_time=start_time,
                    )
                detail = f"LLM call failed: {exc}"
                checks.append(
                    VerificationCheck(
                        stage="deterministic",
                        check_name="llm_error",
                        passed=False,
                        detail=detail,
                    )
                )
                return self._abstain(
                    run_id=run_id,
                    request=request,
                    reason=f"llm_error: {detail}",
                    checks=checks,
                    metrics=metrics,
                    start_time=start_time,
                )

            if payload.get("abstain") is True:
                reason = str(payload.get("reason") or "Model abstained due to insufficient evidence.")
                checks.append(
                    VerificationCheck(
                        stage="deterministic",
                        check_name="evidence_coverage",
                        passed=False,
                        detail=reason,
                    )
                )
                return self._abstain(
                    run_id=run_id,
                    request=request,
                    reason=reason,
                    checks=checks,
                    metrics=metrics,
                    start_time=start_time,
                )

            # 3. Execute all math_calls strictly inside the AST math sandbox
            raw_math_calls = payload.get("math_calls") or []
            if not isinstance(raw_math_calls, list):
                checks.append(
                    VerificationCheck(
                        stage="deterministic",
                        check_name="math_sandbox",
                        passed=False,
                        detail="math_calls must be a list.",
                    )
                )
                return self._abstain(
                    run_id=run_id,
                    request=request,
                    reason="Invalid math_calls payload returned by LLM.",
                    checks=checks,
                    metrics=metrics,
                    start_time=start_time,
                )

            math_trace = []
            noop_math_steps: list[MathStep] = []
            prior_math_results: dict[str, float] = {}
            tracked_math_step_ids: set[str] = set()
            math_step_aliases: list[dict[str, str]] = []
            math_eval_error: str | None = None
            for idx, call in enumerate(raw_math_calls, start=1):
                if not isinstance(call, dict):
                    detail = f"math_calls[{idx - 1}] must be an object."
                    checks.append(
                        VerificationCheck(
                            stage="deterministic",
                            check_name="math_sandbox",
                            passed=False,
                            detail=detail,
                        )
                    )
                    return self._abstain(
                        run_id=run_id,
                        request=request,
                        reason=f"Math sandbox rejected call: {detail}",
                        checks=checks,
                        metrics=metrics,
                        start_time=start_time,
                    )
                step_id = str(call.get("step_id") or f"math_{idx}")
                expression = _unwrap_expr_placeholders(str(call.get("expression") or ""))
                expression, norm_raw_inputs = _normalize_spaced_math_inputs(
                    expression, call.get("inputs")
                )
                sanitized_inputs = _sanitize_math_inputs(expression, norm_raw_inputs)
                aliases: dict[str, str] = {}
                for k, v in sanitized_inputs.items():
                    if isinstance(v, str):
                        ref = _unwrap_expr_placeholders(v).strip()
                        if ref in tracked_math_step_ids:
                            aliases[k] = ref
                inputs = _merge_math_inputs(
                    prior_math_results,
                    sanitized_inputs,
                    expression=expression,
                )
                description = str(call.get("description") or "")
                unit = str(call.get("unit") or "")
                if _is_bare_ratio_with_percent_unit(expression, unit, inputs):
                    math_eval_error = (
                        f"Sandbox rejected {step_id} ({expression!r}): unscaled division or "
                        "ratio(a, b) returns a decimal fraction (e.g. 0.52), not a percentage. "
                        "Use margin(a, b) or (a / b) * 100 when unit is '%'."
                    )
                    break
                try:
                    step = evaluate_math(
                        expression,
                        inputs,
                        step_id=step_id,
                        description=description,
                        unit=unit,
                    )
                except SandboxSecurityError as exc:
                    detail = f"Sandbox rejected {step_id} ({expression!r}): {exc}"
                    if _is_benign_math_syntax_typo(expression, str(exc), inputs):
                        math_eval_error = detail
                        break
                    checks.append(
                        VerificationCheck(
                            stage="deterministic",
                            check_name="math_sandbox",
                            passed=False,
                            detail=detail,
                        )
                    )
                    return self._abstain(
                        run_id=run_id,
                        request=request,
                        reason=detail,
                        checks=checks,
                        metrics=metrics,
                        start_time=start_time,
                    )
                except SandboxEvalError as exc:
                    math_eval_error = f"Sandbox rejected {step_id} ({expression!r}): {exc}"
                    break
                prior_math_results[step.step_id] = step.result
                if _is_constant_only_expression(expression):
                    noop_math_steps.append(step)
                else:
                    tracked_math_step_ids.add(step.step_id)
                    math_trace.append(step)
                    math_step_aliases.append(aliases)

            if math_eval_error is not None:
                fail_check = VerificationCheck(
                    stage="deterministic",
                    check_name="math_sandbox",
                    passed=False,
                    detail=math_eval_error,
                )
                if attempt + 1 < max_attempts:
                    last_failure_checks = [fail_check]
                    last_failure_reason = math_eval_error
                    current_prompt = _build_repair_prompt(
                        base_prompt,
                        raw_llm,
                        f"math_sandbox: {math_eval_error}",
                        extra_guidance=(
                            "Every math_calls expression MUST be valid Python arithmetic using "
                            "numeric literals (for example '(40540 / 77728) * 100') or valid "
                            "snake_case variable names with NO spaces. Every value in inputs MUST "
                            "be a single number (NEVER a formula string like '(850 + 910) / 2' — "
                            "put formulas in expression or a prior math_1 step). Never write prose "
                            "labels like 'Operating Income / Revenue'."
                        ),
                    )
                    continue
                checks.append(fail_check)
                return self._abstain(
                    run_id=run_id,
                    request=request,
                    reason=math_eval_error,
                    checks=checks,
                    metrics=metrics,
                    start_time=start_time,
                )

            # 4. Resolve citations deterministically from indexed line_ids,
            #    citations[].line_id, or legacy citations[].chunk_id + quote.
            raw_line_ids = payload.get("line_ids")
            raw_citations = payload.get("citations") or []
            citations = []
            if not isinstance(raw_citations, list):
                raw_citations = []

            missing_chunk_ids: list[str] = []
            chunk_id_by_cit_id: dict[str, str] = {}
            seen_cit_keys: dict[tuple[str, int, str], str] = {}
            line_id_to_cit_id: dict[str, str] = {}

            def _register_citation(
                *,
                resolved_chunk_id: str,
                chunk: dict[str, Any],
                quote: str,
                line_id: str | None = None,
            ) -> str:
                doc_id = str(chunk["doc_id"])
                page = int(chunk["page"])
                dedupe_key = (doc_id, page, quote)
                existing_id = seen_cit_keys.get(dedupe_key)
                if existing_id is not None:
                    if line_id is not None:
                        line_id_to_cit_id[line_id] = existing_id
                    return existing_id
                cit_id = f"cit_{len(citations) + 1}"
                seen_cit_keys[dedupe_key] = cit_id
                chunk_id_by_cit_id[cit_id] = resolved_chunk_id
                if line_id is not None:
                    line_id_to_cit_id[line_id] = cit_id
                source_type = _resolve_source_type(chunk.get("source_type"))
                citations.append(
                    Citation(
                        citation_id=cit_id,
                        doc_id=doc_id,
                        filename=str(chunk.get("filename") or ""),
                        company=str(chunk.get("company") or ""),
                        fiscal_year=int(chunk.get("fiscal_year") or 0),
                        page=page,
                        section=str(chunk.get("section") or ""),
                        source_type=source_type,
                        confidence=_resolve_confidence(chunk.get("confidence"), source_type),
                        unit_scale=str(chunk.get("unit_scale") or "unknown"),
                        quote=quote,
                        bbox=[float(x) for x in (chunk.get("bbox") or [])],
                    )
                )
                return cit_id

            def _resolve_line_id_entry(raw_entry: Any) -> None:
                norm_lid = _normalize_line_id(raw_entry)
                if not norm_lid or norm_lid not in lines_by_id:
                    missing_chunk_ids.append(f"unknown_line:{norm_lid or raw_entry}")
                    return
                resolved_chunk_id, exact_slice = lines_by_id[norm_lid]
                chunk = chunks_by_id.get(resolved_chunk_id)
                if chunk is None:
                    missing_chunk_ids.append(f"unknown_line:{norm_lid}")
                    return
                quote = _trim_verbatim_quote(exact_slice)
                _register_citation(
                    resolved_chunk_id=resolved_chunk_id,
                    chunk=chunk,
                    quote=quote,
                    line_id=norm_lid,
                )

            if raw_line_ids is not None:
                if isinstance(raw_line_ids, list):
                    for entry in raw_line_ids:
                        _resolve_line_id_entry(entry)
                else:
                    missing_chunk_ids.append(f"unknown_line:{raw_line_ids}")

            # Auto-resolve valid inline [L#] markers and [L1-L5] ranges present in prose
            # when every spanned line exists in lines_by_id; nonexistent IDs still fail closed.
            raw_answer_preview = payload.get("answer")
            if isinstance(raw_answer_preview, str) and lines_by_id:
                for range_match in _INLINE_LINE_RANGE_RE.finditer(raw_answer_preview):
                    start_lid = range_match.group(1).upper()
                    end_lid = range_match.group(2).upper()
                    if start_lid not in lines_by_id or end_lid not in lines_by_id:
                        continue
                    start_num = int(start_lid[1:])
                    end_num = int(end_lid[1:])
                    if end_num < start_num or (end_num - start_num) > 60:
                        continue
                    span_lids = [f"L{num}" for num in range(start_num, end_num + 1)]
                    if not all(lid in lines_by_id for lid in span_lids):
                        continue
                    for lid in span_lids:
                        if lid not in line_id_to_cit_id:
                            _resolve_line_id_entry(lid)
                for inline_match in _INLINE_LINE_MARKER_RE.finditer(raw_answer_preview):
                    for tok in inline_match.group(1).split(","):
                        norm_lid = tok.strip().upper()
                        if norm_lid in lines_by_id and norm_lid not in line_id_to_cit_id:
                            _resolve_line_id_entry(norm_lid)

            for idx, raw_cit in enumerate(raw_citations, start=1):
                if not isinstance(raw_cit, dict):
                    missing_chunk_ids.append(f"invalid_cit_{idx}")
                    continue
                if raw_cit.get("line_id") is not None and str(raw_cit.get("line_id")).strip():
                    _resolve_line_id_entry(raw_cit.get("line_id"))
                    continue

                raw_ref = str(raw_cit.get("chunk_id") or "").strip()
                resolved_chunk_id = (
                    raw_ref
                    if raw_ref in chunks_by_id
                    else handle_to_chunk_id.get(raw_ref.upper(), raw_ref)
                )
                chunk = chunks_by_id.get(resolved_chunk_id)
                if chunk is None:
                    missing_chunk_ids.append(raw_ref or f"empty_chunk_id_{idx}")
                    continue

                quote = str(raw_cit.get("quote") or "")
                norm_quote = _normalize_text(quote)
                resolved_ev = evidence_by_id[resolved_chunk_id]
                if len(quote.strip()) >= 8 and not _quote_matches_chunk(
                    norm_quote, quote, resolved_ev
                ):
                    for ev_chunk in evidence:
                        if ev_chunk.chunk_id == resolved_chunk_id:
                            continue
                        if _quote_matches_chunk(norm_quote, quote, ev_chunk):
                            resolved_chunk_id = ev_chunk.chunk_id
                            chunk = chunks_by_id[resolved_chunk_id]
                            break

                _register_citation(
                    resolved_chunk_id=resolved_chunk_id,
                    chunk=chunk,
                    quote=quote,
                )

            if missing_chunk_ids:
                has_unknown_lines = any(m.startswith("unknown_line:") for m in missing_chunk_ids)
                if has_unknown_lines:
                    valid_lids = ", ".join(lines_by_id.keys())
                    detail = (
                        f"Citation referenced unknown line_id(s) / chunk_id(s): "
                        f"{', '.join(missing_chunk_ids)}. Valid line_ids: {valid_lids}."
                    )
                else:
                    valid_ids = ", ".join(sorted(chunks_by_id.keys()))
                    detail = (
                        f"Citation referenced unknown chunk_id(s): {', '.join(missing_chunk_ids)}. "
                        f"Valid chunk_ids: {valid_ids}."
                    )
                fail_check = VerificationCheck(
                    stage="deterministic",
                    check_name="citation_existence",
                    passed=False,
                    detail=detail,
                )
                if attempt + 1 < max_attempts:
                    last_failure_checks = [fail_check]
                    last_failure_reason = detail
                    extra_guidance = _build_stage1_repair_guidance(
                        [fail_check], citations, chunk_id_by_cit_id
                    )
                    current_prompt = _build_repair_prompt(
                        base_prompt,
                        raw_llm,
                        f"citation_existence: {detail}",
                        extra_guidance=extra_guidance,
                    )
                    continue
                checks.append(fail_check)
                return self._abstain(
                    run_id=run_id,
                    request=request,
                    reason=detail,
                    checks=checks,
                    metrics=metrics,
                    start_time=start_time,
                )

            # 4b. Prune redundant header-only citations when a chunk already has substantive citations
            if len(citations) >= 3:
                cits_by_chunk: dict[str, list[Citation]] = {}
                for cit in citations:
                    cits_by_chunk.setdefault(chunk_id_by_cit_id[cit.citation_id], []).append(cit)
                drop_cit_ids: set[str] = set()
                fallback_cit_by_chunk: dict[str, str] = {}
                for cid, chunk_cits in cits_by_chunk.items():
                    if len(chunk_cits) < 3:
                        continue
                    substantive = [c for c in chunk_cits if not _is_header_only_quote(c.quote)]
                    if not substantive:
                        continue
                    fallback_cit_by_chunk[cid] = substantive[0].citation_id
                    for c in chunk_cits:
                        if _is_header_only_quote(c.quote):
                            drop_cit_ids.add(c.citation_id)
                if drop_cit_ids:
                    old_to_new: dict[str, str] = {}
                    kept_citations: list[Citation] = []
                    new_chunk_id_by_cit_id: dict[str, str] = {}
                    for cit in citations:
                        if cit.citation_id in drop_cit_ids:
                            continue
                        new_id = f"cit_{len(kept_citations) + 1}"
                        old_to_new[cit.citation_id] = new_id
                        new_chunk_id_by_cit_id[new_id] = chunk_id_by_cit_id[cit.citation_id]
                        kept_citations.append(cit.model_copy(update={"citation_id": new_id}))
                    new_line_id_to_cit_id: dict[str, str] = {}
                    for lid, old_cid in line_id_to_cit_id.items():
                        if old_cid in old_to_new:
                            new_line_id_to_cit_id[lid] = old_to_new[old_cid]
                        else:
                            chunk_key = chunk_id_by_cit_id.get(old_cid, "")
                            fallback_old = fallback_cit_by_chunk.get(chunk_key)
                            if fallback_old and fallback_old in old_to_new:
                                new_line_id_to_cit_id[lid] = old_to_new[fallback_old]
                    citations = kept_citations
                    chunk_id_by_cit_id = new_chunk_id_by_cit_id
                    line_id_to_cit_id = new_line_id_to_cit_id

            # 5. Validate answer format (must be prose, never dict/list/JSON object)
            raw_answer = payload.get("answer")
            if isinstance(raw_answer, (dict, list)) or (
                isinstance(raw_answer, str) and is_raw_dict_answer(raw_answer)
            ):
                detail = (
                    'The "answer" field must be clear human-readable English prose with metric '
                    "labels, fiscal years, and units — NEVER a JSON object, Python dict, or list."
                )
                fail_check = VerificationCheck(
                    stage="deterministic",
                    check_name="answer_format",
                    passed=False,
                    detail=detail,
                )
                if attempt + 1 < max_attempts:
                    last_failure_checks = [fail_check]
                    last_failure_reason = detail
                    current_prompt = _build_repair_prompt(
                        base_prompt,
                        raw_llm,
                        f"answer_format: {detail}",
                        extra_guidance=(
                            'Rewrite "answer" as plain English prose with metric labels, '
                            "fiscal years, and units — NEVER return a dict, JSON object, or list."
                        ),
                    )
                    continue
                checks.append(fail_check)
                return self._abstain(
                    run_id=run_id,
                    request=request,
                    reason=detail,
                    checks=checks,
                    metrics=metrics,
                    start_time=start_time,
                )

            # Render final draft answer (substitute {{step_id}} or run second formatting pass)
            answer = str(raw_answer or "").strip()
            raw_mermaid = (
                payload.get("mermaid")
                or payload.get("diagram")
                or payload.get("mermaid_diagram")
            )
            if isinstance(raw_mermaid, str) and raw_mermaid.strip() and "```mermaid" not in answer.lower():
                normalized_mermaid = _normalize_mermaid_block(raw_mermaid)
                if normalized_mermaid:
                    answer = f"{answer}\n\n```mermaid\n{normalized_mermaid}\n```".strip()
            if diagram_requested and "```mermaid" not in answer.lower():
                detail = (
                    'User requested a Mermaid diagram, but no valid "mermaid" flowchart field '
                    "was included in the JSON response."
                )
                fail_check = VerificationCheck(
                    stage="deterministic",
                    check_name="diagram_output",
                    passed=False,
                    detail=detail,
                )
                if attempt + 1 < max_attempts:
                    last_failure_checks = [fail_check]
                    last_failure_reason = detail
                    current_prompt = _build_repair_prompt(
                        base_prompt,
                        raw_llm,
                        f"diagram_output: {detail}",
                        extra_guidance=(
                            'Include a separate JSON field "mermaid" starting with "flowchart LR" '
                            "covering every branch requested by the user using only cited evidence."
                        ),
                    )
                    continue
                checks.append(fail_check)
                return self._abstain(
                    run_id=run_id,
                    request=request,
                    reason=detail,
                    checks=checks,
                    metrics=metrics,
                    start_time=start_time,
                )
            all_math_steps = math_trace + noop_math_steps
            if all_math_steps and answer:
                answer = _substitute_math_placeholders(answer, all_math_steps)
            elif math_trace:
                math_summary = json.dumps([s.model_dump() for s in math_trace])
                fmt_prompt = (
                    f"QUESTION:\n{effective_question}\n\n"
                    f"VERIFIED MATH RESULTS:\n{math_summary}\n\n"
                    f"CITATIONS:\n{json.dumps([c.model_dump() for c in citations])}\n\n"
                    "Write a concise factual answer using ONLY the verified numbers and citing [cit_1] etc."
                )
                try:
                    answer = complete_with_options(
                        self.llm_client.complete,
                        fmt_prompt,
                        system_prompt=_FORMAT_SYSTEM_PROMPT,
                        model=request.model,
                    ).strip()
                except Exception as exc:
                    checks.append(
                        VerificationCheck(
                            stage="deterministic",
                            check_name="llm_error",
                            passed=False,
                            detail=f"Failed to format final answer after math sandbox: {exc}",
                        )
                    )
                    return self._abstain(
                        run_id=run_id,
                        request=request,
                        reason=f"llm_error: Answer formatting failed: {exc}",
                        checks=checks,
                        metrics=metrics,
                        start_time=start_time,
                    )
            else:
                answer = _STRAY_PLACEHOLDER_RE.sub("", answer).strip()

            def _replace_line_range(match: re.Match[str]) -> str:
                start_lid = match.group(1).upper()
                end_lid = match.group(2).upper()
                if start_lid not in lines_by_id or end_lid not in lines_by_id:
                    return match.group(0)
                start_num = int(start_lid[1:])
                end_num = int(end_lid[1:])
                if end_num < start_num or (end_num - start_num) > 60:
                    return match.group(0)
                span_lids = [f"L{num}" for num in range(start_num, end_num + 1)]
                if not all(lid in line_id_to_cit_id for lid in span_lids):
                    return match.group(0)
                cids = list(dict.fromkeys(line_id_to_cit_id[lid] for lid in span_lids))
                return " ".join(f"[{cid}]" for cid in cids)

            answer = _INLINE_LINE_RANGE_RE.sub(_replace_line_range, answer)
            answer = _replace_inline_line_markers(answer, line_id_to_cit_id)
            unresolved_markers = [
                *_INLINE_LINE_MARKER_RE.findall(answer),
                *(f"{m.group(1)}-{m.group(2)}" for m in _INLINE_LINE_RANGE_RE.finditer(answer)),
            ]
            if unresolved_markers:
                detail = (
                    "Answer contains unresolved evidence line marker(s) not backed by "
                    f"verified citations: {', '.join(f'[{m}]' for m in unresolved_markers)}"
                )
                fail_check = VerificationCheck(
                    stage="deterministic",
                    check_name="citation_existence",
                    passed=False,
                    detail=detail,
                )
                if attempt + 1 < max_attempts:
                    last_failure_checks = [fail_check]
                    last_failure_reason = detail
                    current_prompt = _build_repair_prompt(
                        base_prompt,
                        raw_llm,
                        f"citation_existence: {detail}",
                        extra_guidance=(
                            "Use ONLY valid [L#] line IDs present in EVIDENCE CHUNKS and list "
                            'every cited line ID in "line_ids".'
                        ),
                    )
                    continue
                checks.append(fail_check)
                return self._abstain(
                    run_id=run_id,
                    request=request,
                    reason=detail,
                    checks=checks,
                    metrics=metrics,
                    start_time=start_time,
                )

            if _is_self_refusal_answer(answer, math_trace):
                checks.append(
                    VerificationCheck(
                        stage="deterministic",
                        check_name="evidence_coverage",
                        passed=False,
                        detail=answer,
                    )
                )
                return self._abstain(
                    run_id=run_id,
                    request=request,
                    reason=answer,
                    checks=checks,
                    metrics=metrics,
                    start_time=start_time,
                )

            # 6. Stage-1 Deterministic Verification Gate
            verified_math = [
                VerifiedMathResult(
                    step_id=step.step_id,
                    result=step.result,
                    unit=step.unit,
                    sandbox_verified=step.sandbox_verified,
                    expression=step.expression,
                    inputs={**step.inputs, **aliases},
                )
                for step, aliases in zip(math_trace, math_step_aliases)
            ]
            stage1 = verify_stage1(
                answer=answer,
                citations=citations,
                evidence=evidence,
                math_steps=verified_math,
                question=effective_question,
                constants_question=request.question,
                citation_chunk_ids=chunk_id_by_cit_id,
            )
            if stage1.passed:
                # 7. Stage-2 Entailment Verification Gate (when strict_mode=True)
                if not request.strict_mode:
                    checks.extend(stage1.checks)
                    break

                stage2_check = verify_stage2_entailment(
                    answer=answer,
                    citations=citations,
                    evidence=evidence,
                    llm_client=self.llm_client,
                    math_trace=math_trace,
                    question=effective_question,
                    model=request.model,
                )
                if stage2_check.passed:
                    checks.extend(stage1.checks)
                    checks.append(stage2_check)
                    break

                if attempt + 1 < max_attempts:
                    last_failure_checks = [*stage1.checks, stage2_check]
                    last_failure_reason = f"claim_support: {stage2_check.detail}"
                    current_prompt = _build_repair_prompt(
                        base_prompt,
                        raw_llm,
                        last_failure_reason,
                        extra_guidance=(
                            "Revise your answer so EVERY date, section title, and factual statement "
                            "matches the cited [L#] evidence verbatim without adding unsupported details. "
                            "Cite only the 2 to 10 most relevant [L#] lines."
                        ),
                    )
                    continue

                checks.extend(stage1.checks)
                checks.append(stage2_check)
                return self._abstain(
                    run_id=run_id,
                    request=request,
                    reason=f"claim_support: {stage2_check.detail}",
                    checks=checks,
                    metrics=metrics,
                    start_time=start_time,
                )

            failed_check_names = {c.check_name for c in stage1.checks if not c.passed}
            can_retry = (
                attempt + 1 < max_attempts
                and bool(failed_check_names)
                and failed_check_names.issubset(_REPAIRABLE_STAGE1_CHECKS)
            )
            if can_retry:
                last_failure_checks = list(stage1.checks)
                last_failure_reason = (
                    stage1.abstention_reason or "Stage-1 deterministic verification failed."
                )
                extra_guidance = _build_stage1_repair_guidance(
                    stage1.checks, citations, chunk_id_by_cit_id
                )
                if "numeric_grounding" in failed_check_names:
                    matching_lids = _find_uncited_lines_for_ungrounded(
                        stage1.checks, lines_by_id, chunks_by_id
                    )
                    if matching_lids:
                        lids_str = ", ".join(matching_lids)
                        extra_guidance = (
                            f"The flagged number(s) are RAW PRINTED FIGURES in evidence line(s) "
                            f"{lids_str} — NOT calculated numbers. Add {lids_str} to \"line_ids\" "
                            f"and cite [{matching_lids[0]}] inline in \"answer\". "
                            "Do NOT put raw printed numbers into math_calls."
                        )
                    elif not math_trace:
                        extra_guidance = (
                            f"{extra_guidance} "
                            "You wrote calculated number(s) in prose while math_calls was empty. "
                            "Move EVERY sum, difference, ratio, or percentage into math_calls using "
                            "raw evidence numbers as operands, and reference each verified result as "
                            "{{math_1}}, {{math_2}}, {{math_3}} in answer."
                        ).strip()
                current_prompt = _build_repair_prompt(
                    base_prompt,
                    raw_llm,
                    last_failure_reason,
                    extra_guidance=extra_guidance,
                )
                continue

            checks.extend(stage1.checks)
            return self._abstain(
                run_id=run_id,
                request=request,
                reason=stage1.abstention_reason or "Stage-1 deterministic verification failed.",
                checks=checks,
                metrics=metrics,
                start_time=start_time,
            )

        # 8. Verified response + audit log persistence
        metrics.latency_ms = max(0, int(round((time.perf_counter() - start_time) * 1000)))
        response = QueryResponse(
            run_id=run_id,
            verdict="VERIFIED",
            answer=answer,
            abstention_reason=None,
            citations=citations,
            math_trace=math_trace,
            verification=VerificationSummary(passed=True, checks=checks),
            metrics=metrics,
        )
        self.store.save_audit_log(
            run_id=run_id,
            question=request.question,
            filters=request.filters.model_dump(
                exclude={"workspace_id"} if request.filters.workspace_id is None else None,
            ),
            verdict=response.verdict,
            response=response.model_dump(),
            latency_ms=metrics.latency_ms,
        )
        return response
