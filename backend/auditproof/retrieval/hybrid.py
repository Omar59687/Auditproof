"""Multi-year hybrid retrieval combining BM25, local vector cosine search, TOC navigation, and RRF."""

from __future__ import annotations

from contextlib import closing
import json
import math
from pathlib import Path
import re
import sqlite3
from typing import Any, Callable

from auditproof.retrieval.router import (
    QueryRoute,
    classify_query,
    extract_footnote_references,
)
from auditproof.storage import AuditStore

_STOP_WORDS: frozenset[str] = frozenset(
    {
        "a",
        "an",
        "and",
        "are",
        "as",
        "at",
        "be",
        "by",
        "did",
        "do",
        "does",
        "for",
        "from",
        "had",
        "has",
        "have",
        "how",
        "in",
        "is",
        "it",
        "its",
        "of",
        "on",
        "or",
        "s",
        "the",
        "their",
        "this",
        "to",
        "was",
        "were",
        "what",
        "when",
        "where",
        "which",
        "who",
        "why",
        "with",
    }
)

_QUANT_TOC_BOOSTS: tuple[tuple[str, float], ...] = (
    ("item 8", 3.0),
    ("financial statements", 2.5),
    ("statements of operations", 3.0),
    ("income statement", 2.5),
    ("balance sheets", 2.5),
    ("balance sheet", 2.5),
    ("cash flows", 2.5),
    ("cash flow", 2.5),
    ("selected financial", 2.0),
    ("consolidated statements", 2.0),
)

_NARRATIVE_TOC_BOOSTS: tuple[tuple[str, float], ...] = (
    ("item 1a", 3.0),
    ("risk factors", 3.0),
    ("item 7", 2.5),
    ("management's discussion", 2.5),
    ("management discussion", 2.5),
    ("md&a", 2.5),
    ("item 3", 2.0),
    ("legal proceedings", 2.0),
    ("accounting policies", 2.0),
    ("item 1", 1.5),
)

