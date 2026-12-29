"""Four-lane SEC 10-K PDF parser with conditional OCR, chart VLM hook, TOC tree, and JSON cache."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
import time

from auditproof.ingest.models import (
    IngestStats,
    ParsedChunk,
    ParsedDocument,
    ParsedTable,
    build_parsed_table,
)
from auditproof.ingest.normalizer import detect_unit_scale
from auditproof.ingest.toc_builder import (
    build_toc_from_bookmarks,
    build_toc_from_pages,
    section_for_page,
)

OcrFn = Callable[[int, bytes], str]
ChartVlmFn = Callable[[int, bytes, str], str]


@dataclass(frozen=True)
class RawTextBlock:
    """A single digital text block extracted from a PDF page."""

    text: str
    bbox: list[float]


@dataclass(frozen=True)
class RawTable:
    """A raw table region extracted from a PDF page."""

    rows: list[list[str | None]]
    bbox: list[float]
    caption: str = ""


@dataclass(frozen=True)
class RawChartCrop:
    """A detected chart or embedded figure crop for optional VLM description."""

    bbox: list[float]
    image_bytes: bytes = b""
    label: str = ""


@dataclass(frozen=True)
class RawPage:
    """Library-agnostic representation of one PDF page for offline-testable routing."""

    page: int
    text_blocks: list[RawTextBlock] = field(default_factory=list)
    tables: list[RawTable] = field(default_factory=list)
    chart_crops: list[RawChartCrop] = field(default_factory=list)
    has_images: bool = False
    page_bytes: bytes = b""
    page_width: float = 612.0
    page_height: float = 792.0


_BOILERPLATE_TEXTS = frozenset({"table of contents"})


def _is_boilerplate(text: str) -> bool:
    return text.strip().lower() in _BOILERPLATE_TEXTS


def _merge_text_blocks(
    blocks: list[RawTextBlock], max_chars: int = 1600
) -> list[RawTextBlock]:
    """Merge consecutive text blocks on a page up to max_chars with union bboxes."""
    non_empty = [
        RawTextBlock(text=b.text.strip(), bbox=[float(v) for v in b.bbox])
        for b in blocks
        if b.text.strip()
    ]
    if not non_empty:
        return []

    has_substantive = any(not _is_boilerplate(b.text) for b in non_empty)
    filtered = (
        [b for b in non_empty if not _is_boilerplate(b.text)]
        if has_substantive
        else non_empty
    )

    merged: list[RawTextBlock] = []
    cur_texts: list[str] = []
    cur_len = 0
    cur_bbox: list[float] = []

    for block in filtered:
        text_len = len(block.text)
        if not cur_texts:
            cur_texts = [block.text]
            cur_len = text_len
            cur_bbox = list(block.bbox)
        elif cur_len + 1 + text_len <= max_chars:
            cur_texts.append(block.text)
            cur_len += 1 + text_len
            cur_bbox = [
                min(cur_bbox[0], block.bbox[0]),
                min(cur_bbox[1], block.bbox[1]),
                max(cur_bbox[2], block.bbox[2]),
                max(cur_bbox[3], block.bbox[3]),
            ]
        else:
            merged.append(RawTextBlock(text="\n".join(cur_texts), bbox=cur_bbox))
            cur_texts = [block.text]
            cur_len = text_len
            cur_bbox = list(block.bbox)

    if cur_texts:
        merged.append(RawTextBlock(text="\n".join(cur_texts), bbox=cur_bbox))

    return merged


def _extract_table_caption(
    page_dict: dict,
    table_bbox: list[float],
    *,
    prev_table_y1: float = 0.0,
    max_chars: int = 400,
) -> str:
    """Collect title, unit, and year-header text lines positioned just above a table."""
    lines_above: list[tuple[float, float, str]] = []
    top_y = table_bbox[1]

    for blk in page_dict.get("blocks", []):
        if blk.get("type") != 0:
            continue
        for line in blk.get("lines", []):
            lx0, ly0, _lx1, ly1 = line["bbox"]
            if ly1 > top_y + 2.0 or ly0 < prev_table_y1 - 2.0:
                continue
            raw = "".join(span.get("text", "") for span in line.get("spans", []))
            cleaned = " ".join(raw.split())
            if not cleaned or _is_boilerplate(cleaned):
                continue
            lines_above.append((float(ly0), float(lx0), cleaned))

    if not lines_above:
        return ""

    # Group lines on the same visual baseline (within 4pt), left-to-right
    lines_above.sort(key=lambda item: (item[0], item[1]))
    visual_rows: list[tuple[float, list[tuple[float, str]]]] = []
    for ly0, lx0, text in lines_above:
        if visual_rows and abs(ly0 - visual_rows[-1][0]) <= 4.0:
            visual_rows[-1][1].append((lx0, text))
        else:
            visual_rows.append((ly0, [(lx0, text)]))

    row_texts = [
        " ".join(text for _x, text in sorted(items, key=lambda pair: pair[0]))
        for _y, items in visual_rows
    ]

    # Collect from closest line above the table upward up to max_chars
    selected: list[str] = []
    total_chars = 0
    for row_text in reversed(row_texts):
        added = len(row_text) + (1 if selected else 0)
        if selected and total_chars + added > max_chars:
            break
        selected.append(row_text)
        total_chars += added
    selected.reverse()
    return "\n".join(selected)


def load_cached_document(cache_dir: Path, doc_id: str) -> ParsedDocument | None:
    """Load a previously cached ParsedDocument JSON if present."""
    cache_file = Path(cache_dir) / f"{doc_id}.json"
    if not cache_file.exists():
        return None
    return ParsedDocument.model_validate_json(cache_file.read_text(encoding="utf-8"))


def parse_extracted_pages(
    pages: list[RawPage],
    *,
    doc_id: str,
    filename: str,
    company: str,
    fiscal_year: int,
    doc_type: str = "10-K",
    bookmarks: list[tuple[int, str, int]] | None = None,
    cache_dir: Path | None = None,
    ocr_fn: OcrFn | None = None,
    chart_vlm_fn: ChartVlmFn | None = None,
    min_digital_chars: int = 40,
    ingest_ms: int | None = None,
) -> ParsedDocument:
    """Run 4-lane routing, TOC building, stats accounting, and optional JSON caching."""
    started = time.perf_counter()
    ordered_pages = sorted(pages, key=lambda p: p.page)
    page_count = len(ordered_pages)
    max_page = max((p.page for p in ordered_pages), default=0)

    page_text_map: dict[int, str] = {
        p.page: "\n".join(b.text.strip() for b in p.text_blocks if b.text.strip())
        for p in ordered_pages
    }

    toc_nodes = (
        build_toc_from_bookmarks(bookmarks, page_count=max_page) if bookmarks else []
    )
    if not toc_nodes:
        toc_nodes = build_toc_from_pages(
            [(p.page, page_text_map[p.page]) for p in ordered_pages]
        )

    chunks: list[ParsedChunk] = []
    tables: list[ParsedTable] = []
    text_chunk_count = 0
    ocr_pages = 0
    chart_vlm_crops = 0

    for raw_page in ordered_pages:
        page_num = raw_page.page
        section = section_for_page(toc_nodes, page_num)
        full_page_text = page_text_map[page_num]
        page_scale = detect_unit_scale(full_page_text).value

        # Lane 1: Digital text blocks (merged per page to avoid shattered chunks)
        merged_blocks = _merge_text_blocks(raw_page.text_blocks)
        for idx, block in enumerate(merged_blocks, start=1):
            content = block.text.strip()
            if not content:
                continue
            chunks.append(
                ParsedChunk(
                    chunk_id=f"{doc_id}_p{page_num}_txt_{idx}",
                    doc_id=doc_id,
                    page=page_num,
                    section=section,
                    source_type="text",
                    confidence="EXTRACTED",
                    bbox=[float(v) for v in block.bbox],
                    content=content,
                    unit_scale=page_scale,
                )
            )
            text_chunk_count += 1

        # Lane 2: Structured financial tables with unit & negative normalization
        for idx, raw_table in enumerate(raw_page.tables, start=1):
            table_id = f"{doc_id}_p{page_num}_t{idx}"
            parsed_table = build_parsed_table(
                table_id=table_id,
                doc_id=doc_id,
                page=page_num,
                section=section,
                raw_rows=raw_table.rows,
                bbox=raw_table.bbox,
                caption=raw_table.caption,
                page_text=full_page_text,
            )
            if not parsed_table.headers:
                continue
            tables.append(parsed_table)
            chunks.append(
                ParsedChunk(
                    chunk_id=table_id,
                    doc_id=doc_id,
                    page=page_num,
                    section=section,
                    source_type="table",
                    confidence="EXTRACTED",
                    bbox=parsed_table.bbox,
                    content=parsed_table.markdown,
                    unit_scale=parsed_table.unit_scale,
                )
            )

        # Lane 3: Conditional OCR only on sparse pages without extracted tables
        is_sparse = len(full_page_text.strip()) < min_digital_chars and not raw_page.tables
        if is_sparse and ocr_fn is not None:
            ocr_text = (ocr_fn(page_num, raw_page.page_bytes) or "").strip()
            if ocr_text:
                chunks.append(
                    ParsedChunk(
                        chunk_id=f"{doc_id}_p{page_num}_ocr_1",
                        doc_id=doc_id,
                        page=page_num,
                        section=section,
                        source_type="ocr",
                        confidence="EXTRACTED",
                        bbox=[0.0, 0.0, float(raw_page.page_width), float(raw_page.page_height)],
                        content=ocr_text,
                        unit_scale=detect_unit_scale(ocr_text).value,
                    )
                )
                ocr_pages += 1

        # Lane 4: Chart VLM descriptions (always tagged INFERRED per Chart Honesty rule)
        if chart_vlm_fn is not None:
            for idx, crop in enumerate(raw_page.chart_crops, start=1):
                description = (
                    chart_vlm_fn(page_num, crop.image_bytes, crop.label) or ""
                ).strip()
                if not description:
                    continue
                crop_scale = detect_unit_scale(description).value
                chunks.append(
                    ParsedChunk(
                        chunk_id=f"{doc_id}_p{page_num}_chart_{idx}",
                        doc_id=doc_id,
                        page=page_num,
                        section=section,
                        source_type="chart_vlm",
                        confidence="INFERRED",
                        bbox=[float(v) for v in crop.bbox],
                        content=description,
                        unit_scale=crop_scale if crop_scale != "unknown" else page_scale,
                    )
                )
                chart_vlm_crops += 1

    elapsed_ms = (
        ingest_ms if ingest_ms is not None else int((time.perf_counter() - started) * 1000)
    )
    document = ParsedDocument(
        doc_id=doc_id,
        filename=filename,
        company=company,
        fiscal_year=fiscal_year,
        doc_type=doc_type,
        page_count=page_count,
        toc_nodes=toc_nodes,
        chunks=chunks,
        tables=tables,
        stats=IngestStats(
            text_chunks=text_chunk_count,
            tables_extracted=len(tables),
            ocr_pages=ocr_pages,
            chart_vlm_crops=chart_vlm_crops,
            toc_nodes=len(toc_nodes),
            ingest_ms=elapsed_ms,
        ),
    )

    if cache_dir is not None:
        cache_path = Path(cache_dir)
        cache_path.mkdir(parents=True, exist_ok=True)
        (cache_path / f"{doc_id}.json").write_text(
            document.model_dump_json(indent=2),
            encoding="utf-8",
        )

    return document


def _center_inside_any(bbox: list[float], boxes: list[list[float]]) -> bool:
    cx = (bbox[0] + bbox[2]) / 2.0
    cy = (bbox[1] + bbox[3]) / 2.0
    return any(b[0] <= cx <= b[2] and b[1] <= cy <= b[3] for b in boxes)


def parse_pdf(
    pdf_path: Path,
    *,
    doc_id: str,
    company: str,
    fiscal_year: int,
    doc_type: str = "10-K",
    cache_dir: Path | None = None,
    ocr_fn: OcrFn | None = None,
    chart_vlm_fn: ChartVlmFn | None = None,
) -> ParsedDocument:
    """Parse a PDF file using PyMuPDF and pdfplumber into a cached ParsedDocument."""
    started = time.perf_counter()
    try:
        import fitz  # PyMuPDF
    except ImportError as exc:
        raise ImportError(
            "PDF parsing requires 'pymupdf' (fitz). Install backend dependencies first."
        ) from exc

    try:
        import pdfplumber
    except ImportError as exc:
        raise ImportError(
            "PDF table extraction requires 'pdfplumber'. Install backend dependencies first."
        ) from exc

    path = Path(pdf_path)
    raw_pages: list[RawPage] = []

    with fitz.open(path) as doc, pdfplumber.open(path) as plumber_pdf:
        bookmarks = [
            (int(level), str(title), int(page))
            for level, title, page in doc.get_toc()
        ]

        for page_idx in range(len(doc)):
            page_num = page_idx + 1
            fitz_page = doc[page_idx]
            plumber_page = plumber_pdf.pages[page_idx]
            rect = fitz_page.rect

            # Extract bordered/structured tables via pdfplumber
            found_tables: list[RawTable] = []
            table_bboxes: list[list[float]] = []
            raw_tables = sorted(
                plumber_page.find_tables(), key=lambda t: float(t.bbox[1])
            )
            page_dict = fitz_page.get_text("dict") if raw_tables else {}
            prev_table_y1 = 0.0
            for tbl in raw_tables:
                tbbox = [float(v) for v in tbl.bbox]
                extracted_rows = tbl.extract() or []
                non_empty_rows = [
                    row
                    for row in extracted_rows
                    if any(cell is not None and str(cell).strip() for cell in row)
                ]
                max_non_empty_cols = max(
                    (
                        sum(1 for cell in row if cell is not None and str(cell).strip())
                        for row in non_empty_rows
                    ),
                    default=0,
                )
                if len(non_empty_rows) < 2 or max_non_empty_cols < 2:
                    continue
                caption = _extract_table_caption(
                    page_dict, tbbox, prev_table_y1=prev_table_y1
                )
                found_tables.append(
                    RawTable(rows=extracted_rows, bbox=tbbox, caption=caption)
                )
                table_bboxes.append(tbbox)
                prev_table_y1 = max(prev_table_y1, tbbox[3])

            # Extract digital text blocks outside table bounding boxes
            text_blocks: list[RawTextBlock] = []
            raw_blocks = fitz_page.get_text("blocks")
            for block in raw_blocks:
                x0, y0, x1, y1, text, _block_no, block_type = block
                if block_type != 0:
                    continue
                cleaned = str(text).strip()
                if not cleaned:
                    continue
                bbox = [float(x0), float(y0), float(x1), float(y1)]
                if table_bboxes and _center_inside_any(bbox, table_bboxes):
                    continue
                text_blocks.append(RawTextBlock(text=cleaned, bbox=bbox))

            has_images = bool(fitz_page.get_images())
            total_text_len = sum(len(b.text) for b in text_blocks)
            page_bytes = b""
            if ocr_fn is not None and total_text_len < 40 and not found_tables:
                page_bytes = fitz_page.get_pixmap(dpi=150).tobytes("png")

            chart_crops: list[RawChartCrop] = []
            if chart_vlm_fn is not None and has_images:
                for img_idx, info in enumerate(fitz_page.get_image_info(xrefs=True), start=1):
                    ibbox = info.get("bbox")
                    if not ibbox:
                        continue
                    clip = fitz.Rect(ibbox)
                    if clip.width < 100.0 or clip.height < 100.0:
                        continue
                    crop_bytes = fitz_page.get_pixmap(clip=clip, dpi=150).tobytes("png")
                    chart_crops.append(
                        RawChartCrop(
                            bbox=[float(v) for v in ibbox],
                            image_bytes=crop_bytes,
                            label=f"figure_{img_idx}",
                        )
                    )

            raw_pages.append(
                RawPage(
                    page=page_num,
                    text_blocks=text_blocks,
                    tables=found_tables,
                    chart_crops=chart_crops,
                    has_images=has_images,
                    page_bytes=page_bytes,
                    page_width=float(rect.width),
                    page_height=float(rect.height),
                )
            )

    elapsed_ms = int((time.perf_counter() - started) * 1000)
    return parse_extracted_pages(
        raw_pages,
        doc_id=doc_id,
        filename=path.name,
        company=company,
        fiscal_year=fiscal_year,
        doc_type=doc_type,
        bookmarks=bookmarks,
        cache_dir=cache_dir,
        ocr_fn=ocr_fn,
        chart_vlm_fn=chart_vlm_fn,
        ingest_ms=elapsed_ms,
    )
