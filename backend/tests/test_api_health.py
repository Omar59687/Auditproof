"""TDD tests for the FastAPI /api/v1/health endpoint."""

from __future__ import annotations

from pathlib import Path

from fastapi.testclient import TestClient

from auditproof.api import create_app
from auditproof.config import Settings


def test_health_endpoint_matches_api_contract(tmp_path: Path) -> None:
    app = create_app(Settings(_env_file=None, data_dir=tmp_path), llm_client=object())
    client = TestClient(app)

    response = client.get("/api/v1/health")

    assert response.status_code == 200
    assert response.json() == {
        "status": "ok",
        "llm_provider": "ollama",
        "llm_model": "qwen3:8b",
        "documents_indexed": 0,
        "llm_reachable": False,
        "available_models": [],
    }
