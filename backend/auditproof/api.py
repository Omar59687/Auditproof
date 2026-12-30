"""FastAPI application entry point for AuditProof."""

from __future__ import annotations

from functools import partial
import logging
import os
import re
from threading import Lock
from typing import Any, Literal
from uuid import uuid4

from anyio import move_on_after, to_thread
from fastapi import FastAPI, File, Form, HTTPException, Query, UploadFile
from fastapi.concurrency import run_in_threadpool
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, PlainTextResponse
from pydantic import BaseModel, Field

from auditproof.config import Settings, get_settings
from auditproof.engine.orchestrator import AuditOrchestrator, QueryRequest, QueryResponse
from auditproof.ingest.ocr_vision import make_rapidocr_fn, make_vision_vlm_fn
from auditproof.ingest.pdf_parser import ChartVlmFn, OcrFn, parse_pdf
from auditproof.llm_client import LLMClient
from auditproof.retrieval.hybrid import HybridRetriever, LocalVectorIndex
from auditproof.retrieval.reranker import make_flashrank_reranker
from auditproof.storage import AuditStore
from auditproof.storage.financial_overview import build_workspace_overview

logger = logging.getLogger(__name__)

_EMBED_BATCH_SIZE = 32
_EMBED_MAX_CHARS = 2500
_HEALTH_PROBE_SECONDS = 1.5

DocumentType = Literal["10-K", "10-Q", "audit_report", "other"]


class HealthResponse(BaseModel):
    status: str
    llm_provider: str
    llm_model: str
    documents_indexed: int
    llm_reachable: bool
    available_models: list[str]


class WorkspaceCreate(BaseModel):
    name: str = Field(min_length=1)
    ticker: str = ""
    description: str = ""
    icon: str | None = "building"
    color: str | None = "obsidian"


class WorkspacePatch(BaseModel):
    name: str | None = Field(default=None, min_length=1)
    ticker: str | None = None
    description: str | None = None
    icon: str | None = None
    color: str | None = None


class DocumentRecord(BaseModel):
    doc_id: str
    filename: str
    display_name: str
    workspace_id: str | None
    company: str | None
    fiscal_year: int | None
    doc_type: str
    page_count: int
    ingested_at: str


class DocumentsResponse(BaseModel):
    documents: list[DocumentRecord]


class DocumentPatch(BaseModel):
    display_name: str | None = None
    company: str | None = None
    fiscal_year: int | None = None
    doc_type: DocumentType | None = None
    workspace_id: str | None = None


class ThreadCreate(BaseModel):
    thread_id: str = Field(min_length=1)
    workspace_id: str = Field(min_length=1)
    title: str
    scope_label: str = ""
    company: str = ""
    starred: bool = False
    updated_at: str | None = None
    messages: list[dict[str, Any]] = Field(default_factory=list)


class ThreadPatch(BaseModel):
    title: str | None = None
    starred: bool | None = None
    updated_at: str | None = None
    messages: list[dict[str, Any]] | None = None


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


_SEC_ACCESSION_RE = re.compile(r"^\d{10}-(\d{2})-\d{6}\b")
_FILENAME_YEAR_RE = re.compile(
    r"(?<!\d)(199\d|20[0-3]\d)(?:(?:0[1-9]|1[0-2])(?:0[1-9]|[12]\d|3[01]))?(?!\d)"
)


def _infer_year_from_filename(filename: str) -> int:
    stem = re.sub(r"\.[^./\\]+$", "", filename.rsplit("/", 1)[-1].rsplit("\\", 1)[-1])
    accession = _SEC_ACCESSION_RE.match(stem)
    if accession:
        yy = int(accession.group(1))
        return 1900 + yy if yy >= 90 else 2000 + yy
    match = _FILENAME_YEAR_RE.search(stem)
    return int(match.group(1)) if match else 0


