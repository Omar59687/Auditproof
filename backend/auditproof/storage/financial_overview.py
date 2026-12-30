"""Deterministic, zero-LLM financial overview computed from SQLite extracted_tables.

Uses only the Python standard library and existing number-parsing helper.
"""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass
import math
import re
from typing import Any

from auditproof.engine.math_sandbox import MathStep, evaluate_math
from auditproof.ingest.normalizer import detect_unit_scale, parse_financial_number
from auditproof.storage.db import AuditStore

_YEAR_RE = re.compile(r"(?:FY\s*)?((?:19|20)\d{2})\b", re.IGNORECASE)
_WHITESPACE_RE = re.compile(r"\s+")
_INCOME_STMT_HINT_RE = re.compile(
    r"statements?\s+of\s+operations|income\s+statements?|results?\s+of\s+operations",
    re.IGNORECASE,
)
_CONSOLIDATED_STMT_RE = re.compile(
    r"^\s*consolidated (?:income statements?|statements? of (?:operations|income))\b",
    re.IGNORECASE | re.MULTILINE,
)
_NOTE_RE = re.compile(r"\bnote\s+\d+\b", re.IGNORECASE)
_SEGMENT_RE = re.compile(
    r"\bsegment\s+reporting\b|\bby\s+(?:reportable\s+)?segment\b",
    re.IGNORECASE,
)
_CAPTION_DELTA_MARKER_RE = re.compile(r"(?:%|\bchange\b|\bvs\.?\b|\$)", re.IGNORECASE)
_HEADER_DELTA_MARKER_RE = re.compile(r"(?:%|\bchange\b|\bvs\.?\b)", re.IGNORECASE)
_CURRENCY_OR_DECIMAL_RE = re.compile(r"[$€£]|\d+\.\d+|\d{1,3}(?:,\d{3})+")
_PAREN_TEXT_RE = re.compile(r"\([^)]*\)")
_GENERIC_COLUMN_RE = re.compile(r"col(?:umn)?\s+\d+", re.IGNORECASE)
_CURRENCY_SIGNS = frozenset("$€£")
_SPLIT_PREFIXES = _CURRENCY_SIGNS | {"("}
_SPLIT_SUFFIXES = {")", "%"}
_EMPTY_CELL_MARKERS = {"", "-", "–", "—", "�"}
_NOISY_TABLE_RE = re.compile(
    r"\b(?:schedules? of investments|exhibits|signatures|table of contents|index to)\b|^index\b",
    re.IGNORECASE,
)
_BARE_TOC_RE = re.compile(r"(?:item\s+\d+[a-z]?|part\s+[ivx]+)\.?", re.IGNORECASE)
_PART_RE = re.compile(r"part\s+[ivx]+\b", re.IGNORECASE)
_DATE_LABEL_RE = re.compile(
    r"^(?:(?:january|february|march|april|may|june|july|august|september|october|"
    r"november|december)\s+\d+(?:,?\s+\d{4})?|(?:fy\s*)?\d{4})$",
    re.IGNORECASE,
)
_CURRENCY_UNIT_RE = re.compile(r"([$€£])\s*([BMK])\b", re.IGNORECASE)
_CELL_SCALE_RE = re.compile(r"(?<=\d)\s*([BMK])(?=\s*\)?$)", re.IGNORECASE)
_SCALE_SUFFIX = {"billions": "B", "millions": "M", "thousands": "K"}

# Priority order matters: earlier aliases win when a table/doc has multiple matches.
_METRIC_ALIASES: dict[str, tuple[str, ...]] = {
    "revenue": (
        "total net sales",
        "total revenue",
        "total revenues",
        "net sales",
        "net revenues",
        "revenues",
        "revenue",
        "total investment income",
    ),
    "gross_profit": (
        "gross margin",
        "gross profit",
    ),
    "cost_of_revenue": (
        "total cost of sales",
        "total cost of revenue",
        "total cost of revenues",
        "total cost of services",
        "cost of services",
        "cost of revenue",
        "cost of revenues",
        "cost of sales",
        "cost of goods sold",
    ),
    "operating_income": (
        "operating income",
        "income from operations",
        "operating profit",
        "operating income (loss)",
    ),
    "net_income": (
        "net income",
        "net earnings",
        "net income (loss)",
        "net investment income",
        "net increase in net assets resulting from operations",
    ),
}

_FALLBACK_ALIASES = {
    "total investment income",
    "net investment income",
    "net increase in net assets resulting from operations",
}
_ALIAS_LOOKUP: dict[str, tuple[str, int]] = {
    alias: (metric, len(aliases) - idx)
    for metric, aliases in _METRIC_ALIASES.items()
    for idx, alias in enumerate(aliases)
}


@dataclass(frozen=True)
class _Observation:
    metric: str
    year: int
    value_millions: float
    doc: dict[str, Any]
    table: dict[str, Any]
    quote: str
    is_fallback: bool
    sort_key: tuple[int, int, int, int, int, str, str, bool, int, str]
    col_idx: int = 0
    currency: str = ""


def _detect_currency(*texts: str) -> str:
    for text in texts:
        for char in text:
            if char in _CURRENCY_SIGNS:
                return char
    return ""


def _currencies_compatible(first: str, second: str) -> bool:
    return not first or not second or first == second


def _normalize_label(raw: str) -> str:
    cleaned = _WHITESPACE_RE.sub(" ", raw or "").strip().lower()
    cleaned = cleaned.rstrip(":.*†‡").strip()
    return cleaned


