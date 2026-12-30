# AuditProof

**Local-first, zero-hallucination financial & audit document intelligence engine for multi-year SEC 10-K filings.**

[![Python 3.12](https://img.shields.io/badge/Python-3.12-3776AB?logo=python&logoColor=white)](https://www.python.org/downloads/release/python-3120/)
[![FastAPI](https://img.shields.io/badge/FastAPI-0.115+-009688?logo=fastapi&logoColor=white)](https://fastapi.tiangolo.com/)
[![SQLite FTS5](https://img.shields.io/badge/SQLite-FTS5-003B57?logo=sqlite&logoColor=white)](https://www.sqlite.org/fts5.html)
[![Tests](https://img.shields.io/badge/Tests-771%20Passing-2EA44F)](#3-run-the-test-suites)
[![Blind Hallucination](https://img.shields.io/badge/Blind%20Hallucination-0.0%25-16A34A)](#verified-financebench-evaluation-results)
[![License: MIT](https://img.shields.io/badge/License-MIT-F59E0B)](LICENSE)

AuditProof turns complex multi-year SEC 10-K PDFs into auditable answers backed by **exact clickable PDF bounding-box citations**, **deterministic AST-sandboxed Python math**, and a **Two-Stage Verification Gate** that refuses to guess when evidence is missing, conflicting, or unverified.

---

## Why AuditProof?

Standard RAG pipelines break on audited financial filings: they split tables across chunks, lose unit headers (`$ in millions`), confuse fiscal years, let LLMs do mental arithmetic, and fabricate confident answers when data is absent. AuditProof replaces best-effort generation with **four non-negotiable engineering guarantees**:

1. **Zero Mental Math** — LLMs are never trusted to add, divide, or compute ratios in prose. Every financial calculation executes inside an AST-restricted Python math sandbox (`backend/auditproof/engine/math_sandbox.py`) with zero imports, strict AST node/depth/exponent limits, whitelisted operators and helpers (`abs`, `round`, `min`, `max`, `sum`, `yoy_growth`, `margin`, `ratio`, `cagr`), and a verifiable `math_trace`.
2. **Zero Unverified Citations** — Every numeric claim and qualitative statement maps to an exact `[doc_id, page, bbox, source_type]` citation (or a verified sandbox output). Stage-1 checks confirm that every cited page exists in SQLite, every quote matches stored evidence, and every number reconciles within `±0.5%` tolerance after unit normalization.
3. **Chart Honesty** — Visual extractions from charts and graphs (`source_type: "chart_vlm"`) are tagged `INFERRED` / `AMBIGUOUS`. The verification gate refuses to treat a VLM estimate as an exact audited figure unless corroborated by a `table` or `text` source.
4. **Hard Abstention (Fail-Closed)** — When evidence is missing, outside the requested fiscal year, fails deterministic checks (Stage 1), or fails entailment verification (Stage 2), AuditProof returns `verdict: "ABSTAINED"` with `abstention_reason` and the checks executed—never guessing.

---

## Architecture

```mermaid
flowchart LR
    PDF["SEC 10-K PDFs"] --> INGEST["4-Lane PDF Ingestion (PyMuPDF + pdfplumber + RapidOCR + VLM)"]
    INGEST --> STORE["SQLite + FTS5 + Local Vector Store (data/auditproof.db)"]
    INGEST --> TOC["SEC 10-K TOC Tree"]

    Q["Auditor Question + Filters"] --> RET["Hybrid Retrieval + SEC TOC Navigator + Statement Pinning"]
    STORE --> RET
    TOC --> RET
    RET --> RERANK["FlashRank Cross-Encoder Reranker"]
    RERANK --> ORCH["Orchestrator + Iterative Footnote Hops"]

    ORCH --> MATH["AST-Restricted Python Math Sandbox"]
    MATH --> ORCH
    ORCH --> S1{"Stage-1 Deterministic Gate"}
    S1 -->|"Fail"| ABST["Hard Abstention: ABSTAINED"]
    S1 -->|"Pass"| S2{"Stage-2 Entailment Gate"}
    S2 -->|"Fail"| ABST
    S2 -->|"Pass"| OUT["VERIFIED Answer + Citations + Math Trace"]

    OUT --> API["FastAPI REST API + Audit Log Export"]
    ABST --> API
    API --> UI["Next.js Split-Screen Auditor UI + pdf.js Highlights"]
```

- **Storage & Caching:** Full parsed PDFs are cached under `data/parsed/` and indexed into SQLite (`documents`, `toc_nodes`, `chunks`, `chunks_fts`, `extracted_tables`, `audit_logs`) plus a local persistent vector index (`LocalVectorIndex` in SQLite).
- **Provider Portability:** Uses the standard `openai` Python SDK pointed at `LLM_BASE_URL` (default `http://localhost:11434/v1` for local Ollama). Swap to Groq, vLLM, LM Studio, or any OpenAI-compatible endpoint via `.env`.

---

## Product Highlights (Auditor Web UI)

The Next.js 15 + React 19 auditor workspace connects directly to the FastAPI contract with zero mock drift:

- **Multi-Workspace Management** — Isolated workspaces persisted in SQLite with customizable identities (13 icons, 8 color palettes), isolated filings, persisted chat threads (rename, star, delete), and saved preferences.
- **Adaptive Financial Quick Overview** — Deterministic, zero-LLM KPI cards and interactive multi-year Revenue / Net Income, Gross Margin %, and Operating / Net Margin % charts (Recharts), paired with extracted multi-column `table_insights`, document section depth, and click-to-PDF proof modals.
- **Full-Page Continuous PDF Reader & Evidence Highlights** — Continuous `pdf.js` reader (`pdf-reader-view.tsx`) with zoom controls, PDF download, Ask AI handoff, and a collapsible Table-of-Contents & metadata Settings inspector, paired with `evidence-pane.tsx` for exact `pdf.js` bounding-box citation highlights in Audit Chat and proof modals.
- **Split-Screen Audit Chat** — Multi-PDF scoping, bounded follow-up conversation context (`conversation_history`, last 6 turns used strictly to resolve follow-ups into standalone queries), Stop/Cancel via `AbortController`, Edit & Resubmit prompts, Regenerate answers, interactive Mermaid diagram rendering (zoom, SVG download, code toggle, theme sync), and automatic Arabic/RTL & BiDi paragraph direction (`bidi.ts`) with isolated LTR numeric/citation spans.
- **Themes, Command Palette & Compliance Export** — Obsidian Dark & Light theme toggle (`next-themes`), universal `Ctrl+K` Command Palette (`cmdk`), and a resizable Audit Log view with one-click JSON and Markdown compliance exports.

---

## Verified FinanceBench Evaluation Results

All evaluations use real public SEC 10-K filings and questions from [FinanceBench](https://github.com/patronus-ai/financebench), evaluated with `evals/run_ablation.py` (reports committed under `evals/results*/`).

### Table A: Zero-Leakage Blind Test #2 (Head-to-Head Ablation)

**Dataset:** `evals/financebench_blind_final_30.json` — **30 unseen questions** (**20 answerable / 10 unanswerable**) across **10 unseen Fortune 500 companies** (Lockheed Martin, MGM Resorts, Microsoft, Netflix, Nike, PayPal, Pfizer, Ulta Beauty, Verizon, Walmart) and **20 unseen 10-K filings** with **0% company or document overlap** against all prior dev, held-out, and blind splits.  
**Model:** `openai/gpt-oss-20b` (via OpenAI-compatible API).

| Stage | Questions (Ans / Unans) | Accuracy % | Hallucination % | Recall@5 % | True Abstention % | False Abstention % | p50 (ms) | p95 (ms) |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| `S1_NaiveRAG` | 30 (20 / 10) | 30.00% | 64.71% | 55.00% | 50.00% | 40.00% | 22,985 | 23,412 |
| `S4_FullAuditProof` | 30 (20 / 10) | **60.00%** | **0.00%** | **90.00%** | **100.00%\*** | **30.00%** | 46,273 | 273,592 |
| **Delta (`S4` vs `S1`)** | — | **+30.00 pp** | **-64.71 pp** | **+35.00 pp** | **+50.00 pp** | **-10.00 pp** | — | — |

**Failure Mode Shift (`S1_NaiveRAG` → `S4_FullAuditProof`):** `retrieval_miss` `3 → 0`, `math_error` `1 → 0`, `reasoning_error` `7 → 2`, `false_abstention` `8 → 6`, `table_parse` `0 → 0`.

> **\*Honest Rate-Limit & Cross-Model Footnote:**  
> - On `openai/gpt-oss-20b` (Blind Test #2), **3/10** unanswerable traps were cleanly refused by the LLM (`unans_fb_025`, `026`, `031`) and **7/10** (`unans_fb_027–030`, `032–034`) failed closed after hitting Groq's free-tier HTTP 429 rate-limit cap (`llm_error`)—confirming fail-closed behavior under upstream outages rather than guessing. On the 20 answerable questions, **14/20** passed verification with **0/14** hallucinations (`0.00%`) and **12/20** exact-match accuracy (`60.00%`).  
> - On `qwen/qwen3.8-27b` (same Blind Test #2, `evals/results_blind_final_30_qwen27b/ablation_report.md`), `S4_FullAuditProof` reached **40.00%** accuracy, **0.00%** hallucination, **90.00%** Recall@5, and **100.00%** True Abstention (**9/10** clean LLM abstentions; **1/10**, `unans_fb_026`, failed closed on Groq's HTTP 429 `Request too large` payload limit, which also affected **8/20** answerables and drove `55.00%` false abstention).  
> - On `openai/gpt-oss-120b` (Blind Test #1 — 30 unseen Qs / 20 ans / 10 unans, `0` HTTP 429 errors, `evals/results_blind_30_groq_120b/ablation_report.md`), `S4_FullAuditProof` achieved **10/10 clean LLM abstentions** (`100.00%` True Abstention), **13/13 hallucination-free verified answers** (`0.00%` hallucination), **50.00%** exact accuracy, **70.00%** Recall@5, and **35.00%** false abstention.  
> - **Tradeoff Disclosure:** AuditProof prioritizes precision over coverage. The Two-Stage Verification Gate eliminates hallucinations on blind filings (`0.00%` across all three cloud models above), while false abstentions (`30–55%` on zero-shot blind splits vs. the `<5%` north-star target in [`docs/EVAL_PLAN.md`](docs/EVAL_PLAN.md)) reflect conservative entailment gating and API limits.

### Table B: Local-First 4-Stage Ablation Ladder (Consumer GPU)

**Hardware & Stack:** RTX 5060 (8 GB VRAM), `qwen3:8b` + `nomic-embed-text` + FlashRank (`ms-marco-MiniLM-L-12-v2`).  
**Dataset:** 12-question Dev Split (**8 answerable / 4 unanswerable**), [`evals/results/ablation_report.md`](evals/results/ablation_report.md).

| Stage | Configuration | Accuracy % | Hallucination % | Recall@5 % | True Abstention % | False Abstention % | p50 (ms) | p95 (ms) |
| :--- | :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| `S1_NaiveRAG` | Flat text chunks + vectors + direct LLM | 25.00% | 71.43% | 50.00% | 75.00% | 25.00% | 3,159 | 28,463 |
| `S2_TablesAndTree` | + 4-lane tables/units + TOC tree + hybrid rerank | 62.50% | 44.44% | 100.00% | 75.00% | 0.00% | 8,734 | 27,804 |
| `S3_MathSandbox` | + Footnote hops + AST Python math sandbox | 62.50% | 28.57% | 100.00% | 100.00% | 12.50% | 15,368 | 39,582 |
| `S4_FullAuditProof` | + Two-Stage Verification Gate + Hard Abstention | **87.50%** | **0.00%** | **100.00%** | **100.00%** | 12.50% | 31,280 | 59,366 |
| **Delta (`S4` vs `S1`)** | — | **+62.50 pp** | **-71.43 pp** | **+50.00 pp** | **+25.00 pp** | **-12.50 pp** | — | — |

**Failure Mode Breakdown (`S1` → `S4`):** `retrieval_miss` `2 → 0`, `math_error` `1 → 0`, `reasoning_error` `2 → 0`, `false_abstention` `2 → 1`, `table_parse` `0 → 0`.

### Table C: Local-First Held-Out 30 Benchmark (Consumer GPU)

**Hardware & Stack:** RTX 5060 (8 GB VRAM), `qwen3:8b` (`ctx=8192`) + `nomic-embed-text` + FlashRank (`ms-marco-MiniLM-L-12-v2`).  
**Dataset:** 30-question Held-Out Split (**20 answerable / 10 unanswerable**), [`evals/results_heldout_30/ablation_report.md`](evals/results_heldout_30/ablation_report.md).

| Stage | Questions (Ans / Unans) | Accuracy % | Hallucination % | Recall@5 % | True Abstention % | False Abstention % | p50 (ms) | p95 (ms) |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| `S4_FullAuditProof` | 30 (20 / 10) | **55.00%** | **0.00%** | **95.00%** | **100.00%** | **25.00%** | 12,694 | 27,268 |

**Failure Mode Breakdown (`S4_FullAuditProof`):** `table_parse` `0`, `retrieval_miss` `1`, `math_error` `2`, `reasoning_error` `1`, `false_abstention` `5`.

*North-star benchmark targets ([`docs/EVAL_PLAN.md`](docs/EVAL_PLAN.md)): Accuracy ≥ 90%, Hallucination < 2%, True Abstention ≥ 95%, False Abstention < 5%.*

---

## API Overview

Base URL (local dev): `http://localhost:8000/api/v1` — full schemas in [`docs/API_CONTRACT.md`](docs/API_CONTRACT.md).

| Method & Endpoint | Purpose | Key Output |
| :--- | :--- | :--- |
| `GET /api/v1/health` | Check backend readiness and discover live Ollama/provider models | `status`, `llm_provider`, `llm_model`, `documents_indexed`, `llm_reachable`, `available_models[]` |
| `GET\|POST\|PATCH\|DELETE /api/v1/workspaces` | Manage persisted workspaces (`/{workspace_id}` for update/delete) | `workspaces[]`, identity fields (`icon`, `color`), `document_count` |
| `GET /api/v1/workspaces/{workspace_id}/overview` | Deterministic, SQLite-grounded overview (optional `?doc_id=`; global alias: `GET /api/v1/overview`) | `mode`, `kpis[]`, `chart_series[]`, `table_insights`, `document_profile` |
| `POST /api/v1/documents/ingest` | Upload & ingest a PDF (`multipart/form-data`) via the 4-lane pipeline | `201 Created` with `doc_id`, metadata, and lane `stats` |
| `GET /api/v1/documents` | List indexed filings (filters: `company`, `fiscal_year`, `workspace_id`) | `documents[]` array |
| `PATCH\|DELETE /api/v1/documents/{doc_id}` | Update filing metadata/workspace assignment or permanently delete a filing | Updated `DocumentRecord` or `{ deleted: true, doc_id }` |
| `GET /api/v1/documents/{doc_id}/toc` | Fetch detected Table of Contents / section tree (global alias: `GET /api/v1/toc`) | `toc_nodes[]` with page ranges and chunk counts |
| `GET /api/v1/documents/{doc_id}/file` | Stream raw PDF binary (`application/pdf`) for the UI viewer | PDF file stream |
| `GET /api/v1/documents/{doc_id}/pages/{page}` | Fetch page dimensions and extracted block/table coordinates | `page_width`, `page_height`, `blocks[].bbox` |
| `POST /api/v1/query` | Execute an audited question with optional `workspace_id`, `model`, and bounded `conversation_history` | `verdict` (`VERIFIED` \| `ABSTAINED`), `citations[]`, `math_trace[]`, `verification`, `metrics` |
| `GET /api/v1/audit-logs` | List persisted compliance audit logs (filters: `workspace_id`, `verdict`, `limit`) | `audit_logs[]` array |
| `GET /api/v1/audit-logs/{run_id}?format=json\|markdown` | Export full compliance trace for a query run | Structured JSON or Markdown audit log |
| `GET\|POST\|PATCH\|DELETE /api/v1/threads` | Persist workspace-scoped chat threads (`/{thread_id}` for update/delete) | `threads[]` with messages, title, and `starred` state |

Every citation carries `source_type` (`text` | `table` | `ocr` | `chart_vlm`), `confidence` (`EXTRACTED` | `INFERRED` | `AMBIGUOUS`), `unit_scale`, `quote`, and PDF-point `bbox: [x0, y0, x1, y1]`.

---

## Quickstart

### Prerequisites
- **Python 3.12** and [`uv`](https://docs.astral.sh/uv/)
- **Node.js 20+** and `pnpm` (for the Next.js Auditor UI)
- Either **local [Ollama](https://ollama.com/)** (`qwen3:8b`, `nomic-embed-text`, optional `qwen2.5vl:7b`) **or** an OpenAI-compatible API key (e.g., Groq, OpenAI, vLLM, LM Studio)

### 1. Backend Setup

```bash
cd backend
uv sync
```

### 2. Configure Environment

Copy `.env.example` to `.env` at the repository root:

```bash
cp .env.example .env
```

**Option A — Local Ollama (default, zero API cost):**
```env
LLM_BASE_URL=http://localhost:11434/v1
LLM_API_KEY=ollama
LLM_MODEL=qwen3:8b
LLM_NUM_CTX=8192
EMBED_MODEL=nomic-embed-text
VISION_MODEL=qwen2.5vl:7b
LLM_TIMEOUT_SECONDS=120
```
> On 8 GB VRAM GPUs, start Ollama with `OLLAMA_CONTEXT_LENGTH=8192` so `/v1/chat/completions` retains the full 8K context window GPU-resident.

**Option B — Any OpenAI-Compatible API (e.g., Groq):**
```env
LLM_BASE_URL=https://api.groq.com/openai/v1
LLM_API_KEY=your_api_key_here
LLM_MODEL=openai/gpt-oss-20b
```

### 3. Run the Test Suites

```bash
# Backend unit, security, verifier & API E2E tests (pytest — 620 tests)
cd backend
uv run pytest

# Evaluation harness tests (pytest — 59 tests)
cd backend
uv run pytest ../evals/tests

# Auditor Web UI unit & integration tests (Vitest — 92 tests across 10 files)
cd web
pnpm test

# Optional Playwright browser E2E tests
cd web
pnpm test:e2e
```

### 4. Run the FinanceBench Ablation Harness

From the repository root:

```bash
# Instant dry-run (synthetic progression, no live LLM or PDFs needed)
python evals/run_ablation.py --dry-run

# Live evaluation against a benchmark JSON (requires downloaded PDFs & configured LLM)
python evals/run_ablation.py \
  --dataset evals/financebench_blind_final_30.json \
  --stages S1_NaiveRAG,S4_FullAuditProof \
  --output-dir evals/results_custom
```

### 5. Launch the Stack

#### Option A — One-Command Windows Launcher (Recommended on Windows)

From the repository root in PowerShell (after installing `backend/.venv` and `web/node_modules`):

```powershell
.\start-auditproof.ps1
```

Starts (or reuses already-running) local Ollama, FastAPI (`http://localhost:8000/api/v1`), and the Next.js UI (`http://localhost:3000`), writes logs under `data/logs/`, and stops only the child processes it launched on `Ctrl+C`. Optional flags: `-ApiPort`, `-WebPort`, `-SkipOllama`, `-Production`.

#### Option B — Manual Cross-Platform Launch

Start the FastAPI backend:

```bash
cd backend
uv run uvicorn auditproof.api:app --reload --port 8000
```

Interactive OpenAPI docs are available at `http://localhost:8000/docs`.

In a second terminal, start the Next.js Auditor Web UI:

```bash
cd web
pnpm install
pnpm dev
```

Open `http://localhost:3000` for the multi-workspace auditor UI (Quick Overview, continuous PDF Reader, split-screen Audit Chat with inline `[cit_N]` chips, `pdf.js` bounding-box highlights, collapsible Python math trace and verification gate panels, resizable Audit Log export, dark/light theme toggle, and `Ctrl+K` Command Palette).

---

## Repository Structure

```text
.
├── start-auditproof.ps1           # One-command Windows launcher (Ollama + API + Web UI)
├── backend/
│   ├── auditproof/
│   │   ├── api.py                 # FastAPI REST API (workspaces, overview, docs, query, logs, threads)
│   │   ├── config.py              # Pydantic settings (.env loader)
│   │   ├── llm_client.py          # OpenAI-compatible LLM & embeddings client
│   │   ├── ingest/                # 4-lane parser, unit normalizer, OCR/VLM, TOC builder
│   │   ├── retrieval/             # Query router, hybrid BM25/vector/TOC/RRF, FlashRank reranker
│   │   ├── engine/                # Query orchestrator & AST-restricted Python math sandbox
│   │   ├── verifier/              # Stage-1 deterministic checks & Stage-2 entailment gate
│   │   └── storage/               # SQLite + FTS5 persistence (db.py, financial_overview.py)
│   ├── tests/                     # pytest unit, security, verifier, overview & API E2E tests
│   └── pyproject.toml             # Python 3.12 dependencies & pytest config
├── evals/
│   ├── run_ablation.py            # 4-stage ablation CLI harness
│   ├── live_runner.py             # Live S1–S4 orchestrator adapter
│   ├── metrics.py                 # Accuracy, hallucination, abstention & Recall@5 metrics
│   ├── financebench_*.json        # Dev, held-out, and zero-leakage blind splits
│   ├── tests/                     # Evaluation loader & live runner pytest suite
│   └── results*/                  # Reproducible CSV/Markdown reports & per-question traces
├── web/                           # Next.js 15 + React 19 + TypeScript + pdf.js Auditor UI
│   ├── src/
│   │   ├── app/                   # App Router pages, tokens & backend-status route
│   │   ├── components/            # Auditor workspace components:
│   │   │   ├── quick-overview.tsx # Deterministic KPI cards, Recharts & table insights
│   │   │   ├── pdf-reader-view.tsx# Continuous pdf.js reader + TOC/Settings inspector
│   │   │   ├── evidence-pane.tsx  # pdf.js bounding-box citation highlight pane
│   │   │   ├── chat-view.tsx      # Split-screen chat, follow-ups, cancel/edit/regenerate
│   │   │   ├── audit-message.tsx  # Verdict pill, inline citations, math & gate panels
│   │   │   ├── mermaid-diagram.tsx# Interactive Mermaid renderer (zoom, SVG export)
│   │   │   ├── audit-log-view.tsx # Resizable Audit Log with JSON/Markdown export
│   │   │   ├── command-palette.tsx# Universal Ctrl+K search palette
│   │   │   ├── theme-toggle.tsx   # Obsidian Dark & Light theme toggle
│   │   │   ├── workspace-modals.tsx# Workspace create/edit/delete identity modals
│   │   │   └── workspace-shell.tsx# Main shell, state hydration & AbortController wiring
│   │   └── lib/                   # API client/types, workspace-theme.ts, bidi.ts (RTL)
│   ├── e2e/                       # Playwright end-to-end tests
│   └── package.json
├── docs/
│   ├── SPEC.md                    # System architecture & milestone specification
│   ├── API_CONTRACT.md            # Single source of truth for REST endpoints & schemas
│   └── EVAL_PLAN.md               # Benchmark protocol, ablation stages & metric definitions
├── .env.example                   # Sample OpenAI-compatible / Ollama configuration
└── LICENSE                        # MIT License
```

---

## Documentation

- [**System Specification**](docs/SPEC.md) — 4-lane ingestion, storage schema, retrieval pipeline, math sandbox, and two-stage verifier design.
- [**API Contract**](docs/API_CONTRACT.md) — Shared JSON schemas (`Citation`, `MathStep`, `VerificationCheck`), endpoints, and UI integration contract.
- [**Evaluation Plan**](docs/EVAL_PLAN.md) — FinanceBench methodology, 4-stage ablation definitions, formulas, and targets.

---

## License

Released under the [MIT License](LICENSE) © 2026 Omar59687.
