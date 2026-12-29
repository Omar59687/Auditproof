"""Evaluation schemas, grading, metric aggregation, and reporting for AuditProof.

Implements the FinanceBench 4-stage ablation metrics specified in docs/EVAL_PLAN.md:
  - Accuracy (±1% relative tolerance for numeric answers)
  - Hallucination Rate (% of answered questions with hallucinated=True)
  - True Abstention Rate (% of unanswerable questions refused with verdict="ABSTAINED")
  - False Abstention Rate (% of answerable questions wrongly refused)
  - Retrieval Recall@5 (% of answerable questions with gold page in retrieved_pages[:5])
  - Latency p50 / p95 (ms)
  - Failure-mode breakdown across the 5 canonical root causes
"""

from __future__ import annotations

import csv
import math
from pathlib import Path
import re
import statistics
from typing import Literal

from pydantic import BaseModel, Field

from auditproof.ingest.normalizer import parse_financial_number

Verdict = Literal["VERIFIED", "ABSTAINED"]
QuestionCategory = Literal[
    "single_table_lookup",
    "yoy_growth",
    "operating_margin",
    "ratio",
    "narrative",
    "unanswerable",
]
FailureMode = Literal[
    "table_parse",
    "retrieval_miss",
    "math_error",
    "reasoning_error",
    "false_abstention",
]

FAILURE_MODES: tuple[FailureMode, ...] = (
    "table_parse",
    "retrieval_miss",
    "math_error",
    "reasoning_error",
    "false_abstention",
)

_ZERO_ABS_TOL = 1e-9
_REL_BOUNDARY_EPS = 1e-12

_CLEAN_NUMERIC_GOLD_RE = re.compile(
    r"^\s*"
    r"(?:\(\s*)?"
    r"[+-]?\s*(?:[$€£¥]\s*)?"
    r"(?:\(\s*)?"
    r"(?P<num>\d{1,3}(?:,\d{3})+(?:\.(?P<dec1>\d+))?|\d+(?:\.(?P<dec2>\d+))?)"
    r"\s*%?"
    r"\s*(?:\)\s*)?"
    r"(?:%|percent|percentage|pct|billions?|millions?|thousands?|bn|mm|b|m|k|usd|dollars?|x|times)?"
    r"\s*(?:\)\s*)?"
    r"\.?\s*$",
    re.IGNORECASE,
)


class EvalQuestion(BaseModel):
    """A single FinanceBench-style evaluation or unanswerable stress question."""

    question_id: str
    question: str
    company: str
    fiscal_year: int | None = None
    doc_id: str
    category: QuestionCategory
    answerable: bool = True
    gold_answer: str | None = None
    gold_numeric: float | None = None
    gold_unit: str | None = None
    gold_pages: list[int] = Field(default_factory=list)
    notes: str | None = None


class EvalPrediction(BaseModel):
    """Model prediction and trace metadata for one EvalQuestion under one stage."""

    question_id: str
    answerable: bool
    verdict: Verdict
    predicted_answer: str = ""
    predicted_numeric: float | None = None
    predicted_unit: str | None = None
    gold_numeric: float | None = None
    gold_pages: list[int] = Field(default_factory=list)
    retrieved_pages: list[int] = Field(default_factory=list)
    is_correct: bool | None = None
    hallucinated: bool = False
    latency_ms: float = 0.0
    failure_mode: FailureMode | None = None


class StageMetrics(BaseModel):
    """Aggregated evaluation metrics for a single ablation stage."""

    stage_name: str
    total_questions: int
    answerable_count: int
    unanswerable_count: int
    answered_count: int
    accuracy_pct: float
    hallucination_rate_pct: float
    true_abstention_rate_pct: float
    false_abstention_rate_pct: float
    retrieval_recall_at_5_pct: float
    p50_latency_ms: float
    p95_latency_ms: float
    failure_breakdown: dict[str, int]


def infer_gold_decimals(gold_answer: str | None) -> int | None:
    """Return printed decimal digits for a clean numeric gold_answer string, or None."""
    if not gold_answer:
        return None
    text = gold_answer.strip()
    if not text or text.count("(") != text.count(")"):
        return None
    match = _CLEAN_NUMERIC_GOLD_RE.match(text)
    if match is None:
        return None
    frac = match.group("dec1") or match.group("dec2")
    return len(frac) if frac is not None else 0


