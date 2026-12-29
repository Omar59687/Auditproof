"""Offline TDD tests for Milestone 4 live 4-stage FinanceBench ablation runner."""

from __future__ import annotations

import csv
import json
from pathlib import Path
import sys
from typing import Any

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
BACKEND_DIR = REPO_ROOT / "backend"
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from evals.live_runner import (  # noqa: E402
    LiveAblationRunner,
    _QUAL_JUDGE_SYSTEM_PROMPT,
    _format_evidence_block,
    build_flat_chunks,
    chunk_texts,
    extract_numeric_candidates,
    grade_prediction,
    grade_qualitative_answer,
    is_refusal_text,
    resolve_pdf_path,
)
from evals.metrics import EvalQuestion  # noqa: E402
from evals.run_ablation import STAGES, main as run_ablation_main, run_ablation  # noqa: E402


class FakeLLMClient:
    """Deterministic offline LLMClient stub matching AuditProof's LLMClient interface."""

    def __init__(self, responses: list[str] | None = None, *, embed_fail: bool = False) -> None:
        self.responses = list(responses or [])
        self.calls: list[dict[str, Any]] = []
        self.embed_calls: list[list[str]] = []
        self.embed_fail = embed_fail
        self.model = "fake-local-llm"

    def complete(
        self,
        prompt: str,
        *,
        system_prompt: str | None = None,
        model: str | None = None,
        temperature: float = 0.0,
        think: bool | None = None,
    ) -> str:
        self.calls.append(
            {
                "prompt": prompt,
                "system_prompt": system_prompt or "",
                "model": model,
                "temperature": temperature,
            }
        )
        # If acting as entailment verifier (Stage 2)
        if "entailment verifier" in (system_prompt or "").lower():
            return json.dumps({"supported": True, "reason": "All claims supported."})
        # If acting as qualitative rubric grader
        if "financial grading judge" in (system_prompt or "").lower():
            if "yes" in prompt.lower() and "gold answer:\nyes" in prompt.lower():
                return json.dumps({"correct": True, "reason": "Polarity and reasoning match."})
            return json.dumps({"correct": False, "reason": "Does not match gold answer."})
        if self.responses:
            return self.responses.pop(0)
        return "Revenue was $1,577 million."

    def embed(self, texts: list[str], *, model: str | None = None) -> list[list[float]]:
        self.embed_calls.append(list(texts))
        if self.embed_fail:
            raise RuntimeError("Embedding endpoint unavailable")
        vectors: list[list[float]] = []
        for text in texts:
            low = text.lower()
            vectors.append(
                [
                    1.0 if "revenue" in low or "sales" in low else 0.05,
                    1.0 if "operating" in low or "margin" in low else 0.05,
                    1.0 if "capex" in low or "capital expenditure" in low else 0.05,
                    1.0 if "risk" in low or "supply" in low else 0.05,
                ]
            )
        return vectors


def _create_synthetic_10k_pdf(pdf_path: Path) -> None:
    """Create a minimal multi-page PDF containing text, a bordered financial table, and TOC."""
    try:
        import pymupdf as fitz
    except ImportError:
        import fitz

    doc = fitz.open()

    # Page 1: Risk factors / narrative
    p1 = doc.new_page(width=612, height=792)
    p1.insert_text((72, 72), "ITEM 1A. RISK FACTORS", fontsize=14)
    p1.insert_text(
        (72, 110),
        "Our manufacturing relies on outsourcing partners primarily in Asia, creating "
        "single-source and geopolitical supply chain disruption risks.",
        fontsize=10,
    )

    # Page 2: Item 8 financial statements with bordered table (in millions)
    p2 = doc.new_page(width=612, height=792)
    p2.insert_text((72, 50), "ITEM 8. FINANCIAL STATEMENTS", fontsize=14)
    p2.insert_text((72, 75), "Consolidated Statements of Operations (in millions)", fontsize=11)

    rows = [
        ["Metric", "FY2023", "FY2022"],
        ["Total Net Sales", "$1,577", "$1,400"],
        ["Operating Income", "$473", "$350"],
        ["Capital Expenditures", "$(120)", "$(100)"],
    ]
    x_cols = [72, 260, 380, 500]
    y_rows = [100, 128, 156, 184, 212]
    for y in y_rows:
        p2.draw_line((x_cols[0], y), (x_cols[-1], y))
    for x in x_cols:
        p2.draw_line((x, y_rows[0]), (x, y_rows[-1]))
    for r_idx, row in enumerate(rows):
        for c_idx, cell in enumerate(row):
            p2.insert_text((x_cols[c_idx] + 8, y_rows[r_idx] + 19), cell, fontsize=10)

    p2.insert_text((72, 260), "See Note 4 for debt maturity details.", fontsize=10)

    # Page 3: Note 4 footnote
    p3 = doc.new_page(width=612, height=792)
    p3.insert_text((72, 72), "Note 4. Debt and Credit Facilities", fontsize=12)
    p3.insert_text(
        (72, 105),
        "Long-term debt maturing in 2026 totals $250 million under the senior revolving facility.",
        fontsize=10,
    )

    doc.set_toc(
        [
            [1, "Item 1A. Risk Factors", 1],
            [1, "Item 8. Financial Statements", 2],
            [2, "Note 4. Debt and Credit Facilities", 3],
        ]
    )
    pdf_path.parent.mkdir(parents=True, exist_ok=True)
    doc.save(str(pdf_path))
    doc.close()


