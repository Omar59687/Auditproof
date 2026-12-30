"""TDD regression tests hardening AuditProof orchestrator, math, verifier, and retrieval."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from auditproof.engine.orchestrator import (
    ABSTENTION_ANSWER,
    AuditOrchestrator,
    QueryFilters,
    QueryRequest,
    _MAX_EVIDENCE_CHARS,
    _ORCHESTRATOR_SYSTEM_PROMPT,
    _format_indexed_evidence_chunks,
    _index_chunk_lines,
    _merge_math_inputs,
)
from auditproof.retrieval.hybrid import (
    HybridRetriever,
    _detect_required_statements,
    score_toc_nodes,
)
from auditproof.retrieval.reranker import make_flashrank_reranker
from auditproof.storage.db import AuditStore
from auditproof.verifier.deterministic import Citation, EvidenceChunk, verify_stage1
from auditproof.verifier.entailment import verify_stage2_entailment


class FakeSettings:
    llm_model = "qwen3:8b-fake"


class FakeLLMClient:
    def __init__(self, responses: list[str]) -> None:
        self.settings = FakeSettings()
        self._responses = list(responses)
        self.prompts: list[str] = []

    def complete(
        self,
        prompt: str,
        *,
        system_prompt: str | None = None,
        model: str | None = None,
        temperature: float = 0.0,
    ) -> str:
        self.prompts.append(prompt)
        if not self._responses:
            raise AssertionError("FakeLLMClient ran out of queued responses.")
        return self._responses.pop(0)


def _seed_apple_ops_store(tmp_path: Path, *, content: str | None = None) -> AuditStore:
    store = AuditStore(tmp_path / "hardening.db")
    store.upsert_document(
        doc={
            "doc_id": "aapl_2024_10k",
            "filename": "AAPL_FY2024_10K.pdf",
            "company": "Apple Inc.",
            "ticker": "AAPL",
            "fiscal_year": 2024,
            "doc_type": "10-K",
            "page_count": 80,
            "page_dims": {"29": [612.0, 792.0]},
        },
        toc_nodes=[],
        chunks=[
            {
                "chunk_id": "aapl_2024_p29_ops",
                "page": 29,
                "section": "Item 8 — Consolidated Statements of Operations",
                "source_type": "text",
                "confidence": "EXTRACTED",
                "bbox": [40.0, 100.0, 560.0, 400.0],
                "unit_scale": "millions",
                "content": content
                or (
                    "Consolidated Statements of Operations\n"
                    "(In millions)\n"
                    "Years ended\n"
                    "Net sales\n$\n391,035\n$\n383,285\n"
                    "Net income\n$\n93,736\n$\n96,995\n"
                ),
                "summary": "Apple FY2024 statements of operations",
            }
        ],
        tables=[],
    )
    return store


# ---------------------------------------------------------------------------
# 1. Non-string / raw dict "answer" rejection & repair
# ---------------------------------------------------------------------------


def test_dict_answer_triggers_repair_and_recovers_with_prose(tmp_path: Path) -> None:
    store = _seed_apple_ops_store(tmp_path)
    llm = FakeLLMClient(
        [
            json.dumps(
                {
                    "answer": {"September_28_2024": "93,736", "September_30_2023": "96,995"},
                    "line_ids": ["L3"],
                    "math_calls": [],
                }
            ),
            json.dumps(
                {
                    "answer": "Apple's net income was $93,736 million in FY2024 and $96,995 million in FY2023 [L3].",
                    "line_ids": ["L3"],
                    "math_calls": [],
                }
            ),
            json.dumps({"supported": True, "reason": "Matches audited statements."}),
        ]
    )

    resp = AuditOrchestrator(store=store, llm_client=llm, max_repair_attempts=1).run(
        QueryRequest(
            question="What was Apple's net income in FY2024 and FY2023?",
            filters=QueryFilters(company="Apple Inc.", fiscal_years=[2024]),
        )
    )

    assert resp.verdict == "VERIFIED", resp.abstention_reason
    assert not resp.answer.startswith("{")
    assert "93,736" in resp.answer
    assert "prose" in llm.prompts[1].lower()
    assert len(llm.prompts) == 3  # initial + 1 repair + stage2


def test_serialized_dict_string_answer_never_verifies_in_orchestrator_or_gates(
    tmp_path: Path,
) -> None:
    raw_dict_str = "{'September_28_2024': '93,736'}"
    store = _seed_apple_ops_store(tmp_path)
    llm = FakeLLMClient(
        [
            json.dumps(
                {
                    "answer": raw_dict_str,
                    "line_ids": ["L5"],
                    "math_calls": [],
                }
            )
        ]
    )

    resp = AuditOrchestrator(store=store, llm_client=llm, max_repair_attempts=0).run(
        QueryRequest(
            question="What was Apple's net income in FY2024?",
            filters=QueryFilters(company="Apple Inc.", fiscal_years=[2024]),
        )
    )
    assert resp.verdict == "ABSTAINED"
    assert resp.answer == ABSTENTION_ANSWER

    ev = EvidenceChunk(
        chunk_id="c1",
        doc_id="aapl_2024_10k",
        page=29,
        source_type="text",
        confidence="EXTRACTED",
        unit_scale="millions",
        content="Net income\n$\n93,736",
    )
    cit = Citation(
        citation_id="cit_1",
        doc_id="aapl_2024_10k",
        filename="AAPL_FY2024_10K.pdf",
        company="Apple Inc.",
        fiscal_year=2024,
        page=29,
        section="Item 8",
        source_type="text",
        confidence="EXTRACTED",
        unit_scale="millions",
        quote="Net income\n$\n93,736",
        bbox=[0.0, 0.0, 100.0, 100.0],
    )

    s1 = verify_stage1(raw_dict_str, [cit], [ev])
    assert s1.verdict == "ABSTAINED"
    assert s1.passed is False

    s2 = verify_stage2_entailment(
        '{"September_28_2024": "93,736"}',
        [cit],
        [ev],
        llm_client=FakeLLMClient([]),  # must reject deterministically without calling LLM
    )
    assert s2.passed is False
    assert "prose" in s2.detail.lower() or "dict" in s2.detail.lower()


# ---------------------------------------------------------------------------
# 2. Standalone currency symbol lines stay grouped in _index_chunk_lines
# ---------------------------------------------------------------------------


def test_index_chunk_lines_groups_standalone_currency_symbols() -> None:
    content = "Net income\n$\n93,736\n$\n96,995\nOperating income\n€\n12,345\n£\n6,789"
    indexed = _index_chunk_lines(content, source_type="text", start_idx=1)

    assert len(indexed) == 2
    lid1, exact1, display1 = indexed[0]
    assert lid1 == "L1"
    assert exact1 in content
    assert display1 == "Net income | $93,736 | $96,995"

    lid2, exact2, display2 = indexed[1]
    assert lid2 == "L2"
    assert exact2 in content
    assert display2 == "Operating income | €12,345 | £6,789"


def test_index_chunk_lines_groups_three_dollar_columns() -> None:
    content = "Net income\n$\n93,736\n$\n96,995\n$\n99,803"
    indexed = _index_chunk_lines(content, source_type="text", start_idx=1)
    assert len(indexed) == 1
    assert indexed[0][2] == "Net income | $93,736 | $96,995 | $99,803"


# ---------------------------------------------------------------------------
# 3. No-op constant math steps stripped & _merge_math_inputs AST filtering
# ---------------------------------------------------------------------------


def test_noop_constant_math_step_substituted_but_stripped_from_trace(tmp_path: Path) -> None:
    store = _seed_apple_ops_store(tmp_path)
    llm = FakeLLMClient(
        [
            json.dumps(
                {
                    "answer": (
                        "Apple's net income was ${{math_1}} million in FY2024, "
                        "a change of {{math_2}} from FY2023 [L3]."
                    ),
                    "line_ids": ["L3"],
                    "math_calls": [
                        {
                            "step_id": "math_1",
                            "description": "Echo net income",
                            "expression": "93736",
                            "inputs": {},
                            "unit": "millions",
                        },
                        {
                            "step_id": "math_2",
                            "description": "YoY net income difference",
                            "expression": "math_1 - 96995",
                            "inputs": {},
                            "unit": "millions",
                        },
                    ],
                }
            ),
            json.dumps({"supported": True, "reason": "Verified against operations table."}),
        ]
    )

    resp = AuditOrchestrator(store=store, llm_client=llm).run(
        QueryRequest(
            question="What was Apple's FY2024 net income and YoY change?",
            filters=QueryFilters(company="Apple Inc.", fiscal_years=[2024]),
        )
    )

    assert resp.verdict == "VERIFIED", resp.abstention_reason
    assert "93736" in resp.answer
    assert "-3259" in resp.answer
    assert "{{" not in resp.answer
    assert [s.step_id for s in resp.math_trace] == ["math_2"]
    assert resp.math_trace[0].result == -3259.0


def test_merge_math_inputs_filters_unreferenced_prior_steps() -> None:
    prior = {"math_1": 1000.0, "math_2": 2000.0, "math_3": 3000.0}

    assert _merge_math_inputs(prior, {}, expression="math_2 * 2") == {"math_2": 2000.0}
    assert _merge_math_inputs(prior, {}, expression="383285 - 394328") == {}
    assert _merge_math_inputs(prior, {"prev": "{{math_1}}"}, expression="prev / 10") == {
        "prev": 1000.0
    }
    assert _merge_math_inputs(
        prior, {"math_1": "stale_label"}, expression="math_1 + 5"
    ) == {"math_1": 1000.0}


# ---------------------------------------------------------------------------
# 4. Evidence budget raised to 14000 and truncation marker never dropped
# ---------------------------------------------------------------------------


def test_evidence_budget_raised_and_truncation_marker_always_present() -> None:
    assert _MAX_EVIDENCE_CHARS == 14000

    chunks = [
        {
            "chunk_id": "c1",
            "doc_id": "d1",
            "page": 1,
            "section": "Item 8",
            "source_type": "text",
            "unit_scale": "millions",
            "content": "\n".join(f"Line item number {i} descriptive text here." for i in range(1, 50)),
        }
    ]
    formatted, lines_by_id = _format_indexed_evidence_chunks(
        chunks, max_evidence_chars=450, max_single_chunk_chars=450
    )
    assert "...[truncated]" in formatted
    assert len(lines_by_id) >= 1


def test_format_indexed_evidence_skips_tiny_remaining_chunk() -> None:
    header_like_content = "A" * 800
    chunks = [
        {
            "chunk_id": "c1",
            "doc_id": "d1",
            "page": 1,
            "section": "S1",
            "source_type": "text",
            "unit_scale": "unknown",
            "content": header_like_content,
        },
        {
            "chunk_id": "c2",
            "doc_id": "d1",
            "page": 2,
            "section": "S2",
            "source_type": "text",
            "unit_scale": "unknown",
            "content": "B" * 800,
        },
    ]
    # Enough for c1 plus ~300 remaining (< 400 threshold), so c2 must be skipped.
    formatted, _ = _format_indexed_evidence_chunks(
        chunks, max_evidence_chars=1250, max_single_chunk_chars=1000
    )
    assert "chunk_id=c1" in formatted
    assert "chunk_id=c2" not in formatted


# ---------------------------------------------------------------------------
# 5. Deduplicated numeric_grounding errors, citation hygiene, prompt rules
# ---------------------------------------------------------------------------


def test_numeric_grounding_deduplicates_repeated_errors() -> None:
    ev = EvidenceChunk(
        chunk_id="c1",
        doc_id="d1",
        page=1,
        source_type="table",
        confidence="EXTRACTED",
        unit_scale="millions",
        content="Total net sales | $ 383,285",
    )
    cit = Citation(
        citation_id="cit_1",
        doc_id="d1",
        filename="doc.pdf",
        company="Acme",
        fiscal_year=2023,
        page=1,
        section="Item 8",
        source_type="table",
        confidence="EXTRACTED",
        unit_scale="millions",
        quote="Total net sales | $ 383,285",
        bbox=[0.0, 0.0, 100.0, 100.0],
    )
    answer = "Delta was -11043 and -11043, representing -0.028 and -0.028 change [cit_1]."
    res = verify_stage1(answer, [cit], [ev])
    assert res.passed is False
    ng = next(c for c in res.checks if c.check_name == "numeric_grounding")
    assert ng.detail.count("-11043") == 1
    assert ng.detail.count("-0.028") == 1


def test_header_only_citations_pruned_when_substantive_citations_exist(tmp_path: Path) -> None:
    store = AuditStore(tmp_path / "prune.db")
    store.upsert_document(
        doc={
            "doc_id": "aapl_2024_10k",
            "filename": "AAPL_FY2024_10K.pdf",
            "company": "Apple Inc.",
            "ticker": "AAPL",
            "fiscal_year": 2024,
            "doc_type": "10-K",
            "page_count": 80,
            "page_dims": {"29": [612.0, 792.0]},
        },
        toc_nodes=[],
        chunks=[
            {
                "chunk_id": "aapl_2024_p29_table",
                "page": 29,
                "section": "Item 8 — Consolidated Statements of Operations",
                "source_type": "table",
                "confidence": "EXTRACTED",
                "bbox": [40.0, 100.0, 560.0, 400.0],
                "unit_scale": "millions",
                "content": (
                    "Consolidated Statements of Operations\n"
                    "(In millions)\n"
                    "Years ended\n"
                    "Net sales | $391,035 | $383,285\n"
                    "Net income | $93,736 | $96,995\n"
                ),
                "summary": "Apple FY2024 statements of operations",
            }
        ],
        tables=[],
    )
    llm = FakeLLMClient(
        [
            json.dumps(
                {
                    "answer": (
                        "Apple's net sales were $391,035 million in FY2024 [L4] "
                        "and net income was $93,736 million [L5] [L1] [L2] [L3]."
                    ),
                    "line_ids": ["L1", "L2", "L3", "L4", "L5"],
                    "math_calls": [],
                }
            ),
            json.dumps({"supported": True, "reason": "Matches audited operations table."}),
        ]
    )

    resp = AuditOrchestrator(store=store, llm_client=llm).run(
        QueryRequest(
            question="What were Apple's FY2024 net sales and net income?",
            filters=QueryFilters(company="Apple Inc.", fiscal_years=[2024]),
        )
    )
    assert resp.verdict == "VERIFIED", resp.abstention_reason
    # L1, L2, L3 are header-only lines from the same chunk as substantive L4 & L5
    assert len(resp.citations) == 2
    assert all("93,736" in c.quote or "391,035" in c.quote for c in resp.citations)
    assert "[L" not in resp.answer


def test_system_prompt_requires_prose_and_exact_metric_scope() -> None:
    lower = _ORCHESTRATOR_SYSTEM_PROMPT.lower()
    assert "english prose" in lower
    assert "python dict" in lower or "json object" in lower
    assert "exact metric" in lower


# ---------------------------------------------------------------------------
# 6. Retrieval hygiene: TOC boost gating, broad summary, boilerplate, reranker
# ---------------------------------------------------------------------------


def test_score_toc_nodes_does_not_boost_cashflow_on_income_only_query() -> None:
    nodes = [
        {
            "node_id": "n_cf",
            "title": "Consolidated Statements of Cash Flows",
            "start_page": 35,
            "end_page": 35,
            "summary": "Operating, investing, and financing activities.",
        },
        {
            "node_id": "n_bs",
            "title": "Consolidated Balance Sheets",
            "start_page": 33,
            "end_page": 33,
            "summary": "Assets, liabilities, and stockholders equity.",
        },
    ]

    # Income-only QUANT query must NOT boost Cash Flows or Balance Sheets
    assert score_toc_nodes("What was total net sales in FY2024?", nodes, "QUANT") == []

    # Cash-flow query DOES boost Cash Flows
    assert score_toc_nodes("What was operating cash flow in FY2024?", nodes, "QUANT") == [35]


def test_detect_required_statements_handles_broad_summary_queries() -> None:
    assert _detect_required_statements(
        "Summarize key audited financial figures in Apple inc."
    ) == ["income", "balance", "cashflow"]
    assert _detect_required_statements("Give me the financial highlights") == [
        "income",
        "balance",
        "cashflow",
    ]


def test_hybrid_retriever_pins_operations_and_downweights_auditor_report(tmp_path: Path) -> None:
    store = AuditStore(tmp_path / "summary.db")
    store.upsert_document(
        doc={
            "doc_id": "aapl_2024_10k",
            "filename": "AAPL_FY2024_10K.pdf",
            "company": "Apple Inc.",
            "ticker": "AAPL",
            "fiscal_year": 2024,
            "doc_type": "10-K",
            "page_count": 80,
        },
        toc_nodes=[],
        chunks=[
            {
                "chunk_id": "aapl_auditor",
                "page": 27,
                "section": "Report of Independent Registered Public Accounting Firm",
                "source_type": "text",
                "confidence": "EXTRACTED",
                "bbox": [0.0, 0.0, 500.0, 300.0],
                "content": (
                    "Report of Independent Registered Public Accounting Firm. "
                    "We have audited the key audited financial figures and statements of Apple Inc."
                ),
                "summary": "Auditor opinion",
            },
            {
                "chunk_id": "aapl_exhibits",
                "page": 70,
                "section": "Exhibit Index",
                "source_type": "text",
                "confidence": "EXTRACTED",
                "bbox": [0.0, 0.0, 500.0, 300.0],
                "content": "Exhibit Index. List of key audited financial exhibits filed with Form 10-K.",
                "summary": "Exhibits",
            },
            {
                "chunk_id": "aapl_ops",
                "page": 29,
                "section": "Item 8 — Consolidated Statements of Operations",
                "source_type": "table",
                "confidence": "EXTRACTED",
                "bbox": [0.0, 0.0, 500.0, 300.0],
                "unit_scale": "millions",
                "content": (
                    "Consolidated Statements of Operations (In millions)\n"
                    "Total net sales | $ 391,035 | $ 383,285 | $ 394,328\n"
                    "Gross margin | $ 180,683 | $ 169,148 | $ 170,782\n"
                    "Net income | $ 93,736 | $ 96,995 | $ 99,803\n"
                    + "Data row | 100 | 200 | 300\n" * 12
                ),
                "summary": "Income statement",
            },
        ],
        tables=[],
    )

    retriever = HybridRetriever(store=store)
    result = retriever.retrieve(
        "Summarize key audited financial figures in Apple inc.",
        company="Apple Inc.",
        fiscal_years=[2024],
        top_k=3,
    )
    ids = [c["chunk_id"] for c in result["chunks"]]
    assert ids[0] == "aapl_ops"


def test_flashrank_reranker_omits_default_workspace_and_prefers_display_name(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    import flashrank

    captured_passages: list[dict[str, Any]] = []

    class _SpyRanker:
        def __init__(self, model_name: str, cache_dir: str) -> None:
            pass

        def rerank(self, request: Any) -> list[dict[str, Any]]:
            captured_passages.extend(request.passages)
            return [{"id": p["id"], "text": p["text"], "score": 0.5} for p in request.passages]

    monkeypatch.setattr(flashrank, "Ranker", _SpyRanker)

    rerank = make_flashrank_reranker(cache_dir=tmp_path / "flashrank")
    candidates = [
        {
            "chunk_id": "c1",
            "company": "Default Workspace",
            "section": "Statements of Operations",
            "content": "Apple Inc. net sales $391,035 million.",
            "source_type": "table",
        },
        {
            "chunk_id": "c2",
            "company": "Default Workspace",
            "display_name": "Apple Inc.",
            "section": "Balance Sheet",
            "content": "Total assets $364,980 million.",
            "source_type": "table",
        },
    ]

    rerank("Apple net sales", candidates)
    by_id = {p["id"]: p["text"] for p in captured_passages}
    assert "Default Workspace" not in by_id["c1"]
    assert by_id["c1"].startswith("Statements of Operations\n")
    assert "Default Workspace" not in by_id["c2"]
    assert by_id["c2"].startswith("Apple Inc.\nBalance Sheet\n")
