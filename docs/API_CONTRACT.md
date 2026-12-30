# AuditProof — API Contract (`API_CONTRACT.md`)

**Single Source of Truth between Thread 1 (`backend/`) and Thread 2 (`web/`).**  
Base URL (local dev): `http://localhost:8000/api/v1`

Thread 2 can immediately build the entire Next.js split-screen Auditor UI using the exact JSON schemas and mock payloads below.

---

## 1. Shared Data Types

### `SourceType`
`"text" | "table" | "ocr" | "chart_vlm"`

### `ConfidenceTag`
`"EXTRACTED" | "INFERRED" | "AMBIGUOUS"`

### `Verdict`
`"VERIFIED" | "ABSTAINED"`

### `Citation`
```json
{
  "citation_id": "cit_1",
  "doc_id": "aapl_2023_10k",
  "filename": "AAPL_FY2023_10K.pdf",
  "company": "Apple Inc.",
  "fiscal_year": 2023,
  "page": 31,
  "section": "Item 8 — Consolidated Statements of Operations",
  "source_type": "table",
  "confidence": "EXTRACTED",
  "unit_scale": "millions",
  "quote": "Total net sales | $ 383,285 | $ 394,328",
  "bbox": [72.0, 210.5, 540.2, 248.0]
}
```
> **Note on `bbox`:** PDF coordinate box `[x0, y0, x1, y1]` in PDF points (origin top-left via PyMuPDF) plus `page_width` and `page_height` available from the page metadata endpoint so `pdf.js` can scale highlights accurately to any zoom level.

### `MathStep`
```json
{
  "step_id": "math_1",
  "description": "Compute YoY revenue percentage change from FY2022 to FY2023",
  "expression": "(rev_2023 - rev_2022) / rev_2022 * 100",
  "inputs": {
    "rev_2023": 383285.0,
    "rev_2022": 394328.0
  },
  "result": -2.8005,
  "unit": "%",
  "sandbox_verified": true
}
```

### `VerificationCheck`
```json
{
  "stage": "deterministic" ,
  "check_name": "numeric_grounding",
  "passed": true,
  "detail": "All 3 numeric values match cited table cells or verified Python sandbox outputs within 0.5% tolerance."
}
```

---

## 2. Endpoints

### 2.1 `GET /api/v1/health`
Check backend + local Ollama readiness.

**Response `200 OK`:**
```json
{
  "status": "ok",
  "llm_provider": "ollama",
  "llm_model": "qwen3:8b",
  "documents_indexed": 10,
  "llm_reachable": true,
  "available_models": ["qwen3:8b", "nomic-embed-text"]
}
```
> `llm_reachable` and `available_models` probe the configured LLM server with a short timeout so `/health` always responds quickly even when Ollama is stopped (`llm_reachable: false`, `available_models: []`).

---

### 2.1b Workspaces CRUD (`/api/v1/workspaces`)

#### `GET /api/v1/workspaces`
List all persisted workspaces ordered by creation time.

**Response `200 OK`:**
```json
{
  "workspaces": [
    {
      "workspace_id": "ws_apple",
      "name": "Apple Inc.",
      "ticker": "AAPL",
      "description": "FY2021–FY2023 Form 10-K filings",
      "icon": "apple",
      "color": "obsidian",
      "created_at": "2026-12-25T12:00:00Z",
      "document_count": 3
    }
  ]
}
```

#### `POST /api/v1/workspaces`
Create a new workspace (`201 Created`).

**Request:**
```json
{
  "name": "Tesla Inc.",
  "ticker": "TSLA",
  "description": "Annual filings and audit workpapers",
  "icon": "building",
  "color": "cobalt"
}
```
> `icon` (default `"building"`) and `color` (default `"obsidian"`) are optional workspace identity keys persisted in SQLite.

#### `PATCH /api/v1/workspaces/{workspace_id}`
Update `name`, `ticker`, `description`, `icon`, and/or `color` (`200 OK`, `404` if not found).

