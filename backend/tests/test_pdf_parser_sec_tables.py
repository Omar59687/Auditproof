"""TDD tests for borderless SEC 10-K/10-Q table extraction and table/text separation."""

from __future__ import annotations

from pathlib import Path

import fitz  # PyMuPDF

from auditproof.ingest.pdf_parser import (
    RawPage,
    RawTable,
    RawTextBlock,
    _merge_text_blocks,
    parse_extracted_pages,
    parse_pdf,
)


def _draw_shaded_band(page: fitz.Page, x0: float, y0: float, x1: float, y1: float, gray: float) -> None:
    rect = fitz.Rect(x0, y0, x1, y1)
    page.draw_rect(rect, color=None, fill=(gray, gray, gray))


def test_borderless_sec_income_statement_recovers_headers_dollars_and_labels(tmp_path: Path) -> None:
    """Replicates Apple-style shaded-band Statement of Operations with no vertical borders."""
    pdf_path = tmp_path / "sec_borderless_ops.pdf"
    doc = fitz.open()
    page = doc.new_page(width=612, height=792)

    page.insert_text((285, 50), "Apple Inc.", fontsize=10)
    page.insert_text((200, 70), "CONSOLIDATED STATEMENTS OF OPERATIONS", fontsize=11)
    page.insert_text(
        (115, 82),
        "(In millions, except number of shares, which are reflected in thousands, and per-share amounts)",
        fontsize=8,
    )

    # Multi-line column headers above the shaded bands (unshaded!)
    page.insert_text((437, 110), "Years ended", fontsize=8)
    page.insert_text((365, 123), "September 28,", fontsize=8)
    page.insert_text((434, 123), "September 30,", fontsize=8)
    page.insert_text((503, 123), "September 24,", fontsize=8)
    page.insert_text((383, 132), "2024", fontsize=8)
    page.insert_text((452, 132), "2023", fontsize=8)
    page.insert_text((521, 132), "2022", fontsize=8)

    # Unshaded section row right above shaded bands
    page.insert_text((52, 145), "Net sales:", fontsize=9)

    data_rows = [
        ("Products", "$", "294,866", "$", "298,085", "$", "316,199"),
        ("Services", "", "96,169", "", "85,200", "", "78,129"),
        ("Total net sales", "", "391,035", "", "383,285", "", "394,328"),
        ("Gross margin", "", "180,683", "", "169,148", "", "170,782"),
        ("Operating income", "", "123,216", "", "114,301", "", "119,437"),
        ("Other income/(expense), net", "", "269", "", "(565)", "", "(334)"),
        ("Net income", "$", "93,736", "$", "96,995", "$", "99,803"),
        ("Basic", "$", "6.11", "$", "6.16", "$", "6.15"),
        ("Diluted", "", "15,408,095", "", "15,812,547", "", "16,325,819"),
    ]
    col_dollar_x = [362, 431, 500]
    col_right_x = [421, 490, 559]

    y = 148.0
    for idx, (label, d1, v1, d2, v2, d3, v3) in enumerate(data_rows):
        gray = 0.937 if idx % 2 == 0 else 1.0
        _draw_shaded_band(page, 49.5, y, 562.5, y + 14.2, gray)
        baseline = y + 10.5
        page.insert_text((60, baseline), label, fontsize=8.5)
        for dx, rx, d, val in zip(col_dollar_x, col_right_x, (d1, d2, d3), (v1, v2, v3)):
            if d:
                page.insert_text((dx, baseline), d, fontsize=8.5)
            w = fitz.get_text_length(val, fontsize=8.5)
            page.insert_text((rx - w, baseline), val, fontsize=8.5)
        y += 14.2

    # Narrative footnote well below table
    page.insert_text((178, 320), "See accompanying Notes to Consolidated Financial Statements.", fontsize=8.5)

    doc.save(pdf_path)
    doc.close()

    parsed = parse_pdf(pdf_path, doc_id="aapl_ops", company="Apple Inc.", fiscal_year=2024)

    assert len(parsed.tables) == 1
    tbl = parsed.tables[0]
    assert tbl.unit_scale == "millions"
    assert "CONSOLIDATED STATEMENTS OF OPERATIONS" in tbl.caption
    assert len(tbl.headers) == 4
    assert "2024" in tbl.headers[1] and "September 28" in tbl.headers[1]
    assert "2023" in tbl.headers[2] and "September 30" in tbl.headers[2]
    assert "2022" in tbl.headers[3] and "September 24" in tbl.headers[3]

    by_label = {r[0]: (r, tbl.numeric_rows[i]) for i, r in enumerate(tbl.rows)}
    assert by_label["Products"][0] == ["Products", "$294,866", "$298,085", "$316,199"]
    assert by_label["Products"][1] == [None, 294866.0, 298085.0, 316199.0]
    assert by_label["Services"][1] == [None, 96169.0, 85200.0, 78129.0]
    assert by_label["Total net sales"][1] == [None, 391035.0, 383285.0, 394328.0]
    assert by_label["Gross margin"][1] == [None, 180683.0, 169148.0, 170782.0]
    assert by_label["Operating income"][1] == [None, 123216.0, 114301.0, 119437.0]
    assert by_label["Other income/(expense), net"][1] == [None, 269.0, -565.0, -334.0]
    assert by_label["Net income"][1] == [None, 93736.0, 96995.0, 99803.0]
    assert by_label["Basic"][1] == [None, 6.11, 6.16, 6.15]
    assert by_label["Diluted"][1] == [None, 15408095.0, 15812547.0, 16325819.0]

    # Table data rows must NOT leak into digital text chunks
    text_content = "\n".join(c.content for c in parsed.chunks if c.source_type == "text")
    assert "294,866" not in text_content
    assert "391,035" not in text_content
    assert "See accompanying Notes" in text_content