_VECTOR_SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS chunk_embeddings (
    chunk_id TEXT PRIMARY KEY,
    doc_id TEXT NOT NULL,
    vector_json TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_chunk_embeddings_doc_id
    ON chunk_embeddings(doc_id);
"""

_SOURCE_TYPE_MULTIPLIERS: dict[QueryRoute, dict[str, float]] = {
    "QUANT": {
        "table": 1.35,
        "text": 1.0,
        "ocr": 1.0,
        "chart_vlm": 0.65,
    },
    "NARRATIVE": {
        "text": 1.25,
        "ocr": 1.20,
        "table": 0.95,
        "chart_vlm": 0.70,
    },
    "MIXED": {
        "table": 1.05,
        "text": 1.05,
        "ocr": 1.0,
        "chart_vlm": 0.70,
    },
}

_TOKEN_RE = re.compile(r"[a-z0-9]+")

_CHART_VLM_RERANK_PENALTY = 0.75

_REQUIRED_STATEMENT_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    (
        "income",
        re.compile(
            r"\b(?:revenue|revenues|net sales|operating income|operating profit|"
            r"gross profit|gross margins?|operating margins?|ebitda|cogs|cost of sales|"
            r"cost of revenue|cost of goods|net income|net interest income|eps|income statements?|"
            r"statements? of operations|dpo|days payable|dso|days sales|"
            r"roa|return on assets|roe|margin|inventory turnover|"
            r"high growth|sales grew|financials.*high growth|capital[\s-]*intensive)\b",
            re.IGNORECASE,
        ),
    ),
    (
        "balance",
        re.compile(
            r"\b(?:balance sheets?|statements? of financial position|total assets|assets|liabilities|"
            r"stockholders.? equity|shareholders.? equity|debt|accounts payable|"
            r"accounts receivable|inventory|inventories|inventory turnover|ppne|pp&e|ppe|"
            r"property,? plant|working capital|dpo|days payable|dso|days sales|"
            r"roa|return on assets|roe|current ratio|quick ratio|liquidity|"
            r"capital[\s-]*intensive|asset base|fixed assets)\b",
            re.IGNORECASE,
        ),
    ),
    (
        "cashflow",
        re.compile(
            r"\b(?:cash flow|cash flows|capex|capital expenditure|"
            r"capital expenditures|capital spending|depreciation|amortization|"
            r"d&a|ebitda|free cash flow|fcf|operating cash|"
            r"investing activities|financing activities)\b",
            re.IGNORECASE,
        ),
    ),
)

_PRIMARY_STATEMENT_HEADER_PATTERNS: dict[str, re.Pattern[str]] = {
    "income": re.compile(
        r"consolidated\s+statements?\s+of\s+(?:income|operations|earnings)|"
        r"statements?\s+of\s+consolidated\s+(?:income|operations|earnings)",
        re.IGNORECASE,
    ),
    "balance": re.compile(
        r"consolidated\s+balance\s+shee\s*ts?|"
        r"consolidated\s+statements?\s+of\s+financial\s+position",
        re.IGNORECASE,
    ),
    "cashflow": re.compile(
        r"consolidated\s+statements?\s+of\s+cash\s+flow\s*s?",
        re.IGNORECASE,
    ),
}

_TOC_ITEM_RE = re.compile(r"\bItem\s+\d+[A-B]?\b", re.IGNORECASE)
_NOTE_PREFIX_RE = re.compile(r"^\s*note\s+\d+\b", re.IGNORECASE)
_NOTE_SECTION_RE = re.compile(r"\bnote\s+\d+\b", re.IGNORECASE)
_PROSE_STATEMENT_REF_RE = re.compile(
    r"(?:see|in|on|from|per|refer\s+to|of|to|under)\s+(?:our\s+|the\s+)?$",
    re.IGNORECASE,
)
_PROSE_LINE_CLUE_RE = re.compile(
    r"\b(?:recorded|included|reflected|reclassified|presented|following|"
    r"except\s+for|pursuant|table\s+is|summary\s+of|see\s+note)\b",
    re.IGNORECASE,
)
_COMMA_LOWER_RE = re.compile(r"^\s*,\s*[a-z]")


def _is_toc_index_chunk(content: str, head_lower: str, digits: int) -> bool:
    """Return True for SEC Table of Contents or multi-statement Index directory pages."""
    if len(_TOC_ITEM_RE.findall(content)) >= 3:
        return True
    if "index to consolidated" in head_lower:
        sample = content[:1200]
        distinct_headers = sum(
            1
            for pattern in _PRIMARY_STATEMENT_HEADER_PATTERNS.values()
            if pattern.search(sample)
        )
        return distinct_headers >= 2 or digits < 80
    return False


def _is_standalone_statement_heading(
    head: str,
    head_match: re.Match[str] | None,
    section_match: re.Match[str] | None,
) -> bool:
    """Return True when the statement header is a real section/title rather than a prose mention."""
    if section_match is not None:
        return True
    if head_match is None or head_match.start() >= 260:
        return False
    line_start = head.rfind("\n", 0, head_match.start()) + 1
    line_end = head.find("\n", head_match.end())
    if line_end == -1:
        line_end = len(head)
    line = head[line_start:line_end].strip()
    if len(line) > 100:
        return False
    prefix = head[max(0, head_match.start() - 40) : head_match.start()]
    if _PROSE_STATEMENT_REF_RE.search(prefix):
        return False
    suffix = head[head_match.end() : line_end]
    if _COMMA_LOWER_RE.match(suffix):
        return False
    if _PROSE_LINE_CLUE_RE.search(line):
        return False
    return True
_LIST_MARKER_RE = re.compile(
    r"(?:(?:^|[\s:;,.])(?:\d{1,2}\)|\(\d{1,2}\)|\([a-zA-Z]\)|[•▪◦●])\s+|(?:^|\n)\s*[\-\*]\s+)"
)


def _looks_like_continued_list(content: str) -> bool:
    """Return True when a non-table text chunk contains list markers and ends mid-list."""
    stripped = (content or "").strip()
    if not stripped or len(_LIST_MARKER_RE.findall(stripped)) < 2:
        return False
    # Strip trailing standalone page-number footer lines (e.g. ";\n2").
    tail = re.sub(r"(?:\s*\n\s*\d{1,4})+\s*$", "", stripped).rstrip()
    if not tail:
        return False
    return tail[-1] in (";", ",", ":") or not tail.endswith((".", "!", "?"))


def _looks_like_mid_sentence_wrap(trigger_content: str, next_page_first_content: str) -> bool:
    """Return True when a prose chunk wraps mid-sentence onto the next page's first chunk."""
    if not (trigger_content or "").strip():
        return False
    next_lstrip = (next_page_first_content or "").lstrip()
    if not next_lstrip:
        return False
    first = next_lstrip[0]
    return "a" <= first <= "z"


def _natural_chunk_sort_key(chunk_id: str) -> tuple[Any, ...]:
    """Sort key that orders numeric suffixes naturally (e.g., txt_2 before txt_10)."""
    parts = re.split(r"(\d+)", chunk_id)
    return tuple(int(part) if part.isdigit() else part.lower() for part in parts)

_FINANCIAL_SYNONYMS: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("ebitda", ("operating", "profit", "income", "depreciation", "amortization", "revenue")),
    ("capital expenditures", ("capital", "spending", "property", "plant", "equipment", "additions")),
    ("capital expenditure", ("capital", "spending", "property", "plant", "equipment", "additions")),
    ("capex", ("capital", "spending", "property", "plant", "equipment", "additions")),
    ("operating income", ("operating", "profit")),
    ("operating profit", ("operating", "income")),
    ("revenues", ("net", "sales")),
    ("revenue", ("net", "sales")),
    ("net sales", ("revenue",)),
    ("days payable", ("accounts", "payable", "cost", "sales")),
    ("dpo", ("accounts", "payable", "cost", "sales")),
    ("days sales", ("accounts", "receivable", "revenue")),
    ("dso", ("accounts", "receivable", "revenue")),
    ("return on assets", ("net", "income", "total", "assets")),
    ("roa", ("net", "income", "total", "assets")),
    ("ppne", ("property", "plant", "equipment", "net")),
    ("pp e", ("property", "plant", "equipment", "net")),
    ("ppe", ("property", "plant", "equipment", "net")),
    ("legal battles", ("legal", "proceedings", "contingencies", "claims")),
    ("lawsuits", ("legal", "proceedings", "contingencies", "claims")),
    ("litigation", ("legal", "proceedings", "contingencies", "claims")),
    ("geographies", ("divisions", "segments", "operations", "countries")),
    ("geographic", ("divisions", "segments", "operations", "countries")),
    ("regions", ("divisions", "segments", "operations", "countries")),
)