def _text_cell(cell: Any) -> str:
    return "" if cell is None else str(cell).strip()


def _parse_number(text: str) -> float | None:
    value = parse_financial_number(text.replace("€", "$").replace("£", "$"))
    return value if value is not None and math.isfinite(value) else None


def _normalize_table(table: dict[str, Any]) -> dict[str, Any]:
    """Align PDF decoration columns and their headers with the values they qualify."""
    rows = table["rows"]
    headers = table["headers"]
    numeric_rows = table["numeric_rows"]
    width = max(len(headers), max((len(row) for row in rows), default=0))
    if width <= 1:
        return table

    def pad(row: list[Any]) -> list[str]:
        return [_text_cell(cell) for cell in row] + [""] * (width - len(row))

    headers = pad(headers)
    rows = [pad(row) for row in rows]
    if not rows:
        return table

    # The first stored row can be a header aligned to the currency-sign columns.
    first_values = [cell for cell in rows[0][1:] if cell]
    first_is_heading = bool(first_values) and all(
        _YEAR_RE.search(cell) and not _CURRENCY_OR_DECIMAL_RE.search(cell) for cell in first_values
    )
    body = rows[1:] if first_is_heading else rows
    prefixes = set()
    suffixes = set()
    columns = [0]
    for col in range(1, width):
        tokens = {row[col] for row in body} - _EMPTY_CELL_MARKERS
        if not tokens and headers[col] in _SPLIT_PREFIXES | _SPLIT_SUFFIXES:
            tokens = {headers[col]}
        if tokens and tokens <= _SPLIT_PREFIXES:
            prefixes.add(col)
        elif tokens and tokens <= _SPLIT_SUFFIXES:
            suffixes.add(col)
        elif (
            any(row[col] for row in rows)
            or any(col < len(row) and row[col] is not None for row in numeric_rows)
            or (headers[col] and not _GENERIC_COLUMN_RE.fullmatch(headers[col]))
        ):
            columns.append(col)

    groups = {col: [col] for col in columns}
    for col in sorted(prefixes | suffixes):
        if col in prefixes:
            target = next((other for other in columns if other > col), None)
        else:
            target = next((other for other in reversed(columns) if 0 < other < col), None)
        if target is not None:
            groups[target].append(col)

    def merge(row: list[str], col: int) -> str:
        parts = [row[i] for i in sorted(groups[col]) if row[i]]
        if len(parts) >= 2 and parts[-1] == ")" and not any("(" in part for part in parts[:-1]):
            return "(" + "".join(parts[:-1]) + ")"
        if len(parts) > 1 and any(part in _SPLIT_PREFIXES | _SPLIT_SUFFIXES for part in parts):
            return "".join(parts)
        return row[col] or next(iter(parts), "")

    clean_rows = [[merge(row, col) for col in columns] for row in rows]
    clean_numeric = []
    for row_idx, row in enumerate(clean_rows):
        raw_numbers = numeric_rows[row_idx] if row_idx < len(numeric_rows) else []
        clean_numeric.append([
            _parse_number(cell) if cell != rows[row_idx][col]
            else raw_numbers[col] if col < len(raw_numbers) else None
            for col, cell in zip(columns, row)
        ])

    scale = table.get("unit_scale")
    if not scale or scale == "unknown":
        scale = detect_unit_scale("\n".join([table.get("caption") or "", *headers, rows[0][0]])).value
    return {
        **table,
        "headers": [merge(headers, col) for col in columns],
        "rows": clean_rows,
        "numeric_rows": clean_numeric,
        "unit_scale": scale,
    }


def _scale_to_millions(value: float, unit_scale: str | None) -> float:
    scale = (unit_scale or "").strip().lower()
    if "billion" in scale:
        return value * 1000.0
    if "million" in scale:
        return value
    if "thousand" in scale:
        return value / 1000.0
    return value / 1_000_000.0


def _entity_key(doc: dict[str, Any]) -> str:
    """Return normalized entity identity for keeping distinct companies isolated."""
    company = _WHITESPACE_RE.sub(" ", str(doc.get("company") or "")).strip().lower().rstrip(".,")
    if company:
        return company
    return f"doc:{doc['doc_id']}"


def _is_year_in_range(year: int) -> bool:
    return 1990 <= year <= 2099


