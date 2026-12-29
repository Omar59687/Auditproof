# AuditProof — System Specification (`SPEC.md`)

**Goal:** Build a local-first, zero-hallucination financial & audit document intelligence engine for multi-year SEC 10-K filings, targeting **≥90% accuracy** and **<2% hallucination rate** on FinanceBench, with clickable PDF citations, deterministic Python math, and an exportable audit trail.

---

## 1. System Workflow

```mermaid
flowchart TD
    PDF["10 Years of SEC 10-K PDFs"] --> ROUTE{"Page Content Router"}

    ROUTE -->|"Digital Text"| T1["PyMuPDF Text Extractor"]
    ROUTE -->|"Financial Tables"| T2["Docling / pdfplumber Table Parser + Unit Normalizer"]
    ROUTE -->|"Scanned / Image Text"| T3["RapidOCR Local OCR"]
    ROUTE -->|"Charts & Graphs"| T4["Ollama Vision VLM (tagged chart_vlm)"]

    T1 --> META["Stamp Metadata: company, fiscal_year, page, bbox, source_type"]
    T2 --> META
    T3 --> META
    T4 --> META

    META --> PARSED[("data/parsed/*.json — Cached Extraction")]
    META --> SQLITE[("data/auditproof.db — SQLite + FTS5 + TOC Tree + Tables")]
    META --> VEC[("data/vectors/ — Local Vector Store")]

    Q["Auditor Question"] --> QROUTE{"Query Router (Quant vs Narrative)"}
    QROUTE --> TREE["Hierarchical TOC Tree Navigator (PageIndex-style)"]
    QROUTE --> HYBRID["Hybrid Search: Metadata Filter + BM25 + Vectors + Reranker"]
    SQLITE --> TREE
    SQLITE --> HYBRID
    VEC --> HYBRID

    TREE --> CTX["Merged Verified Evidence Pool"]
    HYBRID --> CTX

    CTX --> LLM["Local LLM via Ollama (OpenAI-compatible API)"]
    LLM -->|"References Footnote"| ITER["Iterative Footnote Lookup (1-2 hops)"]
    ITER --> CTX
    LLM -->|"Needs Math"| SANDBOX["AST-Restricted Python Math Sandbox"]
    SANDBOX --> LLM

    LLM --> DRAFT["Draft Answer + Citations + Math Trace"]
    DRAFT --> V1{"Verifier Stage 1: Deterministic Code Check"}
    V1 -->|"Fail"| ABSTAIN["Hard Abstention: ABSTAINED"]
    V1 -->|"Pass"| V2{"Verifier Stage 2: Local LLM Entailment Check"}
    V2 -->|"Fail"| ABSTAIN
    V2 -->|"Pass"| FINAL["Verified Answer + Clickable PDF Citations + Audit Log"]
    FINAL --> AUDIT[("data/auditproof.db — audit_logs")]
```

---

## 2. Component Breakdown

### 2.1 Four-Lane PDF Ingestion (`backend/ingest/`)
1. **Plain Text (`source_type: "text"`):** Extracted via `PyMuPDF` (`fitz`) preserving reading order, exact page number, and bounding box `bbox: [x0, y0, x1, y1]`.
2. **Financial Tables (`source_type: "table"`):** Extracted via `pdfplumber` / `Docling` into structured JSON (`headers`, `rows`, `markdown`) with automatic:
   - **Unit normalization:** detects `$ in millions`, `$ in thousands`, `$ in billions` from table headers/captions and stores `unit_scale`.
   - **Accounting negative normalization:** converts `(1,234)` → `-1234.0`.
3. **Text Inside Images / Scans (`source_type: "ocr"`):** Triggered **only** when a page has low selectable text or embedded text images, using `rapidocr-onnxruntime` locally. Stores `ocr_confidence`.
4. **Charts & Graphs (`source_type: "chart_vlm"`):** Triggered **only** on detected chart crops via local Ollama Vision (`qwen2.5vl` / `llama3.2-vision`). Tagged `confidence: "INFERRED"` so the Verification Gate never treats a visual estimate as an exact audited table figure.
5. **Hierarchical TOC Tree Builder (PageIndex-style):** Extracts SEC 10-K structure (`Item 1A Risk Factors`, `Item 7 MD&A`, `Item 8 Financial Statements`, `Notes to Consolidated Financial Statements`) + concise page summaries so retrieval can navigate by section like a human auditor.

### 2.2 Local Storage Layout (`data/`)
- `data/raw_pdfs/<doc_id>.pdf` — Original PDFs served to the UI PDF viewer.
- `data/parsed/<doc_id>.json` — Full cached extraction (never re-parse the same PDF twice).
- `data/auditproof.db` — SQLite database with tables:
  - `documents` (`doc_id`, `filename`, `company`, `ticker`, `fiscal_year`, `doc_type`, `page_count`, `ingested_at`)
  - `toc_nodes` (`node_id`, `doc_id`, `parent_id`, `title`, `start_page`, `end_page`, `summary`)
  - `chunks` (`chunk_id`, `doc_id`, `page`, `section`, `source_type`, `bbox_json`, `unit_scale`, `content`, `summary`)
  - `chunks_fts` (SQLite `FTS5` virtual table for exact BM25 keyword search)
  - `extracted_tables` (`table_id`, `doc_id`, `page`, `section`, `caption`, `unit_scale`, `headers_json`, `rows_json`, `bbox_json`)
  - `audit_logs` (`run_id`, `created_at`, `question`, `filters_json`, `verdict`, `response_json`, `latency_ms`)