def _content_tokens(text: str) -> list[str]:
    cleaned = re.sub(r"['’]s\b", "", text, flags=re.IGNORECASE)
    return [tok for tok in _TOKEN_RE.findall(cleaned.lower()) if tok not in _STOP_WORDS]


def _expand_financial_tokens(question: str) -> list[str]:
    """Expand query tokens with canonical SEC 10-K financial synonyms, preserving order."""
    tokens = _content_tokens(question)
    seen = set(tokens)
    normalized = " ".join(_TOKEN_RE.findall(re.sub(r"['’]s\b", "", question.lower())))
    for phrase, synonyms in _FINANCIAL_SYNONYMS:
        if re.search(rf"\b{re.escape(phrase)}\b", normalized):
            for syn in synonyms:
                if syn not in seen:
                    seen.add(syn)
                    tokens.append(syn)
    return tokens


def _bm25_query_text(question: str) -> str:
    """Drop stop words and expand financial synonyms for higher FTS5 recall."""
    tokens = _expand_financial_tokens(question)
    return " ".join(tokens) if tokens else question


def _detect_required_statements(question: str) -> list[str]:
    """Return ordered deduplicated subset of primary financial statements needed for question."""
    if not question:
        return []
    return [
        stmt_type
        for stmt_type, pattern in _REQUIRED_STATEMENT_PATTERNS
        if pattern.search(question)
    ]


def _find_primary_statement_chunks(
    chunk_map: dict[str, dict[str, Any]],
    statement_types: list[str],
    allowed_doc_ids: list[str],
) -> list[str]:
    """Locate the highest-quality primary SEC statement chunk per required statement type.

    Searches strictly within the already-isolated ``chunk_map`` and ``allowed_doc_ids``,
    skipping TOC index pages and footnote narrative pages when real statements exist.
    For borderless ``text`` statements, expands up to 2 substantive sibling ``text`` chunks
    from the same ``(doc_id, page)`` (prioritizing chunks with >= 6 digits), up to 6 total
    pinned IDs across at most 3 distinct statement picks.
    """
    if not statement_types or not chunk_map or not allowed_doc_ids:
        return []

    chunks_by_doc: dict[str, list[tuple[str, dict[str, Any]]]] = {
        doc_id: [] for doc_id in allowed_doc_ids
    }
    for cid, chunk in chunk_map.items():
        doc_id = str(chunk.get("doc_id") or "")
        if doc_id in chunks_by_doc:
            chunks_by_doc[doc_id].append((cid, chunk))

    primary_picks: list[tuple[str, str]] = []
    continuation_by_primary: dict[str, str] = {}
    seen_primary: set[str] = set()

    for doc_id in allowed_doc_ids:
        doc_chunks = chunks_by_doc[doc_id]
        if not doc_chunks:
            continue

        for stmt_type in statement_types:
            if len(primary_picks) >= 3:
                break
            header_re = _PRIMARY_STATEMENT_HEADER_PATTERNS.get(stmt_type)
            if header_re is None:
                continue

            primary_candidates: list[tuple[float, int, str]] = []
            note_fallbacks: list[tuple[float, int, str]] = []
            early_fallbacks: list[tuple[float, int, str]] = []
            mention_fallbacks: list[tuple[float, int, str]] = []

            for cid, chunk in doc_chunks:
                content = str(chunk.get("content") or "")
                head = content[:450]
                section = str(chunk.get("section") or "")
                head_match = header_re.search(head)
                section_match = header_re.search(section)
                if head_match is None and section_match is None:
                    continue

                length = len(content)
                digits = sum(ch.isdigit() for ch in content)
                # Skip Table of Contents directory pages listing many SEC Items or statement indices.
                head_lower = head.lower()
                if _is_toc_index_chunk(content, head_lower, digits):
                    continue

                density = digits / max(length, 1)
                is_table = (
                    1.0
                    if (chunk.get("source_type") == "table" and length >= 300 and digits >= 20)
                    else 0.0
                )
                substantive = 0.5 if length >= 300 else 0.0

                title_early = 0.0
                if head_match is not None and head_match.start() < 150:
                    prefix = head[: head_match.start()]
                    if not _PROSE_STATEMENT_REF_RE.search(prefix):
                        title_early = 0.4

                continued_penalty = -0.3 if "(continued)" in head_lower else 0.0
                report_penalty = (
                    -0.5
                    if (
                        "report of independent" in head_lower
                        or "consent of independent" in head_lower
                    )
                    else 0.0
                )
                score = (
                    is_table
                    + (density * 3.0)
                    + substantive
                    + title_early
                    + continued_penalty
                    + report_penalty
                )
                page = int(chunk.get("page") or 0)

                is_note = bool(
                    _NOTE_PREFIX_RE.match(content[:120]) or _NOTE_SECTION_RE.search(section)
                )
                is_heading = _is_standalone_statement_heading(head, head_match, section_match)

                if is_note:
                    note_fallbacks.append((score, page, cid))
                elif not is_heading:
                    mention_fallbacks.append((score, page, cid))
                elif page <= 3:
                    early_fallbacks.append((score, page, cid))
                else:
                    primary_candidates.append((score, page, cid))

            pool = primary_candidates or early_fallbacks or note_fallbacks or mention_fallbacks
            if not pool:
                continue

            pool.sort(key=lambda item: (-item[0], item[1], item[2]))
            _best_score, best_page, best_cid = pool[0]
            if best_cid not in seen_primary:
                seen_primary.add(best_cid)
                primary_picks.append((doc_id, best_cid))
                # Include adjacent continuation page for 2-page split Balance Sheet / Cash Flow.
                if stmt_type in ("balance", "cashflow"):
                    for _cand_score, cand_page, cand_cid in pool[1:]:
                        if cand_cid in seen_primary:
                            continue
                        if cand_page not in (best_page + 1, best_page - 1):
                            continue
                        cand_content = str(chunk_map[cand_cid].get("content") or "")
                        if len(cand_content) >= 300 and sum(ch.isdigit() for ch in cand_content) >= 20:
                            continuation_by_primary[best_cid] = cand_cid
                            break
        if len(primary_picks) >= 3:
            break

    # Reserve all primary picks first, then 2-page statement continuations, so
    # earlier sibling text expansion never crowds out subsequent statements.
    remaining_sibling_budget = max(0, 6 - len(primary_picks))
    reserved_continuations: dict[str, str] = {}
    reserved_cont_ids: set[str] = set()
    for _doc_id, best_cid in primary_picks:
        if remaining_sibling_budget <= 0:
            break
        adj_cid = continuation_by_primary.get(best_cid)
        if adj_cid and adj_cid not in seen_primary and adj_cid not in reserved_cont_ids:
            reserved_continuations[best_cid] = adj_cid
            reserved_cont_ids.add(adj_cid)
            remaining_sibling_budget -= 1

    guaranteed: list[str] = []
    seen_ids: set[str] = set()

    for doc_id, best_cid in primary_picks:
        group = [best_cid]
        seen_ids.add(best_cid)
        adj_cid = reserved_continuations.get(best_cid)
        if adj_cid and adj_cid not in seen_ids:
            group.append(adj_cid)
            seen_ids.add(adj_cid)

        best_chunk = chunk_map[best_cid]
        best_source_type = best_chunk.get("source_type")
        best_length = len(str(best_chunk.get("content") or ""))
        if remaining_sibling_budget > 0 and (
            best_source_type == "text"
            or (best_source_type == "table" and best_length < 500)
        ):
            best_page = int(best_chunk.get("page") or 0)
            sibling_candidates: list[tuple[bool, tuple[Any, ...], str]] = []
            for cid, chunk in chunks_by_doc[doc_id]:
                if cid in seen_primary or cid in reserved_cont_ids or cid in seen_ids:
                    continue
                if int(chunk.get("page") or 0) != best_page:
                    continue
                if chunk.get("source_type") != "text":
                    continue
                content = str(chunk.get("content") or "")
                digits = sum(ch.isdigit() for ch in content)
                if len(content) < 120 and digits == 0:
                    continue
                sibling_candidates.append((digits < 6, _natural_chunk_sort_key(cid), cid))
            sibling_candidates.sort()
            limit = min(2, remaining_sibling_budget)
            for _, _, sib_cid in sibling_candidates[:limit]:
                group.append(sib_cid)
                seen_ids.add(sib_cid)
                remaining_sibling_budget -= 1

        if len(group) > 1:
            group.sort(
                key=lambda cid: (int(chunk_map[cid].get("page") or 0), _natural_chunk_sort_key(cid))
            )

        guaranteed.extend(group)

    return guaranteed


