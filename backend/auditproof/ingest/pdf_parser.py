"""Four-lane SEC 10-K PDF parser with conditional OCR, chart VLM hook, TOC tree, and JSON cache."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
import re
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

# Borderless SEC table extraction patterns (stdlib only)
_CURRENCY_SYMBOLS = frozenset({"$", "€", "£"})
_VALUE_CORE_RE = re.compile(r"^(?:[$€£])?\(?\d[\d,]*(?:\.\d+)?\)?%?$")
_NUM_NO_CURRENCY_RE = re.compile(r"^\(?\d[\d,]*(?:\.\d+)?\)?%?$")
_RANGE_JOINERS = frozenset({"–", "—", "-"})
_DASH_TOKEN_RE = re.compile(r"^[—–-]%?$")
_YEAR_TOKEN_RE = re.compile(r"^(?:FY\s*)?(?:19|20)\d{2}[,]?$", re.IGNORECASE)
_DAY_COMMA_RE = re.compile(r"^\d{1,2},$")
_MONTH_NAME_RE = re.compile(
    r"^(?:jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|jun(?:e)?|jul(?:y)?|"
    r"aug(?:ust)?|sep(?:t(?:ember)?)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)\.?$",
    re.IGNORECASE,
)
_SPANNING_HEADER_RE = re.compile(
    r"^(?:(?:years?|months?|weeks?|quarters?|periods?|fiscal\s+years?|three\s+months?|"
    r"six\s+months?|nine\s+months?|twelve\s+months?)\s+ended|as\s+of|ended|for\s+the\s+years?\s+ended|"
    r"dollar\s+change|percent\s+change|%\s*change)\s*:?$",
    re.IGNORECASE,
)
_HEADER_WORD_RE = re.compile(
    r"^(?:change|years?|ended|as|of|total|period|fy|q[1-4]|amount|shares?|months?|"
    r"three|six|nine|twelve|weeks?|%|\$|date|maturity|maturities|rate|rates|interest|"
    r"weighted|average|effective|carrying|fair|value|gross|net|cost|percent|percentage|"
    r"high|low|closing|price|balance|beginning|ending|prior|current|prior-year|"
    r"yoy|bps|basis|points|in|millions|thousands|billions|page|number|"
    r"operating|finance|lease|leases|assets|liabilities|calendar|plans|programs)$",
    re.IGNORECASE,
)
_MERGED_CELL_VALUE_RE = re.compile(
    r"(?:[$€£]\s*\(?[\d,]+(?:\.\d+)?\)?%?|\(\d[\d,]*(?:\.\d+)?\)%?|"
    r"\d[\d,]*\.\d+%?|\d+%|\d{1,3}(?:,\d{3})+)"
)
_LABEL_PLUS_TRAILING_NUM_RE = re.compile(
    r"[A-Za-z].*\s+(?:[$€£]\s*\(?[\d,]+(?:\.\d+)?\)?%?|\(\d[\d,]*(?:\.\d+)?\)%?|"
    r"\d[\d,]*\.\d+%?|\d+%|\d{1,3}(?:,\d{3})+)\s*$"
)
_NON_VALUE_PROSE_END_RE = re.compile(
    r"\b(?:item|note|section|part|page|exhibit|form)\s+\d+$", re.IGNORECASE
)
_SCALE_HINT_LINE_RE = re.compile(
    r"\(\s*(?:dollars\s+)?in\s+(?:millions|thousands|billions)", re.IGNORECASE
)


@dataclass
class _WordToken:
    text: str
    x0: float
    x1: float
    top: float
    bottom: float

    @property
    def xc(self) -> float:
        return (self.x0 + self.x1) / 2.0


@dataclass(frozen=True)
class _ColBand:
    rx: float
    min_x0: float
    max_x1: float
    left_bound: float
    center: float


def _is_boilerplate(text: str) -> bool:
    return text.strip().lower() in _BOILERPLATE_TEXTS


def _line_y_span(line: list[_WordToken]) -> tuple[float, float]:
    return min(w.top for w in line), max(w.bottom for w in line)


def _line_text(line: list[_WordToken]) -> str:
    return " ".join(w.text for w in line).strip()


def _has_merged_numeric_cells(rows: list[list[str | None]]) -> bool:
    """Return True if pdfplumber collapsed multiple financial values or label+value into a cell."""
    for row in rows:
        for cell in row:
            if not cell:
                continue
            s = " ".join(str(cell).split())
            if not s or len(s) > 120:
                continue
            if len(_MERGED_CELL_VALUE_RE.findall(s)) >= 2:
                return True
            if _LABEL_PLUS_TRAILING_NUM_RE.search(s) and not _NON_VALUE_PROSE_END_RE.search(s):
                return True
    return False


def _group_words_into_lines(
    raw_words: list[dict], top_tol: float = 3.0
) -> list[list[_WordToken]]:
    """Group pdfplumber word dicts into visual horizontal lines sorted top-to-bottom, left-to-right."""
    if not raw_words:
        return []
    tokens = [
        _WordToken(
            text=str(w["text"]).strip(),
            x0=float(w["x0"]),
            x1=float(w["x1"]),
            top=float(w["top"]),
            bottom=float(w["bottom"]),
        )
        for w in raw_words
        if str(w.get("text", "")).strip()
    ]
    if not tokens:
        return []
    tokens.sort(key=lambda w: (w.top, w.x0))
    grouped: list[tuple[float, list[_WordToken]]] = []
    for tok in tokens:
        if grouped and abs(tok.top - grouped[-1][0]) <= top_tol:
            grouped[-1][1].append(tok)
        else:
            grouped.append((tok.top, [tok]))
    lines: list[list[_WordToken]] = []
    for _top, ws in grouped:
        ws.sort(key=lambda w: w.x0)
        lines.append(_merge_line_tokens(ws))
    return lines


def _is_value_like(text: str) -> bool:
    return bool(_VALUE_CORE_RE.match(text))


def _is_value_or_dash(text: str) -> bool:
    return bool(_VALUE_CORE_RE.match(text) or _DASH_TOKEN_RE.match(text))


def _merge_line_tokens(line: list[_WordToken]) -> list[_WordToken]:
    """Attach standalone $, (, ), and % tokens cleanly to their adjacent financial value."""
    out: list[_WordToken] = []
    i = 0
    n = len(line)
    while i < n:
        cur = line[i]
        # 1. Currency prefix + optional '(' + number + optional ')' (gap up to 90pt for wide SEC cols like Costco '$      59,268')
        if cur.text in _CURRENCY_SYMBOLS and i + 1 < n:
            nxt = line[i + 1]
            gap = nxt.x0 - cur.x1
            if gap <= 90.0:
                if nxt.text == "(" and i + 2 < n and _NUM_NO_CURRENCY_RE.match(line[i + 2].text):
                    num = line[i + 2]
                    if i + 3 < n and line[i + 3].text == ")" and line[i + 3].x0 - num.x1 <= 6.0:
                        end = line[i + 3]
                        out.append(
                            _WordToken(
                                f"{cur.text}({num.text})",
                                cur.x0,
                                end.x1,
                                min(cur.top, num.top, end.top),
                                max(cur.bottom, num.bottom, end.bottom),
                            )
                        )
                        i += 4
                        continue
                    out.append(
                        _WordToken(
                            f"{cur.text}({num.text}",
                            cur.x0,
                            num.x1,
                            min(cur.top, num.top),
                            max(cur.bottom, num.bottom),
                        )
                    )
                    i += 3
                    continue
                if _NUM_NO_CURRENCY_RE.match(nxt.text) or _DASH_TOKEN_RE.match(nxt.text):
                    out.append(
                        _WordToken(
                            f"{cur.text}{nxt.text}",
                            cur.x0,
                            nxt.x1,
                            min(cur.top, nxt.top),
                            max(cur.bottom, nxt.bottom),
                        )
                    )
                    i += 2
                    continue

        # 2. Standalone '(' + number (+ optional ')')
        if cur.text == "(" and i + 1 < n and _NUM_NO_CURRENCY_RE.match(line[i + 1].text):
            nxt = line[i + 1]
            if nxt.x0 - cur.x1 <= 6.0:
                if i + 2 < n and line[i + 2].text == ")" and line[i + 2].x0 - nxt.x1 <= 6.0:
                    end = line[i + 2]
                    out.append(
                        _WordToken(
                            f"({nxt.text})",
                            cur.x0,
                            end.x1,
                            min(cur.top, nxt.top, end.top),
                            max(cur.bottom, nxt.bottom, end.bottom),
                        )
                    )
                    i += 3
                    continue
                out.append(
                    _WordToken(
                        f"({nxt.text}",
                        cur.x0,
                        nxt.x1,
                        min(cur.top, nxt.top),
                        max(cur.bottom, nxt.bottom),
                    )
                )
                i += 2
                continue

        # 3. Trailing ')' attached to unclosed '(1,234'
        if cur.text == ")" and out and out[-1].text.startswith(("(", "$(", "€(", "£(")) and not out[-1].text.endswith(")"):
            if cur.x0 - out[-1].x1 <= 6.0:
                prev = out.pop()
                out.append(
                    _WordToken(
                        f"{prev.text})",
                        prev.x0,
                        cur.x1,
                        min(prev.top, cur.top),
                        max(prev.bottom, cur.bottom),
                    )
                )
                i += 1
                continue

        # 4. Trailing '%' attached to number, paren number, or dash (e.g. '5 %', '(1) %', '— %')
        if cur.text == "%" and out and _is_value_or_dash(out[-1].text) and not out[-1].text.endswith("%"):
            if cur.x0 - out[-1].x1 <= 14.0:
                prev = out.pop()
                out.append(
                    _WordToken(
                        f"{prev.text}%",
                        prev.x0,
                        cur.x1,
                        min(prev.top, cur.top),
                        max(prev.bottom, cur.bottom),
                    )
                )
                i += 1
                continue

        out.append(cur)
        i += 1
    return out


def _is_alpha_word(text: str) -> bool:
    return any(ch.isalpha() for ch in text)


def _median(vals: list[float]) -> float:
    s = sorted(vals)
    mid = len(s) // 2
    if len(s) % 2 == 1:
        return s[mid]
    return (s[mid - 1] + s[mid]) / 2.0


def _discover_value_columns(
    body_lines: list[list[_WordToken]],
    table_x0: float,
    *,
    x1_tol: float = 20.0,
) -> list[_ColBand]:
    """Cluster right-aligned financial value columns by x1 across body rows."""
    candidates: list[tuple[int, _WordToken]] = []
    for line_idx, line in enumerate(body_lines):
        for tok_idx, tok in enumerate(line):
            if not _is_value_like(tok.text):
                continue
            # Skip leftmost label-edge token (e.g. '2026' in a maturity schedule)
            if tok_idx == 0 and len(line) >= 2 and tok.x0 <= table_x0 + 35.0:
                continue
            # Skip numbers embedded inside left-hand text phrases (e.g. '90 days', '5 years')
            if tok_idx + 1 < len(line):
                nxt = line[tok_idx + 1]
                if _is_alpha_word(nxt.text) and (nxt.x0 - tok.x1) <= 15.0:
                    continue
            candidates.append((line_idx, tok))

    if not candidates:
        return []

    # Sort right-to-left by x1 and cluster greedily within x1_tol
    candidates.sort(key=lambda item: item[1].x1, reverse=True)
    clusters: list[list[tuple[int, _WordToken]]] = []
    for line_idx, tok in candidates:
        placed = False
        for cl in clusters:
            anchor = _median([t.x1 for _, t in cl])
            if abs(tok.x1 - anchor) <= x1_tol:
                cl.append((line_idx, tok))
                placed = True
                break
        if not placed:
            clusters.append([(line_idx, tok)])

    # Require at least 2 distinct rows supporting a column (unless body has only 1 value-bearing row)
    distinct_value_rows = {li for li, _ in candidates}
    min_support = 2 if len(distinct_value_rows) >= 2 else 1
    surviving = [
        cl for cl in clusters if len({li for li, _ in cl}) >= min_support
    ]
    if not surviving:
        return []

    # Sort left-to-right by cluster median x1
    surviving.sort(key=lambda cl: _median([t.x1 for _, t in cl]))

    raw_stats: list[tuple[float, float, float, float]] = []
    for cl in surviving:
        x1s = [t.x1 for _, t in cl]
        x0s = [t.x0 for _, t in cl]
        rx = _median(x1s)
        min_x0 = min(x0s)
        max_x1 = max(x1s)
        # Center of typical un-prefixed numeric tokens aligns better with centered column headers
        unprefixed = [t for _, t in cl if t.text[0] not in _CURRENCY_SYMBOLS]
        center_tokens = unprefixed if unprefixed else [t for _, t in cl]
        center = _median([t.xc for t in center_tokens])
        raw_stats.append((rx, min_x0, max_x1, center))

    bands: list[_ColBand] = []
    for idx, (rx, min_x0, max_x1, center) in enumerate(raw_stats):
        if idx == 0:
            left_bound = min_x0 - 12.0
        else:
            prev_max_x1 = raw_stats[idx - 1][2]
            left_bound = (prev_max_x1 + min_x0) / 2.0
        bands.append(
            _ColBand(
                rx=rx,
                min_x0=min_x0,
                max_x1=max_x1,
                left_bound=left_bound,
                center=center,
            )
        )
    return bands


def _assign_value_col(tok: _WordToken, bands: list[_ColBand], taken: set[int]) -> int | None:
    """Find the best unused column index matching a right-aligned value token."""
    best_idx: int | None = None
    best_dist = float("inf")
    for idx, band in enumerate(bands):
        if idx in taken:
            continue
        dist = abs(tok.x1 - band.rx)
        if dist <= 24.0 and dist < best_dist:
            best_dist = dist
            best_idx = idx
    return best_idx


def _parse_body_line(line: list[_WordToken], bands: list[_ColBand]) -> list[str]:
    """Split a visual line right-to-left into [label, col1, col2, ...] without slicing words."""
    num_cols = len(bands)
    cells = [""] * num_cols
    taken: set[int] = set()

    split_at = len(line)
    for idx in range(len(line) - 1, -1, -1):
        tok = line[idx]
        if tok.text in _CURRENCY_SYMBOLS:
            # Skip unattached standalone currency glyphs between value columns
            if taken:
                split_at = idx
                continue
            break
        if not _is_value_or_dash(tok.text):
            break
        col_idx = _assign_value_col(tok, bands, taken)
        if col_idx is None:
            break
        cells[col_idx] = tok.text
        taken.add(col_idx)
        split_at = idx

    label = " ".join(t.text for t in line[:split_at]).strip()
    return [label, *cells]


def _is_header_token(text: str) -> bool:
    if _YEAR_TOKEN_RE.match(text) or _MONTH_NAME_RE.match(text) or _DAY_COMMA_RE.match(text):
        return True
    cleaned = text.strip(",.:;()/%$").lower()
    if not cleaned:
        return False
    return bool(_HEADER_WORD_RE.match(cleaned))


def _line_matches_header(line: list[_WordToken], bands: list[_ColBand]) -> bool:
    """Return True if line is a column header row (e.g. '2024 2023 2022', 'September 28, ...', 'Change')."""
    if not line or not bands:
        return False
    full_text = _line_text(line)
    first_val_left = bands[0].left_bound
    val_tokens = [t for t in line if t.x1 >= first_val_left]
    left_tokens = [t for t in line if t.x1 < first_val_left]

    if not val_tokens:
        return False
    has_year_or_month = any(
        _YEAR_TOKEN_RE.match(t.text) or _MONTH_NAME_RE.match(t.text) for t in val_tokens
    )
    if _SCALE_HINT_LINE_RE.search(full_text) and not has_year_or_month:
        return False
    # Prose intro sentences run across the page with many non-header words; allow longer
    # left-hand descriptive column headers when the right-hand tokens are actual years/months.
    max_left = 10 if has_year_or_month else 4
    if len(left_tokens) > max_left:
        return False
    if len(val_tokens) >= 1 and all(_is_header_token(t.text) for t in val_tokens):
        # Avoid mistaking a single word like 'total' inside a short label sentence
        if len(left_tokens) > 0 and not (
            has_year_or_month or any(t.text.lower() == "change" for t in val_tokens)
        ):
            return False
        return True
    return False


def _is_spanning_header_line(line: list[_WordToken], bands: list[_ColBand]) -> bool:
    if not line or not bands:
        return False
    if line[0].x0 < bands[0].left_bound - 25.0:
        return False
    return bool(_SPANNING_HEADER_RE.match(_line_text(line)))


def _is_unshaded_data_line(line: list[_WordToken], bands: list[_ColBand]) -> bool:
    """Detect an unshaded top data row (e.g. 'iPhone $201,183 —% ...' or 'R&D $31,370 ...')."""
    if not line or not bands:
        return False
    parsed = _parse_body_line(line, bands)
    values = [v for v in parsed[1:] if v]
    if len(values) < min(2, len(bands)):
        return False
    # Exclude pure year/date header rows
    if all(_YEAR_TOKEN_RE.match(v) for v in values):
        return False
    return True


def _is_section_label_line(line: list[_WordToken], bands: list[_ColBand]) -> bool:
    """Detect label-only table subheaders like 'Net sales:' or 'Gross margin percentage:'."""
    if not line or not bands:
        return False
    text = _line_text(line)
    if len(text) > 70:
        return False
    if any(t.x1 >= bands[0].left_bound and _is_value_like(t.text) for t in line):
        return False
    return text.endswith(":") or (text.isupper() and len(text.split()) <= 4)


def _group_header_fragments(
    tokens: list[_WordToken], bands: list[_ColBand], max_gap: float = 14.0
) -> list[_WordToken]:
    """Combine adjacent tokens on a header line (e.g. 'September' + '28,') without crossing columns."""
    if not tokens:
        return []
    col_mids = [
        (bands[i].max_x1 + bands[i + 1].min_x0) / 2.0 for i in range(len(bands) - 1)
    ]

    def _crosses_mid(x_prev: float, x_next: float) -> bool:
        return any(x_prev < mid < x_next for mid in col_mids)

    frags: list[_WordToken] = [tokens[0]]
    for tok in tokens[1:]:
        prev = frags[-1]
        if tok.x0 - prev.x1 <= max_gap and not _crosses_mid(prev.xc, tok.xc):
            frags[-1] = _WordToken(
                f"{prev.text} {tok.text}",
                prev.x0,
                tok.x1,
                min(prev.top, tok.top),
                max(prev.bottom, tok.bottom),
            )
        else:
            frags.append(tok)
    return frags


def _combine_header_lines(
    header_lines: list[list[_WordToken]], bands: list[_ColBand]
) -> tuple[str, list[str]]:
    """Merge multi-line column headers into (label_header, [col1_header, col2_header, ...])."""
    label_parts: list[str] = []
    col_parts: list[list[str]] = [[] for _ in bands]
    first_val_left = bands[0].left_bound

    for line in header_lines:
        if _is_spanning_header_line(line, bands):
            continue
        left_toks = []
        val_toks = []
        for t in line:
            if t.x1 >= first_val_left:
                val_toks.append(t)
            elif (
                (_MONTH_NAME_RE.match(t.text) or _DAY_COMMA_RE.match(t.text) or _YEAR_TOKEN_RE.match(t.text))
                and (first_val_left - t.x1) <= 45.0
            ):
                val_toks.append(t)
            else:
                left_toks.append(t)
        if left_toks:
            label_parts.append(" ".join(t.text for t in left_toks))
        frags = _group_header_fragments(val_toks, bands)
        for frag in frags:
            best_idx = min(
                range(len(bands)),
                key=lambda i: min(abs(frag.xc - bands[i].center), abs(frag.x1 - bands[i].rx)),
            )
            col_parts[best_idx].append(frag.text)

    label_header = " ".join(label_parts).strip()
    col_headers = [" ".join(parts).strip() for parts in col_parts]
    return label_header, col_headers


def _bands_match(a: list[_ColBand], b: list[_ColBand], tol: float = 20.0) -> bool:
    if len(a) != len(b):
        return False
    return all(abs(ca.rx - cb.rx) <= tol for ca, cb in zip(a, b))


def _extract_borderless_sec_table(
    all_lines: list[list[_WordToken]],
    tbbox: list[float],
    *,
    prev_table_y1: float,
    prev_borderless: tuple[list[str], list[_ColBand]] | None,
) -> tuple[list[list[str | None]], list[float], list[_ColBand], list[str]] | None:
    """Reconstruct a borderless SEC financial table using word coordinates and right-aligned columns."""
    y0_tbl, y1_tbl = tbbox[1], tbbox[3]
    x0_tbl, x1_tbl = tbbox[0], tbbox[2]

    body_lines = [
        line
        for line in all_lines
        if (y0_tbl - 2.0) <= (_line_y_span(line)[0] + _line_y_span(line)[1]) / 2.0 <= (y1_tbl + 2.0)
        and max(w.x1 for w in line) >= x0_tbl - 4.0
        and min(w.x0 for w in line) <= x1_tbl + 4.0
    ]
    if len(body_lines) < 2:
        return None

    # Peek upward for unshaded top data rows matching our initial column grid,
    # then re-discover columns so sparse columns (e.g. 'Change %' missing on pct sub-rows) get full support.
    lines_above = [
        line
        for line in all_lines
        if _line_y_span(line)[1] <= y0_tbl + 2.0
        and _line_y_span(line)[0] >= prev_table_y1 - 2.0
    ]

    initial_bands = _discover_value_columns(body_lines, x0_tbl)
    if not initial_bands:
        return None

    peek_data_lines: list[list[_WordToken]] = []
    peek_last_top = y0_tbl
    for line in reversed(lines_above):
        l_top, l_bot = _line_y_span(line)
        if peek_last_top - l_bot > 22.0:
            break
        if _line_matches_header(line, initial_bands):
            break
        # Check if this line has >=2 value tokens (not pure years) aligning with the table
        val_toks = [
            t for t in line
            if _is_value_like(t.text)
            and t.x1 >= initial_bands[0].left_bound - 10.0
            and not _YEAR_TOKEN_RE.match(t.text)
        ]
        if len(val_toks) >= 2 and any(
            abs(t.x1 - b.rx) <= 24.0 for t in val_toks for b in initial_bands
        ):
            peek_data_lines.append(line)
            peek_last_top = l_top
            continue
        break
    peek_data_lines.reverse()

    if peek_data_lines:
        bands = _discover_value_columns([*peek_data_lines, *body_lines], x0_tbl) or initial_bands
    else:
        bands = initial_bands

    # Reject dense legal prose regions where lines run edge-to-edge with alphabetic words
    parsed_body = [_parse_body_line(ln, bands) for ln in body_lines]
    rows_with_values = sum(1 for r in parsed_body if any(r[1:]))
    if rows_with_values < 2:
        return None
    prose_like_lines = sum(
        1 for ln in body_lines
        if sum(1 for t in ln if _is_alpha_word(t.text) and t.x1 >= bands[0].left_bound) >= 4
    )
    if prose_like_lines > len(body_lines) / 2:
        return None

    # Expand upward from tbl top to capture unshaded top data rows, wrapped labels, section labels, and headers
    extra_data_lines: list[list[_WordToken]] = []
    header_lines: list[list[_WordToken]] = []
    expanded_y0 = y0_tbl
    last_top_y = y0_tbl
    seen_header = False

    def _is_wrapped_label_before_header(idx_rev: int, line: list[_WordToken]) -> bool:
        """True if line is a wrapped label line (no values, not ending '.') directly below a header/data row."""
        text = _line_text(line)
        if not text or text.endswith(".") or _SCALE_HINT_LINE_RE.search(text):
            return False
        # Must look like a label line (not a long multi-column prose sentence spanning the value zone)
        if sum(1 for t in line if _is_alpha_word(t.text) and t.x1 >= bands[0].left_bound) >= 4:
            return False
        if any(t.x1 >= bands[0].left_bound and _is_value_like(t.text) for t in line):
            return False
        # Only bridge across if a column header row appears within the next 1-3 lines upward
        prev_top = _line_y_span(line)[0]
        for look_back in range(idx_rev + 1, min(idx_rev + 4, len(lines_above))):
            cand = lines_above[len(lines_above) - 1 - look_back]
            c_top, c_bot = _line_y_span(cand)
            if prev_top - c_bot > 22.0:
                return False
            if _line_matches_header(cand, bands):
                return True
            prev_top = c_top
        return False

    for idx_rev, line in enumerate(reversed(lines_above)):
        l_top, l_bot = _line_y_span(line)
        gap = last_top_y - l_bot
        if gap > 32.0:
            break
        if _is_spanning_header_line(line, bands) and seen_header:
            expanded_y0 = min(expanded_y0, l_top)
            last_top_y = l_top
            break
        if _line_matches_header(line, bands):
            header_lines.append(line)
            seen_header = True
            expanded_y0 = min(expanded_y0, l_top)
            last_top_y = l_top
            continue
        if not seen_header and (line in peek_data_lines or _is_unshaded_data_line(line, bands)):
            extra_data_lines.append(line)
            expanded_y0 = min(expanded_y0, l_top)
            last_top_y = l_top
            continue
        if not seen_header and _is_section_label_line(line, bands) and gap <= 22.0:
            extra_data_lines.append(line)
            expanded_y0 = min(expanded_y0, l_top)
            last_top_y = l_top
            continue
        if not seen_header and gap <= 14.0 and _is_wrapped_label_before_header(idx_rev, line):
            extra_data_lines.append(line)
            expanded_y0 = min(expanded_y0, l_top)
            last_top_y = l_top
            continue
        break

    extra_data_lines.reverse()
    header_lines.reverse()

    all_data_lines = [*extra_data_lines, *body_lines]
    parsed_data = [_parse_body_line(line, bands) for line in all_data_lines]

    # If the leading row is a single label-only section header (e.g. 'Gross margin:'),
    # fold it into headers[0] rather than emitting an empty-value dummy first row.
    leading_label = ""
    if (
        len(parsed_data) >= 2
        and parsed_data[0][0].endswith(":")
        and not any(parsed_data[0][1:])
    ):
        leading_label = parsed_data[0][0]
        parsed_data = parsed_data[1:]

    if header_lines:
        label_hdr, col_hdrs = _combine_header_lines(header_lines, bands)
        headers = [label_hdr or leading_label, *col_hdrs]
        rows: list[list[str | None]] = [headers, *parsed_data]
    elif (
        prev_borderless is not None
        and (y0_tbl - prev_table_y1) <= 85.0
        and _bands_match(bands, prev_borderless[1])
    ):
        # Split sub-table (e.g. Gross margin % below Gross margin $) inherits column headers
        inherited_cols = list(prev_borderless[0][1:])
        headers = [leading_label, *inherited_cols]
        rows = [headers, *parsed_data]
    else:
        # Use first row as header if it has no values/dashes; otherwise provide blank label header + generic cols
        first_has_num = any(_is_value_or_dash(c) for c in parsed_data[0][1:])
        if not first_has_num:
            headers = list(parsed_data[0])
            rows = list(parsed_data)
        else:
            headers = [leading_label] + [f"Col {i}" for i in range(1, len(bands) + 1)]
            rows = [headers, *parsed_data]

    min_x = min(x0_tbl, min(w.x0 for ln in [*header_lines, *all_data_lines] for w in ln))
    max_x = max(x1_tbl, max(w.x1 for ln in [*header_lines, *all_data_lines] for w in ln))
    expanded_bbox = [float(min_x), float(expanded_y0), float(max_x), float(y1_tbl)]
    return rows, expanded_bbox, bands, headers


def _merge_text_blocks(
    blocks: list[RawTextBlock],
    max_chars: int = 1600,
    *,
    max_vertical_gap: float = 28.0,
    break_y_ranges: list[tuple[float, float]] | None = None,
) -> list[RawTextBlock]:
    """Merge consecutive text blocks on a page up to max_chars, splitting on large gaps or tables."""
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

    def _separated_by_gap_or_table(prev_bbox: list[float], next_bbox: list[float]) -> bool:
        if prev_bbox[3] <= next_bbox[1]:
            gap = next_bbox[1] - prev_bbox[3]
            span_lo, span_hi = prev_bbox[3], next_bbox[1]
        elif next_bbox[3] <= prev_bbox[1]:
            gap = prev_bbox[1] - next_bbox[3]
            span_lo, span_hi = next_bbox[3], prev_bbox[1]
        else:
            return False
        if gap > max_vertical_gap:
            return True
        if break_y_ranges:
            for ty0, ty1 in break_y_ranges:
                if ty0 <= span_hi and ty1 >= span_lo:
                    return True
        return False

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
        elif (
            cur_len + 1 + text_len <= max_chars
            and not _separated_by_gap_or_table(cur_bbox, block.bbox)
        ):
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

        # Lane 1: Digital text blocks (merged with tight bboxes, never spanning tables)
        merged_blocks = _merge_text_blocks(
            raw_page.text_blocks,
            break_y_ranges=[(t.bbox[1], t.bbox[3]) for t in raw_page.tables],
        )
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
            if parsed_table.unit_scale == "unknown":
                # Wide headings can span several extracted rows before the first data row.
                first_data_row = next(
                    (
                        idx for idx, row in enumerate(parsed_table.numeric_rows)
                        if any(value is not None for value in row[1:])
                    ),
                    0,
                )
                top_rows = [parsed_table.headers, *parsed_table.rows[:first_data_row + 2]]
                parsed_table.unit_scale = detect_unit_scale(
                    "\n".join(" ".join(row) for row in top_rows)
                ).value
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
        cache_root = Path(cache_dir).resolve()
        cache_root.mkdir(parents=True, exist_ok=True)
        cache_file = (cache_root / f"{doc_id}.json").resolve()
        if not cache_file.is_relative_to(cache_root):
            raise ValueError(f"Unsafe cache path for doc_id {doc_id!r}")
        cache_file.write_text(
            document.model_dump_json(indent=2),
            encoding="utf-8",
        )

    return document


def _center_inside_any(bbox: list[float], boxes: list[list[float]]) -> bool:
    cx = (bbox[0] + bbox[2]) / 2.0
    cy = (bbox[1] + bbox[3]) / 2.0
    return any(b[0] <= cx <= b[2] and b[1] <= cy <= b[3] for b in boxes)


def _intersects_any(bbox: list[float], boxes: list[list[float]]) -> bool:
    return any(
        bbox[0] < b[2] and bbox[2] > b[0] and bbox[1] < b[3] and bbox[3] > b[1]
        for b in boxes
    )


def _extract_non_table_block_lines(
    page_dict: dict, bbox: list[float], table_bboxes: list[list[float]]
) -> list[RawTextBlock]:
    """For a text block partially overlapping a table, retain only lines outside table bboxes."""
    kept: list[RawTextBlock] = []
    for blk in page_dict.get("blocks", []):
        if blk.get("type") != 0:
            continue
        bb = blk.get("bbox")
        if not bb:
            continue
        if not (
            abs(float(bb[0]) - bbox[0]) <= 2.0
            and abs(float(bb[1]) - bbox[1]) <= 2.0
            and abs(float(bb[2]) - bbox[2]) <= 2.0
            and abs(float(bb[3]) - bbox[3]) <= 2.0
        ):
            continue
        for line in blk.get("lines", []):
            lb = [float(v) for v in line["bbox"]]
            if _center_inside_any(lb, table_bboxes):
                continue
            raw = "".join(span.get("text", "") for span in line.get("spans", []))
            cleaned = " ".join(raw.split())
            if cleaned:
                kept.append(RawTextBlock(text=cleaned, bbox=lb))
    return kept


_VOWELS_RE = re.compile(r"[aeiouyAEIOUY]")
_STRICT_YEAR_RE = re.compile(r"^(?:199\d|20\d{2})$")
_CAPTION_DELTA_MARKER_RE = re.compile(r"(?:%|\bchange\b|\bvs\.?\b|\$)", re.IGNORECASE)
_PAREN_TEXT_RE = re.compile(r"\([^)]*\)")


def _recover_caption_years_header(
    rows: list[list[str | None]],
    caption: str,
) -> list[list[str | None]]:
    """Prepend [' ', year1, year2, ...] when a bordered table's header row has blank value cols."""
    if not rows or not caption.strip():
        return rows
    non_empty = [r for r in rows if any(cell is not None and str(cell).strip() for cell in r)]
    if len(non_empty) < 2:
        return rows
    header_row = non_empty[0]
    value_col_count = len(header_row) - 1
    if value_col_count < 1:
        return rows
    # Only act when headers[1:] are all blank (e.g., ['Revenues', '', '', ''])
    if any(cell is not None and str(cell).strip() for cell in header_row[1:]):
        return rows
    # Skip if first data row already contains year headers
    if any(
        _STRICT_YEAR_RE.match(str(cell or "").strip())
        for cell in non_empty[1][1:]
    ):
        return rows

    caption_lines = [ln.strip() for ln in caption.splitlines() if ln.strip()]
    if not caption_lines:
        return rows
    last_line = caption_lines[-1]
    stripped = _PAREN_TEXT_RE.sub("", last_line).strip()
    if _CAPTION_DELTA_MARKER_RE.search(stripped):
        return rows
    tokens = stripped.split()
    if len(tokens) == value_col_count and all(_STRICT_YEAR_RE.match(tok) for tok in tokens):
        return [["", *tokens], *rows]
    return rows


