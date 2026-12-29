"""Tests for AuditStore (SQLite + FTS5 multi-year store and audit logs)."""

from pathlib import Path

import pytest

from auditproof.storage import AuditStore


def _make_doc(
    doc_id: str,
    *,
    company: str = "Apple Inc.",
    ticker: str = "AAPL",
    fiscal_year: int = 2023,
    filename: str | None = None,
    page_count: int = 80,
) -> dict:
    return {
        "doc_id": doc_id,
        "filename": filename or f"{ticker}_FY{fiscal_year}_10K.pdf",
        "company": company,
        "ticker": ticker,
        "fiscal_year": fiscal_year,
        "doc_type": "10-K",
        "page_count": page_count,
        "page_dims": {"31": [612.0, 792.0], "32": [612.0, 792.0]},
        "ingested_at": f"{fiscal_year}-11-03T12:00:00Z",
    }


def _make_toc(doc_id: str, suffix: str = "v1") -> list[dict]:
    return [
        {
            "node_id": f"{doc_id}_toc_item8_{suffix}",
            "parent_id": None,
            "title": "Item 8 — Consolidated Statements of Operations",
            "level": 1,
            "start_page": 31,
            "end_page": 35,
            "summary": "Audited financial statements.",
        },
        {
            "node_id": f"{doc_id}_toc_note1_{suffix}",
            "parent_id": f"{doc_id}_toc_item8_{suffix}",
            "title": "Note 1 — Summary of Significant Accounting Policies",
            "level": 2,
            "start_page": 32,
            "end_page": 34,
            "summary": "Revenue recognition and fiscal calendar.",
        },
    ]


def _make_chunks(doc_id: str, net_sales: str, fiscal_year: int) -> list[dict]:
    return [
        {
            "chunk_id": f"{doc_id}_p31_t1",
            "page": 31,
            "section": "Item 8 — Consolidated Statements of Operations",
            "source_type": "table",
            "confidence": "EXTRACTED",
            "bbox": [72.0, 210.5, 540.2, 248.0],
            "unit_scale": "millions",
            "content": f"Total net sales FY{fiscal_year} | $ {net_sales}",
            "summary": f"Total net sales for FY{fiscal_year} was ${net_sales} million.",
        },
        {
            "chunk_id": f"{doc_id}_p32_txt1",
            "page": 32,
            "section": "Note 1 — Summary of Significant Accounting Policies",
            "source_type": "text",
            "confidence": "EXTRACTED",
            "bbox": [72.0, 100.0, 540.0, 180.0],
            "unit_scale": None,
            "content": f"Fiscal year {fiscal_year} revenue recognition policy and sales returns.",
            "summary": "Revenue recognition overview.",
        },
    ]


def _make_tables(doc_id: str, net_sales: float, raw_display: str) -> list[dict]:
    return [
        {
            "table_id": f"{doc_id}_tbl_p31_1",
            "page": 31,
            "section": "Item 8 — Consolidated Statements of Operations",
            "caption": "Consolidated Statements of Operations (in millions)",
            "unit_scale": "millions",
            "headers": ["Metric", "Amount"],
            "rows": [["Total net sales", raw_display]],
            "numeric_rows": [["Total net sales", net_sales]],
            "markdown": f"| Metric | Amount |\n| --- | --- |\n| Total net sales | {raw_display} |",
            "bbox": [72.0, 210.5, 540.2, 248.0],
        }
    ]


@pytest.fixture
def store(tmp_path: Path) -> AuditStore:
    return AuditStore(tmp_path / "auditproof.db")


def test_upsert_and_query_document_metadata(store: AuditStore) -> None:
    doc = _make_doc("aapl_2023_10k", fiscal_year=2023)
    toc = _make_toc("aapl_2023_10k")
    chunks = _make_chunks("aapl_2023_10k", "383,285", 2023)
    tables = _make_tables("aapl_2023_10k", 383285.0, "$383,285")

    assert store.count_documents() == 0
    assert store.get_document("aapl_2023_10k") is None

    store.upsert_document(doc, toc, chunks, tables)

    assert store.count_documents() == 1
    fetched = store.get_document("aapl_2023_10k")
    assert fetched is not None
    assert fetched["doc_id"] == "aapl_2023_10k"
    assert fetched["company"] == "Apple Inc."
    assert fetched["fiscal_year"] == 2023
    assert fetched["page_dims"]["31"] == [612.0, 792.0]

    docs = store.list_documents()
    assert len(docs) == 1
    assert docs[0]["doc_id"] == "aapl_2023_10k"
    assert docs[0]["filename"] == "AAPL_FY2023_10K.pdf"

    toc_rows = store.get_toc_nodes("aapl_2023_10k")
    assert len(toc_rows) == 2
    assert toc_rows[0]["start_page"] == 31
    assert toc_rows[1]["parent_id"] == toc_rows[0]["node_id"]

    page_blocks = store.get_page_blocks("aapl_2023_10k", 31)
    assert page_blocks == {
        "doc_id": "aapl_2023_10k",
        "page": 31,
        "page_width": 612.0,
        "page_height": 792.0,
        "blocks": [
            {
                "chunk_id": "aapl_2023_10k_p31_t1",
                "source_type": "table",
                "bbox": [72.0, 210.5, 540.2, 248.0],
            }
        ],
    }
    assert store.get_page_blocks("missing_doc", 1) is None
    assert store.get_page_blocks("aapl_2023_10k", 999) is None

    tbls = store.get_tables("aapl_2023_10k", page=31)
    assert len(tbls) == 1
    assert tbls[0]["unit_scale"] == "millions"
    assert tbls[0]["headers"] == ["Metric", "Amount"]
    assert tbls[0]["numeric_rows"] == [["Total net sales", 383285.0]]
    assert store.get_tables("aapl_2023_10k", page=99) == []
    assert len(store.get_tables("aapl_2023_10k")) == 1


