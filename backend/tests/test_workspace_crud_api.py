"""Regression tests for workspace-scoped API and persistence."""

import json
import sqlite3
from contextlib import closing
from time import monotonic, sleep

import pymupdf
import pytest
from fastapi.testclient import TestClient

from auditproof.api import create_app
from auditproof.config import Settings
from auditproof.retrieval.hybrid import LocalVectorIndex
from auditproof.storage import AuditStore


API = "/api/v1"
EVIDENCE = "Supply chain disruptions can affect deliveries."


class StubLLM:
    def __init__(self):
        self.calls = []
        self.embedded = []

    def embed(self, texts):
        self.embedded.extend(texts)
        return [[1.0, 0.0] for _ in texts]

    def complete(self, prompt, *, system_prompt=None, temperature=0.0, model=None):
        self.calls.append((model, prompt))
        if "DRAFT ANSWER:" in prompt:
            return '{"supported": true, "reason": "Cited disclosure supports the claim."}'
        return json.dumps({
            "answer": EVIDENCE.removesuffix(".") + " [cit_1].",
            "citations": [{"chunk_id": "filing_1", "quote": EVIDENCE}],
            "math_calls": [],
        })


class LegacyLLM(StubLLM):
    def complete(self, prompt, *, system_prompt=None, temperature=0.0):
        return super().complete(prompt, system_prompt=system_prompt, temperature=temperature)


@pytest.fixture
def settings(tmp_path):
    return Settings(
        _env_file=None,
        data_dir=tmp_path,
        enable_ocr=False,
        enable_vision=False,
        enable_reranker=False,
    )


@pytest.fixture
def api(settings):
    return TestClient(create_app(settings, llm_client=StubLLM()))


def create_workspace(api, name="Apple Inc."):
    response = api.post(f"{API}/workspaces", json={"name": name})
    assert response.status_code == 201, response.text
    return response.json()


def seed_document(store, doc_id="filing", workspace_id=None, content=EVIDENCE):
    store.upsert_document(
        {
            "doc_id": doc_id,
            "filename": f"{doc_id}.pdf",
            "company": "Apple Inc.",
            "fiscal_year": 2023,
            "page_count": 3,
            "workspace_id": workspace_id,
        },
        [{"node_id": "risks", "title": "Risk Factors", "start_page": 1, "end_page": 2}],
        [
            {
                "chunk_id": f"{doc_id}_{page}",
                "page": page,
                "source_type": "text",
                "confidence": "EXTRACTED",
                "bbox": [10, 10, 100, 30],
                "content": content if page == 1 else "Additional disclosure.",
            }
            for page in (1, 2, 3)
        ],
        [{"table_id": f"{doc_id}_table", "page": 1}],
    )


def thread_payload(workspace_id, thread_id="t1"):
    return {
        "thread_id": thread_id,
        "workspace_id": workspace_id,
        "title": "Audit question",
        "scope_label": "FY2023",
        "company": "Apple Inc.",
        "starred": False,
        "updated_at": "2026-12-25T12:00:00Z",
        "messages": [{"role": "user", "content": "Explain risk."}],
    }


def test_legacy_database_migrates_idempotently(tmp_path):
    db_path = tmp_path / "legacy.db"
    with closing(sqlite3.connect(db_path)) as conn, conn:
        conn.execute("""
            CREATE TABLE documents (
                doc_id TEXT PRIMARY KEY, filename TEXT NOT NULL, company TEXT, ticker TEXT,
                fiscal_year INTEGER, doc_type TEXT NOT NULL DEFAULT '10-K',
                page_count INTEGER NOT NULL DEFAULT 0, page_dims_json TEXT NOT NULL DEFAULT '{}',
                ingested_at TEXT NOT NULL
            )
        """)
        conn.execute("""
            INSERT INTO documents (doc_id, filename, ingested_at)
            VALUES ('old', 'original.pdf', '2026-12-25T12:00:00Z')
        """)

    store = AuditStore(db_path)
    store = AuditStore(db_path)
    assert store.list_workspaces() == []
    assert store.list_threads() == []
    assert store.get_document("old")["display_name"] == "original.pdf"
    assert store.get_document("old")["workspace_id"] is None
    with closing(sqlite3.connect(db_path)) as conn:
        assert conn.execute("PRAGMA journal_mode").fetchone() == ("wal",)
        names = [row[1] for row in conn.execute("PRAGMA table_info(documents)")]
        assert names.count("workspace_id") == names.count("display_name") == 1