#### `DELETE /api/v1/workspaces/{workspace_id}`
Delete a workspace (`200 OK`, `404` if not found). Unassigns `workspace_id` on linked documents (`NULL`) and removes workspace-scoped chat threads.

**Response `200 OK`:**
```json
{
  "deleted": true,
  "workspace_id": "ws_tesla"
}
```

#### `GET /api/v1/workspaces/{workspace_id}/overview` & `GET /api/v1/overview`
Deterministic, SQLite-grounded overview computed strictly from stored `documents` and `extracted_tables` (zero LLM inference). Optional query parameter `doc_id` scopes financial KPIs and chart series to a single PDF in the workspace; omit `doc_id` to combine all financial PDFs in the workspace (merging comparative years and preferring the newest filing on overlapping years).

**Response `200 OK`:**
```json
{
  "workspace_id": "ws_apple",
  "selected_doc_id": null,
  "total_documents": 3,
  "financial_document_count": 2,
  "general_document_count": 1,
  "mode": "financial",
  "documents_summary": [
    {
      "doc_id": "aapl_2023_10k",
      "display_name": "AAPL_FY2023_10K.pdf",
      "fiscal_year": 2023,
      "has_financial_data": true,
      "metrics_found": 4
    }
  ],
  "kpis": [
    {
      "id": "revenue",
      "label": "Total Revenue",
      "value": "$383,285M",
      "delta": "-2.80%",
      "delta_direction": "down",
      "trend_note": "Down $11,043M vs 2022",
      "source_note": "AAPL_FY2023_10K.pdf · p. 31",
      "citation": {
        "citation_id": "ov_rev_2023",
        "doc_id": "aapl_2023_10k",
        "filename": "AAPL_FY2023_10K.pdf",
        "company": "Apple Inc.",
        "fiscal_year": 2023,
        "page": 31,
        "section": "Item 8 — Consolidated Statements of Operations",
        "source_type": "table",
        "confidence": "EXTRACTED",
        "unit_scale": "millions",
        "quote": "Total net sales | $383,285 | $394,328",
        "bbox": [72.0, 210.5, 540.2, 248.0]
      }
    }
  ],
  "chart_series": [
    {
      "period": "2022",
      "revenue": 394328.0,
      "net_income": 99803.0,
      "operating_income": 119437.0,
      "gross_margin_pct": 43.3,
      "operating_margin_pct": 30.3,
      "net_margin_pct": 25.3,
      "source_label": "AAPL_FY2023_10K.pdf · p. 31",
      "citation": { "...": "Citation" }
    }
  ],
  "table_insights": {
    "title": "Portfolio Composition & Weighted Average Yields",
    "doc_id": "mfic_form_10k_dec2025",
    "filename": "mfic-form-10k-dec2025.pdf",
    "page": 82,
    "section": "Item 7 — MD&A",
    "unit_label": "%",
    "series_labels": ["2025", "2024"],
    "rows": [
      { "label": "First lien debt", "values": [95.0, 92.0] },
      { "label": "Total debt yield", "values": [9.7, 10.8] }
    ],
    "citation": { "...": "Citation" }
  },
  "document_profile": {
    "total_pages": 254,
    "total_chunks": 1475,
    "total_tables": 522,
    "lane_counts": {
      "text": 952,
      "table": 522,
      "ocr": 1,
      "chart_vlm": 0
    },
    "sections": [
      {
        "id": "toc_item8",
        "doc_id": "mfic_form_10k_dec2025",
        "title": "Item 8. Financial Statements",
        "start_page": 95,
        "end_page": 246,
        "page_span": 152,
        "chunk_count": 924,
        "table_count": 368,
        "citation": { "...": "Citation" }
      }
    ]
  }
}
```
> `mode` is `"empty"` (`total_documents == 0`), `"general"` (no financial metrics in the scoped selection or `financial_document_count == 0`), or `"financial"` (scoped selection has extracted financial metrics). `financial_document_count` and `general_document_count` always reflect workspace totals across `documents_summary`. `delta` is `null` and `delta_direction` is `"flat"` when only a single period is present. Individual `chart_series[]` numeric fields (`revenue`, `net_income`, `operating_income`, `gross_margin_pct`, `operating_margin_pct`, `net_margin_pct`) may be `null` when that metric is absent for a given period. `table_insights` is `null` when no clean multi-column numeric table is found, and `document_profile` is `null` only when `total_documents == 0`.

