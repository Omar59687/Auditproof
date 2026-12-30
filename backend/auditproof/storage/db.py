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
from uuid import uuid4

_UNSET = object()
_IDENTITY_SLUG_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,31}$")

_SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS workspaces (
    workspace_id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    ticker TEXT NOT NULL DEFAULT '',
    description TEXT NOT NULL DEFAULT '',
    icon TEXT NOT NULL DEFAULT 'building',
    color TEXT NOT NULL DEFAULT 'obsidian',
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS documents (
    doc_id TEXT PRIMARY KEY,
    filename TEXT NOT NULL,
    company TEXT,
    ticker TEXT,
    fiscal_year INTEGER,
    doc_type TEXT NOT NULL DEFAULT '10-K',
    page_count INTEGER NOT NULL DEFAULT 0,
    page_dims_json TEXT NOT NULL DEFAULT '{}',
    ingested_at TEXT NOT NULL,
    workspace_id TEXT,
    display_name TEXT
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

CREATE TABLE IF NOT EXISTS chat_threads (
    thread_id TEXT PRIMARY KEY,
    workspace_id TEXT NOT NULL,
    title TEXT NOT NULL,
    scope_label TEXT NOT NULL DEFAULT '',
    company TEXT NOT NULL DEFAULT '',
    starred INTEGER NOT NULL DEFAULT 0,
    updated_at TEXT NOT NULL,
    messages_json TEXT NOT NULL DEFAULT '[]'
);

CREATE INDEX IF NOT EXISTS idx_chat_threads_workspace ON chat_threads(workspace_id);
"""

_WORKSPACE_RECORD_SQL = """
    SELECT w.*,
           (SELECT COUNT(*) FROM documents d WHERE d.workspace_id = w.workspace_id) AS document_count
    FROM workspaces w
"""

_DOCUMENT_COLUMNS = """
    doc_id, filename, company, ticker, fiscal_year, doc_type, page_count, ingested_at,
    workspace_id, COALESCE(NULLIF(display_name, ''), filename) AS display_name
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


def _audit_log_record(row: sqlite3.Row) -> dict[str, Any]:
    record = dict(row)
    record["filters"] = _load_json(record.pop("filters_json"), {})
    record["response"] = _load_json(record.pop("response_json"), {})
    return record


def _thread_record(row: sqlite3.Row) -> dict[str, Any]:
    record = dict(row)
    record["starred"] = bool(record["starred"])
    record["messages"] = _load_json(record.pop("messages_json"), [])
    return record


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


def _validate_identity_slug(value: str | None, *, default: str | None = None) -> str | None:
    if value is None:
        return default
    cleaned = value.strip().lower()
    if not cleaned:
        return default
    if len(cleaned) > 32 or not _IDENTITY_SLUG_RE.match(cleaned):
        raise ValueError(f"Invalid workspace identity slug: {value!r} (must be <=32 chars, [a-z0-9_-]).")
    return cleaned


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
            with conn:
                # Serialize the check and migration across processes opening a legacy DB.
                conn.execute("BEGIN IMMEDIATE")
                ws_columns = {row["name"] for row in conn.execute("PRAGMA table_info(workspaces)")}
                if "icon" not in ws_columns:
                    conn.execute(
                        "ALTER TABLE workspaces ADD COLUMN icon TEXT NOT NULL DEFAULT 'building'"
                    )
                if "color" not in ws_columns:
                    conn.execute(
                        "ALTER TABLE workspaces ADD COLUMN color TEXT NOT NULL DEFAULT 'obsidian'"
                    )
                doc_columns = {row["name"] for row in conn.execute("PRAGMA table_info(documents)")}
                if "workspace_id" not in doc_columns:
                    conn.execute("ALTER TABLE documents ADD COLUMN workspace_id TEXT")
                if "display_name" not in doc_columns:
                    conn.execute("ALTER TABLE documents ADD COLUMN display_name TEXT")
                conn.execute(
                    "CREATE INDEX IF NOT EXISTS idx_documents_workspace ON documents(workspace_id)"
                )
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

    def list_workspaces(self) -> list[dict[str, Any]]:
        with closing(self._connect()) as conn:
            rows = conn.execute(
                _WORKSPACE_RECORD_SQL + " ORDER BY w.created_at ASC, w.rowid ASC"
            ).fetchall()
        return [dict(row) for row in rows]

    def get_workspace(self, workspace_id: str) -> dict[str, Any] | None:
        with closing(self._connect()) as conn:
            row = conn.execute(
                _WORKSPACE_RECORD_SQL + " WHERE w.workspace_id = ?", (workspace_id,)
            ).fetchone()
        return dict(row) if row is not None else None

    def create_workspace(
        self,
        name: str,
        ticker: str = "",
        description: str = "",
        icon: str | None = "building",
        color: str | None = "obsidian",
        workspace_id: str | None = None,
    ) -> dict[str, Any]:
        resolved_icon = _validate_identity_slug(icon, default="building")
        resolved_color = _validate_identity_slug(color, default="obsidian")
        workspace_id = workspace_id if workspace_id is not None else f"ws_{uuid4().hex}"
        with closing(self._connect()) as conn, conn:
            conn.execute(
                """
                INSERT INTO workspaces (workspace_id, name, ticker, description, icon, color, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (workspace_id, name, ticker, description, resolved_icon, resolved_color, _utc_now_iso()),
            )
            row = conn.execute(
                _WORKSPACE_RECORD_SQL + " WHERE w.workspace_id = ?", (workspace_id,)
            ).fetchone()
        return dict(row)

    def update_workspace(
        self,
        workspace_id: str,
        *,
        name: str | None = None,
        ticker: str | None = None,
        description: str | None = None,
        icon: str | None = None,
        color: str | None = None,
    ) -> dict[str, Any] | None:
        resolved_icon = _validate_identity_slug(icon, default=None)
        resolved_color = _validate_identity_slug(color, default=None)
        with closing(self._connect()) as conn, conn:
            conn.execute(
                """
                UPDATE workspaces SET name = COALESCE(?, name), ticker = COALESCE(?, ticker),
                                      description = COALESCE(?, description),
                                      icon = COALESCE(?, icon), color = COALESCE(?, color)
                WHERE workspace_id = ?
                """,
                (name, ticker, description, resolved_icon, resolved_color, workspace_id),
            )
            row = conn.execute(
                _WORKSPACE_RECORD_SQL + " WHERE w.workspace_id = ?", (workspace_id,)
            ).fetchone()
        return dict(row) if row is not None else None

    def delete_workspace(self, workspace_id: str) -> bool:
        with closing(self._connect()) as conn, conn:
            deleted = conn.execute("DELETE FROM workspaces WHERE workspace_id = ?", (workspace_id,))
            if deleted.rowcount == 0:
                return False
            conn.execute("UPDATE documents SET workspace_id = NULL WHERE workspace_id = ?", (workspace_id,))
            conn.execute("DELETE FROM chat_threads WHERE workspace_id = ?", (workspace_id,))
        return True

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
                        doc_type, page_count, page_dims_json, ingested_at, workspace_id, display_name
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(doc_id) DO UPDATE SET
                        filename = excluded.filename,
                        company = excluded.company,
                        ticker = excluded.ticker,
                        fiscal_year = excluded.fiscal_year,
                        doc_type = excluded.doc_type,
                        page_count = excluded.page_count,
                        page_dims_json = excluded.page_dims_json,
                        ingested_at = excluded.ingested_at,
                        workspace_id = CASE WHEN ? THEN excluded.workspace_id ELSE documents.workspace_id END,
                        display_name = CASE WHEN ? THEN excluded.display_name ELSE documents.display_name END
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
                        doc.get("workspace_id"),
                        doc.get("display_name"),
                        "workspace_id" in doc,
                        "display_name" in doc,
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
        workspace_id: str | None = None,
    ) -> list[dict[str, Any]]:
        """List indexed documents with optional company, fiscal year, and workspace filters."""
        clauses: list[str] = []
        params: list[Any] = []

        if company:
            clauses.append("LOWER(company) = LOWER(?)")
            params.append(company)
        if fiscal_years:
            placeholders = ", ".join("?" for _ in fiscal_years)
            clauses.append(f"fiscal_year IN ({placeholders})")
            params.extend(int(y) for y in fiscal_years)
        if workspace_id is not None:
            clauses.append("workspace_id = ?")
            params.append(workspace_id)

        where_sql = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        sql = f"""
            SELECT {_DOCUMENT_COLUMNS}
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
                f"""
                SELECT {_DOCUMENT_COLUMNS}, page_dims_json
                FROM documents
                WHERE doc_id = ?
                """,
                (doc_id,),
            ).fetchone()
        if row is None:
            return None
        document = dict(row)
        document["page_dims"] = _load_json(document.pop("page_dims_json"), {})
        return document

    def update_document(
        self,
        doc_id: str,
        *,
        display_name: str | None = None,
        company: str | None = None,
        fiscal_year: int | None = None,
        doc_type: str | None = None,
        workspace_id: Any = _UNSET,
    ) -> dict[str, Any] | None:
        with closing(self._connect()) as conn, conn:
            conn.execute(
                """
                UPDATE documents
                SET display_name = COALESCE(?, display_name), company = COALESCE(?, company),
                    fiscal_year = COALESCE(?, fiscal_year), doc_type = COALESCE(?, doc_type),
                    workspace_id = CASE WHEN ? THEN ? ELSE workspace_id END
                WHERE doc_id = ?
                """,
                (
                    display_name, company, fiscal_year, doc_type, workspace_id is not _UNSET,
                    None if workspace_id is _UNSET else workspace_id, doc_id,
                ),
            )
            row = conn.execute(
                f"SELECT {_DOCUMENT_COLUMNS} FROM documents WHERE doc_id = ?", (doc_id,)
            ).fetchone()
        return dict(row) if row is not None else None

    def delete_document(self, doc_id: str) -> bool:
        with closing(self._connect()) as conn, conn:
            conn.execute(
                "DELETE FROM chunks_fts WHERE chunk_id IN (SELECT chunk_id FROM chunks WHERE doc_id = ?)",
                (doc_id,),
            )
            # Foreign key cascades remove chunks, extracted tables, and TOC nodes.
            deleted = conn.execute("DELETE FROM documents WHERE doc_id = ?", (doc_id,))
        return deleted.rowcount > 0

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

    def get_document_profile_stats(self, doc_ids: list[str]) -> dict[str, list[dict[str, Any]]]:
        """Read evidence counts and TOC nodes for a set of documents in one snapshot."""
        if not doc_ids:
            return {"chunks": [], "tables": [], "toc_nodes": []}
        placeholders = ", ".join("?" for _ in doc_ids)
        with closing(self._connect()) as conn:
            conn.execute("BEGIN")
            chunks = conn.execute(
                f"""
                SELECT doc_id, page, source_type, COUNT(*) AS count
                FROM chunks WHERE doc_id IN ({placeholders})
                GROUP BY doc_id, page, source_type
                """, doc_ids,
            ).fetchall()
            tables = conn.execute(
                f"""
                SELECT doc_id, page, COUNT(*) AS count
                FROM extracted_tables WHERE doc_id IN ({placeholders})
                GROUP BY doc_id, page
                """, doc_ids,
            ).fetchall()
            nodes = conn.execute(
                f"""
                SELECT node_id, doc_id, parent_id, title, start_page, end_page
                FROM toc_nodes WHERE doc_id IN ({placeholders})
                ORDER BY doc_id, start_page, level, node_id
                """, doc_ids,
            ).fetchall()
        return {
            "chunks": [dict(row) for row in chunks],
            "tables": [dict(row) for row in tables],
            "toc_nodes": [dict(row) for row in nodes],
        }

    def get_section_citation_chunks(
        self, pages: list[tuple[str, int]],
    ) -> dict[tuple[str, int], dict[str, Any]]:
        """Find one real citation anchor on each requested section's starting page."""
        anchors = {}
        with closing(self._connect()) as conn:
            for doc_id, page in sorted(set(pages)):
                row = conn.execute(
                    """
                    SELECT source_type, confidence, bbox_json, unit_scale, section,
                           SUBSTR(content, 1, 240) AS quote
                    FROM chunks WHERE doc_id = ? AND page = ? AND TRIM(content) <> ''
                    ORDER BY CASE source_type WHEN 'text' THEN 0 WHEN 'ocr' THEN 1 ELSE 2 END,
                             bbox_json IS NULL, chunk_id
                    LIMIT 1
                    """,
                    (doc_id, page),
                ).fetchone()
                if row is not None:
                    anchor = dict(row)
                    anchor["bbox"] = _load_json(anchor.pop("bbox_json"), None)
                    anchors[(doc_id, page)] = anchor
        return anchors

    def list_toc_nodes(
        self, workspace_id: str | None = None, doc_id: str | None = None,
    ) -> list[dict[str, Any]]:
        clauses: list[str] = []
        params: list[str] = []
        if workspace_id is not None:
            clauses.append("d.workspace_id = ?")
            params.append(workspace_id)
        if doc_id is not None:
            clauses.append("d.doc_id = ?")
            params.append(doc_id)
        where_sql = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        with closing(self._connect()) as conn:
            rows = conn.execute(
                f"""
                SELECT n.*, d.filename, d.company, d.fiscal_year,
                       (SELECT COUNT(*) FROM chunks c
                        WHERE c.doc_id = n.doc_id AND c.page BETWEEN n.start_page AND n.end_page)
                        AS chunk_count
                FROM toc_nodes n
                JOIN documents d ON d.doc_id = n.doc_id
                {where_sql}
                ORDER BY d.doc_id, n.start_page, n.level, n.node_id
                """,
                params,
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

    def list_tables_for_documents(self, doc_ids: list[str]) -> list[dict[str, Any]]:
        """Return extracted tables across multiple documents in deterministic order."""
        if not doc_ids:
            return []
        placeholders = ", ".join("?" for _ in doc_ids)
        with closing(self._connect()) as conn:
            rows = conn.execute(
                f"""
                SELECT table_id, doc_id, page, section, caption, unit_scale,
                       headers_json, rows_json, numeric_rows_json, bbox_json
                FROM extracted_tables
                WHERE doc_id IN ({placeholders})
                ORDER BY doc_id ASC, page ASC, table_id ASC
                """,
                list(doc_ids),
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
        return _audit_log_record(row) if row is not None else None

    def list_audit_logs(
        self, workspace_id: str | None = None, verdict: str | None = None, limit: int = 100,
    ) -> list[dict[str, Any]]:
        clauses: list[str] = []
        params: list[Any] = []
        if workspace_id is not None:
            clauses.append("""
                (json_extract(a.filters_json, '$.workspace_id') = ? OR (
                    json_extract(a.filters_json, '$.workspace_id') IS NULL AND (
                        EXISTS (
                            SELECT 1
                            FROM json_each(a.response_json, '$.citations') citation
                            JOIN documents d ON d.doc_id = CASE WHEN citation.type = 'object'
                                THEN json_extract(citation.value, '$.doc_id') END
                            WHERE d.workspace_id = ?
                        )
                        OR EXISTS (
                            SELECT 1
                            FROM json_each(
                                CASE WHEN json_type(a.filters_json, '$.doc_ids') = 'array'
                                     THEN a.filters_json ELSE '{}' END,
                                '$.doc_ids'
                            ) filter_doc
                            JOIN documents d ON d.doc_id = CASE WHEN filter_doc.type = 'text'
                                THEN filter_doc.value END
                            WHERE d.workspace_id = ?
                        )
                    )
                ))
            """)
            params.extend((workspace_id, workspace_id, workspace_id))
        if verdict is not None:
            clauses.append("a.verdict = ?")
            params.append(verdict)
        where_sql = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        params.append(max(0, limit))
        with closing(self._connect()) as conn:
            rows = conn.execute(
                f"""
                SELECT a.* FROM audit_logs a
                {where_sql}
                ORDER BY a.created_at DESC, a.run_id DESC
                LIMIT ?
                """,
                params,
            ).fetchall()
        return [_audit_log_record(row) for row in rows]

    def list_threads(self, workspace_id: str | None = None) -> list[dict[str, Any]]:
        where_sql = "WHERE workspace_id = ?" if workspace_id is not None else ""
        params = (workspace_id,) if workspace_id is not None else ()
        with closing(self._connect()) as conn:
            rows = conn.execute(
                f"SELECT * FROM chat_threads {where_sql} ORDER BY updated_at DESC, thread_id ASC",
                params,
            ).fetchall()
        return [_thread_record(row) for row in rows]

    def upsert_thread(self, thread: dict[str, Any]) -> dict[str, Any]:
        with closing(self._connect()) as conn, conn:
            row = conn.execute(
                """
                INSERT INTO chat_threads (
                    thread_id, workspace_id, title, scope_label, company, starred, updated_at, messages_json
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(thread_id) DO UPDATE SET
                    workspace_id = excluded.workspace_id,
                    title = excluded.title,
                    scope_label = excluded.scope_label,
                    company = excluded.company,
                    starred = excluded.starred,
                    updated_at = excluded.updated_at,
                    messages_json = excluded.messages_json
                RETURNING *
                """,
                (
                    thread["thread_id"], thread["workspace_id"], thread["title"],
                    thread.get("scope_label", ""), thread.get("company", ""),
                    thread.get("starred", False), thread.get("updated_at") or _utc_now_iso(),
                    json.dumps(thread.get("messages", [])),
                ),
            ).fetchone()
        return _thread_record(row)

    def update_thread(self, thread_id: str, patch: dict[str, Any]) -> dict[str, Any] | None:
        messages = patch.get("messages")
        with closing(self._connect()) as conn, conn:
            row = conn.execute(
                """
                UPDATE chat_threads SET title = COALESCE(?, title), starred = COALESCE(?, starred),
                    updated_at = COALESCE(?, updated_at), messages_json = COALESCE(?, messages_json)
                WHERE thread_id = ?
                RETURNING *
                """,
                (
                    patch.get("title"), patch.get("starred"), patch.get("updated_at"),
                    json.dumps(messages) if messages is not None else None, thread_id,
                ),
            ).fetchone()
        return _thread_record(row) if row is not None else None

    def delete_thread(self, thread_id: str) -> bool:
        with closing(self._connect()) as conn, conn:
            deleted = conn.execute("DELETE FROM chat_threads WHERE thread_id = ?", (thread_id,))
        return deleted.rowcount > 0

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
