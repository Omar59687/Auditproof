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
  "llm_model": "qwen2.5:14b",
  "documents_indexed": 10
}
```

---

### 2.2 `POST /api/v1/documents/ingest`
Upload and ingest a PDF (`multipart/form-data`).

**Form Fields:**
- `file`: PDF binary (required)
- `company`: string (optional — auto-detected from filing if omitted)
- `fiscal_year`: integer (optional — auto-detected if omitted)
- `doc_type`: `"10-K" | "10-Q" | "audit_report" | "other"` (default `"10-K"`)

**Response `201 Created`:**
```json
{
  "doc_id": "aapl_2023_10k",
  "filename": "AAPL_FY2023_10K.pdf",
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
List all indexed documents (used for sidebar document selector and year filters).

**Response `200 OK`:**
```json
{
  "documents": [
    {
      "doc_id": "aapl_2023_10k",
      "filename": "AAPL_FY2023_10K.pdf",
      "company": "Apple Inc.",
      "fiscal_year": 2023,
      "doc_type": "10-K",
      "page_count": 80,
      "ingested_at": "2026-12-25T12:00:00Z"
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
    "doc_ids": []
  },
  "strict_mode": true
}
```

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
    "model": "qwen2.5:14b"
  }
}
```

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

### 2.7 `GET /api/v1/audit-logs/{run_id}?format=json|markdown`
Export the complete auditable trace for any query run (for Big 4 compliance review).

---

## 3. UI Design Notes for Thread 2 (`web/`)
- **Split-Screen Layout:**
  - **Left Pane (~50%):** Document/Year filter bar + Chat thread. Each assistant message shows:
    1. Verdict pill (`VERIFIED` in green / `ABSTAINED` in amber-red).
    2. Answer text with clickable inline citation chips (`[cit_1]`).
    3. Collapsible **Python Math Trace** panel (exact formula, inputs, result).
    4. Collapsible **Verification Gate** panel (Stage 1 & Stage 2 checks) + **Export Audit Log** button (`JSON` / `Markdown`).
  - **Right Pane (~50%):** Embedded PDF viewer (`pdf.js` / `react-pdf`). Clicking `[cit_1]` jumps straight to `doc_id` → `page` and draws a highlight rectangle over `bbox`, displaying `source_type` (`table`, `text`, `ocr`, `chart_vlm`) and `confidence` badge.
