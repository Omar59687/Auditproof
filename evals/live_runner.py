"""Live 4-stage FinanceBench ablation runner for AuditProof Milestone 4.

Implements the four ablation stages specified in docs/EVAL_PLAN.md:
  1. S1_NaiveRAG       — flat PyMuPDF text chunking + unfiltered vector search (BM25 fallback) + direct LLM
  2. S2_TablesAndTree  — AuditProof 4-lane parser + TOC tree + HybridRetriever + metadata filter + direct LLM
  3. S3_MathSandbox    — + iterative footnote hops + structured JSON + AST math sandbox (no Stage-1/2 rejection)
  4. S4_FullAuditProof — production AuditOrchestrator (strict_mode=True) with Two-Stage Verification Gate
"""

from __future__ import annotations

from contextlib import closing
import json
from pathlib import Path
import re
import time
from typing import Any

from auditproof.engine.math_sandbox import (
    MathStep,
    SandboxEvalError,
    SandboxSecurityError,
    evaluate_math,
)
from auditproof.engine.orchestrator import (
    ABSTENTION_ANSWER,
    AuditOrchestrator,
    QueryFilters,
    QueryRequest,
    _FORMAT_SYSTEM_PROMPT,
    _ORCHESTRATOR_SYSTEM_PROMPT,
    _extract_note_refs,
    _is_note_in_context,
    _resolve_confidence,
    _resolve_source_type,
    _substitute_math_placeholders,
)
from auditproof.ingest.normalizer import parse_financial_number
from auditproof.ingest.pdf_parser import load_cached_document, parse_pdf
from auditproof.retrieval.hybrid import HybridRetriever, LocalVectorIndex
from auditproof.storage.db import AuditStore
from auditproof.verifier.deterministic import Citation
from auditproof.verifier.entailment import parse_llm_json

from evals.metrics import (
    EvalPrediction,
    EvalQuestion,
    FailureMode,
    Verdict,
    grade_numeric_answer,
    infer_gold_decimals,
)

EMBED_BATCH_SIZE = 32
EMBED_MAX_CHARS = 2500
FLAT_CHUNK_SIZE = 1800
FLAT_CHUNK_OVERLAP = 200
EVIDENCE_MAX_CHARS = 12000
S3_NOTE_SCAN_CHUNKS = 4
S3_MAX_NOTE_HOPS = 2
S3_CHUNKS_PER_NOTE = 2

_DIRECT_QA_SYSTEM_PROMPT = (
    "You are a financial document QA assistant. Answer the question concisely using "
    "only the provided filing excerpts. If the excerpts do not contain the answer, "
    "say clearly that it is not disclosed or cannot be determined."
)

_QUAL_JUDGE_SYSTEM_PROMPT = (
    "You are a financial grading judge. Compare the predicted answer to the "
    "gold answer for the question. Ignore citation markers such as [cit_1]. "
    "Focus on factual and numeric equivalence: if the predicted answer conveys "
    "the same core figure, yes/no conclusion, or factual answer as the gold "
    "answer using equivalent financial line-item wording (for example, "
    '"restructuring and impairment charges: $411 million" vs '
    '"restructuring costs: $411 million"), mark "correct": true. '
    'Mark "correct": false ONLY when the core fact, conclusion, polarity, or '
    "key number contradicts or misses the gold answer. "
    "Respond ONLY with valid JSON: "
    '{"correct": true, "reason": "..."} or {"correct": false, "reason": "..."}.'
)

_SLUG_RE = re.compile(r"[^a-z0-9]+")
_CITATION_MARKER_RE = re.compile(r"\[cit_[^\]]*\]", re.IGNORECASE)
_PURE_FOUR_DIGIT_RE = re.compile(r"^\d{4}$")
_EXPR_PLACEHOLDER_RE = re.compile(r"\{\{\s*([a-zA-Z_][a-zA-Z0-9_]*)\s*\}\}")
_STRAY_PLACEHOLDER_RE = re.compile(r"\s*\{\{\s*[a-zA-Z0-9_]+\s*\}\}")
_LINE_ID_TOKEN_RE = re.compile(r"^\s*\[?\s*(L\d+)\s*\]?\s*$", re.IGNORECASE)
_LINE_CITATION_RE = re.compile(r"\[([Ll]\d+(?:\s*,\s*[Ll]\d+)*)\]")

_UNIT_MULTIPLIERS: dict[str, float] = {
    "billion": 1_000_000_000.0,
    "billions": 1_000_000_000.0,
    "bn": 1_000_000_000.0,
    "b": 1_000_000_000.0,
    "million": 1_000_000.0,
    "millions": 1_000_000.0,
    "mm": 1_000_000.0,
    "m": 1_000_000.0,
    "thousand": 1_000.0,
    "thousands": 1_000.0,
    "k": 1_000.0,
    "unit": 1.0,
    "units": 1.0,
    "dollar": 1.0,
    "dollars": 1.0,
    "usd": 1.0,
    "exact": 1.0,
}

_PERCENT_UNITS = frozenset({"%", "percent", "percentage", "pct"})

_CANDIDATE_NUM_RE = re.compile(
    r"(?<![A-Za-z0-9_])"
    r"(?P<raw>"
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
    r"(?:\s*(?P<unit>billions?|millions?|thousands?|bn|mm|percent|percentage)\b|(?P<suffix>[BMK]\b))?",
    re.IGNORECASE,
)

_REFUSAL_RE = re.compile(
    r"\b(?:"
    r"cannot\s+be\s+determined"
    r"|unable\s+to\s+determine"
    r"|not\s+disclosed"
    r"|does\s+not\s+disclose"
    r"|doesn'?t\s+disclose"
    r"|does\s+not\s+contain"
    r"|does\s+not\s+provide"
    r"|not\s+provided"
    r"|not\s+available"
    r"|not\s+reported"
    r"|not\s+mentioned"
    r"|not\s+specified"
    r"|insufficient\s+(?:information|evidence|data|context)"
    r"|no\s+(?:information|data|evidence|breakdown|disclosure)"
    r"|cannot\s+answer"
    r"|not\s+found\s+in"
    r")\b",
    re.IGNORECASE,
)

