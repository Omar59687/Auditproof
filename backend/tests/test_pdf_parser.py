"""TDD tests for 4-lane PDF ingestion, table extraction, TOC tree, and JSON caching (Milestone 1)."""

from __future__ import annotations

from pathlib import Path

import fitz  # PyMuPDF
import pytest

from auditproof.ingest.models import build_parsed_table
from auditproof.ingest.normalizer import detect_unit_scale
from auditproof.ingest.pdf_parser import (
    RawPage,
    RawTable,
    RawTextBlock,
    _merge_text_blocks,
    parse_extracted_pages,
    parse_pdf,
)


@pytest.mark.parametrize(
    ("label", "scale"),
    [
        ("(in billions of U.S. dollars)", "billions"),
        ("(in millions of dollars)", "millions"),
        ("(IN THOUSANDS OF U.S.\nDOLLARS)", "thousands"),
    ],
)
def test_explicit_dollar_scale_takes_precedence_over_incidental_annual_report_text(
    label: str, scale: str
) -> None:
    assert detect_unit_scale(f"Prior year amounts appear in billions and millions. {label}").value == scale


@pytest.mark.parametrize(
    ("header_fragments", "scale", "caption", "expected"),
    [
        ([], "billions", "Revenue", "billions"),
        (["Fiscal"], "millions", "Revenue", "millions"),
        (["Increase Increase", "(Decrease) (Decrease)", "Fiscal"], "millions", "Revenue", "millions"),
        ([], "millions", "Revenue (in thousands)", "thousands"),
    ],
)
def test_table_scale_falls_back_to_inline_header_rows(
    header_fragments: list[str], scale: str, caption: str, expected: str
) -> None:
    raw_table = RawTable(
        rows=[
            ["Metric", "Percent", "2024", "2023"],
            *[[fragment, "", "", ""] for fragment in header_fragments],
            [f"(in {scale} of U.S. dollars)", "", "", ""],
            ["North America", "2%", "$31", "$30"],
            ["EMEA", "1%", "$23", "$22"],
        ],
        bbox=[10.0, 20.0, 250.0, 100.0],
        caption=caption,
    )
    parsed = parse_extracted_pages(
        [RawPage(page=1, tables=[raw_table])],
        doc_id="filing",
        filename="filing.pdf",
        company="TestCo",
        fiscal_year=2024,
    )

    assert parsed.tables[0].unit_scale == expected
    assert parsed.chunks[0].unit_scale == expected


def _build_sample_10k_pdf(pdf_path: Path) -> None:
    """Create a realistic multi-page SEC 10-K-style digital PDF with text, a table, and bookmarks."""
    doc = fitz.open()

    # Page 1: Item 1A Risk Factors (narrative text)
    p1 = doc.new_page(width=612, height=792)
    p1.insert_text((72, 72), "ITEM 1A. RISK FACTORS", fontsize=14)
    p1.insert_text(
        (72, 110),
        "Supply chain disruptions in Asia could materially impact quarterly shipments.",
        fontsize=11,
    )

    # Page 2: Item 8 Consolidated Statements of Operations (table with $ in millions & negatives)
    p2 = doc.new_page(width=612, height=792)
    p2.insert_text((72, 60), "ITEM 8. FINANCIAL STATEMENTS", fontsize=14)
    p2.insert_text((72, 85), "Consolidated Statements of Operations (in millions)", fontsize=11)

    # Draw a real bordered financial table so pdfplumber detects exact rows/columns
    col_x = [72, 300, 410, 520]
    row_y = [110, 135, 160, 185, 210]
    for y in row_y:
        p2.draw_line((col_x[0], y), (col_x[-1], y))
    for x in col_x:
        p2.draw_line((x, row_y[0]), (x, row_y[-1]))

    rows = [
        ["Line Item", "FY2023", "FY2022"],
        ["Total net sales", "$383,285", "$394,328"],
        ["Cost of sales", "(214,137)", "(223,546)"],
        ["Gross margin", "$169,148", "$170,782"],
    ]
    for r_idx, row in enumerate(rows):
        y_text = row_y[r_idx] + 17
        for c_idx, cell in enumerate(row):
            p2.insert_text((col_x[c_idx] + 6, y_text), cell, fontsize=10)

    # Add PDF TOC bookmarks
    doc.set_toc(
        [
            [1, "Item 1A. Risk Factors", 1],
            [1, "Item 8. Financial Statements", 2],
        ]
    )
    doc.save(pdf_path)
    doc.close()


