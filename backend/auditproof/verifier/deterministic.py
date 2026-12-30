"""Stage-1 deterministic verification gate and hard abstention logic.

Enforces AuditProof's non-negotiable trust boundaries before any answer can
reach an auditor:
  1. evidence_coverage  — answer, citations, and evidence must all be present
  2. citation_existence — every citation must match a stored (doc_id, page) and quote
  3. chart_honesty      — chart_vlm visual estimates cannot stand alone for numbers
  4. numeric_grounding     — every number in the answer and every literal operand
                             in sandbox-verified math steps must match cited
                             non-chart evidence (respecting unit scale), formula
                             constants, question numbers, or prior step results.
                             Terminal math outputs must appear in the answer, and
                             PDF page references must have verified support.
  5. fiscal_year_alignment — explicit fiscal years requested in the question must
                             fall within the cited filing window or appear in the
                             cited evidence text
"""

from __future__ import annotations

import ast
import math
import re
from typing import Any, Literal, NamedTuple

from pydantic import BaseModel, Field

from auditproof.ingest.normalizer import UnitScale, parse_financial_number, scale_to_units

SourceType = Literal["text", "table", "ocr", "chart_vlm"]
ConfidenceTag = Literal["EXTRACTED", "INFERRED", "AMBIGUOUS"]
Verdict = Literal["VERIFIED", "ABSTAINED"]

_NON_CHART_SOURCES = frozenset({"text", "table", "ocr"})
_FORMULA_CONSTANTS = frozenset(
    {
        0.0,
        1.0,
        2.0,
        3.0,
        4.0,
        10.0,
        12.0,
        52.0,
        100.0,
        360.0,
        365.0,
        366.0,
        1000.0,
        1_000_000.0,
        1_000_000_000.0,
    }
)

_FILING_REF_YEAR_RE = re.compile(
    r"(?:\b(?:in|per|from|according\s+to|based\s+on)\s+)?"
    r"\b(?:this|the)\s+"
    r"(?:FY\s*)?(?:\d{4}|\d{2})"
    r"(?:\s+(?:annual|quarterly))?"
    r"\s+(?:filing|10-[KQ]|8-K|report)\b",
    re.IGNORECASE,
)
_REQUESTED_FY2_RE = re.compile(r"\bFY\s*(\d{2})\b(?!\d)", re.IGNORECASE)
_REQUESTED_YEAR4_RE = re.compile(
    r"(?<![\$\d.,])\b(?:FY\s*)?((?:199|20\d)\d)\b"
    r"(?!\s*(?:million|billion|thousand|%|dollars?|shares?|units?|days?|bps)\b)",
    re.IGNORECASE,
)

_CITATION_MARKER_RE = re.compile(r"\[cit_[^\]]*\]", re.IGNORECASE)
_PURE_FOUR_DIGIT_RE = re.compile(r"^\d{4}$")
_ARABIC_INDIC_DIGIT_TRANS = str.maketrans("٠١٢٣٤٥٦٧٨٩۰۱۲۳۴۵۶۷۸۹", "01234567890123456789")
_YEAR_PREFIX_RE = re.compile(
    r"(?:\bFY|\bin|\bfrom|\bto|\byear|في|عام|سنة|لعام|لسنة|المالية|المالي|من|إلى|الى)\s+$",
    re.IGNORECASE,
)
_TRAILING_SCALE_RE = re.compile(
    r"^\s*(billions?|millions?|thousands?|مليار(?:ات)?|مليون|ملايين|[أا]لف|[آا]لاف)(?:\b|(?=\s|$|[^\w]))",
    re.IGNORECASE,
)
_PERCENT_SUFFIX_RE = re.compile(r"^\s*(?:%|percent\b|بالمئة|بالمائة|في\s+المئة)", re.IGNORECASE)
_PAGE_REFERENCE_RE = re.compile(
    r"(?:\b(?:pages?\s+|pp?\.\s*|pp?\s+)|(?:صفحة|صفحات|ص\.?)\s+)(\d{1,4})\b(?![.,]\d|%)"
    r"(?:\s*[-–—]\s*(\d{1,4})\b(?![.,]\d|%))?",
    re.IGNORECASE,
)

_NUMBER_TOKEN_RE = re.compile(
    r"(?<![A-Za-z0-9_])"
    r"(?:"
    r"\$\s*\(\s*\d{1,3}(?:,\d{3})+(?:\.\d+)?\s*\)"
    r"|\$\s*\(\s*\d+(?:\.\d+)?\s*\)"
    r"|\(\s*\$?\s*\d{1,3}(?:,\d{3})+(?:\.\d+)?\s*%?\s*\)"
    r"|\(\s*\$?\s*\d+(?:\.\d+)?\s*%?\s*\)"
    r"|[+-]?\$\s*\d{1,3}(?:,\d{3})+(?:\.\d+)?%?"
    r"|[+-]?\$\s*\d+(?:\.\d+)?%?"
    r"|[+-]?\d{1,3}(?:,\d{3})+(?:\.\d+)?%?"
    r"|[+-]?\d+(?:\.\d+)?%?"
    r")"
    r"(?![0-9])"
)