def test_workspace_crud_unassigns_documents_and_deletes_threads(api, settings):
    assert api.get(f"{API}/workspaces").json() == {"workspaces": []}
    workspace = create_workspace(api)
    other_id = create_workspace(api, "Other")["workspace_id"]
    workspace_id = workspace["workspace_id"]
    store = AuditStore(settings.db_path)
    seed_document(store, workspace_id=workspace_id)
    assert api.post(f"{API}/threads", json=thread_payload(workspace_id)).status_code == 201
    other = thread_payload(other_id, "t2")
    assert api.post(f"{API}/threads", json=other).status_code == 201

    assert workspace == {
        "workspace_id": workspace_id,
        "name": "Apple Inc.",
        "ticker": "",
        "description": "",
        "icon": "building",
        "color": "obsidian",
        "created_at": workspace["created_at"],
        "document_count": 0,
    }
    listed = api.get(f"{API}/workspaces").json()["workspaces"]
    assert {item["workspace_id"]: item["document_count"] for item in listed} == {
        workspace_id: 1, other_id: 0,
    }
    path = f"{API}/workspaces/{workspace_id}"
    patch = {"name": "Apple", "ticker": "AAPL", "description": "Annual filings", "icon": "apple", "color": "cobalt"}
    updated = api.patch(path, json=patch)
    assert updated.status_code == 200
    assert updated.json() == {**workspace, **patch, "document_count": 1}
    assert api.delete(path).json() == {"deleted": True, "workspace_id": workspace_id}
    assert api.patch(path, json=patch).status_code == 404
    assert api.delete(path).status_code == 404
    assert store.get_document("filing")["workspace_id"] is None
    assert api.get(f"{API}/threads").json() == {"threads": [other]}


@pytest.mark.parametrize("display_name", [None, "FY 2023 annual filing"])
def test_ingest_persists_workspace_and_display_name(api, display_name):
    workspace_id = create_workspace(api)["workspace_id"]
    with pymupdf.open() as pdf:
        pdf.new_page().insert_text((72, 72), EVIDENCE)
        pdf_bytes = pdf.tobytes()

    form = {"workspace_id": workspace_id}
    if display_name is not None:
        form["display_name"] = display_name
    filename = "Apple_2023.pdf"
    result = api.post(
        f"{API}/documents/ingest",
        files={"file": (filename, pdf_bytes, "application/pdf")},
        data=form,
    )
    assert result.status_code == 201, result.text
    record = result.json()
    assert record["workspace_id"] == workspace_id
    assert record["display_name"] == (display_name or filename)
    docs = api.get(f"{API}/documents", params={
        "workspace_id": workspace_id, "company": "APPLE", "fiscal_year": 2023,
    }).json()["documents"]
    assert [doc["doc_id"] for doc in docs] == [record["doc_id"]]
    assert docs[0]["display_name"] == record["display_name"]
    assert docs[0]["workspace_id"] == workspace_id
    assert api.get(f"{API}/documents?workspace_id=other").json() == {"documents": []}


def test_document_patch_and_toc_preserve_scope_and_metadata(api, settings):
    workspace_id = create_workspace(api)["workspace_id"]
    store = AuditStore(settings.db_path)
    seed_document(store, workspace_id=workspace_id)
    seed_document(store, doc_id="other")
    patch = {
        "display_name": "Audited filing", "company": "Apple", "fiscal_year": 2024,
        "doc_type": "other",
    }
    path = f"{API}/documents/filing"
    result = api.patch(path, json=patch)
    assert result.status_code == 200
    expected = {
        "doc_id": "filing", "filename": "filing.pdf", "workspace_id": workspace_id,
        "page_count": 3, "ingested_at": result.json()["ingested_at"],
        **patch,
    }
    assert result.json() == expected
    toc = [{
        "node_id": "risks", "doc_id": "filing", "filename": "filing.pdf", "company": "Apple",
        "fiscal_year": 2024, "parent_id": None, "title": "Risk Factors", "level": 1,
        "start_page": 1, "end_page": 2, "summary": None, "chunk_count": 2,
    }]
    assert api.get(f"{path}/toc").json() == {"toc_nodes": toc}
    assert api.get(f"{API}/toc?workspace_id={workspace_id}").json() == {"toc_nodes": toc}
    assert len(api.get(f"{API}/toc").json()["toc_nodes"]) == 2
    cleared = api.patch(path, json={"workspace_id": None, "display_name": ""}).json()
    assert cleared == {**expected, "workspace_id": None, "display_name": "filing.pdf"}
    assert api.get(f"{API}/toc?workspace_id={workspace_id}").json() == {"toc_nodes": []}
    assert api.get(f"{API}/documents/missing/toc").status_code == 404
    assert api.patch(f"{API}/documents/missing", json=patch).status_code == 404