def _min_max_normalize(values: list[float]) -> list[float]:
    if not values:
        return []
    lo = min(values)
    hi = max(values)
    if hi == lo:
        return [1.0] * len(values)
    span = hi - lo
    return [(v - lo) / span for v in values]


def _fuse_rerank_scores(
    reranked: list[dict[str, Any]],
    route: QueryRoute,
) -> list[dict[str, Any]]:
    """Blend normalized cross-encoder rerank_score with pre-rerank RRF score by route."""
    if not reranked:
        return []

    rrf_raw = [float(item.get("score") or 0.0) for item in reranked]
    rerank_raw: list[float] = []
    for item in reranked:
        raw_val = item.get("rerank_score")
        score = (
            float(raw_val)
            if isinstance(raw_val, (int, float)) and not isinstance(raw_val, bool)
            else 0.0
        )
        if item.get("source_type") == "chart_vlm":
            score *= _CHART_VLM_RERANK_PENALTY
        rerank_raw.append(score)

    rrf_norms = _min_max_normalize(rrf_raw)
    rerank_norms = _min_max_normalize(rerank_raw)

    fused: list[dict[str, Any]] = []
    for item, rrf_norm, rerank_norm in zip(reranked, rrf_norms, rerank_norms):
        entry = dict(item)
        if route == "NARRATIVE":
            blended = 0.75 * rerank_norm + 0.25 * rrf_norm
        else:
            blended = 0.40 * rerank_norm + 0.60 * rrf_norm
            if route == "QUANT" and entry.get("source_type") == "table":
                blended += 0.10
        entry["fused_score"] = blended
        fused.append(entry)

    fused.sort(key=lambda entry: (-float(entry["fused_score"]), str(entry.get("chunk_id") or "")))
    return fused