def _is_prose_split_table(rows: Sequence[Sequence[Any]]) -> bool:
    """Detect narrative prose paragraphs accidentally sliced into columns by a PDF rule.

    SEC filings occasionally wrap prose paragraphs inside faint vertical guide/column lines
    that pdfplumber splits right through the middle of words or numbers (e.g.,
    ``'we invested $1' | '.3 billion'`` or ``'secondary de' | 'bt investments'``), or into
    short column fragments (e.g., ``'Manageme' | 'nt is respons' | 'ible for'``).
    Rejecting these fake tables keeps the underlying text as clean, unbroken text chunks.
    """
    multi_cell_rows = 0
    split_rows = 0
    short_split_rows = 0
    total_short_splits = 0
    total_non_empty = 0
    total_prose_cells = 0

    for row in rows:
        cells = [str(cell).strip() for cell in row if cell is not None and str(cell).strip()]
        if len(cells) < 2:
            continue
        multi_cell_rows += 1
        row_has_split = False
        row_short_splits = 0
        row_prose_cells = 0

        for cell in cells:
            total_non_empty += 1
            if any(ch.isalpha() for ch in cell) and not _is_value_or_dash(cell):
                row_prose_cells += 1
                total_prose_cells += 1

        for left, right in zip(cells, cells[1:]):
            # Existing long-cell prose split detection
            if (
                len(left) >= 25
                and len(left.split()) >= 4
                and len(right) >= 15
                and len(right.split()) >= 3
            ):
                # Mid-word split or unpunctuated prose continuation across a vertical guide line
                if left[-1].isalpha() and right[0].islower():
                    row_has_split = True
                # Mid-number / mid-year split (e.g. "$1" | ".3 billion" or "200" | "4 and through")
                elif left[-1].isdigit() and re.match(r"^(?:[.,]\d|\d\b)", right):
                    row_has_split = True
                # Punctuation sliced onto the start of the right cell (e.g. "debt" | ", including")
                elif right[0] in ",.;:)]":
                    row_has_split = True

            # Short-column mid-word split detection (e.g. MFIC p.96 / p.246 prose sliced into >=4 cols)
            if len(cells) >= 4 and len(left) >= 2 and len(right) >= 2:
                if not _is_value_or_dash(left) and not _is_value_or_dash(right):
                    if left[-1].isalpha() and right[0].islower():
                        left_tail = left.split()[-1]
                        right_head = right.split()[0]
                        is_fragment = (
                            len(left_tail) == 1
                            or len(right_head) == 1
                            or not _VOWELS_RE.search(left_tail)
                            or not _VOWELS_RE.search(right_head)
                            or (
                                (" " in left or " " in right)
                                and len(left) >= 6
                                and len(right) >= 6
                            )
                        )
                        if is_fragment:
                            row_short_splits += 1
                    elif right[0] in ",.;:" and left[-1].isalpha() and (" " in left or " " in right):
                        row_short_splits += 1

        if row_has_split:
            split_rows += 1
        if len(cells) >= 4 and row_short_splits >= 2 and (row_prose_cells / len(cells)) >= 0.7:
            short_split_rows += 1
            total_short_splits += row_short_splits

    if split_rows >= 2 and multi_cell_rows > 0 and (split_rows / multi_cell_rows) >= 0.45:
        return True
    if (
        short_split_rows >= 1
        and total_short_splits >= 2
        and total_non_empty > 0
        and (total_prose_cells / total_non_empty) >= 0.7
    ):
        return True
    return False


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

            # Extract bordered and borderless SEC tables via pdfplumber
            found_tables: list[RawTable] = []
            table_bboxes: list[list[float]] = []
            raw_tables = sorted(
                plumber_page.find_tables(), key=lambda t: float(t.bbox[1])
            )
            page_dict = fitz_page.get_text("dict") if raw_tables else {}
            all_lines: list[list[_WordToken]] | None = None
            prev_table_y1 = 0.0
            prev_borderless: tuple[list[str], list[_ColBand]] | None = None

            for tbl in raw_tables:
                tbbox = [float(v) for v in tbl.bbox]
                extracted_rows = tbl.extract() or []
                non_empty_rows = [
                    row
                    for row in extracted_rows
                    if any(cell is not None and str(cell).strip() for cell in row)
                ]
                if len(non_empty_rows) < 2:
                    continue
                max_non_empty_cols = max(
                    (
                        sum(1 for cell in row if cell is not None and str(cell).strip())
                        for row in non_empty_rows
                    ),
                    default=0,
                )

                needs_borderless = max_non_empty_cols < 2 or _has_merged_numeric_cells(
                    non_empty_rows
                )
                if needs_borderless:
                    if all_lines is None:
                        all_lines = _group_words_into_lines(
                            plumber_page.extract_words(
                                keep_blank_chars=False, use_text_flow=False
                            )
                        )
                    reconstructed = _extract_borderless_sec_table(
                        all_lines,
                        tbbox,
                        prev_table_y1=prev_table_y1,
                        prev_borderless=prev_borderless,
                    )
                    if reconstructed is not None:
                        rows_to_use, final_bbox, bands, hdrs = reconstructed
                        prev_borderless = (hdrs, bands)
                    elif max_non_empty_cols < 2:
                        prev_borderless = None
                        continue
                    else:
                        rows_to_use = extracted_rows
                        final_bbox = tbbox
                        prev_borderless = None
                else:
                    rows_to_use = extracted_rows
                    final_bbox = tbbox
                    prev_borderless = None

                if _is_prose_split_table(rows_to_use):
                    prev_borderless = None
                    continue

                caption = _extract_table_caption(
                    page_dict, final_bbox, prev_table_y1=prev_table_y1
                )
                if not needs_borderless or rows_to_use is extracted_rows:
                    rows_to_use = _recover_caption_years_header(rows_to_use, caption)
                found_tables.append(
                    RawTable(rows=rows_to_use, bbox=final_bbox, caption=caption)
                )
                table_bboxes.append(final_bbox)
                prev_table_y1 = max(prev_table_y1, final_bbox[3])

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
                if table_bboxes and _intersects_any(bbox, table_bboxes):
                    text_blocks.extend(
                        _extract_non_table_block_lines(page_dict, bbox, table_bboxes)
                    )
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
