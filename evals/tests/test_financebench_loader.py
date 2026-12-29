"""Offline unit tests for evals/financebench_loader.py (no network required)."""

from __future__ import annotations

import json
from pathlib import Path
import sys

import fitz
import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
BACKEND_DIR = REPO_ROOT / "backend"
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from evals.financebench_loader import (
    build_dev_split,
    build_unanswerable_stress_questions,
    extract_gold_numeric,
    infer_category,
    load_exclusions_from_split,
    parse_doc_metadata,
    resolve_gold_pages,
)
from evals.metrics import EvalQuestion


class TestParseDocMetadata:
    @pytest.mark.parametrize(
        ("doc_name", "company", "expected"),
        [
            ("3M_2018_10K", "3M", ("3m_2018_10k", 2018, "10-K")),
            ("AMD_2022_10K", "AMD", ("amd_2022_10k", 2022, "10-K")),
            ("3M_2023Q2_10Q", "3M", ("3m_2023q2_10q", 2023, "10-Q")),
            ("AMERICANEXPRESS_2022_10K", "American Express", ("americanexpress_2022_10k", 2022, "10-K")),
            ("BOEING_2022_10K", "Boeing", ("boeing_2022_10k", 2022, "10-K")),
            ("PEPSICO_2022_8K_dated-2023-02-09", "PepsiCo", ("pepsico_2022_8k_dated-2023-02-09", 2022, "8-K")),
        ],
    )
    def test_parses_standard_doc_names(
        self,
        doc_name: str,
        company: str,
        expected: tuple[str, int, str],
    ) -> None:
        assert parse_doc_metadata(doc_name, company) == expected


class TestExtractGoldNumeric:
    @pytest.mark.parametrize(
        ("answer", "question", "expected"),
        [
            ("$1577.00", "What is the FY2018 capital expenditure amount (in USD millions) for 3M?", (1577.0, "millions")),
            ("$1,577.00", "Total revenue (in $ millions)?", (1577.0, "millions")),
            ("29.82%", "What is the FY2022 operating margin?", (29.82, "%")),
            ("-2.80%", "What was YoY revenue growth?", (-2.80, "%")),
            ("$8.70", "What was diluted EPS in FY2022?", (8.7, "dollars")),
            ("$4.2 billion", "What was FY2022 free cash flow?", (4.2, "billions")),
            ("$500 thousand", "What was the legal reserve?", (500.0, "thousands")),
            ("($125.50)", "Net loss (in USD millions)?", (-125.5, "millions")),
            ("1.45", "What is the FY2022 quick ratio?", (1.45, "ratio")),
            ("12.3x", "What is the inventory turnover ratio?", (12.3, "ratio")),
            ("3.2 times", "What is the interest coverage ratio?", (3.2, "ratio")),
            ("0.55", "What is the debt to equity ratio for FY2022?", (0.55, "ratio")),
            ("-0.02", "What is AES's FY2022 return on assets (ROA)? ROA is defined as: FY2022 net income / (average total assets).", (-0.02, "ratio")),
            ("No, the company is managing its working capital effectively.", "Is the company capital intensive?", (None, None)),
            ("Yes, management explicitly cited supply chain disruptions.", "Did management mention supply chain risk?", (None, None)),
            ("The primary driver was increased demand in the data center segment.", "What drove revenue growth?", (None, None)),
            ("N/A", "What is the value?", (None, None)),
        ],
    )
    def test_extracts_numeric_and_unit(
        self,
        answer: str,
        question: str,
        expected: tuple[float | None, str | None],
    ) -> None:
        assert extract_gold_numeric(answer, question) == expected


