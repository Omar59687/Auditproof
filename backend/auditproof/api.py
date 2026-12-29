"""FastAPI application entry point for AuditProof."""

from __future__ import annotations

import logging
import re
from typing import Any, Literal

from fastapi import FastAPI, File, Form, HTTPException, Query, UploadFile
from fastapi.concurrency import run_in_threadpool
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, PlainTextResponse
from pydantic import BaseModel

from auditproof.config import Settings, get_settings
from auditproof.engine.orchestrator import AuditOrchestrator, QueryRequest, QueryResponse
from auditproof.ingest.ocr_vision import make_rapidocr_fn, make_vision_vlm_fn
from auditproof.ingest.pdf_parser import ChartVlmFn, OcrFn, parse_pdf
from auditproof.llm_client import LLMClient
from auditproof.retrieval.hybrid import HybridRetriever, LocalVectorIndex
from auditproof.retrieval.reranker import make_flashrank_reranker
from auditproof.storage import AuditStore

logger = logging.getLogger(__name__)

_EMBED_BATCH_SIZE = 32
_EMBED_MAX_CHARS = 2500


class HealthResponse(BaseModel):
    status: str
    llm_provider: str
    llm_model: str
    documents_indexed: int


def _infer_provider(base_url: str) -> str:
    lower = base_url.lower()
    if "11434" in lower or "ollama" in lower:
        return "ollama"
    if "1234" in lower or "lmstudio" in lower:
        return "lmstudio"
    if "groq.com" in lower:
        return "groq"
    if "generativelanguage.googleapis.com" in lower:
        return "gemini"
    if "openai.com" in lower:
        return "openai"
    return "openai-compatible"


def _slugify_doc_id(filename: str, company: str | None, fiscal_year: int | None, doc_type: str) -> str:
    stem = re.sub(r"\.pdf$", "", filename, flags=re.IGNORECASE)
    stem = re.sub(r"[^a-zA-Z0-9]+", "_", stem).strip("_").lower()
    if stem:
        # Normalize AAPL_FY2023_10K -> aapl_2023_10k
        stem = re.sub(r"_fy(\d{4})_", r"_\1_", stem)
        return stem
    comp = re.sub(r"[^a-zA-Z0-9]+", "_", (company or "doc")).strip("_").lower()
    yr = str(fiscal_year or "unknown")
    dt = re.sub(r"[^a-zA-Z0-9]+", "", doc_type).lower()
    return f"{comp}_{yr}_{dt}"


def _infer_year_from_filename(filename: str) -> int:
    match = re.search(r"(?:19|20)\d{2}", filename)
    return int(match.group(0)) if match else 0