def _extract_year_columns(
    headers: list[Any],
    doc_fiscal_year: int | None,
    row_width: int,
    *,
    rows: list[list[Any]] | None = None,
    caption: str = "",
    include_percent_headers: bool = False,
) -> tuple[dict[int, int], int]:
    """Map column index -> 4-digit fiscal year and return (year_cols, data_start_row)."""
    year_cols: dict[int, int] = {}
    for col_idx, header in enumerate(headers):
        if col_idx == 0:
            continue
        header_text = str(header or "")
        if "%" in header_text and not include_percent_headers:
            continue
        match = _YEAR_RE.search(header_text)
        if match:
            year = int(match.group(1))
            if _is_year_in_range(year):
                year_cols[col_idx] = year
    if year_cols:
        return year_cols, 0

    # Fallback 1: check rows[0][1:] if it has >=1 year (1990..2099) and zero currency/decimal cells
    if rows:
        first_row = rows[0]
        row0_years: dict[int, int] = {}
        has_data_cell = False
        for col_idx, cell in enumerate(first_row):
            if col_idx == 0:
                continue
            cell_text = str(cell or "").strip()
            if not cell_text:
                continue
            if ("%" in cell_text and not include_percent_headers) or _CURRENCY_OR_DECIMAL_RE.search(cell_text):
                has_data_cell = True
                break
            match = _YEAR_RE.search(cell_text)
            if match:
                year = int(match.group(1))
                if _is_year_in_range(year):
                    row0_years[col_idx] = year
        if row0_years and not has_data_cell:
            return row0_years, 1

    # Fallback 2: check the last 3 non-empty lines of caption for aligned 4-digit years
    if caption:
        total_width = max(len(headers), row_width)
        value_col_indices: list[int] = []
        for col_idx in range(1, total_width):
            hdr_text = str(headers[col_idx] or "") if col_idx < len(headers) else ""
            if _HEADER_DELTA_MARKER_RE.search(hdr_text):
                continue
            if rows:
                col_cells = [str(r[col_idx] or "").strip() for r in rows if col_idx < len(r)]
                non_empty_cells = [c for c in col_cells if c]
                if non_empty_cells and sum(1 for c in non_empty_cells if "%" in c) / len(non_empty_cells) >= 0.5:
                    continue
            value_col_indices.append(col_idx)

        caption_lines = [ln.strip() for ln in caption.splitlines() if ln.strip()][-3:]
        for line in reversed(caption_lines):
            stripped = _PAREN_TEXT_RE.sub("", line).strip()
            if _CAPTION_DELTA_MARKER_RE.search(stripped):
                continue
            years = [int(m.group(1)) for m in _YEAR_RE.finditer(stripped)]
            years = [y for y in years if _is_year_in_range(y)]
            if years and len(years) == len(value_col_indices):
                return {col_idx: y for col_idx, y in zip(value_col_indices, years)}, 0

    # Single value column fallback to document fiscal_year
    if doc_fiscal_year and 1900 <= int(doc_fiscal_year) <= 2100:
        value_col_count = max(len(headers), row_width) - 1
        if value_col_count == 1:
            return {1: int(doc_fiscal_year)}, 0
    return {}, 0


def _extract_cell_number(
    numeric_row: list[Any] | None,
    text_row: list[Any],
    col_idx: int,
) -> float | None:
    if numeric_row is not None and col_idx < len(numeric_row):
        raw_num = numeric_row[col_idx]
        if isinstance(raw_num, (int, float)) and not isinstance(raw_num, bool) and math.isfinite(raw_num):
            return float(raw_num)
    if col_idx < len(text_row):
        cell_text = str(text_row[col_idx] or "")
        if "%" in cell_text:
            return None
        return _parse_number(cell_text)
    return None


def _is_income_stmt_table(table: dict[str, Any]) -> int:
    text = f"{table.get('section') or ''} {table.get('caption') or ''}"
    return 1 if _INCOME_STMT_HINT_RE.search(text) else 0


def _format_millions(value: float) -> str:
    if value == 0:
        return "$0M"
    sign = "-" if value < 0 else ""
    mag = abs(value)
    if mag >= 1.0:
        return f"{sign}${round(mag):,}M"
    return f"{sign}${mag:.2f}M"


def _make_citation(
    *,
    citation_id: str,
    doc: dict[str, Any],
    table: dict[str, Any],
    quote: str,
    source_type: str = "table",
    confidence: str = "EXTRACTED",
) -> dict[str, Any]:
    bbox = table.get("bbox")
    return {
        "citation_id": citation_id,
        "doc_id": doc["doc_id"],
        "filename": doc["filename"],
        "company": doc.get("company") or "",
        "fiscal_year": int(doc.get("fiscal_year") or 0),
        "page": int(table["page"]),
        "section": table.get("section") or table.get("caption") or "",
        "source_type": source_type,
        "confidence": confidence,
        "unit_scale": table.get("unit_scale") or "unknown",
        "quote": quote,
        "bbox": bbox if isinstance(bbox, list) else [0.0, 0.0, 0.0, 0.0],
    }