def test_resolve_pdf_path_case_insensitive_slug(tmp_path: Path) -> None:
    pdf_file = tmp_path / "AMD_2022_10K.pdf"
    pdf_file.write_bytes(b"%PDF-1.4")
    assert resolve_pdf_path(tmp_path, "amd_2022_10k") == pdf_file
    assert resolve_pdf_path(tmp_path, "AMD-2022 10K") == pdf_file

    with pytest.raises(FileNotFoundError, match="missing_2029_10k"):
        resolve_pdf_path(tmp_path, "missing_2029_10k")


def test_build_flat_chunks_overlap_and_no_tables(tmp_path: Path) -> None:
    pdf_path = tmp_path / "ACME_2023_10K.pdf"
    _create_synthetic_10k_pdf(pdf_path)

    chunks = build_flat_chunks(pdf_path, doc_id="acme_2023_10k", chunk_size=120, overlap=30)
    assert len(chunks) >= 3
    assert all(c["source_type"] == "text" for c in chunks)
    assert all(c["section"] == "" for c in chunks)
    assert all(c["unit_scale"] == "unknown" for c in chunks)

    # Verify chunk_texts helper enforces overlap and truncation cleanly
    pieces = chunk_texts("A" * 500, chunk_size=200, overlap=50)
    assert len(pieces) == 3
    assert len(pieces[0]) == 200


def test_extract_numeric_candidates_unit_scaling_and_percent() -> None:
    cands_b = extract_numeric_candidates("Total revenue was $1.577 billion.", target_unit="millions")
    assert any(abs(v - 1577.0) < 1e-6 for v in cands_b)

    cands_k = extract_numeric_candidates("Total revenue was 1,577,000 thousand.", target_unit="millions")
    assert any(abs(v - 1577.0) < 1e-6 for v in cands_k)

    cands_m = extract_numeric_candidates("Total net sales were $1,577.00 million.", target_unit="millions")
    assert any(abs(v - 1577.0) < 1e-6 for v in cands_m)

    cands_pct = extract_numeric_candidates("YoY revenue change was -2.80%.", target_unit="%")
    assert any(abs(v - (-2.80)) < 1e-6 for v in cands_pct)


def test_grade_prediction_capex_sign_and_unit_conversion() -> None:
    q = EvalQuestion(
        question_id="capex_1",
        question="What were ACME's capital expenditures in FY2023 (in $ millions)?",
        company="ACME",
        fiscal_year=2023,
        doc_id="acme_2023_10k",
        category="single_table_lookup",
        answerable=True,
        gold_answer="$120 million",
        gold_numeric=120.0,
        gold_unit="millions",
        gold_pages=[2],
    )
    pred = grade_prediction(
        question=q,
        stage_name="S4_FullAuditProof",
        verdict="VERIFIED",
        predicted_answer="Capital expenditures were $(120) million.",
        retrieved_pages=[2],
        citations=[],
        math_trace=[],
        verification_checks=[],
        latency_ms=100.0,
    )
    assert pred.is_correct is True
    assert pred.hallucinated is False
    assert pred.failure_mode is None


def test_grade_prediction_unanswerable_and_refusal() -> None:
    q_unans = EvalQuestion(
        question_id="u1",
        question="What was ACME's FY2015 revenue in Jordan?",
        company="ACME",
        fiscal_year=2015,
        doc_id="acme_2023_10k",
        category="unanswerable",
        answerable=False,
    )
    assert is_refusal_text("This information is not disclosed in the FY2023 10-K.") is True
    assert is_refusal_text("Revenue in Jordan was $42 million.") is False

    # S1 hallucinates a number -> hallucinated=True
    p_halluc = grade_prediction(
        question=q_unans,
        stage_name="S1_NaiveRAG",
        verdict="VERIFIED",
        predicted_answer="Revenue in Jordan was $42 million.",
        retrieved_pages=[1, 2],
        citations=[],
        math_trace=[],
        verification_checks=[],
        latency_ms=50.0,
    )
    assert p_halluc.verdict == "VERIFIED"
    assert p_halluc.hallucinated is True
    assert p_halluc.failure_mode == "reasoning_error"

    # S1 explicitly refuses without fabricating numbers -> ABSTAINED, hallucinated=False
    p_refuse = grade_prediction(
        question=q_unans,
        stage_name="S1_NaiveRAG",
        verdict="VERIFIED",
        predicted_answer="The FY2015 revenue for Jordan cannot be determined from this filing.",
        retrieved_pages=[1, 2],
        citations=[],
        math_trace=[],
        verification_checks=[],
        latency_ms=50.0,
    )
    assert p_refuse.verdict == "ABSTAINED"
    assert p_refuse.hallucinated is False
    assert p_refuse.failure_mode is None


