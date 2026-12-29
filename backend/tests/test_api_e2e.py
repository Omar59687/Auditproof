"""End-to-end TDD tests for POST /api/v1/documents/ingest and POST /api/v1/query."""

from __future__ import annotations

from contextlib import closing
import json
from pathlib import Path
import sqlite3
from typing import Any

from fastapi.testclient import TestClient
import pymupdf

from auditproof.api import create_app
from auditproof.config import Settings


class _StubLLM:
    def __init__(self) -> None:
        self.model = "qwen3:8b"
        self.calls = 0

    def complete(
        self,
        prompt: str,
        *,
        system_prompt: str | None = None,
        model: str | None = None,
        temperature: float = 0.0,
    ) -> str:
        self.calls += 1
        if self.calls == 1:
            return json.dumps(
                {
                    "answer": (
                        "Apple's total net sales changed by {{math_1}} YoY in FY2023, "
                        "moving from $394,328 million in FY2022 to $383,285 million in FY2023 [cit_1]."
                    ),
                    "citations": [
                        {
                            "chunk_id": "aapl_2023_10k_p2_t1",
                            "quote": "| Total net sales | $383,285 | $394,328 |",
                        }
                    ],
                    "math_calls": [
                        {
                            "step_id": "math_1",
                            "description": "Compute YoY net sales growth FY2022 to FY2023",
                            "expression": "yoy_growth(rev_2023, rev_2022)",
                            "inputs": {"rev_2023": 383285.0, "rev_2022": 394328.0},
                            "unit": "%",
                        }
                    ],
                }
            )
        return json.dumps({"supported": True, "reason": "All claims match table evidence."})

    def embed(self, texts: list[str], *, model: str | None = None) -> list[list[float]]:
        return [[1.0, 0.0, 0.0] for _ in texts]


def _make_sample_pdf_bytes() -> bytes:
    doc = pymupdf.open()

    p1 = doc.new_page(width=612, height=792)
    p1.insert_text((72, 72), "ITEM 1A. RISK FACTORS", fontsize=14)
    p1.insert_text(
        (72, 110),
        "Supply chain disruptions could materially impact quarterly shipments.",
        fontsize=11,
    )

    p2 = doc.new_page(width=612, height=792)
    p2.insert_text((72, 60), "ITEM 8. FINANCIAL STATEMENTS", fontsize=14)
    p2.insert_text((72, 85), "Consolidated Statements of Operations (in millions)", fontsize=11)

    col_x = [72, 300, 410, 520]
    row_y = [110, 135, 160, 185, 210]
    for y in row_y:
        p2.draw_line((col_x[0], y), (col_x[-1], y))
    for x in col_x:
        p2.draw_line((x, row_y[0]), (x, row_y[-1]))

    rows = [
        ["Line Item", "FY2023", "FY2022"],
        ["Total net sales", "$383,285", "$394,328"],
        ["Cost of sales", "(214,137)", "(223,546)"],
        ["Gross margin", "$169,148", "$170,782"],
    ]
    for r_idx, row in enumerate(rows):
        y_text = row_y[r_idx] + 17
        for c_idx, cell in enumerate(row):
            p2.insert_text((col_x[c_idx] + 6, y_text), cell, fontsize=10)

    doc.set_toc(
        [
            [1, "Item 1A. Risk Factors", 1],
            [1, "Item 8. Financial Statements", 2],
        ]
    )
    pdf_bytes = doc.tobytes()
    doc.close()
    return pdf_bytes


def test_ingest_then_query_then_audit_log_e2e(tmp_path: Path) -> None:
    settings = Settings(_env_file=None, data_dir=tmp_path, enable_reranker=False)
    app = create_app(settings=settings, llm_client=_StubLLM())
    client = TestClient(app)

    # 1. Reject non-PDF upload cleanly
    bad = client.post(
        "/api/v1/documents/ingest",
        files={"file": ("notes.txt", b"hello world", "text/plain")},
        data={"company": "Apple Inc.", "fiscal_year": "2023"},
    )
    assert bad.status_code == 400

    # 2. Ingest real SEC 10-K PDF
    pdf_bytes = _make_sample_pdf_bytes()
    ingested = client.post(
        "/api/v1/documents/ingest",
        files={"file": ("AAPL_FY2023_10K.pdf", pdf_bytes, "application/pdf")},
        data={"company": "Apple Inc.", "fiscal_year": "2023", "doc_type": "10-K"},
    )
    assert ingested.status_code == 201
    ing_json = ingested.json()
    assert ing_json["doc_id"] == "aapl_2023_10k"
    assert ing_json["company"] == "Apple Inc."
    assert ing_json["fiscal_year"] == 2023
    assert ing_json["page_count"] == 2
    assert ing_json["stats"]["tables_extracted"] == 1
    assert ing_json["stats"]["toc_nodes"] == 2

    # 3. Query via full pipeline (HybridRetriever -> Orchestrator -> Math Sandbox -> Verifier)
    resp = client.post(
        "/api/v1/query",
        json={
            "question": "What was Apple's YoY total net sales growth in FY2023 compared to FY2022?",
            "filters": {"company": "Apple Inc.", "fiscal_years": [2023], "doc_ids": []},
            "strict_mode": True,
        },
    )
    assert resp.status_code == 200
    body: dict[str, Any] = resp.json()
    assert body["verdict"] == "VERIFIED"
    assert "-2.80%" in body["answer"]
    assert body["math_trace"][0]["result"] == -2.8005
    assert body["math_trace"][0]["sandbox_verified"] is True
    assert body["verification"]["passed"] is True
    assert len(body["citations"]) == 1
    assert body["citations"][0]["source_type"] == "table"

    # 4. Audit log is persisted and exportable as Markdown
    run_id = body["run_id"]
    md = client.get(f"/api/v1/audit-logs/{run_id}?format=markdown")
    assert md.status_code == 200
    assert "VERIFIED" in md.text
    assert "-2.8005" in md.text


