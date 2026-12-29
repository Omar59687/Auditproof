"""TDD tests for local ONNX FlashRank cross-encoder reranker and expanded financial synonyms."""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Any

import pytest

from auditproof.api import create_app
from auditproof.config import REPO_ROOT, Settings
from auditproof.retrieval.hybrid import HybridRetriever, _expand_financial_tokens
from auditproof.retrieval.reranker import make_flashrank_reranker
from auditproof.storage import AuditStore


def test_settings_reranker_defaults_and_models_dir(tmp_path: Path) -> None:
    settings = Settings(_env_file=None, data_dir=tmp_path)
    assert settings.enable_reranker is True
    assert settings.reranker_model == "ms-marco-MiniLM-L-12-v2"
    assert settings.models_dir == tmp_path / "models"

    settings.ensure_data_dirs()
    assert settings.models_dir.is_dir()


def test_reranker_short_circuits_empty_and_blank_query() -> None:
    rerank = make_flashrank_reranker(cache_dir=REPO_ROOT / "data" / "models" / "flashrank")
    sample = [{"chunk_id": "c1", "section": "S", "content": "Hello", "source_type": "text"}]

    assert rerank("any question", []) == []
    assert rerank("   ", sample) == sample


def test_reranker_ranks_pepsico_legal_proceedings_first_and_caches_inside_repo() -> None:
    """Real ONNX FlashRank test: cache stays strictly inside <repo>/data/models/flashrank/."""
    cache_dir = REPO_ROOT / "data" / "models" / "flashrank"
    rerank = make_flashrank_reranker(cache_dir=cache_dir, model_name="ms-marco-MiniLM-L-12-v2")

    candidates = [
        {
            "chunk_id": "pep_rev",
            "company": "PepsiCo",
            "section": "Item 8 — Consolidated Statement of Income",
            "content": "Net Revenue was $86,392 million in FY2022 and $79,474 million in FY2021.",
            "source_type": "table",
        },
        {
            "chunk_id": "pep_div",
            "company": "PepsiCo",
            "section": "Item 7 — Liquidity and Capital Resources",
            "content": "Cash dividends paid to PepsiCo common shareholders totaled $6,172 million.",
            "source_type": "table",
        },
        {
            "chunk_id": "pep_legal",
            "company": "PepsiCo",
            "section": "Item 3. Legal Proceedings",
            "content": (
                "We and our subsidiaries are party to a variety of litigation, claims, legal or "
                "regulatory proceedings. In our opinion, the ultimate disposition of these legal "
                "proceedings will not have a material adverse effect on our financial condition."
            ),
            "source_type": "text",
        },
    ]

    ranked = rerank(
        "Has Pepsico reported any materially important ongoing legal battles?",
        candidates,
    )

    assert len(ranked) == 3
    assert ranked[0]["chunk_id"] == "pep_legal"
    assert isinstance(ranked[0]["rerank_score"], float)
    assert ranked[0]["rerank_score"] > ranked[1]["rerank_score"]

    # Confirm downloaded model files stay inside <repo>/data/models/flashrank/
    assert cache_dir.is_dir()
    cached_files = [p for p in cache_dir.rglob("*") if p.is_file()]
    assert cached_files, "Expected FlashRank model files inside data/models/flashrank/"
    assert any("ms-marco-MiniLM-L-12-v2" in str(p) for p in cached_files)
    assert all(p.resolve().is_relative_to(cache_dir.resolve()) for p in cached_files)


