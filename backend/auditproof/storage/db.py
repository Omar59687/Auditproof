"""SQLite + FTS5 multi-year document store and compliance audit logs.

Uses only the Python standard library (`sqlite3`, `json`, `pathlib`, `datetime`, `re`).
Enables WAL mode and foreign keys on every connection, enforces strict SQL-level
company/fiscal_year filtering on BM25 searches, and sanitizes FTS5 query syntax.
"""

from __future__ import annotations

from contextlib import closing
from datetime import datetime, timezone
import json
from pathlib import Path
import re
import sqlite3
from typing import Any

_SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS documents (
    doc_id TEXT PRIMARY KEY,
    filename TEXT NOT NULL,
    company TEXT,
    ticker TEXT,
    fiscal_year INTEGER,
    doc_type TEXT NOT NULL DEFAULT '10-K',
    page_count INTEGER NOT NULL DEFAULT 0,
    page_dims_json TEXT NOT NULL DEFAULT '{}',
    ingested_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_documents_company_year
    ON documents(company, fiscal_year);

CREATE TABLE IF NOT EXISTS toc_nodes (
    node_id TEXT NOT NULL,
    doc_id TEXT NOT NULL REFERENCES documents(doc_id) ON DELETE CASCADE,
    parent_id TEXT,
    title TEXT NOT NULL,
    level INTEGER NOT NULL DEFAULT 1,
    start_page INTEGER NOT NULL,
    end_page INTEGER NOT NULL,
    summary TEXT,
    PRIMARY KEY (doc_id, node_id)
);

CREATE INDEX IF NOT EXISTS idx_toc_nodes_doc_page
    ON toc_nodes(doc_id, start_page);

CREATE TABLE IF NOT EXISTS chunks (
    chunk_id TEXT PRIMARY KEY,
    doc_id TEXT NOT NULL REFERENCES documents(doc_id) ON DELETE CASCADE,
    page INTEGER NOT NULL,
    section TEXT,
    source_type TEXT NOT NULL,
    confidence TEXT,
    bbox_json TEXT,
    unit_scale TEXT,
    content TEXT NOT NULL,
    summary TEXT
);

CREATE INDEX IF NOT EXISTS idx_chunks_doc_page
    ON chunks(doc_id, page);

CREATE INDEX IF NOT EXISTS idx_chunks_doc_source
    ON chunks(doc_id, source_type);

CREATE VIRTUAL TABLE IF NOT EXISTS chunks_fts USING fts5(
    chunk_id UNINDEXED,
    content,
    summary,
    section
);

CREATE TABLE IF NOT EXISTS extracted_tables (
    table_id TEXT PRIMARY KEY,
    doc_id TEXT NOT NULL REFERENCES documents(doc_id) ON DELETE CASCADE,
    page INTEGER NOT NULL,
    section TEXT,
    caption TEXT,
    unit_scale TEXT,
    headers_json TEXT NOT NULL DEFAULT '[]',
    rows_json TEXT NOT NULL DEFAULT '[]',
    numeric_rows_json TEXT NOT NULL DEFAULT '[]',
    markdown TEXT,
    bbox_json TEXT
);

CREATE INDEX IF NOT EXISTS idx_tables_doc_page
    ON extracted_tables(doc_id, page);

CREATE TABLE IF NOT EXISTS audit_logs (
    run_id TEXT PRIMARY KEY,
    created_at TEXT NOT NULL,
    question TEXT NOT NULL,
    filters_json TEXT NOT NULL DEFAULT '{}',
    verdict TEXT NOT NULL,
    response_json TEXT NOT NULL DEFAULT '{}',
    latency_ms INTEGER NOT NULL DEFAULT 0
);
"""


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _to_json(obj: dict[str, Any], key: str, json_key: str, default: Any) -> str:
    if json_key in obj and obj[json_key] is not None:
        raw = obj[json_key]
        return raw if isinstance(raw, str) else json.dumps(raw)
    value = obj.get(key, default)
    if value is None:
        return json.dumps(default)
    return json.dumps(value)


def _to_optional_json(obj: dict[str, Any], key: str, json_key: str) -> str | None:
    if json_key in obj:
        raw = obj[json_key]
        if raw is None:
            return None
        return raw if isinstance(raw, str) else json.dumps(raw)
    value = obj.get(key)
    if value is None:
        return None
    return json.dumps(value)


def _load_json(raw: str | None, default: Any) -> Any:
    if not raw:
        return default
    return json.loads(raw)


def _build_fts_query(query: str) -> str:
    """Sanitize free-text user input into a safe FTS5 MATCH expression."""
    cleaned = re.sub(r"['’]s\b", "", query, flags=re.IGNORECASE)
    tokens = re.findall(r"[A-Za-z0-9]+", cleaned)
    if not tokens:
        return ""
    # Quoting each token neutralizes FTS5 operators (AND, OR, NOT, NEAR) and punctuation.
    return " OR ".join(f'"{token}"' for token in tokens)


def _parse_page_dims(page_dims: dict[str, Any], page: int) -> tuple[float, float]:
    dims = page_dims.get(str(page))
    if dims is None:
        dims = page_dims.get(page)  # type: ignore[arg-type]
    if isinstance(dims, (list, tuple)) and len(dims) == 2:
        return float(dims[0]), float(dims[1])
    if isinstance(dims, dict):
        w = dims.get("page_width", dims.get("width", 0.0))
        h = dims.get("page_height", dims.get("height", 0.0))
        return float(w), float(h)
    return 0.0, 0.0


def _md_cell(value: Any) -> str:
    if value is None:
        return ""
    return str(value).replace("\r", " ").replace("\n", " ").replace("|", "\\|")


class AuditStore:
    """Persistent SQLite + FTS5 store for SEC filings, TOC nodes, chunks, tables, and audit logs."""

    def __init__(self, db_path: Path) -> None:
        self.db_path = Path(db_path)
        if str(self.db_path) != ":memory:":
            self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._init_schema()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.db_path))
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON;")
        return conn

    def _init_schema(self) -> None:
        with closing(self._connect()) as conn:
            conn.execute("PRAGMA journal_mode = WAL;")
            conn.executescript(_SCHEMA_SQL)
            # Migrate legacy single-column PK on toc_nodes(node_id) -> composite (doc_id, node_id)
            pk_cols = [
                row["name"]
                for row in conn.execute("PRAGMA table_info(toc_nodes)").fetchall()
                if row["pk"] > 0
            ]
            if pk_cols == ["node_id"]:
                conn.executescript(
                    """
                    CREATE TABLE toc_nodes_migrated (
                        node_id TEXT NOT NULL,
                        doc_id TEXT NOT NULL REFERENCES documents(doc_id) ON DELETE CASCADE,
                        parent_id TEXT,
                        title TEXT NOT NULL,
                        level INTEGER NOT NULL DEFAULT 1,
                        start_page INTEGER NOT NULL,
                        end_page INTEGER NOT NULL,
                        summary TEXT,
                        PRIMARY KEY (doc_id, node_id)
                    );
                    INSERT OR IGNORE INTO toc_nodes_migrated
                        (node_id, doc_id, parent_id, title, level, start_page, end_page, summary)
                    SELECT node_id, doc_id, parent_id, title, level, start_page, end_page, summary
                    FROM toc_nodes;
                    DROP TABLE toc_nodes;
                    ALTER TABLE toc_nodes_migrated RENAME TO toc_nodes;
                    CREATE INDEX IF NOT EXISTS idx_toc_nodes_doc_page
                        ON toc_nodes(doc_id, start_page);
                    """
                )
            conn.commit()

    def upsert_document(
        self,
        doc: dict[str, Any],
        toc_nodes: list[dict[str, Any]],
        chunks: list[dict[str, Any]],
        tables: list[dict[str, Any]],
    ) -> None:
        """Atomically insert or replace a document and all of its child artifacts."""
        doc_id = str(doc["doc_id"])
        page_dims_json = _to_json(doc, "page_dims", "page_dims_json", {})
        ingested_at = doc.get("ingested_at") or _utc_now_iso()

        with closing(self._connect()) as conn:
            with conn:
                # Remove old FTS5 rows before deleting chunks (virtual table has no FK cascade).
                conn.execute(
                    "DELETE FROM chunks_fts WHERE chunk_id IN (SELECT chunk_id FROM chunks WHERE doc_id = ?)",
                    (doc_id,),
                )
                conn.execute("DELETE FROM chunks WHERE doc_id = ?", (doc_id,))
                conn.execute("DELETE FROM extracted_tables WHERE doc_id = ?", (doc_id,))
                conn.execute("DELETE FROM toc_nodes WHERE doc_id = ?", (doc_id,))

                conn.execute(
                    """
                    INSERT INTO documents (
                        doc_id, filename, company, ticker, fiscal_year,
                        doc_type, page_count, page_dims_json, ingested_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(doc_id) DO UPDATE SET
                        filename = excluded.filename,
                        company = excluded.company,
                        ticker = excluded.ticker,
                        fiscal_year = excluded.fiscal_year,
                        doc_type = excluded.doc_type,
                        page_count = excluded.page_count,
                        page_dims_json = excluded.page_dims_json,
                        ingested_at = excluded.ingested_at
                    """,
                    (
                        doc_id,
                        doc["filename"],
                        doc.get("company"),
                        doc.get("ticker"),
                        doc.get("fiscal_year"),
                        doc.get("doc_type", "10-K"),
                        int(doc.get("page_count", 0)),
                        page_dims_json,
                        ingested_at,
                    ),
                )

                if toc_nodes:
                    conn.executemany(
                        """
                        INSERT INTO toc_nodes (
                            node_id, doc_id, parent_id, title, level, start_page, end_page, summary
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        [
                            (
                                node["node_id"],
                                doc_id,
                                node.get("parent_id"),
                                node["title"],
                                int(node.get("level", 1)),
                                int(node["start_page"]),
                                int(node["end_page"]),
                                node.get("summary"),
                            )
                            for node in toc_nodes
                        ],
                    )

                if chunks:
                    chunk_rows = [
                        (
                            chunk["chunk_id"],
                            doc_id,
                            int(chunk["page"]),
                            chunk.get("section"),
                            chunk["source_type"],
                            chunk.get("confidence"),
                            _to_optional_json(chunk, "bbox", "bbox_json"),
                            chunk.get("unit_scale"),
                            chunk.get("content", ""),
                            chunk.get("summary"),
                        )
                        for chunk in chunks
                    ]
                    conn.executemany(
                        """
                        INSERT INTO chunks (
                            chunk_id, doc_id, page, section, source_type,
                            confidence, bbox_json, unit_scale, content, summary
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        chunk_rows,
                    )
                    conn.executemany(
                        """
                        INSERT INTO chunks_fts (chunk_id, content, summary, section)
                        VALUES (?, ?, ?, ?)
                        """,
                        [
                            (
                                row[0],
                                row[8],
                                row[9] or "",
                                row[3] or "",
                            )
                            for row in chunk_rows
                        ],
                    )

                if tables:
                    conn.executemany(
                        """
                        INSERT INTO extracted_tables (
                            table_id, doc_id, page, section, caption, unit_scale,
                            headers_json, rows_json, numeric_rows_json, markdown, bbox_json
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        [
                            (
                                table["table_id"],
                                doc_id,
                                int(table["page"]),
                                table.get("section"),
                                table.get("caption"),
                                table.get("unit_scale"),
                                _to_json(table, "headers", "headers_json", []),
                                _to_json(table, "rows", "rows_json", []),
                                _to_json(table, "numeric_rows", "numeric_rows_json", []),
                                table.get("markdown"),
                                _to_optional_json(table, "bbox", "bbox_json"),
                            )
                            for table in tables
                        ],
                    )

    def list_documents(
        self,
        company: str | None = None,
        fiscal_years: list[int] | None = None,
    ) -> list[dict[str, Any]]:
        """List indexed documents with optional company and fiscal_year filters."""
        clauses: list[str] = []
        params: list[Any] = []

        if company:
            clauses.append("LOWER(company) = LOWER(?)")
            params.append(company)
        if fiscal_years:
            placeholders = ", ".join("?" for _ in fiscal_years)
            clauses.append(f"fiscal_year IN ({placeholders})")
            params.extend(int(y) for y in fiscal_years)

        where_sql = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        sql = f"""
            SELECT doc_id, filename, company, ticker, fiscal_year, doc_type, page_count, ingested_at
            FROM documents
            {where_sql}
            ORDER BY company ASC, fiscal_year DESC, doc_id ASC
        """
        with closing(self._connect()) as conn:
            rows = conn.execute(sql, params).fetchall()
        return [dict(row) for row in rows]

    def get_document(self, doc_id: str) -> dict[str, Any] | None:
        """Fetch a single document record including decoded page_dims."""
        with closing(self._connect()) as conn:
            row = conn.execute(
                """
                SELECT doc_id, filename, company, ticker, fiscal_year,
                       doc_type, page_count, page_dims_json, ingested_at
                FROM documents
                WHERE doc_id = ?
                """,
                (doc_id,),
            ).fetchone()
        if row is None:
            return None
        return {
            "doc_id": row["doc_id"],
            "filename": row["filename"],
            "company": row["company"],
            "ticker": row["ticker"],
            "fiscal_year": row["fiscal_year"],
            "doc_type": row["doc_type"],
            "page_count": row["page_count"],
            "page_dims": _load_json(row["page_dims_json"], {}),
            "ingested_at": row["ingested_at"],
        }

    def count_documents(self) -> int:
        """Return total number of indexed documents."""
        with closing(self._connect()) as conn:
            row = conn.execute("SELECT COUNT(*) AS cnt FROM documents").fetchone()
        return int(row["cnt"]) if row is not None else 0

    def get_toc_nodes(self, doc_id: str) -> list[dict[str, Any]]:
        """Return all TOC nodes for a document ordered by start_page and level."""
        with closing(self._connect()) as conn:
            rows = conn.execute(
                """
                SELECT node_id, doc_id, parent_id, title, level, start_page, end_page, summary
                FROM toc_nodes
                WHERE doc_id = ?
                ORDER BY start_page ASC, level ASC, node_id ASC
                """,
                (doc_id,),
            ).fetchall()
        return [dict(row) for row in rows]

    def get_page_blocks(self, doc_id: str, page: int) -> dict[str, Any] | None:
        """Return page dimensions and block overlays matching API_CONTRACT.md."""
        doc = self.get_document(doc_id)
        if doc is None:
            return None
        page_count = int(doc["page_count"])
        if page < 1 or (page_count > 0 and page > page_count):
            return None

        page_width, page_height = _parse_page_dims(doc["page_dims"], page)
        with closing(self._connect()) as conn:
            rows = conn.execute(
                """
                SELECT chunk_id, source_type, bbox_json
                FROM chunks
                WHERE doc_id = ? AND page = ?
                ORDER BY chunk_id ASC
                """,
                (doc_id, int(page)),
            ).fetchall()

        blocks = [
            {
                "chunk_id": row["chunk_id"],
                "source_type": row["source_type"],
                "bbox": _load_json(row["bbox_json"], []),
            }
            for row in rows
        ]
        return {
            "doc_id": doc_id,
            "page": int(page),
            "page_width": page_width,
            "page_height": page_height,
            "blocks": blocks,
        }

    def get_tables(self, doc_id: str, page: int | None = None) -> list[dict[str, Any]]:
        """Return extracted tables for a document, optionally filtered to a single page."""
        params: list[Any] = [doc_id]
        page_clause = ""
        if page is not None:
            page_clause = "AND page = ?"
            params.append(int(page))

        with closing(self._connect()) as conn:
            rows = conn.execute(
                f"""
                SELECT table_id, doc_id, page, section, caption, unit_scale,
                       headers_json, rows_json, numeric_rows_json, markdown, bbox_json
                FROM extracted_tables
                WHERE doc_id = ? {page_clause}
                ORDER BY page ASC, table_id ASC
                """,
                params,
            ).fetchall()

        return [
            {
                "table_id": row["table_id"],
                "doc_id": row["doc_id"],
                "page": row["page"],
                "section": row["section"],
                "caption": row["caption"],
                "unit_scale": row["unit_scale"],
                "headers": _load_json(row["headers_json"], []),
                "rows": _load_json(row["rows_json"], []),
                "numeric_rows": _load_json(row["numeric_rows_json"], []),
                "markdown": row["markdown"],
                "bbox": _load_json(row["bbox_json"], None),
            }
            for row in rows
        ]

    def search_bm25(
        self,
        query: str,
        *,
        company: str | None = None,
        fiscal_years: list[int] | None = None,
        doc_ids: list[str] | None = None,
        source_types: list[str] | None = None,
        limit: int = 20,
    ) -> list[dict[str, Any]]:
        """Search chunks with SQLite FTS5 BM25 and strict SQL metadata filtering."""
        if limit <= 0:
            return []

        fts_query = _build_fts_query(query)
        if not fts_query:
            return []

        clauses = ["chunks_fts MATCH ?"]
        params: list[Any] = [fts_query]

        if company:
            clauses.append("LOWER(d.company) = LOWER(?)")
            params.append(company)
        if fiscal_years:
            placeholders = ", ".join("?" for _ in fiscal_years)
            clauses.append(f"d.fiscal_year IN ({placeholders})")
            params.extend(int(y) for y in fiscal_years)
        if doc_ids:
            placeholders = ", ".join("?" for _ in doc_ids)
            clauses.append(f"c.doc_id IN ({placeholders})")
            params.extend(doc_ids)
        if source_types:
            placeholders = ", ".join("?" for _ in source_types)
            clauses.append(f"c.source_type IN ({placeholders})")
            params.extend(source_types)

        params.append(int(limit))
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
                c.summary,
                bm25(chunks_fts) AS rank
            FROM chunks_fts
            JOIN chunks c ON c.chunk_id = chunks_fts.chunk_id
            JOIN documents d ON d.doc_id = c.doc_id
            WHERE {' AND '.join(clauses)}
            ORDER BY rank ASC, c.chunk_id ASC
            LIMIT ?
        """
        with closing(self._connect()) as conn:
            rows = conn.execute(sql, params).fetchall()

        return [
            {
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
                "bbox": _load_json(row["bbox_json"], None),
                "unit_scale": row["unit_scale"],
                "content": row["content"],
                "summary": row["summary"],
                # SQLite bm25() returns negative scores where more negative = better match.
                "score": float(-row["rank"]),
            }
            for row in rows
        ]

    def save_audit_log(
        self,
        run_id: str,
        question: str,
        filters: dict[str, Any],
        verdict: str,
        response: dict[str, Any],
        latency_ms: int,
    ) -> None:
        """Persist or update a compliance audit log entry."""
        with closing(self._connect()) as conn:
            with conn:
                conn.execute(
                    """
                    INSERT INTO audit_logs (
                        run_id, created_at, question, filters_json, verdict, response_json, latency_ms
                    ) VALUES (?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(run_id) DO UPDATE SET
                        created_at = excluded.created_at,
                        question = excluded.question,
                        filters_json = excluded.filters_json,
                        verdict = excluded.verdict,
                        response_json = excluded.response_json,
                        latency_ms = excluded.latency_ms
                    """,
                    (
                        run_id,
                        _utc_now_iso(),
                        question,
                        json.dumps(filters),
                        verdict,
                        json.dumps(response),
                        int(latency_ms),
                    ),
                )

    def get_audit_log(self, run_id: str) -> dict[str, Any] | None:
        """Retrieve a persisted audit log entry by run_id."""
        with closing(self._connect()) as conn:
            row = conn.execute(
                """
                SELECT run_id, created_at, question, filters_json, verdict, response_json, latency_ms
                FROM audit_logs
                WHERE run_id = ?
                """,
                (run_id,),
            ).fetchone()
        if row is None:
            return None
        return {
            "run_id": row["run_id"],
            "created_at": row["created_at"],
            "question": row["question"],
            "filters": _load_json(row["filters_json"], {}),
            "verdict": row["verdict"],
            "response": _load_json(row["response_json"], {}),
            "latency_ms": row["latency_ms"],
        }

    @staticmethod
    def format_audit_log_markdown(log: dict[str, Any]) -> str:
        """Render an audit log entry as a Big 4 compliance-ready Markdown report."""
        response = log.get("response") or {}
        metrics = response.get("metrics") or {}
        verification = response.get("verification") or {}
        citations = response.get("citations") or []
        math_trace = response.get("math_trace") or []
        checks = verification.get("checks") or []
        filters = log.get("filters") or {}

        lines = [
            f"# AuditProof Audit Report — {log.get('run_id', 'unknown')}",
            "",
            f"- **Verdict:** `{log.get('verdict', 'UNKNOWN')}`",
            f"- **Timestamp:** `{log.get('created_at', '')}`",
            f"- **Latency:** `{log.get('latency_ms', 0)} ms`",
        ]
        if metrics.get("model"):
            lines.append(f"- **Model:** `{metrics['model']}`")
        if metrics.get("query_route"):
            lines.append(f"- **Query Route:** `{metrics['query_route']}`")
        lines.append(f"- **Filters:** `{json.dumps(filters)}`")

        lines.extend(
            [
                "",
                "## Question",
                "",
                str(log.get("question", "")),
                "",
                "## Answer",
                "",
                str(response.get("answer", "")),
            ]
        )

        abstention_reason = response.get("abstention_reason")
        if abstention_reason:
            lines.extend(["", f"**Abstention Reason:** {abstention_reason}"])

        lines.extend(["", "## Citations", ""])
        if citations:
            lines.append("| ID | Document | Page | Source | Confidence | Unit Scale | Quote |")
            lines.append("| :--- | :--- | ---: | :--- | :--- | :--- | :--- |")
            for cit in citations:
                lines.append(
                    "| "
                    + " | ".join(
                        [
                            _md_cell(cit.get("citation_id")),
                            _md_cell(cit.get("doc_id")),
                            _md_cell(cit.get("page")),
                            _md_cell(cit.get("source_type")),
                            _md_cell(cit.get("confidence")),
                            _md_cell(cit.get("unit_scale") or "—"),
                            _md_cell(cit.get("quote")),
                        ]
                    )
                    + " |"
                )
        else:
            lines.append("_No citations recorded._")

        lines.extend(["", "## Math Trace", ""])
        if math_trace:
            for step in math_trace:
                verified_badge = "PASS" if step.get("sandbox_verified") else "FAIL"
                unit = f" {step['unit']}" if step.get("unit") else ""
                lines.extend(
                    [
                        f"### {step.get('step_id', 'math')} — {step.get('description', '')}",
                        f"- **Expression:** `{step.get('expression', '')}`",
                        f"- **Inputs:** `{json.dumps(step.get('inputs', {}))}`",
                        f"- **Result:** `{step.get('result')}{unit}`",
                        f"- **Sandbox Verified:** `{verified_badge}`",
                        "",
                    ]
                )
        else:
            lines.append("_No calculations executed._")

        lines.extend(["## Verification Checks", ""])
        if checks:
            lines.append("| Stage | Check | Status | Detail |")
            lines.append("| :--- | :--- | :--- | :--- |")
            for check in checks:
                status = "PASS" if check.get("passed") else "FAIL"
                lines.append(
                    "| "
                    + " | ".join(
                        [
                            _md_cell(check.get("stage")),
                            _md_cell(check.get("check_name")),
                            status,
                            _md_cell(check.get("detail")),
                        ]
                    )
                    + " |"
                )
        else:
            lines.append("_No verification checks recorded._")

        return "\n".join(lines).rstrip() + "\n"