def _pin_primary_statements(
    top_chunks: list[dict[str, Any]],
    pinned_ids: list[str],
    candidates_by_id: dict[str, dict[str, Any]],
    chunk_map: dict[str, dict[str, Any]],
    top_k: int,
    max_pins: int | None = None,
) -> list[dict[str, Any]]:
    """Ensure missing primary financial statement chunks occupy guaranteed top slots."""
    if not pinned_ids or top_k <= 0:
        return top_chunks[:top_k]

    if max_pins is not None:
        if max_pins <= 0:
            return top_chunks[:top_k]
        effective_pinned = pinned_ids[:max_pins]
        max_slot = min(max_pins, top_k)
    else:
        effective_pinned = pinned_ids
        max_slot = min(max(4, len(effective_pinned)), top_k)

    check_limit = max(5, max_slot)
    result = list(top_chunks[:top_k])
    present_ids = {str(c["chunk_id"]) for c in result[:check_limit]}
    missing = [cid for cid in effective_pinned if cid not in present_ids and cid in chunk_map]
    if not missing:
        return result

    to_insert: list[dict[str, Any]] = []
    for cid in missing:
        entry = dict(candidates_by_id.get(cid) or chunk_map[cid])
        entry.setdefault("score", 0.0)
        to_insert.append(entry)

    pinned_set = set(effective_pinned)
    kept_front = [c for c in result if str(c["chunk_id"]) in pinned_set]
    displaced = [c for c in result if str(c["chunk_id"]) not in pinned_set]

    pin_block = (kept_front + to_insert)[:max_slot]
    overflow_pins = (kept_front + to_insert)[max_slot:]
    combined = pin_block + displaced + overflow_pins

    deduped: list[dict[str, Any]] = []
    seen: set[str] = set()
    for c in combined:
        cid = str(c["chunk_id"])
        if cid in seen:
            continue
        seen.add(cid)
        deduped.append(c)
        if len(deduped) >= top_k:
            break
    return deduped


def _cosine_similarity(vec_a: list[float], vec_b: list[float]) -> float:
    if len(vec_a) != len(vec_b):
        raise ValueError(f"Vector dimension mismatch: {len(vec_a)} != {len(vec_b)}")
    if not vec_a:
        return 0.0
    dot = 0.0
    norm_a_sq = 0.0
    norm_b_sq = 0.0
    for a, b in zip(vec_a, vec_b):
        dot += a * b
        norm_a_sq += a * a
        norm_b_sq += b * b
    if norm_a_sq == 0.0 or norm_b_sq == 0.0:
        return 0.0
    return dot / (math.sqrt(norm_a_sq) * math.sqrt(norm_b_sq))


def reciprocal_rank_fusion(
    ranked_lists: list[list[str]],
    k: int = 60,
    weights: list[float] | None = None,
) -> list[tuple[str, float]]:
    """Fuse multiple ranked ID lists using weighted Reciprocal Rank Fusion."""
    if k < 0:
        raise ValueError(f"k must be non-negative, got {k}")

    if weights is None:
        effective_weights = [1.0] * len(ranked_lists)
    else:
        if len(weights) != len(ranked_lists):
            raise ValueError(
                f"weights length ({len(weights)}) must match ranked_lists length ({len(ranked_lists)})"
            )
        effective_weights = [float(w) for w in weights]

    scores: dict[str, float] = {}
    for ranked_ids, weight in zip(ranked_lists, effective_weights):
        if weight == 0.0:
            continue
        seen_in_list: set[str] = set()
        rank = 0
        for item_id in ranked_ids:
            if item_id in seen_in_list:
                continue
            seen_in_list.add(item_id)
            rank += 1
            scores[item_id] = scores.get(item_id, 0.0) + weight / (k + rank)

    return sorted(scores.items(), key=lambda pair: (-pair[1], pair[0]))


class LocalVectorIndex:
    """Lightweight single-file SQLite embedding store using pure-stdlib cosine similarity."""

    def __init__(self, db_path: Path) -> None:
        self.db_path = Path(db_path)
        if str(self.db_path) != ":memory:":
            self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._init_schema()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.db_path))
        conn.row_factory = sqlite3.Row
        return conn

    def _init_schema(self) -> None:
        with closing(self._connect()) as conn:
            conn.execute("PRAGMA journal_mode = WAL;")
            conn.executescript(_VECTOR_SCHEMA_SQL)
            conn.commit()

    def upsert_embeddings(self, doc_id: str, items: list[tuple[str, list[float]]]) -> None:
        """Insert or update embeddings for chunks belonging to doc_id."""
        if not items:
            return
        rows = [
            (chunk_id, doc_id, json.dumps([float(v) for v in vec]))
            for chunk_id, vec in items
        ]
        with closing(self._connect()) as conn:
            with conn:
                conn.executemany(
                    """
                    INSERT INTO chunk_embeddings (chunk_id, doc_id, vector_json)
                    VALUES (?, ?, ?)
                    ON CONFLICT(chunk_id) DO UPDATE SET
                        doc_id = excluded.doc_id,
                        vector_json = excluded.vector_json
                    """,
                    rows,
                )

    def delete_document(self, doc_id: str) -> None:
        """Delete all stored embeddings for a document."""
        with closing(self._connect()) as conn:
            with conn:
                conn.execute("DELETE FROM chunk_embeddings WHERE doc_id = ?", (doc_id,))

    def search(
        self,
        query_vector: list[float],
        allowed_chunk_ids: set[str] | None = None,
        limit: int = 20,
    ) -> list[tuple[str, float]]:
        """Return top-limit (chunk_id, cosine_similarity) hits, optionally filtered to allowed IDs."""
        if limit <= 0:
            return []
        if allowed_chunk_ids is not None and not allowed_chunk_ids:
            return []

        q_vec = [float(v) for v in query_vector]
        scored: list[tuple[str, float]] = []

        with closing(self._connect()) as conn:
            if allowed_chunk_ids is not None and len(allowed_chunk_ids) <= 900:
                id_list = list(allowed_chunk_ids)
                placeholders = ", ".join("?" for _ in id_list)
                rows = conn.execute(
                    f"SELECT chunk_id, vector_json FROM chunk_embeddings WHERE chunk_id IN ({placeholders})",
                    id_list,
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT chunk_id, vector_json FROM chunk_embeddings"
                ).fetchall()

        for row in rows:
            chunk_id = str(row["chunk_id"])
            if allowed_chunk_ids is not None and chunk_id not in allowed_chunk_ids:
                continue
            vec = json.loads(row["vector_json"])
            sim = _cosine_similarity(q_vec, vec)
            scored.append((chunk_id, sim))

        scored.sort(key=lambda pair: (-pair[1], pair[0]))
        return scored[:limit]


