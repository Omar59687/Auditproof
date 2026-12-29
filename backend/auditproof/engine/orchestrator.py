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
    verify_stage1,
)
from auditproof.verifier.entailment import parse_llm_json, verify_stage2_entailment

ABSTENTION_ANSWER = "Insufficient verified evidence to answer this question reliably."

QueryRoute = Literal["QUANT", "NARRATIVE", "MIXED"]

_VALID_SOURCE_TYPES = frozenset({"text", "table", "ocr", "chart_vlm"})
_VALID_CONFIDENCE_TAGS = frozenset({"EXTRACTED", "INFERRED", "AMBIGUOUS"})

_NOTE_REF_RE = re.compile(r"\bNote\s+(\d+)\b", re.IGNORECASE)
_REFERENCE_PREFIX_RE = re.compile(r"(?:\bsee|\bin|\bper|\bto|\bof|\bunder)\s+$", re.IGNORECASE)

_QUANT_TERMS = re.compile(
    r"\b(?:revenue|sales|income|margin|growth|yoy|cagr|ratio|eps|debt|assets|"
    r"liabilities|cash|equity|operating|gross|net|percent|million|billion|"
    r"thousand|dollar|total|how much|change|compare|maturing|maturity|fy\d{4})\b|%|[$]",
    re.IGNORECASE,
)
_NARRATIVE_TERMS = re.compile(
    r"\b(?:risk|strategy|why|describe|explain|policy|litigation|regulation|"
    r"outlook|business|driver|factor|overview|contingent|summary|disruption)\b",
    re.IGNORECASE,
)

_MAX_EVIDENCE_CHARS = 10000
_MAX_SINGLE_CHUNK_CHARS = 4000
_MAX_CITATION_QUOTE_CHARS = 300
_REPAIRABLE_STAGE1_CHECKS = frozenset(
    {"citation_existence", "evidence_coverage", "numeric_grounding"}
)

_MD_SEPARATOR_ROW_RE = re.compile(r"^[\s|:\-]+$")
_NUMERIC_VALUE_TOKEN = (
    r"(?:\$?\s*\(\s*\d[\d,]*(?:\.\d+)?\s*%?\s*\)|[+-]?\$?\s*\d[\d,]*(?:\.\d+)?%?|[—–\-])"
)
_NUMERIC_ONLY_LINE_RE = re.compile(
    rf"^\s*{_NUMERIC_VALUE_TOKEN}(?:\s+{_NUMERIC_VALUE_TOKEN})*\s*$"
)
_INLINE_LINE_MARKER_RE = re.compile(r"\[(L\d+(?:\s*,\s*L\d+)*)\]", re.IGNORECASE)