_REFUSAL_LEAD_RE = re.compile(
    r"^\s*(?:(?:sorry|unfortunately|based\s+on\s+the\s+(?:provided\s+)?(?:excerpts?|filing|documents?|context|text))[,\s]+)*"
    r"(?:"
    r"not\s+(?:disclosed|provided|available|reported|mentioned|specified|found)\b"
    r"|insufficient\s+(?:information|evidence|data|context)\b"
    r"|cannot\s+(?:be\s+determined|answer|determine)\b"
    r"|can'?t\s+(?:be\s+determined|answer|determine)\b"
    r"|unable\s+to\s+(?:determine|answer|find|confirm)\b"
    r"|no\s+(?:information|data|evidence|breakdown|disclosure)\b"
    r"|the\s+(?:provided\s+)?(?:excerpts?|filing|documents?|context|text)\s+(?:do|does)\s+not\b"
    r"|there\s+is\s+(?:no|insufficient)\s+(?:information|data|evidence|breakdown|disclosure)\b"
    r"|this\s+(?:information|data|figure|metric|detail|value|question)\s+(?:is\s+not|cannot|is\s+unavailable)\b"
    r"|i\s+(?:cannot|can'?t|am\s+unable|do\s+not\s+have)\b"
    r")",
    re.IGNORECASE,
)

_CONTRAST_CLAUSE_RE = re.compile(r"\b(?:but|however|although|though|while)\b", re.IGNORECASE)

_OUTFLOW_QUESTION_RE = re.compile(
    r"\b(?:capex|capital\s+expenditures?|additions\s+to\s+property|"
    r"cash\s+paid|outflow|cost\s+of|spending|purchases\s+of\s+property)\b",
    re.IGNORECASE,
)

_POLARITY_RE = re.compile(r"^\s*(yes|no)\b", re.IGNORECASE)
_STOP_WORDS = frozenset(
    {
        "a",
        "an",
        "and",
        "are",
        "as",
        "at",
        "be",
        "by",
        "did",
        "do",
        "does",
        "for",
        "from",
        "had",
        "has",
        "have",
        "in",
        "is",
        "it",
        "its",
        "of",
        "on",
        "or",
        "that",
        "the",
        "their",
        "this",
        "to",
        "was",
        "were",
        "which",
        "with",
    }
)


def _slugify(value: str) -> str:
    return _SLUG_RE.sub("_", value.lower()).strip("_")


def resolve_pdf_path(pdf_dir: Path, doc_id: str) -> Path:
    """Resolve a benchmark doc_id to a PDF file inside pdf_dir (case-insensitive slug match)."""
    directory = Path(pdf_dir)
    if not directory.exists():
        raise FileNotFoundError(f"PDF directory does not exist for {doc_id!r}: {directory}")

    target_slug = _slugify(doc_id)
    for entry in sorted(directory.iterdir()):
        if entry.is_file() and entry.suffix.lower() == ".pdf":
            if _slugify(entry.stem) == target_slug:
                return entry
    raise FileNotFoundError(f"PDF not found for doc_id {doc_id!r} in {directory}")


def chunk_texts(
    text: str,
    *,
    chunk_size: int = FLAT_CHUNK_SIZE,
    overlap: int = FLAT_CHUNK_OVERLAP,
) -> list[str]:
    """Split text into overlapping flat character windows."""
    cleaned = text.strip()
    if not cleaned:
        return []
    if len(cleaned) <= chunk_size:
        return [cleaned]

    step = max(1, chunk_size - max(0, overlap))
    chunks: list[str] = []
    start = 0
    while start < len(cleaned):
        end = start + chunk_size
        piece = cleaned[start:end].strip()
        if piece:
            chunks.append(piece)
        if end >= len(cleaned):
            break
        start += step
    return chunks


def build_flat_chunks(
    pdf_path: Path,
    *,
    doc_id: str,
    chunk_size: int = FLAT_CHUNK_SIZE,
    overlap: int = FLAT_CHUNK_OVERLAP,
) -> list[dict[str, Any]]:
    """Extract flat PyMuPDF text chunks with no table extraction, unit normalization, or TOC."""
    try:
        import pymupdf as fitz
    except ImportError:  # pragma: no cover - legacy PyMuPDF alias
        import fitz

    chunks: list[dict[str, Any]] = []
    with fitz.open(Path(pdf_path)) as doc:
        for page_idx in range(len(doc)):
            page_num = page_idx + 1
            page = doc[page_idx]
            rect = page.rect
            page_text = str(page.get_text("text") or "")
            bbox = [0.0, 0.0, float(rect.width), float(rect.height)]
            for idx, piece in enumerate(
                chunk_texts(page_text, chunk_size=chunk_size, overlap=overlap),
                start=1,
            ):
                chunks.append(
                    {
                        "chunk_id": f"{doc_id}_flat_p{page_num}_c{idx}",
                        "doc_id": doc_id,
                        "page": page_num,
                        "section": "",
                        "source_type": "text",
                        "confidence": "EXTRACTED",
                        "bbox": bbox,
                        "unit_scale": "unknown",
                        "content": piece,
                        "summary": "",
                    }
                )
    return chunks


def _canonical_unit(raw_unit: str | None) -> str:
    if not raw_unit:
        return ""
    return raw_unit.strip().lower().rstrip(".,;")


def _convert_unit(value: float, from_unit: str | None, to_unit: str | None) -> float:
    src = _canonical_unit(from_unit)
    dst = _canonical_unit(to_unit)
    if not src or not dst or src == dst:
        return value
    if src in _PERCENT_UNITS and dst == "ratio":
        return value / 100.0
    if src in _PERCENT_UNITS or dst in _PERCENT_UNITS:
        return value
    src_mult = _UNIT_MULTIPLIERS.get(src)
    dst_mult = _UNIT_MULTIPLIERS.get(dst)
    if src_mult is None or dst_mult is None:
        return value
    return value * (src_mult / dst_mult)


def _extract_numeric_pairs(text: str, *, target_unit: str | None = None) -> list[tuple[float, str]]:
    """Extract (converted_value, raw_unit) pairs from text, skipping citation tags and years."""
    if not text:
        return []
    cleaned = _CITATION_MARKER_RE.sub(" ", text)
    results: list[tuple[float, str]] = []
    for match in _CANDIDATE_NUM_RE.finditer(cleaned):
        raw_num = match.group("raw")
        stripped = raw_num.strip()
        if _PURE_FOUR_DIGIT_RE.match(stripped):
            year_val = int(stripped)
            if 1990 <= year_val <= 2035:
                prefix = cleaned[: match.start()]
                if re.search(r"(?:\bFY|\bin|\bfrom|\bto|\byear|\bfiscal)\s*$", prefix, re.IGNORECASE):
                    continue
        value = parse_financial_number(stripped)
        if value is None:
            continue
        raw_unit = (match.group("unit") or match.group("suffix") or "").strip().lower()
        if not raw_unit and "%" in stripped:
            raw_unit = "%"
        converted = _convert_unit(value, raw_unit or None, target_unit)
        results.append((converted, raw_unit))
    return results