def test_upsert_document_is_idempotent_and_replaces_old_rows(store: AuditStore) -> None:
    doc_id = "aapl_2023_10k"
    store.upsert_document(
        _make_doc(doc_id, fiscal_year=2023),
        _make_toc(doc_id, suffix="v1"),
        [
            {
                "chunk_id": f"{doc_id}_old_chunk",
                "page": 31,
                "section": "Old Section",
                "source_type": "text",
                "confidence": "EXTRACTED",
                "bbox": [10.0, 20.0, 300.0, 40.0],
                "unit_scale": None,
                "content": "Obsolete legacy widget revenue metric.",
                "summary": "Old summary.",
            }
        ],
        _make_tables(doc_id, 100.0, "$100"),
    )

    # Re-ingest with updated content and IDs
    store.upsert_document(
        _make_doc(doc_id, fiscal_year=2023, page_count=82),
        _make_toc(doc_id, suffix="v2"),
        _make_chunks(doc_id, "383,285", 2023),
        _make_tables(doc_id, 383285.0, "$383,285"),
    )

    assert store.count_documents() == 1
    assert store.get_document(doc_id)["page_count"] == 82
    assert len(store.get_toc_nodes(doc_id)) == 2
    assert all(n["node_id"].endswith("_v2") for n in store.get_toc_nodes(doc_id))

    # Old chunk must be purged from both chunks and chunks_fts
    assert store.search_bm25("Obsolete legacy widget") == []
    new_hits = store.search_bm25("Total net sales")
    assert len(new_hits) >= 1
    assert all(h["chunk_id"] != f"{doc_id}_old_chunk" for h in new_hits)

    tbls = store.get_tables(doc_id)
    assert len(tbls) == 1
    assert tbls[0]["numeric_rows"] == [["Total net sales", 383285.0]]


def test_multi_year_isolation_in_bm25_and_list_documents(store: AuditStore) -> None:
    store.upsert_document(
        _make_doc("aapl_2022_10k", company="Apple Inc.", ticker="AAPL", fiscal_year=2022),
        _make_toc("aapl_2022_10k"),
        _make_chunks("aapl_2022_10k", "394,328", 2022),
        _make_tables("aapl_2022_10k", 394328.0, "$394,328"),
    )
    store.upsert_document(
        _make_doc("aapl_2023_10k", company="Apple Inc.", ticker="AAPL", fiscal_year=2023),
        _make_toc("aapl_2023_10k"),
        _make_chunks("aapl_2023_10k", "383,285", 2023),
        _make_tables("aapl_2023_10k", 383285.0, "$383,285"),
    )
    store.upsert_document(
        _make_doc("msft_2023_10k", company="Microsoft Corporation", ticker="MSFT", fiscal_year=2023),
        _make_toc("msft_2023_10k"),
        _make_chunks("msft_2023_10k", "211,915", 2023),
        _make_tables("msft_2023_10k", 211915.0, "$211,915"),
    )

    assert store.count_documents() == 3
    assert [d["doc_id"] for d in store.list_documents(company="Apple Inc.", fiscal_years=[2023])] == [
        "aapl_2023_10k"
    ]
    assert [d["doc_id"] for d in store.list_documents(fiscal_years=[2022, 2023])] == [
        "aapl_2023_10k",
        "aapl_2022_10k",
        "msft_2023_10k",
    ]

    # Strict multi-year isolation: FY2022 and MSFT must NEVER leak into Apple FY2023
    hits_2023 = store.search_bm25(
        "Total net sales",
        company="Apple Inc.",
        fiscal_years=[2023],
    )
    assert len(hits_2023) >= 1
    assert all(h["company"] == "Apple Inc." for h in hits_2023)
    assert all(h["fiscal_year"] == 2023 for h in hits_2023)
    assert all(h["doc_id"] == "aapl_2023_10k" for h in hits_2023)

    # Filtering by source_type and doc_ids
    table_only = store.search_bm25(
        "Total net sales",
        doc_ids=["aapl_2022_10k", "aapl_2023_10k"],
        source_types=["table"],
    )
    assert {h["doc_id"] for h in table_only} == {"aapl_2022_10k", "aapl_2023_10k"}
    assert all(h["source_type"] == "table" for h in table_only)