---

### 2.2 `POST /api/v1/documents/ingest`
Upload and ingest a PDF (`multipart/form-data`).

**Form Fields:**
- `file`: PDF binary (required)
- `company`: string (optional — auto-detected from filing if omitted)
- `fiscal_year`: integer (optional — auto-detected if omitted)
- `doc_type`: `"10-K" | "10-Q" | "audit_report" | "other"` (default `"10-K"`)
- `workspace_id`: string (optional — associates the document with a workspace)
- `display_name`: string (optional — custom UI label; defaults to `filename`)

**Response `201 Created`:**
```json
{
  "doc_id": "aapl_2023_10k",
  "filename": "AAPL_FY2023_10K.pdf",
  "display_name": "Apple FY23 Audited 10-K",
  "workspace_id": "ws_apple",
  "company": "Apple Inc.",
  "fiscal_year": 2023,
  "doc_type": "10-K",
  "page_count": 80,
  "stats": {
    "text_chunks": 214,
    "tables_extracted": 38,
    "ocr_pages": 0,
    "chart_vlm_crops": 4,
    "toc_nodes": 26,
    "ingest_ms": 4820
  }
}
```

---

### 2.3 `GET /api/v1/documents`
List all indexed documents (used for sidebar document selector, Filings grid/table, and year filters).
Optional query parameters: `company`, `fiscal_year` (repeatable), `workspace_id`.

**Response `200 OK`:**
```json
{
  "documents": [
    {
      "doc_id": "aapl_2023_10k",
      "filename": "AAPL_FY2023_10K.pdf",
      "display_name": "AAPL_FY2023_10K.pdf",
      "workspace_id": "ws_apple",
      "company": "Apple Inc.",
      "fiscal_year": 2023,
      "doc_type": "10-K",
      "page_count": 80,
      "ingested_at": "2026-12-25T12:00:00Z"
    }
  ]
}
```

### 2.3b `PATCH /api/v1/documents/{doc_id}`
Update persisted metadata for an indexed document (`200 OK`, `404` if not found).

**Request:**
```json
{
  "display_name": "Apple FY23 Audited 10-K",
  "company": "Apple Inc.",
  "fiscal_year": 2023,
  "doc_type": "10-K",
  "workspace_id": "ws_apple"
}
```

**Response `200 OK`:** Updated `DocumentRecord` object.

### 2.3c `DELETE /api/v1/documents/{doc_id}`
Permanently delete a document and all of its SQLite chunks, FTS5 entries, tables, TOC nodes, embeddings, and raw/parsed files (`200 OK`, `404` if not found).

**Response `200 OK`:**
```json
{
  "deleted": true,
  "doc_id": "aapl_2023_10k"
}
```

### 2.3d `GET /api/v1/documents/{doc_id}/toc` & `GET /api/v1/toc`
Return detected Table of Contents / document section nodes from SQLite (`GET /api/v1/toc` accepts optional `workspace_id` query parameter).

**Response `200 OK`:**
```json
{
  "toc_nodes": [
    {
      "node_id": "toc_1",
      "doc_id": "aapl_2023_10k",
      "filename": "AAPL_FY2023_10K.pdf",
      "company": "Apple Inc.",
      "fiscal_year": 2023,
      "parent_id": null,
      "title": "Item 8. Financial Statements",
      "level": 1,
      "start_page": 31,
      "end_page": 62,
      "summary": "Consolidated financial statements and notes",
      "chunk_count": 24
    }
  ]
}
```

---