def grade_numeric_answer(
    predicted: float | None,
    gold: float,
    rel_tol: float = 0.01,
    *,
    gold_decimals: int | None = None,
) -> bool:
    """Return True if predicted matches gold within exact ±rel_tol relative tolerance
    or half-ULP rounding equivalence when gold_decimals is provided.

    Handles None, non-finite floats, negative gold values, and gold == 0.0 safely.
    Unlike math.isclose (which divides by max(|a|, |b|)), this compares strictly
    against rel_tol * abs(gold).
    """
    if predicted is None or rel_tol < 0:
        return False
    if not (math.isfinite(predicted) and math.isfinite(gold)):
        return False

    if gold == 0.0:
        if abs(predicted) <= _ZERO_ABS_TOL:
            return True
        if gold_decimals is not None and gold_decimals >= 0:
            half_ulp = 0.5 * (10.0 ** (-gold_decimals))
            return abs(predicted) <= half_ulp + _REL_BOUNDARY_EPS
        return False

    if abs(predicted - gold) <= (rel_tol * abs(gold)) + _REL_BOUNDARY_EPS:
        return True

    if gold_decimals is not None and gold_decimals >= 0:
        same_sign = (predicted > 0 and gold > 0) or (predicted < 0 and gold < 0)
        if same_sign:
            half_ulp = 0.5 * (10.0 ** (-gold_decimals))
            return abs(predicted - gold) <= half_ulp + _REL_BOUNDARY_EPS

    return False


def _pct(numerator: int, denominator: int) -> float:
    if denominator <= 0:
        return 0.0
    return round((numerator / denominator) * 100.0, 2)


