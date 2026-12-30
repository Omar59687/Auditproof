"""Pydantic v2 data models for 4-lane PDF ingestion and cached documents."""

from __future__ import annotations

import re
from typing import Literal

from pydantic import BaseModel, Field

from auditproof.ingest.normalizer import UnitScale, detect_unit_scale, parse_financial_number

SourceType = Literal["text", "table", "ocr", "chart_vlm"]
ConfidenceTag = Literal["EXTRACTED", "INFERRED", "AMBIGUOUS"]

_WHITESPACE_RE = re.compile(r"\s+")
_CURRENCY_SYMBOLS = frozenset({"$", "€", "£"})
_DASH_OR_EMPTY = frozenset({"", "—", "-", "–"})


class TOCNode(BaseModel):
    """A single node in the hierarchical PageIndex-style document table of contents."""

    node_id: str
    title: str
    level: int
    start_page: int
    end_page: int
    parent_id: str | None = None
    summary: str = ""


class ParsedChunk(BaseModel):
    """An extracted evidence chunk tagged with provenance and confidence."""

    chunk_id: str
    doc_id: str
    page: int
    section: str
    source_type: SourceType
    confidence: ConfidenceTag
    bbox: list[float]
    content: str
    unit_scale: str = "unknown"
    summary: str = ""


class ParsedTable(BaseModel):
    """Structured financial table with normalized numeric values and Markdown view."""

    table_id: str
    doc_id: str
    page: int
    section: str
    caption: str
    unit_scale: str
    headers: list[str]
    rows: list[list[str]]
    numeric_rows: list[list[float | None]]
    markdown: str
    bbox: list[float]


class IngestStats(BaseModel):
    """Summary counters matching docs/API_CONTRACT.md."""

    text_chunks: int
    tables_extracted: int
    ocr_pages: int
    chart_vlm_crops: int
    toc_nodes: int
    ingest_ms: int


class ParsedDocument(BaseModel):
    """Complete cached output for a single ingested PDF document."""

    doc_id: str
    filename: str
    company: str
    fiscal_year: int
    doc_type: str = "10-K"
    page_count: int
    toc_nodes: list[TOCNode] = Field(default_factory=list)
    chunks: list[ParsedChunk] = Field(default_factory=list)
    tables: list[ParsedTable] = Field(default_factory=list)
    stats: IngestStats


def _clean_cell(cell: str | None) -> str:
    if not cell:
        return ""
    return _WHITESPACE_RE.sub(" ", cell).strip()


def _escape_md_cell(cell: str) -> str:
    return _clean_cell(cell).replace("|", "\\|")


def table_to_markdown(headers: list[str], rows: list[list[str]]) -> str:
    """Render headers and rows as a GitHub-Flavored Markdown table."""
    if not headers:
        return ""
    width = len(headers)
    header_line = "| " + " | ".join(_escape_md_cell(h) for h in headers) + " |"
    separator_line = "| " + " | ".join("---" for _ in range(width)) + " |"
    body_lines: list[str] = []
    for row in rows:
        padded = list(row[:width]) + [""] * max(0, width - len(row))
        body_lines.append("| " + " | ".join(_escape_md_cell(c) for c in padded) + " |")
    return "\n".join([header_line, separator_line, *body_lines])