_COVER_10K_RE = re.compile(r"\bFORM\s+10-K(?:/A)?\b", re.IGNORECASE)
_COVER_10Q_RE = re.compile(r"\bFORM\s+10-Q(?:/A)?\b", re.IGNORECASE)
_EXACT_NAME_ANCHOR_RE = re.compile(
    r"\(?\s*Exact\s+name\s+of\s+registrant\s+as\s+specified\s+in\s+(?:its|his|her)\s+charter\s*\)?",
    re.IGNORECASE,
)
_COVER_BOILERPLATE_RE = re.compile(
    r"\b(?:securities\s+and\s+exchange|commission|file\s+number|fiscal\s+year|"
    r"quarterly\s+period|annual\s+report|quarterly\s+report|transition\s+report|"
    r"pursuant\s+to|section\s+13|form\s+10-|state\s+or\s+other|jurisdiction|"
    r"indicate\s+by\s+check|address\s+of\s+principal|telephone|former\s+name)\b",
    re.IGNORECASE,
)
_COVER_COMPANY_SUFFIX_RE = re.compile(
    r"\b(?:Inc\.?|Incorporated|Corp\.?|Corporation|Ltd\.?|Limited|PLC|LLC|L\.P\.|LP|"
    r"N\.V\.|S\.A\.|Holdings?|Company|Co\.?)\b",
    re.IGNORECASE,
)


def _extract_page1_cover_text(raw_bytes: bytes) -> str:
    try:
        import pymupdf

        with pymupdf.open(stream=raw_bytes, filetype="pdf") as pdf_doc:
            if len(pdf_doc) < 1:
                return ""
            return str(pdf_doc[0].get_text("text") or "")
    except Exception:
        return ""