def test_delete_document_removes_disk_vector_and_sqlite_artifacts(api, settings):
    store = AuditStore(settings.db_path)
    seed_document(store)
    seed_document(store, doc_id="other")
    vectors = LocalVectorIndex(settings.db_path)
    vectors.upsert_embeddings("filing", [("filing_1", [1.0, 0.0])])
    vectors.upsert_embeddings("other", [("other_1", [1.0, 0.0])])
    paths = [settings.raw_pdfs_dir / "filing.pdf", settings.parsed_dir / "filing.json"]
    for path in paths:
        path.write_text("artifact", encoding="utf-8")
    assert {item[0] for item in vectors.search([1.0, 0.0])} == {"filing_1", "other_1"}
    assert len(store.search_bm25("Supply")) == 2

    path = f"{API}/documents/filing"
    response = api.delete(path)
    assert response.status_code == 200
    assert response.json() == {"deleted": True, "doc_id": "filing"}
    assert api.delete(path).status_code == 404
    assert not any(artifact.exists() for artifact in paths)
    assert [item[0] for item in vectors.search([1.0, 0.0])] == ["other_1"]
    assert [row["doc_id"] for row in store.search_bm25("Supply")] == ["other"]
    assert store.get_document("filing") is None
    assert store.get_tables("filing") == store.get_toc_nodes("filing") == []
    with closing(sqlite3.connect(settings.db_path)) as conn:
        assert conn.execute("SELECT chunk_id FROM chunks_fts WHERE chunk_id = ?", ("filing_1",)).fetchone() is None
        assert conn.execute("SELECT chunk_id FROM chunks WHERE doc_id = ?", ("filing",)).fetchone() is None


def test_delete_document_rejects_paths_escaping_the_data_directories(api, settings):
    store = AuditStore(settings.db_path)
    # Backslash remains one URL segment, but is a path separator on Windows.
    doc_id = "..\\outside"
    seed_document(store, doc_id=doc_id)
    sentinel = settings.data_dir / "outside.pdf"
    sentinel.write_text("must survive", encoding="utf-8")
    response = api.delete(f"{API}/documents/..%5Coutside")
    assert response.status_code == 400
    assert sentinel.read_text(encoding="utf-8") == "must survive"
    assert store.get_document(doc_id) is not None


def test_audit_log_listing_filters_before_limiting_and_keeps_exports(api, settings):
    workspace_id = create_workspace(api)["workspace_id"]
    store = AuditStore(settings.db_path)
    seed_document(store, workspace_id=workspace_id)
    for run_id, filters, verdict, citations in [
        ("r1", {}, "VERIFIED", [{"doc_id": "filing"}]),
        ("r2", {"workspace_id": workspace_id}, "ABSTAINED", []),
        ("r3", {"workspace_id": "unrelated"}, "VERIFIED", []),
    ]:
        store.save_audit_log(run_id, "Explain risk.", filters, verdict, {"citations": citations}, 12)
    with closing(sqlite3.connect(settings.db_path)) as conn, conn:
        conn.execute("UPDATE audit_logs SET created_at = '2026-12-25T12:00:00Z'")

    endpoint = f"{API}/audit-logs"
    assert api.get(endpoint).json()["audit_logs"] == [
        store.get_audit_log(run_id) for run_id in ("r3", "r2", "r1")
    ]
    assert api.get(endpoint, params={"workspace_id": workspace_id, "limit": 1}).json() == {
        "audit_logs": [store.get_audit_log("r2")],
    }
    assert api.get(endpoint, params={
        "workspace_id": workspace_id, "verdict": "VERIFIED", "limit": 1,
    }).json() == {"audit_logs": [store.get_audit_log("r1")]}
    assert api.get(f"{endpoint}/r1").json() == store.get_audit_log("r1")


def test_threads_create_upsert_patch_list_and_delete(api, settings):
    thread = thread_payload(create_workspace(api)["workspace_id"])
    endpoint = f"{API}/threads"
    path = f"{endpoint}/t1"
    created = api.post(endpoint, json=thread)
    assert created.status_code == 201
    assert created.json() == thread
    thread["title"] = "New question"
    overwritten = api.post(endpoint, json=thread)
    assert overwritten.status_code == 201
    assert overwritten.json() == thread
    patch = {
        "title": "Renamed", "starred": True, "updated_at": "2026-12-26T12:00:00Z",
        "messages": [{"role": "assistant", "response": {"verdict": "ABSTAINED"}}],
    }
    updated = api.patch(path, json=patch)
    assert updated.status_code == 200
    expected = {**thread, **patch}
    assert updated.json() == expected
    assert api.get(endpoint, params={"workspace_id": thread["workspace_id"]}).json() == {
        "threads": [expected],
    }
    assert AuditStore(settings.db_path).list_threads() == [expected]
    assert api.get(f"{endpoint}?workspace_id=other").json() == {"threads": []}
    assert api.patch(path, json={"starred": False, "messages": []}).json() == {
        **expected, "starred": False, "messages": [],
    }
    assert api.delete(path).json() == {"deleted": True, "thread_id": "t1"}
    assert api.delete(path).status_code == 404
    assert api.patch(path, json=patch).status_code == 404


