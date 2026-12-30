"""Regressions for 10-K statement pinning and evidence slot selection."""

from pathlib import Path
from typing import Any

import pytest

from auditproof.retrieval.hybrid import HybridRetriever, LocalVectorIndex, _find_primary_statement_chunks
from auditproof.retrieval.router import classify_query
from auditproof.storage import AuditStore


def _chunk(chunk_id: str, page: int, content: str, **metadata: Any) -> dict[str, Any]:
    return {
        "chunk_id": chunk_id,
        "doc_id": "filing",
        "page": page,
        "section": "Item 8",
        "source_type": "text",
        "confidence": "EXTRACTED",
        "bbox": [10.0, 10.0, 110.0, 110.0],
        "content": content,
        **metadata,
    }


@pytest.mark.parametrize(
    ("kind", "title"),
    [
        ("income", "Consolidated Income Statements"),
        ("income", "Statements of Consolidated Income"),
        ("income", "Consolidated Statements of Earnings"),
        ("balance", "Consolidated Balance Sheets"),
        ("cashflow", "Consolidated Cash Flow Statements"),
        ("cashflow", "Consolidated Statements of Cash Flows"),
    ],
)
def test_primary_statement_matches_heading_variants(kind: str, title: str) -> None:
    chunks = {"actual": _chunk("actual", 68, f"{title}\n| 2024 | 2023 |", source_type="table")}

    assert _find_primary_statement_chunks(chunks, [kind], ["filing"]) == ["actual"]


@pytest.mark.parametrize(
    ("section", "content"),
    [
        (
            "Item 8",
            "Report of Independent Registered Public Accounting Firm\n"
            "We have audited the Consolidated Statements of Operations, and related notes.",
        ),
        (
            "Consent of Independent Auditor",
            "We consent to the use of our opinion on the Consolidated Statements of Operations.",
        ),
        (
            "Item 15",
            "Exhibit Index\nConsolidated Statements of Operations\n2024 2023 2022",
        ),
    ],
)
def test_primary_statement_never_pins_report_or_exhibit_chunks(section: str, content: str) -> None:
    chunks = {
        "excluded": _chunk("excluded", 64, content, section=section),
        "sibling": _chunk(
            "sibling", 64, "We have served as the auditor since 2001. October 2024.",
            section=section,
        ),
    }

    assert _find_primary_statement_chunks(chunks, ["income"], ["filing"]) == []


def test_retrieval_filters_bare_running_header_without_dropping_short_disclosure(tmp_path: Path) -> None:
    store = AuditStore(tmp_path / "retrieval.db")
    header = "ACCENTURE 2024 FORM 10-K\nItem 1. Business\n17"
    store.upsert_document(
        doc={
            "doc_id": "filing",
            "filename": "filing.pdf",
            "company": "Accenture",
            "fiscal_year": 2024,
            "doc_type": "10-K",
            "page_count": 20,
        },
        toc_nodes=[],
        chunks=[
            _chunk("header", 17, header, section="Item 1"),
            _chunk("disclosure", 18, f"{header}\nOur business grew.", section="Item 1"),
        ],
        tables=[],
    )

    seen: list[str] = []

    def rerank(question: str, candidates: list[dict[str, Any]]) -> list[dict[str, Any]]:
        seen.extend(candidate["chunk_id"] for candidate in candidates)
        return sorted(candidates, key=lambda c: c["chunk_id"] != "header")

    result = HybridRetriever(store, rerank_fn=rerank).retrieve(
        "Describe the business.", top_k=1,
    )

    assert seen == ["disclosure"]
    assert [chunk["chunk_id"] for chunk in result["chunks"]] == ["disclosure"]


@pytest.mark.parametrize(
    ("question", "route"),
    [
        ("Give me some shocking news in this PDF and show me where they are", "EXPLORATORY"),
        ("What are the biggest red flags?", "EXPLORATORY"),
        ("What are the biggest risks to revenue?", "EXPLORATORY"),
        ("Find the most surprising findings.", "EXPLORATORY"),
        ("List notable and controversial findings.", "EXPLORATORY"),
        ("Is there any interesting litigation or warning?", "EXPLORATORY"),
        ("Is there any litigation?", "EXPLORATORY"),
        ("What are the key takeaways and highlights?", "EXPLORATORY"),
        ("What stands out in the report?", "EXPLORATORY"),
        ("Is there anything weird?", "EXPLORATORY"),
        ("What were the major changes in net income?", "EXPLORATORY"),
        ("Calculate operating margin from the financial highlights.", "QUANT"),
        ("What was the surprising FY2024 operating margin?", "QUANT"),
        ("What percentage of revenue went to litigation expenses?", "MIXED"),
        ("What was the biggest change in the current ratio?", "QUANT"),
    ],
)
def test_classify_exploratory_intent(question: str, route: str) -> None:
    assert classify_query(question) == route


