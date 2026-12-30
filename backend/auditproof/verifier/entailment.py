"""Stage-2 LLM entailment verifier for AuditProof.

Verifies that qualitative and non-numeric claims in a draft answer are strictly
entailed by the cited evidence chunks. Always fails closed when the verifier
cannot parse valid JSON or when ``supported`` is not strictly ``True``.
"""

from __future__ import annotations

import json
import re
from typing import Any

from auditproof.llm_client import complete_with_options
from auditproof.verifier.deterministic import (
    Citation,
    EvidenceChunk,
    VerificationCheck,
    is_raw_dict_answer,
)

_THINK_BLOCK_RE = re.compile(r"<think>.*?</think>", re.IGNORECASE | re.DOTALL)
_CODE_FENCE_RE = re.compile(r"```(?:json)?\s*(.*?)\s*```", re.IGNORECASE | re.DOTALL)

_ENTAILMENT_SYSTEM_PROMPT = (
    "You are a strict financial audit entailment verifier. "
    "Evaluate whether EVERY qualitative, causal, and non-numeric claim in the draft answer "
    "is strictly supported by the cited evidence chunks. "
    "Do not allow speculation, outside knowledge, or unsupported causal claims. "
    "Require strict entailment of the underlying factual claims, risks, and figures in exploratory "
    "answers about shocking or surprising disclosures, red flags, key risks, or notable highlights, "
    "and do not reject a draft solely because subjective wording from the question or cited page "
    "numbers verified in Stage-1 are absent verbatim from the filing text. "
    "Inline citation markers such as [cit_1], [cit_2], etc. are system-generated reference IDs "
    "whose verbatim quotes were ALREADY verified against the source chunks in Stage-1 — NEVER "
    "reject a draft answer because [cit_#] markers do not appear verbatim in the raw evidence text. "
    "When the AUDITOR QUESTION asks for a document summary, flowchart, Mermaid diagram, or "
    "structure diagram, a concise summary or fenced ```mermaid``` / text diagram built strictly "
    "from the cited headings, sections, and facts in the evidence IS strictly supported "
    "(Mermaid syntax such as `flowchart TD`, `graph TD`, `-->`, and node IDs like `A[...]`, "
    "`B[...]` is formatting, not an ungrounded claim; still reject any invented dates, sections, "
    "figures, or outside claims). "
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
    "REJECT (supported: false) if the draft answer conflates or substitutes a different "
    "financial concept, compensation type, line item, or subject population than what the "
    "cited text actually describes (for example: treating an executive's sign-on bonus as "
    "severance pay per departing mid-level manager, or treating a single contract/subsidiary "
    "figure as a company-wide figure). "
    "If the draft answer is written in another language (such as Arabic) and faithfully "
    "translates the cited English evidence while keeping all numbers, dates, and entities "
    "accurate, mark supported: true; still reject any invented, contradicted, or distorted claims. "
    'Respond ONLY with valid JSON: {"supported": true, "reason": "..."} '
    'or {"supported": false, "reason": "..."}.'
)

_MAX_ENTAILMENT_EVIDENCE_CHARS = 16000
_MAX_ENTAILMENT_CITATIONS_SHOWN = 20


def _normalize_text(text: str) -> str:
    return re.sub(r"\s+", " ", text.lower()).strip()


def parse_llm_json(raw: str) -> dict[str, Any]:
    """Strip Qwen3 ``<think>`` blocks / markdown fences and parse a JSON object."""
    if not isinstance(raw, str) or not raw.strip():
        raise ValueError("LLM response is empty.")

    cleaned = _THINK_BLOCK_RE.sub("", raw).strip()
    try:
        parsed = json.loads(cleaned)
    except json.JSONDecodeError:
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


def _format_citations_map(citations: list[Citation]) -> str:
    """Format a compact citation-ID to quote map so Stage-2 recognizes [cit_#] markers."""
    lines: list[str] = []
    for cit in citations[:_MAX_ENTAILMENT_CITATIONS_SHOWN]:
        clean_quote = " ".join(cit.quote.split())
        if len(clean_quote) > 140:
            clean_quote = clean_quote[:137].rstrip() + "..."
        lines.append(
            f'- [{cit.citation_id}] ({cit.doc_id} p.{cit.page}, {cit.source_type}): "{clean_quote}"'
        )
    if len(citations) > _MAX_ENTAILMENT_CITATIONS_SHOWN:
        remaining = len(citations) - _MAX_ENTAILMENT_CITATIONS_SHOWN
        lines.append(
            f"- (+{remaining} additional Stage-1 verified citations from the same cited chunks)"
        )
    return "\n".join(lines)