def score_toc_nodes(
    question: str,
    toc_nodes: list[dict[str, Any]],
    route: QueryRoute,
) -> list[int]:
    """Score PageIndex-style TOC nodes against question and route, returning ranked page numbers."""
    if not toc_nodes:
        return []

    q_tokens = set(_expand_financial_tokens(question))
    explicit_refs = [ref.lower() for ref in extract_footnote_references(question)]

    route_boosts: tuple[tuple[str, float], ...]
    if route == "QUANT":
        route_boosts = _QUANT_TOC_BOOSTS
    elif route == "NARRATIVE":
        route_boosts = _NARRATIVE_TOC_BOOSTS
    else:
        route_boosts = ()

    scored_nodes: list[tuple[float, int, int, int, str]] = []
    for node in toc_nodes:
        title = str(node.get("title") or "").lower()
        summary = str(node.get("summary") or "").lower()
        start_page = int(node.get("start_page") or 0)
        end_page = int(node.get("end_page") or start_page)
        if start_page <= 0 or end_page < start_page:
            continue

        title_tokens = set(_content_tokens(title))
        summary_tokens = set(_content_tokens(summary))

        score = 0.0
        if q_tokens:
            score += 2.0 * len(q_tokens & title_tokens)
            score += 1.0 * len(q_tokens & summary_tokens)

        for ref in explicit_refs:
            # Match whole reference token sequence (e.g. "item 1" should not boost "item 1a").
            if re.search(rf"\b{re.escape(ref)}\b", title):
                score += 5.0
            elif re.search(rf"\b{re.escape(ref)}\b", summary):
                score += 2.0

        for phrase, boost in route_boosts:
            if re.search(rf"\b{re.escape(phrase)}\b", title):
                score += boost
            elif phrase in summary:
                score += boost * 0.4

        if score > 0.0:
            span = end_page - start_page + 1
            node_id = str(node.get("node_id") or "")
            scored_nodes.append((score, -span, -start_page, start_page, f"{end_page}:{node_id}"))

    if not scored_nodes:
        return []

    scored_nodes.sort(key=lambda item: (-item[0], -item[1], item[3], item[4]))

    pages: list[int] = []
    seen_pages: set[int] = set()
    for _score, _neg_span, _neg_start, start_page, tail in scored_nodes:
        end_page = int(tail.split(":", 1)[0])
        for page in range(start_page, end_page + 1):
            if page not in seen_pages:
                seen_pages.add(page)
                pages.append(page)

    return pages


