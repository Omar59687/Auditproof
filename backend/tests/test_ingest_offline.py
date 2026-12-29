"""Offline TDD tests for ingestion models, TOC builder, 4-lane routing, and JSON caching."""

from __future__ import annotations

import builtins
from pathlib import Path

import pytest

from auditproof.ingest.models import (
    ParsedDocument,
    build_parsed_table,
    table_to_markdown,
)
from auditproof.ingest.pdf_parser import (
    RawChartCrop,
    RawPage,
    RawTable,
    RawTextBlock,
    load_cached_document,
    parse_extracted_pages,
    parse_pdf,
)
from auditproof.ingest.toc_builder import (
    build_toc_from_bookmarks,
    build_toc_from_pages,
    section_for_page,
)


def test_table_to_markdown_escapes_pipes_and_newlines() -> None:
    md = table_to_markdown(
        ["Line | Item", "FY2023"],
        [["Net\nsales", "$383,285"], ["Cost"]],
    )
    assert md == (
        "| Line \\| Item | FY2023 |\n"
        "| --- | --- |\n"
        "| Net sales | $383,285 |\n"
        "| Cost |  |"
    )


def test_build_parsed_table_normalizes_units_and_negatives() -> None:
    table = build_parsed_table(
        table_id="aapl_2023_10k_p2_t1",
        doc_id="aapl_2023_10k",
        page=2,
        section="Item 8. Financial Statements",
        caption="Consolidated Statements of Operations ($ in millions)",
        raw_rows=[
            ["Line Item", "FY2023", "FY2022"],
            ["Total net sales", "$383,285", "$394,328"],
            ["Cost of sales", "(214,137)", "(223,546)"],
            ["Gross margin", "$169,148", "$170,782"],
            [None, "", "   "],  # empty row filtered out
        ],
        bbox=[72.0, 110.0, 520.0, 210.0],
    )

    assert table.table_id == "aapl_2023_10k_p2_t1"
    assert table.unit_scale == "millions"
    assert table.headers == ["Line Item", "FY2023", "FY2022"]
    assert len(table.rows) == 3
    assert table.rows[0] == ["Total net sales", "$383,285", "$394,328"]
    assert table.numeric_rows[0] == [None, 383285.0, 394328.0]
    assert table.numeric_rows[1] == [None, -214137.0, -223546.0]
    assert table.numeric_rows[2] == [None, 169148.0, 170782.0]
    assert "| Cost of sales | (214,137) | (223,546) |" in table.markdown


def test_build_parsed_table_detects_unit_scale_from_page_text_and_handles_empty() -> None:
    table = build_parsed_table(
        table_id="t_fallback",
        doc_id="doc1",
        page=5,
        section="Item 8",
        raw_rows=[["Metric", "Value"], ["Cash", "1,200"]],
        bbox=[0.0, 0.0, 100.0, 100.0],
        page_text="Balance sheet figures reported in thousands.",
    )
    assert table.unit_scale == "thousands"

    empty = build_parsed_table(
        table_id="t_empty",
        doc_id="doc1",
        page=5,
        section="",
        raw_rows=[["", None]],
        bbox=[0.0, 0.0, 1.0, 1.0],
    )
    assert empty.headers == []
    assert empty.rows == []
    assert empty.numeric_rows == []
    assert empty.markdown == ""


