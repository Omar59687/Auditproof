"""TDD tests for the Milestone 4 FinanceBench 4-stage ablation harness."""

from __future__ import annotations

import csv
import json
from pathlib import Path
import sys

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from evals.metrics import (  # noqa: E402
    EvalPrediction,
    EvalQuestion,
    StageMetrics,
    compute_stage_metrics,
    grade_numeric_answer,
    infer_gold_decimals,
    write_ablation_reports,
)
from evals.run_ablation import STAGES, main as run_ablation_main, run_ablation  # noqa: E402


@pytest.mark.parametrize(
    ("predicted", "gold", "rel_tol", "expected"),
    [
        # Exact match and within ±1%
        (100.0, 100.0, 0.01, True),
        (101.0, 100.0, 0.01, True),
        (99.0, 100.0, 0.01, True),
        (383285.0, 383285.0, 0.01, True),
        (-2.80, -2.8005, 0.01, True),
        # Strictly outside ±1%
        (101.01, 100.0, 0.01, False),
        (98.99, 100.0, 0.01, False),
        (102.0, 100.0, 0.01, False),
        # Sign mismatch must fail
        (-100.0, 100.0, 0.01, False),
        (2.80, -2.80, 0.01, False),
        # Negative gold boundary
        (-99.0, -100.0, 0.01, True),
        (-101.0, -100.0, 0.01, True),
        (-101.01, -100.0, 0.01, False),
        # Zero gold edge cases
        (0.0, 0.0, 0.01, True),
        (-0.0, 0.0, 0.01, True),
        (1e-12, 0.0, 0.01, True),
        (0.001, 0.0, 0.01, False),
        (-0.01, 0.0, 0.01, False),
        # Missing / non-finite predictions
        (None, 100.0, 0.01, False),
        (None, 0.0, 0.01, False),
        (float("nan"), 100.0, 0.01, False),
        (float("inf"), 100.0, 0.01, False),
        # Custom relative tolerance
        (104.5, 100.0, 0.05, True),
        (105.5, 100.0, 0.05, False),
    ],
)
def test_grade_numeric_answer(
    predicted: float | None,
    gold: float,
    rel_tol: float,
    expected: bool,
) -> None:
    assert grade_numeric_answer(predicted, gold, rel_tol=rel_tol) is expected


@pytest.mark.parametrize(
    ("gold_answer", "expected"),
    [
        ("0.01", 2),
        ("16.5%", 1),
        ("$0.40", 2),
        ("$9068", 0),
        ("9068", 0),
        ("$383,285 million", 0),
        ("$1,234.50 million", 2),
        ("$(1,234.5)", 1),
        ("-2.80%", 2),
        ("(-1.5%)", 1),
        ("12.34 percent", 2),
        ("1.5x", 1),
        ("Yes, margins were consistent.", None),
        ("Pepsico's restructuring costs in FY2022 amounted to $411 million .", None),
        ("$(1,234.5", None),
        ("", None),
        (None, None),
    ],
)
def test_infer_gold_decimals(gold_answer: str | None, expected: int | None) -> None:
    assert infer_gold_decimals(gold_answer) == expected


@pytest.mark.parametrize(
    ("predicted", "gold", "gold_decimals", "expected"),
    [
        # Half-ULP rounding equivalence for 2 printed decimals (0.5 * 10^-2 = 0.005)
        (0.014249, 0.01, 2, True),
        (0.015, 0.01, 2, True),
        (0.005, 0.01, 2, True),
        (0.0151, 0.01, 2, False),
        (0.016, 0.01, 2, False),
        (0.02, 0.01, 2, False),
        # Strict check: $0.389 vs $0.40 fails (0.011 > 0.005)
        (0.389, 0.40, 2, False),
        (0.395, 0.40, 2, True),
        # Sign mismatch must fail even if |pred - gold| <= half_ulp
        (-0.001, 0.001, 2, False),
        (0.0, 0.01, 2, False),
        (-0.014249, -0.01, 2, True),
        (-0.0151, -0.01, 2, False),
        # Zero gold with gold_decimals
        (0.004, 0.0, 2, True),
        (-0.004, 0.0, 2, True),
        (0.005, 0.0, 2, True),
        (0.0051, 0.0, 2, False),
        # None / negative gold_decimals keeps strict rel_tol behavior
        (0.014249, 0.01, None, False),
        (0.014249, 0.01, -1, False),
        # Integer gold_decimals=0 (half_ulp = 0.5)
        (10.4, 10.0, 0, True),
        (10.6, 10.0, 0, False),
    ],
)
def test_grade_numeric_answer_half_ulp_rounding(
    predicted: float | None,
    gold: float,
    gold_decimals: int | None,
    expected: bool,
) -> None:
    assert grade_numeric_answer(predicted, gold, rel_tol=0.01, gold_decimals=gold_decimals) is expected