def _clean_sec_columns(rows: list[list[str]]) -> list[list[str]]:
    """Merge standalone ')' and SEC currency-symbol columns, and drop empty spacers."""
    max_cols = max((len(r) for r in rows), default=0)
    if max_cols == 0:
        return rows
    padded = [r + [""] * (max_cols - len(r)) for r in rows]

    # Drop completely empty spacer columns first so adjacent merges see true neighbors.
    non_empty_cols = [col for col in range(max_cols) if any(r[col] for r in padded)]
    if not non_empty_cols:
        return []
    working = [[r[col] for col in non_empty_cols] for r in padded]

    # Pass 1: merge standalone closing-paren ')' columns into preceding unclosed '(' cells.
    width = len(working[0])
    paren_merged: list[list[str]] = [[] for _ in working]
    c = 0
    while c < width:
        if c + 1 < width:
            has_rparen = any(r[c + 1] == ")" for r in working)
            can_merge_paren = has_rparen and all(
                r[c + 1] in ("", ")")
                and (r[c + 1] != ")" or ("(" in r[c] and not r[c].endswith(")")))
                for r in working
            )
            if can_merge_paren:
                for i, r in enumerate(working):
                    if r[c + 1] == ")":
                        paren_merged[i].append(f"{r[c]})")
                    else:
                        paren_merged[i].append(r[c])
                c += 2
                continue
        for i, r in enumerate(working):
            paren_merged[i].append(r[c])
        c += 1

    # Pass 2: merge currency-symbol columns into their following value column,
    # tolerating dashes ('—'/'-'/'–') and blanks in the currency column.
    width = len(paren_merged[0])
    merged: list[list[str]] = [[] for _ in paren_merged]
    c = 0
    while c < width:
        if c + 1 < width:
            has_currency = any(r[c] in _CURRENCY_SYMBOLS for r in paren_merged)
            can_merge = has_currency and all(
                r[c] in _CURRENCY_SYMBOLS
                or r[c] == ""
                or r[c + 1] == ""
                or (r[c] in _DASH_OR_EMPTY and r[c + 1] in _DASH_OR_EMPTY)
                for r in paren_merged
            )
            if can_merge:
                for i, r in enumerate(paren_merged):
                    left, right = r[c], r[c + 1]
                    if left in _CURRENCY_SYMBOLS:
                        merged[i].append(f"{left}{right}")
                    elif left in _DASH_OR_EMPTY and right not in _DASH_OR_EMPTY:
                        merged[i].append(right)
                    else:
                        merged[i].append(left or right)
                c += 2
                continue
        for i, r in enumerate(paren_merged):
            merged[i].append(r[c])
        c += 1

    width = len(merged[0])
    keep_cols = [col for col in range(width) if any(r[col] for r in merged)]
    if not keep_cols:
        return []
    return [[r[col] for col in keep_cols] for r in merged]


def build_parsed_table(
    *,
    table_id: str,
    doc_id: str,
    page: int,
    section: str,
    raw_rows: list[list[str | None]],
    bbox: list[float],
    caption: str = "",
    page_text: str = "",
) -> ParsedTable:
    """Clean raw extracted rows, detect reporting unit scale, and normalize numbers."""
    cleaned_rows = [
        [_clean_cell(cell) for cell in row]
        for row in raw_rows
        if any(_clean_cell(cell) for cell in row)
    ]
    cleaned_rows = _clean_sec_columns(cleaned_rows)

    clean_caption = caption.strip()
    if not cleaned_rows:
        return ParsedTable(
            table_id=table_id,
            doc_id=doc_id,
            page=page,
            section=section,
            caption=clean_caption,
            unit_scale=UnitScale.UNKNOWN.value,
            headers=[],
            rows=[],
            numeric_rows=[],
            markdown="",
            bbox=[float(v) for v in bbox],
        )

    headers = cleaned_rows[0]
    width = len(headers)
    rows = [
        list(row[:width]) + [""] * max(0, width - len(row))
        for row in cleaned_rows[1:]
    ]
    numeric_rows = [[parse_financial_number(cell) for cell in row] for row in rows]

    scale = detect_unit_scale(clean_caption)
    if scale == UnitScale.UNKNOWN:
        scale = detect_unit_scale(" ".join(headers))
    if scale == UnitScale.UNKNOWN:
        scale = detect_unit_scale(page_text)

    markdown = table_to_markdown(headers, rows)
    if clean_caption and markdown:
        markdown = f"{clean_caption}\n\n{markdown}"

    return ParsedTable(
        table_id=table_id,
        doc_id=doc_id,
        page=page,
        section=section,
        caption=clean_caption,
        unit_scale=scale.value,
        headers=headers,
        rows=rows,
        numeric_rows=numeric_rows,
        markdown=markdown,
        bbox=[float(v) for v in bbox],
    )