@pytest.mark.parametrize("llm_class", [StubLLM, LegacyLLM])
def test_query_scopes_retrieval_and_selects_model_for_both_gates(settings, llm_class):
    llm = llm_class()
    api = TestClient(create_app(settings, llm_client=llm))
    store = AuditStore(settings.db_path)
    workspace_id = create_workspace(api)["workspace_id"]
    seed_document(store, workspace_id=workspace_id)
    seed_document(store, doc_id="outside", content="Supply chain outside workspace confidential.")

    response = api.post(f"{API}/query", json={
        "question": "Describe the supply chain risk.",
        "filters": {"workspace_id": workspace_id},
        "model": "selected-model",
    })
    assert response.status_code == 200
    result = response.json()
    assert result["verdict"] == "VERIFIED", result
    assert [cit["doc_id"] for cit in result["citations"]] == ["filing"]
    assert result["metrics"]["model"] == "selected-model"
    assert [model for model, _ in llm.calls] == (
        [None, None] if llm_class is LegacyLLM else ["selected-model", "selected-model"]
    )
    assert all("outside workspace confidential" not in prompt for _, prompt in llm.calls)
    assert store.get_audit_log(result["run_id"])["filters"]["workspace_id"] == workspace_id


def test_empty_workspace_abstains_without_retrieval_or_generation(settings):
    llm = StubLLM()
    api = TestClient(create_app(settings, llm_client=llm))
    seed_document(AuditStore(settings.db_path))
    workspace_id = create_workspace(api)["workspace_id"]
    request = {
        "question": "Describe the supply chain risk.",
        "filters": {"workspace_id": workspace_id},
        "model": "selected-model",
    }
    response = api.post(f"{API}/query", json=request)
    assert response.status_code == 200
    result = response.json()
    assert result["verdict"] == "ABSTAINED"
    assert result["citations"] == []
    assert result["metrics"]["retrieval_hops"] == 0
    assert result["metrics"]["model"] == "selected-model"
    assert llm.calls == llm.embedded == []
    logs = api.get(f"{API}/audit-logs?workspace_id={workspace_id}").json()["audit_logs"]
    assert [log["run_id"] for log in logs] == [result["run_id"]]

    request["filters"]["doc_ids"] = ["filing"]
    explicit = api.post(f"{API}/query", json=request).json()
    assert explicit["verdict"] == "VERIFIED"
    assert [cit["doc_id"] for cit in explicit["citations"]] == ["filing"]


def test_health_reports_offline_server_within_short_deadline(settings):
    settings.llm_base_url = "http://127.0.0.1:1/v1"
    app = TestClient(create_app(settings))
    start = monotonic()
    response = app.get(f"{API}/health")
    assert monotonic() - start < 2.0
    assert response.status_code == 200
    assert response.json()["llm_reachable"] is False
    assert response.json()["available_models"] == []


def test_health_probe_is_bounded_for_injected_client(settings):
    class SlowLLM(StubLLM):
        def list_models(self):
            sleep(5)
            return ["too-late"]

    api = TestClient(create_app(settings, llm_client=SlowLLM()))
    start = monotonic()
    body = api.get(f"{API}/health").json()
    assert monotonic() - start < 2.0
    assert body["llm_reachable"] is False
    assert body["available_models"] == []


def test_health_discovers_models_from_injected_client(settings):
    class HealthyLLM(StubLLM):
        def list_models(self):
            return ["generation", "embedding"]

    api = TestClient(create_app(settings, llm_client=HealthyLLM()))
    assert api.get(f"{API}/health").json() == {
        "status": "ok",
        "llm_provider": "ollama",
        "llm_model": settings.llm_model,
        "documents_indexed": 0,
        "llm_reachable": True,
        "available_models": ["generation", "embedding"],
    }