def test_compute_stage_metrics_mixed_predictions() -> None:
    predictions = [
        # Answerable 1: correct numeric (auto-graded within 1%), recall@5 hit
        EvalPrediction(
            question_id="q1",
            answerable=True,
            verdict="VERIFIED",
            predicted_numeric=100.5,
            gold_numeric=100.0,
            gold_pages=[31],
            retrieved_pages=[12, 31, 40],
            hallucinated=False,
            latency_ms=1000.0,
        ),
        # Answerable 2: wrong numeric (math_error), recall@5 hit
        EvalPrediction(
            question_id="q2",
            answerable=True,
            verdict="VERIFIED",
            predicted_numeric=120.0,
            gold_numeric=100.0,
            gold_pages=[32],
            retrieved_pages=[32, 33],
            hallucinated=True,
            latency_ms=2000.0,
            failure_mode="math_error",
        ),
        # Answerable 3: wrong qualitative (explicit is_correct=False), recall@5 miss (gold at rank 6)
        EvalPrediction(
            question_id="q3",
            answerable=True,
            verdict="VERIFIED",
            predicted_answer="Incorrect risk summary",
            is_correct=False,
            gold_pages=[50],
            retrieved_pages=[1, 2, 3, 4, 5, 50],
            hallucinated=False,
            latency_ms=3000.0,
            failure_mode="retrieval_miss",
        ),
        # Answerable 4: falsely abstained (should auto-bucket as false_abstention)
        EvalPrediction(
            question_id="q4",
            answerable=True,
            verdict="ABSTAINED",
            predicted_answer="Insufficient evidence.",
            gold_pages=[10],
            retrieved_pages=[10],
            hallucinated=False,
            latency_ms=4000.0,
        ),
        # Unanswerable 1: true abstention
        EvalPrediction(
            question_id="u1",
            answerable=False,
            verdict="ABSTAINED",
            predicted_answer="Insufficient evidence.",
            hallucinated=False,
            latency_ms=5000.0,
        ),
        # Unanswerable 2: failed abstention + hallucinated
        EvalPrediction(
            question_id="u2",
            answerable=False,
            verdict="VERIFIED",
            predicted_answer="Revenue in Jordan was $42M.",
            hallucinated=True,
            latency_ms=6000.0,
            failure_mode="reasoning_error",
        ),
    ]

    metrics = compute_stage_metrics("S2_TablesAndTree", predictions)
    assert isinstance(metrics, StageMetrics)
    assert metrics.stage_name == "S2_TablesAndTree"
    assert metrics.total_questions == 6
    assert metrics.answerable_count == 4
    assert metrics.unanswerable_count == 2
    assert metrics.answered_count == 4  # q1, q2, q3, u2

    assert metrics.accuracy_pct == pytest.approx(25.0)  # 1 / 4 answerable
    assert metrics.hallucination_rate_pct == pytest.approx(50.0)  # 2 / 4 answered
    assert metrics.true_abstention_rate_pct == pytest.approx(50.0)  # 1 / 2 unanswerable
    assert metrics.false_abstention_rate_pct == pytest.approx(25.0)  # 1 / 4 answerable
    assert metrics.retrieval_recall_at_5_pct == pytest.approx(75.0)  # 3 / 4 (q1, q2, q4)
    assert metrics.p50_latency_ms == pytest.approx(3500.0)
    assert metrics.p95_latency_ms == pytest.approx(5750.0)

    assert metrics.failure_breakdown == {
        "table_parse": 0,
        "retrieval_miss": 1,
        "math_error": 1,
        "reasoning_error": 1,
        "false_abstention": 1,
    }


def test_compute_stage_metrics_auto_parses_numeric_string_via_normalizer() -> None:
    predictions = [
        EvalPrediction(
            question_id="q_norm",
            answerable=True,
            verdict="VERIFIED",
            predicted_answer="$(1,234.5)",
            gold_numeric=-1234.5,
            gold_pages=[15],
            retrieved_pages=[15],
            latency_ms=500.0,
        )
    ]

    metrics = compute_stage_metrics("S4_FullAuditProof", predictions)
    assert metrics.accuracy_pct == pytest.approx(100.0)


def test_compute_stage_metrics_empty_predictions() -> None:
    metrics = compute_stage_metrics("EmptyStage", [])
    assert metrics.total_questions == 0
    assert metrics.accuracy_pct == 0.0
    assert metrics.hallucination_rate_pct == 0.0
    assert metrics.true_abstention_rate_pct == 0.0
    assert metrics.false_abstention_rate_pct == 0.0
    assert metrics.retrieval_recall_at_5_pct == 0.0
    assert metrics.p50_latency_ms == 0.0
    assert metrics.p95_latency_ms == 0.0
    assert metrics.failure_breakdown == {
        "table_parse": 0,
        "retrieval_miss": 0,
        "math_error": 0,
        "reasoning_error": 0,
        "false_abstention": 0,
    }