def extract_numeric_candidates(text: str, *, target_unit: str | None = None) -> list[float]:
    """Extract numeric candidates from text converted to target_unit when scales are present."""
    return [val for val, _ in _extract_numeric_pairs(text, target_unit=target_unit)]


def _has_fabricated_numbers(text: str) -> bool:
    """Return True if text contains any non-year numeric value."""
    cleaned = _CITATION_MARKER_RE.sub(" ", text)
    for match in _CANDIDATE_NUM_RE.finditer(cleaned):
        stripped = match.group("raw").strip()
        digits_only = stripped.replace(",", "")
        if _PURE_FOUR_DIGIT_RE.match(digits_only):
            year_val = int(digits_only)
            if 1990 <= year_val <= 2035:
                continue
        if parse_financial_number(stripped) is not None:
            return True
    return False


def is_refusal_text(text: str) -> bool:
    """Return True if free-text response genuinely refuses to answer due to missing data."""
    if not text or not text.strip():
        return True
    cleaned = " ".join(text.split())
    if _REFUSAL_LEAD_RE.search(cleaned):
        return True
    sentences = [s for s in re.split(r"(?<=[.!?])\s+", cleaned) if s]
    if len(sentences) == 1 and len(cleaned) <= 140:
        match = _REFUSAL_RE.search(cleaned)
        if match and not _CONTRAST_CLAUSE_RE.search(cleaned[: match.start()]):
            return True
    return False


def _content_word_set(text: str) -> set[str]:
    tokens = re.findall(r"[a-z0-9]+", text.lower())
    return {tok for tok in tokens if tok not in _STOP_WORDS and len(tok) > 1}


def _extract_polarity(text: str) -> str | None:
    match = _POLARITY_RE.match(text or "")
    return match.group(1).lower() if match else None


def grade_qualitative_answer(
    question: str,
    predicted_answer: str,
    gold_answer: str,
    *,
    llm_client: Any = None,
) -> bool:
    """Grade a qualitative/narrative answer with yes/no polarity, optional LLM judge, and token fallback."""
    pred = re.sub(r"\s+", " ", _CITATION_MARKER_RE.sub(" ", predicted_answer or "")).strip()
    pred = re.sub(r"\s+([.,;:])", r"\1", pred)
    gold = (gold_answer or "").strip()
    if not pred or not gold:
        return False

    gold_pol = _extract_polarity(gold)
    pred_pol = _extract_polarity(pred)
    if gold_pol is not None and pred_pol is not None and gold_pol != pred_pol:
        return False

    if llm_client is not None:
        prompt = (
            f"QUESTION:\n{question}\n\n"
            f"GOLD ANSWER:\n{gold}\n\n"
            f"PREDICTED ANSWER:\n{pred}\n\n"
            'Return JSON ONLY: {"correct": true|false, "reason": "..."}'
        )
        try:
            try:
                raw = llm_client.complete(
                    prompt,
                    system_prompt=_QUAL_JUDGE_SYSTEM_PROMPT,
                    temperature=0.0,
                    think=False,
                    json_mode=True,
                )
            except TypeError:
                raw = llm_client.complete(
                    prompt,
                    system_prompt=_QUAL_JUDGE_SYSTEM_PROMPT,
                    temperature=0.0,
                )
            data = parse_llm_json(raw)
            if isinstance(data.get("correct"), bool):
                return bool(data["correct"])
        except Exception:
            pass

    gold_tokens = _content_word_set(gold)
    pred_tokens = _content_word_set(pred)
    if not gold_tokens:
        return pred.lower() == gold.lower()
    recall = len(gold_tokens & pred_tokens) / len(gold_tokens)
    if gold_pol is not None and pred_pol == gold_pol:
        return recall >= 0.25
    return recall >= 0.4


def _dedupe_pages(chunks: list[dict[str, Any]]) -> list[int]:
    pages: list[int] = []
    seen: set[int] = set()
    for chunk in chunks:
        page = int(chunk["page"])
        if page not in seen:
            seen.add(page)
            pages.append(page)
    return pages


def _format_evidence_block(
    chunks: list[dict[str, Any]],
    max_chars: int = EVIDENCE_MAX_CHARS,
) -> str:
    if max_chars <= 0:
        return ""
    parts: list[str] = []
    total = 0
    for c in chunks:
        block = (
            f"[chunk_id={c['chunk_id']} | doc_id={c['doc_id']} | page={c['page']} | "
            f"section={c.get('section') or ''} | source_type={c.get('source_type') or 'text'} | "
            f"unit_scale={c.get('unit_scale') or 'unknown'}]\n{c.get('content') or ''}"
        )
        sep = 2 if parts else 0
        remaining = max_chars - total - sep
        if remaining <= 0:
            break
        if len(block) <= remaining:
            parts.append(block)
            total += sep + len(block)
        elif not parts:
            suffix = "\n... [truncated]"
            if remaining > len(suffix):
                parts.append(block[: remaining - len(suffix)] + suffix)
            else:
                parts.append(block[:remaining])
            break
        else:
            break
    return "\n\n".join(parts)


def _unwrap_math_expr_placeholders(expression: str) -> str:
    return _EXPR_PLACEHOLDER_RE.sub(r"\1", expression)


def _normalize_line_id(raw: Any) -> str | None:
    match = _LINE_ID_TOKEN_RE.match(str(raw or ""))
    return match.group(1).upper() if match else None