def test_borderless_split_gross_margin_dollar_and_percent_tables(tmp_path: Path) -> None:
    """MD&A page where a % sub-table shares year headers with the $ sub-table above it."""
    pdf_path = tmp_path / "sec_mda_gm.pdf"
    doc = fitz.open()
    page = doc.new_page(width=612, height=792)

    page.insert_text((50, 48), "Gross Margin", fontsize=11)
    page.insert_text(
        (50, 66),
        "Products and Services gross margin and gross margin percentage (dollars in millions):",
        fontsize=8.5,
    )
    page.insert_text((383, 84), "2024", fontsize=8)
    page.insert_text((452, 84), "2023", fontsize=8)
    page.insert_text((521, 84), "2022", fontsize=8)
    page.insert_text((52, 98), "Gross margin:", fontsize=8.5)

    col_dollar_x = [362, 431, 500]
    col_right_x = [421, 490, 559]

    dollar_rows = [
        ("Products", "$", "109,633", "$", "108,803", "$", "114,728"),
        ("Services", "", "71,050", "", "60,345", "", "56,054"),
        ("Total gross margin", "$", "180,683", "$", "169,148", "$", "170,782"),
    ]
    y = 100.3
    for idx, (label, d1, v1, d2, v2, d3, v3) in enumerate(dollar_rows):
        _draw_shaded_band(page, 49.5, y, 562.5, y + 14.2, 0.937 if idx % 2 == 0 else 1.0)
        b = y + 10.5
        page.insert_text((70, b), label, fontsize=8.5)
        for dx, rx, d, val in zip(col_dollar_x, col_right_x, (d1, d2, d3), (v1, v2, v3)):
            if d:
                page.insert_text((dx, b), d, fontsize=8.5)
            page.insert_text((rx - fitz.get_text_length(val, fontsize=8.5), b), val, fontsize=8.5)
        y += 14.2

    page.insert_text((52, 165), "Gross margin percentage:", fontsize=8.5)
    pct_rows = [
        ("Products", "37.2%", "36.5%", "36.3%"),
        ("Services", "73.9%", "70.8%", "71.7%"),
        ("Total gross margin percentage", "46.2%", "44.1%", "43.3%"),
    ]
    y = 168.3
    for idx, (label, v1, v2, v3) in enumerate(pct_rows):
        _draw_shaded_band(page, 49.5, y, 562.5, y + 14.2, 0.937 if idx % 2 == 0 else 1.0)
        b = y + 10.5
        page.insert_text((70, b), label, fontsize=8.5)
        for rx, val in zip(col_right_x, (v1, v2, v3)):
            page.insert_text((rx - fitz.get_text_length(val, fontsize=8.5), b), val, fontsize=8.5)
        y += 14.2

    page.insert_text((50, 240), "Products Gross Margin", fontsize=10)
    page.insert_text((50, 258), "Products gross margin increased during 2024 due to cost savings.", fontsize=8.5)

    doc.save(pdf_path)
    doc.close()

    parsed = parse_pdf(pdf_path, doc_id="aapl_gm", company="Apple Inc.", fiscal_year=2024)

    assert len(parsed.tables) == 2
    dollar_tbl, pct_tbl = parsed.tables

    assert dollar_tbl.unit_scale == "millions"
    assert dollar_tbl.headers[1:] == ["2024", "2023", "2022"]
    assert dollar_tbl.rows[0] == ["Products", "$109,633", "$108,803", "$114,728"]
    assert dollar_tbl.rows[2] == ["Total gross margin", "$180,683", "$169,148", "$170,782"]

    assert pct_tbl.headers[1:] == ["2024", "2023", "2022"]
    assert pct_tbl.rows[0] == ["Products", "37.2%", "36.5%", "36.3%"]
    assert pct_tbl.rows[1] == ["Services", "73.9%", "70.8%", "71.7%"]
    assert pct_tbl.rows[2] == ["Total gross margin percentage", "46.2%", "44.1%", "43.3%"]

    # Ensure zero word slicing and no duplicate table numbers in text chunks
    text_content = "\n".join(c.content for c in parsed.chunks if c.source_type == "text")
    assert "37.2%" not in text_content
    assert "109,633" not in text_content
    assert "Products gross margin increased" in text_content