class Citation(BaseModel):
    citation_id: str
    doc_id: str
    filename: str
    company: str
    fiscal_year: int
    page: int
    section: str
    source_type: SourceType
    confidence: ConfidenceTag
    unit_scale: str
    quote: str
    bbox: list[float]


class VerificationCheck(BaseModel):
    stage: Literal["deterministic", "entailment"]
    check_name: str
    passed: bool
    detail: str


class VerificationResult(BaseModel):
    verdict: Verdict
    passed: bool
    abstention_reason: str | None = None
    checks: list[VerificationCheck]


class EvidenceChunk(BaseModel):
    chunk_id: str
    doc_id: str
    page: int
    source_type: SourceType
    confidence: ConfidenceTag
    unit_scale: str = "unknown"
    content: str
    numeric_values: list[float] = Field(default_factory=list)


class VerifiedMathResult(BaseModel):
    step_id: str
    result: float
    unit: str = ""
    sandbox_verified: bool = True
    expression: str = ""
    inputs: dict[str, Any] = Field(default_factory=dict)


class _NumberEntry(NamedTuple):
    value: float
    scale: UnitScale | None
    is_percent: bool
    decimal_places: int
    negative_context: bool = False
    is_parenthesized: bool = False


_TABLE_DELIM_RE = re.compile(r"[|:$€£]|-{3,}")
_ELLIPSIS_RE = re.compile(r"\.{3,}|…")
_UNICODE_PUNCT_TRANS = str.maketrans(
    {
        "\u2014": "-",
        "\u2013": "-",
        "\u2212": "-",
        "\u2018": "'",
        "\u2019": "'",
        "\u201c": '"',
        "\u201d": '"',
        "\u00a0": " ",
    }
)


def _normalize_text(text: str) -> str:
    return re.sub(r"\s+", " ", text.translate(_UNICODE_PUNCT_TRANS).lower()).strip()


def _normalize_table_text(text: str) -> str:
    return re.sub(
        r"\s+",
        " ",
        _TABLE_DELIM_RE.sub(" ", text.translate(_UNICODE_PUNCT_TRANS).lower()),
    ).strip()


def _segments_match_in_order(
    raw_quote: str,
    raw_content: str,
    normalizer,
) -> bool:
    if not _ELLIPSIS_RE.search(raw_quote):
        return False
    segments = [normalizer(part) for part in _ELLIPSIS_RE.split(raw_quote)]
    segments = [seg for seg in segments if seg]
    if not (2 <= len(segments) <= 4):
        return False
    if any(len(seg.replace(" ", "")) < 3 for seg in segments):
        return False
    norm_content = normalizer(raw_content)
    pos = 0
    for seg in segments:
        idx = norm_content.find(seg, pos)
        if idx < 0:
            return False
        pos = idx + len(seg)
    return True


def _quote_matches_chunk(norm_quote: str, raw_quote: str, chunk: EvidenceChunk) -> bool:
    if not norm_quote:
        return False
    if norm_quote in _normalize_text(chunk.content):
        return True
    if _segments_match_in_order(raw_quote, chunk.content, _normalize_text):
        return True
    if chunk.source_type == "table":
        table_quote = _normalize_table_text(raw_quote)
        if len(table_quote.replace(" ", "")) >= 3:
            if table_quote in _normalize_table_text(chunk.content):
                return True
        if _segments_match_in_order(raw_quote, chunk.content, _normalize_table_text):
            return True
    return False


def _resolve_unit_scale(raw_scale: str) -> UnitScale:
    try:
        return UnitScale(raw_scale.lower().strip())
    except ValueError:
        return UnitScale.UNKNOWN


def _parse_trailing_scale(text_after: str) -> UnitScale | None:
    match = _TRAILING_SCALE_RE.match(text_after)
    if not match:
        return None
    word = match.group(1).lower()
    if word.startswith("billion") or word.startswith("مليار"):
        return UnitScale.BILLIONS
    if word.startswith("million") or word.startswith("مليون") or word.startswith("ملايين"):
        return UnitScale.MILLIONS
    if word.startswith("thousand") or "لف" in word or "لاف" in word:
        return UnitScale.THOUSANDS
    return None