def _percentile(values: list[float], pct: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    if len(ordered) == 1:
        return round(float(ordered[0]), 2)
    if pct == 50:
        return round(float(statistics.median(ordered)), 2)

    rank = (pct / 100.0) * (len(ordered) - 1)
    low = math.floor(rank)
    high = math.ceil(rank)
    if low == high:
        return round(float(ordered[low]), 2)
    weight = rank - low
    interpolated = ordered[low] * (1.0 - weight) + ordered[high] * weight
    return round(float(interpolated), 2)


def _is_prediction_correct(pred: EvalPrediction) -> bool:
    if pred.verdict == "ABSTAINED":
        return False
    if pred.is_correct is not None:
        return pred.is_correct
    if pred.gold_numeric is None:
        return False

    numeric_value = pred.predicted_numeric
    if numeric_value is None and pred.predicted_answer:
        numeric_value = parse_financial_number(pred.predicted_answer)

    return grade_numeric_answer(numeric_value, pred.gold_numeric)


def compute_stage_metrics(
    stage_name: str,
    predictions: list[EvalPrediction],
) -> StageMetrics:
    """Compute all docs/EVAL_PLAN.md metrics for one ablation stage."""
    answerable = [p for p in predictions if p.answerable]
    unanswerable = [p for p in predictions if not p.answerable]
    answered = [p for p in predictions if p.verdict != "ABSTAINED"]

    correct_count = sum(1 for p in answerable if _is_prediction_correct(p))
    hallucinated_count = sum(1 for p in answered if p.hallucinated)
    true_abstentions = sum(1 for p in unanswerable if p.verdict == "ABSTAINED")
    false_abstentions = sum(1 for p in answerable if p.verdict == "ABSTAINED")

    recall_eligible = [p for p in answerable if p.gold_pages]
    recall_hits = sum(
        1
        for p in recall_eligible
        if any(page in p.retrieved_pages[:5] for page in p.gold_pages)
    )

    latencies = [float(p.latency_ms) for p in predictions]

    failure_breakdown: dict[str, int] = {mode: 0 for mode in FAILURE_MODES}
    for pred in predictions:
        if pred.failure_mode is not None:
            failure_breakdown[pred.failure_mode] += 1
        elif pred.answerable and pred.verdict == "ABSTAINED":
            failure_breakdown["false_abstention"] += 1

    return StageMetrics(
        stage_name=stage_name,
        total_questions=len(predictions),
        answerable_count=len(answerable),
        unanswerable_count=len(unanswerable),
        answered_count=len(answered),
        accuracy_pct=_pct(correct_count, len(answerable)),
        hallucination_rate_pct=_pct(hallucinated_count, len(answered)),
        true_abstention_rate_pct=_pct(true_abstentions, len(unanswerable)),
        false_abstention_rate_pct=_pct(false_abstentions, len(answerable)),
        retrieval_recall_at_5_pct=_pct(recall_hits, len(recall_eligible)),
        p50_latency_ms=_percentile(latencies, 50),
        p95_latency_ms=_percentile(latencies, 95),
        failure_breakdown=failure_breakdown,
    )


def write_ablation_reports(
    results: list[StageMetrics],
    output_dir: Path,
) -> tuple[Path, Path]:
    """Write ablation_summary.csv and a publication-ready ablation_report.md."""
    output_dir.mkdir(parents=True, exist_ok=True)
    csv_path = output_dir / "ablation_summary.csv"
    md_path = output_dir / "ablation_report.md"

    fieldnames = [
        "stage_name",
        "total_questions",
        "answerable_count",
        "unanswerable_count",
        "answered_count",
        "accuracy_pct",
        "hallucination_rate_pct",
        "true_abstention_rate_pct",
        "false_abstention_rate_pct",
        "retrieval_recall_at_5_pct",
        "p50_latency_ms",
        "p95_latency_ms",
        *FAILURE_MODES,
    ]

    with csv_path.open("w", encoding="utf-8", newline="") as fh:
        writer = csv.DictWriter(fh, fieldnames=fieldnames)
        writer.writeheader()
        for res in results:
            row = {
                "stage_name": res.stage_name,
                "total_questions": res.total_questions,
                "answerable_count": res.answerable_count,
                "unanswerable_count": res.unanswerable_count,
                "answered_count": res.answered_count,
                "accuracy_pct": f"{res.accuracy_pct:.2f}",
                "hallucination_rate_pct": f"{res.hallucination_rate_pct:.2f}",
                "true_abstention_rate_pct": f"{res.true_abstention_rate_pct:.2f}",
                "false_abstention_rate_pct": f"{res.false_abstention_rate_pct:.2f}",
                "retrieval_recall_at_5_pct": f"{res.retrieval_recall_at_5_pct:.2f}",
                "p50_latency_ms": f"{res.p50_latency_ms:.2f}",
                "p95_latency_ms": f"{res.p95_latency_ms:.2f}",
            }
            for mode in FAILURE_MODES:
                row[mode] = res.failure_breakdown.get(mode, 0)
            writer.writerow(row)

    lines: list[str] = [
        "# AuditProof — 4-Stage Ablation Report",
        "",
        "## Summary Table",
        "",
        "| Stage | Questions (Ans / Unans) | Accuracy % | Hallucination % | True Abstention % | False Abstention % | Recall@5 % | p50 (ms) | p95 (ms) |",
        "| :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: |",
    ]
    for res in results:
        lines.append(
            f"| `{res.stage_name}` | {res.total_questions} ({res.answerable_count}/{res.unanswerable_count}) "
            f"| {res.accuracy_pct:.2f}% | {res.hallucination_rate_pct:.2f}% "
            f"| {res.true_abstention_rate_pct:.2f}% | {res.false_abstention_rate_pct:.2f}% "
            f"| {res.retrieval_recall_at_5_pct:.2f}% | {res.p50_latency_ms:.0f} | {res.p95_latency_ms:.0f} |"
        )

    lines.extend(
        [
            "",
            "*Targets (`docs/EVAL_PLAN.md`): Accuracy ≥ 90%, Hallucination < 2%, True Abstention ≥ 95%, False Abstention < 5%.*",
            "",
            "## Failure Mode Breakdown",
            "",
            "| Stage | `table_parse` | `retrieval_miss` | `math_error` | `reasoning_error` | `false_abstention` |",
            "| :--- | :---: | :---: | :---: | :---: | :---: |",
        ]
    )
    for res in results:
        fb = res.failure_breakdown
        lines.append(
            f"| `{res.stage_name}` | {fb.get('table_parse', 0)} | {fb.get('retrieval_miss', 0)} "
            f"| {fb.get('math_error', 0)} | {fb.get('reasoning_error', 0)} | {fb.get('false_abstention', 0)} |"
        )

    if len(results) >= 2:
        first, last = results[0], results[-1]
        lines.extend(
            [
                "",
                "## Headline Delta",
                "",
                f"- **Accuracy (`{last.stage_name}` vs `{first.stage_name}`):** {last.accuracy_pct - first.accuracy_pct:+.2f} pp",
                f"- **Hallucination Rate (`{last.stage_name}` vs `{first.stage_name}`):** {last.hallucination_rate_pct - first.hallucination_rate_pct:+.2f} pp",
                f"- **True Abstention Rate (`{last.stage_name}` vs `{first.stage_name}`):** {last.true_abstention_rate_pct - first.true_abstention_rate_pct:+.2f} pp",
                f"- **Retrieval Recall@5 (`{last.stage_name}` vs `{first.stage_name}`):** {last.retrieval_recall_at_5_pct - first.retrieval_recall_at_5_pct:+.2f} pp",
            ]
        )

    md_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return csv_path, md_path