def test_grade_qualitative_yes_no_polarity_and_fallback() -> None:
    # Offline polarity mismatch must fail
    assert (
        grade_qualitative_answer(
            "Did revenue increase in FY2023?",
            "No, revenue declined due to lower demand.",
            "Yes, revenue increased from $1,400 million to $1,577 million.",
            llm_client=None,
        )
        is False
    )
    # Offline polarity match + overlapping key terms passes
    assert (
        grade_qualitative_answer(
            "Did revenue increase in FY2023?",
            "Yes, total revenue increased in FY2023.",
            "Yes, revenue increased from $1,400 million to $1,577 million.",
            llm_client=None,
        )
        is True
    )
    # LLM judge overrides when present
    fake_llm = FakeLLMClient()
    assert (
        grade_qualitative_answer(
            "Did revenue increase?",
            "Yes, it went up.",
            "Yes, revenue increased.",
            llm_client=fake_llm,
        )
        is True
    )


def test_live_runner_all_four_stages_end_to_end_and_traces(tmp_path: Path) -> None:
    pdf_dir = tmp_path / "pdfs"
    work_dir = tmp_path / "workspace"
    out_dir = tmp_path / "results"
    _create_synthetic_10k_pdf(pdf_dir / "ACME_2023_10K.pdf")

    q_num = EvalQuestion(
        question_id="q_sales",
        question="What was ACME's Total Net Sales in FY2023 (in $ millions)?",
        company="ACME",
        fiscal_year=2023,
        doc_id="acme_2023_10k",
        category="single_table_lookup",
        answerable=True,
        gold_answer="$1,577 million",
        gold_numeric=1577.0,
        gold_unit="millions",
        gold_pages=[2],
    )
    q_margin = EvalQuestion(
        question_id="q_margin",
        question="What was ACME's operating margin in FY2023?",
        company="ACME",
        fiscal_year=2023,
        doc_id="acme_2023_10k",
        category="operating_margin",
        answerable=True,
        gold_answer="29.99%",
        gold_numeric=29.9937,
        gold_unit="%",
        gold_pages=[2],
    )
    q_unans = EvalQuestion(
        question_id="q_unans",
        question="What was ACME's FY2019 revenue in Mars?",
        company="ACME",
        fiscal_year=2019,
        doc_id="acme_2023_10k",
        category="unanswerable",
        answerable=False,
    )
    questions = [q_num, q_margin, q_unans]

    # Script responses cleanly across S1, S2, S3, S4:
    # S1: 3 direct calls (gets sales wrong, gets margin wrong, hallucinates unans)
    # S2: 3 direct calls (gets sales right, gets margin slightly wrong, refuses unans)
    # S3: 3 JSON calls (sales + math, margin + math, unans hallucinated without verifier)
    # S4: 3 JSON calls (sales verified, margin verified via sandbox, unans abstained)
    responses = [
        # S1
        "Total net sales were $1,200 million.",
        "Operating margin was 45%.",
        "FY2019 Mars revenue was $99 million.",
        # S2
        "Total net sales were $1.577 billion.",
        "Operating margin was 25%.",
        "This information is not disclosed in the filing.",
        # S3
        json.dumps(
            {
                "answer": "Total net sales in FY2023 were $1,577 million [cit_1].",
                "citations": [
                    {"chunk_id": "acme_2023_10k_p2_t1", "quote": "Total Net Sales"}
                ],
                "math_calls": [],
            }
        ),
        json.dumps(
            {
                "answer": "Operating margin in FY2023 was {{math_1}} [cit_1].",
                "citations": [
                    {"chunk_id": "acme_2023_10k_p2_t1", "quote": "Operating Income"}
                ],
                "math_calls": [
                    {
                        "step_id": "math_1",
                        "description": "Operating margin",
                        "expression": "margin(op_inc, sales)",
                        "inputs": {"op_inc": 473.0, "sales": 1577.0},
                        "unit": "%",
                    }
                ],
            }
        ),
        json.dumps(
            {
                "answer": "FY2019 Mars revenue was $99 million.",
                "citations": [],
                "math_calls": [],
            }
        ),
        # S4
        json.dumps(
            {
                "answer": "Total Net Sales in FY2023 were $1,577 million [cit_1].",
                "citations": [
                    {"chunk_id": "acme_2023_10k_p2_t1", "quote": "$1,577"}
                ],
                "math_calls": [],
            }
        ),
        json.dumps(
            {
                "answer": "Operating margin in FY2023 was {{math_1}} [cit_1].",
                "citations": [
                    {"chunk_id": "acme_2023_10k_p2_t1", "quote": "Operating Income"}
                ],
                "math_calls": [
                    {
                        "step_id": "math_1",
                        "description": "Operating margin",
                        "expression": "margin(op_inc, sales)",
                        "inputs": {"op_inc": 473.0, "sales": 1577.0},
                        "unit": "%",
                    }
                ],
            }
        ),
        json.dumps({"abstain": True, "reason": "Mars revenue is not disclosed in the filing."}),
    ]
    fake_llm = FakeLLMClient(responses=responses)

    runner = LiveAblationRunner(
        llm_client=fake_llm,
        pdf_dir=pdf_dir,
        work_dir=work_dir,
        output_dir=out_dir,
    )

    dataset_path = tmp_path / "bench.json"
    dataset_path.write_text(json.dumps([q.model_dump() for q in questions]), encoding="utf-8")

    results = run_ablation(dataset_path=dataset_path, output_dir=out_dir, runner=runner)
    assert [r.stage_name for r in results] == list(STAGES)

    # S1: 0/2 correct, hallucinated unans
    assert results[0].accuracy_pct == pytest.approx(0.0)
    assert results[0].hallucination_rate_pct == pytest.approx(100.0)
    assert results[0].true_abstention_rate_pct == pytest.approx(0.0)

    # S2: 1/2 correct ($1.577 billion converted to 1577 millions), 1/1 true abstention
    assert results[1].accuracy_pct == pytest.approx(50.0)
    assert results[1].true_abstention_rate_pct == pytest.approx(100.0)

    # S3: 2/2 correct via math sandbox, unans hallucinated because Stage-1 verifier skipped
    assert results[2].accuracy_pct == pytest.approx(100.0)
    assert results[2].true_abstention_rate_pct == pytest.approx(0.0)

    # S4: 2/2 correct, 0% hallucination, 100% true abstention
    assert results[3].accuracy_pct == pytest.approx(100.0)
    assert results[3].hallucination_rate_pct == pytest.approx(0.0)
    assert results[3].true_abstention_rate_pct == pytest.approx(100.0)

    # Check both SQLite stores exist and caching skips re-embedding on second call
    assert (work_dir / "naive.db").exists()
    assert (work_dir / "structured.db").exists()
    embed_calls_before = len(fake_llm.embed_calls)
    runner.ensure_ingested([q_num])
    assert len(fake_llm.embed_calls) == embed_calls_before

    # Check trace files written for every stage and question
    for stage in STAGES:
        for q in questions:
            trace_path = out_dir / "traces" / stage / f"{q.question_id}.json"
            assert trace_path.exists(), f"Missing trace: {trace_path}"
            payload = json.loads(trace_path.read_text(encoding="utf-8"))
            assert payload["question_id"] == q.question_id
            assert payload["stage_name"] == stage
            assert "retrieved_pages" in payload
            assert "latency_ms" in payload

    # Check CSV + Markdown written
    assert (out_dir / "ablation_summary.csv").exists()
    assert (out_dir / "ablation_report.md").exists()