_NON_CLAIM_TOKEN_RE = re.compile(
    r"\b(?:10-[KQ]|8-K|3M(?:'s)?|Q[1-4]|FY\s*\d{4}|(?:Item|Note|ASC|FASB|Section|Part)\s+\d+[A-Z]?)\b",
    re.IGNORECASE,
)


_MERMAID_NODE_ID_RE = re.compile(r"\b[A-Za-z_]\w*\d+(?=\s*(?:\[|\(|\{|-->|---))")
_MERMAID_FENCE_RE = re.compile(r"```mermaid\b.*?```", re.IGNORECASE | re.DOTALL)
_MERMAID_LABEL_LIST_INDEX_RE = re.compile(r'([\[(\{]\s*"?\s*)\d{1,2}\.\s+(?=[A-Za-z])')
_MONTH_PREFIX_TO_NUM: dict[str, int] = {
    "jan": 1,
    "feb": 2,
    "mar": 3,
    "apr": 4,
    "may": 5,
    "jun": 6,
    "jul": 7,
    "aug": 8,
    "sep": 9,
    "oct": 10,
    "nov": 11,
    "dec": 12,
}
_FULL_DATE_DAY_RE = re.compile(
    r"(\b(?:Jan(?:uary)?|Feb(?:ruary)?|Mar(?:ch)?|Apr(?:il)?|May|Jun(?:e)?|"
    r"Jul(?:y)?|Aug(?:ust)?|Sep(?:t(?:ember)?)?|Oct(?:ober)?|Nov(?:ember)?|Dec(?:ember)?)"
    r"\.?\s+)(\d{1,2})((?:\s*,\s*|\s+)((?:19|20)\d{2})\b)",
    re.IGNORECASE,
)
_ANSWER_CIT_ID_RE = re.compile(r"\[\s*(cit_\d+)\s*\]", re.IGNORECASE)
_NEG_DIRECTION_RE = re.compile(
    r"\b(?:down|decreas(?:ed|es|ing)|declin(?:ed|es|ing)|drop(?:ped|s|ping)?|"
    r"fell|fall(?:s|ing)?|loss(?:es)?|lower|fewer|less|deficit|reduction|"
    r"shrank|shrink(?:s|ing)?|contraction|negative)\b",
    re.IGNORECASE,
)
_POS_DIRECTION_RE = re.compile(
    r"\b(?:positive|up|increas(?:ed|es|ing)|higher|gain(?:ed|s)?|grew|growth|more|above|surplus)\b",
    re.IGNORECASE,
)


def _extract_canonical_dates(text: str) -> set[tuple[int, int, int]]:
    """Extract normalized (month_num, day, year) tuples so 'Jan 28, 2024' matches 'January 28, 2024'."""
    dates: set[tuple[int, int, int]] = set()
    for match in _FULL_DATE_DAY_RE.finditer(text):
        month_prefix = match.group(1).strip().rstrip(".").lower()[:3]
        month_num = _MONTH_PREFIX_TO_NUM.get(month_prefix)
        if month_num is not None:
            dates.add((month_num, int(match.group(2)), int(match.group(4))))
    return dates


def _strip_mermaid_syntax_tokens(text: str) -> str:
    def _clean_fence(match: re.Match[str]) -> str:
        block = _MERMAID_LABEL_LIST_INDEX_RE.sub(r"\1", match.group(0))
        return _MERMAID_NODE_ID_RE.sub(" ", block)

    return _MERMAID_FENCE_RE.sub(_clean_fence, text)


def _extract_pdf_pages(text: str) -> set[int]:
    pages: set[int] = set()
    for match in _PAGE_REFERENCE_RE.finditer(_CITATION_MARKER_RE.sub(" ", text)):
        start = int(match[1])
        end = int(match[2] or match[1])
        pages.update(range(min(start, end), max(start, end) + 1))
    return pages


