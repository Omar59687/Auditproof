"""Stage-1 deterministic verification gate and hard abstention logic.

Enforces AuditProof's non-negotiable trust boundaries before any answer can
reach an auditor:
  1. evidence_coverage  — answer, citations, and evidence must all be present
  2. citation_existence — every citation must match a stored (doc_id, page) and quote
  3. chart_honesty      — chart_vlm visual estimates cannot stand alone for numbers
  4. numeric_grounding     — every number in the answer and every literal operand
                             in sandbox-verified math steps must match cited
                             non-chart evidence (respecting unit scale), formula
                             constants, question numbers, or prior step results
  5. fiscal_year_alignment — explicit fiscal years requested in the question must
                             fall within the cited filing window or appear in the
                             cited evidence text
"""

from __future__ import annotations

import ast
import math
import re
from typing import Any, Literal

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
_YEAR_PREFIX_RE = re.compile(r"(?:\bFY|\bin|\bfrom|\bto|\byear)\s+$", re.IGNORECASE)
_TRAILING_SCALE_RE = re.compile(r"^\s*(billions?|millions?|thousands?)\b", re.IGNORECASE)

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
    if word.startswith("billion"):
        return UnitScale.BILLIONS
    if word.startswith("million"):
        return UnitScale.MILLIONS
    if word.startswith("thousand"):
        return UnitScale.THOUSANDS
    return None


_NON_CLAIM_TOKEN_RE = re.compile(
    r"\b(?:10-[KQ]|8-K|3M(?:'s)?|Q[1-4]|FY\s*\d{4}|(?:Item|Note|ASC|FASB|Section|Part)\s+\d+[A-Z]?)\b",
    re.IGNORECASE,
)


def _extract_number_entries(text: str) -> list[tuple[float, UnitScale | None, bool]]:
    """Extract (numeric_value, optional_trailing_unit_scale, is_percent) tuples from text."""
    if not text:
        return []

    cleaned = _CITATION_MARKER_RE.sub(" ", text)
    cleaned = _NON_CLAIM_TOKEN_RE.sub(" ", cleaned)
    entries: list[tuple[float, UnitScale | None, bool]] = []

    for match in _NUMBER_TOKEN_RE.finditer(cleaned):
        raw_token = match.group(0)
        if _PURE_FOUR_DIGIT_RE.match(raw_token):
            year_val = int(raw_token)
            if 1990 <= year_val <= 2035:
                prefix = cleaned[: match.start()]
                if _YEAR_PREFIX_RE.search(prefix):
                    continue

        value = parse_financial_number(raw_token)
        if value is None:
            continue

        trailing_scale = _parse_trailing_scale(cleaned[match.end() :])
        is_percent = "%" in raw_token
        entries.append((value, trailing_scale, is_percent))

    return entries


def extract_answer_numbers(text: str) -> list[float]:
    """Extract financial numbers from answer text, ignoring citations and fiscal years."""
    return [value for value, _, _ in _extract_number_entries(text)]


def _extract_expression_constants(expression: str) -> list[float]:
    """Extract finite numeric literal constants from a valid Python arithmetic expression."""
    if not expression:
        return []
    try:
        tree = ast.parse(expression, mode="eval")
    except SyntaxError:
        return []
    constants: list[float] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Constant) and isinstance(node.value, (int, float)) and not isinstance(node.value, bool):
            val = float(node.value)
            if math.isfinite(val):
                constants.append(val)
    return constants


def _numbers_match(
    candidate: float,
    target: float,
    *,
    rel_tol: float = 0.005,
    abs_tol: float = 0.01,
) -> bool:
    """Compare two numbers allowing small rounding and sign-agnostic phrasing."""
    if not (math.isfinite(candidate) and math.isfinite(target)):
        return False

    for lhs, rhs in ((candidate, target), (abs(candidate), abs(target))):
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