_ORCHESTRATOR_SYSTEM_PROMPT = (
    "You are AuditProof, a strict financial and document audit assistant. "
    "Answer ONLY using the provided evidence chunks. NEVER do mental math—for EVERY "
    "derived figure (sum, difference, EBITDA, ratio, margin, percentage, growth rate), "
    "emit an entry in `math_calls` whose `expression` is valid Python arithmetic using "
    "numeric literals or snake_case identifiers (NEVER English phrases with spaces!) and "
    "helpers `abs`, `round`, `min`, `max`, `sum`, `yoy_growth(current, previous)`, "
    "`margin(part, whole)`, `ratio(num, den)`, `cagr(start, end, periods)` — e.g. "
    "`11512 + 2763 - 5207` — and insert its result with `{{math_1}}` in `answer` rather "
    "than typing it as mental math.\n"
    'Cite evidence by listing the numbered `[L#]` tags shown in `EVIDENCE CHUNKS` inside '
    '`"line_ids": ["L2", "L5"]` and placing matching `[L2]` markers in `answer` — do NOT '
    "hand-copy verbatim quotes unless using legacy `citations` (5 to 25 words exact verbatim "
    "substring from one chunk). Put every calculation in `math_calls`.\n"
    "NEVER write intermediate calculated numbers in prose unless they are produced by "
    "their own math_calls entry (or write only raw cited numbers and the final `{{math_1}}`).\n"
    "Leave math_calls as an empty list [] whenever no arithmetic calculation is needed "
    "(such as qualitative questions or direct single-number lookups), and NEVER write "
    "`{{step_id}}` or `{{math_1}}` in `answer` when `math_calls` is empty. NEVER put strings, "
    "lists of text, or set() inside math_calls; use simple arithmetic operators (+, -, *, /) "
    "for sums and differences.\n"
    "If the evidence explicitly confirms a negative or not material conclusion "
    "(for example, management discloses that legal proceedings will not have a material "
    "adverse effect), write a complete factual sentence answering No with `[L#]` citations — "
    "do NOT abstain. "
    'Return `{"abstain": true, "reason": "..."}` ONLY when the requested company, fiscal year, '
    "geography, or metric is genuinely absent or undisclosed in the evidence.\n"
    "Unit-scale conversion: ALWAYS check each evidence chunk's `unit_scale` header "
    "(e.g. `thousands`, `millions`, `billions`). If the question asks for a DIFFERENT unit "
    "scale than the source table (for example, the table is in `thousands` and the question "
    "asks for `millions` or `billions`), convert the raw figure via `math_calls` "
    "(e.g. `381603 / 1000`) instead of attaching the requested unit label to the unconverted "
    "raw number.\n"
    "Math operand grounding: Every number used inside `math_calls` MUST come directly from "
    "the `[L#]` lines you cite in `line_ids` (never invent numbers or cite only a table title "
    "without citing the rows containing the numbers).\n"
    "Complete table checks & metric applicability: When asked whether any segments/categories "
    "exceed a threshold, evaluate ALL segments/categories in the table. When asked for a "
    "standard financial ratio (e.g. quick ratio, ROA, inventory turnover), compute it via "
    "`math_calls` from the financial statement line items unless the company's reported income "
    "statement structure genuinely does not use that metric (e.g. financial institutions "
    "without gross profit/operating income), in which case state that clearly with `[L#]` "
    "citations.\n"
    "NEVER abstain just because a derived financial ratio or margin name (such as quick ratio, "
    "ROA, inventory turnover, gross margin, or operating margin) is not printed as a labeled "
    "row—if its underlying line items ARE present in the financial statements, ALWAYS compute it "
    "via math_calls and cite the component [L#] rows. Put only ONE simple arithmetic expression "
    "per math_calls step (never combine two expressions with 'and' or commas).\n"
    "When abstaining, respond ONLY with:\n"
    '{"abstain": true, "reason": "..."}\n'
    "Otherwise respond ONLY with valid JSON:\n"
    '{"answer": "Complete factual answer with [L1].", '
    '"line_ids": ["L1"], '
    '"math_calls": [{"step_id": "math_1", "description": "...", '
    '"expression": "11512 + 2763 - 5207", "inputs": {}, "unit": "millions"}]}'
)