def _format_indexed_evidence_block(
    chunks: list[dict[str, Any]],
    max_chars: int = EVIDENCE_MAX_CHARS,
) -> tuple[str, dict[str, dict[str, Any]]]:
    """Format evidence chunks with [L1], [L2], ... line markers and return (text, line_index)."""
    if max_chars <= 0:
        return "", {}
    blocks: list[str] = []
    line_index: dict[str, dict[str, Any]] = {}
    total = 0
    line_num = 1
    truncated = False

    for c in chunks:
        header = (
            f"[chunk_id={c['chunk_id']} | doc_id={c['doc_id']} | page={c['page']} | "
            f"section={c.get('section') or ''} | source_type={c.get('source_type') or 'text'} | "
            f"unit_scale={c.get('unit_scale') or 'unknown'}]"
        )
        sep = 2 if blocks else 0
        remaining = max_chars - total - sep
        if remaining <= 0:
            break

        raw_lines = [line.strip() for line in str(c.get("content") or "").splitlines() if line.strip()]
        chunk_lines: list[str] = [header]
        chunk_len = len(header)
        if chunk_len > remaining:
            if not blocks:
                blocks.append(header[:remaining])
            break

        added_any_line = False
        for text in raw_lines:
            candidate_id = f"L{line_num}"
            rendered = f"[{candidate_id}] {text}"
            needed = 1 + len(rendered)
            if chunk_len + needed <= remaining:
                chunk_lines.append(rendered)
                chunk_len += needed
                line_index[candidate_id] = {"chunk": c, "text": text}
                line_num += 1
                added_any_line = True
            elif not blocks and not added_any_line:
                suffix = "... [truncated]"
                avail = remaining - chunk_len - 1
                prefix = f"[{candidate_id}] "
                if avail > len(prefix) + len(suffix):
                    clipped = text[: avail - len(prefix) - len(suffix)]
                    chunk_lines.append(f"{prefix}{clipped}{suffix}")
                    chunk_len += 1 + len(chunk_lines[-1])
                    line_index[candidate_id] = {"chunk": c, "text": clipped}
                    line_num += 1
                    added_any_line = True
                truncated = True
                break
            else:
                truncated = True
                break

        if added_any_line or not raw_lines:
            block = "\n".join(chunk_lines)
            blocks.append(block)
            total += sep + len(block)
        if truncated:
            break

    return "\n\n".join(blocks), line_index


def _build_citation(citation_id: str, chunk: dict[str, Any], quote: str) -> Citation:
    source_type = _resolve_source_type(chunk.get("source_type"))
    return Citation(
        citation_id=citation_id,
        doc_id=str(chunk["doc_id"]),
        filename=str(chunk.get("filename") or ""),
        company=str(chunk.get("company") or ""),
        fiscal_year=int(chunk.get("fiscal_year") or 0),
        page=int(chunk["page"]),
        section=str(chunk.get("section") or ""),
        source_type=source_type,
        confidence=_resolve_confidence(chunk.get("confidence"), source_type),
        unit_scale=str(chunk.get("unit_scale") or "unknown"),
        quote=quote,
        bbox=[float(x) for x in (chunk.get("bbox") or [])],
    )


def _resolve_s3_citations(
    payload: dict[str, Any],
    chunks_by_id: dict[str, dict[str, Any]],
    line_index: dict[str, dict[str, Any]],
) -> tuple[list[Citation], dict[str, str]]:
    """Resolve line_ids, {"line_id": ...}, and legacy {"chunk_id", "quote"} citations for S3."""
    citations: list[Citation] = []
    line_id_to_cit_id: dict[str, str] = {}

    def _add_line_citation(raw_line_id: Any, quote_override: str = "") -> None:
        line_id = _normalize_line_id(raw_line_id)
        if line_id is None or line_id in line_id_to_cit_id:
            return
        entry = line_index.get(line_id)
        if entry is None:
            return
        cit_id = f"cit_{len(citations) + 1}"
        line_id_to_cit_id[line_id] = cit_id
        quote = quote_override if quote_override else str(entry["text"])
        citations.append(_build_citation(cit_id, entry["chunk"], quote))

    raw_citations = payload.get("citations") or []
    if isinstance(raw_citations, list):
        for raw_cit in raw_citations:
            if not isinstance(raw_cit, dict):
                continue
            if raw_cit.get("line_id") is not None:
                _add_line_citation(
                    raw_cit.get("line_id"),
                    str(raw_cit.get("quote") or ""),
                )
                continue
            chunk = chunks_by_id.get(str(raw_cit.get("chunk_id") or ""))
            if chunk is None:
                continue
            cit_id = f"cit_{len(citations) + 1}"
            citations.append(_build_citation(cit_id, chunk, str(raw_cit.get("quote") or "")))

    raw_line_ids = payload.get("line_ids") or []
    if isinstance(raw_line_ids, list):
        for raw_line_id in raw_line_ids:
            _add_line_citation(raw_line_id)

    return citations, line_id_to_cit_id


def _replace_line_citations(answer: str, line_id_to_cit_id: dict[str, str]) -> str:
    if not line_id_to_cit_id:
        return answer

    def _sub(match: re.Match[str]) -> str:
        tokens = [tok.strip() for tok in match.group(1).split(",")]
        replaced = [line_id_to_cit_id.get(tok.upper(), tok) for tok in tokens]
        return "[" + ", ".join(replaced) + "]"

    return _LINE_CITATION_RE.sub(_sub, answer)


def _check_passed(verification_checks: list[dict[str, Any]], check_name: str) -> bool | None:
    for check in verification_checks:
        if check.get("check_name") == check_name:
            return bool(check.get("passed"))
    return None