def _extract_requested_years(question: str) -> list[int]:
    """Extract explicit fiscal/calendar years requested in ``question``.

    Excludes filing-reference phrases such as ``"in this FY2016 filing"`` or
    ``"in the FY2022 10-K"``.
    """
    if not question:
        return []
    cleaned = _FILING_REF_YEAR_RE.sub(" ", question)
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


def _format_number(value: float) -> str:
    return f"{value:g}"


def verify_stage1(
    answer: str,
    citations: list[Citation],
    evidence: list[EvidenceChunk],
    math_steps: list[VerifiedMathResult] | None = None,
    *,
    numeric_tolerance: float = 0.005,
    question: str = "",
) -> VerificationResult:
    """Run all Stage-1 deterministic verification checks and apply hard abstention."""
    checks: list[VerificationCheck] = []
    answer_entries = _extract_number_entries(answer)

    # 1. evidence_coverage
    missing_parts: list[str] = []
    if not answer.strip():
        missing_parts.append("answer text is empty")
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
        for num in extract_answer_numbers(chunk.content):
            evidence_pool.append((num, chunk_scale))

    verified_math_steps = [
        step for step in (math_steps or []) if step.sandbox_verified is True
    ]
    verified_math_values = [step.result for step in verified_math_steps]
    question_numbers = extract_answer_numbers(question)
    verified_constants: list[float] = list(question_numbers)

    # Verify literal operands inside sandbox-verified math steps come from
    # cited non-chart evidence, formula constants, question numbers, or prior steps.
    prior_step_results: list[float] = []
    ungrounded_math_operands: list[str] = []
    for step in verified_math_steps:
        operands = list(_extract_expression_constants(step.expression))
        for val in step.inputs.values():
            if isinstance(val, (int, float)) and not isinstance(val, bool):
                try:
                    fval = float(val)
                except OverflowError:
                    continue
                if math.isfinite(fval):
                    operands.append(fval)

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
    for ans_val, ans_scale, is_percent in answer_entries:
        matched_source = any(
            _is_grounded_in_evidence(
                ans_val,
                ans_scale,
                ev_val,
                ev_scale,
                rel_tol=numeric_tolerance,
            )
            for ev_val, ev_scale in evidence_pool
        )
        if matched_source:
            continue

        matched_math = any(
            _numbers_match(ans_val, math_val, rel_tol=numeric_tolerance)
            or (
                is_percent
                and abs(math_val) <= 2.0
                and _numbers_match(
                    ans_val / 100.0,
                    math_val,
                    rel_tol=numeric_tolerance,
                    abs_tol=0.0001,
                )
            )
            for math_val in verified_math_values
        )
        if matched_math:
            continue

        matched_constant = any(
            _numbers_match(ans_val, const_val, rel_tol=numeric_tolerance)
            for const_val in verified_constants
        )
        if matched_constant:
            continue

        ungrounded.append(_format_number(ans_val))

    if ungrounded or ungrounded_math_operands:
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
                    f"All {len(answer_entries)} numeric value(s) matched cited non-chart "
                    f"evidence or sandbox-verified math outputs within {numeric_tolerance * 100:.1f}% tolerance."
                ),
            )
        )

    # 5. fiscal_year_alignment
    if question.strip():
        requested_years = _extract_requested_years(question)
        cit_years = [c.fiscal_year for c in citations if c.fiscal_year and c.fiscal_year > 0]
        misaligned_years: list[int] = []
        if requested_years and cit_years and non_chart_cited_chunks:
            max_fy = max(cit_years)
            min_fy = min(cit_years)
            combined_cited_text = "\n".join(
                chunk.content for chunk in matched_chunks_by_id.values()
            )
            for year in requested_years:
                if not _year_mentioned_in_text(year, combined_cited_text) and (
                    year > max_fy or year < min_fy - 3
                ):
                    misaligned_years.append(year)

        if misaligned_years:
            checks.append(
                VerificationCheck(
                    stage="deterministic",
                    check_name="fiscal_year_alignment",
                    passed=False,
                    detail=(
                        f"Requested fiscal year(s) {', '.join(str(y) for y in misaligned_years)} "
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
