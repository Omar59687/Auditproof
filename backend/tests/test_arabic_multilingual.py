"""Tests for Arabic / multilingual financial retrieval, routing, prompting, and verification."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from auditproof.engine.orchestrator import (
    AuditOrchestrator,
    QueryFilters,
    QueryRequest,
    _has_arabic_script,
    _should_rewrite_followup,
)
from auditproof.retrieval.hybrid import (
    HybridRetriever,
    _detect_required_statements,
    _expand_financial_tokens,
)
from auditproof.retrieval.router import QueryRoute, classify_query, expand_arabic_financial_terms
from auditproof.storage.db import AuditStore
from auditproof.verifier.entailment import _ENTAILMENT_SYSTEM_PROMPT


class _FakeSettings:
    llm_model = "qwen3:14b-fake"


class _FakeLLMClient:
    def __init__(self, responses: list[str]) -> None:
        self.settings = _FakeSettings()
        self._responses = list(responses)
        self.prompts: list[str] = []
        self.system_prompts: list[str | None] = []

    def complete(
        self,
        prompt: str,
        *,
        system_prompt: str | None = None,
        model: str | None = None,
        temperature: float = 0.0,
    ) -> str:
        self.prompts.append(prompt)
        self.system_prompts.append(system_prompt)
        if not self._responses:
            raise AssertionError("FakeLLMClient ran out of queued responses.")
        return self._responses.pop(0)


def _seed_multilingual_store(tmp_path: Path) -> AuditStore:
    store = AuditStore(tmp_path / "arabic_audit.db")
    chunks: list[dict[str, Any]] = [
        {
            "chunk_id": "goog_2024_risk",
            "page": 12,
            "section": "Item 1A — Risk Factors",
            "source_type": "text",
            "confidence": "EXTRACTED",
            "bbox": [50.0, 100.0, 550.0, 220.0],
            "unit_scale": "unknown",
            "content": (
                "Competition and regulatory scrutiny across global markets may adversely "
                "affect our advertising business and legal proceedings outcomes."
            ),
            "summary": "Key risk factors and regulatory proceedings.",
        },
        {
            "chunk_id": "goog_2024_income",
            "page": 48,
            "section": "Item 8 — Consolidated Statements of Income",
            "source_type": "table",
            "confidence": "EXTRACTED",
            "bbox": [50.0, 150.0, 550.0, 320.0],
            "unit_scale": "millions",
            "content": (
                "Consolidated Statements of Income\n"
                "| Metric | 2023 | 2024 |\n"
                "| --- | --- | --- |\n"
                "| Revenues | $307,394 | $350,018 |\n"
                "| Net income | $73,795 | $100,118 |"
            ),
            "summary": "Consolidated statements of income showing revenues and net income.",
        },
        {
            "chunk_id": "goog_2024_balance",
            "page": 49,
            "section": "Item 8 — Consolidated Balance Sheets",
            "source_type": "table",
            "confidence": "EXTRACTED",
            "bbox": [50.0, 150.0, 550.0, 320.0],
            "unit_scale": "millions",
            "content": (
                "Consolidated Balance Sheets\n"
                "| Metric | 2023 | 2024 |\n"
                "| --- | --- | --- |\n"
                "| Total assets | $402,392 | $450,256 |\n"
                "| Total liabilities | $119,013 | $125,172 |"
            ),
            "summary": "Consolidated balance sheets.",
        },
        {
            "chunk_id": "goog_2024_cashflow",
            "page": 51,
            "section": "Item 8 — Consolidated Statements of Cash Flows",
            "source_type": "table",
            "confidence": "EXTRACTED",
            "bbox": [50.0, 150.0, 550.0, 320.0],
            "unit_scale": "millions",
            "content": (
                "Consolidated Statements of Cash Flows\n"
                "| Metric | 2023 | 2024 |\n"
                "| --- | --- | --- |\n"
                "| Operating cash flows | $101,746 | $125,299 |"
            ),
            "summary": "Consolidated cash flows.",
        },
    ]
    store.upsert_document(
        doc={
            "doc_id": "goog_2024_10k",
            "filename": "GOOG_FY2024_10K.pdf",
            "company": "Alphabet Inc.",
            "ticker": "GOOG",
            "fiscal_year": 2024,
            "doc_type": "10-K",
            "page_count": 90,
            "page_dims": {"12": [612.0, 792.0], "48": [612.0, 792.0], "49": [612.0, 792.0], "51": [612.0, 792.0]},
        },
        toc_nodes=[
            {"node_id": "n1", "title": "Item 1A. Risk Factors", "start_page": 12, "end_page": 15, "level": 1},
            {"node_id": "n2", "title": "Consolidated Statements of Income", "start_page": 48, "end_page": 48, "level": 2},
            {"node_id": "n3", "title": "Consolidated Balance Sheets", "start_page": 49, "end_page": 49, "level": 2},
            {"node_id": "n4", "title": "Consolidated Statements of Cash Flows", "start_page": 51, "end_page": 51, "level": 2},
        ],
        chunks=chunks,
        tables=[],
    )
    return store


@pytest.mark.parametrize(
    ("question", "expected"),
    [
        ("طيب بدي ياك تحكي لي بالعربي عن شو بحكي هذا الـ PDF اشرح لي بشكل سريع", QueryRoute.EXPLORATORY),
        ("ما هي أخبار صادمة في هذا التقرير؟", QueryRoute.EXPLORATORY),
        ("ما هي اخبار صادمة في التقرير؟", QueryRoute.EXPLORATORY),
        ("ما هي أكبر المخاطر في الشركة؟", QueryRoute.EXPLORATORY),
        ("اعطني ملخص سريع ونقاط حمراء", QueryRoute.EXPLORATORY),
        ("شو أهم شي بالتقرير؟", QueryRoute.EXPLORATORY),
        ("عن ماذا يتحدث هذا الملف؟", QueryRoute.EXPLORATORY),
        ("ما هي أبرز المخاطر؟", QueryRoute.EXPLORATORY),
        ("كم كانت إيرادات وصافي ربح الشركة في 2024؟", QueryRoute.QUANT),
        ("كم بلغت ايرادات والمبيعات في 2024؟", QueryRoute.QUANT),
        ("ما هو الربح التشغيلي وهامش الربح؟", QueryRoute.QUANT),
        ("ما إجمالي الأصول والديون وحقوق المساهمين؟", QueryRoute.QUANT),
        ("كم كانت التدفقات النقدية في 2024؟", QueryRoute.QUANT),
        ("ما هي المخاطر القانونية الرئيسية؟", QueryRoute.NARRATIVE),
        ("هل توجد قضايا أو غرامات؟", QueryRoute.NARRATIVE),
    ],
)
def test_classify_query_arabic_routes(question: str, expected: QueryRoute) -> None:
    assert classify_query(question) == expected


def test_english_queries_unchanged_by_arabic_bridge() -> None:
    assert expand_arabic_financial_terms("What was Apple's revenue in 2024?") == ""
    assert not _has_arabic_script("What was Apple's revenue in 2024?")
    assert classify_query("What was Apple's revenue in 2024?") == QueryRoute.QUANT
    assert classify_query("Describe the main legal proceedings.") == QueryRoute.NARRATIVE
    assert _detect_required_statements("What was total revenue?") == ["income"]


@pytest.mark.parametrize(
    ("question", "expected_stmt", "expected_tokens"),
    [
        ("كم كانت إيرادات الشركة في 2024؟", "income", {"revenue", "net", "sales"}),
        ("كم بلغت ايرادات المبيعات والعائدات؟", "income", {"revenue", "net", "sales"}),
        ("ما هو صافي الربح في 2024؟", "income", {"net", "income", "profit", "loss"}),
        ("ما هي ارباح الشركة أو الخسارة؟", "income", {"net", "income", "profit", "loss"}),
        ("ما هو الربح التشغيلي؟", "income", {"operating", "income"}),
        ("ما هي نسبة الهامش؟", "income", {"margin", "percentage"}),
        ("كم كانت تكلفة الإيرادات؟", "income", {"cost", "revenues", "sales"}),
        ("ما هي الأصول والالتزامات في الميزانية؟", "balance", {"balance", "sheet", "assets", "liabilities"}),
        ("كم كانت اصول الشركة وحقوق المساهمين؟", "balance", {"assets", "equity"}),
        ("كم كانت التدفقات النقدية والنفقات الرأسمالية؟", "cashflow", {"cash", "flows", "capex"}),
        ("ما هي القطاعات التشغيلية والأقسام؟", "segment", {"operating", "segments", "segment", "information"}),
    ],
)
def test_arabic_token_expansion_and_required_statements(
    question: str, expected_stmt: str, expected_tokens: set[str]
) -> None:
    expanded = set(_expand_financial_tokens(question))
    assert expected_tokens.issubset(expanded)
    assert expected_stmt in _detect_required_statements(question)


def test_hybrid_retriever_finds_english_income_statement_for_arabic_revenue_query(
    tmp_path: Path,
) -> None:
    store = _seed_multilingual_store(tmp_path)
    result = HybridRetriever(store).retrieve(
        "كم كانت إيرادات وصافي ربح الشركة في 2024؟",
        fiscal_years=[2024],
        top_k=3,
    )
    assert result["route"] == QueryRoute.QUANT
    assert result["chunks"]
    assert result["chunks"][0]["chunk_id"] == "goog_2024_income"


def test_orchestrator_arabic_language_hint_and_verified_response(tmp_path: Path) -> None:
    store = _seed_multilingual_store(tmp_path)
    llm = _FakeLLMClient(
        [
            json.dumps(
                {
                    "answer": (
                        "بلغت إيرادات Alphabet Inc. في عام 2024 نحو $350,018 مليون مقارنة بـ $307,394 مليون "
                        "في عام 2023، بنسبة نمو سنوي {{math_1}} [L4]."
                    ),
                    "line_ids": ["L4"],
                    "math_calls": [
                        {
                            "step_id": "math_1",
                            "description": "Compute YoY revenue growth 2023 to 2024",
                            "expression": "yoy_growth(rev_2024, rev_2023)",
                            "inputs": {"rev_2024": 350018.0, "rev_2023": 307394.0},
                            "unit": "%",
                        }
                    ],
                }
            ),
            json.dumps(
                {
                    "supported": True,
                    "reason": "Arabic translation accurately reflects the English revenue table.",
                }
            ),
        ]
    )

    retriever = HybridRetriever(store)
    orchestrator = AuditOrchestrator(
        store=store,
        llm_client=llm,
        retriever_fn=lambda q, company=None, fiscal_years=None, doc_ids=None, limit=8: retriever.retrieve(
            q, company=company, fiscal_years=fiscal_years, doc_ids=doc_ids, top_k=limit
        )["chunks"],
    )

    req = QueryRequest(
        question="كم كانت إيرادات Alphabet في 2024 وما نسبة النمو عن 2023؟",
        filters=QueryFilters(fiscal_years=[2024]),
        strict_mode=True,
    )
    resp = orchestrator.run(req)

    assert resp.verdict == "VERIFIED"
    assert resp.verification.passed is True
    assert resp.metrics.query_route == QueryRoute.QUANT
    assert "LANGUAGE:" in llm.prompts[0]
    assert "Arabic" in llm.prompts[0]
    assert "13.87%" in resp.answer
    assert "[cit_1]" in resp.answer
    assert resp.math_trace[0].sandbox_verified is True

    # Ensure English prompt does NOT get the LANGUAGE: hint (0 extra tokens).
    llm_en = _FakeLLMClient(
        [
            json.dumps(
                {
                    "answer": "Alphabet's revenues were $350,018 million in 2024 [L4].",
                    "line_ids": ["L4"],
                    "math_calls": [],
                }
            ),
            json.dumps({"supported": True, "reason": "Supported."}),
        ]
    )
    orch_en = AuditOrchestrator(
        store=store,
        llm_client=llm_en,
        retriever_fn=lambda q, company=None, fiscal_years=None, doc_ids=None, limit=8: retriever.retrieve(
            q, company=company, fiscal_years=fiscal_years, doc_ids=doc_ids, top_k=limit
        )["chunks"],
    )
    resp_en = orch_en.run(
        QueryRequest(
            question="What were Alphabet's revenues in 2024?",
            filters=QueryFilters(fiscal_years=[2024]),
            strict_mode=True,
        )
    )
    assert resp_en.verdict == "VERIFIED"
    assert "LANGUAGE:" not in llm_en.prompts[0]


@pytest.mark.parametrize(
    ("question", "should_rewrite"),
    [
        ("وماذا عن 2023؟", True),
        ("وكم كانت في 2023؟", True),
        ("طيب، وماذا عن 2023؟", True),
        ("كم كانت إيرادات Alphabet في 2024؟", False),
        ("طيب بدي ياك تحكي لي بالعربي عن شو بحكي هذا الـ PDF", False),
    ],
)
def test_arabic_followup_gating(question: str, should_rewrite: bool) -> None:
    assert _should_rewrite_followup(question) is should_rewrite


def test_entailment_prompt_supports_cross_lingual_arabic() -> None:
    lower = _ENTAILMENT_SYSTEM_PROMPT.lower()
    assert "another language" in lower
    assert "arabic" in lower
    assert "supported: true" in lower


def test_stage1_handles_arabic_year_prefixes_scales_and_page_references() -> None:
    from auditproof.verifier.deterministic import Citation, EvidenceChunk, verify_stage1

    quote = "Revenues were $350,018 million and Cost of revenues increased $13.0 billion."
    ev = [
        EvidenceChunk(
            chunk_id="goog_p54",
            doc_id="goog_2024",
            page=54,
            source_type="table",
            confidence="EXTRACTED",
            unit_scale="millions",
            content=quote,
        )
    ]
    cit = [
        Citation(
            citation_id="cit_1",
            doc_id="goog_2024",
            filename="goog-10-k-2024.pdf",
            company="Alphabet Inc.",
            fiscal_year=2024,
            page=54,
            section="Income Statements",
            source_type="table",
            confidence="EXTRACTED",
            unit_scale="millions",
            quote=quote,
            bbox=[10.0, 10.0, 400.0, 100.0],
        )
    ]
    res_ok = verify_stage1(
        "للسنة المالية 2024 بلغت الإيرادات $350,018 مليون كما يظهر في صفحة 54 [cit_1].",
        cit,
        ev,
        question="كم كانت إيرادات ألفابت في 2024؟",
    )
    assert res_ok.passed is True, res_ok.abstention_reason

    res_bad_page = verify_stage1(
        "للسنة المالية 2024 بلغت الإيرادات $350,018 مليون في صفحة 99 [cit_1].",
        cit,
        ev,
        question="كم كانت إيرادات ألفابت في 2024؟",
    )
    assert res_bad_page.passed is False