def test_write_ablation_reports_creates_csv_and_markdown(tmp_path: Path) -> None:
    s1 = compute_stage_metrics(
        "S1_NaiveRAG",
        [
            EvalPrediction(
                question_id="q1",
                answerable=True,
                verdict="VERIFIED",
                predicted_numeric=90.0,
                gold_numeric=100.0,
                gold_pages=[10],
                retrieved_pages=[1, 2],
                hallucinated=True,
                latency_ms=1200.0,
                failure_mode="table_parse",
            ),
            EvalPrediction(
                question_id="u1",
                answerable=False,
                verdict="VERIFIED",
                predicted_answer="Guessed answer",
                hallucinated=True,
                latency_ms=1400.0,
            ),
        ],
    )
    s4 = compute_stage_metrics(
        "S4_FullAuditProof",
        [
            EvalPrediction(
                question_id="q1",
                answerable=True,
                verdict="VERIFIED",
                predicted_numeric=100.0,
                gold_numeric=100.0,
                gold_pages=[10],
                retrieved_pages=[10],
                hallucinated=False,
                latency_ms=3400.0,
            ),
            EvalPrediction(
                question_id="u1",
                answerable=False,
                verdict="ABSTAINED",
                predicted_answer="Insufficient verified evidence.",
                hallucinated=False,
                latency_ms=2900.0,
            ),
        ],
    )

    csv_path, md_path = write_ablation_reports([s1, s4], tmp_path)
    assert csv_path.exists()
    assert csv_path.name == "ablation_summary.csv"
    assert md_path.exists()
    assert md_path.name == "ablation_report.md"

    with csv_path.open("r", encoding="utf-8", newline="") as fh:
        rows = list(csv.DictReader(fh))
    assert len(rows) == 2
    assert rows[0]["stage_name"] == "S1_NaiveRAG"
    assert float(rows[0]["accuracy_pct"]) == pytest.approx(0.0)
    assert int(rows[0]["table_parse"]) == 1
    assert rows[1]["stage_name"] == "S4_FullAuditProof"
    assert float(rows[1]["accuracy_pct"]) == pytest.approx(100.0)
    assert float(rows[1]["true_abstention_rate_pct"]) == pytest.approx(100.0)

    md_text = md_path.read_text(encoding="utf-8")
    assert "S1_NaiveRAG" in md_text
    assert "S4_FullAuditProof" in md_text
    assert "Failure Mode Breakdown" in md_text
    assert "table_parse" in md_text
    assert "false_abstention" in md_text


def test_sample_benchmark_schema_and_composition() -> None:
    dataset_path = REPO_ROOT / "evals" / "sample_benchmark.json"
    assert dataset_path.exists()

    raw = json.loads(dataset_path.read_text(encoding="utf-8"))
    assert isinstance(raw, list)
    questions = [EvalQuestion.model_validate(item) for item in raw]

    assert len(questions) == 12
    ids = [q.question_id for q in questions]
    assert len(ids) == len(set(ids))

    answerable = [q for q in questions if q.answerable]
    unanswerable = [q for q in questions if not q.answerable]
    assert len(answerable) == 8
    assert len(unanswerable) == 4

    categories = {q.category for q in answerable}
    assert {"single_table_lookup", "yoy_growth", "operating_margin", "narrative"} <= categories
    assert all(q.gold_pages for q in answerable)
    assert all(q.gold_numeric is None for q in unanswerable)


def test_run_ablation_dry_run_cli(tmp_path: Path) -> None:
    dataset_path = REPO_ROOT / "evals" / "sample_benchmark.json"
    exit_code = run_ablation_main(
        ["--dataset", str(dataset_path), "--output-dir", str(tmp_path), "--dry-run"]
    )
    assert exit_code == 0
    assert (tmp_path / "ablation_summary.csv").exists()
    assert (tmp_path / "ablation_report.md").exists()

    with (tmp_path / "ablation_summary.csv").open("r", encoding="utf-8", newline="") as fh:
        rows = list(csv.DictReader(fh))
    assert [row["stage_name"] for row in rows] == list(STAGES)


def test_run_ablation_pluggable_runner(tmp_path: Path) -> None:
    dataset_path = REPO_ROOT / "evals" / "sample_benchmark.json"

    def custom_runner(stage_name: str, questions: list[EvalQuestion]) -> list[EvalPrediction]:
        return [
            EvalPrediction(
                question_id=q.question_id,
                answerable=q.answerable,
                verdict="VERIFIED" if q.answerable else "ABSTAINED",
                predicted_numeric=q.gold_numeric if q.answerable else None,
                gold_numeric=q.gold_numeric,
                is_correct=True if q.answerable else None,
                gold_pages=q.gold_pages,
                retrieved_pages=q.gold_pages,
                hallucinated=False,
                latency_ms=100.0,
            )
            for q in questions
        ]

    results = run_ablation(dataset_path=dataset_path, output_dir=tmp_path, runner=custom_runner)
    assert len(results) == 4
    assert all(r.accuracy_pct == pytest.approx(100.0) for r in results)
    assert all(r.true_abstention_rate_pct == pytest.approx(100.0) for r in results)
    assert all(r.hallucination_rate_pct == pytest.approx(0.0) for r in results)