def test_borderless_captures_unshaded_top_row_and_split_percent_change_cols(tmp_path: Path) -> None:
    """Operating expenses / net sales style table with unshaded row 1 and '5 %' / '(1) %' tokens."""
    pdf_path = tmp_path / "sec_opex.pdf"
    doc = fitz.open()
    page = doc.new_page(width=612, height=792)

    page.insert_text((50, 60), "Operating expenses for 2024, 2023 and 2022 were as follows (dollars in millions):", fontsize=8.5)
    # 5 columns: 2024, Change, 2023, Change, 2022
    page.insert_text((288, 82), "2024", fontsize=8)
    page.insert_text((341, 82), "Change", fontsize=8)
    page.insert_text((406, 82), "2023", fontsize=8)
    page.insert_text((459, 82), "Change", fontsize=8)
    page.insert_text((524, 82), "2022", fontsize=8)

    # Row 0 (UNSHADED top data row!)
    page.insert_text((52, 96), "Research and development", fontsize=8.5)
    page.insert_text((270, 96), "$", fontsize=8.5)
    page.insert_text((288, 96), "31,370", fontsize=8.5)
    page.insert_text((364, 96), "5", fontsize=8.5)
    page.insert_text((372, 96), "%", fontsize=8.5)
    page.insert_text((387, 96), "$", fontsize=8.5)
    page.insert_text((406, 96), "29,915", fontsize=8.5)
    page.insert_text((477, 96), "14", fontsize=8.5)
    page.insert_text((490, 96), "%", fontsize=8.5)
    page.insert_text((505, 96), "$", fontsize=8.5)
    page.insert_text((523, 96), "26,251", fontsize=8.5)

    # Shaded row 1 (only 3 columns populated, aligned to year columns!)
    _draw_shaded_band(page, 49.5, 102.0, 562.5, 116.2, 0.937)
    page.insert_text((70, 112.5), "Percentage of total net sales", fontsize=8.5)
    page.insert_text((302, 112.5), "8%", fontsize=8.5)
    page.insert_text((420, 112.5), "8%", fontsize=8.5)
    page.insert_text((538, 112.5), "7%", fontsize=8.5)

    # White band row 2
    _draw_shaded_band(page, 49.5, 116.2, 562.5, 134.2, 1.0)
    page.insert_text((52, 128.5), "Selling, general and administrative", fontsize=8.5)
    page.insert_text((270, 128.5), "$", fontsize=8.5)
    page.insert_text((288, 128.5), "26,097", fontsize=8.5)
    page.insert_text((364, 128.5), "5", fontsize=8.5)
    page.insert_text((372, 128.5), "%", fontsize=8.5)
    page.insert_text((387, 128.5), "$", fontsize=8.5)
    page.insert_text((406, 128.5), "24,932", fontsize=8.5)
    page.insert_text((479, 128.5), "(1)", fontsize=8.5)
    page.insert_text((490, 128.5), "%", fontsize=8.5)
    page.insert_text((505, 128.5), "$", fontsize=8.5)
    page.insert_text((523, 128.5), "25,094", fontsize=8.5)

    # Shaded row 3
    _draw_shaded_band(page, 49.5, 134.2, 562.5, 148.5, 0.937)
    page.insert_text((70, 144.5), "Percentage of total net sales", fontsize=8.5)
    page.insert_text((302, 144.5), "7%", fontsize=8.5)
    page.insert_text((420, 144.5), "7%", fontsize=8.5)
    page.insert_text((538, 144.5), "6%", fontsize=8.5)

    doc.save(pdf_path)
    doc.close()

    parsed = parse_pdf(pdf_path, doc_id="aapl_opex", company="Apple Inc.", fiscal_year=2024)

    assert len(parsed.tables) == 1
    tbl = parsed.tables[0]
    assert tbl.unit_scale == "millions"
    assert tbl.headers[1:] == ["2024", "Change", "2023", "Change", "2022"]
    by_label_rows = [r for r in tbl.rows if r[0]]
    assert by_label_rows[0] == [
        "Research and development",
        "$31,370",
        "5%",
        "$29,915",
        "14%",
        "$26,251",
    ]
    assert by_label_rows[1] == ["Percentage of total net sales", "8%", "", "8%", "", "7%"]
    assert by_label_rows[2] == [
        "Selling, general and administrative",
        "$26,097",
        "5%",
        "$24,932",
        "(1)%",
        "$25,094",
    ]