def test_build_toc_from_bookmarks_computes_hierarchy_and_end_pages() -> None:
    bookmarks = [
        (1, "Item 1A. Risk Factors", 1),
        (1, "Item 7. MD&A", 10),
        (2, "Liquidity and Capital Resources", 14),
        (3, "Debt Covenants", 14),
        (1, "Item 8. Financial Statements", 20),
        (2, "Note 1. Summary of Policies", 25),
        (1, "   ", 3),  # blank ignored
        (1, "Out of range", 99),  # > page_count ignored
    ]
    nodes = build_toc_from_bookmarks(bookmarks, page_count=30)
    assert len(nodes) == 6

    risk, mda, liq, debt, item8, note1 = nodes
    assert risk.parent_id is None
    assert (risk.start_page, risk.end_page) == (1, 9)

    assert mda.parent_id is None
    assert (mda.start_page, mda.end_page) == (10, 19)

    assert liq.parent_id == mda.node_id
    assert (liq.start_page, liq.end_page) == (14, 19)

    assert debt.parent_id == liq.node_id
    assert (debt.start_page, debt.end_page) == (14, 19)

    assert item8.parent_id is None
    assert (item8.start_page, item8.end_page) == (20, 30)

    assert note1.parent_id == item8.node_id
    assert (note1.start_page, note1.end_page) == (25, 30)

    assert section_for_page(nodes, 14) == "Debt Covenants"
    assert section_for_page(nodes, 12) == "Item 7. MD&A"
    assert section_for_page(nodes, 27) == "Note 1. Summary of Policies"
    assert section_for_page(nodes, 0) == ""
    assert section_for_page(nodes, 31) == ""


def test_build_toc_from_pages_detects_sec_headings_and_skips_prose() -> None:
    page_texts = [
        (1, "ITEM 1A. RISK FACTORS\nSupply chain disruptions could impact revenue."),
        (
            2,
            "ITEM 7. MANAGEMENT'S DISCUSSION AND ANALYSIS\n"
            "Note 14 explains that the Company entered into a credit facility.\n"
            "Item 8 includes the consolidated financial statements.",
        ),
        (
            3,
            "ITEM 8. FINANCIAL STATEMENTS\n"
            "Consolidated Statements of Operations (in millions)\n"
            "NOTE 1. SUMMARY OF SIGNIFICANT ACCOUNTING POLICIES",
        ),
        (
            4,
            "NOTE 14 — DEBT\n"
            "Long-term debt totaled $95,281 million as of year-end.",
        ),
    ]
    nodes = build_toc_from_pages(page_texts)
    titles = [n.title for n in nodes]
    assert titles == [
        "ITEM 1A. RISK FACTORS",
        "ITEM 7. MANAGEMENT'S DISCUSSION AND ANALYSIS",
        "ITEM 8. FINANCIAL STATEMENTS",
        "NOTE 1. SUMMARY OF SIGNIFICANT ACCOUNTING POLICIES",
        "NOTE 14 — DEBT",
    ]
    assert nodes[0].level == 1
    assert nodes[3].level == 2
    assert nodes[3].parent_id == nodes[2].node_id
    assert nodes[4].level == 2
    assert nodes[4].parent_id == nodes[2].node_id
    assert (nodes[0].start_page, nodes[0].end_page) == (1, 1)
    assert (nodes[2].start_page, nodes[2].end_page) == (3, 4)