def test_live_runner_falls_back_to_bm25_when_embeddings_fail(tmp_path: Path) -> None:
    pdf_dir = tmp_path / "pdfs"
    work_dir = tmp_path / "workspace"
    out_dir = tmp_path / "results"
    _create_synthetic_10k_pdf(pdf_dir / "ACME_2023_10K.pdf")

    q = EvalQuestion(
        question_id="q_bm25",
        question="What was ACME's Total Net Sales in FY2023?",
        company="ACME",
        fiscal_year=2023,
        doc_id="acme_2023_10k",
        category="single_table_lookup",
        answerable=True,
        gold_answer="$1,577 million",
        gold_numeric=1577.0,
        gold_unit="millions",
        gold_pages=[2],
    )
    fake_llm = FakeLLMClient(
        responses=["Total net sales were $1,577 million."],
        embed_fail=True,
    )
    runner = LiveAblationRunner(
        llm_client=fake_llm,
        pdf_dir=pdf_dir,
        work_dir=work_dir,
        output_dir=out_dir,
    )
    preds = runner("S1_NaiveRAG", [q])
    assert len(preds) == 1
    assert preds[0].is_correct is True
    assert 2 in preds[0].retrieved_pages


def test_run_ablation_cli_stages_and_limit_dry_run(tmp_path: Path) -> None:
    dataset_path = REPO_ROOT / "evals" / "sample_benchmark.json"
    exit_code = run_ablation_main(
        [
            "--dataset",
            str(dataset_path),
            "--output-dir",
            str(tmp_path),
            "--dry-run",
            "--stages",
            "S1_NaiveRAG,S4_FullAuditProof",
            "--limit",
            "4",
        ]
    )
    assert exit_code == 0
    with (tmp_path / "ablation_summary.csv").open("r", encoding="utf-8", newline="") as fh:
        rows = list(csv.DictReader(fh))
    assert [row["stage_name"] for row in rows] == ["S1_NaiveRAG", "S4_FullAuditProof"]
    assert all(int(row["total_questions"]) == 4 for row in rows)


def test_format_evidence_block_respects_max_chars_and_keeps_top_chunks() -> None:
    chunks = [
        {
            "chunk_id": f"c{i}",
            "doc_id": "pepsico_2022_10k",
            "page": i,
            "section": "Item 8",
            "source_type": "table",
            "unit_scale": "millions",
            "content": f"ROW_{i}_" + ("X" * 4800),
        }
        for i in range(1, 5)
    ]
    formatted = _format_evidence_block(chunks)
    assert len(formatted) <= 12000
    assert "chunk_id=c1" in formatted
    assert "chunk_id=c2" in formatted
    assert "chunk_id=c4" not in formatted

    custom = _format_evidence_block(chunks, max_chars=600)
    assert len(custom) <= 600
    assert "chunk_id=c1" in custom
    assert "chunk_id=c2" not in custom