_FORMAT_SYSTEM_PROMPT = (
    "You are AuditProof. Write a concise factual answer grounded strictly in the provided "
    "evidence and exact Python-computed math results. Do not invent any new numbers."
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


class QueryRequest(BaseModel):
    question: str = Field(min_length=1)
    filters: QueryFilters = Field(default_factory=QueryFilters)
    strict_mode: bool = True


class VerificationSummary(BaseModel):
    passed: bool
    checks: list[VerificationCheck] = Field(default_factory=list)


class QueryMetrics(BaseModel):
    query_route: QueryRoute
    retrieval_hops: int
    latency_ms: int
    model: str


class QueryResponse(BaseModel):
    run_id: str
    verdict: Verdict
    answer: str
    abstention_reason: str | None = None
    citations: list[Citation] = Field(default_factory=list)
    math_trace: list[MathStep] = Field(default_factory=list)
    verification: VerificationSummary
    metrics: QueryMetrics


def _classify_query_route(question: str) -> QueryRoute:
    has_quant = bool(_QUANT_TERMS.search(question))
    has_narrative = bool(_NARRATIVE_TERMS.search(question))
    if has_quant and has_narrative:
        return "MIXED"
    if has_quant:
        return "QUANT"
    if has_narrative:
        return "NARRATIVE"
    return "MIXED"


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
    if step.unit == "%" and (step.result == 0.0 or abs(step.result) >= 0.01):
        num_str = f"{step.result:.2f}"
    else:
        num_str = f"{step.result:g}"

    if not include_unit or not step.unit:
        return num_str
    if step.unit == "%":
        return f"{num_str}%"
    return f"{num_str} {step.unit}"


_STRAY_PLACEHOLDER_RE = re.compile(r"\s*\{\{\s*[a-zA-Z0-9_]+\s*\}\}")
_EXPR_PLACEHOLDER_RE = re.compile(r"\{\{\s*([a-zA-Z_][a-zA-Z0-9_]*)\s*\}\}")

_SELF_REFUSAL_RE = re.compile(
    r"(?:"
    r"\b(?:does|do)\s+not\s+(?:provide|contain|report|mention|include|disclose)\b"
    r"|\b(?:is|are)\s+not\s+(?:disclosed|provided|available|reported|mentioned|specified)\b"
    r"|\bnot\s+explicitly\s+(?:provided|disclosed|reported)\b"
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


def _unwrap_expr_placeholders(expression: str) -> str:
    return _EXPR_PLACEHOLDER_RE.sub(r"\1", expression)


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
            escaped_unit = r"\s+".join(re.escape(part) for part in unit_text.split())
            if unit_text[-1].isalnum() or unit_text[-1] == "_":
                escaped_unit = rf"{escaped_unit}\b"
            pattern = re.compile(
                rf"{placeholder_pat}(?=(\s*{escaped_unit})?)",
                re.IGNORECASE,
            )

            def _replace(match: re.Match[str], _step: MathStep = step) -> str:
                has_trailing_unit = match.group(1) is not None
                return _format_math_value(_step, include_unit=not has_trailing_unit)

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
    val = str(raw or "").upper().strip()
    if val in _VALID_CONFIDENCE_TAGS:
        return val  # type: ignore[return-value]
    return "INFERRED" if source_type == "chart_vlm" else "EXTRACTED"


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
        # Group short label lines with up to 4 immediately following numeric/currency-only lines
        # (handles borderless SEC statements such as 3M p.58 PP&E rows).
        if not _is_numeric_only_line(text) and len(text) <= 100:
            j = i + 1
            added = 0
            while j < n and added < 4 and _is_numeric_only_line(raw_lines[j][2]):
                group_end = raw_lines[j][1]
                j += 1
                added += 1
            if added > 0:
                exact = content[group_start:group_end].strip()
                display = " ".join(exact.split())
                result.append((f"L{idx}", exact, display))
                idx += 1
                i = j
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
        if blocks and avail_content < 200:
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
        if truncated and chunk_chars + len("\n...[truncated]") <= avail_content:
            rendered_lines.append("...[truncated]")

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
            if blocks and avail_content < 200:
                break
            content = _truncate_text(content, avail_content)

        block = f"{header}{content}"
        blocks.append(block)
        used_chars += sep_len + len(block)

    return "\n\n".join(blocks)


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
            if "math operand" in check.detail.lower():
                lines.append(
                    "Every numeric operand inside math_calls MUST appear in the [L#] lines you list "
                    "in line_ids — cite the exact data rows, not just table headers."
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


def _merge_math_inputs(
    prior_math_results: dict[str, float],
    sanitized_inputs: dict[str, Any],
) -> dict[str, Any]:
    """Merge verified prior math results with sanitized step inputs without clobbering."""
    merged: dict[str, Any] = dict(prior_math_results)
    for k, v in sanitized_inputs.items():
        if isinstance(v, str):
            ref = _unwrap_expr_placeholders(v).strip()
            if ref in prior_math_results:
                merged[k] = prior_math_results[ref]
                continue
            if k in prior_math_results:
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
        self.max_repair_attempts = max(0, int(max_repair_attempts))

    def _default_retrieve(
        self,
        query: str,
        *,
        company: str | None = None,
        fiscal_years: list[int] | None = None,
        doc_ids: list[str] | None = None,
        limit: int = 8,
    ) -> list[dict[str, Any]]:
        return self.store.search_bm25(
            query,
            company=company,
            fiscal_years=fiscal_years,
            doc_ids=doc_ids,
            limit=limit,
        )

    def _retrieve_with_footnote_hops(
        self,
        request: QueryRequest,
        *,
        limit: int = 8,
        scan_top_n: int = 4,
        max_note_refs: int = 2,
        note_limit: int = 2,
    ) -> tuple[list[dict[str, Any]], int]:
        company = request.filters.company
        fiscal_years = request.filters.fiscal_years or None
        doc_ids = request.filters.doc_ids or None

        initial = self._retriever_fn(
            request.question,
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
        query_route: QueryRoute,
        retrieval_hops: int,
        start_time: float,
    ) -> QueryResponse:
        latency_ms = max(0, int(round((time.perf_counter() - start_time) * 1000)))
        response = QueryResponse(
            run_id=run_id,
            verdict="ABSTAINED",
            answer=ABSTENTION_ANSWER,
            abstention_reason=reason,
            citations=[],
            math_trace=[],
            verification=VerificationSummary(passed=False, checks=checks),
            metrics=QueryMetrics(
                query_route=query_route,
                retrieval_hops=retrieval_hops,
                latency_ms=latency_ms,
                model=_model_name(self.llm_client),
            ),
        )
        self.store.save_audit_log(
            run_id=run_id,
            question=request.question,
            filters=request.filters.model_dump(),
            verdict=response.verdict,
            response=response.model_dump(),
            latency_ms=latency_ms,
        )
        return response

    def run(self, request: QueryRequest) -> QueryResponse:
        start_time = time.perf_counter()
        run_id = _new_run_id()
        query_route = _classify_query_route(request.question)
        checks: list[VerificationCheck] = []

        # 1. Retrieval + iterative footnote hops
        retrieved_chunks, retrieval_hops = self._retrieve_with_footnote_hops(request)
        if not retrieved_chunks:
            checks.append(
                VerificationCheck(
                    stage="deterministic",
                    check_name="evidence_coverage",
                    passed=False,
                    detail="No matching evidence chunks were retrieved for the query and filters.",
                )
            )
            return self._abstain(
                run_id=run_id,
                request=request,
                reason="No matching evidence chunks found in indexed filings.",
                checks=checks,
                query_route=query_route,
                retrieval_hops=retrieval_hops,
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
        base_prompt = (
            f"QUESTION:\n{request.question}\n\n"
            f"EVIDENCE CHUNKS:\n{evidence_text}\n\n"
            "REMINDER — Answer ONLY the question above using valid JSON:"
        )

        max_attempts = 1 + self.max_repair_attempts
        current_prompt = base_prompt
        last_failure_checks: list[VerificationCheck] = []
        last_failure_reason = ""
        answer = ""
        citations: list[Citation] = []
        math_trace: list[MathStep] = []

        for attempt in range(max_attempts):
            try:
                try:
                    raw_llm = self.llm_client.complete(
                        current_prompt,
                        system_prompt=_ORCHESTRATOR_SYSTEM_PROMPT,
                        temperature=0.0,
                        json_mode=True,
                    )
                except TypeError:
                    raw_llm = self.llm_client.complete(
                        current_prompt,
                        system_prompt=_ORCHESTRATOR_SYSTEM_PROMPT,
                        temperature=0.0,
                    )
                payload = parse_llm_json(raw_llm)
            except (IndexError, StopIteration, ValueError) as exc:
                if attempt > 0:
                    return self._abstain(
                        run_id=run_id,
                        request=request,
                        reason=last_failure_reason,
                        checks=last_failure_checks,
                        query_route=query_route,
                        retrieval_hops=retrieval_hops,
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
                    query_route=query_route,
                    retrieval_hops=retrieval_hops,
                    start_time=start_time,
                )

            except Exception as exc:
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
                    query_route=query_route,
                    retrieval_hops=retrieval_hops,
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
                    query_route=query_route,
                    retrieval_hops=retrieval_hops,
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
                    query_route=query_route,
                    retrieval_hops=retrieval_hops,
                    start_time=start_time,
                )

            math_trace = []
            prior_math_results: dict[str, float] = {}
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
                        query_route=query_route,
                        retrieval_hops=retrieval_hops,
                        start_time=start_time,
                    )
                step_id = str(call.get("step_id") or f"math_{idx}")
                expression = _unwrap_expr_placeholders(str(call.get("expression") or ""))
                sanitized_inputs = _sanitize_math_inputs(expression, call.get("inputs"))
                inputs = _merge_math_inputs(prior_math_results, sanitized_inputs)
                description = str(call.get("description") or "")
                unit = str(call.get("unit") or "")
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
                        query_route=query_route,
                        retrieval_hops=retrieval_hops,
                        start_time=start_time,
                    )
                except SandboxEvalError as exc:
                    math_eval_error = f"Sandbox rejected {step_id} ({expression!r}): {exc}"
                    break
                prior_math_results[step.step_id] = step.result
                math_trace.append(step)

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
                        base_prompt, raw_llm, f"math_sandbox: {math_eval_error}"
                    )
                    continue
                checks.append(fail_check)
                return self._abstain(
                    run_id=run_id,
                    request=request,
                    reason=math_eval_error,
                    checks=checks,
                    query_route=query_route,
                    retrieval_hops=retrieval_hops,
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
                    query_route=query_route,
                    retrieval_hops=retrieval_hops,
                    start_time=start_time,
                )

            # 5. Render final draft answer (substitute {{step_id}} or run second formatting pass)
            answer = str(payload.get("answer") or "").strip()
            if math_trace:
                if answer:
                    answer = _substitute_math_placeholders(answer, math_trace)
                else:
                    math_summary = json.dumps([s.model_dump() for s in math_trace])
                    fmt_prompt = (
                        f"QUESTION:\n{request.question}\n\n"
                        f"VERIFIED MATH RESULTS:\n{math_summary}\n\n"
                        f"CITATIONS:\n{json.dumps([c.model_dump() for c in citations])}\n\n"
                        "Write a concise factual answer using ONLY the verified numbers and citing [cit_1] etc."
                    )
                    try:
                        answer = self.llm_client.complete(
                            fmt_prompt,
                            system_prompt=_FORMAT_SYSTEM_PROMPT,
                            temperature=0.0,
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
                            query_route=query_route,
                            retrieval_hops=retrieval_hops,
                            start_time=start_time,
                        )
            else:
                answer = _STRAY_PLACEHOLDER_RE.sub("", answer).strip()

            answer = _replace_inline_line_markers(answer, line_id_to_cit_id)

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
                    query_route=query_route,
                    retrieval_hops=retrieval_hops,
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
                    inputs=step.inputs,
                )
                for step in math_trace
            ]
            stage1 = verify_stage1(
                answer=answer,
                citations=citations,
                evidence=evidence,
                math_steps=verified_math,
                question=request.question,
            )
            if stage1.passed:
                checks.extend(stage1.checks)
                break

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
                query_route=query_route,
                retrieval_hops=retrieval_hops,
                start_time=start_time,
            )

        # 7. Stage-2 Entailment Verification Gate (when strict_mode=True)
        if request.strict_mode:
            stage2_check = verify_stage2_entailment(
                answer=answer,
                citations=citations,
                evidence=evidence,
                llm_client=self.llm_client,
                math_trace=math_trace,
                question=request.question,
            )
            checks.append(stage2_check)
            if not stage2_check.passed:
                return self._abstain(
                    run_id=run_id,
                    request=request,
                    reason=f"claim_support: {stage2_check.detail}",
                    checks=checks,
                    query_route=query_route,
                    retrieval_hops=retrieval_hops,
                    start_time=start_time,
                )

        # 8. Verified response + audit log persistence
        latency_ms = max(0, int(round((time.perf_counter() - start_time) * 1000)))
        response = QueryResponse(
            run_id=run_id,
            verdict="VERIFIED",
            answer=answer,
            abstention_reason=None,
            citations=citations,
            math_trace=math_trace,
            verification=VerificationSummary(passed=True, checks=checks),
            metrics=QueryMetrics(
                query_route=query_route,
                retrieval_hops=retrieval_hops,
                latency_ms=latency_ms,
                model=_model_name(self.llm_client),
            ),
        )
        self.store.save_audit_log(
            run_id=run_id,
            question=request.question,
            filters=request.filters.model_dump(),
            verdict=response.verdict,
            response=response.model_dump(),
            latency_ms=latency_ms,
        )
        return response