- `data/vectors/` — Local persistent `chromadb` collection keyed by `chunk_id` using `BAAI/bge-small-en-v1.5` (or Ollama `nomic-embed-text`).

### 2.3 Multi-Year Hybrid Retrieval + Iterative Footnote Lookup (`backend/retrieval/`)
- **Strict Metadata Pre-Filtering:** Filters by `company` and `fiscal_year` first so FY2019 never contaminates FY2024.
- **Query Router:** Classifies queries as `QUANT` (prioritize `extracted_tables` + Item 8), `NARRATIVE` (prioritize Item 1A/Item 7 text), or `MIXED`.
- **Fusion + Reranking:** Combines TOC Tree candidate pages + SQLite FTS5 BM25 + ChromaDB dense vectors via Reciprocal Rank Fusion (RRF), then reranks top-25 → top-8 with a local Cross-Encoder (`BAAI/bge-reranker-base` or `ms-marco-MiniLM-L-6-v2`).
- **Iterative Footnote Hop:** If retrieved evidence references another note (e.g., *"See Note 14 — Debt"*), executes 1–2 targeted follow-up lookups before answering.

### 2.4 Reasoning & AST Python Math Sandbox (`backend/engine/`)
- **Model Client:** Standard `openai` Python SDK pointed at `LLM_BASE_URL` (default `http://localhost:11434/v1` for Ollama). Swappable to vLLM or any OpenAI-compatible cloud endpoint with 1 env var.
- **AST Math Sandbox:** Whitelisted Python AST evaluator supporting arithmetic, `sum`, `min`, `max`, `abs`, `round`, and named financial helpers (`yoy_growth`, `margin`, `cagr`, `ratio`). Zero imports, zero file/network access, strict 2-second timeout. Returns exact `expression`, `inputs`, `result`, and `units`.

### 2.5 Two-Stage Hybrid Verification Gate (`backend/verifier/`)
- **Stage 1 (Deterministic Code Checks — Fast):**
  1. Every cited `(doc_id, page)` exists in SQLite.
  2. Every cited quote substring matches the stored chunk (normalized whitespace/punctuation).
  3. Every numeric value in the final answer matches either a verified source cell (accounting for `unit_scale` and rounding tolerance `±0.5%`) or a verified Python sandbox `result`.
  4. Rejects exact-number claims sourced solely from `chart_vlm` unless corroborated by a table/text source.
- **Stage 2 (Local LLM Entailment Check):**
  - Verifies each non-numeric qualitative claim is strictly entailed by its cited chunk (`EXTRACTED` / `INFERRED` / `UNSUPPORTED`).
- **Hard Abstention Policy:**
  - If required evidence is missing or Stage 1/2 fails, return `verdict: "ABSTAINED"` with `failure_reasons` and `checked_sources` rather than hallucinating.

---

## 3. Tech Stack Summary
- **Backend:** Python 3.11+, `uv`, `FastAPI`, `Pydantic v2`, `uvicorn`, `openai`, `pymupdf`, `pdfplumber`, `docling`, `rapidocr-onnxruntime`, `chromadb`, `sentence-transformers`, `pytest`, `httpx`
- **Frontend (Thread 2):** `Next.js` (App Router), `TypeScript`, `Tailwind CSS`, `react-pdf` / `pdf.js`

---

## 4. Milestones

| Milestone | Scope | Exit Criteria |
| :--- | :--- | :--- |
| **M0: Setup & Hardware Check** | Inspect GPU/RAM/Python/Ollama; pick best local model; scaffold `backend/`, `pyproject.toml`, config, `pytest` | Ollama responds via OpenAI-compatible client; `pytest` runs green |
| **M1: 4-Lane Ingestion + TOC Tree** | Digital text, table + unit normalizer, conditional OCR, chart VLM stub/hook, TOC tree builder, `data/parsed/` cache | Unit tests pass on real SEC 10-K pages including multi-row tables and `(1,234)` negatives |
| **M2: Multi-Year Hybrid Search** | SQLite FTS5 + ChromaDB + metadata filters + TOC navigator + RRF + Cross-Encoder reranker | Multi-year retrieval tests hit correct company/year/table in top-5 |
| **M3: Math Sandbox + Verifier + API** | AST Python sandbox, iterative footnote loop, Two-Stage Verification Gate, Hard Abstention, FastAPI matching `docs/API_CONTRACT.md` | End-to-end tests prove verified answers, caught hallucinations, and clean abstentions |
| **M4: FinanceBench 4-Stage Ablation** | Run automated benchmark (`Naive` → `+Tables/TOC` → `+Math` → `+Verifier`) and generate Master's technical report | Reproducible results table targeting **≥90% accuracy** and **<2% hallucinations** |
| **M5: Full-Stack Integration** | Connect Thread 1 FastAPI to Thread 2 Next.js split-screen Auditor UI + clickable PDF highlights | End-to-end live demo verified in browser |
| **M6 (v2): Cross-Year Contradictions** | Automated cross-year/footnote consistency scanner | Flags real discrepancies with side-by-side citations |