def _scan_document_observations(
    doc: dict[str, Any],
    tables: list[dict[str, Any]],
) -> tuple[list[_Observation], set[str]]:
    doc_fy = doc.get("fiscal_year")
    doc_fy_rank = int(doc_fy) if isinstance(doc_fy, int) else 0
    ingested_at = str(doc.get("ingested_at") or "")
    doc_id = str(doc["doc_id"])

    observations: list[_Observation] = []
    metrics_found: set[str] = set()

    for table in tables:
        rows = table.get("rows") or []
        if not rows:
            continue
        numeric_rows = table.get("numeric_rows") or []
        headers = table.get("headers") or []
        row_width = max((len(r) for r in rows), default=0)
        year_cols, data_start_row = _extract_year_columns(
            headers,
            doc_fy,
            row_width,
            rows=rows,
            caption=str(table.get("caption") or ""),
        )
        if not year_cols:
            continue

        matched_rows: list[tuple[str, int, int, list[Any]]] = []
        table_metrics: set[str] = set()
        for r_idx, row in enumerate(rows):
            if r_idx < data_start_row or not row:
                continue
            label = _normalize_label(str(row[0] or ""))
            match = _ALIAS_LOOKUP.get(label)
            if match is None:
                continue
            metric, alias_rank = match
            matched_rows.append((metric, alias_rank, r_idx, row))
            table_metrics.add(metric)

        if not matched_rows:
            continue

        is_ops = _is_income_stmt_table(table)
        table_context = f"{table.get('section') or ''}\n{table.get('caption') or ''}"
        is_consolidated = bool(_CONSOLIDATED_STMT_RE.search(table_context))
        is_note = bool(_NOTE_RE.search(table_context))
        is_segment = bool(_SEGMENT_RE.search(table_context))
        is_primary = int(not is_note and not is_segment)
        richness = len(table_metrics)
        page_num = int(table["page"])
        table_id = str(table["table_id"])
        unit_scale = table.get("unit_scale")

        for metric, alias_rank, r_idx, row in matched_rows:
            numeric_row = numeric_rows[r_idx] if r_idx < len(numeric_rows) else None
            quote = " | ".join(str(cell).strip() for cell in row if str(cell or "").strip())
            is_fallback = _normalize_label(_text_cell(row[0])) in _FALLBACK_ALIASES
            row_has_number = False
            for col_idx, year in year_cols.items():
                header_text = str(headers[col_idx] or "") if col_idx < len(headers) else ""
                cell_text = str(row[col_idx] or "") if col_idx < len(row) else ""
                # Skip percentage cells/columns mis-matched as dollar metrics
                if "%" in header_text or "%" in cell_text:
                    continue
                raw_val = _extract_cell_number(numeric_row, row, col_idx)
                if raw_val is None:
                    continue
                value_millions = _scale_to_millions(raw_val, unit_scale)
                sort_key = (
                    is_ops,
                    is_primary,
                    richness,
                    alias_rank,
                    doc_fy_rank,
                    ingested_at,
                    doc_id,
                    is_consolidated,
                    -page_num,
                    table_id,
                )
                observations.append(
                    _Observation(
                        metric=metric,
                        year=year,
                        value_millions=value_millions,
                        doc=doc,
                        table=table,
                        quote=quote,
                        is_fallback=is_fallback,
                        sort_key=sort_key,
                        col_idx=col_idx,
                        currency=_detect_currency(cell_text, header_text),
                    )
                )
                row_has_number = True
            if row_has_number and metric != "cost_of_revenue":
                metrics_found.add(metric)

    return observations, metrics_found


def _select_best_by_metric_year(
    observations: list[_Observation],
) -> dict[tuple[str, int], _Observation]:
    best: dict[tuple[str, int], _Observation] = {}
    for obs in observations:
        if obs.metric == "cost_of_revenue":
            continue
        key = (obs.metric, obs.year)
        prev = best.get(key)
        if prev is None or (not obs.is_fallback, obs.sort_key) > (not prev.is_fallback, prev.sort_key):
            best[key] = obs
    return best


def _build_currency_kpi(
    *,
    kpi_id: str,
    label: str,
    cit_prefix: str,
    metric: str,
    best: dict[tuple[str, int], _Observation],
) -> dict[str, Any] | None:
    years = sorted(y for m, y in best if m == metric)
    if not years:
        return None
    latest_year = years[-1]
    curr_obs = best[(metric, latest_year)]
    curr_val = curr_obs.value_millions

    delta: str | None = None
    delta_direction = "flat"
    trend_note = "Single period indexed"
    if len(years) >= 2:
        prev_year = years[-2]
        prev_val = best[(metric, prev_year)].value_millions
        inputs = {"current": curr_val, "previous": prev_val}
        diff = evaluate_math("current - previous", inputs, precision=15).result
        if prev_val != 0:
            pct = evaluate_math("(current - previous) / abs(previous) * 100.0", inputs, precision=15).result
            delta = f"{pct:+.2f}%"
            delta_direction = "up" if pct > 0.005 else ("down" if pct < -0.005 else "flat")
        if abs(diff) < 0.005:
            trend_note = f"Flat vs {prev_year}"
        else:
            direction_word = "Up" if diff > 0 else "Down"
            trend_note = f"{direction_word} {_format_millions(abs(diff))} vs {prev_year}"

    display_name = curr_obs.doc.get("display_name") or curr_obs.doc["filename"]
    return {
        "id": kpi_id,
        "label": label,
        "value": _format_millions(curr_val),
        "delta": delta,
        "delta_direction": delta_direction,
        "trend_note": trend_note,
        "source_note": f"{display_name} · p. {curr_obs.table['page']}",
        "citation": _make_citation(
            citation_id=f"ov_{cit_prefix}_{latest_year}",
            doc=curr_obs.doc,
            table=curr_obs.table,
            quote=curr_obs.quote,
        ),
    }


def _gross_margins(
    best: dict[tuple[str, int], _Observation],
    observations: list[_Observation],
) -> dict[int, tuple[MathStep, _Observation]]:
    costs: dict[tuple[str, str, int, int], _Observation] = {}
    for obs in observations:
        if obs.metric == "cost_of_revenue":
            key = (obs.doc["doc_id"], obs.table["table_id"], obs.col_idx, obs.year)
            if key not in costs or obs.sort_key > costs[key].sort_key:
                costs[key] = obs

    margins = {}
    for (metric, year), revenue in best.items():
        if metric != "revenue" or revenue.value_millions == 0:
            continue
        gross_profit = best.get(("gross_profit", year))
        if (
            gross_profit is not None
            and _entity_key(gross_profit.doc) == _entity_key(revenue.doc)
            and _currencies_compatible(revenue.currency, gross_profit.currency)
        ):
            margins[year] = (_margin(gross_profit, revenue), gross_profit)
            continue
        cost = costs.get((revenue.doc["doc_id"], revenue.table["table_id"], revenue.col_idx, year))
        if (
            cost is not None
            and _currencies_compatible(revenue.currency, cost.currency)
            and 0 < cost.value_millions < revenue.value_millions
        ):
            step = evaluate_math(
                "margin(revenue - cost, revenue)",
                {"revenue": revenue.value_millions, "cost": cost.value_millions},
                step_id=f"ov_gm_{year}", unit="%", precision=1,
            )
            margins[year] = (step, cost)
    return margins