def test_same_filename_upload_across_workspaces_does_not_overwrite(api, settings):
    ws_a = create_workspace(api, "Alpha")["workspace_id"]
    ws_b = create_workspace(api, "Beta")["workspace_id"]
    with pymupdf.open() as pdf:
        pdf.new_page().insert_text((72, 72), "Alpha revenue was $100M.")
        bytes_a = pdf.tobytes()
    with pymupdf.open() as pdf:
        pdf.new_page().insert_text((72, 72), "Beta revenue was $250M.")
        bytes_b = pdf.tobytes()

    r1 = api.post(
        f"{API}/documents/ingest",
        files={"file": ("Annual_2023.pdf", bytes_a, "application/pdf")},
        data={"workspace_id": ws_a, "company": "Alpha"},
    )
    r2 = api.post(
        f"{API}/documents/ingest",
        files={"file": ("Annual_2023.pdf", bytes_b, "application/pdf")},
        data={"workspace_id": ws_b, "company": "Beta"},
    )
    assert r1.status_code == 201 and r2.status_code == 201
    assert r1.json()["doc_id"] != r2.json()["doc_id"]
    docs_a = api.get(f"{API}/documents", params={"workspace_id": ws_a}).json()["documents"]
    docs_b = api.get(f"{API}/documents", params={"workspace_id": ws_b}).json()["documents"]
    assert [d["doc_id"] for d in docs_a] == [r1.json()["doc_id"]]
    assert [d["doc_id"] for d in docs_b] == [r2.json()["doc_id"]]


def test_thread_and_document_patch_reject_deleted_workspace_and_custom_cors_port(api):
    ws = create_workspace(api, "Temp")["workspace_id"]
    assert api.delete(f"{API}/workspaces/{ws}").status_code == 200
    assert api.post(f"{API}/threads", json=thread_payload(ws)).status_code == 404

    cors = api.options(
        f"{API}/health",
        headers={
            "Origin": "http://localhost:3100",
            "Access-Control-Request-Method": "GET",
        },
    )
    assert cors.status_code == 200
    assert cors.headers.get("access-control-allow-origin") == "http://localhost:3100"


def test_workspace_identity_create_patch_validation_and_legacy_migration(api, tmp_path):
    # Legacy workspaces table without icon/color columns upgrades cleanly
    db_path = tmp_path / "legacy_ws.db"
    with closing(sqlite3.connect(db_path)) as conn, conn:
        conn.execute("""
            CREATE TABLE workspaces (
                workspace_id TEXT PRIMARY KEY,
                name TEXT NOT NULL,
                ticker TEXT NOT NULL DEFAULT '',
                description TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL
            )
        """)
        conn.execute("""
            INSERT INTO workspaces (workspace_id, name, ticker, description, created_at)
            VALUES ('ws_old', 'Legacy Corp', 'LGC', 'Old row', '2026-12-01T00:00:00Z')
        """)

    store = AuditStore(db_path)
    store = AuditStore(db_path)  # idempotent
    legacy_ws = store.get_workspace("ws_old")
    assert legacy_ws["icon"] == "building"
    assert legacy_ws["color"] == "obsidian"
    with closing(sqlite3.connect(db_path)) as conn:
        cols = [row[1] for row in conn.execute("PRAGMA table_info(workspaces)")]
        assert cols.count("icon") == 1
        assert cols.count("color") == 1

    # Blank/None falls back to defaults on create
    defaulted = api.post(f"{API}/workspaces", json={"name": "DefaultCo", "icon": "   ", "color": None})
    assert defaulted.status_code == 201, defaulted.text
    assert defaulted.json()["icon"] == "building"
    assert defaulted.json()["color"] == "obsidian"

    # Custom icon/color persist on create and partial patch leaves other field intact
    custom = api.post(
        f"{API}/workspaces",
        json={"name": "Tesla", "ticker": "TSLA", "icon": "Car", "color": "Emerald"},
    )
    assert custom.status_code == 201, custom.text
    ws_id = custom.json()["workspace_id"]
    assert custom.json()["icon"] == "car"
    assert custom.json()["color"] == "emerald"

    patched = api.patch(f"{API}/workspaces/{ws_id}", json={"color": "cobalt"})
    assert patched.status_code == 200
    assert patched.json()["icon"] == "car"
    assert patched.json()["color"] == "cobalt"

    # Reject invalid / overly long slugs
    too_long = "a" * 33
    assert api.post(f"{API}/workspaces", json={"name": "Bad", "icon": too_long}).status_code == 422
    assert api.post(f"{API}/workspaces", json={"name": "Bad", "color": "bad slug!"}).status_code == 422
    assert api.patch(f"{API}/workspaces/{ws_id}", json={"icon": "not/valid"}).status_code == 422