def test_parse_pdf_extracts_text_tables_units_toc_and_caches_json(tmp_path: Path) -> None:
    pdf_path = tmp_path / "AAPL_FY2023_10K.pdf"
    cache_dir = tmp_path / "parsed"
    _build_sample_10k_pdf(pdf_path)

    parsed = parse_pdf(
        pdf_path,
        doc_id="aapl_2023_10k",
        company="Apple Inc.",
        fiscal_year=2023,
        cache_dir=cache_dir,
    )

    # Document metadata
    assert parsed.doc_id == "aapl_2023_10k"
    assert parsed.company == "Apple Inc."
    assert parsed.fiscal_year == 2023
    assert parsed.page_count == 2

    # TOC tree extracted
    titles = [node.title for node in parsed.toc_nodes]
    assert "Item 1A. Risk Factors" in titles
    assert "Item 8. Financial Statements" in titles

    # Text chunks extracted with page & bbox
    text_chunks = [c for c in parsed.chunks if c.source_type == "text"]
    assert any("Supply chain disruptions" in c.content and c.page == 1 for c in text_chunks)
    assert all(len(c.bbox) == 4 for c in text_chunks)

    # Table extracted with structured rows, unit scale, and normalized negative numbers
    assert len(parsed.tables) == 1
    table = parsed.tables[0]
    assert table.page == 2
    assert table.unit_scale == "millions"
    assert table.headers == ["Line Item", "FY2023", "FY2022"]
    assert table.rows[0] == ["Total net sales", "$383,285", "$394,328"]
    assert table.numeric_rows[1][1] == -214137.0
    assert table.numeric_rows[2][1] == 169148.0
    assert len(table.bbox) == 4

    # Digital pages should NOT trigger unnecessary OCR
    assert parsed.stats.ocr_pages == 0

    # Cached JSON written to disk
    cache_file = cache_dir / "aapl_2023_10k.json"
    assert cache_file.exists()


def test_merge_text_blocks_reduces_fragmentation_and_computes_union_bbox() -> None:
    blocks = [
        RawTextBlock(text="Table of Contents", bbox=[16.0, 7.0, 90.0, 17.0]),
        RawTextBlock(text="FORM 10-K", bbox=[50.0, 40.0, 120.0, 55.0]),
        RawTextBlock(text="OR", bbox=[140.0, 60.0, 160.0, 75.0]),
        RawTextBlock(text="PepsiCo, Inc. annual report summary.", bbox=[40.0, 80.0, 400.0, 110.0]),
    ]
    merged = _merge_text_blocks(blocks, max_chars=1600)
    assert len(merged) == 1
    assert "Table of Contents" not in merged[0].text
    assert merged[0].text == "FORM 10-K\nOR\nPepsiCo, Inc. annual report summary."
    assert merged[0].bbox == [40.0, 40.0, 400.0, 110.0]

    # Respects max_chars and keeps oversized single block intact
    big = "A" * 2000
    chunked = _merge_text_blocks(
        [
            RawTextBlock(text="Intro", bbox=[0.0, 0.0, 10.0, 10.0]),
            RawTextBlock(text=big, bbox=[0.0, 20.0, 500.0, 400.0]),
            RawTextBlock(text="Outro", bbox=[0.0, 410.0, 50.0, 420.0]),
        ],
        max_chars=1600,
    )
    assert [b.text for b in chunked] == ["Intro", big, "Outro"]

    # Keeps "Table of Contents" if it is the only block on the page
    only_toc = _merge_text_blocks(
        [RawTextBlock(text="Table of Contents", bbox=[10.0, 10.0, 100.0, 20.0])]
    )
    assert len(only_toc) == 1
    assert only_toc[0].text == "Table of Contents"

    # parse_extracted_pages uses merged blocks
    doc = parse_extracted_pages(
        [RawPage(page=1, text_blocks=blocks)],
        doc_id="merge_doc",
        filename="merge.pdf",
        company="TestCo",
        fiscal_year=2022,
    )
    assert doc.stats.text_chunks == 1
    assert doc.chunks[0].content == "FORM 10-K\nOR\nPepsiCo, Inc. annual report summary."