def _extract_number_entries(text: str) -> list[_NumberEntry]:
    """Extract financial numbers with their displayed precision and units."""
    if not text:
        return []

    cleaned = text.translate(_ARABIC_INDIC_DIGIT_TRANS)
    cleaned = _CITATION_MARKER_RE.sub(" ", cleaned)
    cleaned = _PAGE_REFERENCE_RE.sub(" ", cleaned)
    cleaned = _strip_mermaid_syntax_tokens(cleaned)
    cleaned = _FULL_DATE_DAY_RE.sub(r"\1 \3", cleaned)
    cleaned = _NON_CLAIM_TOKEN_RE.sub(" ", cleaned)
    entries: list[_NumberEntry] = []

    for match in _NUMBER_TOKEN_RE.finditer(cleaned):
        raw_token = match.group(0)
        suffix = cleaned[match.end() :]
        trailing_scale = _parse_trailing_scale(suffix)
        is_percent = "%" in raw_token or bool(_PERCENT_SUFFIX_RE.match(suffix))

        if (
            _PURE_FOUR_DIGIT_RE.match(raw_token)
            and trailing_scale is None
            and not is_percent
        ):
            year_val = int(raw_token)
            if 1990 <= year_val <= 2035:
                prefix = cleaned[: match.start()]
                if _YEAR_PREFIX_RE.search(prefix):
                    continue

        value = parse_financial_number(raw_token)
        if value is None:
            continue

        fraction = re.search(r"\.(\d+)", raw_token)
        decimal_places = len(fraction[1]) if fraction else 0
        prefix_window = cleaned[max(0, match.start() - 45) : match.start()]
        clause_prefix = re.split(r"[.;\n]", prefix_window)[-1]
        neg_matches = list(_NEG_DIRECTION_RE.finditer(clause_prefix))
        pos_matches = list(_POS_DIRECTION_RE.finditer(clause_prefix))
        last_neg = neg_matches[-1].end() if neg_matches else -1
        last_pos = pos_matches[-1].end() if pos_matches else -1
        has_neg_context = last_neg > last_pos and last_neg >= 0
        stripped_tok = raw_token.strip()
        is_paren = stripped_tok.startswith("(") and stripped_tok.endswith(")")
        entries.append(
            _NumberEntry(
                value, trailing_scale, is_percent, decimal_places, has_neg_context, is_paren
            )
        )

    return entries


def extract_answer_numbers(text: str) -> list[float]:
    """Extract financial numbers from answer text, skipping citations, pages, and fiscal years."""
    return [entry.value for entry in _extract_number_entries(text)]


def _expression_operands(expression: str) -> tuple[list[float], set[str]]:
    """Extract finite numeric literals and named operands from the sandbox expression."""
    try:
        tree = ast.parse(expression, mode="eval")
    except SyntaxError:
        return [], set()
    constants: list[float] = []
    names: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Constant) and isinstance(node.value, (int, float)) and not isinstance(node.value, bool):
            val = float(node.value)
            if math.isfinite(val):
                constants.append(val)
        elif isinstance(node, ast.Name):
            names.add(node.id)
    return constants, names


def _numbers_match(
    candidate: float,
    target: float,
    *,
    rel_tol: float = 0.005,
    abs_tol: float = 0.01,
    allow_opposite_sign: bool = True,
) -> bool:
    """Compare two numbers allowing small rounding and optional sign-agnostic phrasing."""
    if not (math.isfinite(candidate) and math.isfinite(target)):
        return False

    pairs = (
        ((candidate, target), (abs(candidate), abs(target)))
        if allow_opposite_sign
        else ((candidate, target),)
    )
    for lhs, rhs in pairs:
        if abs(lhs - rhs) <= abs_tol:
            return True
        denom = max(abs(lhs), abs(rhs))
        if denom > 0 and abs(lhs - rhs) / denom <= rel_tol:
            return True
    return False


def _is_grounded_in_evidence(
    ans_value: float,
    ans_scale: UnitScale | None,
    ev_value: float,
    ev_scale: UnitScale,
    *,
    rel_tol: float,
) -> bool:
    if ans_scale is not None and ev_scale != UnitScale.UNKNOWN and ans_scale != ev_scale:
        ans_base = scale_to_units(ans_value, ans_scale)
        ev_base = scale_to_units(ev_value, ev_scale)
        return _numbers_match(ans_base, ev_base, rel_tol=rel_tol)

    if _numbers_match(ans_value, ev_value, rel_tol=rel_tol):
        return True

    if ev_scale != UnitScale.UNKNOWN:
        ev_base = scale_to_units(ev_value, ev_scale)
        if ans_scale is not None:
            ans_base = scale_to_units(ans_value, ans_scale)
            if _numbers_match(ans_base, ev_base, rel_tol=rel_tol):
                return True
        if _numbers_match(ans_value, ev_base, rel_tol=rel_tol):
            return True

    return False