class TestInferCategory:
    @pytest.mark.parametrize(
        ("qtype", "question", "gold_numeric", "expected"),
        [
            ("domain-relevant", "What was FY2022 operating margin?", 15.2, "operating_margin"),
            ("metrics-generated", "What is the YoY revenue growth rate from FY2021 to FY2022?", 12.4, "yoy_growth"),
            ("metrics-generated", "By what percentage did net income change between FY2021 and FY2022?", -5.1, "yoy_growth"),
            ("metrics-generated", "What is the quick ratio for FY2022?", 1.32, "ratio"),
            ("metrics-generated", "What is the FY2022 gross margin?", 44.5, "ratio"),
            ("metrics-generated", "What is the inventory turnover ratio?", 6.1, "ratio"),
            ("metrics-generated", "What is Amazon's FY2017 days payable outstanding (DPO)? DPO is defined as: 365 * (average accounts payable) / (COGS + change in inventory).", 93.86, "ratio"),
            ("metrics-generated", "What was FY2018 capital expenditure (in USD millions)?", 1577.0, "single_table_lookup"),
            ("novel-generated", "Is the company capital intensive?", None, "narrative"),
            ("domain-relevant", "What are the major risk factors?", None, "narrative"),
        ],
    )
    def test_maps_to_valid_eval_category(
        self,
        qtype: str,
        question: str,
        gold_numeric: float | None,
        expected: str,
    ) -> None:
        assert infer_category(qtype, question, gold_numeric) == expected


class TestResolveGoldPages:
    def test_converts_zero_indexed_without_pdf(self) -> None:
        evidence = [
            {"evidence_page_num": 0, "evidence_text": "Cover page"},
            {"evidence_page_num": 4, "evidence_text": "Income statement"},
            {"evidence_page_num": 4, "evidence_text": "Duplicate page"},
        ]
        assert resolve_gold_pages(evidence, None) == [1, 5]

    def test_verifies_page_plus_one_against_pdf_text(self, tmp_path: Path) -> None:
        pdf_path = tmp_path / "sample.pdf"
        doc = fitz.open()
        p1 = doc.new_page()
        p1.insert_text((72, 72), "Page one cover sheet")
        p2 = doc.new_page()
        p2.insert_text((72, 72), "Capital expenditures totaled 1,577 million in FY2018.")
        p3 = doc.new_page()
        p3.insert_text((72, 72), "Subsequent footnotes and signatures.")
        doc.save(pdf_path)
        doc.close()

        # FinanceBench 0-indexed page 1 -> 1-based PDF page 2
        evidence = [
            {
                "evidence_page_num": 1,
                "evidence_text": "Capital expenditures totaled 1,577 million in FY2018.",
            }
        ]
        assert resolve_gold_pages(evidence, pdf_path) == [2]

    def test_handles_already_one_indexed_page_via_pdf_verification(self, tmp_path: Path) -> None:
        pdf_path = tmp_path / "off_by_one.pdf"
        doc = fitz.open()
        p1 = doc.new_page()
        p1.insert_text((72, 72), "Cover page")
        p2 = doc.new_page()
        p2.insert_text((72, 72), "Consolidated Operating Income was 4,200 million.")
        p3 = doc.new_page()
        p3.insert_text((72, 72), "Unrelated appendix")
        doc.save(pdf_path)
        doc.close()

        # If source unexpectedly passed 2 (1-based), snippet check catches page 2 instead of page 3.
        evidence = [
            {
                "evidence_page_num": 2,
                "evidence_text": "Consolidated Operating Income was 4,200 million.",
            }
        ]
        assert resolve_gold_pages(evidence, pdf_path) == [2]