def test_build_parsed_table_cleans_sec_currency_and_spacer_columns_and_prepends_caption() -> None:
    # PepsiCo-style SEC table: merged-pair currency/value columns + empty spacer columns
    pepsi_table = build_parsed_table(
        table_id="pep_p62_t1",
        doc_id="pep_2022_10k",
        page=62,
        section="Item 8",
        caption="Consolidated Statement of Income\n(in millions)\n2022 2021 2020",
        raw_rows=[
            ["Net Revenue", "$", "86,392", "", "$", "79,474", "", "$", "70,372"],
            ["Cost of sales", "40,576", None, "", "37,075", None, "", "31,797", None],
            ["Net interest", "(939)", None, "", "(1,863)", None, "", "(1,128)", None],
        ],
        bbox=[16.0, 128.0, 575.0, 404.0],
    )
    assert pepsi_table.headers == ["Net Revenue", "$86,392", "$79,474", "$70,372"]
    assert pepsi_table.rows == [
        ["Cost of sales", "40,576", "37,075", "31,797"],
        ["Net interest", "(939)", "(1,863)", "(1,128)"],
    ]
    assert pepsi_table.numeric_rows == [
        [None, 40576.0, 37075.0, 31797.0],
        [None, -939.0, -1863.0, -1128.0],
    ]
    assert pepsi_table.markdown.startswith(
        "Consolidated Statement of Income\n(in millions)\n2022 2021 2020\n\n| Net Revenue | $86,392 | $79,474 | $70,372 |"
    )

    # Dedicated currency-only column ($, €, £) + empty spacer
    euro_table = build_parsed_table(
        table_id="eu_t1",
        doc_id="eu_doc",
        page=1,
        section="Item 8",
        raw_rows=[
            ["Metric", "", "FY2023", "", "FY2022", "", "FY2021"],
            ["Revenue", "$", "1,250", "€", "980", "£", "870"],
            ["Profit", "$", "(250)", "€", "180", "£", "160"],
        ],
        bbox=[0.0, 0.0, 100.0, 100.0],
    )
    assert euro_table.headers == ["Metric", "FY2023", "FY2022", "FY2021"]
    assert euro_table.rows == [
        ["Revenue", "$1,250", "€980", "£870"],
        ["Profit", "$(250)", "€180", "£160"],
    ]
    assert euro_table.numeric_rows == [
        [None, 1250.0, None, None],
        [None, -250.0, None, None],
    ]


