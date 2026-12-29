"""Stage-2 LLM entailment verifier for AuditProof.

Verifies that qualitative and non-numeric claims in a draft answer are strictly
entailed by the cited evidence chunks. Always fails closed when the verifier
cannot parse valid JSON or when ``supported`` is not strictly ``True``.
"""

from __future__ import annotations

import json
import re
from typing import Any

from auditproof.verifier.deterministic import Citation, EvidenceChunk, VerificationCheck

_THINK_BLOCK_RE = re.compile(r"<think>.*?</think>", re.IGNORECASE | re.DOTALL)
_CODE_FENCE_RE = re.compile(r"```(?:json)?\s*(.*?)\s*```", re.IGNORECASE | re.DOTALL)

_ENTAILMENT_SYSTEM_PROMPT = (
    "You are a strict financial audit entailment verifier. "
    "Evaluate whether EVERY qualitative, causal, and non-numeric claim in the draft answer "
    "is strictly supported by the cited evidence chunks. "
    "Do not allow speculation, outside knowledge, or unsupported causal claims. "
    "Standard SEC materiality disclosures—such as management stating that litigation "
    "or legal proceedings will not have a material adverse effect—strictly entail a "
    "'No material ongoing legal battles' conclusion. "
    "Do NOT reject an answer solely for directly addressing a conditional applicability "
    "framing posed in the AUDITOR QUESTION (such as stating whether a metric is applicable "
    "or useful for the company's reported statement structure). "
    "Standard financial conclusions that directly follow from a verified math_trace "
    "calculation or cited statement comparison (e.g., quick ratio above 1.0 indicating "
    "healthy liquidity, or a higher ratio indicating improvement), as well as answers "
    "following an explicit conditional fallback stated in the AUDITOR QUESTION "
    "(e.g., stating 0 when a line item is absent from the cited income statement), "
    "ARE strictly supported. "
    "Reject (supported: false) if the draft answer claims the requested figure, geography, "
    "or year is not provided or not disclosed in the evidence (missing information must "
    "trigger abstention, not a verified answer). "
    'Respond ONLY with valid JSON: {"supported": true, "reason": "..."} '
    'or {"supported": false, "reason": "..."}.'
)


def _normalize_text(text: str) -> str:
    return re.sub(r"\s+", " ", text.lower()).strip()


def parse_llm_json(raw: str) -> dict[str, Any]:
    """Strip Qwen3 ``<think>`` blocks / markdown fences and parse a JSON object."""
    if not isinstance(raw, str) or not raw.strip():
        raise ValueError("LLM response is empty.")

    cleaned = _THINK_BLOCK_RE.sub("", raw).strip()
    fence_match = _CODE_FENCE_RE.search(cleaned)
    if fence_match:
        cleaned = fence_match.group(1).strip()

    try:
        parsed = json.loads(cleaned)
    except json.JSONDecodeError:
        start = cleaned.find("{")
        end = cleaned.rfind("}")
        if start == -1 or end == -1 or end <= start:
            raise ValueError("No JSON object found in LLM response.")
        try:
            parsed = json.loads(cleaned[start : end + 1])
        except json.JSONDecodeError as exc:
            raise ValueError(f"Failed to parse JSON object from LLM response: {exc}") from exc

    if not isinstance(parsed, dict):
        raise ValueError(f"Expected JSON object from LLM, got {type(parsed).__name__}.")
    return parsed


def _select_cited_chunks(
    citations: list[Citation],
    evidence: list[EvidenceChunk],
) -> list[EvidenceChunk]:
    by_page: dict[tuple[str, int], list[EvidenceChunk]] = {}
    for chunk in evidence:
        by_page.setdefault((chunk.doc_id, chunk.page), []).append(chunk)

    selected: dict[str, EvidenceChunk] = {}
    for cit in citations:
        page_chunks = by_page.get((cit.doc_id, cit.page), [])
        norm_quote = _normalize_text(cit.quote)
        matched = [
            chunk
            for chunk in page_chunks
            if norm_quote and norm_quote in _normalize_text(chunk.content)
        ]
        if not matched:
            matched = page_chunks
        for chunk in matched:
            selected[chunk.chunk_id] = chunk

    return list(selected.values())


def _format_math_trace(math_trace: list[Any]) -> str:
    lines: list[str] = []
    for step in math_trace:
        if isinstance(step, dict):
            step_id = step.get("step_id", "")
            expression = step.get("expression", "")
            inputs = step.get("inputs", {})
            result = step.get("result", "")
            unit = step.get("unit", "")
        else:
            step_id = getattr(step, "step_id", "")
            expression = getattr(step, "expression", "")
            inputs = getattr(step, "inputs", {})
            result = getattr(step, "result", "")
            unit = getattr(step, "unit", "")
        unit_suffix = f" {unit}" if unit else ""
        lines.append(
            f"- {step_id}: {expression} with inputs={inputs} => {result}{unit_suffix}"
        )
    return "\n".join(lines)