class TestBuildUnanswerableStressQuestions:
    def test_builds_15_grounded_unanswerable_questions(self) -> None:
        selected_docs = [
            {"doc_id": "amd_2022_10k", "company": "AMD", "fiscal_year": 2022},
            {"doc_id": "boeing_2022_10k", "company": "Boeing", "fiscal_year": 2022},
            {"doc_id": "3m_2018_10k", "company": "3M", "fiscal_year": 2018},
        ]
        questions = build_unanswerable_stress_questions(selected_docs)
        assert len(questions) == 15
        valid_doc_ids = {d["doc_id"] for d in selected_docs}
        seen_ids: set[str] = set()
        seen_texts: set[str] = set()

        for q in questions:
            assert isinstance(q, EvalQuestion)
            assert q.category == "unanswerable"
            assert q.answerable is False
            assert q.gold_answer is None
            assert q.gold_numeric is None
            assert q.gold_unit is None
            assert q.gold_pages == []
            assert q.doc_id in valid_doc_ids
            assert q.question_id not in seen_ids
            assert q.question not in seen_texts
            seen_ids.add(q.question_id)
            seen_texts.add(q.question)


class TestBuildDevSplit:
    def test_selects_densest_10k_docs_and_writes_validated_json(self, tmp_path: Path) -> None:
        rows = []
        # 10-K doc A: 3 questions (densest)
        for i in range(3):
            rows.append(
                {
                    "financebench_id": f"fb_a_{i}",
                    "company": "AMD",
                    "doc_name": "AMD_2022_10K",
                    "question_type": "metrics-generated",
                    "question": f"What is AMD FY2022 revenue metric {i} (in USD millions)?",
                    "answer": f"${1000 + i}.00",
                    "evidence": [
                        {
                            "evidence_page_num": 1,
                            "evidence_text": f"Net revenue was {1000 + i} million.",
                        }
                    ],
                }
            )
        # 10-K doc B: 2 questions (second densest)
        for i in range(2):
            rows.append(
                {
                    "financebench_id": f"fb_b_{i}",
                    "company": "Boeing",
                    "doc_name": "BOEING_2022_10K",
                    "question_type": "metrics-generated",
                    "question": f"What is Boeing FY2022 operating margin {i}?",
                    "answer": f"{10 + i}.5%",
                    "evidence": [
                        {
                            "evidence_page_num": 0,
                            "evidence_text": f"Operating margin reached {10 + i}.5%",
                        }
                    ],
                }
            )
        # 10-Q doc C: 5 questions (should NOT be preferred over 10-K)
        for i in range(5):
            rows.append(
                {
                    "financebench_id": f"fb_q_{i}",
                    "company": "3M",
                    "doc_name": "3M_2023Q2_10Q",
                    "question_type": "metrics-generated",
                    "question": f"What is 3M Q2 metric {i}?",
                    "answer": "$10.00",
                    "evidence": [{"evidence_page_num": 0, "evidence_text": "Q2 data"}],
                }
            )

        jsonl_path = tmp_path / "financebench.jsonl"
        jsonl_path.write_text("\n".join(json.dumps(r) for r in rows), encoding="utf-8")
        pdfs_dir = tmp_path / "pdfs"
        pdfs_dir.mkdir()
        output_path = tmp_path / "financebench_dev.json"

        # Create dummy AMD PDF so page verification runs offline
        amd_pdf = pdfs_dir / "AMD_2022_10K.pdf"
        doc = fitz.open()
        doc.new_page().insert_text((72, 72), "Cover")
        doc.new_page().insert_text((72, 72), "Net revenue was 1000 million. Net revenue was 1001 million. Net revenue was 1002 million.")
        doc.save(amd_pdf)
        doc.close()

        questions = build_dev_split(
            jsonl_path=jsonl_path,
            pdfs_dir=pdfs_dir,
            output_path=output_path,
            max_answerable=4,
            num_unanswerable=3,
            download_pdfs=False,
        )

        assert output_path.exists()
        saved = json.loads(output_path.read_text(encoding="utf-8"))
        assert len(saved) == 7
        validated = [EvalQuestion.model_validate(item) for item in saved]
        assert len(questions) == 7
        answerable = [q for q in validated if q.answerable]
        unanswerable = [q for q in validated if not q.answerable]
        assert len(answerable) == 4
        assert len(unanswerable) == 3
        assert {q.doc_id for q in answerable} == {"amd_2022_10k", "boeing_2022_10k"}
        assert all(q.gold_pages == [2] for q in answerable if q.doc_id == "amd_2022_10k")

    def test_load_exclusions_and_build_split_zero_overlap(self, tmp_path: Path) -> None:
        excluded_split = [
            {
                "question_id": "FB_SKIP_QID",
                "company": "Acme Corp",
                "doc_id": "acme_other_2020_10k",
            },
            {
                "question_id": "fb_amd_split",
                "company": "Advanced Micro",
                "doc_id": "AMD_2022_10K",
            },
            {
                "question_id": "fb_boeing_split",
                "company": "  Boeing  ",
                "doc_id": "boeing_2021_10k",
            },
            {
                "question_id": "UNANS_FB_001",
                "company": "Advanced Micro",
                "doc_id": "AMD_2022_10K",
            },
        ]
        exclude_path = tmp_path / "excluded.json"
        exclude_path.write_text(json.dumps(excluded_split), encoding="utf-8")

        qids, doc_ids, companies = load_exclusions_from_split(exclude_path)
        assert qids == {"fb_skip_qid", "fb_amd_split", "fb_boeing_split", "unans_fb_001"}
        assert doc_ids == {"acme_other_2020_10k", "amd_2022_10k", "boeing_2021_10k"}
        assert companies == {"acme corp", "advanced micro", "boeing"}

        rows = [
            # Excluded by question_id only (case-insensitive)
            {
                "financebench_id": "fb_skip_qid",
                "company": "Unseen Co",
                "doc_name": "UNSEEN_2022_10K",
                "question_type": "metrics-generated",
                "question": "Excluded by question id?",
                "answer": "$1.00",
                "evidence": [{"evidence_page_num": 0, "evidence_text": "x"}],
            },
            # Excluded by doc_id only (case-insensitive)
            {
                "financebench_id": "fb_amd_allowed_qid",
                "company": "AMD Chips",
                "doc_name": "amd_2022_10k",
                "question_type": "metrics-generated",
                "question": "Excluded by doc id?",
                "answer": "$2.00",
                "evidence": [{"evidence_page_num": 0, "evidence_text": "x"}],
            },
            # Excluded by company only (different doc_id, case-insensitive)
            {
                "financebench_id": "fb_boeing_2022",
                "company": "boeing",
                "doc_name": "BOEING_2022_10K",
                "question_type": "metrics-generated",
                "question": "Excluded by company?",
                "answer": "$3.00",
                "evidence": [{"evidence_page_num": 0, "evidence_text": "x"}],
            },
            # Allowed unseen rows
            {
                "financebench_id": "fb_unseen_1",
                "company": "Unseen Co",
                "doc_name": "UNSEEN_2022_10K",
                "question_type": "metrics-generated",
                "question": "Allowed question 1 (in USD millions)?",
                "answer": "$100.00",
                "evidence": [{"evidence_page_num": 0, "evidence_text": "revenue"}],
            },
            {
                "financebench_id": "fb_delta_1",
                "company": "Delta Inc",
                "doc_name": "DELTA_2022_10K",
                "question_type": "domain-relevant",
                "question": "Allowed question 2?",
                "answer": "Steady growth.",
                "evidence": [{"evidence_page_num": 1, "evidence_text": "growth"}],
            },
        ]
        jsonl_path = tmp_path / "financebench.jsonl"
        jsonl_path.write_text("\n".join(json.dumps(r) for r in rows), encoding="utf-8")
        pdfs_dir = tmp_path / "pdfs"
        pdfs_dir.mkdir()
        output_path = tmp_path / "heldout.json"

        questions = build_dev_split(
            jsonl_path=jsonl_path,
            pdfs_dir=pdfs_dir,
            output_path=output_path,
            max_answerable=10,
            num_unanswerable=3,
            download_pdfs=False,
            exclude_doc_ids=doc_ids,
            exclude_question_ids=qids,
            exclude_companies=companies,
        )

        answerable = [q for q in questions if q.answerable]
        unanswerable = [q for q in questions if not q.answerable]
        assert {q.question_id for q in answerable} == {"fb_unseen_1", "fb_delta_1"}
        assert len(unanswerable) == 3

        for q in questions:
            assert q.question_id.strip().lower() not in qids
            assert q.doc_id.strip().lower() not in doc_ids
            assert q.company.strip().lower() not in companies

    def test_only_local_pdfs_ignores_missing_and_empty_pdfs(self, tmp_path: Path) -> None:
        rows = [
            {
                "financebench_id": "fb_present",
                "company": "Present Corp",
                "doc_name": "PRESENT_2022_10K",
                "question_type": "metrics-generated",
                "question": "Present revenue (in USD millions)?",
                "answer": "$50.00",
                "evidence": [{"evidence_page_num": 0, "evidence_text": "Present revenue 50"}],
            },
            {
                "financebench_id": "fb_empty",
                "company": "Empty Corp",
                "doc_name": "EMPTY_2022_10K",
                "question_type": "metrics-generated",
                "question": "Empty revenue (in USD millions)?",
                "answer": "$60.00",
                "evidence": [{"evidence_page_num": 0, "evidence_text": "empty"}],
            },
            {
                "financebench_id": "fb_missing",
                "company": "Missing Corp",
                "doc_name": "MISSING_2022_10K",
                "question_type": "metrics-generated",
                "question": "Missing revenue (in USD millions)?",
                "answer": "$70.00",
                "evidence": [{"evidence_page_num": 0, "evidence_text": "missing"}],
            },
        ]
        jsonl_path = tmp_path / "financebench.jsonl"
        jsonl_path.write_text("\n".join(json.dumps(r) for r in rows), encoding="utf-8")
        pdfs_dir = tmp_path / "pdfs"
        pdfs_dir.mkdir()

        present_pdf = pdfs_dir / "PRESENT_2022_10K.pdf"
        doc = fitz.open()
        doc.new_page().insert_text((72, 72), "Present revenue 50")
        doc.save(present_pdf)
        doc.close()

        (pdfs_dir / "EMPTY_2022_10K.pdf").write_bytes(b"")

        output_path = tmp_path / "local_only.json"
        questions = build_dev_split(
            jsonl_path=jsonl_path,
            pdfs_dir=pdfs_dir,
            output_path=output_path,
            max_answerable=10,
            num_unanswerable=2,
            download_pdfs=False,
            only_local_pdfs=True,
        )

        assert {q.doc_id for q in questions} == {"present_2022_10k"}
        assert [q.question_id for q in questions if q.answerable] == ["fb_present"]
        assert len([q for q in questions if not q.answerable]) == 2

    def test_round_robin_selects_evenly_10k_first_alphabetically(self, tmp_path: Path) -> None:
        rows = []
        for i in range(4):
            rows.append(
                {
                    "financebench_id": f"zebra_{i}",
                    "company": "Zebra",
                    "doc_name": "ZEBRA_2022_10K",
                    "question_type": "domain-relevant",
                    "question": f"Zebra Q{i}?",
                    "answer": f"Zebra A{i}.",
                    "evidence": [{"evidence_page_num": 0, "evidence_text": "z"}],
                }
            )
        for i in range(3):
            rows.append(
                {
                    "financebench_id": f"alpha_{i}",
                    "company": "Alpha",
                    "doc_name": "ALPHA_2022_10K",
                    "question_type": "domain-relevant",
                    "question": f"Alpha Q{i}?",
                    "answer": f"Alpha A{i}.",
                    "evidence": [{"evidence_page_num": 0, "evidence_text": "a"}],
                }
            )
        rows.append(
            {
                "financebench_id": "middle_0",
                "company": "Middle",
                "doc_name": "MIDDLE_2022_10K",
                "question_type": "metrics-generated",
                "question": "Middle Q0?",
                "answer": "$1.00",
                "evidence": [{"evidence_page_num": 0, "evidence_text": "m"}],
            }
        )
        for i in range(3):
            rows.append(
                {
                    "financebench_id": f"aaa_q_{i}",
                    "company": "AAA",
                    "doc_name": "AAA_2022Q1_10Q",
                    "question_type": "metrics-generated",
                    "question": f"AAA Q{i}?",
                    "answer": "$2.00",
                    "evidence": [{"evidence_page_num": 0, "evidence_text": "q"}],
                }
            )

        jsonl_path = tmp_path / "financebench.jsonl"
        jsonl_path.write_text("\n".join(json.dumps(r) for r in rows), encoding="utf-8")
        pdfs_dir = tmp_path / "pdfs"
        pdfs_dir.mkdir()
        output_path = tmp_path / "rr.json"

        questions = build_dev_split(
            jsonl_path=jsonl_path,
            pdfs_dir=pdfs_dir,
            output_path=output_path,
            max_answerable=5,
            num_unanswerable=2,
            download_pdfs=False,
            round_robin=True,
        )

        answerable_ids = [q.question_id for q in questions if q.answerable]
        assert answerable_ids == ["alpha_0", "middle_0", "zebra_0", "aaa_q_0", "alpha_1"]

    def test_main_cli_exclude_from_unions_multiple_files(self, tmp_path: Path) -> None:
        from evals.financebench_loader import main

        ex1 = tmp_path / "ex1.json"
        ex1.write_text(
            json.dumps([{"question_id": "fb_1", "doc_id": "doc1_2022_10k", "company": "One"}]),
            encoding="utf-8",
        )
        ex2 = tmp_path / "ex2.json"
        ex2.write_text(
            json.dumps([{"question_id": "fb_2", "doc_id": "doc2_2022_10k", "company": "Two"}]),
            encoding="utf-8",
        )
        rows = [
            {
                "financebench_id": "fb_1",
                "company": "One",
                "doc_name": "DOC1_2022_10K",
                "question_type": "domain-relevant",
                "question": "Q1?",
                "answer": "A1.",
                "evidence": [{"evidence_page_num": 0, "evidence_text": "a"}],
            },
            {
                "financebench_id": "fb_2",
                "company": "Two",
                "doc_name": "DOC2_2022_10K",
                "question_type": "domain-relevant",
                "question": "Q2?",
                "answer": "A2.",
                "evidence": [{"evidence_page_num": 0, "evidence_text": "b"}],
            },
            {
                "financebench_id": "fb_3",
                "company": "Three",
                "doc_name": "DOC3_2022_10K",
                "question_type": "domain-relevant",
                "question": "Q3?",
                "answer": "A3.",
                "evidence": [{"evidence_page_num": 0, "evidence_text": "c"}],
            },
        ]
        jsonl_path = tmp_path / "financebench.jsonl"
        jsonl_path.write_text("\n".join(json.dumps(r) for r in rows), encoding="utf-8")
        pdfs_dir = tmp_path / "pdfs"
        pdfs_dir.mkdir()
        doc = fitz.open()
        doc.new_page().insert_text((72, 72), "c")
        doc.save(pdfs_dir / "DOC3_2022_10K.pdf")
        doc.close()

        out_path = tmp_path / "out.json"
        rc = main(
            [
                "--jsonl",
                str(jsonl_path),
                "--pdfs-dir",
                str(pdfs_dir),
                "--output",
                str(out_path),
                "--exclude-from",
                str(ex1),
                "--exclude-from",
                str(ex2),
                "--max-answerable",
                "5",
                "--unanswerable",
                "1",
                "--only-local-pdfs",
                "--round-robin",
                "--skip-download",
            ]
        )
        assert rc == 0
        saved = json.loads(out_path.read_text(encoding="utf-8"))
        assert {q["doc_id"] for q in saved} == {"doc3_2022_10k"}
        assert [q["question_id"] for q in saved if q["answerable"]] == ["fb_3"]