class HybridRetriever:
    """Multi-year hybrid retriever combining metadata isolation, BM25, vector search, TOC, and reranking."""

    def __init__(
        self,
        store: AuditStore,
        vector_index: LocalVectorIndex | None = None,
        embed_fn: Callable[[str], list[float]] | None = None,
        rerank_fn: Callable[[str, list[dict[str, Any]]], list[dict[str, Any]]] | None = None,
    ) -> None:
        self.store = store
        self.vector_index = vector_index
        self.embed_fn = embed_fn
        self.rerank_fn = rerank_fn

    def _load_allowed_chunks(self, doc_ids: list[str]) -> dict[str, dict[str, Any]]:
        if not doc_ids:
            return {}
        placeholders = ", ".join("?" for _ in doc_ids)
        sql = f"""
            SELECT
                c.chunk_id,
                c.doc_id,
                d.filename,
                d.company,
                d.ticker,
                d.fiscal_year,
                d.doc_type,
                c.page,
                c.section,
                c.source_type,
                c.confidence,
                c.bbox_json,
                c.unit_scale,
                c.content,
                c.summary
            FROM chunks c
            JOIN documents d ON d.doc_id = c.doc_id
            WHERE c.doc_id IN ({placeholders})
            ORDER BY c.doc_id ASC, c.page ASC, c.chunk_id ASC
        """
        with closing(self.store._connect()) as conn:
            rows = conn.execute(sql, doc_ids).fetchall()

        chunks: dict[str, dict[str, Any]] = {}
        for row in rows:
            bbox_raw = row["bbox_json"]
            chunks[row["chunk_id"]] = {
                "chunk_id": row["chunk_id"],
                "doc_id": row["doc_id"],
                "filename": row["filename"],
                "company": row["company"],
                "ticker": row["ticker"],
                "fiscal_year": row["fiscal_year"],
                "doc_type": row["doc_type"],
                "page": row["page"],
                "section": row["section"],
                "source_type": row["source_type"],
                "confidence": row["confidence"],
                "bbox": json.loads(bbox_raw) if bbox_raw else None,
                "unit_scale": row["unit_scale"],
                "content": row["content"],
                "summary": row["summary"],
            }
        return chunks

    def _source_priority(self, route: QueryRoute, source_type: str) -> int:
        if route == "QUANT":
            order = {"table": 0, "text": 1, "ocr": 2, "chart_vlm": 3}
        elif route == "NARRATIVE":
            order = {"text": 0, "ocr": 1, "table": 2, "chart_vlm": 3}
        else:
            order = {"table": 0, "text": 0, "ocr": 1, "chart_vlm": 2}
        return order.get(source_type, 2)

    def retrieve(
        self,
        question: str,
        *,
        company: str | None = None,
        fiscal_years: list[int] | None = None,
        doc_ids: list[str] | None = None,
        top_k: int = 8,
    ) -> dict[str, Any]:
        """Retrieve ranked, metadata-isolated evidence chunks for an auditor question."""
        route = classify_query(question)
        if top_k <= 0 or not question.strip():
            return {"route": route, "chunks": [], "toc_pages": []}

        docs = self.store.list_documents(company=company, fiscal_years=fiscal_years)
        if doc_ids:
            doc_id_filter = set(doc_ids)
            docs = [d for d in docs if d["doc_id"] in doc_id_filter]

        allowed_doc_ids = [str(d["doc_id"]) for d in docs]
        if not allowed_doc_ids:
            return {"route": route, "chunks": [], "toc_pages": []}

        chunk_map = self._load_allowed_chunks(allowed_doc_ids)
        allowed_chunk_ids = set(chunk_map.keys())
        if not allowed_chunk_ids:
            return {"route": route, "chunks": [], "toc_pages": []}

        # 1. BM25 lexical search with strict SQL metadata isolation.
        bm25_hits = self.store.search_bm25(
            _bm25_query_text(question),
            company=company,
            fiscal_years=fiscal_years,
            doc_ids=allowed_doc_ids,
            limit=50,
        )
        bm25_scores = {h["chunk_id"]: h["score"] for h in bm25_hits}
        bm25_ranked_ids = [h["chunk_id"] for h in bm25_hits]

        # 2. PageIndex-style TOC navigation per allowed document.
        chunks_by_doc_page: dict[tuple[str, int], list[str]] = {}
        for cid, chunk in chunk_map.items():
            key = (str(chunk["doc_id"]), int(chunk["page"]))
            chunks_by_doc_page.setdefault(key, []).append(cid)

        toc_ranked_ids: list[str] = []
        candidate_pages: list[int] = []
        seen_pages: set[int] = set()
        for doc_id in allowed_doc_ids:
            toc_nodes = self.store.get_toc_nodes(doc_id)
            doc_pages = score_toc_nodes(question, toc_nodes, route)
            for page in doc_pages:
                if page not in seen_pages:
                    seen_pages.add(page)
                    candidate_pages.append(page)
                page_chunk_ids = chunks_by_doc_page.get((doc_id, page), [])
                page_chunk_ids_sorted = sorted(
                    page_chunk_ids,
                    key=lambda cid: (
                        self._source_priority(route, str(chunk_map[cid]["source_type"])),
                        cid,
                    ),
                )
                toc_ranked_ids.extend(page_chunk_ids_sorted)

        # 3. Optional local vector cosine similarity search.
        vector_scores: dict[str, float] = {}
        vec_ranked_ids: list[str] = []
        if self.vector_index is not None and self.embed_fn is not None:
            query_vec = self.embed_fn(question)
            vec_hits = self.vector_index.search(
                query_vec,
                allowed_chunk_ids=allowed_chunk_ids,
                limit=50,
            )
            vector_scores = {cid: score for cid, score in vec_hits}
            vec_ranked_ids = [cid for cid, _ in vec_hits]

        # 4. Reciprocal Rank Fusion.
        ranked_lists: list[list[str]] = []
        weights: list[float] = []
        if bm25_ranked_ids:
            ranked_lists.append(bm25_ranked_ids)
            weights.append(1.0)
        if vec_ranked_ids:
            ranked_lists.append(vec_ranked_ids)
            weights.append(1.0)
        if toc_ranked_ids:
            ranked_lists.append(toc_ranked_ids)
            weights.append(0.7)

        if not ranked_lists:
            return {"route": route, "chunks": [], "toc_pages": candidate_pages}

        fused = reciprocal_rank_fusion(ranked_lists, k=60, weights=weights)

        # 5. Route-aware source-type boost (keeps chart_vlm below table for QUANT queries).
        multipliers = _SOURCE_TYPE_MULTIPLIERS[route]
        boosted: list[tuple[str, float]] = []
        for cid, rrf_score in fused:
            chunk = chunk_map.get(cid)
            if chunk is None:
                continue
            mult = multipliers.get(str(chunk["source_type"]), 1.0)
            boosted.append((cid, rrf_score * mult))

        boosted.sort(key=lambda pair: (-pair[1], pair[0]))

        pool_size = 35 if self.rerank_fn is not None else 25
        candidates: list[dict[str, Any]] = []
        for cid, score in boosted[:pool_size]:
            entry = dict(chunk_map[cid])
            entry["score"] = float(score)
            if cid in bm25_scores:
                entry["bm25_score"] = float(bm25_scores[cid])
            if cid in vector_scores:
                entry["vector_score"] = float(vector_scores[cid])
            candidates.append(entry)

        # 6. Optional reranker pass with route-aware score fusion (top-35 -> top_k).
        if self.rerank_fn is not None:
            reranked = list(self.rerank_fn(question, candidates))
            has_rerank_scores = any(
                isinstance(item.get("rerank_score"), (int, float))
                and not isinstance(item.get("rerank_score"), bool)
                for item in reranked
            )
            fused_candidates = (
                _fuse_rerank_scores(reranked, route) if has_rerank_scores else reranked
            )
        else:
            fused_candidates = candidates

        top_chunks = list(fused_candidates[:top_k])

        # 7. Primary financial statement slot guarantee across all routes.
        pinned_ids: list[str] = []
        required_statements = _detect_required_statements(question)
        if required_statements:
            candidate_pinned = _find_primary_statement_chunks(
                chunk_map,
                required_statements,
                allowed_doc_ids,
            )
            max_pins: int | None = None
            if route == "NARRATIVE":
                has_split = any(
                    a != b
                    and chunk_map[a].get("doc_id") == chunk_map[b].get("doc_id")
                    and abs(
                        int(chunk_map[a].get("page") or 0) - int(chunk_map[b].get("page") or 0)
                    )
                    == 1
                    for i, a in enumerate(candidate_pinned)
                    for b in candidate_pinned[i + 1 :]
                    if a in chunk_map and b in chunk_map
                )
                base_cap = 3 if has_split else 2
                max_pins = min(base_cap, top_k // 2) if top_k >= 2 else 0
                pinned_ids = candidate_pinned[:max_pins] if max_pins > 0 else []
            else:
                pinned_ids = candidate_pinned

            if pinned_ids:
                candidates_by_id = {
                    str(c["chunk_id"]): c for c in fused_candidates if "chunk_id" in c
                }
                top_chunks = _pin_primary_statements(
                    top_chunks,
                    pinned_ids,
                    candidates_by_id,
                    chunk_map,
                    top_k,
                    max_pins=max_pins,
                )

        # 8. Cross-page continuation for split lists and mid-sentence wraps (NARRATIVE / MIXED).
        if route in ("NARRATIVE", "MIXED") and top_k >= 2:
            present_ids = {str(c["chunk_id"]) for c in top_chunks}
            locked_ids = set(pinned_ids)
            non_table_top = [
                c for c in top_chunks if str(c.get("source_type") or "") in ("text", "ocr")
            ][:5]
            for trigger in non_table_top:
                trigger_id = str(trigger["chunk_id"])
                trigger_content = str(trigger.get("content") or "")
                next_page_cids = chunks_by_doc_page.get(
                    (str(trigger["doc_id"]), int(trigger["page"]) + 1),
                    [],
                )
                cont_cids = sorted(
                    (
                        cid
                        for cid in next_page_cids
                        if str(chunk_map[cid].get("source_type") or "") in ("text", "ocr")
                    ),
                    key=_natural_chunk_sort_key,
                )
                if not cont_cids:
                    continue
                first_next_content = str(chunk_map[cont_cids[0]].get("content") or "")
                is_list = _looks_like_continued_list(trigger_content)
                is_wrap = _looks_like_mid_sentence_wrap(trigger_content, first_next_content)
                if not is_list and not is_wrap:
                    continue

                if is_list:
                    if any(cid in present_ids for cid in cont_cids):
                        continue
                    pull_cids = cont_cids[:1]
                else:
                    if len(first_next_content) < 800 and len(cont_cids) >= 2:
                        candidate_cids = cont_cids[:2]
                    else:
                        candidate_cids = cont_cids[:1]
                    pull_cids = [cid for cid in candidate_cids if cid not in present_ids]
                    if not pull_cids:
                        continue

                for offset, cont_cid in enumerate(pull_cids):
                    if len(top_chunks) >= top_k:
                        drop_idx = next(
                            (
                                idx
                                for idx in range(len(top_chunks) - 1, -1, -1)
                                if str(top_chunks[idx]["chunk_id"]) not in locked_ids
                                and str(top_chunks[idx]["chunk_id"]) != trigger_id
                                and not (
                                    route == "MIXED"
                                    and str(top_chunks[idx].get("source_type") or "") == "table"
                                )
                            ),
                            None,
                        )
                        if drop_idx is None:
                            break
                        dropped = top_chunks.pop(drop_idx)
                        present_ids.discard(str(dropped["chunk_id"]))
                    trigger_idx = next(
                        (idx for idx, c in enumerate(top_chunks) if str(c["chunk_id"]) == trigger_id),
                        None,
                    )
                    if trigger_idx is None:
                        break
                    cont_entry = dict(chunk_map[cont_cid])
                    cont_entry.setdefault("score", float(trigger.get("score") or 0.0))
                    top_chunks.insert(trigger_idx + 1 + offset, cont_entry)
                    present_ids.add(cont_cid)
                    locked_ids.add(trigger_id)
                    locked_ids.add(cont_cid)

        return {
            "route": route,
            "chunks": top_chunks,
            "toc_pages": candidate_pages,
        }