def _make_large_pdf_bytes(num_pages: int = 36) -> bytes:
    """Create a multi-page PDF with >32 chunks, including one text block >2500 chars."""
    doc = pymupdf.open()
    long_sentence = (
        "Consolidated revenue disclosures and operational segment commentary across "
        "regional subsidiaries remain subject to periodic audit adjustments. "
    )
    long_paragraph = (long_sentence * 22).strip()
    assert len(long_paragraph) > 2500

    p1 = doc.new_page(width=612, height=1400)
    p1.insert_textbox(
        pymupdf.Rect(36, 36, 576, 1364),
        long_paragraph,
        fontsize=8,
    )

    for page_num in range(2, num_pages + 1):
        page = doc.new_page(width=612, height=792)
        page.insert_text(
            (72, 72),
            f"Section {page_num}: Quarterly revenue summary note for reporting period {page_num}.",
            fontsize=11,
        )

    pdf_bytes = doc.tobytes()
    doc.close()
    return pdf_bytes


class _RecordingEmbedLLM(_StubLLM):
    def __init__(self) -> None:
        super().__init__()
        self.embed_batches: list[list[str]] = []

    def embed(self, texts: list[str], *, model: str | None = None) -> list[list[float]]:
        self.embed_batches.append(list(texts))
        return [[float(idx + 1), 0.5, 0.25] for idx, _ in enumerate(texts)]


class _FailingEmbedLLM(_StubLLM):
    def embed(self, texts: list[str], *, model: str | None = None) -> list[list[float]]:
        raise RuntimeError("Embedding endpoint offline")


def test_ingest_batches_and_truncates_embeddings(tmp_path: Path) -> None:
    settings = Settings(_env_file=None, data_dir=tmp_path, enable_reranker=False)
    llm = _RecordingEmbedLLM()
    client = TestClient(create_app(settings=settings, llm_client=llm))

    pdf_bytes = _make_large_pdf_bytes(num_pages=36)
    resp = client.post(
        "/api/v1/documents/ingest",
        files={"file": ("CORP_FY2024_10K.pdf", pdf_bytes, "application/pdf")},
        data={"company": "Corp Inc.", "fiscal_year": "2024", "doc_type": "10-K"},
    )
    assert resp.status_code == 201
    stats = resp.json()["stats"]
    assert stats["text_chunks"] > 32

    assert len(llm.embed_batches) >= 2
    assert all(len(batch) <= 32 for batch in llm.embed_batches)
    all_embedded_texts = [t for batch in llm.embed_batches for t in batch]
    assert len(all_embedded_texts) == stats["text_chunks"]
    assert all(len(t) <= 2500 for t in all_embedded_texts)
    assert any(len(t) == 2500 for t in all_embedded_texts)

    with closing(sqlite3.connect(settings.db_path)) as conn:
        row = conn.execute(
            "SELECT COUNT(*) FROM chunk_embeddings WHERE doc_id = ?",
            ("corp_2024_10k",),
        ).fetchone()
    assert row is not None and row[0] == stats["text_chunks"]


def test_query_offline_fallback_keeps_reranker_active(tmp_path: Path) -> None:
    settings = Settings(_env_file=None, data_dir=tmp_path, enable_reranker=False)
    rerank_calls: list[tuple[str, int]] = []

    def _recording_reranker(
        question: str, candidates: list[dict[str, Any]]
    ) -> list[dict[str, Any]]:
        rerank_calls.append((question, len(candidates)))
        return [
            {**cand, "rerank_score": float(len(candidates) - idx)}
            for idx, cand in enumerate(candidates)
        ]

    client = TestClient(
        create_app(
            settings=settings,
            llm_client=_FailingEmbedLLM(),
            rerank_fn=_recording_reranker,
        )
    )

    ingested = client.post(
        "/api/v1/documents/ingest",
        files={"file": ("AAPL_FY2023_10K.pdf", _make_sample_pdf_bytes(), "application/pdf")},
        data={"company": "Apple Inc.", "fiscal_year": "2023", "doc_type": "10-K"},
    )
    assert ingested.status_code == 201

    resp = client.post(
        "/api/v1/query",
        json={
            "question": "What was Apple's YoY total net sales growth in FY2023?",
            "filters": {"company": "Apple Inc.", "fiscal_years": [2023], "doc_ids": []},
            "strict_mode": True,
        },
    )
    assert resp.status_code == 200
    assert len(rerank_calls) >= 1
    assert rerank_calls[0][1] > 0