def test_merge_text_blocks_splits_on_large_vertical_gap_and_intervening_table() -> None:
    # Close blocks still merge (no shattering)
    close_blocks = [
        RawTextBlock(text="Heading", bbox=[50.0, 40.0, 200.0, 55.0]),
        RawTextBlock(text="Paragraph line one.", bbox=[50.0, 62.0, 400.0, 78.0]),
    ]
    assert len(_merge_text_blocks(close_blocks, max_chars=1600)) == 1

    # Distinct sections separated by a large gap stay separate with tight bboxes
    spaced_blocks = [
        RawTextBlock(text="Top heading", bbox=[50.0, 40.0, 200.0, 55.0]),
        RawTextBlock(text="Lower section", bbox=[50.0, 140.0, 220.0, 155.0]),
    ]
    merged_spaced = _merge_text_blocks(spaced_blocks, max_chars=1600)
    assert len(merged_spaced) == 2
    assert merged_spaced[0].bbox == [50.0, 40.0, 200.0, 55.0]
    assert merged_spaced[1].bbox == [50.0, 140.0, 220.0, 155.0]

    # Table lying vertically between two text blocks prevents a giant union bbox spanning the table
    doc = parse_extracted_pages(
        [
            RawPage(
                page=1,
                text_blocks=[
                    RawTextBlock(text="Gross Margin", bbox=[50.0, 40.0, 180.0, 55.0]),
                    RawTextBlock(text="Discussion after table.", bbox=[50.0, 220.0, 300.0, 235.0]),
                ],
                tables=[
                    RawTable(
                        rows=[["Metric", "2024"], ["Products", "109,633"]],
                        bbox=[49.5, 75.0, 562.5, 210.0],
                    )
                ],
            )
        ],
        doc_id="split_doc",
        filename="split.pdf",
        company="TestCo",
        fiscal_year=2024,
    )
    txt_chunks = [c for c in doc.chunks if c.source_type == "text"]
    assert len(txt_chunks) == 2
    assert txt_chunks[0].bbox[3] < 75.0
    assert txt_chunks[1].bbox[1] > 210.0


def test_prose_split_table_filter_rejects_mid_word_prose_but_keeps_real_tables() -> None:
    from auditproof.ingest.pdf_parser import _is_prose_split_table

    # Fake MFIC-style bordered prose sliced mid-word and mid-number
    prose_rows = [
        [
            "During the year ended December 31, 2025, we invested $1",
            ".3 billion across 54 new and 156 existing portfolio companies,",
        ],
        [
            "primarily through a combination of primary and secondary de",
            "bt investments. This compares to $1.6 billion across 167 new and",
        ],
        [
            "December 31, 2025 totaled $1.1 billion versus $0.9 billion d",
            "uring the year ended December 31, 2024. The weighted average",
        ],
    ]
    assert _is_prose_split_table(prose_rows) is True

    # Real multi-column financial statement table must NEVER be rejected
    financial_rows = [
        ["Metric", "2025", "2024"],
        ["Investments sold during the year ended December 31", "$(111.1)", "$(271.5)"],
        ["Investments repaid during the year ended December 31", "(972.6)", "(657.5)"],
        ["Total investments sold or repaid", "$(1,083.7)", "$(929.0)"],
    ]
    assert _is_prose_split_table(financial_rows) is False

    # Real 2-column TOC / glossary table with short left labels must NEVER be rejected
    glossary_rows = [
        ["Term", "Definition"],
        ["Maturity", "weighted average remaining term of 3.2 years across all senior loans."],
        ["Collateral", "first lien security interest on substantially all borrower assets."],
    ]
    assert _is_prose_split_table(glossary_rows) is False

    # MFIC short-column prose-split fake table (multi-row, page 96 shape)
    mfic_short_rows = [
        ["Manageme", "", "nt is respons", "ible for", "establishi", "", "ng and mai", "ntaining ad"],
        ["performing", "", "an assessme", "nt of the", "effectiven", "", "ess of intern", "al control"],
        ["reporting a", "", "nd the prepar", "ation of f", "inancial s", "", "tatements fo", "r external p"],
    ]
    assert _is_prose_split_table(mfic_short_rows) is True

    # 1-2 row short-column prose-split table with >= 2 mid-word splits
    one_row_prose = [
        ["Management h", "as evaluated", "subsequen", "t event", "s through t", "he date"],
    ]
    assert _is_prose_split_table(one_row_prose) is True

    # Whole-word split header/table must NEVER be rejected
    whole_word_rows = [
        ["Total", "cost", "of", "revenues"],
        ["Products", "$100", "$200", "$300"],
        ["Services", "$50", "$60", "$70"],
    ]
    assert _is_prose_split_table(whole_word_rows) is False