### 2.4 `GET /api/v1/documents/{doc_id}/file`
Streams the raw PDF binary (`application/pdf`) for the right-pane PDF viewer.

### 2.5 `GET /api/v1/documents/{doc_id}/pages/{page}`
Returns page dimensions (`page_width`, `page_height`) and extracted blocks/tables for overlay highlights.

**Response `200 OK`:**
```json
{
  "doc_id": "aapl_2023_10k",
  "page": 31,
  "page_width": 612.0,
  "page_height": 792.0,
  "blocks": [
    {
      "chunk_id": "aapl_2023_10k_p31_t1",
      "source_type": "table",
      "bbox": [72.0, 210.5, 540.2, 248.0]
    }
  ]
}
```

---

### 2.6 `POST /api/v1/query`
Run an audited question across one or more ingested filings.

**Request:**
```json
{
  "question": "What was Apple's YoY total net sales growth in FY2023 compared to FY2022?",
  "filters": {
    "company": "Apple Inc.",
    "fiscal_years": [2022, 2023],
    "doc_ids": [],
    "workspace_id": "ws_apple"
  },
  "strict_mode": true,
  "model": "qwen3:8b",
  "conversation_history": [
    { "role": "user", "content": "What was Apple's total net sales in FY2023?" },
    { "role": "assistant", "content": "Apple reported total net sales of $383,285 million in FY2023." }
  ]
}
```
> `filters.workspace_id`, `model`, and `conversation_history` are optional. When `filters.workspace_id` is provided and `filters.doc_ids` is empty, retrieval automatically scopes to documents belonging to that workspace. When `model` is provided, the orchestrator routes generation and entailment checks to that model. When `conversation_history` is provided (bounded to the last 6 turns of `{ role: "user" | "assistant", content: string }`), the orchestrator uses it **strictly** to resolve pronouns/ellipsis into a standalone retrieval question — prior turns are **never** treated as grounded evidence or math operands; every numeric claim and citation must still pass Stage-1 and Stage-2 verification against freshly retrieved filing chunks.

**Response `200 OK` (Verified Example):**
```json
{
  "run_id": "run_20261225_001",
  "verdict": "VERIFIED",
  "answer": "Apple's total net sales declined by 2.80% YoY in FY2023, decreasing from $394,328 million in FY2022 to $383,285 million in FY2023 [cit_1].",
  "abstention_reason": null,
  "citations": [
    {
      "citation_id": "cit_1",
      "doc_id": "aapl_2023_10k",
      "filename": "AAPL_FY2023_10K.pdf",
      "company": "Apple Inc.",
      "fiscal_year": 2023,
      "page": 31,
      "section": "Item 8 — Consolidated Statements of Operations",
      "source_type": "table",
      "confidence": "EXTRACTED",
      "unit_scale": "millions",
      "quote": "Total net sales | $ 383,285 | $ 394,328",
      "bbox": [72.0, 210.5, 540.2, 248.0]
    }
  ],
  "math_trace": [
    {
      "step_id": "math_1",
      "description": "Compute YoY revenue percentage change from FY2022 to FY2023",
      "expression": "(rev_2023 - rev_2022) / rev_2022 * 100",
      "inputs": { "rev_2023": 383285.0, "rev_2022": 394328.0 },
      "result": -2.8005,
      "unit": "%",
      "sandbox_verified": true
    }
  ],
  "verification": {
    "passed": true,
    "checks": [
      {
        "stage": "deterministic",
        "check_name": "citation_existence",
        "passed": true,
        "detail": "1/1 citations matched stored pages and quotes."
      },
      {
        "stage": "deterministic",
        "check_name": "numeric_grounding",
        "passed": true,
        "detail": "All numeric values matched table cells or sandbox output."
      },
      {
        "stage": "entailment",
        "check_name": "claim_support",
        "passed": true,
        "detail": "All qualitative claims supported by cited evidence."
      }
    ]
  },
  "metrics": {
    "query_route": "QUANT",
    "retrieval_hops": 1,
    "latency_ms": 3420,
    "model": "qwen2.5:14b",
    "effective_question": null,
    "debug_trace": {
      "original_question": "What was Apple's YoY total net sales growth in FY2023 compared to FY2022?",
      "effective_question": "What was Apple's YoY total net sales growth in FY2023 compared to FY2022?",
      "rewritten": false,
      "retrieved_chunk_ids": ["aapl_2023_10k_p31_t1"],
      "repair_attempts": 0
    }
  }
}
```
> `metrics.query_route` is `"QUANT" | "NARRATIVE" | "MIXED" | "EXPLORATORY"`. `metrics.effective_question` is populated (non-null) **only** when a multi-turn follow-up rewrite actually changed the question; otherwise `null`. `metrics.debug_trace` is optional and provides transparent diagnostics (`original_question`, `effective_question`, `rewritten`, `retrieved_chunk_ids`, `repair_attempts`, `stage_timings_ms`) for audit inspection.