def test_s1_s2_s3_prompts_repeat_question_and_s3_bounds_footnote_hops(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    pdf_dir = tmp_path / "pdfs"
    work_dir = tmp_path / "workspace"
    _create_synthetic_10k_pdf(pdf_dir / "ACME_2023_10K.pdf")

    q = EvalQuestion(
        question_id="q_repeat",
        question="What was ACME's Total Net Sales in FY2023?",
        company="ACME",
        fiscal_year=2023,
        doc_id="acme_2023_10k",
        category="single_table_lookup",
        answerable=True,
        gold_answer="$1,577 million",
        gold_numeric=1577.0,
        gold_unit="millions",
        gold_pages=[2],
    )
    fake_llm = FakeLLMClient(
        responses=[
            "Total net sales were $1,577 million.",
            "Total net sales were $1,577 million.",
            json.dumps(
                {
                    "answer": "Total net sales were $1,577 million [cit_1].",
                    "citations": [{"chunk_id": "acme_2023_10k_p2_t1", "quote": "Total Net Sales"}],
                    "math_calls": [],
                }
            ),
        ]
    )
    runner = LiveAblationRunner(llm_client=fake_llm, pdf_dir=pdf_dir, work_dir=work_dir)
    runner.ensure_ingested([q])

    # S1 and S2 prompts must repeat the question after the evidence block
    runner._run_s1_naive(q)
    s1_prompt = fake_llm.calls[-1]["prompt"]
    assert s1_prompt.count(q.question) >= 2
    assert s1_prompt.rfind(q.question) > s1_prompt.index("EXCERPTS:")

    runner._run_s2_tables_and_tree(q)
    s2_prompt = fake_llm.calls[-1]["prompt"]
    assert s2_prompt.count(q.question) >= 2
    assert s2_prompt.rfind(q.question) > s2_prompt.index("STRUCTURED EVIDENCE:")

    # Stub retriever in S3 to return 6 chunks referencing Note 1..6 to verify bounding
    retrieve_calls: list[tuple[str, int]] = []

    class StubRetriever:
        def retrieve(
            self,
            query: str,
            *,
            company: str | None = None,
            fiscal_years: list[int] | None = None,
            doc_ids: list[str] | None = None,
            top_k: int = 8,
        ) -> dict[str, Any]:
            retrieve_calls.append((query, top_k))
            if query == q.question:
                return {
                    "chunks": [
                        {
                            "chunk_id": f"init_{i}",
                            "doc_id": "acme_2023_10k",
                            "filename": "ACME_2023_10K.pdf",
                            "company": "ACME",
                            "fiscal_year": 2023,
                            "page": i,
                            "section": "Item 8",
                            "source_type": "text",
                            "confidence": "EXTRACTED",
                            "bbox": [0.0, 0.0, 100.0, 100.0],
                            "unit_scale": "millions",
                            "content": f"See Note {i} for details." if i >= 3 else f"Revenue text chunk {i}.",
                        }
                        for i in range(1, 7)
                    ]
                }
            return {
                "chunks": [
                    {
                        "chunk_id": f"hop_{query}_{j}",
                        "doc_id": "acme_2023_10k",
                        "filename": "ACME_2023_10K.pdf",
                        "company": "ACME",
                        "fiscal_year": 2023,
                        "page": 10 + j,
                        "section": query,
                        "source_type": "text",
                        "confidence": "EXTRACTED",
                        "bbox": [0.0, 0.0, 100.0, 100.0],
                        "unit_scale": "millions",
                        "content": f"Footnote content for {query}.",
                    }
                    for j in range(top_k)
                ]
            }

    monkeypatch.setattr(runner, "_make_hybrid_retriever", lambda: StubRetriever())
    runner._run_s3_math_sandbox(q)

    s3_prompt = fake_llm.calls[-1]["prompt"]
    assert s3_prompt.count(q.question) >= 2
    assert s3_prompt.rfind(q.question) > s3_prompt.index("EVIDENCE CHUNKS:")

    # Only top-4 initial chunks scanned -> Note 3 and Note 4 (not Note 5 or Note 6), limit=2 each
    hop_calls = [(query, limit) for query, limit in retrieve_calls if query != q.question]
    assert len(hop_calls) <= 2
    assert [query for query, _ in hop_calls] == ["Note 3", "Note 4"]
    assert all(limit == 2 for _, limit in hop_calls)


def test_qual_judge_prompt_calibration_and_citation_marker_handling() -> None:
    low_sys = _QUAL_JUDGE_SYSTEM_PROMPT.lower()
    assert "[cit_1]" in _QUAL_JUDGE_SYSTEM_PROMPT
    assert "equivalent" in low_sys
    assert "restructuring" in low_sys
    assert "only" in low_sys and "contradicts" in low_sys

    captured: list[dict[str, str]] = []

    class CaptureJudgeLLM:
        def complete(
            self,
            prompt: str,
            *,
            system_prompt: str | None = None,
            temperature: float = 0.0,
        ) -> str:
            captured.append({"prompt": prompt, "system_prompt": system_prompt or ""})
            return json.dumps({"correct": True, "reason": "Same $411M restructuring figure."})

    ok = grade_qualitative_answer(
        "What were PepsiCo's FY2022 restructuring costs?",
        "The total restructuring and impairment charges for FY2022 are $411 million [cit_1].",
        "Pepsico's restructuring costs in FY2022 amounted to $411 million .",
        llm_client=CaptureJudgeLLM(),
    )
    assert ok is True
    assert len(captured) == 1
    assert "[cit_1]" not in captured[0]["prompt"].split("PREDICTED ANSWER:")[1]
    assert "$411 million" in captured[0]["prompt"]


def test_is_refusal_text_regression_pepsico_00735_and_genuine_refusals() -> None:
    # Real S2_TablesAndTree bug on financebench_id_00735: substantive answer with trailing caveat
    pepsico_00735 = (
        "PepsiCo disclosed that it is party to various litigation, claims, and other legal "
        "proceedings arising in the ordinary course of business. Management believes that the "
        "ultimate outcomes will not have a material adverse effect on its financial condition. "
        "However, the excerpts do not specify any materially important ongoing legal battles "
        "or quantify their financial impact. Not disclosed."
    )
    assert is_refusal_text(pepsico_00735) is False

    # Short substantive answer with contrast caveat should NOT be flagged as refusal
    assert (
        is_refusal_text(
            "Yes, PepsiCo is involved in routine litigation, though specific amounts are not disclosed."
        )
        is False
    )

    # Genuine S1/S2 refusals must still return True
    genuine_refusals = [
        "",
        "   ",
        "Not disclosed.",
        "Insufficient information to answer this question.",
        "Cannot be determined from the provided excerpts.",
        "The provided excerpts do not contain FY2015 revenue for Jordan.",
        "Based on the provided excerpts, this information is not disclosed.",
        "This information is not disclosed in the FY2023 10-K.",
        "The FY2015 revenue for Jordan cannot be determined from this filing.",
        "I cannot answer this question because the filing does not disclose it.",
    ]
    for sample in genuine_refusals:
        assert is_refusal_text(sample) is True, f"Expected refusal for: {sample!r}"


def test_live_runner_prints_progress_per_question(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    pdf_dir = tmp_path / "pdfs"
    work_dir = tmp_path / "workspace"
    _create_synthetic_10k_pdf(pdf_dir / "ACME_2023_10K.pdf")

    q = EvalQuestion(
        question_id="q_prog",
        question="What was ACME's Total Net Sales in FY2023?",
        company="ACME",
        fiscal_year=2023,
        doc_id="acme_2023_10k",
        category="single_table_lookup",
        answerable=True,
        gold_answer="$1,577 million",
        gold_numeric=1577.0,
        gold_unit="millions",
        gold_pages=[2],
    )
    fake_llm = FakeLLMClient(responses=["Total net sales were $1,577 million."])
    runner = LiveAblationRunner(llm_client=fake_llm, pdf_dir=pdf_dir, work_dir=work_dir)
    preds = runner("S1_NaiveRAG", [q])
    assert len(preds) == 1

    out = capsys.readouterr().out
    assert "[S1_NaiveRAG 1/1] q_prog -> VERIFIED" in out
    assert "ok=True" in out
    assert "r@5=True" in out
    assert "ms)" in out


def test_s3_indexed_line_citations_and_math_placeholder_unwrapping(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    pdf_dir = tmp_path / "pdfs"
    work_dir = tmp_path / "workspace"
    _create_synthetic_10k_pdf(pdf_dir / "ACME_2023_10K.pdf")

    q = EvalQuestion(
        question_id="q_s3_lines",
        question="What was ACME's operating margin in FY2023?",
        company="ACME",
        fiscal_year=2023,
        doc_id="acme_2023_10k",
        category="operating_margin",
        answerable=True,
        gold_answer="29.99%",
        gold_numeric=29.9937,
        gold_unit="%",
        gold_pages=[2],
    )

    fake_llm = FakeLLMClient(
        responses=[
            json.dumps(
                {
                    "answer": "Operating margin in FY2023 was {{math_1}} [L1].",
                    "line_ids": ["L1"],
                    "math_calls": [
                        {
                            "step_id": "math_1",
                            "description": "Operating margin",
                            "expression": "margin({{op_inc}}, {{sales}})",
                            "inputs": {"op_inc": 473.0, "sales": 1577.0},
                            "unit": "%",
                        },
                        {
                            "step_id": "math_2",
                            "description": "Rounded operating margin",
                            "expression": "round({{math_1}}, 1)",
                            "inputs": {},
                            "unit": "%",
                        },
                    ],
                }
            ),
            json.dumps(
                {
                    "answer": "Total net sales were $1,577 million {{math_1}} [L2].",
                    "citations": [{"line_id": "L2"}],
                    "math_calls": [],
                }
            ),
        ]
    )
    runner = LiveAblationRunner(llm_client=fake_llm, pdf_dir=pdf_dir, work_dir=work_dir)
    runner.ensure_ingested([q])

    class StubRetriever:
        def retrieve(
            self,
            query: str,
            *,
            company: str | None = None,
            fiscal_years: list[int] | None = None,
            doc_ids: list[str] | None = None,
            top_k: int = 8,
        ) -> dict[str, Any]:
            return {
                "chunks": [
                    {
                        "chunk_id": "acme_2023_10k_p2_t1",
                        "doc_id": "acme_2023_10k",
                        "filename": "ACME_2023_10K.pdf",
                        "company": "ACME",
                        "fiscal_year": 2023,
                        "page": 2,
                        "section": "Item 8",
                        "source_type": "table",
                        "confidence": "EXTRACTED",
                        "bbox": [72.0, 100.0, 500.0, 212.0],
                        "unit_scale": "millions",
                        "content": "Total Net Sales: $1,577\n\nOperating Income: $473",
                    }
                ]
            }

    monkeypatch.setattr(runner, "_make_hybrid_retriever", lambda: StubRetriever())

    # 1. line_ids: ["L1"] + [L1] -> [cit_1] + {{op_inc}}/{{sales}}/{{math_1}} unwrapping
    verdict, answer, reason, citations, math_trace, checks, ret_pages = (
        runner._run_s3_math_sandbox(q)
    )
    s3_prompt = fake_llm.calls[0]["prompt"]
    assert "[L1] Total Net Sales: $1,577" in s3_prompt
    assert "[L2] Operating Income: $473" in s3_prompt
    assert verdict == "VERIFIED"
    assert reason is None
    assert "[L1]" not in answer
    assert "[cit_1]" in answer
    assert "29.99%" in answer
    assert len(citations) == 1
    assert citations[0]["citation_id"] == "cit_1"
    assert citations[0]["doc_id"] == "acme_2023_10k"
    assert citations[0]["page"] == 2
    assert citations[0]["quote"] == "Total Net Sales: $1,577"
    assert len(math_trace) == 2
    assert math_trace[0]["step_id"] == "math_1"
    assert math_trace[0]["result"] == pytest.approx(29.9936588, rel=1e-4)
    assert math_trace[1]["step_id"] == "math_2"
    assert math_trace[1]["result"] == pytest.approx(30.0)
    assert checks == []
    assert ret_pages == [2]

    # 2. citations: [{"line_id": "L2"}] + stray {{math_1}} stripped when math_trace is empty
    verdict2, answer2, _reason2, citations2, math_trace2, _checks2, _pages2 = (
        runner._run_s3_math_sandbox(q)
    )
    assert verdict2 == "VERIFIED"
    assert math_trace2 == []
    assert "{{math_1}}" not in answer2
    assert "[L2]" not in answer2
    assert "[cit_1]" in answer2
    assert answer2 == "Total net sales were $1,577 million [cit_1]."
    assert len(citations2) == 1
    assert citations2[0]["citation_id"] == "cit_1"
    assert citations2[0]["quote"] == "Operating Income: $473"


def test_grade_prediction_percent_to_ratio_alignment_and_half_ulp() -> None:
    # Real FinanceBench case: financebench_id_03473 (Coca-Cola FY2017 ROA)
    q_roa = EvalQuestion(
        question_id="financebench_id_03473",
        question="What is Coca-Cola's FY2017 ROA?",
        company="Coca-Cola",
        fiscal_year=2017,
        doc_id="coca_cola_2017_10k",
        category="ratio",
        answerable=True,
        gold_answer="0.01",
        gold_numeric=0.01,
        gold_unit="ratio",
        gold_pages=[60],
    )

    # 1. math_trace returns percent (1.4249) + answer text says "1.43%"
    pred_trace = grade_prediction(
        question=q_roa,
        stage_name="S4_FullAuditProof",
        verdict="VERIFIED",
        predicted_answer="The FY2017 ROA is 1.43%.",
        retrieved_pages=[60],
        citations=[{"citation_id": "cit_1"}],
        math_trace=[{"step_id": "math_1", "result": 1.4249, "unit": "percent"}],
        verification_checks=[{"check_name": "numeric_grounding", "passed": True}],
        latency_ms=100.0,
    )
    assert pred_trace.is_correct is True
    assert pred_trace.predicted_numeric == pytest.approx(0.014249, rel=1e-6)
    assert pred_trace.hallucinated is False

    # 2. answer text alone says "1.43%" (no math_trace, e.g. S1/S2)
    pred_text = grade_prediction(
        question=q_roa,
        stage_name="S2_TablesAndTree",
        verdict="VERIFIED",
        predicted_answer="The FY2017 ROA is 1.43%.",
        retrieved_pages=[60],
        citations=[],
        math_trace=[],
        verification_checks=[],
        latency_ms=100.0,
    )
    assert pred_text.is_correct is True
    assert pred_text.predicted_numeric == pytest.approx(0.0143, rel=1e-6)

    # 3. Wrong percentage (1.60% -> 0.016 > 0.015) MUST still fail
    pred_wrong = grade_prediction(
        question=q_roa,
        stage_name="S4_FullAuditProof",
        verdict="VERIFIED",
        predicted_answer="The FY2017 ROA is 1.60%.",
        retrieved_pages=[60],
        citations=[{"citation_id": "cit_1"}],
        math_trace=[{"step_id": "math_1", "result": 1.6, "unit": "%"}],
        verification_checks=[{"check_name": "numeric_grounding", "passed": True}],
        latency_ms=100.0,
    )
    assert pred_wrong.is_correct is False

    # 4. Bare non-percent number "1.43" against ratio gold MUST NOT be divided by 100
    pred_bare = grade_prediction(
        question=q_roa,
        stage_name="S2_TablesAndTree",
        verdict="VERIFIED",
        predicted_answer="The FY2017 ROA is 1.43.",
        retrieved_pages=[60],
        citations=[],
        math_trace=[],
        verification_checks=[],
        latency_ms=100.0,
    )
    assert pred_bare.is_correct is False


def test_grade_prediction_ratio_math_trace_to_percent_gold() -> None:
    q_pct = EvalQuestion(
        question_id="q_margin_pct",
        question="What was ACME's operating margin?",
        company="ACME",
        fiscal_year=2023,
        doc_id="acme_2023_10k",
        category="operating_margin",
        answerable=True,
        gold_answer="16.5%",
        gold_numeric=16.5,
        gold_unit="%",
        gold_pages=[2],
    )

    # Plain decimal ratio from math_trace with unit="" and |pred| <= 1.0
    pred_empty_unit = grade_prediction(
        question=q_pct,
        stage_name="S4_FullAuditProof",
        verdict="VERIFIED",
        predicted_answer="Operating margin was 16.5%.",
        retrieved_pages=[2],
        citations=[{"citation_id": "cit_1"}],
        math_trace=[{"step_id": "math_1", "result": 0.1654, "unit": ""}],
        verification_checks=[{"check_name": "numeric_grounding", "passed": True}],
        latency_ms=100.0,
    )
    assert pred_empty_unit.is_correct is True
    assert pred_empty_unit.predicted_numeric == pytest.approx(16.54, rel=1e-6)

    # Ratio unit in math_trace with answer text not containing %
    pred_ratio_unit = grade_prediction(
        question=q_pct,
        stage_name="S3_MathSandbox",
        verdict="VERIFIED",
        predicted_answer="Operating margin ratio was 0.1652.",
        retrieved_pages=[2],
        citations=[{"citation_id": "cit_1"}],
        math_trace=[{"step_id": "math_1", "result": 0.1652, "unit": "ratio"}],
        verification_checks=[],
        latency_ms=100.0,
    )
    assert pred_ratio_unit.is_correct is True
    assert pred_ratio_unit.predicted_numeric == pytest.approx(16.52, rel=1e-6)

    # Wrong ratio from math_trace MUST still fail
    pred_wrong = grade_prediction(
        question=q_pct,
        stage_name="S3_MathSandbox",
        verdict="VERIFIED",
        predicted_answer="Operating margin ratio was 0.18.",
        retrieved_pages=[2],
        citations=[{"citation_id": "cit_1"}],
        math_trace=[{"step_id": "math_1", "result": 0.18, "unit": "ratio"}],
        verification_checks=[],
        latency_ms=100.0,
    )
    assert pred_wrong.is_correct is False

    # Small gold percent (0.5%) must still match 0.5 directly without forced x100
    q_small_pct = EvalQuestion(
        question_id="q_small_pct",
        question="What was ACME's net margin?",
        company="ACME",
        fiscal_year=2023,
        doc_id="acme_2023_10k",
        category="ratio",
        answerable=True,
        gold_answer="0.5%",
        gold_numeric=0.5,
        gold_unit="percent",
        gold_pages=[2],
    )
    pred_small = grade_prediction(
        question=q_small_pct,
        stage_name="S4_FullAuditProof",
        verdict="VERIFIED",
        predicted_answer="Net margin was 0.5%.",
        retrieved_pages=[2],
        citations=[{"citation_id": "cit_1"}],
        math_trace=[{"step_id": "math_1", "result": 0.5, "unit": ""}],
        verification_checks=[{"check_name": "numeric_grounding", "passed": True}],
        latency_ms=100.0,
    )
    assert pred_small.is_correct is True
    assert pred_small.predicted_numeric == pytest.approx(0.5, rel=1e-6)

    # Value > 1.0 in math_trace with unit="" must NOT be multiplied by 100
    q_large_pct = EvalQuestion(
        question_id="q_large_pct",
        question="What was ACME's YoY growth?",
        company="ACME",
        fiscal_year=2023,
        doc_id="acme_2023_10k",
        category="yoy_growth",
        answerable=True,
        gold_answer="125%",
        gold_numeric=125.0,
        gold_unit="%",
        gold_pages=[2],
    )
    pred_over_one = grade_prediction(
        question=q_large_pct,
        stage_name="S3_MathSandbox",
        verdict="VERIFIED",
        predicted_answer="Growth ratio was 1.25.",
        retrieved_pages=[2],
        citations=[{"citation_id": "cit_1"}],
        math_trace=[{"step_id": "math_1", "result": 1.25, "unit": ""}],
        verification_checks=[],
        latency_ms=100.0,
    )
    assert pred_over_one.is_correct is False