def _margin(income: _Observation, revenue: _Observation) -> MathStep:
    return evaluate_math(
        "margin(income, revenue)",
        {"income": income.value_millions, "revenue": revenue.value_millions},
        step_id=f"ov_{income.metric}_margin_{income.year}", unit="%", precision=1,
    )


def _build_gross_margin_kpi(
    margins: dict[int, tuple[MathStep, _Observation]],
) -> dict[str, Any] | None:
    gm_years = sorted(margins)
    if not gm_years:
        return None
    latest_year = gm_years[-1]
    step, source = margins[latest_year]
    curr_pct = step.result

    delta: str | None = None
    delta_direction = "flat"
    trend_note = "Single period indexed"
    if len(gm_years) >= 2:
        prev_year = gm_years[-2]
        prev_pct = margins[prev_year][0].result
        diff_pp = evaluate_math("current - previous", {"current": curr_pct, "previous": prev_pct}, precision=1).result
        delta = f"{diff_pp:+.1f} pp"
        delta_direction = "up" if diff_pp > 0 else ("down" if diff_pp < 0 else "flat")
        if diff_pp == 0:
            trend_note = f"Flat vs {prev_year}"
        else:
            direction_word = "Up" if diff_pp > 0 else "Down"
            trend_note = f"{direction_word} {abs(diff_pp):.1f} pp vs {prev_year}"

    display_name = source.doc.get("display_name") or source.doc["filename"]
    return {
        "id": "gross_margin",
        "label": "Gross Margin",
        "value": f"{curr_pct:.1f}%",
        "delta": delta,
        "delta_direction": delta_direction,
        "trend_note": trend_note,
        "source_note": f"{display_name} · p. {source.table['page']}",
        "citation": _make_citation(
            citation_id=f"ov_gm_{latest_year}",
            doc=source.doc,
            table=source.table,
            quote=source.quote,
        ),
    }


def _build_chart_series(
    best: dict[tuple[str, int], _Observation],
    gross_margins: dict[int, tuple[MathStep, _Observation]],
) -> list[dict[str, Any]]:
    years = sorted({y for _, y in best})
    series: list[dict[str, Any]] = []
    for year in years:
        rev_obs = best.get(("revenue", year))
        ni_obs = best.get(("net_income", year))
        oi_obs = best.get(("operating_income", year))

        # Defense in depth: never pair metrics from distinct companies in the same period
        primary = rev_obs or ni_obs or oi_obs
        if primary is None:
            continue
        entity = _entity_key(primary.doc)
        if ni_obs is not None and _entity_key(ni_obs.doc) != entity:
            ni_obs = None
        if oi_obs is not None and _entity_key(oi_obs.doc) != entity:
            oi_obs = None

        operating_margin = net_margin = None
        if rev_obs is not None and rev_obs.value_millions > 0:
            if oi_obs is not None:
                operating_margin = _margin(oi_obs, rev_obs).result
            if ni_obs is not None:
                net_margin = _margin(ni_obs, rev_obs).result
        display_name = primary.doc.get("display_name") or primary.doc["filename"]
        series.append(
            {
                "period": str(year),
                "revenue": round(rev_obs.value_millions, 2) if rev_obs is not None else None,
                "net_income": round(ni_obs.value_millions, 2) if ni_obs is not None else None,
                "operating_income": round(oi_obs.value_millions, 2) if oi_obs is not None else None,
                "gross_margin_pct": gross_margins[year][0].result if year in gross_margins else None,
                "operating_margin_pct": operating_margin,
                "net_margin_pct": net_margin,
                "source_label": f"{display_name} · p. {primary.table['page']}",
                "citation": _make_citation(
                    citation_id=f"ov_chart_{year}",
                    doc=primary.doc,
                    table=primary.table,
                    quote=primary.quote,
                ),
            }
        )
    return series


def _clean_label(text: str, limit: int) -> str:
    label = _WHITESPACE_RE.sub(" ", text).strip(" :")
    if len(label) > limit:
        return label[: limit - 1].rstrip() + "…"
    return label


def _stated_unit(text: str) -> str:
    if "%" in text or re.search(r"\b(?:percent|percentage)\b", text, re.IGNORECASE):
        return "%"
    compact = _CURRENCY_UNIT_RE.search(text)
    if compact:
        return compact.group(1) + compact.group(2).upper()
    symbol = next((char for char in text if char in _CURRENCY_SIGNS), "")
    suffix = _CELL_SCALE_RE.search(text) if symbol else None
    if suffix:
        return symbol + suffix.group(1).upper()
    scale = _SCALE_SUFFIX.get(detect_unit_scale(text).value, "")
    return (symbol or "$") + scale if scale else symbol


def _insight_number(text: str) -> float | None:
    if any(char in _CURRENCY_SIGNS for char in text):
        text = _CELL_SCALE_RE.sub("", text)
    return _parse_number(text)


