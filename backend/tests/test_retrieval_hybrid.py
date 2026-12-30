"""Tests for M2 multi-year hybrid retrieval, query routing, and PageIndex TOC navigation."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from auditproof.retrieval import (
    HybridRetriever,
    LocalVectorIndex,
    classify_query,
    extract_footnote_references,
    preferred_source_types,
    reciprocal_rank_fusion,
    score_toc_nodes,
)
from auditproof.retrieval.hybrid import (
    _detect_required_statements,
    _find_primary_statement_chunks,
    _looks_like_continued_list,
)
from auditproof.storage import AuditStore


def _seed_multi_year_store(db_path: Path) -> AuditStore:
    """Seed two fiscal years of Apple 10-K plus another company for isolation tests."""
    store = AuditStore(db_path)

    store.upsert_document(
        doc={
            "doc_id": "aapl_2022_10k",
            "filename": "AAPL_FY2022_10K.pdf",
            "company": "Apple Inc.",
            "ticker": "AAPL",
            "fiscal_year": 2022,
            "doc_type": "10-K",
            "page_count": 80,
        },
        toc_nodes=[
            {
                "node_id": "aapl22_item1a",
                "title": "Item 1A. Risk Factors",
                "level": 1,
                "start_page": 5,
                "end_page": 18,
                "summary": "Macroeconomic, supply chain, and regulatory risks.",
            },
            {
                "node_id": "aapl22_item8",
                "title": "Item 8. Financial Statements and Supplementary Data",
                "level": 1,
                "start_page": 29,
                "end_page": 55,
                "summary": "Consolidated Statements of Operations, Balance Sheets, Cash Flows.",
            },
        ],
        chunks=[
            {
                "chunk_id": "aapl22_p31_table",
                "page": 31,
                "section": "Item 8 — Consolidated Statements of Operations",
                "source_type": "table",
                "confidence": "EXTRACTED",
                "bbox": [72.0, 200.0, 540.0, 260.0],
                "unit_scale": "millions",
                "content": "Total net sales | $ 394,328 | Gross margin | 170,782",
                "summary": "FY2022 total net sales table",
            },
            {
                "chunk_id": "aapl22_p10_risk",
                "page": 10,
                "section": "Item 1A — Risk Factors",
                "source_type": "text",
                "confidence": "EXTRACTED",
                "bbox": [72.0, 120.0, 540.0, 220.0],
                "content": "Global supply chain disruptions could adversely affect product availability and margins.",
                "summary": "Supply chain risk disclosure FY2022",
            },
        ],
        tables=[],
    )

    store.upsert_document(
        doc={
            "doc_id": "aapl_2023_10k",
            "filename": "AAPL_FY2023_10K.pdf",
            "company": "Apple Inc.",
            "ticker": "AAPL",
            "fiscal_year": 2023,
            "doc_type": "10-K",
            "page_count": 80,
        },
        toc_nodes=[
            {
                "node_id": "aapl23_item1a",
                "title": "Item 1A. Risk Factors",
                "level": 1,
                "start_page": 5,
                "end_page": 18,
                "summary": "Competition, supply chain, cybersecurity, and legal risks.",
            },
            {
                "node_id": "aapl23_item7",
                "title": "Item 7. Management's Discussion and Analysis",
                "level": 1,
                "start_page": 20,
                "end_page": 28,
                "summary": "Segment performance, liquidity, and strategic commentary.",
            },
            {
                "node_id": "aapl23_item8",
                "title": "Item 8. Financial Statements — Consolidated Statements of Operations",
                "level": 1,
                "start_page": 30,
                "end_page": 32,
                "summary": "Audited revenue, operating income, net income, and EPS.",
            },
            {
                "node_id": "aapl23_note14",
                "title": "Note 14 — Debt and Commercial Paper",
                "level": 2,
                "start_page": 45,
                "end_page": 47,
                "summary": "Long-term debt maturities and fixed-rate notes schedule.",
            },
        ],
        chunks=[
            {
                "chunk_id": "aapl23_p31_table",
                "page": 31,
                "section": "Item 8 — Consolidated Statements of Operations",
                "source_type": "table",
                "confidence": "EXTRACTED",
                "bbox": [72.0, 210.5, 540.2, 248.0],
                "unit_scale": "millions",
                "content": "Total net sales | $ 383,285 | Operating income | $ 114,301",
                "summary": "FY2023 total net sales and operating income",
            },
            {
                "chunk_id": "aapl23_p22_text",
                "page": 22,
                "section": "Item 7 — MD&A",
                "source_type": "text",
                "confidence": "EXTRACTED",
                "bbox": [72.0, 100.0, 540.0, 180.0],
                "content": "Total net sales decreased slightly in FY2023 driven by foreign exchange headwinds.",
                "summary": "Narrative commentary on total net sales",
            },
            {
                "chunk_id": "aapl23_p23_chart",
                "page": 23,
                "section": "Item 7 — MD&A",
                "source_type": "chart_vlm",
                "confidence": "INFERRED",
                "bbox": [90.0, 300.0, 520.0, 480.0],
                "unit_scale": "millions",
                "content": "Bar chart showing Total net sales approximately $383,000 million in FY2023.",
                "summary": "VLM estimate of total net sales chart",
            },
            {
                "chunk_id": "aapl23_p46_debt",
                "page": 46,
                "section": "Note 14 — Debt",
                "source_type": "text",
                "confidence": "EXTRACTED",
                "bbox": [72.0, 150.0, 540.0, 260.0],
                "content": "Term debt obligations mature between 2024 and 2062. Total carrying value was $106,548 million.",
                "summary": "Maturity profile of borrowings",
            },
            {
                "chunk_id": "aapl23_p12_risk",
                "page": 12,
                "section": "Item 1A — Risk Factors",
                "source_type": "text",
                "confidence": "EXTRACTED",
                "bbox": [72.0, 90.0, 540.0, 190.0],
                "content": "The company faces intense competition and evolving regulatory scrutiny across global markets.",
                "summary": "Competitive and regulatory risk factors",
            },
        ],
        tables=[],
    )

    store.upsert_document(
        doc={
            "doc_id": "msft_2023_10k",
            "filename": "MSFT_FY2023_10K.pdf",
            "company": "Microsoft Corporation",
            "ticker": "MSFT",
            "fiscal_year": 2023,
            "doc_type": "10-K",
            "page_count": 90,
        },
        toc_nodes=[
            {
                "node_id": "msft23_item8",
                "title": "Item 8. Financial Statements",
                "level": 1,
                "start_page": 31,
                "end_page": 31,
                "summary": "Microsoft income statement.",
            },
        ],
        chunks=[
            {
                "chunk_id": "msft23_p31_table",
                "page": 31,
                "section": "Item 8 — Income Statements",
                "source_type": "table",
                "confidence": "EXTRACTED",
                "bbox": [72.0, 210.0, 540.0, 260.0],
                "unit_scale": "millions",
                "content": "Total net sales | $ 211,915 | Operating income | $ 88,523",
                "summary": "MSFT FY2023 revenue table",
            },
        ],
        tables=[],
    )

    return store


# ---------------------------------------------------------------------------
# Router tests
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("question", "expected"),
    [
        ("What was Apple's YoY total net sales growth in FY2023?", "QUANT"),
        ("Calculate the EBITDA margin and debt ratio for FY2023.", "QUANT"),
        ("What is the cash flow from capex on the balance sheet?", "QUANT"),
        ("Compare EPS change on the income statement.", "QUANT"),
        ("Explain the primary risk factors affecting supply chain.", "NARRATIVE"),
        ("Describe management discussion on legal proceedings and strategy.", "NARRATIVE"),
        ("What is the company's accounting policy for goodwill?", "NARRATIVE"),
        ("Compare FY2023 revenue growth and explain management's strategy.", "MIXED"),
        ("What happened with product launches in FY2023?", "MIXED"),
    ],
)
def test_classify_query(question: str, expected: str) -> None:
    assert classify_query(question) == expected


def test_preferred_source_types() -> None:
    assert preferred_source_types("QUANT") == ["table"]
    assert preferred_source_types("NARRATIVE") == ["text", "ocr"]
    assert preferred_source_types("MIXED") is None
    assert preferred_source_types("EXPLORATORY") is None


def test_extract_footnote_references() -> None:
    text = (
        "For maturities, See Note 14 and note 12 — Debt. "
        "Also refer to Item 1A for risk factors, item 8 for statements, and Note 14 again."
    )
    refs = extract_footnote_references(text)
    assert refs == ["Note 14", "Note 12", "Item 1A", "Item 8"]


def test_extract_footnote_references_handles_empty_and_punctuation() -> None:
    assert extract_footnote_references("") == []
    assert extract_footnote_references("See (Note 7), Item 7A.") == ["Note 7", "Item 7A"]


# ---------------------------------------------------------------------------
# RRF tests
# ---------------------------------------------------------------------------


def test_reciprocal_rank_fusion_formula_and_weights() -> None:
    list_a = ["c1", "c2", "c3"]
    list_b = ["c2", "c4", "c1"]

    fused = reciprocal_rank_fusion([list_a, list_b], k=60, weights=[1.0, 2.0])
    scores = dict(fused)

    assert scores["c1"] == pytest.approx(1.0 / 61 + 2.0 / 63)
    assert scores["c2"] == pytest.approx(1.0 / 62 + 2.0 / 61)
    assert scores["c3"] == pytest.approx(1.0 / 63)
    assert scores["c4"] == pytest.approx(2.0 / 62)
    # c2 appears rank 1 in the higher-weighted list_b, so it must lead c1.
    assert [cid for cid, _ in fused[:2]] == ["c2", "c1"]


def test_reciprocal_rank_fusion_deduplicates_within_single_list() -> None:
    fused = reciprocal_rank_fusion([["c1", "c1", "c2"]], k=60)
    scores = dict(fused)
    assert scores["c1"] == pytest.approx(1.0 / 61)
    assert scores["c2"] == pytest.approx(1.0 / 62)


def test_reciprocal_rank_fusion_validates_weights_length() -> None:
    with pytest.raises(ValueError, match="weights"):
        reciprocal_rank_fusion([["c1"], ["c2"]], weights=[1.0])


# ---------------------------------------------------------------------------
# LocalVectorIndex tests
# ---------------------------------------------------------------------------


def test_local_vector_index_cosine_search_filter_and_delete(tmp_path: Path) -> None:
    idx = LocalVectorIndex(tmp_path / "vectors.db")
    idx.upsert_embeddings(
        "doc_a",
        [
            ("c_rev", [1.0, 0.0, 0.0]),
            ("c_debt", [0.0, 1.0, 0.0]),
        ],
    )
    idx.upsert_embeddings(
        "doc_b",
        [
            ("c_other_rev", [0.99, 0.1, 0.0]),
        ],
    )

    hits = idx.search([1.0, 0.0, 0.0], limit=5)
    assert hits[0][0] == "c_rev"
    assert hits[0][1] == pytest.approx(1.0)
    assert hits[1][0] == "c_other_rev"

    # Strict allowed_chunk_ids filter
    filtered = idx.search([1.0, 0.0, 0.0], allowed_chunk_ids={"c_debt"}, limit=5)
    assert [cid for cid, _ in filtered] == ["c_debt"]
    assert idx.search([1.0, 0.0, 0.0], allowed_chunk_ids=set(), limit=5) == []

    # Delete removes only target document
    idx.delete_document("doc_b")
    remaining = idx.search([1.0, 0.0, 0.0], limit=10)
    assert {cid for cid, _ in remaining} == {"c_rev", "c_debt"}


def test_local_vector_index_handles_zero_vector(tmp_path: Path) -> None:
    idx = LocalVectorIndex(tmp_path / "vectors.db")
    idx.upsert_embeddings("doc_a", [("c_zero", [0.0, 0.0])])
    assert idx.search([0.0, 0.0]) == [("c_zero", 0.0)]


# ---------------------------------------------------------------------------
# TOC Navigator tests
# ---------------------------------------------------------------------------


def test_score_toc_nodes_route_aware() -> None:
    nodes = [
        {
            "node_id": "n1",
            "title": "Item 1A. Risk Factors",
            "start_page": 5,
            "end_page": 6,
            "summary": "Regulatory, legal, and supply chain risks.",
        },
        {
            "node_id": "n2",
            "title": "Item 8. Consolidated Statements of Operations",
            "start_page": 30,
            "end_page": 32,
            "summary": "Revenue, net income, and cash flows.",
        },
        {
            "node_id": "n3",
            "title": "Note 14 — Debt",
            "start_page": 45,
            "end_page": 46,
            "summary": "Long-term borrowings and maturities.",
        },
    ]

    quant_pages = score_toc_nodes("What was total revenue in FY2023?", nodes, "QUANT")
    assert quant_pages[:3] == [30, 31, 32]

    narrative_pages = score_toc_nodes("Describe the risk factors.", nodes, "NARRATIVE")
    assert narrative_pages[:2] == [5, 6]

    note_pages = score_toc_nodes("See Note 14 for debt maturities", nodes, "QUANT")
    assert note_pages[0] == 45


# ---------------------------------------------------------------------------
# HybridRetriever integration tests
# ---------------------------------------------------------------------------


def test_hybrid_retriever_enforces_multi_year_and_company_isolation(tmp_path: Path) -> None:
    store = _seed_multi_year_store(tmp_path / "audit.db")
    vec = LocalVectorIndex(tmp_path / "vec.db")
    vec.upsert_embeddings("aapl_2022_10k", [("aapl22_p31_table", [1.0, 0.0])])
    vec.upsert_embeddings("aapl_2023_10k", [("aapl23_p31_table", [0.8, 0.2])])
    vec.upsert_embeddings("msft_2023_10k", [("msft23_p31_table", [1.0, 0.0])])

    retriever = HybridRetriever(
        store=store,
        vector_index=vec,
        embed_fn=lambda _q: [1.0, 0.0],
    )

    result = retriever.retrieve(
        "What were total net sales?",
        company="Apple Inc.",
        fiscal_years=[2023],
        top_k=8,
    )

    assert result["route"] == "QUANT"
    assert result["chunks"], "Expected FY2023 Apple chunks"
    assert all(c["company"] == "Apple Inc." for c in result["chunks"])
    assert all(c["fiscal_year"] == 2023 for c in result["chunks"])
    assert all(c["doc_id"] == "aapl_2023_10k" for c in result["chunks"])


def test_hybrid_retriever_quant_ranks_table_above_text_and_chart_vlm(tmp_path: Path) -> None:
    store = _seed_multi_year_store(tmp_path / "audit.db")
    retriever = HybridRetriever(store=store)

    result = retriever.retrieve(
        "What was Apple's total net sales revenue in FY2023?",
        company="Apple Inc.",
        fiscal_years=[2023],
        top_k=5,
    )

    assert result["route"] == "QUANT"
    assert 31 in result["toc_pages"]

    ids = [c["chunk_id"] for c in result["chunks"]]
    assert ids[0] == "aapl23_p31_table"
    if "aapl23_p22_text" in ids:
        assert ids.index("aapl23_p31_table") < ids.index("aapl23_p22_text")
    if "aapl23_p23_chart" in ids:
        assert ids.index("aapl23_p31_table") < ids.index("aapl23_p23_chart")


def test_hybrid_retriever_vector_and_toc_boost_semantic_query(tmp_path: Path) -> None:
    """When query phrasing lacks exact chunk keywords, vector + TOC fusion lifts the right chunk."""
    store = _seed_multi_year_store(tmp_path / "audit.db")
    vec = LocalVectorIndex(tmp_path / "vec.db")
    # Semantic vectors: "long-term borrowings" maps near aapl23_p46_debt
    vec.upsert_embeddings(
        "aapl_2023_10k",
        [
            ("aapl23_p31_table", [0.0, 1.0, 0.0]),
            ("aapl23_p22_text", [0.0, 0.9, 0.1]),
            ("aapl23_p23_chart", [0.0, 0.8, 0.2]),
            ("aapl23_p46_debt", [1.0, 0.0, 0.0]),
            ("aapl23_p12_risk", [0.1, 0.0, 0.9]),
        ],
    )

    # Question has zero lexical overlap with aapl23_p46_debt content, summary, or section
    semantic_question = "When do the firm's bonds come due?"
    bm25_only = HybridRetriever(store=store).retrieve(
        semantic_question,
        company="Apple Inc.",
        fiscal_years=[2023],
        top_k=3,
    )
    hybrid = HybridRetriever(
        store=store,
        vector_index=vec,
        embed_fn=lambda _q: [1.0, 0.0, 0.0],
    ).retrieve(
        semantic_question,
        company="Apple Inc.",
        fiscal_years=[2023],
        top_k=3,
    )

    assert "aapl23_p46_debt" not in [c["chunk_id"] for c in bm25_only["chunks"]]
    assert hybrid["chunks"][0]["chunk_id"] == "aapl23_p46_debt"


def test_hybrid_retriever_invokes_rerank_fn_and_slices_top_k(tmp_path: Path) -> None:
    store = _seed_multi_year_store(tmp_path / "audit.db")
    captured: dict[str, Any] = {}

    def fake_rerank(question: str, candidates: list[dict[str, Any]]) -> list[dict[str, Any]]:
        captured["question"] = question
        captured["count"] = len(candidates)
        return list(reversed(candidates))

    retriever = HybridRetriever(store=store, rerank_fn=fake_rerank)
    result = retriever.retrieve(
        "What was total net sales?",
        company="Apple Inc.",
        fiscal_years=[2023],
        top_k=2,
    )

    assert captured["question"] == "What was total net sales?"
    assert captured["count"] <= 25
    assert len(result["chunks"]) == 2


def test_financial_synonym_expansion_retrieves_pepsico_ebitda_table(tmp_path: Path) -> None:
    """Regression test for financebench_id_04481: EBITDA query must recall Operating Profit / Net Revenue table."""
    store = AuditStore(tmp_path / "pepsico.db")
    store.upsert_document(
        doc={
            "doc_id": "pepsico_2022_10k",
            "filename": "PEPSICO_2022_10K.pdf",
            "company": "PepsiCo",
            "ticker": "PEP",
            "fiscal_year": 2022,
            "doc_type": "10-K",
            "page_count": 120,
        },
        toc_nodes=[
            {
                "node_id": "pep_item7",
                "title": "Item 7. Management's Discussion and Analysis",
                "level": 1,
                "start_page": 35,
                "end_page": 55,
                "summary": "Non-GAAP measures and business overview.",
            },
            {
                "node_id": "pep_inc",
                "title": "Consolidated Statement of Income",
                "level": 2,
                "start_page": 62,
                "end_page": 62,
                "summary": "Operating profit, net revenue, and net income.",
            },
        ],
        chunks=[
            {
                "chunk_id": "pep_p62_income_table",
                "page": 62,
                "section": "Item 8 — Consolidated Statement of Income",
                "source_type": "table",
                "confidence": "EXTRACTED",
                "bbox": [72.0, 120.0, 540.0, 420.0],
                "unit_scale": "millions",
                "content": (
                    "Net Revenue | $ 86,392 | $ 79,474\n"
                    "Cost of sales | 40,576 | 37,075\n"
                    "Operating Profit | 11,512 | 11,162"
                ),
                "summary": "Consolidated statement of income.",
            },
            {
                "chunk_id": "pep_p40_other",
                "page": 40,
                "section": "Item 7 — Overview",
                "source_type": "text",
                "confidence": "EXTRACTED",
                "bbox": [72.0, 100.0, 540.0, 200.0],
                "content": "Our beverage and snack segments expanded distribution in North America.",
                "summary": "Segment overview.",
            },
        ],
        tables=[],
    )

    retriever = HybridRetriever(store=store)
    result = retriever.retrieve(
        "What is PepsiCo's FY2022 unadjusted EBITDA margin?",
        company="PepsiCo",
        fiscal_years=[2022],
        top_k=5,
    )

    ids = [c["chunk_id"] for c in result["chunks"]]
    assert "pep_p62_income_table" in ids
    assert ids[0] == "pep_p62_income_table"
    assert 62 in result["toc_pages"]


def test_score_toc_nodes_expands_financial_synonyms() -> None:
    nodes = [
        {
            "node_id": "n_capex",
            "title": "Property, Plant and Equipment Additions",
            "start_page": 70,
            "end_page": 70,
            "summary": "Capital spending summary.",
        },
        {
            "node_id": "n_other",
            "title": "Corporate Governance",
            "start_page": 10,
            "end_page": 12,
            "summary": "Board committees and policies.",
        },
    ]

    pages = score_toc_nodes("What was FY2022 capex?", nodes, "QUANT")
    assert pages == [70]


# ---------------------------------------------------------------------------
# Route-Aware Rerank Score Fusion & Primary Statement Slot Guarantee tests
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("question", "expected"),
    [
        ("What is PepsiCo's FY2022 unadjusted EBITDA % margin?", ["income", "cashflow"]),
        ("What is 3M's FY2018 capital expenditure amount?", ["cashflow"]),
        ("What is year end FY2018 net PPNE for 3M on the balance sheet?", ["balance"]),
        ("What is Amazon's FY2017 days payable outstanding (DPO)?", ["income", "balance"]),
        ("What was FY2022 revenue and free cash flow?", ["income", "cashflow"]),
        ("What was FY2022 ROA?", ["income", "balance"]),
        ("Has PepsiCo reported any materially important ongoing legal battles?", []),
        ("What are the geographies PepsiCo primarily operates in?", []),
    ],
)
def test_detect_required_statements(question: str, expected: list[str]) -> None:
    assert _detect_required_statements(question) == expected


def test_find_primary_statement_chunks_excludes_toc_and_notes_and_handles_kerning() -> None:
    chunk_map: dict[str, dict[str, Any]] = {
        "toc_p2": {
            "chunk_id": "toc_p2",
            "doc_id": "doc1",
            "page": 2,
            "section": "Table of Contents",
            "source_type": "text",
            "content": (
                "Item 1. Business 4\nItem 1A. Risk Factors 10\nItem 7. MD&A 30\n"
                "Item 8. Consolidated Statements of Income 50 Consolidated Balance Sheets 52 "
                "Consolidated Statements of Cash Flows 54"
            ),
        },
        "note_p80": {
            "chunk_id": "note_p80",
            "doc_id": "doc1",
            "page": 80,
            "section": "Note 12 — Leases",
            "source_type": "text",
            "content": (
                "Note 12 Leases. Consolidated Balance Sheets reflect operating lease liabilities "
                "of $1,234 million and $1,100 million as of December 31, 2022 and 2021. " * 4
            ),
        },
        "bs_p58": {
            "chunk_id": "bs_p58",
            "doc_id": "doc1",
            "page": 58,
            "section": "Item 8. Financial Statements",
            "source_type": "text",
            "content": (
                "3M Company and Subsidiaries\nConsolidated Balance Shee t\nAt December 31\n"
                "Cash and cash equivalents 2,853 3,053\nAccounts receivable 5,020 4,911\n"
                "Total current assets 13,709 14,277\nProperty, plant and equipment - net 8,738 8,866\n"
                "Total assets 36,500 37,987\nTotal liabilities 26,652 26,365\n"
            )
            + ("1,234 5,678 9,012 " * 15),
        },
        "cf_prose_p46": {
            "chunk_id": "cf_prose_p46",
            "doc_id": "doc1",
            "page": 46,
            "section": "Item 7. MD&A",
            "source_type": "text",
            "content": (
                "Operating cash flows increased year over year. For additional details, please see "
                "our consolidated statement of cash flows included in Item 8 of this report. " * 8
            ),
        },
        "cf_p60": {
            "chunk_id": "cf_p60",
            "doc_id": "doc1",
            "page": 60,
            "section": "Item 8. Financial Statements",
            "source_type": "text",
            "content": (
                "3M Company and Subsidiaries\nConsolidated Statement of Cash Flow s\n"
                "Years ended December 31 (Millions) 2018 2017 2016\n"
                "Net income 5,363 4,869 5,058\nDepreciation and amortization 1,488 1,544 1,474\n"
                "Purchases of property, plant and equipment (1,577) (1,373) (1,420)\n"
            ),
        },
        "inc_stub_p62": {
            "chunk_id": "inc_stub_p62",
            "doc_id": "doc1",
            "page": 62,
            "section": "Item 8",
            "source_type": "text",
            "content": "Consolidated Statement of Income (in millions)",
        },
        "inc_table_p62": {
            "chunk_id": "inc_table_p62",
            "doc_id": "doc1",
            "page": 62,
            "section": "Item 8",
            "source_type": "table",
            "content": (
                "Consolidated Statement of Income\n2022 2021 2020\n"
                "| Net Revenue | $86,392 | $79,474 | $70,372 |\n"
                "| Cost of sales | 40,576 | 37,075 | 31,797 |\n"
                "| Operating Profit | 11,512 | 11,162 | 10,080 |\n"
                "| Net Income | 8,910 | 7,618 | 7,120 |\n"
            )
            + ("| Line | 1,000 | 900 | 800 |\n" * 8),
        },
    }

    pinned = _find_primary_statement_chunks(
        chunk_map,
        ["income", "balance", "cashflow"],
        ["doc1"],
    )
    assert pinned == ["inc_table_p62", "bs_p58", "cf_p60"]


def _seed_statements_store(tmp_path: Path) -> AuditStore:
    store = AuditStore(tmp_path / "statements.db")
    store.upsert_document(
        doc={
            "doc_id": "pep_2022_10k",
            "filename": "PEPSICO_2022_10K.pdf",
            "company": "PepsiCo",
            "ticker": "PEP",
            "fiscal_year": 2022,
            "doc_type": "10-K",
            "page_count": 120,
        },
        toc_nodes=[],
        chunks=[
            {
                "chunk_id": "pep_p62_income",
                "page": 62,
                "section": "Item 8 — Financial Statements",
                "source_type": "table",
                "confidence": "EXTRACTED",
                "bbox": [72.0, 100.0, 540.0, 420.0],
                "unit_scale": "millions",
                "content": (
                    "Consolidated Statement of Income\nPepsiCo, Inc. and Subsidiaries\n"
                    "2022 2021 2020\n| Net Revenue | $86,392 | $79,474 | $70,372 |\n"
                    "| Cost of sales | 40,576 | 37,075 | 31,797 |\n"
                    "| Operating Profit | 11,512 | 11,162 | 10,080 |\n"
                )
                + ("| Row | 1,234 | 5,678 | 9,012 |\n" * 8),
                "summary": "Income statement",
            },
            {
                "chunk_id": "pep_p64_cashflow",
                "page": 64,
                "section": "Item 8 — Financial Statements",
                "source_type": "table",
                "confidence": "EXTRACTED",
                "bbox": [72.0, 100.0, 540.0, 420.0],
                "unit_scale": "millions",
                "content": (
                    "Consolidated Statement of Cash Flows\nPepsiCo, Inc. and Subsidiaries\n"
                    "2022 2021 2020\n| Depreciation and amortization | $2,763 | $2,710 | $2,548 |\n"
                    "| Capital spending | (5,207) | (4,625) | (4,240) |\n"
                )
                + ("| Row | 1,111 | 2,222 | 3,333 |\n" * 8),
                "summary": "Cash flow statement",
            },
            {
                "chunk_id": "pep_p66_balance",
                "page": 66,
                "section": "Item 8 — Financial Statements",
                "source_type": "table",
                "confidence": "EXTRACTED",
                "bbox": [72.0, 100.0, 540.0, 420.0],
                "unit_scale": "millions",
                "content": (
                    "Consolidated Balance Sheet\nPepsiCo, Inc. and Subsidiaries\n"
                    "2022 2021\n| Accounts payable | $10,732 | $9,834 |\n"
                    "| Property, plant and equipment, net | 24,291 | 22,407 |\n"
                    "| Total Assets | 92,187 | 92,377 |\n"
                )
                + ("| Row | 4,444 | 5,555 |\n" * 8),
                "summary": "Balance sheet",
            },
            *[
                {
                    "chunk_id": f"pep_prose_{i}",
                    "page": 100 + i,
                    "section": "Item 7 — MD&A Prose",
                    "source_type": "text",
                    "confidence": "EXTRACTED",
                    "bbox": [72.0, 100.0, 540.0, 200.0],
                    "content": (
                        f"Discussion {i} mentioning EBITDA, D&A, operating income, capex, "
                        "days payable outstanding DPO, net PPNE, and balance sheet narrative."
                    ),
                    "summary": f"Prose footnote {i}",
                }
                for i in range(6)
            ],
            {
                "chunk_id": "pep_p26_legal",
                "page": 26,
                "section": "Item 3 — Legal Proceedings",
                "source_type": "text",
                "confidence": "EXTRACTED",
                "bbox": [72.0, 100.0, 540.0, 200.0],
                "content": "We are party to various litigation, claims, and legal proceedings.",
                "summary": "Legal proceedings",
            },
        ],
        tables=[],
    )
    return store


def test_primary_statement_slot_guarantee_for_ebitda_ppne_and_dpo(tmp_path: Path) -> None:
    store = _seed_statements_store(tmp_path)

    def hostile_rerank(_q: str, candidates: list[dict[str, Any]]) -> list[dict[str, Any]]:
        """Score prose footnotes way higher than financial statement tables."""
        out: list[dict[str, Any]] = []
        for c in candidates:
            entry = dict(c)
            entry["rerank_score"] = 0.99 if c["source_type"] == "text" else 0.05
            out.append(entry)
        return out

    retriever = HybridRetriever(store=store, rerank_fn=hostile_rerank)

    ebitda_res = retriever.retrieve(
        "What is PepsiCo's FY2022 unadjusted EBITDA less capex?",
        company="PepsiCo",
        fiscal_years=[2022],
        top_k=5,
    )
    ebitda_ids = [c["chunk_id"] for c in ebitda_res["chunks"]]
    assert len(ebitda_ids) == 5
    assert "pep_p62_income" in ebitda_ids[:4]
    assert "pep_p64_cashflow" in ebitda_ids[:4]

    ppne_res = retriever.retrieve(
        "What is PepsiCo's FY2022 net PPNE on the balance sheet?",
        company="PepsiCo",
        fiscal_years=[2022],
        top_k=5,
    )
    ppne_ids = [c["chunk_id"] for c in ppne_res["chunks"]]
    assert "pep_p66_balance" in ppne_ids[:4]

    dpo_res = retriever.retrieve(
        "What is PepsiCo's FY2022 days payable outstanding (DPO)?",
        company="PepsiCo",
        fiscal_years=[2022],
        top_k=5,
    )
    dpo_ids = [c["chunk_id"] for c in dpo_res["chunks"]]
    assert "pep_p62_income" in dpo_ids[:4]
    assert "pep_p66_balance" in dpo_ids[:4]

    # NARRATIVE queries must NOT pin financial statements.
    legal_res = retriever.retrieve(
        "Explain the company's legal proceedings and litigation risks.",
        company="PepsiCo",
        fiscal_years=[2022],
        top_k=3,
    )
    legal_ids = [c["chunk_id"] for c in legal_res["chunks"]]
    assert legal_res["route"] == "NARRATIVE"
    assert "pep_p62_income" not in legal_ids
    assert "pep_p64_cashflow" not in legal_ids
    assert "pep_p66_balance" not in legal_ids


def test_route_aware_rerank_score_fusion_weights_and_table_boost(tmp_path: Path) -> None:
    store = AuditStore(tmp_path / "fusion.db")
    store.upsert_document(
        doc={
            "doc_id": "acme_2023_10k",
            "filename": "ACME_2023_10K.pdf",
            "company": "Acme Corp",
            "ticker": "ACME",
            "fiscal_year": 2023,
            "doc_type": "10-K",
            "page_count": 50,
        },
        toc_nodes=[],
        chunks=[
            {
                "chunk_id": "c_table",
                "page": 30,
                "section": "Summary",
                "source_type": "table",
                "confidence": "EXTRACTED",
                "bbox": [0.0, 0.0, 100.0, 100.0],
                "content": "Total revenue 2023 1000 million alpha metric risk factors.",
                "summary": "table",
            },
            {
                "chunk_id": "c_text",
                "page": 12,
                "section": "MD&A",
                "source_type": "text",
                "confidence": "EXTRACTED",
                "bbox": [0.0, 0.0, 100.0, 100.0],
                "content": "Total revenue 2023 1000 million alpha metric risk factors.",
                "summary": "text",
            },
            {
                "chunk_id": "c_chart",
                "page": 14,
                "section": "Chart",
                "source_type": "chart_vlm",
                "confidence": "INFERRED",
                "bbox": [0.0, 0.0, 100.0, 100.0],
                "content": "Total revenue 2023 approx 1000 million alpha metric risk factors.",
                "summary": "chart",
            },
        ],
        tables=[],
    )

    def rerank_favor_text_and_chart(_q: str, candidates: list[dict[str, Any]]) -> list[dict[str, Any]]:
        scores = {"c_chart": 0.90, "c_text": 0.85, "c_table": 0.20}
        return [dict(c, rerank_score=scores[c["chunk_id"]]) for c in candidates]

    retriever = HybridRetriever(store=store, rerank_fn=rerank_favor_text_and_chart)

    # QUANT: rrf (0.60) + table boost (+0.10) must lift c_table above c_text and c_chart.
    quant_res = retriever.retrieve(
        "What was total revenue in FY2023?",
        company="Acme Corp",
        fiscal_years=[2023],
        top_k=3,
    )
    assert quant_res["route"] == "QUANT"
    assert quant_res["chunks"][0]["chunk_id"] == "c_table"
    assert "fused_score" in quant_res["chunks"][0]
    assert quant_res["chunks"][0]["fused_score"] > quant_res["chunks"][1]["fused_score"]
    # chart_vlm penalty (0.90 * 0.75 = 0.675 < 0.85) keeps c_text ahead of c_chart.
    q_ids = [c["chunk_id"] for c in quant_res["chunks"]]
    assert q_ids.index("c_text") < q_ids.index("c_chart")

    # NARRATIVE: rerank dominates (0.75 * rerank_norm + 0.25 * rrf_norm), keeping c_text above c_table.
    narr_res = retriever.retrieve(
        "Explain the primary risk factors affecting strategy.",
        company="Acme Corp",
        fiscal_years=[2023],
        top_k=3,
    )
    assert narr_res["route"] == "NARRATIVE"
    n_ids = [c["chunk_id"] for c in narr_res["chunks"]]
    assert n_ids.index("c_text") < n_ids.index("c_table")
    assert n_ids.index("c_text") < n_ids.index("c_chart")


# ---------------------------------------------------------------------------
# Cross-page continued list expansion tests
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("content", "expected"),
    [
        (
            "Our businesses operate in seven reportable divisions:\n"
            "1) Frito-Lay North America;\n"
            "2) Quaker Foods North America;\n"
            "3) PepsiCo Beverages North America;\n"
            "4) Latin America;\n"
            "5) Europe, which includes all of our businesses in Europe;\n"
            "2",
            True,
        ),
        (
            "Key geographic markets include (a) North America, (b) Europe,",
            True,
        ),
        (
            "Operating regions:\n- North America\n- Latin America",
            True,
        ),
        (
            "PepsiCo operates globally across beverage and convenient food markets.",
            False,
        ),
        (
            "Our divisions are: 1) North America; 2) Europe; 3) Asia Pacific.",
            False,
        ),
        (
            "See paragraph (a) for additional disclosures regarding our operations.",
            False,
        ),
        ("", False),
    ],
)
def test_looks_like_continued_list(content: str, expected: bool) -> None:
    assert _looks_like_continued_list(content) is expected


def _seed_pepsico_split_list_store(db_path: Path) -> AuditStore:
    store = AuditStore(db_path)
    store.upsert_document(
        doc={
            "doc_id": "pepsico_2022_10k",
            "filename": "PEPSICO_2022_10K.pdf",
            "company": "PepsiCo",
            "ticker": "PEP",
            "fiscal_year": 2022,
            "doc_type": "10-K",
            "page_count": 120,
        },
        toc_nodes=[
            {
                "node_id": "pep_item1",
                "title": "Item 1. Business",
                "level": 1,
                "start_page": 4,
                "end_page": 4,
                "summary": "Overview of PepsiCo operating divisions and geographies.",
            },
        ],
        chunks=[
            {
                "chunk_id": "pep22_p4_geog",
                "page": 4,
                "section": "Item 1 — Business",
                "source_type": "text",
                "confidence": "EXTRACTED",
                "bbox": [72.0, 120.0, 540.0, 680.0],
                "content": (
                    "PepsiCo primarily operates in geographies organized into seven divisions:\n"
                    "1) Frito-Lay North America;\n"
                    "2) Quaker Foods North America;\n"
                    "3) PepsiCo Beverages North America;\n"
                    "4) Latin America;\n"
                    "5) Europe, which includes all of our businesses in Europe;\n"
                    "2"
                ),
                "summary": "PepsiCo operating divisions and geographies (part 1)",
            },
            {
                "chunk_id": "pep22_p5_geog_cont",
                "page": 5,
                "section": "Item 1 — Business",
                "source_type": "text",
                "confidence": "EXTRACTED",
                "bbox": [72.0, 80.0, 540.0, 220.0],
                "content": (
                    "6) Africa, Middle East and South Asia;\n"
                    "7) Asia Pacific, Australia and New Zealand and China."
                ),
                "summary": "Continued division list",
            },
            {
                "chunk_id": "pep22_p62_income",
                "page": 62,
                "section": "Item 8 — Financial Statements",
                "source_type": "table",
                "confidence": "EXTRACTED",
                "bbox": [72.0, 100.0, 540.0, 420.0],
                "unit_scale": "millions",
                "content": (
                    "Consolidated Statement of Income\nPepsiCo, Inc. and Subsidiaries\n"
                    "2022 2021 2020\n"
                    "| Net Revenue | $86,392 | $79,474 | $70,372 |\n"
                    "| Operating Profit | 11,512 | 11,162 | 10,080 |\n"
                )
                + ("| Line | 1,234 | 5,678 | 9,012 |\n" * 8),
                "summary": "Consolidated Statement of Income",
            },
            *[
                {
                    "chunk_id": f"pep22_filler_{i}",
                    "page": 20 + i * 2,
                    "section": "Item 7 — MD&A",
                    "source_type": "text",
                    "confidence": "EXTRACTED",
                    "bbox": [72.0, 100.0, 540.0, 220.0],
                    "content": (
                        f"PepsiCo geographies and operations discussion {i} covering countries, "
                        f"regions, and segments where PepsiCo primarily operates."
                    ),
                    "summary": f"PepsiCo geographies commentary {i}",
                }
                for i in range(4)
            ],
        ],
        tables=[],
    )

    # Other fiscal year and company with page 5 text to verify strict isolation.
    store.upsert_document(
        doc={
            "doc_id": "pepsico_2021_10k",
            "filename": "PEPSICO_2021_10K.pdf",
            "company": "PepsiCo",
            "ticker": "PEP",
            "fiscal_year": 2021,
            "doc_type": "10-K",
            "page_count": 120,
        },
        toc_nodes=[],
        chunks=[
            {
                "chunk_id": "pep21_p5_other",
                "page": 5,
                "section": "Item 1 — Business",
                "source_type": "text",
                "confidence": "EXTRACTED",
                "bbox": [72.0, 80.0, 540.0, 220.0],
                "content": "6) Legacy FY2021 region listing.",
                "summary": "FY2021 page 5",
            },
        ],
        tables=[],
    )
    store.upsert_document(
        doc={
            "doc_id": "msft_2022_10k",
            "filename": "MSFT_2022_10K.pdf",
            "company": "Microsoft Corporation",
            "ticker": "MSFT",
            "fiscal_year": 2022,
            "doc_type": "10-K",
            "page_count": 90,
        },
        toc_nodes=[],
        chunks=[
            {
                "chunk_id": "msft22_p5_other",
                "page": 5,
                "section": "Item 1 — Business",
                "source_type": "text",
                "confidence": "EXTRACTED",
                "bbox": [72.0, 80.0, 540.0, 220.0],
                "content": "6) Microsoft cloud segment.",
                "summary": "MSFT page 5",
            },
        ],
        tables=[],
    )
    return store


def test_hybrid_retriever_pulls_continued_list_next_page(tmp_path: Path) -> None:
    store = _seed_pepsico_split_list_store(tmp_path / "pepsico_split.db")
    retriever = HybridRetriever(store=store)

    result = retriever.retrieve(
        "What geographies does PepsiCo primarily operate in?",
        company="PepsiCo",
        fiscal_years=[2022],
        top_k=5,
    )

    assert result["route"] == "NARRATIVE"
    ids = [c["chunk_id"] for c in result["chunks"]]
    assert len(ids) == 5
    assert "pep22_p4_geog" in ids
    assert "pep22_p5_geog_cont" in ids
    assert ids.index("pep22_p5_geog_cont") == ids.index("pep22_p4_geog") + 1
    assert all(c["doc_id"] == "pepsico_2022_10k" for c in result["chunks"])
    assert all(c["company"] == "PepsiCo" for c in result["chunks"])
    assert all(c["fiscal_year"] == 2022 for c in result["chunks"])


def test_hybrid_retriever_does_not_pull_next_page_for_normal_paragraph(tmp_path: Path) -> None:
    store = AuditStore(tmp_path / "normal_para.db")
    store.upsert_document(
        doc={
            "doc_id": "pepsico_2022_10k",
            "filename": "PEPSICO_2022_10K.pdf",
            "company": "PepsiCo",
            "ticker": "PEP",
            "fiscal_year": 2022,
            "doc_type": "10-K",
            "page_count": 80,
        },
        toc_nodes=[
            {
                "node_id": "pep_item1",
                "title": "Item 1. Business",
                "level": 1,
                "start_page": 4,
                "end_page": 4,
                "summary": "PepsiCo geographies overview.",
            },
        ],
        chunks=[
            {
                "chunk_id": "pep22_p4_prose",
                "page": 4,
                "section": "Item 1 — Business",
                "source_type": "text",
                "confidence": "EXTRACTED",
                "bbox": [72.0, 120.0, 540.0, 300.0],
                "content": (
                    "PepsiCo primarily operates in geographies across the Americas, Europe, "
                    "and Asia Pacific through a diversified portfolio of convenient foods."
                ),
                "summary": "PepsiCo geographies overview",
            },
            {
                "chunk_id": "pep22_p5_unrelated",
                "page": 5,
                "section": "Item 1 — Business",
                "source_type": "text",
                "confidence": "EXTRACTED",
                "bbox": [72.0, 80.0, 540.0, 220.0],
                "content": "Unrelated packaging sustainability goals and manufacturing facilities.",
                "summary": "Sustainability",
            },
            *[
                {
                    "chunk_id": f"pep22_filler_{i}",
                    "page": 20 + i * 2,
                    "section": "Item 7 — MD&A",
                    "source_type": "text",
                    "confidence": "EXTRACTED",
                    "bbox": [72.0, 100.0, 540.0, 220.0],
                    "content": (
                        f"PepsiCo geographies and operations discussion {i} covering countries, "
                        f"regions, and segments where PepsiCo primarily operates."
                    ),
                    "summary": f"PepsiCo geographies commentary {i}",
                }
                for i in range(4)
            ],
        ],
        tables=[],
    )

    result = HybridRetriever(store=store).retrieve(
        "What geographies does PepsiCo primarily operate in?",
        company="PepsiCo",
        fiscal_years=[2022],
        top_k=5,
    )

    ids = [c["chunk_id"] for c in result["chunks"]]
    assert len(ids) == 5
    assert "pep22_p4_prose" in ids
    assert "pep22_p5_unrelated" not in ids


def test_hybrid_retriever_mixed_continuation_preserves_primary_statement_table(
    tmp_path: Path,
) -> None:
    store = _seed_pepsico_split_list_store(tmp_path / "pepsico_mixed.db")
    retriever = HybridRetriever(store=store)

    result = retriever.retrieve(
        "Compare PepsiCo's revenue and explain what geographies it operates in.",
        company="PepsiCo",
        fiscal_years=[2022],
        top_k=3,
    )

    assert result["route"] == "MIXED"
    ids = [c["chunk_id"] for c in result["chunks"]]
    assert len(ids) == 3
    assert "pep22_p62_income" in ids
    assert "pep22_p4_geog" in ids
    assert "pep22_p5_geog_cont" in ids
    assert ids.index("pep22_p5_geog_cont") == ids.index("pep22_p4_geog") + 1


# ---------------------------------------------------------------------------
# Borderless financial statement sibling expansion tests
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("question", "expected"),
    [
        ("What does the statement of financial position show for cash?", ["balance"]),
        ("Compare the statements of financial position for 2022 and 2023.", ["balance"]),
        ("What is the company's quick ratio?", ["balance"]),
        ("How strong is the company's liquidity position?", ["balance"]),
        ("What is the FY2023 inventory turnover?", ["income", "balance"]),
        ("What was FY2023 operating cash flow?", ["cashflow"]),
    ],
)
def test_detect_required_statements_additional_terms(question: str, expected: list[str]) -> None:
    assert _detect_required_statements(question) == expected


def test_find_primary_statement_chunks_expands_borderless_text_siblings() -> None:
    chunk_map: dict[str, dict[str, Any]] = {
        "p59_txt_1": {
            "chunk_id": "p59_txt_1",
            "doc_id": "adbe_2023_10k",
            "page": 59,
            "section": "Item 8 — Consolidated Balance Sheets",
            "source_type": "text",
            "content": (
                "ADOBE INC.\nCONSOLIDATED BALANCE SHEETS\n"
                "(In millions, except par value)\nDecember 1, 2023  December 2, 2022"
            ),
        },
        "p59_txt_2": {
            "chunk_id": "p59_txt_2",
            "doc_id": "adbe_2023_10k",
            "page": 59,
            "section": "Item 8 — Consolidated Balance Sheets",
            "source_type": "text",
            "content": (
                "ASSETS\nCurrent assets:\nCash and cash equivalents . . . $ 7,141  $ 4,236\n"
                "Short-term investments . . . 701  1,860\nTrade receivables, net . . . 2,224  2,065\n"
                "Total current assets . . . 10,899  8,996\nTotal assets . . . 29,779  27,165"
            ),
        },
        "p59_txt_3": {
            "chunk_id": "p59_txt_3",
            "doc_id": "adbe_2023_10k",
            "page": 59,
            "section": "Item 8 — Consolidated Balance Sheets",
            "source_type": "text",
            "content": (
                "LIABILITIES AND STOCKHOLDERS' EQUITY\nCurrent liabilities:\n"
                "Trade payables . . . $ 312  $ 379\nAccrued expenses . . . 2,313  1,790\n"
                "Deferred revenue . . . 5,863  5,297\nTotal current liabilities . . . 8,488  8,128"
            ),
        },
        "p59_txt_4": {
            "chunk_id": "p59_txt_4",
            "doc_id": "adbe_2023_10k",
            "page": 59,
            "section": "Item 8 — Consolidated Balance Sheets",
            "source_type": "text",
            "content": "See accompanying notes to consolidated financial statements.",
        },
    }

    pinned = _find_primary_statement_chunks(chunk_map, ["balance"], ["adbe_2023_10k"])
    assert pinned == ["p59_txt_1", "p59_txt_2", "p59_txt_3"]


def test_find_primary_statement_chunks_caps_borderless_siblings_at_six_and_keeps_tables_single() -> None:
    chunk_map: dict[str, dict[str, Any]] = {
        # Income statement is a regular table with a stray text stub on same page -> only table pinned.
        "inc_p57_tbl": {
            "chunk_id": "inc_p57_tbl",
            "doc_id": "doc1",
            "page": 57,
            "section": "Item 8",
            "source_type": "table",
            "content": (
                "Consolidated Statements of Income\n"
                "| Total revenue | 19,409 | 17,606 |\n| Cost of revenue | 2,354 | 2,165 |\n"
                "| Operating income | 6,650 | 6,098 |\n| Net income | 5,428 | 4,756 |\n"
            )
            + ("| Line | 1,000 | 900 |\n" * 16),
        },
        "inc_p57_stub": {
            "chunk_id": "inc_p57_stub",
            "doc_id": "doc1",
            "page": 57,
            "section": "Item 8",
            "source_type": "text",
            "content": "See accompanying notes to consolidated statements of income with figures 2023 2022 2021.",
        },
        # Borderless balance sheet (3 substantive text chunks).
        "bs_p59_txt_1": {
            "chunk_id": "bs_p59_txt_1",
            "doc_id": "doc1",
            "page": 59,
            "section": "Item 8",
            "source_type": "text",
            "content": "Consolidated Balance Sheets\nDecember 1, 2023  December 2, 2022",
        },
        "bs_p59_txt_2": {
            "chunk_id": "bs_p59_txt_2",
            "doc_id": "doc1",
            "page": 59,
            "section": "Item 8",
            "source_type": "text",
            "content": "Cash 7,141  4,236\nTotal current assets 10,899  8,996\nTotal assets 29,779  27,165",
        },
        "bs_p59_txt_3": {
            "chunk_id": "bs_p59_txt_3",
            "doc_id": "doc1",
            "page": 59,
            "section": "Item 8",
            "source_type": "text",
            "content": "Trade payables 312  379\nTotal current liabilities 8,488  8,128\nTotal equity 16,518  14,051",
        },
        # Borderless cash flow statement (3 substantive text chunks).
        "cf_p63_txt_1": {
            "chunk_id": "cf_p63_txt_1",
            "doc_id": "doc1",
            "page": 63,
            "section": "Item 8",
            "source_type": "text",
            "content": "Consolidated Statements of Cash Flows\nYears ended December 1, 2023  2022  2021",
        },
        "cf_p63_txt_2": {
            "chunk_id": "cf_p63_txt_2",
            "doc_id": "doc1",
            "page": 63,
            "section": "Item 8",
            "source_type": "text",
            "content": "Net income 5,428  4,756  4,822\nDepreciation and amortization 872  856  788",
        },
        "cf_p63_txt_3": {
            "chunk_id": "cf_p63_txt_3",
            "doc_id": "doc1",
            "page": 63,
            "section": "Item 8",
            "source_type": "text",
            "content": "Net cash provided by operating activities 7,302  7,838  7,230\nPurchases of PP&E (360) (442) (348)",
        },
    }

    pinned = _find_primary_statement_chunks(chunk_map, ["income", "balance", "cashflow"], ["doc1"])
    assert len(pinned) == 6
    assert "inc_p57_tbl" in pinned
    assert "inc_p57_stub" not in pinned
    assert "bs_p59_txt_1" in pinned or "bs_p59_txt_2" in pinned or "bs_p59_txt_3" in pinned
    assert "cf_p63_txt_1" in pinned or "cf_p63_txt_2" in pinned or "cf_p63_txt_3" in pinned


def test_hybrid_retriever_pins_borderless_balance_sheet_siblings_into_top_k(tmp_path: Path) -> None:
    store = AuditStore(tmp_path / "borderless_bs.db")
    store.upsert_document(
        doc={
            "doc_id": "adbe_2023_10k",
            "filename": "ADBE_2023_10K.pdf",
            "company": "Adobe Inc.",
            "ticker": "ADBE",
            "fiscal_year": 2023,
            "doc_type": "10-K",
            "page_count": 120,
        },
        toc_nodes=[],
        chunks=[
            {
                "chunk_id": "p59_txt_1",
                "page": 59,
                "section": "Item 8 — Financial Statements",
                "source_type": "text",
                "confidence": "EXTRACTED",
                "bbox": [72.0, 80.0, 540.0, 140.0],
                "content": (
                    "ADOBE INC.\nCONSOLIDATED STATEMENTS OF FINANCIAL POSITION\n"
                    "(In millions, except par value) December 1, 2023 December 2, 2022"
                ),
                "summary": "Balance sheet header",
            },
            {
                "chunk_id": "p59_txt_2",
                "page": 59,
                "section": "Item 8 — Financial Statements",
                "source_type": "text",
                "confidence": "EXTRACTED",
                "bbox": [72.0, 150.0, 540.0, 360.0],
                "content": (
                    "ASSETS\nCurrent assets:\nCash and cash equivalents . . . $ 7,141 $ 4,236\n"
                    "Short-term investments . . . 701 1,860\nTrade receivables, net . . . 2,224 2,065\n"
                    "Total current assets . . . 10,899 8,996\nTotal assets . . . 29,779 27,165"
                ),
                "summary": "Assets section",
            },
            {
                "chunk_id": "p59_txt_3",
                "page": 59,
                "section": "Item 8 — Financial Statements",
                "source_type": "text",
                "confidence": "EXTRACTED",
                "bbox": [72.0, 370.0, 540.0, 560.0],
                "content": (
                    "LIABILITIES AND STOCKHOLDERS' EQUITY\nCurrent liabilities:\n"
                    "Trade payables . . . $ 312 $ 379\nAccrued expenses . . . 2,313 1,790\n"
                    "Total current liabilities . . . 8,488 8,128"
                ),
                "summary": "Liabilities section",
            },
            *[
                {
                    "chunk_id": f"filler_{i}",
                    "page": 10 + i,
                    "section": "Item 7 — MD&A",
                    "source_type": "text",
                    "confidence": "EXTRACTED",
                    "bbox": [72.0, 100.0, 540.0, 220.0],
                    "content": (
                        f"Discussion {i} of the statement of financial position, quick ratio, "
                        f"liquidity position, and cash equivalents."
                    ),
                    "summary": f"MD&A filler {i}",
                }
                for i in range(6)
            ],
        ],
        tables=[],
    )

    def hostile_rerank(_q: str, candidates: list[dict[str, Any]]) -> list[dict[str, Any]]:
        return [
            dict(c, rerank_score=0.99 if str(c["chunk_id"]).startswith("filler_") else 0.01)
            for c in candidates
        ]

    retriever = HybridRetriever(store=store, rerank_fn=hostile_rerank)
    result = retriever.retrieve(
        "Based on the statement of financial position, what is Adobe's quick ratio?",
        company="Adobe Inc.",
        fiscal_years=[2023],
        top_k=6,
    )

    ids = [c["chunk_id"] for c in result["chunks"]]
    assert "p59_txt_1" in ids
    assert "p59_txt_2" in ids
    assert "p59_txt_3" in ids


# ---------------------------------------------------------------------------
# Mid-sentence cross-page paragraph continuation tests
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("trigger", "next_first", "expected"),
    [
        (
            "In connection with these legal matters, management believes that",
            "based upon current information, the ultimate resolution will not have a material effect.",
            True,
        ),
        (
            "Management evaluates loss contingencies regularly.",
            "based upon current information, outcomes remain uncertain.",
            True,
        ),
        (
            "Total revenue grew 10% year over year.",
            "Note 22 – Segment Information",
            False,
        ),
        (
            "",
            "based upon current information.",
            False,
        ),
        (
            "Management believes that",
            "",
            False,
        ),
        (
            "Amounts due under the facility are",
            "2024: $100 million; 2025: $200 million.",
            False,
        ),
    ],
)
def test_looks_like_mid_sentence_wrap(trigger: str, next_first: str, expected: bool) -> None:
    from auditproof.retrieval.hybrid import _looks_like_mid_sentence_wrap

    assert _looks_like_mid_sentence_wrap(trigger, next_first) is expected


def _seed_mid_sentence_wrap_store(
    db_path: Path,
    *,
    p112_content: str,
    p113_first_content: str,
    p113_second_content: str,
) -> AuditStore:
    store = AuditStore(db_path)
    store.upsert_document(
        doc={
            "doc_id": "adbe_2023_10k",
            "filename": "ADBE_2023_10K.pdf",
            "company": "Adobe Inc.",
            "ticker": "ADBE",
            "fiscal_year": 2023,
            "doc_type": "10-K",
            "page_count": 130,
        },
        toc_nodes=[
            {
                "node_id": "note21_legal",
                "title": "Note 21 — Commitments and Contingencies",
                "level": 2,
                "start_page": 112,
                "end_page": 112,
                "summary": "Legal actions, litigation contingencies, and indemnification.",
            },
        ],
        chunks=[
            {
                "chunk_id": "p112_txt_3",
                "page": 112,
                "section": "Note 21 — Commitments and Contingencies",
                "source_type": "text",
                "confidence": "EXTRACTED",
                "bbox": [72.0, 500.0, 540.0, 720.0],
                "content": p112_content,
                "summary": "Legal actions disclosure part 1",
            },
            {
                "chunk_id": "p113_txt_1",
                "page": 113,
                "section": "Note 21 — Commitments and Contingencies",
                "source_type": "text",
                "confidence": "EXTRACTED",
                "bbox": [72.0, 80.0, 540.0, 220.0],
                "content": p113_first_content,
                "summary": "Page 113 first paragraph",
            },
            {
                "chunk_id": "p113_txt_2",
                "page": 113,
                "section": "Note 21 — Commitments and Contingencies",
                "source_type": "text",
                "confidence": "EXTRACTED",
                "bbox": [72.0, 230.0, 540.0, 380.0],
                "content": p113_second_content,
                "summary": "Page 113 second paragraph",
            },
            *[
                {
                    "chunk_id": f"filler_{i}",
                    "page": 20 + i,
                    "section": "Item 1A — Risk Factors",
                    "source_type": "text",
                    "confidence": "EXTRACTED",
                    "bbox": [72.0, 100.0, 540.0, 220.0],
                    "content": (
                        f"Risk factor {i} mentioning legal proceedings, lawsuits, "
                        f"litigation contingencies, and claims."
                    ),
                    "summary": f"Risk filler {i}",
                }
                for i in range(5)
            ],
        ],
        tables=[],
    )
    return store


def test_hybrid_retriever_pulls_mid_sentence_wrap_and_second_short_chunk(tmp_path: Path) -> None:
    store = _seed_mid_sentence_wrap_store(
        tmp_path / "wrap.db",
        p112_content=(
            "Legal Actions. We are subject to various legal proceedings, lawsuits, and claims "
            "arising in the ordinary course of business. We believe that"
        ),
        p113_first_content=(
            "based upon current information, the eventual outcome of these matters will not "
            "have a material adverse effect on our consolidated financial position."
        ),
        p113_second_content=(
            "We cannot predict the outcome of pending antitrust inquiries with certainty, "
            "and legal expenses may fluctuate from period to period."
        ),
    )

    result = HybridRetriever(store=store).retrieve(
        "Describe ongoing legal proceedings and litigation contingencies.",
        company="Adobe Inc.",
        fiscal_years=[2023],
        top_k=5,
    )

    assert result["route"] == "NARRATIVE"
    ids = [c["chunk_id"] for c in result["chunks"]]
    assert len(ids) == 5
    trigger_idx = ids.index("p112_txt_3")
    assert ids[trigger_idx + 1] == "p113_txt_1"
    assert ids[trigger_idx + 2] == "p113_txt_2"


def test_hybrid_retriever_does_not_pull_non_wrapped_uppercase_next_page(tmp_path: Path) -> None:
    store = _seed_mid_sentence_wrap_store(
        tmp_path / "no_wrap.db",
        p112_content=(
            "Legal Actions. We are subject to various legal proceedings, lawsuits, and claims "
            "arising in the ordinary course of business."
        ),
        p113_first_content="Note 22 – Segment Information. We report three operating segments.",
        p113_second_content="Digital Media includes Creative Cloud and Document Cloud.",
    )

    result = HybridRetriever(store=store).retrieve(
        "Describe ongoing legal proceedings and litigation contingencies.",
        company="Adobe Inc.",
        fiscal_years=[2023],
        top_k=5,
    )

    assert result["route"] == "NARRATIVE"
    ids = [c["chunk_id"] for c in result["chunks"]]
    assert len(ids) == 5
    assert "p112_txt_3" in ids
    assert "p113_txt_1" not in ids
    assert "p113_txt_2" not in ids


def test_hybrid_retriever_mid_sentence_wrap_pulls_only_one_when_first_chunk_is_long(
    tmp_path: Path,
) -> None:
    store = _seed_mid_sentence_wrap_store(
        tmp_path / "wrap_long.db",
        p112_content=(
            "Legal Actions. We are subject to various legal proceedings, lawsuits, and claims. "
            "Management believes that"
        ),
        p113_first_content=(
            "based upon current information, the ultimate resolution of pending matters "
            + ("continues to be evaluated by outside counsel. " * 25)
        ),
        p113_second_content="Unrelated subsequent section discussing foreign currency hedges.",
    )

    result = HybridRetriever(store=store).retrieve(
        "Describe ongoing legal proceedings and litigation contingencies.",
        company="Adobe Inc.",
        fiscal_years=[2023],
        top_k=5,
    )

    ids = [c["chunk_id"] for c in result["chunks"]]
    trigger_idx = ids.index("p112_txt_3")
    assert ids[trigger_idx + 1] == "p113_txt_1"
    assert "p113_txt_2" not in ids


# ---------------------------------------------------------------------------
# Header-only table trap, 2-page split statements, and NARRATIVE pinning tests
# ---------------------------------------------------------------------------


def test_find_primary_statement_chunks_header_only_table_loses_to_rich_text() -> None:
    header_only_table = (
        "Consolidated Balance Sheet\n"
        "| (In millions) | Dec 31, 2023 | Dec 31, 2022 |\n"
        "| --- | --- | --- |\n"
        "| Assets |  |  |\n"
        "| Current assets |  |  |\n"
        "Total lines header box only without substantive financial rows yet extracted."
    )
    assert len(header_only_table) < 300
    assert sum(ch.isdigit() for ch in header_only_table) < 20

    rich_text_rows = (
        "Consolidated Balance Sheet\n"
        "December 31, 2023 and 2022 (in millions)\n"
        "ASSETS\n"
        "Cash and cash equivalents 12,345 10,234\n"
        "Marketable securities 5,678 4,321\n"
        "Accounts receivable, net 8,901 7,890\n"
        "Inventories 3,456 3,123\n"
        "Total current assets 30,380 25,568\n"
        "Property, plant and equipment, net 18,450 17,220\n"
        "Goodwill 22,100 21,950\n"
        "Total assets 70,930 64,738\n"
        + ("Additional balance sheet line row 1,234 1,111\n" * 26)
    )
    assert len(rich_text_rows) >= 1500

    chunk_map: dict[str, dict[str, Any]] = {
        "bs_p81_hdr_tbl": {
            "chunk_id": "bs_p81_hdr_tbl",
            "doc_id": "doc1",
            "page": 81,
            "section": "Item 8 — Consolidated Balance Sheet",
            "source_type": "table",
            "content": header_only_table,
        },
        "bs_p81_rich_txt": {
            "chunk_id": "bs_p81_rich_txt",
            "doc_id": "doc1",
            "page": 81,
            "section": "Item 8 — Consolidated Balance Sheet",
            "source_type": "text",
            "content": rich_text_rows,
        },
    }

    pinned = _find_primary_statement_chunks(chunk_map, ["balance"], ["doc1"])
    assert pinned[0] == "bs_p81_rich_txt"


def test_find_primary_statement_chunks_small_table_expands_same_page_text_sibling() -> None:
    small_table = (
        "Consolidated Balance Sheet\n"
        "| Cash and cash equivalents | 12,345 | 10,234 |\n"
        "| Short-term investments | 5,678 | 4,321 |\n"
        "| Accounts receivable | 8,901 | 7,890 |\n"
        "| Inventories | 3,456 | 3,123 |\n"
        "| Total current assets | 30,380 | 25,568 |\n"
        "| Property and equipment | 18,450 | 17,220 |\n"
        "| Total assets | 48,830 | 42,788 |\n"
    )
    assert 300 <= len(small_table) < 500
    assert sum(ch.isdigit() for ch in small_table) >= 20

    sibling_text = (
        "LIABILITIES AND STOCKHOLDERS' EQUITY\n"
        "Accounts payable 4,100 3,900\n"
        "Total current liabilities 14,200 13,500\n"
        "Total stockholders' equity 25,100 22,000\n"
    )

    chunk_map: dict[str, dict[str, Any]] = {
        "bs_p81_tbl_1": {
            "chunk_id": "bs_p81_tbl_1",
            "doc_id": "doc1",
            "page": 81,
            "section": "Item 8",
            "source_type": "table",
            "content": small_table,
        },
        "bs_p81_txt_2": {
            "chunk_id": "bs_p81_txt_2",
            "doc_id": "doc1",
            "page": 81,
            "section": "Item 8",
            "source_type": "text",
            "content": sibling_text,
        },
    }

    pinned = _find_primary_statement_chunks(chunk_map, ["balance"], ["doc1"])
    assert "bs_p81_tbl_1" in pinned
    assert "bs_p81_txt_2" in pinned


def test_find_primary_statement_chunks_pins_two_page_split_balance_sheet_both_directions() -> None:
    assets_page = (
        "Consolidated Balance Sheets\nASSETS\n"
        "Cash and cash equivalents 12,345 10,234\n"
        "Marketable securities 5,678 4,321\n"
        "Accounts receivable 8,901 7,890\n"
        "Inventories 3,456 3,123\n"
        "Total current assets 30,380 25,568\n"
        "Total assets 70,930 64,738\n"
        + ("Asset line row 1,234 5,678\n" * 12)
    )
    liabilities_page = (
        "Consolidated Balance Sheets\nLIABILITIES AND STOCKHOLDERS' EQUITY\n"
        "Accounts payable 4,100 3,900\n"
        "Accrued liabilities 6,200 5,800\n"
        "Short-term debt 1,500 1,200\n"
        "Total current liabilities 11,800 10,900\n"
        "Long-term debt 22,000 20,000\n"
        "Total stockholders' equity 37,130 33,838\n"
        + ("Liability line row 2,345 6,789\n" * 12)
    )

    # Case 1: Assets page (p.81) wins primary -> p.82 included
    chunk_map_fwd: dict[str, dict[str, Any]] = {
        "bs_p81": {
            "chunk_id": "bs_p81",
            "doc_id": "doc1",
            "page": 81,
            "section": "Item 8 — Consolidated Balance Sheets",
            "source_type": "table",
            "content": assets_page + ("| Extra | 9,999 | 8,888 |\n" * 12),
        },
        "bs_p82": {
            "chunk_id": "bs_p82",
            "doc_id": "doc1",
            "page": 82,
            "section": "Item 8 — Consolidated Balance Sheets",
            "source_type": "table",
            "content": liabilities_page + " (continued)",
        },
        "bs_p82_other_doc": {
            "chunk_id": "bs_p82_other_doc",
            "doc_id": "doc2",
            "page": 82,
            "section": "Item 8 — Consolidated Balance Sheets",
            "source_type": "table",
            "content": liabilities_page,
        },
    }
    pinned_fwd = _find_primary_statement_chunks(chunk_map_fwd, ["balance"], ["doc1"])
    assert pinned_fwd == ["bs_p81", "bs_p82"]

    # Case 2: Liabilities page (p.82) wins primary -> p.81 included before it
    chunk_map_rev: dict[str, dict[str, Any]] = {
        "bs_p81": {
            "chunk_id": "bs_p81",
            "doc_id": "doc1",
            "page": 81,
            "section": "Item 8 — Consolidated Balance Sheets",
            "source_type": "table",
            "content": assets_page,
        },
        "bs_p82": {
            "chunk_id": "bs_p82",
            "doc_id": "doc1",
            "page": 82,
            "section": "Item 8 — Consolidated Balance Sheets",
            "source_type": "table",
            "content": liabilities_page + ("| Extra | 9,999 | 8,888 |\n" * 12),
        },
    }
    pinned_rev = _find_primary_statement_chunks(chunk_map_rev, ["balance"], ["doc1"])
    assert pinned_rev == ["bs_p81", "bs_p82"]


def test_find_primary_statement_chunks_pins_two_page_split_cashflow() -> None:
    cf_p1 = (
        "Consolidated Statements of Cash Flows\nOperating Activities\n"
        "Net income 5,363 4,869 5,058\nDepreciation 1,488 1,544 1,474\n"
        + ("| Op line | 1,234 | 2,345 | 3,456 |\n" * 14)
    )
    cf_p2 = (
        "Consolidated Statements of Cash Flows (continued)\nInvesting & Financing\n"
        "Capital expenditures (1,577) (1,373) (1,420)\nDividends paid (3,200) (3,000) (2,800)\n"
        + ("| Inv line | 1,111 | 2,222 | 3,333 |\n" * 10)
    )
    chunk_map: dict[str, dict[str, Any]] = {
        "cf_p83": {
            "chunk_id": "cf_p83",
            "doc_id": "doc1",
            "page": 83,
            "section": "Item 8",
            "source_type": "table",
            "content": cf_p1,
        },
        "cf_p84": {
            "chunk_id": "cf_p84",
            "doc_id": "doc1",
            "page": 84,
            "section": "Item 8",
            "source_type": "table",
            "content": cf_p2,
        },
    }
    pinned = _find_primary_statement_chunks(chunk_map, ["cashflow"], ["doc1"])
    assert pinned == ["cf_p83", "cf_p84"]


@pytest.mark.parametrize(
    ("question", "expected"),
    [
        ("Are the company's gross margins expanding?", ["income"]),
        ("Are operating margins improving year over year?", ["income"]),
        ("Does the company have high growth financials?", ["income"]),
        ("Do the company's financials demonstrate high growth?", ["income"]),
        ("In which period sales grew fastest?", ["income"]),
        ("What was net interest income?", ["income"]),
        ("Is the company's working capital positive?", ["balance"]),
        ("Does the company maintain a healthy quick ratio?", ["balance"]),
        ("Is the current ratio above 1.5?", ["balance"]),
        ("Is the business capital-intensive?", ["income", "balance"]),
        ("Is this a capital intensive company?", ["income", "balance"]),
        ("How large is the company's asset base?", ["balance"]),
        ("What are total fixed assets?", ["balance"]),
        ("What risks affect future growth?", []),
        ("What geographies does PepsiCo operate in?", []),
    ],
)
def test_detect_required_statements_narrative_and_analytical_terms(
    question: str,
    expected: list[str],
) -> None:
    assert _detect_required_statements(question) == expected


def test_hybrid_retriever_narrative_pins_split_balance_sheet_and_respects_half_topk_cap(
    tmp_path: Path,
) -> None:
    store = AuditStore(tmp_path / "split_bs_narr.db")
    assets_tbl = (
        "Consolidated Balance Sheets\nASSETS\n"
        "| Cash and cash equivalents | 12,345 | 10,234 |\n"
        "| Accounts receivable | 8,901 | 7,890 |\n"
        "| Total current assets | 21,246 | 18,124 |\n"
        + ("| Asset row | 1,234 | 5,678 |\n" * 16)
    )
    liab_tbl = (
        "Consolidated Balance Sheets (continued)\nLIABILITIES\n"
        "| Accounts payable | 4,100 | 3,900 |\n"
        "| Total current liabilities | 11,800 | 10,900 |\n"
        + ("| Liab row | 2,345 | 6,789 |\n" * 16)
    )
    inc_tbl = (
        "Consolidated Statements of Income\n"
        "| Net revenue | 50,000 | 45,000 |\n"
        "| Net income | 8,000 | 7,000 |\n"
        + ("| Inc row | 1,000 | 900 |\n" * 16)
    )
    store.upsert_document(
        doc={
            "doc_id": "corp_2023_10k",
            "filename": "CORP_2023_10K.pdf",
            "company": "Corp Inc.",
            "ticker": "CORP",
            "fiscal_year": 2023,
            "doc_type": "10-K",
            "page_count": 120,
        },
        toc_nodes=[],
        chunks=[
            {
                "chunk_id": "inc_p80",
                "page": 80,
                "section": "Item 8 — Income Statement",
                "source_type": "table",
                "confidence": "EXTRACTED",
                "bbox": [0.0, 0.0, 500.0, 400.0],
                "unit_scale": "millions",
                "content": inc_tbl,
                "summary": "Income statement",
            },
            {
                "chunk_id": "bs_p81",
                "page": 81,
                "section": "Item 8 — Consolidated Balance Sheets",
                "source_type": "table",
                "confidence": "EXTRACTED",
                "bbox": [0.0, 0.0, 500.0, 400.0],
                "unit_scale": "millions",
                "content": assets_tbl,
                "summary": "Balance sheet assets",
            },
            {
                "chunk_id": "bs_p82",
                "page": 82,
                "section": "Item 8 — Consolidated Balance Sheets",
                "source_type": "table",
                "confidence": "EXTRACTED",
                "bbox": [0.0, 0.0, 500.0, 400.0],
                "unit_scale": "millions",
                "content": liab_tbl,
                "summary": "Balance sheet liabilities",
            },
            *[
                {
                    "chunk_id": f"mdna_{i}",
                    "page": 30 + i,
                    "section": "Item 7 — MD&A",
                    "source_type": "text",
                    "confidence": "EXTRACTED",
                    "bbox": [0.0, 0.0, 500.0, 200.0],
                    "content": (
                        f"MD&A commentary {i} explaining working capital, quick ratio, "
                        "capital-intensive operations, gross margins, and future growth risks."
                    ),
                    "summary": f"MD&A {i}",
                }
                for i in range(6)
            ],
        ],
        tables=[],
    )

    def hostile_rerank(_q: str, candidates: list[dict[str, Any]]) -> list[dict[str, Any]]:
        return [
            dict(c, rerank_score=0.99 if str(c["chunk_id"]).startswith("mdna_") else 0.01)
            for c in candidates
        ]

    retriever = HybridRetriever(store=store, rerank_fn=hostile_rerank)

    # NARRATIVE working capital question pins BOTH split balance sheet pages.
    wc_res = retriever.retrieve(
        "Explain whether the company has strong working capital?",
        company="Corp Inc.",
        fiscal_years=[2023],
        top_k=6,
    )
    assert wc_res["route"] == "NARRATIVE"
    wc_ids = [c["chunk_id"] for c in wc_res["chunks"]]
    assert "bs_p81" in wc_ids
    assert "bs_p82" in wc_ids
    assert sum(1 for cid in wc_ids if cid.startswith("mdna_")) >= 3

    # NARRATIVE capital-intensive question pins statements BUT caps pinned slots <= top_k // 2.
    cap_res = retriever.retrieve(
        "Describe whether this is a capital-intensive business model?",
        company="Corp Inc.",
        fiscal_years=[2023],
        top_k=6,
    )
    assert cap_res["route"] == "NARRATIVE"
    cap_ids = [c["chunk_id"] for c in cap_res["chunks"]]
    assert "inc_p80" in cap_ids
    assert "bs_p81" in cap_ids
    assert sum(1 for cid in cap_ids if cid.startswith("mdna_")) >= 3

    # Non-statement risk question must NOT pin any table.
    risk_res = retriever.retrieve(
        "What risks affect future growth?",
        company="Corp Inc.",
        fiscal_years=[2023],
        top_k=4,
    )
    risk_ids = [c["chunk_id"] for c in risk_res["chunks"]]
    assert "inc_p80" not in risk_ids
    assert "bs_p81" not in risk_ids
    assert "bs_p82" not in risk_ids

    # Pure MIXED analytical queries like gross margins / high growth financials also pin income.
    gm_res = retriever.retrieve(
        "Describe whether gross margins are strong?",
        company="Corp Inc.",
        fiscal_years=[2023],
        top_k=5,
    )
    assert "inc_p80" in [c["chunk_id"] for c in gm_res["chunks"]]

    hg_res = retriever.retrieve(
        "Explain whether the company has high growth financials?",
        company="Corp Inc.",
        fiscal_years=[2023],
        top_k=5,
    )
    assert "inc_p80" in [c["chunk_id"] for c in hg_res["chunks"]]


def test_find_primary_statement_demotes_note_section_tables() -> None:
    """Footnote tables in a 'Note N' section must not beat Item 8 primary statements."""
    chunk_map = {
        "p52_t1": {
            "chunk_id": "p52_t1",
            "doc_id": "doc1",
            "page": 52,
            "section": "Item 8. - Financial Statements and Supplementary Data",
            "source_type": "table",
            "content": (
                "Amcor plc and Subsidiaries\nConsolidated Balance Sheets\n($ in millions)\n"
                + ("| Cash and cash equivalents | 689 | 775 |\n| Total current assets | 4,704 | 5,041 |\n" * 6)
                + "Total assets 17,003 17,426 Total liabilities 12,913 13,285"
            ),
        },
        "p107_t1": {
            "chunk_id": "p107_t1",
            "doc_id": "doc1",
            "page": 107,
            "section": "Note 22 - Deed of Cross Guarantee",
            "source_type": "table",
            "content": (
                "Deed of Cross Guarantee\nConsolidated Balance Sheets\n($ in millions)\n"
                + ("| Cash | 12345 | 67890 | 11111 | 22222 |\n" * 10)
            ),
        },
    }

    pinned = _find_primary_statement_chunks(chunk_map, ["balance"], ["doc1"])
    assert pinned == ["p52_t1"]


def test_find_primary_statement_keeps_index_breadcrumb_on_real_statement_and_skips_toc_index() -> None:
    """EDGAR 'Index to Consolidated Financial Statements' nav links on real statements must not be skipped."""
    chunk_map = {
        "toc_p105": {
            "chunk_id": "toc_p105",
            "doc_id": "doc1",
            "page": 105,
            "section": "Item 8. Financial Statements",
            "source_type": "text",
            "content": (
                "Index to Consolidated Financial Statements\n"
                "Consolidated Statements of Operations ........................ 108\n"
                "Consolidated Balance Sheets .................................. 110\n"
                "Consolidated Statements of Cash Flows ........................ 111\n"
            ),
        },
        "p108_t1": {
            "chunk_id": "p108_t1",
            "doc_id": "doc1",
            "page": 108,
            "section": "Item 8. Financial Statements and Supplementary Data.",
            "source_type": "table",
            "content": (
                "Index to Consolidated Financial Statements\n"
                "Consolidated Statements of Operations\nFor the Years Ended December 31,\n"
                "(In millions, except per share amounts) 2022 2021 2020\n"
                + ("| Total revenues | 322,467 | 292,111 | 268,706 |\n" * 8)
            ),
        },
        "p110_t1": {
            "chunk_id": "p110_t1",
            "doc_id": "doc1",
            "page": 110,
            "section": "Item 8. Financial Statements and Supplementary Data.",
            "source_type": "table",
            "content": (
                "Index to Consolidated Financial Statements\n"
                "Consolidated Balance Sheets\nAt December 31,\n"
                "(In millions) 2022 2021\n"
                + ("| Cash and cash equivalents | 12,945 | 9,408 |\n| Total assets | 228,275 | 232,999 |\n" * 6)
            ),
        },
        "p150_t2": {
            "chunk_id": "p150_t2",
            "doc_id": "doc1",
            "page": 150,
            "section": "Item 8. Financial Statements and Supplementary Data.",
            "source_type": "table",
            "content": (
                "included in liabilities held for sale on the consolidated balance sheet at December 31, 2022. "
                "See Note 2 for additional information.\n"
                + ("| Lease liabilities | 18,412 | 19,200 |\n" * 10)
            ),
        },
    }

    pinned = _find_primary_statement_chunks(chunk_map, ["income", "balance"], ["doc1"])
    assert "p108_t1" in pinned
    assert "p110_t1" in pinned
    assert "toc_p105" not in pinned
    assert "p150_t2" not in pinned


def test_find_primary_statement_prefers_standalone_heading_text_over_prose_mention_table() -> None:
    """Borderless text statements with standalone headings must beat footnote tables with prose mentions."""
    chunk_map = {
        "p70_txt_1": {
            "chunk_id": "p70_txt_1",
            "doc_id": "doc1",
            "page": 70,
            "section": "Item 16. Form 10-K Summary.",
            "source_type": "text",
            "content": (
                "Index\nConsolidated Statements of Income\nCorning Incorporated and Subsidiary Companies\n"
                "Year ended December 31, (In millions, except per share amounts) 2020 2019 2018\n"
                + ("Net sales 11,303 11,503 11,290 Cost of sales 7,772 7,468 6,829\n" * 8)
            ),
        },
        "p114_t1": {
            "chunk_id": "p114_t1",
            "doc_id": "doc1",
            "page": 114,
            "section": "Item 16. Form 10-K Summary.",
            "source_type": "table",
            "content": (
                "balance sheets. Changes in the fair value of the derivative contracts are recorded "
                "currently in earnings in the translated earnings contract (loss) gain, net line of the "
                "Consolidated Statements of Income.\n"
                + ("| Foreign currency contracts | 145 | 230 | 310 |\n" * 8)
            ),
        },
        "p72_txt_1": {
            "chunk_id": "p72_txt_1",
            "doc_id": "doc1",
            "page": 72,
            "section": "Item 16. Form 10-K Summary.",
            "source_type": "text",
            "content": (
                "Index\nConsolidated Balance Sheets\nCorning Incorporated and Subsidiary Companies\n"
                + ("Cash and cash equivalents 2,672 2,434 Total current assets 7,610 6,851 Total assets 30,775 28,898\n" * 8)
            ),
        },
        "p95_t2": {
            "chunk_id": "p95_t2",
            "doc_id": "doc1",
            "page": 95,
            "section": "Item 16. Form 10-K Summary.",
            "source_type": "table",
            "content": (
                "Gross deferred tax assets 1,605 1,494 Valuation allowances (167) (215) "
                "Total deferred tax assets 1,438 1,279 recorded on the consolidated balance sheets "
                "as of December 31, 2020 and 2019.\n"
                + ("| Deferred tax assets | 1,605 | 1,494 |\n" * 8)
            ),
        },
    }

    pinned = _find_primary_statement_chunks(chunk_map, ["income", "balance"], ["doc1"])
    assert "p70_txt_1" in pinned
    assert "p72_txt_1" in pinned
    assert "p114_t1" not in pinned
    assert "p95_t2" not in pinned


def test_find_primary_statement_prefers_section_match_income_over_note_prose_table() -> None:
    """Section-matched borderless income statement beats a Note table starting with mid-sentence prose."""
    chunk_map = {
        "p161_txt_1": {
            "chunk_id": "p161_txt_1",
            "doc_id": "doc1",
            "page": 161,
            "section": "Consolidated statements of income",
            "source_type": "text",
            "content": (
                "Year ended December 31, (in millions, except per share data) 2022 2021 2020\n"
                "Revenue\nInvestment banking fees $ 6,686 $ 13,216 $ 9,486\n"
                + ("Net interest income 66,710 52,311 54,563 Total net revenue 128,695 121,649 119,951\n" * 8)
            ),
        },
        "p265_t1": {
            "chunk_id": "p265_t1",
            "doc_id": "doc1",
            "page": 265,
            "section": "Note 20 - Long-term debt",
            "source_type": "table",
            "content": (
                "Consolidated statements of income, except for unrealized gains/(losses) due to DVA "
                "which are recorded in OCI. The following table is a summary of long-term debt carrying values.\n"
                + ("| Senior debt | 150,000 | 145,000 |\n" * 8)
            ),
        },
        "p204_t1": {
            "chunk_id": "p204_t1",
            "doc_id": "doc1",
            "page": 204,
            "section": "Derivatives designated as hedges",
            "source_type": "table",
            "content": (
                "The Firm includes gains/(losses) on the hedging derivative in the same line item of the\n"
                "Consolidated statements of income as the hedged item.\n"
                + ("| Interest rate | (14,352) | 14,047 | (305) |\n" * 10)
            ),
        },
    }

    pinned = _find_primary_statement_chunks(chunk_map, ["income"], ["doc1"])
    assert pinned == ["p161_txt_1"]





