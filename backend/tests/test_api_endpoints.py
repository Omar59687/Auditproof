"""TDD tests for live FastAPI endpoints backed by AuditStore (API_CONTRACT.md)."""

from __future__ import annotations

from pathlib import Path

from fastapi.testclient import TestClient

from auditproof.api import _infer_provider, create_app
from auditproof.config import Settings
from auditproof.storage import AuditStore


def _seed_store(settings: Settings) -> AuditStore:
    settings.ensure_data_dirs()
    store = AuditStore(settings.db_path)
    store.upsert_document(
        doc={
            "doc_id": "aapl_2023_10k",
            "filename": "AAPL_FY2023_10K.pdf",
            "company": "Apple Inc.",
            "ticker": "AAPL",
            "fiscal_year": 2023,
            "doc_type": "10-K",
            "page_count": 80,
            "page_dims": {"31": [612.0, 792.0]},
            "ingested_at": "2026-12-25T12:00:00Z",
        },
        toc_nodes=[],
        chunks=[
            {
                "chunk_id": "aapl_2023_10k_p31_t1",
                "page": 31,
                "section": "Item 8 — Consolidated Statements of Operations",
                "source_type": "table",
                "confidence": "EXTRACTED",
                "bbox": [72.0, 210.5, 540.2, 248.0],
                "unit_scale": "millions",
                "content": "Total net sales | $ 383,285 | $ 394,328",
                "summary": "Consolidated Statements of Operations",
            }
        ],
        tables=[],
    )
    (settings.raw_pdfs_dir / "aapl_2023_10k.pdf").write_bytes(b"%PDF-1.4\n%fake\n")
    store.save_audit_log(
        run_id="run_20261225_001",
        question="What was Apple's YoY total net sales growth in FY2023?",
        filters={"company": "Apple Inc.", "fiscal_years": [2022, 2023]},
        verdict="VERIFIED",
        response={
            "run_id": "run_20261225_001",
            "verdict": "VERIFIED",
            "answer": "Apple's total net sales declined by 2.80% YoY in FY2023 [cit_1].",
            "citations": [],
            "math_trace": [],
            "verification": {"passed": True, "checks": []},
        },
        latency_ms=3420,
    )
    return store


def test_documents_pages_file_and_audit_logs_endpoints(tmp_path: Path) -> None:
    settings = Settings(_env_file=None, data_dir=tmp_path)
    _seed_store(settings)
    client = TestClient(create_app(settings))

    # /health reports live count
    health = client.get("/api/v1/health")
    assert health.status_code == 200
    assert health.json()["documents_indexed"] == 1

    # /documents lists seeded filing
    docs = client.get("/api/v1/documents")
    assert docs.status_code == 200
    payload = docs.json()
    assert len(payload["documents"]) == 1
    assert payload["documents"][0]["doc_id"] == "aapl_2023_10k"
    assert payload["documents"][0]["fiscal_year"] == 2023

    # /documents/{id}/pages/{page} returns bbox overlays
    page = client.get("/api/v1/documents/aapl_2023_10k/pages/31")
    assert page.status_code == 200
    assert page.json() == {
        "doc_id": "aapl_2023_10k",
        "page": 31,
        "page_width": 612.0,
        "page_height": 792.0,
        "blocks": [
            {
                "chunk_id": "aapl_2023_10k_p31_t1",
                "source_type": "table",
                "bbox": [72.0, 210.5, 540.2, 248.0],
            }
        ],
    }
    assert client.get("/api/v1/documents/missing_doc/pages/1").status_code == 404

    # /documents/{id}/file streams PDF bytes
    pdf = client.get("/api/v1/documents/aapl_2023_10k/file")
    assert pdf.status_code == 200
    assert pdf.headers["content-type"].startswith("application/pdf")
    assert pdf.content.startswith(b"%PDF-1.4")
    assert client.get("/api/v1/documents/missing_doc/file").status_code == 404

    # /audit-logs/{run_id} returns JSON and Markdown
    audit_json = client.get("/api/v1/audit-logs/run_20261225_001?format=json")
    assert audit_json.status_code == 200
    assert audit_json.json()["verdict"] == "VERIFIED"

    audit_md = client.get("/api/v1/audit-logs/run_20261225_001?format=markdown")
    assert audit_md.status_code == 200
    assert "text/markdown" in audit_md.headers["content-type"]
    assert "VERIFIED" in audit_md.text
    assert client.get("/api/v1/audit-logs/unknown_run").status_code == 404


def test_document_file_served_inline_for_viewer(tmp_path: Path) -> None:
    settings = Settings(_env_file=None, data_dir=tmp_path)
    _seed_store(settings)
    client = TestClient(create_app(settings))

    pdf = client.get("/api/v1/documents/aapl_2023_10k/file")
    assert pdf.status_code == 200
    disposition = pdf.headers.get("content-disposition", "")
    assert disposition.lower().startswith("inline;"), f"Expected inline disposition, got: {disposition!r}"
    assert "attachment" not in disposition.lower()


def test_infer_provider_and_cors_origins(tmp_path: Path) -> None:
    assert _infer_provider("https://api.groq.com/openai/v1") == "groq"
    assert _infer_provider("https://generativelanguage.googleapis.com/v1beta/openai/") == "gemini"
    assert _infer_provider("http://localhost:11434/v1") == "ollama"
    assert _infer_provider("http://localhost:1234/v1") == "lmstudio"
    assert _infer_provider("https://api.openai.com/v1") == "openai"
    assert _infer_provider("https://example.internal/v1") == "openai-compatible"

    settings = Settings(_env_file=None, data_dir=tmp_path)
    client = TestClient(create_app(settings))
    for origin in (
        "http://localhost:3000",
        "http://127.0.0.1:3000",
        "http://localhost:3001",
        "http://127.0.0.1:3001",
    ):
        resp = client.options(
            "/api/v1/health",
            headers={
                "Origin": origin,
                "Access-Control-Request-Method": "GET",
            },
        )
        assert resp.status_code == 200
        assert resp.headers.get("access-control-allow-origin") == origin