def _table_insight_candidate(
    doc: dict[str, Any], table: dict[str, Any],
) -> tuple[tuple[float, int, int], dict[str, Any]] | None:
    rows = table["rows"]
    headers = table["headers"]
    raw_section = table.get("section") or ""
    caption = table.get("caption") or ""
    width = max(len(headers), max((len(row) for row in rows), default=0))
    bbox = table.get("bbox")
    if (
        not 3 <= len(rows) <= 30 or width < 2
        or not isinstance(bbox, list) or len(bbox) != 4
        or not all(isinstance(coord, (int, float)) and math.isfinite(coord) for coord in bbox)
        or bbox[0] >= bbox[2] or bbox[1] >= bbox[3]
        or _NOISY_TABLE_RE.search(raw_section) or _NOISY_TABLE_RE.search(caption)
    ):
        return None

    year_cols, start = _extract_year_columns(
        headers, None, width, rows=rows, caption=caption, include_percent_headers=True,
    )
    if start:
        headers = rows[0]
    elif not year_cols and all(not cell or _GENERIC_COLUMN_RE.fullmatch(cell) for cell in headers[1:]):
        possible_headers = rows[0][1:]
        if sum(bool(cell) for cell in possible_headers) >= 2 and all(
            _insight_number(cell) is None for cell in possible_headers
        ):
            headers, start = rows[0], 1

    distinct_years = {year for year, count in Counter(year_cols.values()).items() if count == 1}
    column_labels = {}
    column_units = {}
    for col in range(1, width):
        header = _text_cell(headers[col]) if col < len(headers) else ""
        column_units[col] = _stated_unit(header)
        if year_cols.get(col) in distinct_years:
            column_labels[col] = str(year_cols[col])
        elif header and not _GENERIC_COLUMN_RE.fullmatch(header):
            column_labels[col] = _clean_label(header, 40)

    table_unit = _stated_unit(caption.splitlines()[0]) if caption else ""
    scale_suffix = _SCALE_SUFFIX.get(table.get("unit_scale"), "")
    prepared_rows = []
    for row in rows[start:]:
        if not row:
            continue
        numbers = {col: value for col in range(1, len(row)) if (value := _insight_number(row[col])) is not None}
        if not numbers:
            continue
        label = _clean_label(row[0], 1000)
        if len(label) < 3 or len(label) > 100 or not any(char.isalpha() for char in label):
            continue
        if _DATE_LABEL_RE.fullmatch(label):
            continue

        units = {col: _stated_unit(row[col]) or column_units[col] for col in numbers}
        row_unit = _stated_unit(label)
        used_units = {unit for unit in units.values() if unit}
        inferred_unit = row_unit or (next(iter(used_units)) if len(used_units) == 1 else "")
        for col, unit in units.items():
            unit = unit or inferred_unit or table_unit
            units[col] = unit + scale_suffix if unit in _CURRENCY_SIGNS else unit
        prepared_rows.append((label, row, numbers, units))

    if not prepared_rows:
        return None
    default_unit = "$" + scale_suffix if scale_suffix else ""

    unit_counts: Counter[str] = Counter()
    for _, _, _, units in prepared_rows:
        unit_counts.update(unit or default_unit for unit in units.values())
    dominant_unit = unit_counts.most_common(1)[0][0]

    column_counts: Counter[int] = Counter()
    for _, _, _, units in prepared_rows:
        column_counts.update(col for col, unit in units.items() if (unit or default_unit) == dominant_unit)
    ranked_columns = sorted(
        column_counts,
        key=lambda col: (col in column_labels, column_counts[col], -col),
        reverse=True,
    )
    picked_columns = []
    labels_seen: set[str] = set()
    for col in ranked_columns:
        label = column_labels.get(col, f"Column {col}")
        if label.casefold() in labels_seen:
            continue
        picked_columns.append(col)
        labels_seen.add(label.casefold())
        if len(picked_columns) == 3:
            break
    picked_columns.sort()

    candidates = []
    for index, (label, raw, numbers, units) in enumerate(prepared_rows):
        values = [
            numbers.get(col) if (units.get(col) or default_unit) == dominant_unit else None
            for col in picked_columns
        ]
        if any(value is not None for value in values):
            filled = [value for value in values if value is not None]
            candidates.append(((len(filled), len(set(filled)) > 1, len(label) <= 60, -index), index, label, values, raw))
    if not candidates:
        return None
    non_zero_candidates = [
        item for item in candidates if any(val not in (None, 0.0) for val in item[3])
    ]
    if non_zero_candidates:
        candidates = non_zero_candidates

    picked_rows = []
    row_labels: set[str] = set()
    for _, index, label, values, raw in sorted(candidates, reverse=True):
        label = _clean_label(label, 60)
        if label.casefold() not in row_labels:
            picked_rows.append((index, label, values, raw))
            row_labels.add(label.casefold())
        if len(picked_rows) == 8:
            break
    picked_rows.sort()

    numeric_cells = sum(sum(value is not None for value in values) for _, _, values, _ in picked_rows)
    density = unit_counts.total() / (len(rows[start:]) * (width - 1))
    chart_density = numeric_cells / (len(picked_rows) * len(picked_columns))
    readable_rows = sum(len(label) <= 60 for label, *_ in prepared_rows) / len(rows[start:])
    header_quality = sum(col in column_labels for col in picked_columns) / len(picked_columns)
    series_quality = {1: 0.0, 2: 1.0, 3: 1.0, 4: 0.75}.get(len(column_counts), 0.25)
    # Penalize prose chopped into surplus columns, sparse data, and mixed units.
    width_quality = len(column_counts) / (width - 1)
    unit_quality = unit_counts[dominant_unit] / unit_counts.total()
    score = (density + chart_density) / 2 + readable_rows + header_quality + series_quality + width_quality + unit_quality
    title = _insight_title(caption, raw_section)
    section = raw_section or caption
    return (score, len(picked_rows), len(picked_columns)), {
        "title": _clean_label(title, 90) or f"Table on page {table['page']}",
        "doc_id": doc["doc_id"],
        "filename": doc["filename"],
        "page": table["page"],
        "section": section,
        "unit_label": dominant_unit,
        "series_labels": [column_labels.get(col, f"Column {col}") for col in picked_columns],
        "rows": [{"label": label, "values": values} for _, label, values, _ in picked_rows],
        "citation": _make_citation(
            citation_id=f"ov_table_{table['table_id']}", doc=doc, table=table,
            quote=" | ".join(cell for cell in picked_rows[0][3] if cell),
        ),
    }