def test_exploratory_retrieval_interleaves_filing_sections_under_tight_budget(tmp_path: Path) -> None:
    store = AuditStore(tmp_path / "exploratory.db")
    for doc_id, year in [("current", 2024), ("prior", 2023), ("outside", 2022)]:
        chunks = [
            _chunk(f"{doc_id}_cover", 1, "This PDF is the company's annual report.", section="Cover"),
            _chunk(f"{doc_id}_toc", 2, "Item 1A Risk Factors\nItem 3 Legal Proceedings\nItem 7 MD&A",
                   section="Table of Contents"),
            _chunk(f"{doc_id}_risk", 9, "Export controls prohibit shipments to our largest market.",
                   section="Item 1A"),
            _chunk(f"{doc_id}_other_risk", 10, "A concentrated supplier base has disrupted production.",
                   section="Item 1A"),
            _chunk(f"{doc_id}_legal", 25, "A competition regulator opened a civil investigation.",
                   section="Item 3"),
            _chunk(f"{doc_id}_mda_intro", 30, "The following discussion should be read in conjunction "
                   "with our other disclosures and supporting information provided below.", section="Item 7"),
            _chunk(f"{doc_id}_mda", 32, "Revenue doubled year over year after sales of new products.",
                   section="Executive Highlights"),
            _chunk(f"{doc_id}_income", 47, "Consolidated Statements of Operations\n"
                   "Revenue | 150 | 75\nNet income | 15 | 8", source_type="table"),
        ]
        headings = [
            ("Item 1A. Risk Factors", 8, 20),
            ("Item 3. Legal Proceedings", 25, 26),
            ("Item 7. Management’s Discussion and Analysis", 30, 43),
            ("Executive Highlights", 32, 34),
        ]
        store.upsert_document(
            doc={
                "doc_id": doc_id, "filename": f"{doc_id}.pdf", "company": "Test Company",
                "fiscal_year": year, "doc_type": "10-K", "page_count": 50,
            },
            toc_nodes=[
                {"node_id": f"{doc_id}_{start}", "title": title, "start_page": start,
                 "end_page": end, "level": 1}
                for title, start, end in headings
            ],
            chunks=[dict(chunk, doc_id=doc_id) for chunk in chunks],
            tables=[],
        )

    result = HybridRetriever(store).retrieve(
        "Give me some shocking news in this PDF and show me where they are",
        fiscal_years=[2024, 2023],
        top_k=4,
    )

    assert result["route"] == "EXPLORATORY"
    assert [c["chunk_id"].split("_", 1)[1] for c in result["chunks"]] == [
        "risk", "mda", "legal", "income",
    ]
    assert {c["doc_id"] for c in result["chunks"]} == {"current", "prior"}
    for chunk in result["chunks"]:
        assert "shocking" not in chunk["content"].lower()
        assert chunk["page"] in {9, 25, 32, 47}
        assert chunk["bbox"] == [10.0, 10.0, 110.0, 110.0]


@pytest.mark.parametrize("use_vectors", [False, True])
def test_exploratory_retrieval_spreads_across_non_sec_toc(tmp_path: Path, use_vectors: bool) -> None:
    db_path = tmp_path / "general.db"
    store = AuditStore(db_path)
    store.upsert_document(
        doc={
            "doc_id": "filing", "filename": "study.pdf", "company": "Research Team",
            "doc_type": "report", "fiscal_year": 2024, "page_count": 30,
        },
        toc_nodes=[
            {"node_id": str(page), "title": title, "start_page": page,
             "end_page": page + 2, "level": 1}
            for page, title in [(1, "Cover"), (5, "Site A"), (15, "Site B"), (25, "Site C")]
        ],
        chunks=[
            _chunk("cover", 1, "PDF study prepared on behalf of the research team.", section="Cover"),
            _chunk("site_a", 6, "Measured stream temperatures exceeded the seasonal baseline.",
                   section="Site A"),
            _chunk("site_b", 16, "Oxygen levels fell downstream after the storm.", section="Site B"),
            _chunk("site_c", 26, "Algal growth persisted into the following sampling period.",
                   section="Site C"),
        ],
        tables=[],
    )

    if use_vectors:
        index = LocalVectorIndex(db_path)
        index.upsert_embeddings("filing", [("site_b", [1.0, 0.0])])
        retriever = HybridRetriever(store, vector_index=index, embed_fn=lambda _: [1.0, 0.0])
    else:
        retriever = HybridRetriever(store)
    result = retriever.retrieve("What stands out in this PDF?", top_k=3)

    assert result["route"] == "EXPLORATORY"
    assert {c["chunk_id"] for c in result["chunks"]} == {"site_a", "site_b", "site_c"}
    if use_vectors:
        assert result["chunks"][0]["chunk_id"] == "site_b"
        assert result["chunks"][0]["vector_score"] == pytest.approx(1.0)
