"""CLI runner for the AuditProof 4-stage FinanceBench ablation study.

Stages match docs/EVAL_PLAN.md:
  1. S1_NaiveRAG       — flat text chunking + vector search + direct LLM
  2. S2_TablesAndTree  — + 4-lane table/unit parser + TOC tree + hybrid rerank
  3. S3_MathSandbox    — + iterative footnote lookup + AST Python math sandbox
  4. S4_FullAuditProof — + two-stage verification gate + hard abstention

Run in dry-run mode (synthetic progression, no live model/PDFs required):
    python evals/run_ablation.py --dry-run
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys
from typing import Callable

REPO_ROOT = Path(__file__).resolve().parents[1]
BACKEND_DIR = REPO_ROOT / "backend"
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from evals.metrics import (  # noqa: E402
    EvalPrediction,
    EvalQuestion,
    FailureMode,
    StageMetrics,
    compute_stage_metrics,
    write_ablation_reports,
)

STAGES: tuple[str, ...] = (
    "S1_NaiveRAG",
    "S2_TablesAndTree",
    "S3_MathSandbox",
    "S4_FullAuditProof",
)

StageRunner = Callable[[str, list[EvalQuestion]], list[EvalPrediction]]

DEFAULT_DATASET = Path(__file__).resolve().parent / "sample_benchmark.json"
DEFAULT_OUTPUT_DIR = Path(__file__).resolve().parent / "results"
DEFAULT_PDF_DIR = REPO_ROOT / "data" / "financebench" / "pdfs"
DEFAULT_WORK_DIR = REPO_ROOT / "data" / "financebench" / "eval_workspace"


def load_benchmark(dataset_path: Path) -> list[EvalQuestion]:
    """Load and validate a JSON list of EvalQuestion records."""
    raw = json.loads(dataset_path.read_text(encoding="utf-8"))
    if not isinstance(raw, list):
        raise ValueError(f"Expected a JSON list in {dataset_path}, got {type(raw).__name__}.")
    return [EvalQuestion.model_validate(item) for item in raw]


def build_dry_run_predictions(
    stage_name: str,
    questions: list[EvalQuestion],
) -> list[EvalPrediction]:
    """Generate deterministic synthetic predictions illustrating the 4-stage ablation."""
    predictions: list[EvalPrediction] = []

    for idx, q in enumerate(questions):
        gold_pages = list(q.gold_pages)

        if stage_name == "S1_NaiveRAG":
            if not q.answerable:
                predictions.append(
                    EvalPrediction(
                        question_id=q.question_id,
                        answerable=False,
                        verdict="VERIFIED",
                        predicted_answer="Synthetic dry-run hallucinated estimate.",
                        hallucinated=idx % 4 != 3,
                        latency_ms=1100.0 + idx * 45.0,
                        failure_mode="reasoning_error",
                    )
                )
            elif q.category == "single_table_lookup":
                ok = idx == 0
                predictions.append(
                    EvalPrediction(
                        question_id=q.question_id,
                        answerable=True,
                        verdict="VERIFIED",
                        predicted_numeric=q.gold_numeric if ok else (q.gold_numeric or 0.0) * 0.85,
                        gold_numeric=q.gold_numeric,
                        gold_pages=gold_pages,
                        retrieved_pages=gold_pages if ok else [1, 2, 3, 4, 5],
                        hallucinated=not ok,
                        latency_ms=1150.0 + idx * 50.0,
                        failure_mode=None if ok else "table_parse",
                    )
                )
            elif q.category in {"yoy_growth", "operating_margin", "ratio"}:
                predictions.append(
                    EvalPrediction(
                        question_id=q.question_id,
                        answerable=True,
                        verdict="VERIFIED",
                        predicted_numeric=(q.gold_numeric or 0.0) * 1.18,
                        gold_numeric=q.gold_numeric,
                        gold_pages=gold_pages,
                        retrieved_pages=[1, 2, 3, 4, 5],
                        hallucinated=True,
                        latency_ms=1250.0 + idx * 50.0,
                        failure_mode="math_error",
                    )
                )
            else:
                ok = idx == 6
                predictions.append(
                    EvalPrediction(
                        question_id=q.question_id,
                        answerable=True,
                        verdict="VERIFIED",
                        predicted_answer=q.gold_answer or "",
                        is_correct=ok,
                        gold_pages=gold_pages,
                        retrieved_pages=gold_pages if ok else [2, 3, 4, 5, 6],
                        hallucinated=not ok,
                        latency_ms=1200.0 + idx * 40.0,
                        failure_mode=None if ok else "retrieval_miss",
                    )
                )

        elif stage_name == "S2_TablesAndTree":
            if not q.answerable:
                abstain = idx % 2 == 0
                predictions.append(
                    EvalPrediction(
                        question_id=q.question_id,
                        answerable=False,
                        verdict="ABSTAINED" if abstain else "VERIFIED",
                        predicted_answer="" if abstain else "Synthetic dry-run unsupported answer.",
                        hallucinated=not abstain,
                        latency_ms=1850.0 + idx * 55.0,
                        failure_mode=None if abstain else "reasoning_error",
                    )
                )
            elif q.category in {"yoy_growth", "operating_margin", "ratio"}:
                ok = q.category == "yoy_growth" and idx == 2
                predictions.append(
                    EvalPrediction(
                        question_id=q.question_id,
                        answerable=True,
                        verdict="VERIFIED",
                        predicted_numeric=q.gold_numeric if ok else (q.gold_numeric or 0.0) * 1.07,
                        gold_numeric=q.gold_numeric,
                        gold_pages=gold_pages,
                        retrieved_pages=gold_pages,
                        hallucinated=not ok,
                        latency_ms=1950.0 + idx * 60.0,
                        failure_mode=None if ok else "math_error",
                    )
                )
            else:
                predictions.append(
                    EvalPrediction(
                        question_id=q.question_id,
                        answerable=True,
                        verdict="VERIFIED",
                        predicted_answer=q.gold_answer or "",
                        predicted_numeric=q.gold_numeric,
                        gold_numeric=q.gold_numeric,
                        is_correct=True if q.gold_numeric is None else None,
                        gold_pages=gold_pages,
                        retrieved_pages=gold_pages,
                        hallucinated=False,
                        latency_ms=1900.0 + idx * 55.0,
                    )
                )

        elif stage_name == "S3_MathSandbox":
            if not q.answerable:
                abstain = idx % 4 != 0
                predictions.append(
                    EvalPrediction(
                        question_id=q.question_id,
                        answerable=False,
                        verdict="ABSTAINED" if abstain else "VERIFIED",
                        predicted_answer="" if abstain else "Synthetic dry-run unverified claim.",
                        hallucinated=not abstain,
                        latency_ms=2600.0 + idx * 70.0,
                        failure_mode=None if abstain else "reasoning_error",
                    )
                )
            else:
                failure: FailureMode | None = "retrieval_miss" if q.question_id == "fb_dev_008" else None
                predictions.append(
                    EvalPrediction(
                        question_id=q.question_id,
                        answerable=True,
                        verdict="VERIFIED",
                        predicted_answer=q.gold_answer or "",
                        predicted_numeric=q.gold_numeric,
                        gold_numeric=q.gold_numeric,
                        is_correct=(failure is None) if q.gold_numeric is None else None,
                        gold_pages=gold_pages,
                        retrieved_pages=[1, 2, 3, 4, 5] if failure else gold_pages,
                        hallucinated=failure is not None,
                        latency_ms=2700.0 + idx * 75.0,
                        failure_mode=failure,
                    )
                )

        elif stage_name == "S4_FullAuditProof":
            if not q.answerable:
                predictions.append(
                    EvalPrediction(
                        question_id=q.question_id,
                        answerable=False,
                        verdict="ABSTAINED",
                        predicted_answer="Insufficient verified evidence to answer this question reliably.",
                        hallucinated=False,
                        latency_ms=3100.0 + idx * 80.0,
                    )
                )
            else:
                predictions.append(
                    EvalPrediction(
                        question_id=q.question_id,
                        answerable=True,
                        verdict="VERIFIED",
                        predicted_answer=q.gold_answer or "",
                        predicted_numeric=q.gold_numeric,
                        gold_numeric=q.gold_numeric,
                        is_correct=True if q.gold_numeric is None else None,
                        gold_pages=gold_pages,
                        retrieved_pages=gold_pages,
                        hallucinated=False,
                        latency_ms=3250.0 + idx * 85.0,
                    )
                )
        else:
            raise ValueError(f"Unknown ablation stage: {stage_name!r}")

    return predictions


def _parse_stages(raw: str | None) -> list[str]:
    if not raw or not raw.strip():
        return list(STAGES)
    selected = [part.strip() for part in raw.split(",") if part.strip()]
    invalid = [s for s in selected if s not in STAGES]
    if invalid:
        raise ValueError(
            f"Unknown ablation stage(s): {', '.join(invalid)}. Valid stages: {', '.join(STAGES)}."
        )
    return selected


def run_ablation(
    dataset_path: Path,
    output_dir: Path,
    *,
    runner: StageRunner | None = None,
    dry_run: bool = False,
    pdf_dir: Path = DEFAULT_PDF_DIR,
    work_dir: Path = DEFAULT_WORK_DIR,
    stages: list[str] | tuple[str, ...] | None = None,
    limit: int | None = None,
) -> list[StageMetrics]:
    """Run selected ablation stages and write CSV + Markdown reports."""
    questions = load_benchmark(dataset_path)
    if limit is not None:
        if limit < 0:
            raise ValueError(f"--limit must be non-negative, got {limit}.")
        questions = questions[:limit]

    selected_stages = list(stages) if stages is not None else list(STAGES)
    invalid = [s for s in selected_stages if s not in STAGES]
    if invalid:
        raise ValueError(
            f"Unknown ablation stage(s): {', '.join(invalid)}. Valid stages: {', '.join(STAGES)}."
        )

    if runner is None:
        if dry_run:
            active_runner: StageRunner = build_dry_run_predictions
        else:
            from auditproof.config import get_settings
            from auditproof.llm_client import LLMClient
            from evals.live_runner import LiveAblationRunner

            active_runner = LiveAblationRunner(
                llm_client=LLMClient(get_settings()),
                pdf_dir=pdf_dir,
                work_dir=work_dir,
                output_dir=output_dir,
            )
    else:
        active_runner = runner

    results: list[StageMetrics] = []
    for stage_name in selected_stages:
        predictions = active_runner(stage_name, questions)
        results.append(compute_stage_metrics(stage_name, predictions))

    write_ablation_reports(results, output_dir)
    return results


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Run the AuditProof 4-stage FinanceBench ablation harness."
    )
    parser.add_argument(
        "--dataset",
        type=Path,
        default=DEFAULT_DATASET,
        help="Path to benchmark JSON file (default: evals/sample_benchmark.json).",
    )
    parser.add_argument(
        "--output-dir",
        type=Path,
        default=DEFAULT_OUTPUT_DIR,
        help="Directory to write ablation_summary.csv and ablation_report.md.",
    )
    parser.add_argument(
        "--pdf-dir",
        type=Path,
        default=DEFAULT_PDF_DIR,
        help="Directory containing FinanceBench PDF filings (default: data/financebench/pdfs).",
    )
    parser.add_argument(
        "--work-dir",
        type=Path,
        default=DEFAULT_WORK_DIR,
        help="Workspace directory for cached naive/structured SQLite stores and parsed JSONs.",
    )
    parser.add_argument(
        "--stages",
        type=str,
        default=None,
        help=f"Comma-separated subset of stages to run (default: {','.join(STAGES)}).",
    )
    parser.add_argument(
        "--limit",
        type=int,
        default=None,
        help="Optional max number of questions to evaluate (for quick smoke runs).",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Use deterministic synthetic predictions instead of a live AuditOrchestrator.",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = _build_parser()
    args = parser.parse_args(argv)
    selected_stages = _parse_stages(args.stages)

    results = run_ablation(
        dataset_path=args.dataset,
        output_dir=args.output_dir,
        dry_run=args.dry_run,
        pdf_dir=args.pdf_dir,
        work_dir=args.work_dir,
        stages=selected_stages,
        limit=args.limit,
    )
    mode_label = "DRY-RUN (synthetic)" if args.dry_run else "LIVE"
    print(f"Completed {len(results)} ablation stages [{mode_label}] -> {args.output_dir}")
    for res in results:
        print(
            f"  {res.stage_name}: acc={res.accuracy_pct:.1f}% "
            f"halluc={res.hallucination_rate_pct:.1f}% "
            f"true_abst={res.true_abstention_rate_pct:.1f}% "
            f"false_abst={res.false_abstention_rate_pct:.1f}% "
            f"r@5={res.retrieval_recall_at_5_pct:.1f}%"
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