def _format_evidence_block(cited_chunks: list[EvidenceChunk]) -> str:
    if not cited_chunks:
        return ""
    parts: list[str] = []
    used = 0
    for idx, chunk in enumerate(cited_chunks):
        header = f"[{chunk.chunk_id} | {chunk.doc_id} p.{chunk.page} | {chunk.source_type}]\n"
        remaining_chunks = max(1, len(cited_chunks) - idx)
        remaining_chars = max(0, _MAX_ENTAILMENT_EVIDENCE_CHARS - used)
        # Guarantee every cited chunk receives head + tail coverage so trailing exceptions
        # on later cited chunks are never silently dropped before Stage-2 entailment.
        per_chunk_cap = max(260, (remaining_chars // remaining_chunks) - len(header) - 2)
        body = chunk.content
        if len(body) > per_chunk_cap:
            marker = "\n...[middle omitted]...\n"
            usable = max(180, per_chunk_cap - len(marker))
            head_len = usable // 2
            tail_len = usable - head_len
            body = body[:head_len].rstrip() + marker + body[-tail_len:].lstrip()
        block = header + body
        parts.append(block)
        used += len(block) + 2
    return "\n\n".join(parts)


def verify_stage2_entailment(
    answer: str,
    citations: list[Citation],
    evidence: list[EvidenceChunk],
    llm_client: Any,
    math_trace: list[Any] | None = None,
    question: str = "",
    *,
    model: str | None = None,
) -> VerificationCheck:
    """Run Stage-2 LLM entailment verification (fail-closed)."""
    if not answer.strip():
        return VerificationCheck(
            stage="entailment",
            check_name="claim_support",
            passed=False,
            detail="Cannot verify entailment for an empty answer.",
        )

    if is_raw_dict_answer(answer):
        return VerificationCheck(
            stage="entailment",
            check_name="claim_support",
            passed=False,
            detail="Answer must be plain English prose, not a raw serialized dict or JSON object.",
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

    evidence_block = _format_evidence_block(cited_chunks)
    citations_map_block = (
        "VERIFIED CITATIONS MAP (all [cit_#] markers below were deterministically verified "
        "verbatim against CITED EVIDENCE in Stage-1 — do NOT reject the draft answer because "
        "[cit_#] tags are system-generated markers rather than raw text in the PDF):\n"
        f"{_format_citations_map(citations)}\n\n"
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
        f"{citations_map_block}"
        f"{math_block}"
        "DRAFT ANSWER:\n"
        f"{answer}\n\n"
        "Are all qualitative and non-numeric claims in the draft answer strictly entailed "
        "by the cited evidence above AND responsive to the exact fiscal year, company, and scope "
        "in the AUDITOR QUESTION? Reject (supported: false) if the answer substitutes a different "
        "fiscal year/geography than asked, or is an incomplete placeholder. Also reject if the "
        "answer invents facts, dates, or sections not present in CITED EVIDENCE. Note: exact "
        "calculated percentages/ratios come from a verified Python sandbox and inline [cit_#] "
        "tags are system-generated markers already verified in Stage-1 — do NOT reject solely "
        "because [cit_#] markers do not appear in raw chunk text.\n"
        "When the AUDITOR QUESTION asks for a summary or text/ASCII diagram of the document, "
        "accept concise summaries and text structure diagrams built strictly from cited sections, "
        "headings, and facts in CITED EVIDENCE.\n"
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
        "trigger abstention, not a verified answer). Also REJECT (supported: false) if the draft "
        "answer substitutes a different financial concept, compensation type, line item, or "
        "population than what CITED EVIDENCE actually states (e.g., calling a sign-on bonus "
        "'severance', or applying an individual executive's contract term to all employees).\n"
        'Return JSON ONLY: {"supported": true|false, "reason": "..."}'
    )

    stage2_think = bool(getattr(getattr(llm_client, "settings", None), "stage2_think", False))
    try:
        raw = complete_with_options(
            llm_client.complete,
            prompt,
            system_prompt=_ENTAILMENT_SYSTEM_PROMPT,
            model=model,
            json_mode=True,
            think=stage2_think,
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