def test_reranker_applies_chart_vlm_penalty(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """When a chart_vlm chunk ties or slightly beats a table chunk, 0.75 penalty keeps table ahead."""
    import flashrank

    class _FakeRanker:
        def __init__(self, model_name: str, cache_dir: str) -> None:
            self.model_name = model_name
            self.cache_dir = cache_dir

        def rerank(self, request: Any) -> list[dict[str, Any]]:
            # Give chart slightly higher raw relevance (0.90) than table (0.80)
            # 0.90 * 0.75 = 0.675 < 0.80 -> table must win.
            scores = {"c_chart": 0.90, "c_table": 0.80}
            return [
                {"id": p["id"], "text": p["text"], "score": scores[p["id"]]}
                for p in request.passages
            ]

    monkeypatch.setattr(flashrank, "Ranker", _FakeRanker)

    rerank = make_flashrank_reranker(cache_dir=tmp_path / "flashrank")
    candidates = [
        {"chunk_id": "c_chart", "section": "Chart", "content": "Approx revenue $100B", "source_type": "chart_vlm"},
        {"chunk_id": "c_table", "section": "Table", "content": "Exact revenue $101.2B", "source_type": "table"},
    ]

    ranked = rerank("What was total revenue?", candidates)
    assert [c["chunk_id"] for c in ranked] == ["c_table", "c_chart"]
    assert ranked[0]["rerank_score"] == pytest.approx(0.80)
    assert ranked[1]["rerank_score"] == pytest.approx(0.90)


def test_reranker_graceful_fallback_on_runtime_error(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    caplog: pytest.LogCaptureFixture,
) -> None:
    import flashrank

    class _FailingRanker:
        def __init__(self, model_name: str, cache_dir: str) -> None:
            pass

        def rerank(self, request: Any) -> list[dict[str, Any]]:
            raise RuntimeError("ONNX session exploded")

    monkeypatch.setattr(flashrank, "Ranker", _FailingRanker)

    rerank = make_flashrank_reranker(cache_dir=tmp_path / "flashrank")
    candidates = [
        {"chunk_id": "c_first", "section": "A", "content": "First", "source_type": "text"},
        {"chunk_id": "c_second", "section": "B", "content": "Second", "source_type": "text"},
    ]

    with caplog.at_level(logging.WARNING):
        ranked = rerank("test question", candidates)

    assert [c["chunk_id"] for c in ranked] == ["c_first", "c_second"]
    assert any("rerank" in rec.message.lower() or "flashrank" in rec.message.lower() for rec in caplog.records)


def test_ppne_synonym_expansion_retrieves_balance_sheet_chunk(tmp_path: Path) -> None:
    store = AuditStore(tmp_path / "audit.db")
    store.upsert_document(
        doc={
            "doc_id": "pep_2022_10k",
            "filename": "PEPSICO_2022_10K.pdf",
            "company": "PepsiCo",
            "ticker": "PEP",
            "fiscal_year": 2022,
            "doc_type": "10-K",
            "page_count": 120,
        },
        toc_nodes=[],
        chunks=[
            {
                "chunk_id": "pep_bs_ppne",
                "page": 66,
                "section": "Item 8 — Consolidated Balance Sheet",
                "source_type": "table",
                "confidence": "EXTRACTED",
                "bbox": [72.0, 200.0, 540.0, 320.0],
                "unit_scale": "millions",
                "content": "Property, plant and equipment - net | $ 24,291 | $ 22,407",
                "summary": "Balance sheet PP&E line item",
            },
            {
                "chunk_id": "pep_other",
                "page": 15,
                "section": "Item 1 — Business",
                "source_type": "text",
                "confidence": "EXTRACTED",
                "bbox": [72.0, 100.0, 540.0, 200.0],
                "content": "Marketing expenses focus on brand engagement across retail channels.",
                "summary": "Marketing overview",
            },
        ],
        tables=[],
    )

    retriever = HybridRetriever(store=store)
    result = retriever.retrieve(
        "What is FY2022 net PPNE?",
        company="PepsiCo",
        fiscal_years=[2022],
        top_k=5,
    )

    assert [c["chunk_id"] for c in result["chunks"]][0] == "pep_bs_ppne"


@pytest.mark.parametrize(
    ("query", "expected_tokens"),
    [
        ("FY2022 PPNE value", {"property", "plant", "equipment", "net"}),
        ("FY2022 PP&E balance", {"property", "plant", "equipment", "net"}),
        ("FY2022 PPE total", {"property", "plant", "equipment", "net"}),
        ("ongoing legal battles", {"legal", "proceedings", "contingencies", "claims"}),
        ("material lawsuits disclosed", {"legal", "proceedings", "contingencies", "claims"}),
        ("pending litigation risks", {"legal", "proceedings", "contingencies", "claims"}),
        ("revenue by geographies", {"divisions", "segments", "operations", "countries"}),
        ("geographic breakdown", {"divisions", "segments", "operations", "countries"}),
        ("international regions sales", {"divisions", "segments", "operations", "countries"}),
    ],
)
def test_expanded_financial_synonyms(query: str, expected_tokens: set[str]) -> None:
    tokens = set(_expand_financial_tokens(query))
    assert expected_tokens.issubset(tokens)


def test_hybrid_retriever_passes_up_to_35_candidates_to_reranker(tmp_path: Path) -> None:
    store = AuditStore(tmp_path / "many.db")
    chunks = [
        {
            "chunk_id": f"c_{i:02d}",
            "page": i + 1,
            "section": "Item 7 — MD&A",
            "source_type": "text",
            "confidence": "EXTRACTED",
            "bbox": [72.0, 100.0, 540.0, 200.0],
            "content": f"Operating revenue analysis section number {i}.",
            "summary": f"Revenue summary {i}",
        }
        for i in range(45)
    ]
    store.upsert_document(
        doc={
            "doc_id": "acme_2023_10k",
            "filename": "ACME_2023_10K.pdf",
            "company": "Acme Corp",
            "ticker": "ACME",
            "fiscal_year": 2023,
            "doc_type": "10-K",
            "page_count": 50,
        },
        toc_nodes=[],
        chunks=chunks,
        tables=[],
    )

    captured_count = 0

    def spy_rerank(question: str, candidates: list[dict[str, Any]]) -> list[dict[str, Any]]:
        nonlocal captured_count
        captured_count = len(candidates)
        return candidates

    retriever = HybridRetriever(store=store, rerank_fn=spy_rerank)
    result = retriever.retrieve("revenue analysis", company="Acme Corp", fiscal_years=[2023], top_k=5)

    assert captured_count == 35
    assert len(result["chunks"]) == 5


def test_hybrid_retriever_preserves_fused_score_when_reranker_returns_rerank_score(
    tmp_path: Path,
) -> None:
    store = AuditStore(tmp_path / "scores.db")
    store.upsert_document(
        doc={
            "doc_id": "acme_2023_10k",
            "filename": "ACME_2023_10K.pdf",
            "company": "Acme Corp",
            "ticker": "ACME",
            "fiscal_year": 2023,
            "doc_type": "10-K",
            "page_count": 10,
        },
        toc_nodes=[],
        chunks=[
            {
                "chunk_id": "c_table",
                "page": 5,
                "section": "Summary",
                "source_type": "table",
                "confidence": "EXTRACTED",
                "bbox": [0.0, 0.0, 100.0, 100.0],
                "content": "Total revenue $500 million.",
                "summary": "table",
            },
            {
                "chunk_id": "c_prose",
                "page": 6,
                "section": "Overview",
                "source_type": "text",
                "confidence": "EXTRACTED",
                "bbox": [0.0, 0.0, 100.0, 100.0],
                "content": "Total revenue overview commentary.",
                "summary": "prose",
            },
        ],
        tables=[],
    )

    def scoring_rerank(_q: str, candidates: list[dict[str, Any]]) -> list[dict[str, Any]]:
        scores = {"c_table": 0.50, "c_prose": 0.50}
        return [dict(c, rerank_score=scores[c["chunk_id"]]) for c in candidates]

    retriever = HybridRetriever(store=store, rerank_fn=scoring_rerank)
    res = retriever.retrieve("What was total revenue?", company="Acme Corp", fiscal_years=[2023], top_k=2)

    assert len(res["chunks"]) == 2
    assert res["chunks"][0]["chunk_id"] == "c_table"
    assert isinstance(res["chunks"][0]["fused_score"], float)
    assert res["chunks"][0]["fused_score"] == pytest.approx(1.10)  # 0.40*1 + 0.60*1 + 0.10 table boost


def test_create_app_accepts_custom_rerank_fn(tmp_path: Path) -> None:
    settings = Settings(_env_file=None, data_dir=tmp_path)
    called = False

    def custom_rerank(question: str, candidates: list[dict[str, Any]]) -> list[dict[str, Any]]:
        nonlocal called
        called = True
        return candidates

    app = create_app(settings=settings, rerank_fn=custom_rerank)
    assert app is not None
    assert called is False  # lazy / only called during query