def _infer_cover_metadata(raw_bytes: bytes) -> tuple[str | None, DocumentType | None]:
    """Infer registrant company name and 10-K/10-Q doc_type from page-1 cover text."""
    cover_text = _extract_page1_cover_text(raw_bytes)
    if not cover_text.strip():
        return None, None

    head = cover_text[:1500]
    inferred_doc_type: DocumentType | None = None
    if _COVER_10K_RE.search(head):
        inferred_doc_type = "10-K"
    elif _COVER_10Q_RE.search(head):
        inferred_doc_type = "10-Q"

    inferred_company: str | None = None
    anchor_match = _EXACT_NAME_ANCHOR_RE.search(cover_text)
    if anchor_match is not None:
        preceding_lines = [
            re.sub(r"\s+", " ", line).strip()
            for line in cover_text[: anchor_match.start()].splitlines()
        ]
        cleaned_lines = [
            line
            for line in preceding_lines
            if line and re.search(r"[A-Za-z]", line) and not re.fullmatch(r"[\W_]+", line)
        ]
        if cleaned_lines:
            candidate = cleaned_lines[-1]
            if (
                2 <= len(candidate) <= 100
                and not _COVER_BOILERPLATE_RE.search(candidate)
            ):
                if (
                    len(cleaned_lines) >= 2
                    and len(candidate.split()) <= 2
                    and len(cleaned_lines[-2]) <= 60
                    and not _COVER_BOILERPLATE_RE.search(cleaned_lines[-2])
                    and _COVER_COMPANY_SUFFIX_RE.search(candidate)
                    and not _COVER_COMPANY_SUFFIX_RE.search(cleaned_lines[-2])
                ):
                    candidate = f"{cleaned_lines[-2]} {candidate}"
                inferred_company = candidate

    if inferred_company is None:
        for raw_line in head.splitlines():
            candidate = re.sub(r"\s+", " ", raw_line).strip()
            if (
                3 <= len(candidate) <= 80
                and candidate[0].isalpha()
                and _COVER_COMPANY_SUFFIX_RE.search(candidate)
                and not _COVER_BOILERPLATE_RE.search(candidate)
            ):
                inferred_company = candidate
                break

    return inferred_company, inferred_doc_type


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
    client = llm_client if llm_client is not None else LLMClient(cfg)
    # Ingest and delete write the same canonical disk paths and vector entries.
    document_artifact_lock = Lock()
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
        allow_origin_regex=r"^https?://(localhost|127\.0\.0\.1)(:\d+)?$",
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    @app.get("/api/v1/health", response_model=HealthResponse)
    async def health() -> HealthResponse:
        documents_indexed = await run_in_threadpool(store.count_documents)
        list_models = getattr(client, "list_models", None)
        models = None
        if callable(list_models):
            if llm_client is None:
                list_models = partial(list_models, timeout=_HEALTH_PROBE_SECONDS)
            try:
                with move_on_after(_HEALTH_PROBE_SECONDS):
                    models = await to_thread.run_sync(list_models, abandon_on_cancel=True)
            except Exception as exc:
                logger.debug("LLM health probe failed (%s).", type(exc).__name__)
        reachable = isinstance(models, list) and all(isinstance(model, str) for model in models)
        return HealthResponse(
            status="ok",
            llm_provider=_infer_provider(cfg.llm_base_url),
            llm_model=cfg.llm_model,
            documents_indexed=documents_indexed,
            llm_reachable=reachable,
            available_models=models if reachable else [],
        )

    @app.get("/api/v1/workspaces")
    def list_workspaces() -> dict[str, Any]:
        return {"workspaces": store.list_workspaces()}

    @app.post("/api/v1/workspaces", status_code=201)
    def create_workspace(body: WorkspaceCreate) -> dict[str, Any]:
        try:
            return store.create_workspace(**body.model_dump())
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc

    @app.patch("/api/v1/workspaces/{workspace_id}")
    def patch_workspace(workspace_id: str, body: WorkspacePatch) -> dict[str, Any]:
        try:
            workspace = store.update_workspace(workspace_id, **body.model_dump())
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        if workspace is None:
            raise HTTPException(status_code=404, detail=f"Workspace '{workspace_id}' not found.")
        return workspace

    @app.delete("/api/v1/workspaces/{workspace_id}")
    def delete_workspace(workspace_id: str) -> dict[str, Any]:
        if not store.delete_workspace(workspace_id):
            raise HTTPException(status_code=404, detail=f"Workspace '{workspace_id}' not found.")
        return {"deleted": True, "workspace_id": workspace_id}

    @app.get("/api/v1/workspaces/{workspace_id}/overview")
    def get_workspace_overview(
        workspace_id: str,
        doc_id: str | None = Query(default=None),
    ) -> dict[str, Any]:
        try:
            return build_workspace_overview(store, workspace_id=workspace_id, doc_id=doc_id)
        except LookupError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    @app.get("/api/v1/overview")
    def get_global_overview(
        doc_id: str | None = Query(default=None),
    ) -> dict[str, Any]:
        try:
            return build_workspace_overview(store, workspace_id=None, doc_id=doc_id)
        except LookupError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    @app.post("/api/v1/documents/ingest", status_code=201)
    async def ingest_document(
        file: UploadFile = File(...),
        company: str | None = Form(default=None),
        fiscal_year: int | None = Form(default=None),
        doc_type: DocumentType | None = Form(default=None),
        workspace_id: str | None = Form(default=None),
        display_name: str | None = Form(default=None),
    ) -> dict[str, Any]:
        filename = file.filename or "upload.pdf"
        raw_bytes = await file.read()
        if not filename.lower().endswith(".pdf") or not raw_bytes.startswith(b"%PDF"):
            raise HTTPException(status_code=400, detail="Only valid PDF files are accepted.")

        if workspace_id is not None and workspace_id.strip():
            if store.get_workspace(workspace_id) is None:
                raise HTTPException(status_code=404, detail=f"Workspace '{workspace_id}' not found.")

        raw_company = (company or "").strip()
        filename_stem = re.sub(r"\.pdf$", "", filename, flags=re.IGNORECASE).strip()
        should_infer_company = not raw_company or raw_company.lower() == filename_stem.lower()
        should_infer_doc_type = doc_type is None

        inferred_company: str | None = None
        inferred_doc_type: DocumentType | None = None
        if should_infer_company or should_infer_doc_type:
            inferred_company, inferred_doc_type = await run_in_threadpool(
                _infer_cover_metadata, raw_bytes
            )

        resolved_year = fiscal_year if fiscal_year is not None else _infer_year_from_filename(filename)
        resolved_company = (
            inferred_company
            if (should_infer_company and inferred_company)
            else (raw_company or re.split(r"[_\-\s.]", filename)[0])
        )
        resolved_doc_type: DocumentType = (
            doc_type
            if doc_type is not None
            else (inferred_doc_type or "10-K")
        )
        base_doc_id = _slugify_doc_id(filename, resolved_company, resolved_year, resolved_doc_type)
        raw_root = cfg.raw_pdfs_dir.resolve()

        def _persist_document() -> dict[str, Any]:
            doc_id = base_doc_id
            existing = store.get_document(doc_id)
            if (
                existing is not None
                and workspace_id
                and existing.get("workspace_id")
                and existing.get("workspace_id") != workspace_id
            ):
                ws_slug = re.sub(r"[^a-zA-Z0-9]+", "_", workspace_id).strip("_").lower() or "ws"
                doc_id = f"{base_doc_id}_{ws_slug}"

            pdf_path = (raw_root / f"{doc_id}.pdf").resolve()
            if not pdf_path.is_relative_to(raw_root):
                raise HTTPException(status_code=400, detail="Invalid document filename.")

            tmp_pdf_path = (raw_root / f".{doc_id}_{uuid4().hex[:8]}.tmp.pdf").resolve()
            if not tmp_pdf_path.is_relative_to(raw_root):
                raise HTTPException(status_code=400, detail="Invalid document filename.")

            try:
                tmp_pdf_path.write_bytes(raw_bytes)

                parsed = parse_pdf(
                    tmp_pdf_path,
                    doc_id=doc_id,
                    company=resolved_company,
                    fiscal_year=resolved_year,
                    doc_type=resolved_doc_type,
                    cache_dir=cfg.parsed_dir,
                    ocr_fn=resolved_ocr_fn,
                    chart_vlm_fn=resolved_chart_vlm_fn,
                )

                # Read real page dimensions for UI bbox overlay scaling
                page_dims: dict[str, list[float]] = {}
                try:
                    import pymupdf

                    with pymupdf.open(tmp_pdf_path) as pdf_doc:
                        for idx, p in enumerate(pdf_doc, start=1):
                            page_dims[str(idx)] = [float(p.rect.width), float(p.rect.height)]
                except Exception:
                    pass

                os.replace(tmp_pdf_path, pdf_path)
            finally:
                tmp_pdf_path.unlink(missing_ok=True)

            metadata = {
                key: value
                for key, value in {"workspace_id": workspace_id, "display_name": display_name}.items()
                if value is not None
            }
            store.upsert_document(
                doc={
                    "doc_id": parsed.doc_id,
                    "filename": filename,
                    "company": parsed.company,
                    "fiscal_year": parsed.fiscal_year,
                    "doc_type": parsed.doc_type,
                    "page_count": parsed.page_count,
                    "page_dims": page_dims,
                    **metadata,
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

            document = store.get_document(parsed.doc_id)
            return {
                "doc_id": parsed.doc_id,
                "filename": filename,
                "workspace_id": document["workspace_id"],
                "display_name": document["display_name"],
                "company": parsed.company,
                "fiscal_year": parsed.fiscal_year,
                "doc_type": parsed.doc_type,
                "page_count": parsed.page_count,
                "stats": parsed.stats.model_dump(),
            }

        def _ingest_sync() -> dict[str, Any]:
            with document_artifact_lock:
                return _persist_document()

        return await run_in_threadpool(_ingest_sync)

    @app.get("/api/v1/documents", response_model=DocumentsResponse)
    def list_documents(
        company: str | None = None,
        fiscal_year: list[int] | None = Query(default=None),
        workspace_id: str | None = None,
    ) -> dict[str, Any]:
        return {"documents": store.list_documents(
            company=company, fiscal_years=fiscal_year, workspace_id=workspace_id,
        )}

    @app.patch("/api/v1/documents/{doc_id}", response_model=DocumentRecord)
    def patch_document(doc_id: str, body: DocumentPatch) -> dict[str, Any]:
        updates = body.model_dump(exclude_unset=True)
        target_ws = updates.get("workspace_id")
        if target_ws is not None and store.get_workspace(target_ws) is None:
            raise HTTPException(status_code=404, detail=f"Workspace '{target_ws}' not found.")
        document = store.update_document(doc_id, **updates)
        if document is None:
            raise HTTPException(status_code=404, detail=f"Document '{doc_id}' not found.")
        return document

    @app.delete("/api/v1/documents/{doc_id}")
    def delete_document(doc_id: str) -> dict[str, Any]:
        with document_artifact_lock:
            if store.get_document(doc_id) is None:
                raise HTTPException(status_code=404, detail=f"Document '{doc_id}' not found.")
            if any(character in doc_id for character in ("/", "\\", ":", "\0")):
                raise HTTPException(status_code=400, detail="Invalid document ID.")

            paths = []
            for directory, suffix in ((cfg.raw_pdfs_dir, ".pdf"), (cfg.parsed_dir, ".json")):
                root = directory.resolve()
                path = root / f"{doc_id}{suffix}"
                if not path.resolve().is_relative_to(root):
                    raise HTTPException(status_code=400, detail="Invalid document file path.")
                paths.append(path)

            # Commit SQLite deletion first so searchable citations never outlive their source PDF.
            if not store.delete_document(doc_id):
                raise HTTPException(status_code=404, detail=f"Document '{doc_id}' not found.")
            vector_index.delete_document(doc_id)
            for path in paths:
                path.unlink(missing_ok=True)
        return {"deleted": True, "doc_id": doc_id}

    @app.get("/api/v1/documents/{doc_id}/toc")
    def get_document_toc(doc_id: str) -> dict[str, Any]:
        if store.get_document(doc_id) is None:
            raise HTTPException(status_code=404, detail=f"Document '{doc_id}' not found.")
        return {"toc_nodes": store.list_toc_nodes(doc_id=doc_id)}

    @app.get("/api/v1/toc")
    def list_toc(workspace_id: str | None = None) -> dict[str, Any]:
        return {"toc_nodes": store.list_toc_nodes(workspace_id=workspace_id)}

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

    @app.get("/api/v1/audit-logs")
    def list_audit_logs(
        workspace_id: str | None = None,
        verdict: Literal["VERIFIED", "ABSTAINED"] | None = None,
        limit: int = Query(default=100, ge=0),
    ) -> dict[str, Any]:
        return {"audit_logs": store.list_audit_logs(
            workspace_id=workspace_id, verdict=verdict, limit=limit,
        )}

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

    @app.get("/api/v1/threads")
    def list_threads(workspace_id: str | None = None) -> dict[str, Any]:
        return {"threads": store.list_threads(workspace_id=workspace_id)}

    @app.post("/api/v1/threads", status_code=201)
    def upsert_thread(body: ThreadCreate) -> dict[str, Any]:
        if store.get_workspace(body.workspace_id) is None:
            raise HTTPException(
                status_code=404, detail=f"Workspace '{body.workspace_id}' not found."
            )
        return store.upsert_thread(body.model_dump())

    @app.patch("/api/v1/threads/{thread_id}")
    def patch_thread(thread_id: str, body: ThreadPatch) -> dict[str, Any]:
        thread = store.update_thread(thread_id, body.model_dump(exclude_unset=True))
        if thread is None:
            raise HTTPException(status_code=404, detail=f"Thread '{thread_id}' not found.")
        return thread

    @app.delete("/api/v1/threads/{thread_id}")
    def delete_thread(thread_id: str) -> dict[str, Any]:
        if not store.delete_thread(thread_id):
            raise HTTPException(status_code=404, detail=f"Thread '{thread_id}' not found.")
        return {"deleted": True, "thread_id": thread_id}

    return app


app = create_app()