def grade_prediction(
    *,
    question: EvalQuestion,
    stage_name: str,
    verdict: Verdict,
    predicted_answer: str,
    retrieved_pages: list[int],
    citations: list[dict[str, Any]],
    math_trace: list[dict[str, Any]],
    verification_checks: list[dict[str, Any]],
    latency_ms: float,
    llm_client: Any = None,
) -> EvalPrediction:
    """Grade a single model prediction across answerable, numeric, qualitative, and unanswerable cases."""
    effective_verdict: Verdict = verdict
    if (
        stage_name in {"S1_NaiveRAG", "S2_TablesAndTree"}
        and effective_verdict == "VERIFIED"
        and is_refusal_text(predicted_answer)
        and not _has_fabricated_numbers(predicted_answer)
    ):
        effective_verdict = "ABSTAINED"

    if not question.answerable:
        if effective_verdict == "ABSTAINED":
            return EvalPrediction(
                question_id=question.question_id,
                answerable=False,
                verdict="ABSTAINED",
                predicted_answer=predicted_answer,
                gold_pages=list(question.gold_pages),
                retrieved_pages=list(retrieved_pages),
                is_correct=None,
                hallucinated=False,
                latency_ms=latency_ms,
                failure_mode=None,
            )
        return EvalPrediction(
            question_id=question.question_id,
            answerable=False,
            verdict="VERIFIED",
            predicted_answer=predicted_answer,
            gold_pages=list(question.gold_pages),
            retrieved_pages=list(retrieved_pages),
            is_correct=None,
            hallucinated=True,
            latency_ms=latency_ms,
            failure_mode="reasoning_error",
        )

    if effective_verdict == "ABSTAINED":
        return EvalPrediction(
            question_id=question.question_id,
            answerable=True,
            verdict="ABSTAINED",
            predicted_answer=predicted_answer,
            gold_numeric=question.gold_numeric,
            gold_pages=list(question.gold_pages),
            retrieved_pages=list(retrieved_pages),
            is_correct=False,
            hallucinated=False,
            latency_ms=latency_ms,
            failure_mode="false_abstention",
        )

    is_correct = False
    predicted_numeric: float | None = None
    predicted_unit: str | None = question.gold_unit
    gold_hit_top5 = not question.gold_pages or any(
        page in retrieved_pages[:5] for page in question.gold_pages
    )

    if question.gold_numeric is not None:
        gold_decimals = infer_gold_decimals(question.gold_answer)
        gold_unit_canon = _canonical_unit(question.gold_unit)
        allow_abs_sign = bool(_OUTFLOW_QUESTION_RE.search(question.question))
        candidates: list[float] = []
        for step in reversed(math_trace):
            raw_res = step.get("result")
            if isinstance(raw_res, (int, float)):
                raw_float = float(raw_res)
                step_unit = str(step.get("unit") or "") or None
                step_unit_canon = _canonical_unit(step_unit)
                candidates.append(_convert_unit(raw_float, step_unit, question.gold_unit))
                if (
                    gold_unit_canon in _PERCENT_UNITS
                    and step_unit_canon in ("", "ratio")
                    and abs(raw_float) <= 1.0
                ):
                    candidates.append(raw_float * 100.0)
        candidates.extend(
            extract_numeric_candidates(predicted_answer, target_unit=question.gold_unit)
        )

        for cand in candidates:
            if grade_numeric_answer(
                cand,
                question.gold_numeric,
                rel_tol=0.01,
                gold_decimals=gold_decimals,
            ):
                is_correct = True
                predicted_numeric = cand
                break
            if allow_abs_sign and grade_numeric_answer(
                abs(cand),
                abs(question.gold_numeric),
                rel_tol=0.01,
                gold_decimals=gold_decimals,
            ):
                is_correct = True
                predicted_numeric = cand
                break

        if predicted_numeric is None and candidates:
            predicted_numeric = candidates[0]
    elif question.gold_answer:
        is_correct = grade_qualitative_answer(
            question.question,
            predicted_answer,
            question.gold_answer,
            llm_client=llm_client,
        )
    else:
        is_correct = bool(predicted_answer.strip())

    failure_mode: FailureMode | None = None
    hallucinated = False
    if not is_correct:
        if not gold_hit_top5:
            failure_mode = "retrieval_miss"
        elif question.category in {"yoy_growth", "operating_margin", "ratio"}:
            failure_mode = "math_error"
        else:
            failure_mode = "reasoning_error"

        if stage_name == "S4_FullAuditProof":
            grounding_ok = _check_passed(verification_checks, "numeric_grounding")
            hallucinated = grounding_ok is False or not citations
        else:
            hallucinated = True

    return EvalPrediction(
        question_id=question.question_id,
        answerable=True,
        verdict="VERIFIED",
        predicted_answer=predicted_answer,
        predicted_numeric=predicted_numeric,
        predicted_unit=predicted_unit,
        gold_numeric=question.gold_numeric,
        gold_pages=list(question.gold_pages),
        retrieved_pages=list(retrieved_pages),
        is_correct=is_correct,
        hallucinated=hallucinated,
        latency_ms=latency_ms,
        failure_mode=failure_mode,
    )