def test_parse_extracted_pages_routes_all_four_lanes_and_caches_json(tmp_path: Path) -> None:
    ocr_calls: list[int] = []
    vlm_calls: list[tuple[int, str]] = []

    def fake_ocr(page: int, image_bytes: bytes) -> str:
        ocr_calls.append(page)
        assert image_bytes == b"fake-scan-png"
        return "Scanned auditor opinion: unqualified."

    def fake_chart_vlm(page: int, image_bytes: bytes, label: str) -> str:
        vlm_calls.append((page, label))
        assert image_bytes == b"fake-chart-png"
        return "Bar chart showing revenue approximately $380B in FY2023."

    pages = [
        # Page 1: rich digital text -> NO OCR
        RawPage(
            page=1,
            text_blocks=[
                RawTextBlock(
                    text="ITEM 1A. RISK FACTORS\nSupply chain disruptions in Asia could materially impact shipments.",
                    bbox=[72.0, 72.0, 540.0, 140.0],
                )
            ],
        ),
        # Page 2: digital text + bordered table + chart crop -> NO OCR, table extracted, chart tagged INFERRED
        RawPage(
            page=2,
            text_blocks=[
                RawTextBlock(
                    text="ITEM 8. FINANCIAL STATEMENTS\nConsolidated Statements of Operations (in millions)",
                    bbox=[72.0, 60.0, 540.0, 95.0],
                )
            ],
            tables=[
                RawTable(
                    rows=[
                        ["Line Item", "FY2023", "FY2022"],
                        ["Total net sales", "$383,285", "$394,328"],
                        ["Cost of sales", "(214,137)", "(223,546)"],
                    ],
                    bbox=[72.0, 110.0, 520.0, 210.0],
                )
            ],
            chart_crops=[
                RawChartCrop(
                    bbox=[72.0, 300.0, 400.0, 500.0],
                    image_bytes=b"fake-chart-png",
                    label="Revenue Trend Chart",
                )
            ],
        ),
        # Page 3: sparse text + scanned image -> triggers OCR
        RawPage(
            page=3,
            text_blocks=[RawTextBlock(text="3", bbox=[500.0, 750.0, 512.0, 762.0])],
            has_images=True,
            page_bytes=b"fake-scan-png",
        ),
    ]

    cache_dir = tmp_path / "parsed"
    doc = parse_extracted_pages(
        pages,
        doc_id="aapl_2023_10k",
        filename="AAPL_FY2023_10K.pdf",
        company="Apple Inc.",
        fiscal_year=2023,
        cache_dir=cache_dir,
        ocr_fn=fake_ocr,
        chart_vlm_fn=fake_chart_vlm,
    )

    assert isinstance(doc, ParsedDocument)
    assert doc.page_count == 3
    assert ocr_calls == [3]
    assert vlm_calls == [(2, "Revenue Trend Chart")]

    assert doc.stats.text_chunks == 3
    assert doc.stats.tables_extracted == 1
    assert doc.stats.ocr_pages == 1
    assert doc.stats.chart_vlm_crops == 1
    assert doc.stats.toc_nodes == 2
    assert doc.stats.ingest_ms >= 0

    # TOC fallback built from page text headings
    assert [n.title for n in doc.toc_nodes] == [
        "ITEM 1A. RISK FACTORS",
        "ITEM 8. FINANCIAL STATEMENTS",
    ]

    # Check table extraction + numeric normalization + table chunk
    table = doc.tables[0]
    assert table.unit_scale == "millions"
    assert table.numeric_rows[1][1] == -214137.0
    table_chunks = [c for c in doc.chunks if c.source_type == "table"]
    assert len(table_chunks) == 1
    assert table_chunks[0].chunk_id == table.table_id
    assert table_chunks[0].confidence == "EXTRACTED"

    # Check OCR chunk
    ocr_chunks = [c for c in doc.chunks if c.source_type == "ocr"]
    assert len(ocr_chunks) == 1
    assert ocr_chunks[0].page == 3
    assert "unqualified" in ocr_chunks[0].content

    # Check Chart VLM chunk MUST be tagged INFERRED
    chart_chunks = [c for c in doc.chunks if c.source_type == "chart_vlm"]
    assert len(chart_chunks) == 1
    assert chart_chunks[0].page == 2
    assert chart_chunks[0].confidence == "INFERRED"
    assert chart_chunks[0].bbox == [72.0, 300.0, 400.0, 500.0]

    # Check JSON cache save + reload round-trip
    cache_file = cache_dir / "aapl_2023_10k.json"
    assert cache_file.exists()
    reloaded = load_cached_document(cache_dir, "aapl_2023_10k")
    assert reloaded == doc
    assert load_cached_document(cache_dir, "does_not_exist") is None


def test_parse_pdf_raises_clear_import_error_when_deps_missing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    real_import = builtins.__import__

    def fake_import(name: str, *args, **kwargs):
        if name in {"fitz", "pdfplumber"}:
            raise ImportError(f"No module named '{name}'")
        return real_import(name, *args, **kwargs)

    monkeypatch.setattr(builtins, "__import__", fake_import)

    with pytest.raises(ImportError, match="pymupdf"):
        parse_pdf(
            tmp_path / "sample.pdf",
            doc_id="sample",
            company="Acme",
            fiscal_year=2023,
        )