@pytest.mark.parametrize(
    "query",
    [
        "Apple's YoY (2023) sales?",
        '"Total net sales" - FY2022*',
        "sales AND (revenue OR margin) NOT debt:123",
        "NEAR/3 \"unclosed quote",
        "??? !!! --- () ::: \"\"",
        "",
    ],
)
def test_fts5_punctuation_safety(store: AuditStore, query: str) -> None:
    store.upsert_document(
        _make_doc("aapl_2023_10k", fiscal_year=2023),
        _make_toc("aapl_2023_10k"),
        _make_chunks("aapl_2023_10k", "383,285", 2023),
        _make_tables("aapl_2023_10k", 383285.0, "$383,285"),
    )

    # Must never raise sqlite3.OperationalError for FTS5 syntax
    results = store.search_bm25(query)
    assert isinstance(results, list)


def test_audit_log_roundtrip_and_markdown_export(store: AuditStore) -> None:
    response = {
        "run_id": "run_20261227_001",
        "verdict": "VERIFIED",
        "answer": "Apple's total net sales declined by 2.80% YoY in FY2023 [cit_1].",
        "abstention_reason": None,
        "citations": [
            {
                "citation_id": "cit_1",
                "doc_id": "aapl_2023_10k",
                "filename": "AAPL_FY2023_10K.pdf",
                "company": "Apple Inc.",
                "fiscal_year": 2023,
                "page": 31,
                "section": "Item 8 — Consolidated Statements of Operations",
                "source_type": "table",
                "confidence": "EXTRACTED",
                "unit_scale": "millions",
                "quote": "Total net sales | $ 383,285 | $ 394,328",
                "bbox": [72.0, 210.5, 540.2, 248.0],
            }
        ],
        "math_trace": [
            {
                "step_id": "math_1",
                "description": "Compute YoY revenue percentage change from FY2022 to FY2023",
                "expression": "(rev_2023 - rev_2022) / rev_2022 * 100",
                "inputs": {"rev_2023": 383285.0, "rev_2022": 394328.0},
                "result": -2.8005,
                "unit": "%",
                "sandbox_verified": True,
            }
        ],
        "verification": {
            "passed": True,
            "checks": [
                {
                    "stage": "deterministic",
                    "check_name": "numeric_grounding",
                    "passed": True,
                    "detail": "All numeric values matched table cells or sandbox output.",
                }
            ],
        },
        "metrics": {
            "query_route": "QUANT",
            "retrieval_hops": 1,
            "latency_ms": 3420,
            "model": "qwen3:8b",
        },
    }

    filters = {"company": "Apple Inc.", "fiscal_years": [2022, 2023], "doc_ids": []}
    store.save_audit_log(
        run_id="run_20261227_001",
        question="What was Apple's YoY total net sales growth in FY2023?",
        filters=filters,
        verdict="VERIFIED",
        response=response,
        latency_ms=3420,
    )

    assert store.get_audit_log("missing") is None
    log = store.get_audit_log("run_20261227_001")
    assert log is not None
    assert log["run_id"] == "run_20261227_001"
    assert log["verdict"] == "VERIFIED"
    assert log["filters"] == filters
    assert log["latency_ms"] == 3420
    assert log["response"]["citations"][0]["citation_id"] == "cit_1"

    md = store.format_audit_log_markdown(log)
    assert "run_20261227_001" in md
    assert "VERIFIED" in md
    assert "What was Apple's YoY total net sales growth in FY2023?" in md
    assert "2.80%" in md
    assert "cit_1" in md
    assert "aapl_2023_10k" in md
    assert "(rev_2023 - rev_2022) / rev_2022 * 100" in md
    assert "-2.8005" in md
    assert "numeric_grounding" in md
    assert "PASS" in md


def test_multiple_documents_can_share_local_toc_node_ids(tmp_path: Path) -> None:
    store = AuditStore(tmp_path / "multi_toc.db")
    toc = [{"node_id": "toc_1", "title": "Item 8. Financial Statements", "level": 1, "start_page": 10, "end_page": 20}]
    store.upsert_document(
        doc={"doc_id": "pepsico_2022_10k", "filename": "PEPSICO_2022_10K.pdf", "company": "PepsiCo", "fiscal_year": 2022},
        toc_nodes=toc,
        chunks=[],
        tables=[],
    )
    store.upsert_document(
        doc={"doc_id": "3m_2018_10k", "filename": "3M_2018_10K.pdf", "company": "3M", "fiscal_year": 2018},
        toc_nodes=toc,
        chunks=[],
        tables=[],
    )
    assert len(store.get_toc_nodes("pepsico_2022_10k")) == 1
    assert len(store.get_toc_nodes("3m_2018_10k")) == 1