def _matches_math_result(entry: _NumberEntry, step: VerifiedMathResult) -> bool:
    """Match within half the last displayed decimal place, in the answer's units."""
    unit = step.unit.lower().strip()
    step_scale = _parse_trailing_scale(unit) or _resolve_unit_scale(unit)
    value = step.result
    candidates = [value]
    if entry.is_percent:
        if step_scale != UnitScale.UNKNOWN:
            return False
        if unit in {"", "ratio", "multiple", "x"} and abs(value) <= 2.0:
            candidates.append(value * 100.0)
    elif entry.scale is not None:
        if unit in {"%", "percent", "percentage"}:
            return False
        if step_scale == UnitScale.UNKNOWN:
            candidates.append(value / entry.scale.multiplier)
        else:
            candidates = [value * (step_scale.multiplier / entry.scale.multiplier)]
    elif step_scale != UnitScale.UNKNOWN:
        candidates.append(scale_to_units(value, step_scale))

    rounding_tolerance = 0.5 * 10.0 ** -entry.decimal_places + 1e-6
    return any(
        _numbers_match(
            entry.value,
            candidate,
            rel_tol=0.0,
            abs_tol=rounding_tolerance,
            allow_opposite_sign=(
                (candidate < 0 and entry.value > 0 and entry.negative_context)
                or (
                    candidate > 0
                    and entry.value < 0
                    and entry.is_parenthesized
                    and not entry.negative_context
                )
            ),
        )
        for candidate in candidates
    )


def _extract_requested_years(question: str) -> list[int]:
    """Extract explicit fiscal/calendar years requested in ``question``.

    Excludes filing-reference phrases such as ``"in this FY2016 filing"`` or
    ``"in the FY2022 10-K"``.
    """
    if not question:
        return []
    cleaned = question.translate(_ARABIC_INDIC_DIGIT_TRANS)
    cleaned = _FILING_REF_YEAR_RE.sub(" ", cleaned)
    cleaned = _PAGE_REFERENCE_RE.sub(" ", cleaned)
    years: list[int] = []
    seen: set[int] = set()

    for match in _REQUESTED_YEAR4_RE.finditer(cleaned):
        year = int(match.group(1))
        if 1990 <= year <= 2099 and year not in seen:
            seen.add(year)
            years.append(year)

    for match in _REQUESTED_FY2_RE.finditer(cleaned):
        yy = int(match.group(1))
        year = 1900 + yy if yy >= 90 else 2000 + yy
        if 1990 <= year <= 2099 and year not in seen:
            seen.add(year)
            years.append(year)

    return years


def _year_mentioned_in_text(year: int, text: str) -> bool:
    """Return True if ``year`` appears as a 4-digit year or ``FYyy``/``'yy`` shorthand."""
    if not text:
        return False
    yy = f"{year % 100:02d}"
    pattern = re.compile(
        rf"(?<!\d){year}(?!\d)|\bFY\s*'?{yy}\b(?!\d)|(?<!\w)'{yy}\b(?!\d)",
        re.IGNORECASE,
    )
    return bool(pattern.search(text))


def is_raw_dict_answer(text: str) -> bool:
    """Return True when an answer string looks like a raw serialized dict/JSON object or list."""
    stripped = (text or "").strip()
    if len(stripped) < 2:
        return False
    if stripped.startswith("{") and stripped.endswith("}"):
        if "': " in stripped or '": ' in stripped or "':" in stripped or '":' in stripped:
            return True
    if stripped.startswith("[") and stripped.endswith("]"):
        if "{" in stripped and ("': " in stripped or '": ' in stripped or "':" in stripped or '":' in stripped):
            return True
        if stripped.startswith('["') and stripped.endswith('"]'):
            return True
        if stripped.startswith("['") and stripped.endswith("']"):
            return True
    return False


def _format_number(value: float) -> str:
    if not math.isfinite(value):
        return f"{value:g}"
    if value == 0.0:
        return "0"
    if value.is_integer() and abs(value) < 1e15:
        return str(int(value))
    if 1e-8 <= abs(value) < 1e15:
        return f"{value:.10f}".rstrip("0").rstrip(".")
    return f"{value:.10g}"