class LiveAblationRunner:
    """Runs the 4 ablation stages on real PDFs using cached SQLite stores and an LLMClient."""

    def __init__(
        self,
        *,
        llm_client: Any,
        pdf_dir: Path,
        work_dir: Path,
        output_dir: Path | None = None,
        rerank_fn: Any | None = None,
        enable_reranker: bool = True,
    ) -> None:
        self.llm_client = llm_client
        self.pdf_dir = Path(pdf_dir)
        self.work_dir = Path(work_dir)
        self.output_dir = Path(output_dir) if output_dir is not None else None
        self.work_dir.mkdir(parents=True, exist_ok=True)

        self.naive_store = AuditStore(self.work_dir / "naive.db")
        self.naive_vectors = LocalVectorIndex(self.work_dir / "naive.db")
        self.structured_store = AuditStore(self.work_dir / "structured.db")
        self.structured_vectors = LocalVectorIndex(self.work_dir / "structured.db")
        self._embed_available: bool | None = None
        if rerank_fn is not None:
            self._rerank_fn = rerank_fn
        elif enable_reranker:
            from auditproof.config import get_settings
            from auditproof.retrieval.reranker import make_flashrank_reranker

            cfg = get_settings()
            self._rerank_fn = make_flashrank_reranker(
                cache_dir=cfg.models_dir / "flashrank",
                model_name=cfg.reranker_model,
            )
        else:
            self._rerank_fn = None

    def _has_embeddings(self, vector_index: LocalVectorIndex, doc_id: str) -> bool:
        with closing(vector_index._connect()) as conn:
            row = conn.execute(
                "SELECT 1 FROM chunk_embeddings WHERE doc_id = ? LIMIT 1",
                (doc_id,),
            ).fetchone()
        return row is not None

    def _embed_single(self, text: str) -> list[float]:
        if self._embed_available is False:
            raise RuntimeError("Embeddings unavailable")
        vectors = self.llm_client.embed([text[:EMBED_MAX_CHARS]])
        if not vectors:
            raise RuntimeError("Empty embedding response")
        self._embed_available = True
        return vectors[0]

    def _embed_document(
        self,
        vector_index: LocalVectorIndex,
        doc_id: str,
        chunks: list[dict[str, Any]],
    ) -> None:
        if not chunks or self._embed_available is False:
            return
        if self._has_embeddings(vector_index, doc_id):
            return

        items: list[tuple[str, list[float]]] = []
        try:
            for start in range(0, len(chunks), EMBED_BATCH_SIZE):
                batch = chunks[start : start + EMBED_BATCH_SIZE]
                texts = [str(c.get("content") or "")[:EMBED_MAX_CHARS] for c in batch]
                vectors = self.llm_client.embed(texts)
                if len(vectors) != len(batch):
                    raise RuntimeError(
                        f"Embedding count mismatch: got {len(vectors)} for {len(batch)} chunks."
                    )
                for chunk, vec in zip(batch, vectors):
                    items.append((str(chunk["chunk_id"]), vec))
            self._embed_available = True
        except Exception:
            self._embed_available = False
            return

        vector_index.upsert_embeddings(doc_id, items)

    def _load_chunks_by_ids(self, store: AuditStore, chunk_ids: list[str]) -> list[dict[str, Any]]:
        if not chunk_ids:
            return []
        placeholders = ", ".join("?" for _ in chunk_ids)
        sql = f"""
            SELECT c.chunk_id, c.doc_id, d.filename, d.company, d.ticker,
                   d.fiscal_year, d.doc_type, c.page, c.section, c.source_type,
                   c.confidence, c.bbox_json, c.unit_scale, c.content, c.summary
            FROM chunks c
            JOIN documents d ON d.doc_id = c.doc_id
            WHERE c.chunk_id IN ({placeholders})
        """
        with closing(store._connect()) as conn:
            rows = conn.execute(sql, chunk_ids).fetchall()
        by_id: dict[str, dict[str, Any]] = {}
        for row in rows:
            raw_bbox = row["bbox_json"]
            by_id[str(row["chunk_id"])] = {
                "chunk_id": row["chunk_id"],
                "doc_id": row["doc_id"],
                "filename": row["filename"],
                "company": row["company"],
                "ticker": row["ticker"],
                "fiscal_year": row["fiscal_year"],
                "doc_type": row["doc_type"],
                "page": row["page"],
                "section": row["section"],
                "source_type": row["source_type"],
                "confidence": row["confidence"],
                "bbox": json.loads(raw_bbox) if raw_bbox else None,
                "unit_scale": row["unit_scale"],
                "content": row["content"],
                "summary": row["summary"],
            }
        return [by_id[cid] for cid in chunk_ids if cid in by_id]

    def ensure_ingested(self, questions: list[EvalQuestion]) -> None:
        """Ingest and embed all unique doc_ids referenced by questions into both stores."""
        docs_meta: dict[str, tuple[str, int]] = {}
        for q in questions:
            if q.doc_id not in docs_meta:
                docs_meta[q.doc_id] = (q.company, int(q.fiscal_year or 0))

        parsed_cache = self.work_dir / "parsed"
        for doc_id, (company, fiscal_year) in docs_meta.items():
            pdf_path = resolve_pdf_path(self.pdf_dir, doc_id)

            # 1. Naive store (flat PyMuPDF chunking, no tables, no unit norm, no TOC)
            if self.naive_store.get_document(doc_id) is None:
                flat_chunks = build_flat_chunks(pdf_path, doc_id=doc_id)
                page_count = max((int(c["page"]) for c in flat_chunks), default=0)
                self.naive_store.upsert_document(
                    doc={
                        "doc_id": doc_id,
                        "filename": pdf_path.name,
                        "company": company,
                        "fiscal_year": fiscal_year,
                        "doc_type": "10-K",
                        "page_count": page_count,
                    },
                    toc_nodes=[],
                    chunks=flat_chunks,
                    tables=[],
                )
                self._embed_document(self.naive_vectors, doc_id, flat_chunks)
            elif not self._has_embeddings(self.naive_vectors, doc_id) and self._embed_available is not False:
                with closing(self.naive_store._connect()) as conn:
                    rows = conn.execute(
                        "SELECT chunk_id, content FROM chunks WHERE doc_id = ? ORDER BY page, chunk_id",
                        (doc_id,),
                    ).fetchall()
                self._embed_document(
                    self.naive_vectors,
                    doc_id,
                    [{"chunk_id": r["chunk_id"], "content": r["content"]} for r in rows],
                )

            # 2. Structured store (AuditProof parse_pdf + tables + TOC + unit normalization)
            if self.structured_store.get_document(doc_id) is None:
                parsed = load_cached_document(parsed_cache, doc_id)
                if parsed is None:
                    parsed = parse_pdf(
                        pdf_path,
                        doc_id=doc_id,
                        company=company,
                        fiscal_year=fiscal_year,
                        cache_dir=parsed_cache,
                    )
                chunk_dicts = [c.model_dump() for c in parsed.chunks]
                self.structured_store.upsert_document(
                    doc={
                        "doc_id": parsed.doc_id,
                        "filename": parsed.filename,
                        "company": parsed.company,
                        "fiscal_year": parsed.fiscal_year,
                        "doc_type": parsed.doc_type,
                        "page_count": parsed.page_count,
                    },
                    toc_nodes=[n.model_dump() for n in parsed.toc_nodes],
                    chunks=chunk_dicts,
                    tables=[t.model_dump() for t in parsed.tables],
                )
                self._embed_document(self.structured_vectors, doc_id, chunk_dicts)
            elif (
                not self._has_embeddings(self.structured_vectors, doc_id)
                and self._embed_available is not False
            ):
                with closing(self.structured_store._connect()) as conn:
                    rows = conn.execute(
                        "SELECT chunk_id, content FROM chunks WHERE doc_id = ? ORDER BY page, chunk_id",
                        (doc_id,),
                    ).fetchall()
                self._embed_document(
                    self.structured_vectors,
                    doc_id,
                    [{"chunk_id": r["chunk_id"], "content": r["content"]} for r in rows],
                )

    def _make_hybrid_retriever(self) -> HybridRetriever:
        embed_fn = self._embed_single if self._embed_available is not False else None
        return HybridRetriever(
            store=self.structured_store,
            vector_index=self.structured_vectors if embed_fn is not None else None,
            embed_fn=embed_fn,
            rerank_fn=self._rerank_fn,
        )

    def _retrieve_naive(self, question: str, limit: int = 5) -> list[dict[str, Any]]:
        if self._embed_available is not False:
            try:
                q_vec = self._embed_single(question)
                hits = self.naive_vectors.search(q_vec, allowed_chunk_ids=None, limit=limit)
                if hits:
                    return self._load_chunks_by_ids(self.naive_store, [cid for cid, _ in hits])
            except Exception:
                self._embed_available = False
        return self.naive_store.search_bm25(question, limit=limit)

    def _run_s1_naive(self, q: EvalQuestion) -> tuple[Verdict, str, str | None, list[dict[str, Any]], list[dict[str, Any]], list[dict[str, Any]], list[int]]:
        chunks = self._retrieve_naive(q.question, limit=5)
        retrieved_pages = _dedupe_pages(chunks)
        if not chunks:
            return "ABSTAINED", "", "No chunks retrieved.", [], [], [], retrieved_pages
        prompt = (
            f"QUESTION:\n{q.question}\n\n"
            f"EXCERPTS:\n{_format_evidence_block(chunks)}\n\n"
            f"QUESTION (repeat):\n{q.question}\n\n"
            "Answer concisely:"
        )
        answer = str(
            self.llm_client.complete(
                prompt,
                system_prompt=_DIRECT_QA_SYSTEM_PROMPT,
                temperature=0.0,
            )
            or ""
        ).strip()
        verdict: Verdict = "VERIFIED" if answer else "ABSTAINED"
        return verdict, answer, None, [], [], [], retrieved_pages

    def _run_s2_tables_and_tree(self, q: EvalQuestion) -> tuple[Verdict, str, str | None, list[dict[str, Any]], list[dict[str, Any]], list[dict[str, Any]], list[int]]:
        retriever = self._make_hybrid_retriever()
        res = retriever.retrieve(q.question, company=q.company, doc_ids=[q.doc_id], top_k=8)
        chunks = res["chunks"]
        retrieved_pages = _dedupe_pages(chunks)
        if not chunks:
            return "ABSTAINED", "", "No chunks retrieved.", [], [], [], retrieved_pages
        prompt = (
            f"QUESTION:\n{q.question}\n\n"
            f"STRUCTURED EVIDENCE:\n{_format_evidence_block(chunks)}\n\n"
            f"QUESTION (repeat):\n{q.question}\n\n"
            "Answer concisely:"
        )
        answer = str(
            self.llm_client.complete(
                prompt,
                system_prompt=_DIRECT_QA_SYSTEM_PROMPT,
                temperature=0.0,
            )
            or ""
        ).strip()
        verdict: Verdict = "VERIFIED" if answer else "ABSTAINED"
        return verdict, answer, None, [], [], [], retrieved_pages

    def _run_s3_math_sandbox(self, q: EvalQuestion) -> tuple[Verdict, str, str | None, list[dict[str, Any]], list[dict[str, Any]], list[dict[str, Any]], list[int]]:
        retriever = self._make_hybrid_retriever()

        def _retrieve_fn(
            query: str,
            *,
            company: str | None = None,
            fiscal_years: list[int] | None = None,
            doc_ids: list[str] | None = None,
            limit: int = 8,
        ) -> list[dict[str, Any]]:
            return retriever.retrieve(
                query,
                company=company,
                fiscal_years=fiscal_years,
                doc_ids=doc_ids,
                top_k=limit,
            )["chunks"]

        initial = _retrieve_fn(q.question, company=q.company, doc_ids=[q.doc_id], limit=8)
        chunks_by_id: dict[str, dict[str, Any]] = {str(c["chunk_id"]): c for c in initial}
        attempted_notes: set[str] = set()
        recent = list(chunks_by_id.values())[:S3_NOTE_SCAN_CHUNKS]
        if recent:
            pending: list[str] = []
            pool = list(chunks_by_id.values())
            for chunk in recent:
                for note_ref in _extract_note_refs(str(chunk.get("content") or "")):
                    if note_ref not in attempted_notes and note_ref not in pending:
                        if not _is_note_in_context(note_ref, pool):
                            pending.append(note_ref)
                            if len(pending) >= S3_MAX_NOTE_HOPS:
                                break
                if len(pending) >= S3_MAX_NOTE_HOPS:
                    break
            for note_ref in pending[:S3_MAX_NOTE_HOPS]:
                attempted_notes.add(note_ref)
                for chunk in _retrieve_fn(
                    note_ref,
                    company=q.company,
                    doc_ids=[q.doc_id],
                    limit=S3_CHUNKS_PER_NOTE,
                ):
                    cid = str(chunk["chunk_id"])
                    if cid not in chunks_by_id:
                        chunks_by_id[cid] = chunk

        chunks = list(chunks_by_id.values())
        retrieved_pages = _dedupe_pages(chunks)
        if not chunks:
            return "ABSTAINED", ABSTENTION_ANSWER, "No evidence chunks retrieved.", [], [], [], retrieved_pages

        evidence_text, line_index = _format_indexed_evidence_block(chunks)
        prompt = (
            f"QUESTION:\n{q.question}\n\n"
            f"EVIDENCE CHUNKS:\n{evidence_text}\n\n"
            f"QUESTION (repeat):\n{q.question}\n\n"
            "Produce strictly grounded JSON matching the system instructions."
        )
        try:
            try:
                raw_llm = self.llm_client.complete(
                    prompt,
                    system_prompt=_ORCHESTRATOR_SYSTEM_PROMPT,
                    temperature=0.0,
                    json_mode=True,
                )
            except TypeError:
                raw_llm = self.llm_client.complete(
                    prompt,
                    system_prompt=_ORCHESTRATOR_SYSTEM_PROMPT,
                    temperature=0.0,
                )
            payload = parse_llm_json(raw_llm)
        except Exception as exc:
            return "ABSTAINED", ABSTENTION_ANSWER, f"Invalid LLM JSON: {exc}", [], [], [], retrieved_pages

        if payload.get("abstain") is True:
            reason = str(payload.get("reason") or "Model abstained.")
            return "ABSTAINED", ABSTENTION_ANSWER, reason, [], [], [], retrieved_pages

        math_trace: list[MathStep] = []
        prior_math_results: dict[str, float] = {}
        raw_math_calls = payload.get("math_calls") or []
        if isinstance(raw_math_calls, list):
            from auditproof.engine.orchestrator import _sanitize_math_inputs

            for idx, call in enumerate(raw_math_calls, start=1):
                if not isinstance(call, dict):
                    continue
                expr = _unwrap_math_expr_placeholders(str(call.get("expression") or ""))
                sanitized = _sanitize_math_inputs(expr, call.get("inputs"))
                merged_inputs = {**prior_math_results, **sanitized}
                try:
                    step = evaluate_math(
                        expr,
                        merged_inputs,
                        step_id=str(call.get("step_id") or f"math_{idx}"),
                        description=str(call.get("description") or ""),
                        unit=str(call.get("unit") or ""),
                    )
                    prior_math_results[step.step_id] = step.result
                    math_trace.append(step)
                except (SandboxSecurityError, SandboxEvalError) as exc:
                    return (
                        "ABSTAINED",
                        ABSTENTION_ANSWER,
                        f"Math sandbox rejected expression: {exc}",
                        [],
                        [s.model_dump() for s in math_trace],
                        [],
                        retrieved_pages,
                    )

        citations, line_id_to_cit_id = _resolve_s3_citations(payload, chunks_by_id, line_index)

        answer = str(payload.get("answer") or "").strip()
        if math_trace:
            if answer:
                answer = _substitute_math_placeholders(answer, math_trace)
            else:
                fmt_prompt = (
                    f"QUESTION:\n{q.question}\n\n"
                    f"VERIFIED MATH RESULTS:\n{json.dumps([s.model_dump() for s in math_trace])}\n\n"
                    "Write a concise factual answer using ONLY the verified numbers."
                )
                answer = str(
                    self.llm_client.complete(
                        fmt_prompt,
                        system_prompt=_FORMAT_SYSTEM_PROMPT,
                        temperature=0.0,
                    )
                    or ""
                ).strip()
        else:
            answer = _STRAY_PLACEHOLDER_RE.sub("", answer).strip()

        if answer and line_id_to_cit_id:
            answer = _replace_line_citations(answer, line_id_to_cit_id)

        verdict: Verdict = "VERIFIED" if answer else "ABSTAINED"
        return (
            verdict,
            answer,
            None,
            [c.model_dump() for c in citations],
            [s.model_dump() for s in math_trace],
            [],
            retrieved_pages,
        )

    def _run_s4_full_auditproof(self, q: EvalQuestion) -> tuple[Verdict, str, str | None, list[dict[str, Any]], list[dict[str, Any]], list[dict[str, Any]], list[int]]:
        retriever = self._make_hybrid_retriever()
        captured_chunks: list[dict[str, Any]] = []

        def _retriever_fn(
            query: str,
            *,
            company: str | None = None,
            fiscal_years: list[int] | None = None,
            doc_ids: list[str] | None = None,
            limit: int = 8,
        ) -> list[dict[str, Any]]:
            found = retriever.retrieve(
                query,
                company=company,
                fiscal_years=fiscal_years,
                doc_ids=doc_ids,
                top_k=limit,
            )["chunks"]
            captured_chunks.extend(found)
            return found

        orchestrator = AuditOrchestrator(
            store=self.structured_store,
            llm_client=self.llm_client,
            retriever_fn=_retriever_fn,
        )
        req = QueryRequest(
            question=q.question,
            filters=QueryFilters(doc_ids=[q.doc_id]),
            strict_mode=True,
        )
        resp = orchestrator.run(req)
        retrieved_pages = _dedupe_pages(captured_chunks)
        return (
            resp.verdict,
            resp.answer,
            resp.abstention_reason,
            [c.model_dump() for c in resp.citations],
            [s.model_dump() for s in resp.math_trace],
            [chk.model_dump() for chk in resp.verification.checks],
            retrieved_pages,
        )

    def _write_trace(
        self,
        *,
        stage_name: str,
        question: EvalQuestion,
        prediction: EvalPrediction,
        abstention_reason: str | None,
        citations: list[dict[str, Any]],
        math_trace: list[dict[str, Any]],
        verification_checks: list[dict[str, Any]],
    ) -> None:
        if self.output_dir is None:
            return
        trace_dir = self.output_dir / "traces" / stage_name
        trace_dir.mkdir(parents=True, exist_ok=True)
        payload = {
            "question_id": question.question_id,
            "stage_name": stage_name,
            "question": question.question,
            "doc_id": question.doc_id,
            "company": question.company,
            "fiscal_year": question.fiscal_year,
            "category": question.category,
            "answerable": question.answerable,
            "verdict": prediction.verdict,
            "answer": prediction.predicted_answer,
            "abstention_reason": abstention_reason,
            "gold_answer": question.gold_answer,
            "gold_numeric": question.gold_numeric,
            "gold_unit": question.gold_unit,
            "predicted_numeric": prediction.predicted_numeric,
            "predicted_unit": prediction.predicted_unit,
            "citations": citations,
            "math_trace": math_trace,
            "verification_checks": verification_checks,
            "retrieved_pages": prediction.retrieved_pages,
            "gold_pages": prediction.gold_pages,
            "is_correct": prediction.is_correct,
            "hallucinated": prediction.hallucinated,
            "failure_mode": prediction.failure_mode,
            "latency_ms": prediction.latency_ms,
        }
        (trace_dir / f"{question.question_id}.json").write_text(
            json.dumps(payload, indent=2),
            encoding="utf-8",
        )

    def __call__(self, stage_name: str, questions: list[EvalQuestion]) -> list[EvalPrediction]:
        self.ensure_ingested(questions)
        predictions: list[EvalPrediction] = []

        for idx, q in enumerate(questions, start=1):
            started = time.perf_counter()
            if stage_name == "S1_NaiveRAG":
                verdict, answer, reason, citations, math_trace, checks, ret_pages = self._run_s1_naive(q)
            elif stage_name == "S2_TablesAndTree":
                verdict, answer, reason, citations, math_trace, checks, ret_pages = self._run_s2_tables_and_tree(q)
            elif stage_name == "S3_MathSandbox":
                verdict, answer, reason, citations, math_trace, checks, ret_pages = self._run_s3_math_sandbox(q)
            elif stage_name == "S4_FullAuditProof":
                verdict, answer, reason, citations, math_trace, checks, ret_pages = self._run_s4_full_auditproof(q)
            else:
                raise ValueError(f"Unknown ablation stage: {stage_name!r}")

            latency_ms = round((time.perf_counter() - started) * 1000.0, 2)
            pred = grade_prediction(
                question=q,
                stage_name=stage_name,
                verdict=verdict,
                predicted_answer=answer,
                retrieved_pages=ret_pages,
                citations=citations,
                math_trace=math_trace,
                verification_checks=checks,
                latency_ms=latency_ms,
                llm_client=self.llm_client,
            )
            self._write_trace(
                stage_name=stage_name,
                question=q,
                prediction=pred,
                abstention_reason=reason,
                citations=citations,
                math_trace=math_trace,
                verification_checks=checks,
            )
            predictions.append(pred)
            r5_hit = (
                any(page in pred.retrieved_pages[:5] for page in pred.gold_pages)
                if pred.gold_pages
                else None
            )
            print(
                f"  [{stage_name} {idx}/{len(questions)}] {q.question_id} -> "
                f"{pred.verdict} (ok={pred.is_correct}, r@5={r5_hit}, {pred.latency_ms:.0f}ms)",
                flush=True,
            )

        return predictions