def test_parse_pdf_attaches_table_title_and_year_headers_above_table(tmp_path: Path) -> None:
    pdf_path = tmp_path / "sec_caption.pdf"
    doc = fitz.open()
    page = doc.new_page(width=612, height=792)

    page.insert_text((20, 18), "Table of Contents", fontsize=9)
    page.insert_text((20, 55), "Consolidated Statement of Income", fontsize=11)
    page.insert_text((20, 70), "(in millions except per share amounts)", fontsize=9)
    # Year headers positioned just above the table border (as in SEC 10-Ks)
    page.insert_text((310, 104), "2022", fontsize=9)
    page.insert_text((420, 104), "2021", fontsize=9)

    col_x = [20, 300, 410, 520]
    row_y = [110, 132, 154]
    for y in row_y:
        page.draw_line((col_x[0], y), (col_x[-1], y))
    for x in col_x:
        page.draw_line((x, row_y[0]), (x, row_y[-1]))

    page.insert_text((26, 125), "Net Revenue", fontsize=9)
    page.insert_text((306, 125), "$86,392", fontsize=9)
    page.insert_text((416, 125), "$79,474", fontsize=9)
    page.insert_text((26, 147), "Cost of sales", fontsize=9)
    page.insert_text((306, 147), "40,576", fontsize=9)
    page.insert_text((416, 147), "37,075", fontsize=9)

    doc.save(pdf_path)
    doc.close()

    parsed = parse_pdf(
        pdf_path,
        doc_id="sec_cap",
        company="PepsiCo",
        fiscal_year=2022,
    )
    assert len(parsed.tables) == 1
    table = parsed.tables[0]
    assert "Table of Contents" not in table.caption
    assert "Consolidated Statement of Income" in table.caption
    assert "(in millions except per share amounts)" in table.caption
    assert "2022" in table.caption and "2021" in table.caption
    assert table.markdown.startswith(table.caption + "\n\n")
    assert table.unit_scale == "millions"


def test_parse_pdf_skips_1row_and_1col_underline_fragments_keeps_real_table(tmp_path: Path) -> None:
    pdf_path = tmp_path / "sec_underline_fragments.pdf"
    doc = fitz.open()
    page = doc.new_page(width=612, height=792)

    # 1-row / 1-column bordered box (simulates SEC subtotal underline fragment like | ASSETS |)
    page.draw_rect(fitz.Rect(40, 60, 220, 82))
    page.insert_text((48, 75), "ASSETS", fontsize=10)

    # 1-row / 2-column horizontal box (still < 2 non-empty rows)
    page.draw_line((40, 110), (340, 110))
    page.draw_line((40, 132), (340, 132))
    page.draw_line((40, 110), (40, 132))
    page.draw_line((200, 110), (200, 132))
    page.draw_line((340, 110), (340, 132))
    page.insert_text((48, 125), "Total Current", fontsize=10)
    page.insert_text((208, 125), "$1,500", fontsize=10)

    # Real 3-row / 3-column financial table
    col_x = [40, 240, 360, 480]
    row_y = [180, 205, 230, 255]
    for y in row_y:
        page.draw_line((col_x[0], y), (col_x[-1], y))
    for x in col_x:
        page.draw_line((x, row_y[0]), (x, row_y[-1]))

    rows = [
        ["Line Item", "FY2023", "FY2022"],
        ["Cash and equivalents", "$1,000", "$900"],
        ["Accounts receivable", "$500", "$450"],
    ]
    for r_idx, row in enumerate(rows):
        y_text = row_y[r_idx] + 17
        for c_idx, cell in enumerate(row):
            page.insert_text((col_x[c_idx] + 6, y_text), cell, fontsize=10)

    doc.save(pdf_path)
    doc.close()

    parsed = parse_pdf(
        pdf_path,
        doc_id="frag_doc",
        company="TestCo",
        fiscal_year=2023,
    )

    assert len(parsed.tables) == 1
    assert parsed.tables[0].headers == ["Line Item", "FY2023", "FY2022"]
    assert parsed.tables[0].rows == [
        ["Cash and equivalents", "$1,000", "$900"],
        ["Accounts receivable", "$500", "$450"],
    ]
    # Skipped fragments must stay intact in the page's digital text chunks
    combined_text = "\n".join(c.content for c in parsed.chunks if c.source_type == "text")
    assert "ASSETS" in combined_text
    assert "Total Current" in combined_text