def verify_stage1(
    answer: str,
    citations: list[Citation],
    evidence: list[EvidenceChunk],
    math_steps: list[VerifiedMathResult] | None = None,
    *,
    numeric_tolerance: float = 0.005,
    question: str = "",
    constants_question: str | None = None,
    citation_chunk_ids: dict[str, str] | None = None,
) -> VerificationResult:
    """Run all Stage-1 deterministic verification checks and apply hard abstention."""
    checks: list[VerificationCheck] = []
    answer_entries = _extract_number_entries(answer)
    has_answer = bool(answer.strip())

    # 1. evidence_coverage
    missing_parts: list[str] = []
    if not has_answer:
        missing_parts.append("answer text is empty")
    elif is_raw_dict_answer(answer):
        missing_parts.append(
            "answer must be plain English prose, not a raw serialized dict or JSON object"
        )
    if not citations:
        missing_parts.append("no citations provided")
    if not evidence:
        missing_parts.append("no evidence chunks provided")

    if missing_parts:
        checks.append(
            VerificationCheck(
                stage="deterministic",
                check_name="evidence_coverage",
                passed=False,
                detail=f"Missing required inputs: {', '.join(missing_parts)}.",
            )
        )
    else:
        checks.append(
            VerificationCheck(
                stage="deterministic",
                check_name="evidence_coverage",
                passed=True,
                detail=(
                    f"Answer present with {len(citations)} citation(s) "
                    f"and {len(evidence)} evidence chunk(s)."
                ),
            )
        )

    # 2. citation_existence
    evidence_by_page: dict[tuple[str, int], list[EvidenceChunk]] = {}
    for chunk in evidence:
        evidence_by_page.setdefault((chunk.doc_id, chunk.page), []).append(chunk)

    matched_chunks_by_id: dict[str, EvidenceChunk] = {}
    non_chart_cited_chunks: dict[str, EvidenceChunk] = {}
    citation_failures: list[str] = []
    has_non_chart_citation = False

    for cit in citations:
        norm_quote = _normalize_text(cit.quote)
        page_chunks = evidence_by_page.get((cit.doc_id, cit.page), [])
        pinned_chunk_id = (citation_chunk_ids or {}).get(cit.citation_id)
        if pinned_chunk_id:
            page_chunks = [c for c in page_chunks if c.chunk_id == pinned_chunk_id]
        matched = [
            chunk
            for chunk in page_chunks
            if _quote_matches_chunk(norm_quote, cit.quote, chunk)
        ]
        if not matched:
            citation_failures.append(
                f"{cit.citation_id} ({cit.doc_id} p.{cit.page})"
            )
            continue

        for chunk in matched:
            matched_chunks_by_id[chunk.chunk_id] = chunk
            if cit.source_type in _NON_CHART_SOURCES and chunk.source_type in _NON_CHART_SOURCES:
                has_non_chart_citation = True
                non_chart_cited_chunks[chunk.chunk_id] = chunk

    known_cit_ids = {cit.citation_id.lower() for cit in citations}
    for ref_cit in _ANSWER_CIT_ID_RE.findall(answer):
        if ref_cit.lower() not in known_cit_ids:
            label = f"unknown citation marker [{ref_cit}]"
            if label not in citation_failures:
                citation_failures.append(label)

    if not citations:
        checks.append(
            VerificationCheck(
                stage="deterministic",
                check_name="citation_existence",
                passed=False,
                detail="No citations to verify against stored evidence.",
            )
        )
    elif citation_failures:
        checks.append(
            VerificationCheck(
                stage="deterministic",
                check_name="citation_existence",
                passed=False,
                detail=(
                    f"{len(citations) - len(citation_failures)}/{len(citations)} citations matched; "
                    f"failed: {', '.join(citation_failures)}."
                ),
            )
        )
    else:
        checks.append(
            VerificationCheck(
                stage="deterministic",
                check_name="citation_existence",
                passed=True,
                detail=f"{len(citations)}/{len(citations)} citations matched stored pages and quotes.",
            )
        )

    # 3. chart_honesty
    if answer_entries and citations:
        only_chart_vlm = all(cit.source_type == "chart_vlm" for cit in citations) or (
            bool(matched_chunks_by_id) and not has_non_chart_citation
        )
        if only_chart_vlm:
            checks.append(
                VerificationCheck(
                    stage="deterministic",
                    check_name="chart_honesty",
                    passed=False,
                    detail=(
                        "Numeric answer relies solely on chart_vlm citations; visual estimates "
                        "cannot stand alone as audited figures without corroborating table, text, or ocr evidence."
                    ),
                )
            )
        else:
            checks.append(
                VerificationCheck(
                    stage="deterministic",
                    check_name="chart_honesty",
                    passed=True,
                    detail="Numeric claims are corroborated by at least one non-chart source.",
                )
            )
    else:
        checks.append(
            VerificationCheck(
                stage="deterministic",
                check_name="chart_honesty",
                passed=True,
                detail="No standalone chart_vlm numeric claims detected.",
            )
        )

    # 4. numeric_grounding
    evidence_pool: list[tuple[float, UnitScale]] = []
    for chunk in non_chart_cited_chunks.values():
        chunk_scale = _resolve_unit_scale(chunk.unit_scale)
        for num in chunk.numeric_values:
            evidence_pool.append((num, chunk_scale))
        for entry in _extract_number_entries(chunk.content):
            evidence_pool.append((entry.value, entry.scale or chunk_scale))

    verified_math_steps = [
        step for step in (math_steps or []) if step.sandbox_verified is True
    ]
    grounding_question = constants_question if constants_question is not None else question
    question_numbers = extract_answer_numbers(grounding_question)
    verified_constants: list[float] = list(question_numbers)

    # Verify literal operands inside sandbox-verified math steps come from
    # cited non-chart evidence, formula constants, question numbers, or prior steps.
    prior_step_results: list[float] = []
    latest_step_index: dict[str, int] = {}
    terminal_steps: dict[int, VerifiedMathResult] = {}
    ungrounded_math_operands: list[str] = []
    for index, step in enumerate(verified_math_steps):
        operands, expression_names = _expression_operands(step.expression)
        # The sandbox ignores unused bindings. Only consumed inputs can make a step intermediate.
        input_names = expression_names if step.expression else step.inputs.keys()
        references: set[str] = set()
        for name in input_names:
            if name not in step.inputs:
                references.add(name)
            elif name in latest_step_index:
                bound_val = step.inputs[name]
                prev_result = verified_math_steps[latest_step_index[name]].result
                if (
                    isinstance(bound_val, (int, float))
                    and not isinstance(bound_val, bool)
                    and math.isfinite(float(bound_val))
                    and _numbers_match(
                        float(bound_val),
                        prev_result,
                        rel_tol=numeric_tolerance,
                        allow_opposite_sign=False,
                    )
                ):
                    references.add(name)
        for name, val in step.inputs.items():
            if isinstance(val, str) and name in input_names:
                ref = val.strip()
                if ref.startswith("{{") and ref.endswith("}}"):
                    ref = ref[2:-2].strip()
                if ref in latest_step_index:
                    references.add(ref)
                else:
                    ungrounded_math_operands.append(f"{name}={ref}")
            elif isinstance(val, (int, float)) and not isinstance(val, bool):
                try:
                    fval = float(val)
                except OverflowError:
                    continue
                if math.isfinite(fval):
                    operands.append(fval)

        for ref in references:
            if ref in latest_step_index:
                terminal_steps.pop(latest_step_index[ref], None)
        latest_step_index[step.step_id] = index
        terminal_steps[index] = step

        for op in operands:
            if abs(op) in _FORMULA_CONSTANTS:
                verified_constants.append(op)
                continue
            if any(_numbers_match(op, q_val, rel_tol=numeric_tolerance) for q_val in question_numbers):
                continue
            if any(_numbers_match(op, prev, rel_tol=numeric_tolerance) for prev in prior_step_results):
                continue
            if any(
                _is_grounded_in_evidence(op, None, ev_val, ev_scale, rel_tol=numeric_tolerance)
                for ev_val, ev_scale in evidence_pool
            ):
                continue
            ungrounded_math_operands.append(_format_number(op))

        if math.isfinite(step.result):
            prior_step_results.append(step.result)

    ungrounded: list[str] = []
    for entry in answer_entries:
        matched_source = any(
            _is_grounded_in_evidence(
                entry.value,
                entry.scale,
                ev_val,
                ev_scale,
                rel_tol=numeric_tolerance,
            )
            for ev_val, ev_scale in evidence_pool
        )
        if matched_source:
            continue

        if any(_matches_math_result(entry, step) for step in verified_math_steps):
            continue

        matched_constant = any(
            _numbers_match(entry.value, const_val, rel_tol=numeric_tolerance)
            for const_val in verified_constants
        )
        if matched_constant:
            continue

        ungrounded.append(_format_number(entry.value))

    ungrounded = list(dict.fromkeys(ungrounded))
    ungrounded_math_operands = list(dict.fromkeys(ungrounded_math_operands))
    unused_math = [
        step
        for step in terminal_steps.values()
        if has_answer and not any(_matches_math_result(entry, step) for entry in answer_entries)
    ]

    ungrounded_pages = _extract_pdf_pages(answer)
    if ungrounded_pages:
        for chunk in matched_chunks_by_id.values():
            ungrounded_pages.discard(chunk.page)
            ungrounded_pages.difference_update(_extract_pdf_pages(chunk.content))

    # Verify explicit calendar dates (Month DD, YYYY) appear in cited evidence or the question,
    # normalizing standard month abbreviations (e.g. "Jan 28, 2024" == "January 28, 2024").
    evidence_and_q_text = " ".join(
        [
            *(chunk.content for chunk in matched_chunks_by_id.values()),
            *(cit.quote for cit in citations),
            grounding_question or "",
        ]
    )
    evidence_and_q_dates = _extract_canonical_dates(evidence_and_q_text)
    ungrounded_dates: list[str] = []
    for date_match in _FULL_DATE_DAY_RE.finditer(answer):
        raw_date = re.sub(r"\s+", " ", date_match.group(0)).strip()
        month_prefix = date_match.group(1).strip().rstrip(".").lower()[:3]
        month_num = _MONTH_PREFIX_TO_NUM.get(month_prefix)
        canonical = (month_num, int(date_match.group(2)), int(date_match.group(4))) if month_num else None
        if canonical is not None and canonical not in evidence_and_q_dates:
            if raw_date not in ungrounded_dates:
                ungrounded_dates.append(raw_date)

    detail_parts: list[str] = []
    if ungrounded:
        detail_parts.append(
            "Ungrounded numeric value(s) not found in cited non-chart evidence "
            f"or sandbox-verified math steps: {', '.join(ungrounded)}."
        )
    if ungrounded_math_operands:
        detail_parts.append(
            "Ungrounded math operand(s) not found in cited non-chart evidence: "
            f"{', '.join(ungrounded_math_operands)}."
        )
    if unused_math:
        results = ", ".join(f"{step.step_id}={_format_number(step.result)}" for step in unused_math)
        placeholders = ", ".join("{{" + step.step_id + "}}" for step in unused_math)
        detail_parts.append(
            f"Computed math_trace result(s) not reflected in answer: {results}. "
            f"Use {placeholders} in the answer prose."
        )
    if ungrounded_pages:
        pages = ", ".join(f"page {page}" for page in sorted(ungrounded_pages))
        detail_parts.append(f"Ungrounded page reference(s) not matching cited PDF pages: {pages}.")
    if ungrounded_dates:
        detail_parts.append(
            "Ungrounded calendar date(s) not found in cited evidence: "
            f"{', '.join(ungrounded_dates)}."
        )

    if detail_parts:
        checks.append(
            VerificationCheck(
                stage="deterministic",
                check_name="numeric_grounding",
                passed=False,
                detail=" ".join(detail_parts),
            )
        )
    else:
        checks.append(
            VerificationCheck(
                stage="deterministic",
                check_name="numeric_grounding",
                passed=True,
                detail=(
                    f"All {len(answer_entries)} numeric value(s) matched cited non-chart evidence, "
                    "sandbox-verified math outputs, or allowed constants."
                ),
            )
        )

    # 5. fiscal_year_alignment
    answer_years = _extract_requested_years(answer)
    requested_years = _extract_requested_years(question) if question.strip() else []
    years_to_check = list(dict.fromkeys([*requested_years, *answer_years]))
    cit_years = [c.fiscal_year for c in citations if c.fiscal_year and 1990 <= c.fiscal_year <= 2099]
    misaligned_years: list[int] = []
    min_fy = min(cit_years) if cit_years else 0
    max_fy = max(cit_years) if cit_years else 0
    if years_to_check and non_chart_cited_chunks:
        cited_pages = {(chunk.doc_id, chunk.page) for chunk in non_chart_cited_chunks.values()}
        combined_cited_text = "\n".join(
            [
                *(chunk.content for chunk in non_chart_cited_chunks.values()),
                *(
                    chunk.content
                    for chunk in evidence
                    if (chunk.doc_id, chunk.page) in cited_pages
                    and chunk.source_type in _NON_CHART_SOURCES
                    and chunk.chunk_id not in non_chart_cited_chunks
                ),
            ]
        )
        if not cit_years:
            ev_years = _extract_requested_years(combined_cited_text)
            if ev_years:
                min_fy = min(ev_years)
                max_fy = max(ev_years)
        for year in years_to_check:
            if not _year_mentioned_in_text(year, combined_cited_text):
                if (max_fy > 0 and (year > max_fy or year < min_fy - 3)) or max_fy == 0:
                    misaligned_years.append(year)

    if question.strip() or misaligned_years:
        if misaligned_years:
            checks.append(
                VerificationCheck(
                    stage="deterministic",
                    check_name="fiscal_year_alignment",
                    passed=False,
                    detail=(
                        f"Fiscal year(s) {', '.join(str(y) for y in misaligned_years)} "
                        f"fall outside the cited filing window (FY{min_fy}–FY{max_fy}, "
                        "3-year comparative) and are not mentioned in the cited evidence."
                    ),
                )
            )
        else:
            checks.append(
                VerificationCheck(
                    stage="deterministic",
                    check_name="fiscal_year_alignment",
                    passed=True,
                    detail=(
                        "Requested fiscal year(s) align with cited evidence."
                        if requested_years
                        else "No misaligned fiscal year requests detected."
                    ),
                )
            )

    # Hard abstention policy: fail closed if any check failed.
    failed_checks = [check for check in checks if not check.passed]
    if failed_checks:
        reason = "; ".join(f"{check.check_name}: {check.detail}" for check in failed_checks)
        return VerificationResult(
            verdict="ABSTAINED",
            passed=False,
            abstention_reason=reason,
            checks=checks,
        )

    return VerificationResult(
        verdict="VERIFIED",
        passed=True,
        abstention_reason=None,
        checks=checks,
    )
