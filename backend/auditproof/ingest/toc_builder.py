"""PageIndex-style hierarchical TOC builder for SEC 10-K PDFs."""

from __future__ import annotations

import re

from auditproof.ingest.models import TOCNode

_ITEM_HEADING_RE = re.compile(
    r"^\s*(ITEM\s+\d+[A-Z]?)(?:\s*[.:—–-]\s*(.*))?\s*$",
    re.IGNORECASE,
)
_NOTE_HEADING_RE = re.compile(
    r"^\s*(NOTE\s+\d+)(?:\s*[.:—–-]\s*(.*))?\s*$",
    re.IGNORECASE,
)
_MAX_HEADING_LEN = 120


def build_toc_from_bookmarks(
    bookmarks: list[tuple[int, str, int]],
    page_count: int,
) -> list[TOCNode]:
    """Build hierarchical TOC nodes with parent_id and end_page from PDF bookmarks."""
    valid: list[tuple[int, str, int]] = []
    for level, title, page in bookmarks:
        clean_title = " ".join(str(title).split()).strip()
        if not clean_title:
            continue
        if page < 1 or (page_count > 0 and page > page_count):
            continue
        valid.append((max(1, int(level)), clean_title, int(page)))

    if not valid:
        return []

    nodes: list[TOCNode] = []
    stack: list[tuple[int, str]] = []  # (level, node_id)

    for idx, (level, title, start_page) in enumerate(valid):
        node_id = f"toc_{idx + 1}"
        while stack and stack[-1][0] >= level:
            stack.pop()
        parent_id = stack[-1][1] if stack else None
        stack.append((level, node_id))

        end_page = max(start_page, page_count)
        for next_level, _, next_start in valid[idx + 1 :]:
            if next_level <= level:
                end_page = max(start_page, next_start - 1)
                break

        nodes.append(
            TOCNode(
                node_id=node_id,
                title=title,
                level=level,
                start_page=start_page,
                end_page=end_page,
                parent_id=parent_id,
            )
        )

    return nodes


def build_toc_from_pages(page_texts: list[tuple[int, str]]) -> list[TOCNode]:
    """Fallback SEC 10-K heading detector when a PDF has no embedded bookmarks."""
    if not page_texts:
        return []

    detected: list[tuple[int, str, int]] = []
    seen_on_page: set[tuple[int, str]] = set()
    max_page = max(page for page, _ in page_texts)

    for page, text in sorted(page_texts, key=lambda item: item[0]):
        if not text:
            continue
        for raw_line in text.splitlines():
            line = " ".join(raw_line.split()).strip()
            if not line or len(line) > _MAX_HEADING_LEN:
                continue

            level: int | None = None
            if _ITEM_HEADING_RE.match(line):
                level = 1
            elif _NOTE_HEADING_RE.match(line):
                level = 2

            if level is None:
                continue

            key = (page, line.lower())
            if key in seen_on_page:
                continue
            seen_on_page.add(key)
            detected.append((level, line, page))

    return build_toc_from_bookmarks(detected, page_count=max_page)


def section_for_page(toc_nodes: list[TOCNode], page: int) -> str:
    """Return the deepest matching TOC section title covering the given 1-indexed page."""
    matching = [
        node for node in toc_nodes if node.start_page <= page <= node.end_page
    ]
    if not matching:
        return ""
    best = max(matching, key=lambda n: (n.level, n.start_page))
    return best.title