def _insight_title(caption: str, section: str) -> str:
    for raw in caption.splitlines():
        line = _clean_label(raw, 1000)
        if (
            3 <= len(line) <= 85 and any(char.isalpha() for char in line)
            and line[0].isupper()
            and not line.endswith(".")
            and not line.startswith("(")
            and not re.match(r"^(?:year ended|fiscal|notes to consolidated)\b", line, re.IGNORECASE)
        ):
            return line
    if section:
        return section
    return next((line.strip() for line in caption.splitlines() if line.strip()), "")


def _profile_sections(
    doc_id: str, page_count: int, nodes: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    valid = [
        node for node in nodes
        if node["title"].strip() and 1 <= node["start_page"] <= node["end_page"] <= page_count
    ]
    if any(
        node["end_page"] > node["start_page"] and not _BARE_TOC_RE.fullmatch(node["title"].strip())
        for node in valid
    ):
        valid = [
            node for node in valid
            if not (
                node["end_page"] <= 6
                and _BARE_TOC_RE.fullmatch(node["title"].strip())
                and (node["start_page"] == node["end_page"] or not _PART_RE.match(node["title"].strip()))
            )
        ]
    roots = [node for node in valid if node["parent_id"] is None]
    parts = [node for node in roots if _PART_RE.match(node["title"].strip()) and node["end_page"] > node["start_page"]]
    if 1 <= len(parts) <= 2:
        sections = []
        for root in roots:
            children = [node for node in valid if node["parent_id"] == root["node_id"]] if root in parts else []
            sections.extend(children if len(children) >= 2 else [root])
        return sections
    if valid:
        return roots or valid

    # Keep document-wide coverage readable when a long PDF has no stored outline.
    band_size = max(10, ((page_count + 99) // 100) * 10)
    sections = []
    for start in range(1, page_count + 1, band_size):
        end = min(start + band_size - 1, page_count)
        sections.append({
            "node_id": f"{doc_id}_pages_{start}_{end}", "doc_id": doc_id,
            "title": f"Pages {start}–{end}" if start != end else f"Page {start}",
            "start_page": start, "end_page": end,
        })
    return sections


def _build_document_profile(store: AuditStore, documents: list[dict[str, Any]]) -> dict[str, Any] | None:
    if not documents:
        return None
    by_id = {doc["doc_id"]: doc for doc in documents}
    stats = store.get_document_profile_stats(list(by_id))
    lanes = Counter({"text": 0, "table": 0, "ocr": 0, "chart_vlm": 0})
    chunks_by_page: Counter[tuple[str, int]] = Counter()
    for row in stats["chunks"]:
        lanes[row["source_type"]] += row["count"]
        chunks_by_page[row["doc_id"], row["page"]] += row["count"]
    tables_by_page = {(row["doc_id"], row["page"]): row["count"] for row in stats["tables"]}

    nodes_by_doc: dict[str, list[dict[str, Any]]] = {}
    for node in stats["toc_nodes"]:
        nodes_by_doc.setdefault(node["doc_id"], []).append(node)
    last_evidence_page: Counter[str] = Counter()
    for did, page in {*chunks_by_page, *tables_by_page}:
        last_evidence_page[did] = max(last_evidence_page[did], page)

    sections = []
    total_pages = 0
    for did, doc in by_id.items():
        nodes = nodes_by_doc.get(did, [])
        page_count = doc["page_count"] or max(last_evidence_page[did], max((n["end_page"] for n in nodes), default=0))
        total_pages += page_count
        sections.extend(_profile_sections(did, page_count, nodes))
    sections.sort(key=lambda node: (
        node["start_page"] - node["end_page"], node["start_page"], node["doc_id"], node["node_id"],
    ))
    sections = sections[:10]
    anchors = store.get_section_citation_chunks([(node["doc_id"], node["start_page"]) for node in sections])

    coverage = []
    for node in sections:
        did, start, end = node["doc_id"], node["start_page"], node["end_page"]
        anchor = anchors.get((did, start), {})
        source = anchor.get("source_type", "text")
        confidence = anchor.get("confidence") or ("EXTRACTED" if anchor else "AMBIGUOUS")
        if source == "chart_vlm" and confidence == "EXTRACTED":
            confidence = "INFERRED"
        coverage.append({
            "id": f"{did}:{node['node_id']}" if len(by_id) > 1 else node["node_id"],
            "doc_id": did,
            "title": node["title"],
            "start_page": start,
            "end_page": end,
            "page_span": end - start + 1,
            "chunk_count": sum(chunks_by_page[(did, page)] for page in range(start, end + 1)),
            "table_count": sum(tables_by_page.get((did, page), 0) for page in range(start, end + 1)),
            "citation": _make_citation(
                citation_id=f"ov_section_{did}_{node['node_id']}", doc=by_id[did],
                table={**anchor, "page": start, "section": node["title"]},
                quote=anchor.get("quote") or f"{node['title']} (pages {start}–{end})",
                source_type=source, confidence=confidence,
            ),
        })
    return {
        "total_pages": total_pages,
        "total_chunks": chunks_by_page.total(),
        "total_tables": sum(tables_by_page.values()),
        "lane_counts": dict(lanes),
        "sections": coverage,
    }


def build_workspace_overview(
    store: AuditStore,
    workspace_id: str | None = None,
    doc_id: str | None = None,
) -> dict[str, Any]:
    """Compute a deterministic overview from stored tables, chunks, and document metadata."""
    if workspace_id is not None and store.get_workspace(workspace_id) is None:
        raise LookupError(f"Workspace '{workspace_id}' not found.")

    documents = store.list_documents(workspace_id=workspace_id)
    doc_ids = [doc["doc_id"] for doc in documents]
    if doc_id is not None and doc_id not in doc_ids:
        if workspace_id is None:
            raise LookupError(f"Document '{doc_id}' not found.")
        raise LookupError(f"Document '{doc_id}' not found in workspace '{workspace_id}'.")

    tables_by_doc: dict[str, list[dict[str, Any]]] = {did: [] for did in doc_ids}
    for table in store.list_tables_for_documents(doc_ids):
        tables_by_doc[table["doc_id"]].append(_normalize_table(table))

    documents_summary: list[dict[str, Any]] = []
    obs_by_doc: dict[str, list[_Observation]] = {}
    financial_document_count = 0

    for doc in documents:
        did = doc["doc_id"]
        doc_obs, metrics_found = _scan_document_observations(doc, tables_by_doc.get(did, []))
        obs_by_doc[did] = doc_obs
        has_financial = len(metrics_found) > 0
        if has_financial:
            financial_document_count += 1
        documents_summary.append(
            {
                "doc_id": did,
                "display_name": doc.get("display_name") or doc["filename"],
                "fiscal_year": doc.get("fiscal_year"),
                "has_financial_data": has_financial,
                "metrics_found": len(metrics_found),
            }
        )

    scoped_documents = [doc for doc in documents if doc_id is None or doc["doc_id"] == doc_id]
    insight_candidates = (
        _table_insight_candidate(doc, table)
        for doc in scoped_documents
        for table in tables_by_doc[doc["doc_id"]]
    )
    top_insight = max(
        (candidate for candidate in insight_candidates if candidate is not None),
        key=lambda candidate: candidate[0], default=None,
    )
    overview = {
        "workspace_id": workspace_id,
        "selected_doc_id": doc_id,
        "total_documents": len(documents),
        "financial_document_count": financial_document_count,
        "general_document_count": len(documents) - financial_document_count,
        "mode": "general" if documents else "empty",
        "documents_summary": documents_summary,
        "kpis": [],
        "chart_series": [],
        "table_insights": top_insight[1] if top_insight is not None else None,
        "document_profile": _build_document_profile(store, scoped_documents),
    }
    if financial_document_count == 0:
        return overview

    if doc_id is not None:
        selected_obs = obs_by_doc[doc_id]
    else:
        all_obs = [obs for did in doc_ids for obs in obs_by_doc.get(did, [])]
        obs_by_entity: dict[str, list[_Observation]] = {}
        for obs in all_obs:
            obs_by_entity.setdefault(_entity_key(obs.doc), []).append(obs)
        obs_by_entity = {
            key: observations for key, observations in obs_by_entity.items()
            if any(obs.metric != "cost_of_revenue" for obs in observations)
        }
        if len(obs_by_entity) > 1:
            def _entity_rank(item: tuple[str, list[_Observation]]) -> tuple[int, int, int, int, str, str]:
                ent_key, ent_obs = item
                top = max((obs for obs in ent_obs if obs.metric != "cost_of_revenue"), key=lambda obs: obs.sort_key)
                # (is_ops, is_primary, richness, doc_fy_rank, ingested_at, entity_key)
                return (top.sort_key[0], top.sort_key[1], top.sort_key[2], top.sort_key[4], top.sort_key[5], ent_key)

            _, selected_obs = max(obs_by_entity.items(), key=_entity_rank)
        else:
            selected_obs = all_obs

    best = _select_best_by_metric_year(selected_obs)
    if not best:
        return overview
    gross_margins = _gross_margins(best, selected_obs)

    kpis: list[dict[str, Any]] = []
    for builder in (
        lambda: _build_currency_kpi(
            kpi_id="revenue", label="Total Revenue", cit_prefix="rev", metric="revenue", best=best
        ),
        lambda: _build_gross_margin_kpi(gross_margins),
        lambda: _build_currency_kpi(
            kpi_id="operating_income",
            label="Operating Income",
            cit_prefix="oi",
            metric="operating_income",
            best=best,
        ),
        lambda: _build_currency_kpi(
            kpi_id="net_income", label="Net Income", cit_prefix="ni", metric="net_income", best=best
        ),
    ):
        kpi = builder()
        if kpi is not None:
            kpis.append(kpi)

    return {
        **overview,
        "mode": "financial",
        "kpis": kpis,
        "chart_series": _build_chart_series(best, gross_margins),
    }