def verify_stage2_entailment(
    answer: str,
    citations: list[Citation],
    evidence: list[EvidenceChunk],
    llm_client: Any,
    math_trace: list[Any] | None = None,
    question: str = "",
) -> VerificationCheck:
    """Run Stage-2 LLM entailment verification (fail-closed)."""
    if not answer.strip():
        return VerificationCheck(
            stage="entailment",
            check_name="claim_support",
            passed=False,
            detail="Cannot verify entailment for an empty answer.",
        )

    if not citations:
        return VerificationCheck(
            stage="entailment",
            check_name="claim_support",
            passed=False,
            detail="Cannot verify entailment without citations.",
        )

    cited_chunks = _select_cited_chunks(citations, evidence)
    if not cited_chunks:
        return VerificationCheck(
            stage="entailment",
            check_name="claim_support",
            passed=False,
            detail="No cited evidence chunks available for entailment verification.",
        )

    evidence_block = "\n\n".join(
        f"[{chunk.chunk_id} | {chunk.doc_id} p.{chunk.page} | {chunk.source_type}]\n{chunk.content}"
        for chunk in cited_chunks
    )
    math_block = ""
    if math_trace:
        math_block = (
            "VERIFIED PYTHON MATH TRACE:\n"
            f"{_format_math_trace(math_trace)}\n"
            "Every number in VERIFIED PYTHON MATH TRACE was already computed and verified "
            "deterministically in Stage-1 — do NOT reject the draft answer for containing "
            "these computed results.\n\n"
        )
    question_block = f"AUDITOR QUESTION:\n{question.strip()}\n\n" if question.strip() else ""
    prompt = (
        f"{question_block}"
        "CITED EVIDENCE:\n"
        f"{evidence_block}\n\n"
        f"{math_block}"
        "DRAFT ANSWER:\n"
        f"{answer}\n\n"
        "Are all qualitative and non-numeric claims in the draft answer strictly entailed "
        "by the cited evidence above AND responsive to the exact fiscal year, company, and scope "
        "in the AUDITOR QUESTION? Reject (supported: false) if the answer substitutes a different "
        "fiscal year/geography than asked, or is an incomplete placeholder. Note: exact calculated "
        "percentages/ratios come from a verified Python sandbox and should not be rejected solely "
        "for not appearing verbatim.\n"
        "Note: standard SEC disclosures stating legal proceedings will not have a "
        "material adverse effect entail 'No material ongoing legal battles'.\n"
        "Do NOT reject an answer solely for directly addressing a conditional applicability "
        "framing posed in the AUDITOR QUESTION (such as stating whether a metric is applicable "
        "or useful for the company's reported statement structure).\n"
        "Standard financial conclusions that directly follow from a verified math_trace "
        "calculation or cited statement comparison (e.g., quick ratio above 1.0 indicating "
        "healthy liquidity, or a higher ratio indicating improvement), as well as answers "
        "following an explicit conditional fallback stated in the AUDITOR QUESTION "
        "(e.g., stating 0 when a line item is absent from the cited income statement), "
        "ARE strictly supported.\n"
        "Reject (supported: false) if the draft answer claims the requested figure, geography, "
        "or year is not provided or not disclosed in the evidence (missing information must "
        "trigger abstention, not a verified answer).\n"
        'Return JSON ONLY: {"supported": true|false, "reason": "..."}'
    )

    stage2_think = bool(getattr(getattr(llm_client, "settings", None), "stage2_think", False))
    try:
        try:
            raw = llm_client.complete(
                prompt,
                system_prompt=_ENTAILMENT_SYSTEM_PROMPT,
                temperature=0.0,
                json_mode=True,
                think=stage2_think,
            )
        except TypeError:
            raw = llm_client.complete(
                prompt,
                system_prompt=_ENTAILMENT_SYSTEM_PROMPT,
                temperature=0.0,
            )
        data = parse_llm_json(raw)
    except ValueError as exc:
        return VerificationCheck(
            stage="entailment",
            check_name="claim_support",
            passed=False,
            detail=f"Entailment check failed closed (invalid LLM output): {exc}",
        )
    except Exception as exc:
        return VerificationCheck(
            stage="entailment",
            check_name="claim_support",
            passed=False,
            detail=f"Entailment check failed closed (LLM error): {exc}",
        )

    reason = str(data.get("reason") or "").strip()
    if data.get("supported") is True:
        return VerificationCheck(
            stage="entailment",
            check_name="claim_support",
            passed=True,
            detail=reason or "All qualitative claims supported by cited evidence.",
        )

    return VerificationCheck(
        stage="entailment",
        check_name="claim_support",
        passed=False,
        detail=reason or "Entailment check rejected unsupported claims in answer.",
    )