def create_app(
    settings: Settings | None = None,
    llm_client: Any | None = None,
    ocr_fn: OcrFn | None = None,
    chart_vlm_fn: ChartVlmFn | None = None,
    rerank_fn: Any | None = None,
) -> FastAPI:
    cfg = settings or get_settings()
    cfg.ensure_data_dirs()

    store = AuditStore(cfg.db_path)
    vector_index = LocalVectorIndex(cfg.db_path)
    client = llm_client or LLMClient(cfg)
    resolved_ocr_fn = (
        ocr_fn if ocr_fn is not None else (make_rapidocr_fn() if cfg.enable_ocr else None)
    )
    resolved_chart_vlm_fn = (
        chart_vlm_fn
        if chart_vlm_fn is not None
        else (make_vision_vlm_fn(cfg) if cfg.enable_vision else None)
    )

    def _safe_embed(texts: list[str]) -> list[list[float]] | None:
        vectors: list[list[float]] = []
        for start in range(0, len(texts), _EMBED_BATCH_SIZE):
            batch = [t[:_EMBED_MAX_CHARS] for t in texts[start : start + _EMBED_BATCH_SIZE]]
            try:
                batch_vectors = client.embed(batch)
            except Exception as exc:
                logger.warning(
                    "Embedding batch starting at index %d (size=%d) failed: %s",
                    start,
                    len(batch),
                    exc,
                )
                return None
            if not batch_vectors or len(batch_vectors) != len(batch):
                logger.warning(
                    "Embedding batch starting at index %d returned %d vectors for %d texts.",
                    start,
                    len(batch_vectors) if batch_vectors is not None else 0,
                    len(batch),
                )
                return None
            vectors.extend(batch_vectors)
        return vectors

    def _embed_one(text: str) -> list[float]:
        vecs = client.embed([text[:_EMBED_MAX_CHARS]])
        return vecs[0] if vecs else []

    active_rerank_fn = (
        rerank_fn
        if rerank_fn is not None
        else (
            make_flashrank_reranker(
                cache_dir=cfg.models_dir / "flashrank",
                model_name=cfg.reranker_model,
            )
            if cfg.enable_reranker
            else None
        )
    )

    retriever = HybridRetriever(
        store=store,
        vector_index=vector_index,
        embed_fn=_embed_one,
        rerank_fn=active_rerank_fn,
    )

    def _retrieve_chunks(
        query: str,
        *,
        company: str | None = None,
        fiscal_years: list[int] | None = None,
        doc_ids: list[str] | None = None,
        limit: int = 8,
    ) -> list[dict[str, Any]]:
        try:
            result = retriever.retrieve(
                query,
                company=company,
                fiscal_years=fiscal_years,
                doc_ids=doc_ids,
                top_k=limit,
            )
            return list(result["chunks"])
        except Exception:
            # Graceful fallback to lexical BM25 + TOC when embedding service is unreachable
            fallback = HybridRetriever(store=store, rerank_fn=active_rerank_fn)
            return list(
                fallback.retrieve(
                    query,
                    company=company,
                    fiscal_years=fiscal_years,
                    doc_ids=doc_ids,
                    top_k=limit,
                )["chunks"]
            )

    orchestrator = AuditOrchestrator(
        store=store,
        llm_client=client,
        retriever_fn=_retrieve_chunks,
    )

    app = FastAPI(title="AuditProof API", version="0.1.0")

    app.add_middleware(
        CORSMiddleware,
        allow_origins=[
            "http://localhost:3000",
            "http://127.0.0.1:3000",
            "http://localhost:3001",
            "http://127.0.0.1:3001",
        ],
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    @app.get("/api/v1/health", response_model=HealthResponse)
    def health() -> HealthResponse:
        return HealthResponse(
            status="ok",
            llm_provider=_infer_provider(cfg.llm_base_url),
            llm_model=cfg.llm_model,
            documents_indexed=store.count_documents(),
        )

    @app.post("/api/v1/documents/ingest", status_code=201)
    async def ingest_document(
        file: UploadFile = File(...),
        company: str | None = Form(default=None),
        fiscal_year: int | None = Form(default=None),
        doc_type: Literal["10-K", "10-Q", "audit_report", "other"] = Form(default="10-K"),
    ) -> dict[str, Any]:
        filename = file.filename or "upload.pdf"
        raw_bytes = await file.read()
        if not filename.lower().endswith(".pdf") or not raw_bytes.startswith(b"%PDF"):
            raise HTTPException(status_code=400, detail="Only valid PDF files are accepted.")

        resolved_year = fiscal_year if fiscal_year is not None else _infer_year_from_filename(filename)
        resolved_company = (company or "").strip() or re.split(r"[_\-\s.]", filename)[0]
        doc_id = _slugify_doc_id(filename, resolved_company, resolved_year, doc_type)

        raw_root = cfg.raw_pdfs_dir.resolve()
        pdf_path = (raw_root / f"{doc_id}.pdf").resolve()
        if not pdf_path.is_relative_to(raw_root):
            raise HTTPException(status_code=400, detail="Invalid document filename.")
        def _ingest_sync() -> dict[str, Any]:
            pdf_path.write_bytes(raw_bytes)

            parsed = parse_pdf(
                pdf_path,
                doc_id=doc_id,
                company=resolved_company,
                fiscal_year=resolved_year,
                doc_type=doc_type,
                cache_dir=cfg.parsed_dir,
                ocr_fn=resolved_ocr_fn,
                chart_vlm_fn=resolved_chart_vlm_fn,
            )

            # Read real page dimensions for UI bbox overlay scaling
            page_dims: dict[str, list[float]] = {}
            try:
                import pymupdf

                with pymupdf.open(pdf_path) as pdf_doc:
                    for idx, p in enumerate(pdf_doc, start=1):
                        page_dims[str(idx)] = [float(p.rect.width), float(p.rect.height)]
            except Exception:
                pass

            store.upsert_document(
                doc={
                    "doc_id": parsed.doc_id,
                    "filename": filename,
                    "company": parsed.company,
                    "fiscal_year": parsed.fiscal_year,
                    "doc_type": parsed.doc_type,
                    "page_count": parsed.page_count,
                    "page_dims": page_dims,
                },
                toc_nodes=[n.model_dump() for n in parsed.toc_nodes],
                chunks=[c.model_dump() for c in parsed.chunks],
                tables=[t.model_dump() for t in parsed.tables],
            )

            # Best-effort local embeddings (nomic-embed-text); BM25 + TOC still work if offline
            if parsed.chunks:
                texts = [c.content for c in parsed.chunks]
                vectors = _safe_embed(texts)
                if vectors and len(vectors) == len(parsed.chunks):
                    vector_index.delete_document(parsed.doc_id)
                    vector_index.upsert_embeddings(
                        parsed.doc_id,
                        [(c.chunk_id, v) for c, v in zip(parsed.chunks, vectors)],
                    )

            return {
                "doc_id": parsed.doc_id,
                "filename": filename,
                "company": parsed.company,
                "fiscal_year": parsed.fiscal_year,
                "doc_type": parsed.doc_type,
                "page_count": parsed.page_count,
                "stats": parsed.stats.model_dump(),
            }

        return await run_in_threadpool(_ingest_sync)

    @app.get("/api/v1/documents")
    def list_documents(
        company: str | None = None,
        fiscal_year: list[int] | None = Query(default=None),
    ) -> dict[str, Any]:
        return {"documents": store.list_documents(company=company, fiscal_years=fiscal_year)}

    @app.get("/api/v1/documents/{doc_id}/file")
    def get_document_file(doc_id: str) -> FileResponse:
        doc = store.get_document(doc_id)
        if doc is None:
            raise HTTPException(status_code=404, detail=f"Document '{doc_id}' not found.")

        raw_root = cfg.raw_pdfs_dir.resolve()
        pdf_path = (raw_root / f"{doc_id}.pdf").resolve()
        if not pdf_path.is_relative_to(raw_root) or not pdf_path.is_file():
            raise HTTPException(status_code=404, detail=f"PDF file for '{doc_id}' not found.")

        return FileResponse(
            path=pdf_path,
            media_type="application/pdf",
            filename=doc["filename"],
            content_disposition_type="inline",
        )

    @app.get("/api/v1/documents/{doc_id}/pages/{page}")
    def get_page_blocks(doc_id: str, page: int) -> dict[str, Any]:
        blocks = store.get_page_blocks(doc_id, page)
        if blocks is None:
            raise HTTPException(
                status_code=404,
                detail=f"Page {page} for document '{doc_id}' not found.",
            )
        return blocks

    @app.post("/api/v1/query", response_model=QueryResponse)
    def query_documents(request: QueryRequest) -> QueryResponse:
        return orchestrator.run(request)

    @app.get("/api/v1/audit-logs/{run_id}")
    def get_audit_log(
        run_id: str,
        format: Literal["json", "markdown"] = Query(default="json"),
    ) -> Any:
        log = store.get_audit_log(run_id)
        if log is None:
            raise HTTPException(status_code=404, detail=f"Audit log '{run_id}' not found.")
        if format == "markdown":
            return PlainTextResponse(
                content=store.format_audit_log_markdown(log),
                media_type="text/markdown; charset=utf-8",
            )
        return log

    return app


app = create_app()