**Response `200 OK` (Hard Abstention Example):**
```json
{
  "run_id": "run_20261225_002",
  "verdict": "ABSTAINED",
  "answer": "Insufficient verified evidence to answer this question reliably.",
  "abstention_reason": "No audited table or text in the indexed FY2023 filings reports Q4 regional breakdown for Jordan.",
  "citations": [],
  "math_trace": [],
  "verification": {
    "passed": false,
    "checks": [
      {
        "stage": "deterministic",
        "check_name": "evidence_coverage",
        "passed": false,
        "detail": "Top-8 retrieved chunks did not contain requested metric."
      }
    ]
  },
  "metrics": {
    "query_route": "QUANT",
    "retrieval_hops": 2,
    "latency_ms": 2910,
    "model": "qwen2.5:14b"
  }
}
```

---

### 2.7 `GET /api/v1/audit-logs` & `GET /api/v1/audit-logs/{run_id}?format=json|markdown`
- `GET /api/v1/audit-logs?workspace_id=...&verdict=VERIFIED|ABSTAINED&limit=100` lists persisted audit log entries in reverse chronological order (`{ "audit_logs": [...] }`).
- `GET /api/v1/audit-logs/{run_id}?format=json|markdown` exports the complete auditable trace for any query run (for Big 4 compliance review).

---

### 2.8 Chat Threads CRUD (`/api/v1/threads`)
Persist workspace-scoped audit chat conversations across browser reloads.

- `GET /api/v1/threads?workspace_id=...` → `200 OK`: `{ "threads": [...] }`
- `POST /api/v1/threads` → `201 Created`: Create or upsert a thread (`thread_id`, `workspace_id`, `title`, `scope_label`, `company`, `starred`, `updated_at`, `messages`)
- `PATCH /api/v1/threads/{thread_id}` → `200 OK` (`404` if missing): Update `title`, `starred`, `updated_at`, and/or `messages`
- `DELETE /api/v1/threads/{thread_id}` → `200 OK` (`404` if missing): `{ "deleted": true, "thread_id": "..." }`

---

## 3. UI Design Notes for Thread 2 (`web/`)
- **Split-Screen Layout:**
  - **Left Pane (~50%):** Document/Year filter bar + Chat thread. Each assistant message shows:
    1. Verdict pill (`VERIFIED` in green / `ABSTAINED` in amber-red).
    2. Answer text with clickable inline citation chips (`[cit_1]`).
    3. Collapsible **Python Math Trace** panel (exact formula, inputs, result).
    4. Collapsible **Verification Gate** panel (Stage 1 & Stage 2 checks) + **Export Audit Log** button (`JSON` / `Markdown`).
  - **Right Pane (~50%):** Embedded PDF viewer (`pdf.js` / `react-pdf`). Clicking `[cit_1]` jumps straight to `doc_id` → `page` and draws a highlight rectangle over `bbox`, displaying `source_type` (`table`, `text`, `ocr`, `chart_vlm`) and `confidence` badge.