def test_clean_sec_columns_merges_closing_paren_and_tolerates_dashes_in_currency_cols() -> None:
    from auditproof.ingest.models import _clean_sec_columns

    raw = [
        ["", "Year Ended December 31,", "", "", "", "", "", "", "", ""],
        ["", "2025", "", "", "2024", "", "", "2023", "", ""],
        ["Total Investment Income", "$", "320,875", "", "$", "301,782", "", "$", "276,522", ""],
        ["Expense reimbursements", "", "(1,477", ")", "", "(769", ")", "", "(1,306", ")"],
        ["Extinguishment of debt", "", "(3,406", ")", "—", "", "", "—", "", ""],
    ]
    cleaned = _clean_sec_columns(raw)
    assert len(cleaned[0]) == 4
    assert cleaned[2] == ["Total Investment Income", "$320,875", "$301,782", "$276,522"]
    assert cleaned[3] == ["Expense reimbursements", "(1,477)", "(769)", "(1,306)"]
    assert cleaned[4] == ["Extinguishment of debt", "(3,406)", "—", "—"]


def test_bordered_sec_statement_recovers_caption_line_years(tmp_path: Path) -> None:
    """Bordered SEC Operations table with blank headers[1:] and aligned years in caption."""
    pdf_path = tmp_path / "tsla_bordered_ops.pdf"
    doc = fitz.open()
    page = doc.new_page(width=612, height=792)

    page.insert_text((250, 50), "Tesla, Inc.", fontsize=10)
    page.insert_text((195, 66), "Consolidated Statements of Operations", fontsize=10)
    page.insert_text((210, 80), "(in millions, except per share data)", fontsize=8.5)
    page.insert_text((360, 96), "Year Ended December 31,", fontsize=8.5)
    page.insert_text((335, 110), "2025", fontsize=8.5)
    page.insert_text((425, 110), "2024", fontsize=8.5)
    page.insert_text((515, 110), "2023", fontsize=8.5)

    # Draw bordered grid starting at y=120 with headers=['Revenues', '', '', '']
    xs = [50, 300, 390, 480, 560]
    ys = [120, 140, 160, 180, 200]
    for y in ys:
        page.draw_line((xs[0], y), (xs[-1], y), color=(0, 0, 0), width=0.5)
    for x in xs:
        page.draw_line((x, ys[0]), (x, ys[-1]), color=(0, 0, 0), width=0.5)

    table_data = [
        ("Revenues", "", "", ""),
        ("Automotive sales", "$65,821", "$72,480", "$78,509"),
        ("Total revenues", "94,827", "97,690", "96,773"),
        ("Net income", "3,855", "7,153", "14,974"),
    ]
    for r_idx, row in enumerate(table_data):
        baseline = ys[r_idx] + 13
        for c_idx, val in enumerate(row):
            if val:
                page.insert_text((xs[c_idx] + 6, baseline), val, fontsize=8.5)

    doc.save(pdf_path)
    doc.close()

    parsed = parse_pdf(pdf_path, doc_id="tsla_ops_test", company="Tesla", fiscal_year=2025)
    assert len(parsed.tables) == 1
    tbl = parsed.tables[0]
    assert tbl.headers == ["", "2025", "2024", "2023"]
    by_label = {r[0]: tbl.numeric_rows[i] for i, r in enumerate(tbl.rows)}
    assert by_label["Total revenues"] == [None, 94827.0, 97690.0, 96773.0]
    assert by_label["Net income"] == [None, 3855.0, 7153.0, 14974.0]
