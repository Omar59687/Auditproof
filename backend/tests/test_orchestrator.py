"""Tests for AuditOrchestrator (M3) and Stage-2 entailment verifier."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from auditproof.engine.orchestrator import (
    ABSTENTION_ANSWER,
    AuditOrchestrator,
    ConversationTurn,
    QueryFilters,
    QueryRequest,
    QueryResponse,
    _ORCHESTRATOR_SYSTEM_PROMPT,
    _format_evidence_chunks,
    _should_rewrite_followup,
)
from auditproof.storage.db import AuditStore
from auditproof.verifier.deterministic import Citation, EvidenceChunk
from auditproof.verifier.entailment import (
    _ENTAILMENT_SYSTEM_PROMPT,
    parse_llm_json,
    verify_stage2_entailment,
)


class FakeSettings:
    llm_model = "qwen3:14b-fake"


class FakeLLMClient:
    """Deterministic fake LLM client that replays queued responses."""

    def __init__(self, responses: list[str]) -> None:
        self.settings = FakeSettings()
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


def _seed_apple_store(tmp_path: Path, *, include_note_14_ref: bool = False) -> AuditStore:
    store = AuditStore(tmp_path / "auditproof.db")

    revenue_content = "Total net sales | $ 383,285 | $ 394,328"
    if include_note_14_ref:
        revenue_content += "\nSee Note 14 for long-term debt maturity schedule."

    chunks: list[dict[str, Any]] = [
        {
            "chunk_id": "aapl_2023_10k_p31_t1",
            "page": 31,
            "section": "Item 8 — Consolidated Statements of Operations",
            "source_type": "table",
            "confidence": "EXTRACTED",
            "bbox": [72.0, 210.5, 540.2, 248.0],
            "unit_scale": "millions",
            "content": revenue_content,
            "summary": "Consolidated statements of operations showing FY2023 and FY2022 net sales.",
        }
    ]

    if include_note_14_ref:
        chunks.append(
            {
                "chunk_id": "aapl_2023_10k_p58_n14",
                "page": 58,
                "section": "Item 8 — Note 14 — Debt",
                "source_type": "text",
                "confidence": "EXTRACTED",
                "bbox": [72.0, 120.0, 540.0, 260.0],
                "unit_scale": "millions",
                "content": (
                    "Note 14 — Debt. Total term debt principal maturing in FY2024 "
                    "was $9,822 million."
                ),
                "summary": "Long-term debt maturity details.",
            }
        )

    store.upsert_document(
        doc={
            "doc_id": "aapl_2023_10k",
            "filename": "AAPL_FY2023_10K.pdf",
            "company": "Apple Inc.",
            "ticker": "AAPL",
            "fiscal_year": 2023,
            "doc_type": "10-K",
            "page_count": 80,
            "page_dims": {"31": [612.0, 792.0], "58": [612.0, 792.0]},
        },
        toc_nodes=[],
        chunks=chunks,
        tables=[],
    )
    return store


def test_happy_path_apple_yoy_verified_and_logged(tmp_path: Path) -> None:
    store = _seed_apple_store(tmp_path)
    llm = FakeLLMClient(
        [
            json.dumps(
                {
                    "answer": (
                        "Apple's total net sales changed by {{math_1}} YoY in FY2023, "
                        "moving from $394,328 million in FY2022 to $383,285 million in FY2023 [cit_1]."
                    ),
                    "citations": [
                        {
                            "chunk_id": "aapl_2023_10k_p31_t1",
                            "quote": "Total net sales | $ 383,285 | $ 394,328",
                        }
                    ],
                    "math_calls": [
                        {
                            "step_id": "math_1",
                            "description": "Compute YoY revenue percentage change from FY2022 to FY2023",
                            "expression": "yoy_growth(rev_2023, rev_2022)",
                            "inputs": {"rev_2023": 383285.0, "rev_2022": 394328.0},
                            "unit": "%",
                        }
                    ],
                }
            ),
            json.dumps(
                {
                    "supported": True,
                    "reason": "All claims match the cited consolidated statements of operations.",
                }
            ),
        ]
    )

    orchestrator = AuditOrchestrator(store=store, llm_client=llm)
    req = QueryRequest(
        question="What was Apple's YoY total net sales growth in FY2023 compared to FY2022?",
        filters=QueryFilters(company="Apple Inc.", fiscal_years=[2023]),
        strict_mode=True,
    )

    resp = orchestrator.run(req)
    assert isinstance(resp, QueryResponse)
    assert resp.verdict == "VERIFIED"
    assert resp.abstention_reason is None
    assert resp.verification.passed is True
    assert len(resp.math_trace) == 1
    assert resp.math_trace[0].result == -2.8005
    assert resp.math_trace[0].sandbox_verified is True
    assert "-2.80%" in resp.answer
    assert len(resp.citations) == 1
    assert resp.citations[0].citation_id == "cit_1"
    assert resp.citations[0].doc_id == "aapl_2023_10k"
    assert resp.citations[0].page == 31
    assert resp.metrics.retrieval_hops == 1
    assert resp.metrics.query_route == "QUANT"
    assert resp.metrics.model == "qwen3:14b-fake"

    # Stage 1 + Stage 2 checks recorded
    check_names = {c.check_name for c in resp.verification.checks}
    assert "citation_existence" in check_names
    assert "numeric_grounding" in check_names
    assert "claim_support" in check_names

    # Persisted to SQLite audit_logs
    logged = store.get_audit_log(resp.run_id)
    assert logged is not None
    assert logged["verdict"] == "VERIFIED"
    assert logged["question"] == req.question
    assert logged["response"]["math_trace"][0]["result"] == -2.8005


def test_iterative_footnote_hop_retrieves_note_14(tmp_path: Path) -> None:
    store = _seed_apple_store(tmp_path, include_note_14_ref=True)

    hop_calls: list[str] = []

    def fake_retriever(
        query: str,
        *,
        company: str | None = None,
        fiscal_years: list[int] | None = None,
        doc_ids: list[str] | None = None,
        limit: int = 8,
    ) -> list[dict[str, Any]]:
        hop_calls.append(query)
        if "Note 14" in query:
            return store.search_bm25(
                "Note 14 Debt",
                company=company,
                fiscal_years=fiscal_years,
                doc_ids=doc_ids,
                limit=limit,
            )
        # First hop returns only the revenue table chunk referencing Note 14
        return [
            r
            for r in store.search_bm25(
                "Total net sales",
                company=company,
                fiscal_years=fiscal_years,
                doc_ids=doc_ids,
                limit=limit,
            )
            if r["chunk_id"] == "aapl_2023_10k_p31_t1"
        ]

    llm = FakeLLMClient(
        [
            json.dumps(
                {
                    "answer": "Term debt principal maturing in FY2024 was $9,822 million [cit_1].",
                    "citations": [
                        {
                            "chunk_id": "aapl_2023_10k_p58_n14",
                            "quote": "Total term debt principal maturing in FY2024 was $9,822 million.",
                        }
                    ],
                    "math_calls": [],
                }
            ),
            json.dumps(
                {
                    "supported": True,
                    "reason": "Exact debt maturity figure matches Note 14.",
                }
            ),
        ]
    )

    orchestrator = AuditOrchestrator(
        store=store,
        llm_client=llm,
        retriever_fn=fake_retriever,
        max_hops=2,
    )
    resp = orchestrator.run(
        QueryRequest(
            question="What long-term debt matures in FY2024?",
            filters=QueryFilters(company="Apple Inc.", fiscal_years=[2023]),
        )
    )

    assert resp.verdict == "VERIFIED"
    assert resp.metrics.retrieval_hops == 2
    assert len(hop_calls) == 2
    assert "Note 14" in hop_calls[1]
    assert resp.citations[0].page == 58


def test_hallucinated_number_fails_stage1_abstains(tmp_path: Path) -> None:
    store = _seed_apple_store(tmp_path)
    llm = FakeLLMClient(
        [
            json.dumps(
                {
                    "answer": "Apple's total net sales were $412,999 million in FY2023 [cit_1].",
                    "citations": [
                        {
                            "chunk_id": "aapl_2023_10k_p31_t1",
                            "quote": "Total net sales | $ 383,285 | $ 394,328",
                        }
                    ],
                    "math_calls": [],
                }
            )
        ]
    )

    orchestrator = AuditOrchestrator(store=store, llm_client=llm, max_repair_attempts=0)
    resp = orchestrator.run(
        QueryRequest(
            question="What were Apple's total net sales in FY2023?",
            filters=QueryFilters(company="Apple Inc.", fiscal_years=[2023]),
        )
    )

    assert resp.verdict == "ABSTAINED"
    assert resp.answer == ABSTENTION_ANSWER
    assert resp.verification.passed is False
    assert resp.abstention_reason is not None
    assert "numeric_grounding" in resp.abstention_reason
    assert resp.citations == []
    assert resp.math_trace == []
    # Stage 2 should not have been called since Stage 1 failed
    assert len(llm.prompts) == 1

    logged = store.get_audit_log(resp.run_id)
    assert logged is not None
    assert logged["verdict"] == "ABSTAINED"


def test_sandbox_escape_attempt_fails_closed_abstains(tmp_path: Path) -> None:
    store = _seed_apple_store(tmp_path)
    llm = FakeLLMClient(
        [
            json.dumps(
                {
                    "answer": "Computed value is {{math_1}} [cit_1].",
                    "citations": [
                        {
                            "chunk_id": "aapl_2023_10k_p31_t1",
                            "quote": "Total net sales | $ 383,285 | $ 394,328",
                        }
                    ],
                    "math_calls": [
                        {
                            "step_id": "math_1",
                            "description": "Malicious expression",
                            "expression": "__import__('os').system('echo pwned')",
                            "inputs": {},
                            "unit": "",
                        }
                    ],
                }
            )
        ]
    )

    orchestrator = AuditOrchestrator(store=store, llm_client=llm)
    resp = orchestrator.run(
        QueryRequest(
            question="What were Apple's total net sales?",
            filters=QueryFilters(company="Apple Inc.", fiscal_years=[2023]),
        )
    )

    assert resp.verdict == "ABSTAINED"
    assert resp.answer == ABSTENTION_ANSWER
    assert resp.verification.passed is False
    assert resp.abstention_reason is not None
    assert "sandbox" in resp.abstention_reason.lower()
    assert resp.math_trace == []
    assert resp.citations == []


def test_stage2_entailment_rejection_abstains(tmp_path: Path) -> None:
    store = _seed_apple_store(tmp_path)
    llm = FakeLLMClient(
        [
            json.dumps(
                {
                    "answer": (
                        "Apple's total net sales were $383,285 million in FY2023 "
                        "due to supply chain disruptions in Europe [cit_1]."
                    ),
                    "citations": [
                        {
                            "chunk_id": "aapl_2023_10k_p31_t1",
                            "quote": "Total net sales | $ 383,285 | $ 394,328",
                        }
                    ],
                    "math_calls": [],
                }
            ),
            json.dumps(
                {
                    "supported": False,
                    "reason": "Unsupported causal claim",
                }
            ),
        ]
    )

    orchestrator = AuditOrchestrator(store=store, llm_client=llm)
    resp = orchestrator.run(
        QueryRequest(
            question="Why did Apple's sales change in FY2023?",
            filters=QueryFilters(company="Apple Inc.", fiscal_years=[2023]),
            strict_mode=True,
        )
    )

    assert resp.verdict == "ABSTAINED"
    assert resp.answer == ABSTENTION_ANSWER
    assert resp.verification.passed is False
    assert resp.abstention_reason is not None
    assert "Unsupported causal claim" in resp.abstention_reason
    entailment_checks = [c for c in resp.verification.checks if c.stage == "entailment"]
    assert len(entailment_checks) == 1
    assert entailment_checks[0].passed is False


def test_qwen3_think_blocks_and_code_fences_parsed_cleanly(tmp_path: Path) -> None:
    raw = (
        "<think>\nLet's check the numbers carefully: (383285 - 394328) / 394328.\n</think>\n"
        "```json\n"
        '{"supported": true, "reason": "Supported by cited table."}\n'
        "```"
    )
    parsed = parse_llm_json(raw)
    assert parsed == {"supported": True, "reason": "Supported by cited table."}

    store = _seed_apple_store(tmp_path)
    llm = FakeLLMClient(
        [
            "<think>\nI need to compute YoY growth using the sandbox.\n</think>\n"
            "```json\n"
            + json.dumps(
                {
                    "answer": "Apple's total net sales changed by {{math_1}} YoY in FY2023 [cit_1].",
                    "citations": [
                        {
                            "chunk_id": "aapl_2023_10k_p31_t1",
                            "quote": "Total net sales | $ 383,285 | $ 394,328",
                        }
                    ],
                    "math_calls": [
                        {
                            "step_id": "math_1",
                            "description": "YoY net sales growth",
                            "expression": "yoy_growth(rev_2023, rev_2022)",
                            "inputs": {"rev_2023": 383285.0, "rev_2022": 394328.0},
                            "unit": "%",
                        }
                    ],
                }
            )
            + "\n```",
            "<think>Verify claim matches table and sandbox result.</think>\n"
            "```json\n"
            '{"supported": true, "reason": "Claim strictly entailed."}\n'
            "```",
        ]
    )

    orchestrator = AuditOrchestrator(store=store, llm_client=llm)
    resp = orchestrator.run(
        QueryRequest(
            question="What was Apple's FY2023 YoY revenue growth?",
            filters=QueryFilters(company="Apple Inc.", fiscal_years=[2023]),
        )
    )
    assert resp.verdict == "VERIFIED"
    assert resp.math_trace[0].result == -2.8005

    # Direct fail-closed test for unparseable entailment response
    bad_llm = FakeLLMClient(["<think>hmm</think> not valid json at all"])
    cit = Citation(
        citation_id="cit_1",
        doc_id="aapl_2023_10k",
        filename="AAPL_FY2023_10K.pdf",
        company="Apple Inc.",
        fiscal_year=2023,
        page=31,
        section="Item 8",
        source_type="table",
        confidence="EXTRACTED",
        unit_scale="millions",
        quote="Total net sales | $ 383,285 | $ 394,328",
        bbox=[72.0, 210.5, 540.2, 248.0],
    )
    ev = EvidenceChunk(
        chunk_id="aapl_2023_10k_p31_t1",
        doc_id="aapl_2023_10k",
        page=31,
        source_type="table",
        confidence="EXTRACTED",
        unit_scale="millions",
        content="Total net sales | $ 383,285 | $ 394,328",
    )
    check = verify_stage2_entailment("Sales were $383,285 million.", [cit], [ev], bad_llm)
    assert check.stage == "entailment"
    assert check.check_name == "claim_support"
    assert check.passed is False


def test_bounded_footnote_hops_limits_scan_refs_and_per_note_limit(tmp_path: Path) -> None:
    store = _seed_apple_store(tmp_path)
    calls: list[tuple[str, int]] = []

    def fake_retriever(
        query: str,
        *,
        company: str | None = None,
        fiscal_years: list[int] | None = None,
        doc_ids: list[str] | None = None,
        limit: int = 8,
    ) -> list[dict[str, Any]]:
        calls.append((query, limit))
        if query.startswith("Note "):
            num = query.split()[-1]
            return [
                {
                    "chunk_id": f"note_{num}_c1",
                    "doc_id": "aapl_2023_10k",
                    "filename": "AAPL_FY2023_10K.pdf",
                    "company": "Apple Inc.",
                    "fiscal_year": 2023,
                    "page": 60,
                    "section": f"Note {num}",
                    "source_type": "text",
                    "confidence": "EXTRACTED",
                    "unit_scale": "millions",
                    "bbox": [0.0, 0.0, 100.0, 100.0],
                    "content": f"Note {num} details.",
                }
            ]
        # 5 initial chunks referencing Notes 1..5; chunk 5 references Note 5 (beyond top 4 scan)
        return [
            {
                "chunk_id": f"init_{i}",
                "doc_id": "aapl_2023_10k",
                "filename": "AAPL_FY2023_10K.pdf",
                "company": "Apple Inc.",
                "fiscal_year": 2023,
                "page": i,
                "section": "Item 8",
                "source_type": "text",
                "confidence": "EXTRACTED",
                "unit_scale": "millions",
                "bbox": [0.0, 0.0, 100.0, 100.0],
                "content": f"See Note {i} for details.",
            }
            for i in range(1, 6)
        ]

    llm = FakeLLMClient(['{"abstain": true, "reason": "not disclosed"}'])
    orchestrator = AuditOrchestrator(
        store=store,
        llm_client=llm,
        retriever_fn=fake_retriever,
        max_hops=2,
    )
    resp = orchestrator.run(
        QueryRequest(
            question="Test bounded hops",
            filters=QueryFilters(company="Apple Inc.", fiscal_years=[2023]),
        )
    )
    assert resp.verdict == "ABSTAINED"
    assert resp.metrics.retrieval_hops == 2
    note_calls = [(q, lim) for q, lim in calls if q.startswith("Note ")]
    assert note_calls == [("Note 1", 2), ("Note 2", 2)]


def test_evidence_context_budget_truncates_mega_text_keeps_table_full() -> None:
    mega_text = "A" * 6000
    large_table = "Row | " + ("100 | " * 900)  # > 4000 chars, fits inside 14000
    small_chunk = "Short important fact."
    chunks = [
        {
            "chunk_id": "c_table",
            "doc_id": "d1",
            "page": 62,
            "section": "Income Statement",
            "source_type": "table",
            "unit_scale": "millions",
            "content": large_table,
        },
        {
            "chunk_id": "c_mega_text",
            "doc_id": "d1",
            "page": 40,
            "section": "MD&A",
            "source_type": "text",
            "unit_scale": "unknown",
            "content": mega_text,
        },
        {
            "chunk_id": "c_small",
            "doc_id": "d1",
            "page": 41,
            "section": "MD&A",
            "source_type": "text",
            "unit_scale": "unknown",
            "content": small_chunk,
        },
    ]

    formatted = _format_evidence_chunks(chunks, max_evidence_chars=14000)
    assert len(formatted) <= 14000
    assert large_table in formatted  # full table kept when it fits
    assert "c_small" in formatted and small_chunk in formatted
    assert mega_text not in formatted  # mega non-table chunk truncated to fit multiple chunks


def test_prompt_clarity_negative_answer_and_bottom_reminder(tmp_path: Path) -> None:
    assert "not material" in _ORCHESTRATOR_SYSTEM_PROMPT.lower()
    assert "do NOT abstain" in _ORCHESTRATOR_SYSTEM_PROMPT
    assert "5 to 25 words" in _ORCHESTRATOR_SYSTEM_PROMPT

    store = _seed_apple_store(tmp_path)
    llm = FakeLLMClient(['{"abstain": true, "reason": "not disclosed"}'])
    orchestrator = AuditOrchestrator(store=store, llm_client=llm)
    orchestrator.run(
        QueryRequest(
            question="Are total net sales disclosed?",
            filters=QueryFilters(company="Apple Inc.", fiscal_years=[2023]),
        )
    )
    prompt = llm.prompts[0]
    assert prompt.startswith("QUESTION:\nAre total net sales disclosed?")
    assert "REMINDER — Answer ONLY the question above using valid JSON:" in prompt
    assert prompt.index("EVIDENCE CHUNKS:") < prompt.index("REMINDER — Answer ONLY the question above using valid JSON:")


@pytest.mark.parametrize("diagram_requested", [False, True])
def test_diagram_guidance_only_in_requested_draft_and_repair(
    tmp_path: Path, diagram_requested: bool
) -> None:
    store = _seed_apple_store(tmp_path)
    llm = FakeLLMClient(["Invalid JSON", '{"abstain": true, "reason": "insufficient evidence"}'])
    orchestrator = AuditOrchestrator(store=store, llm_client=llm, max_repair_attempts=1)
    question = "What were Apple's total net sales in FY2023?"
    if diagram_requested:
        question += " Show them in a Mermaid flowchart."

    orchestrator.run(
        QueryRequest(question=question, filters=QueryFilters(company="Apple Inc.", fiscal_years=[2023]))
    )

    assert llm.system_prompts == [_ORCHESTRATOR_SYSTEM_PROMPT] * 2
    assert "mermaid" not in _ORCHESTRATOR_SYSTEM_PROMPT.lower()
    for prompt in llm.prompts:
        assert ("DIAGRAM REQUESTED" in prompt) is diagram_requested
        if diagram_requested:
            assert "typically 6 to 20 nodes" in prompt
            assert "include every category/branch explicitly requested by the user" in prompt
            assert 'separate JSON field "mermaid"' in prompt


def test_system_prompt_distinguishes_decimal_ratio_and_percentage_share() -> None:
    prompt = _ORCHESTRATOR_SYSTEM_PROMPT

    assert "`ratio(a, b)` returns the decimal `a / b`" in prompt
    assert "percentage share" in prompt
    assert "`(part / total) * 100`" in prompt and "`margin(part, total)`" in prompt
    assert '`unit: "%"`' in prompt
    assert "`{{math_1}}`" in prompt


def test_repair_retries_once_on_parse_failure_and_verifies(tmp_path: Path) -> None:
    store = _seed_apple_store(tmp_path)
    llm = FakeLLMClient(
        [
            "not valid json at all",
            json.dumps(
                {
                    "answer": "Apple's total net sales were $383,285 million in FY2023 [cit_1].",
                    "citations": [
                        {
                            "chunk_id": "aapl_2023_10k_p31_t1",
                            "quote": "Total net sales | $ 383,285 | $ 394,328",
                        }
                    ],
                    "math_calls": [],
                }
            ),
            json.dumps({"supported": True, "reason": "Exact figure matches table."}),
        ]
    )
    orchestrator = AuditOrchestrator(store=store, llm_client=llm, max_repair_attempts=1)
    resp = orchestrator.run(
        QueryRequest(
            question="What were Apple's total net sales in FY2023?",
            filters=QueryFilters(company="Apple Inc.", fiscal_years=[2023]),
        )
    )
    assert resp.verdict == "VERIFIED"
    assert len(llm.prompts) == 3  # initial + 1 repair + stage2
    assert resp.metrics.debug_trace["repair_attempts"] == 1


def test_repair_retries_once_on_stage1_citation_mismatch_and_verifies(tmp_path: Path) -> None:
    store = _seed_apple_store(tmp_path)
    llm = FakeLLMClient(
        [
            json.dumps(
                {
                    "answer": "Apple's total net sales were $383,285 million in FY2023 [cit_1].",
                    "citations": [
                        {
                            "chunk_id": "aapl_2023_10k_p31_t1",
                            "quote": "Total net sales paraphrased incorrectly",
                        }
                    ],
                    "math_calls": [],
                }
            ),
            json.dumps(
                {
                    "answer": "Apple's total net sales were $383,285 million in FY2023 [cit_1].",
                    "citations": [
                        {
                            "chunk_id": "aapl_2023_10k_p31_t1",
                            "quote": "Total net sales | $ 383,285 | $ 394,328",
                        }
                    ],
                    "math_calls": [],
                }
            ),
            json.dumps({"supported": True, "reason": "Matches cited table verbatim."}),
        ]
    )
    orchestrator = AuditOrchestrator(store=store, llm_client=llm, max_repair_attempts=1)
    resp = orchestrator.run(
        QueryRequest(
            question="What were Apple's total net sales in FY2023?",
            filters=QueryFilters(company="Apple Inc.", fiscal_years=[2023]),
        )
    )
    assert resp.verdict == "VERIFIED"
    assert len(llm.prompts) == 3
    assert "citation_existence" in llm.prompts[1]


def test_repair_does_not_retry_on_explicit_abstain_sandbox_or_chart_honesty(tmp_path: Path) -> None:
    # 1. Explicit abstain
    store = _seed_apple_store(tmp_path / "s1")
    llm_abstain = FakeLLMClient(['{"abstain": true, "reason": "Missing FY2025 data"}'])
    resp1 = AuditOrchestrator(store=store, llm_client=llm_abstain, max_repair_attempts=1).run(
        QueryRequest(
            question="What were FY2025 sales?",
            filters=QueryFilters(company="Apple Inc.", fiscal_years=[2023]),
        )
    )
    assert resp1.verdict == "ABSTAINED"
    assert len(llm_abstain.prompts) == 1

    # 2. SandboxSecurityError
    llm_sandbox = FakeLLMClient(
        [
            json.dumps(
                {
                    "answer": "Value is {{math_1}} [cit_1].",
                    "citations": [
                        {
                            "chunk_id": "aapl_2023_10k_p31_t1",
                            "quote": "Total net sales | $ 383,285 | $ 394,328",
                        }
                    ],
                    "math_calls": [
                        {
                            "step_id": "math_1",
                            "description": "Escape attempt",
                            "expression": "__import__('os').system('id')",
                            "inputs": {},
                            "unit": "",
                        }
                    ],
                }
            )
        ]
    )
    resp2 = AuditOrchestrator(store=store, llm_client=llm_sandbox, max_repair_attempts=1).run(
        QueryRequest(
            question="What were FY2023 sales?",
            filters=QueryFilters(company="Apple Inc.", fiscal_years=[2023]),
        )
    )
    assert resp2.verdict == "ABSTAINED"
    assert len(llm_sandbox.prompts) == 1

    # 3. chart_honesty failure
    chart_store = AuditStore(tmp_path / "s2" / "auditproof.db")
    chart_store.upsert_document(
        doc={
            "doc_id": "aapl_2023_chart",
            "filename": "AAPL_2023.pdf",
            "company": "Apple Inc.",
            "ticker": "AAPL",
            "fiscal_year": 2023,
            "doc_type": "10-K",
            "page_count": 10,
        },
        toc_nodes=[],
        chunks=[
            {
                "chunk_id": "chart_p5",
                "page": 5,
                "section": "MD&A",
                "source_type": "chart_vlm",
                "confidence": "INFERRED",
                "bbox": [0.0, 0.0, 100.0, 100.0],
                "unit_scale": "millions",
                "content": "Bar chart showing revenue approximately $383,000 million.",
                "summary": "VLM revenue chart",
            }
        ],
        tables=[],
    )
    llm_chart = FakeLLMClient(
        [
            json.dumps(
                {
                    "answer": "Revenue was $383,000 million [cit_1].",
                    "citations": [
                        {
                            "chunk_id": "chart_p5",
                            "quote": "Bar chart showing revenue approximately $383,000 million.",
                        }
                    ],
                    "math_calls": [],
                }
            )
        ]
    )
    resp3 = AuditOrchestrator(store=chart_store, llm_client=llm_chart, max_repair_attempts=1).run(
        QueryRequest(
            question="What was FY2023 revenue?",
            filters=QueryFilters(company="Apple Inc.", fiscal_years=[2023]),
        )
    )
    assert resp3.verdict == "ABSTAINED"
    assert resp3.abstention_reason is not None and "chart_honesty" in resp3.abstention_reason
    assert len(llm_chart.prompts) == 1


def test_repair_falls_back_to_original_checks_when_retry_exhausted_or_invalid(tmp_path: Path) -> None:
    store = _seed_apple_store(tmp_path)

    class _IndexErrorOnSecondCallLLM:
        def __init__(self, first_response: str) -> None:
            self.settings = FakeSettings()
            self._calls = 0
            self._first = first_response

        def complete(
            self,
            prompt: str,
            *,
            system_prompt: str | None = None,
            model: str | None = None,
            temperature: float = 0.0,
        ) -> str:
            self._calls += 1
            if self._calls == 1:
                return self._first
            raise IndexError("No scripted retry response")

    bad_numeric = json.dumps(
        {
            "answer": "Apple's total net sales were $412,999 million in FY2023 [cit_1].",
            "citations": [
                {
                    "chunk_id": "aapl_2023_10k_p31_t1",
                    "quote": "Total net sales | $ 383,285 | $ 394,328",
                }
            ],
            "math_calls": [],
        }
    )
    resp = AuditOrchestrator(
        store=store,
        llm_client=_IndexErrorOnSecondCallLLM(bad_numeric),
        max_repair_attempts=1,
    ).run(
        QueryRequest(
            question="What were Apple's total net sales in FY2023?",
            filters=QueryFilters(company="Apple Inc.", fiscal_years=[2023]),
        )
    )
    assert resp.verdict == "ABSTAINED"
    assert resp.abstention_reason is not None and "numeric_grounding" in resp.abstention_reason
    assert any(c.check_name == "numeric_grounding" and not c.passed for c in resp.verification.checks)

    # Also test retry returning unparseable garbage -> preserves original failure checks
    llm_bad_retry = FakeLLMClient([bad_numeric, "still broken garbage"])
    resp2 = AuditOrchestrator(store=store, llm_client=llm_bad_retry, max_repair_attempts=1).run(
        QueryRequest(
            question="What were Apple's total net sales in FY2023?",
            filters=QueryFilters(company="Apple Inc.", fiscal_years=[2023]),
        )
    )
    assert resp2.verdict == "ABSTAINED"
    assert resp2.abstention_reason is not None and "numeric_grounding" in resp2.abstention_reason
    assert len(llm_bad_retry.prompts) == 2
    assert resp2.metrics.debug_trace["repair_attempts"] == 1


def test_math_inputs_sanitizes_metadata_and_formatted_numbers(tmp_path: Path) -> None:
    store = AuditStore(tmp_path / "pep.db")
    store.upsert_document(
        doc={
            "doc_id": "pep_2022_10k",
            "filename": "PEPSICO_2022_10K.pdf",
            "company": "PepsiCo",
            "ticker": "PEP",
            "fiscal_year": 2022,
            "doc_type": "10-K",
            "page_count": 120,
            "page_dims": {"62": [612.0, 792.0]},
        },
        toc_nodes=[],
        chunks=[
            {
                "chunk_id": "pep_2022_p62_t1",
                "page": 62,
                "section": "Item 8 — Income Statement",
                "source_type": "table",
                "confidence": "EXTRACTED",
                "bbox": [0.0, 0.0, 500.0, 200.0],
                "unit_scale": "millions",
                "content": (
                    "| Operating Profit | 11,512 |\n"
                    "| Depreciation | 2,763 |\n"
                    "| Capital spending | 5,207 |"
                ),
                "summary": "Operating profit, depreciation, and capital spending.",
            }
        ],
        tables=[],
    )
    llm = FakeLLMClient(
        [
            json.dumps(
                {
                    "answer": "Computed metric is {{math_1}} million [cit_1].",
                    "citations": [
                        {
                            "chunk_id": "pep_2022_p62_t1",
                            "quote": "Operating Profit: 11,512",
                        }
                    ],
                    "math_calls": [
                        {
                            "step_id": "math_1",
                            "description": "Operating profit plus depreciation minus capex",
                            "expression": "round(11512 + 2763 - 5207, 0)",
                            "inputs": {"11512": "Operating Profit", "capex": "$5,207"},
                            "unit": "million",
                        }
                    ],
                }
            ),
            json.dumps({"supported": True, "reason": "Matches table and verified math."}),
        ]
    )

    resp = AuditOrchestrator(store=store, llm_client=llm).run(
        QueryRequest(
            question="Compute operating profit plus depreciation minus capital spending.",
            filters=QueryFilters(company="PepsiCo", fiscal_years=[2022]),
        )
    )
    assert resp.verdict == "VERIFIED"
    assert len(resp.math_trace) == 1
    assert resp.math_trace[0].result == 9068.0
    assert resp.math_trace[0].inputs == {"capex": 5207.0}


def test_math_inputs_referenced_non_numeric_variable_still_abstains(tmp_path: Path) -> None:
    store = _seed_apple_store(tmp_path)
    llm = FakeLLMClient(
        [
            json.dumps(
                {
                    "answer": "Computed value is {{math_1}} [cit_1].",
                    "citations": [
                        {
                            "chunk_id": "aapl_2023_10k_p31_t1",
                            "quote": "Total net sales | $ 383,285 | $ 394,328",
                        }
                    ],
                    "math_calls": [
                        {
                            "step_id": "math_1",
                            "description": "Bad referenced input",
                            "expression": "op_inc + 100",
                            "inputs": {"op_inc": "not a number"},
                            "unit": "",
                        }
                    ],
                }
            )
        ]
    )
    resp = AuditOrchestrator(store=store, llm_client=llm, max_repair_attempts=1).run(
        QueryRequest(
            question="What were Apple's total net sales in FY2023?",
            filters=QueryFilters(company="Apple Inc.", fiscal_years=[2023]),
        )
    )
    assert resp.verdict == "ABSTAINED"
    assert resp.abstention_reason is not None and "sandbox" in resp.abstention_reason.lower()
    assert len(llm.prompts) == 1  # SandboxSecurityError is never retried


def test_prompt_clarity_empty_math_calls_and_eval_error_retry(tmp_path: Path) -> None:
    assert "math_calls as an empty list []" in _ORCHESTRATOR_SYSTEM_PROMPT
    assert "set()" in _ORCHESTRATOR_SYSTEM_PROMPT

    store = _seed_apple_store(tmp_path)
    llm = FakeLLMClient(
        [
            json.dumps(
                {
                    "answer": "Computed sum is {{math_1}} [cit_1].",
                    "citations": [
                        {
                            "chunk_id": "aapl_2023_10k_p31_t1",
                            "quote": "Total net sales | $ 383,285 | $ 394,328",
                        }
                    ],
                    "math_calls": [
                        {
                            "step_id": "math_1",
                            "description": "Bad sum arity triggers SandboxEvalError",
                            "expression": "sum(383285)",
                            "inputs": {},
                            "unit": "",
                        }
                    ],
                }
            ),
            json.dumps(
                {
                    "answer": "Combined sales were {{math_1}} million [cit_1].",
                    "citations": [
                        {
                            "chunk_id": "aapl_2023_10k_p31_t1",
                            "quote": "Total net sales | $ 383,285 | $ 394,328",
                        }
                    ],
                    "math_calls": [
                        {
                            "step_id": "math_1",
                            "description": "Sum FY2023 and FY2022 net sales",
                            "expression": "sum(383285, 394328)",
                            "inputs": {},
                            "unit": "million",
                        }
                    ],
                }
            ),
            json.dumps({"supported": True, "reason": "Matches table and verified math."}),
        ]
    )
    resp = AuditOrchestrator(store=store, llm_client=llm, max_repair_attempts=1).run(
        QueryRequest(
            question="What is the sum of FY2023 and FY2022 total net sales?",
            filters=QueryFilters(company="Apple Inc.", fiscal_years=[2023]),
        )
    )
    assert resp.verdict == "VERIFIED"
    assert resp.math_trace[0].result == 777613.0
    assert len(llm.prompts) == 3  # initial + 1 repair + stage2
    assert "math_sandbox" in llm.prompts[1]


def test_default_evidence_budget_is_14000_chars() -> None:
    from auditproof.engine.orchestrator import _MAX_EVIDENCE_CHARS

    assert _MAX_EVIDENCE_CHARS == 14000
    chunks = [
        {
            "chunk_id": f"c_{i}",
            "doc_id": "d1",
            "page": i,
            "section": "MD&A",
            "source_type": "text",
            "unit_scale": "unknown",
            "content": "X" * 4000,
        }
        for i in range(1, 6)
    ]
    formatted = _format_evidence_chunks(chunks)
    assert len(formatted) <= 14000


def test_system_prompt_forbids_untraced_intermediate_numbers() -> None:
    assert (
        "NEVER write intermediate calculated numbers in prose unless they are produced by "
        "their own math_calls entry"
        in _ORCHESTRATOR_SYSTEM_PROMPT
    )


def test_repair_prompt_surfaces_failed_citation_quotes_and_chunk_ids(tmp_path: Path) -> None:
    store = _seed_apple_store(tmp_path, include_note_14_ref=True)
    llm = FakeLLMClient(
        [
            json.dumps(
                {
                    "answer": "Apple's total net sales were $383,285 million in FY2023 [cit_1] [cit_2].",
                    "citations": [
                        {
                            "chunk_id": "aapl_2023_10k_p31_t1",
                            "quote": "Total net sales | $ 383,285 | $ 394,328",
                        },
                        {
                            "chunk_id": "aapl_2023_10k_p58_n14",
                            "quote": "paraphrased debt maturity note quote",
                        },
                    ],
                    "math_calls": [],
                }
            ),
            json.dumps(
                {
                    "answer": "Apple's total net sales were $383,285 million in FY2023 [cit_1].",
                    "citations": [
                        {
                            "chunk_id": "aapl_2023_10k_p31_t1",
                            "quote": "Total net sales | $ 383,285 | $ 394,328",
                        }
                    ],
                    "math_calls": [],
                }
            ),
            json.dumps({"supported": True, "reason": "Matches table verbatim."}),
        ]
    )
    resp = AuditOrchestrator(store=store, llm_client=llm, max_repair_attempts=1).run(
        QueryRequest(
            question="What were Apple's total net sales in FY2023?",
            filters=QueryFilters(company="Apple Inc.", fiscal_years=[2023]),
        )
    )
    assert resp.verdict == "VERIFIED"
    repair_prompt = llm.prompts[1]
    failure_section = repair_prompt.split("VERIFICATION FAILURE DETAIL:")[1]
    assert "citation_existence" in failure_section
    assert 'cit_2 (chunk_id=aapl_2023_10k_p58_n14): "paraphrased debt maturity note quote"' in failure_section
    assert "Total net sales | $ 383,285 | $ 394,328" not in failure_section


def test_repair_prompt_surfaces_intermediate_math_guidance_on_numeric_grounding(tmp_path: Path) -> None:
    store = _seed_apple_store(tmp_path)
    llm = FakeLLMClient(
        [
            json.dumps(
                {
                    "answer": (
                        "Total net sales fell from $394,328 million to $383,285 million, "
                        "a drop of $11,043 million [cit_1]."
                    ),
                    "citations": [
                        {
                            "chunk_id": "aapl_2023_10k_p31_t1",
                            "quote": "Total net sales | $ 383,285 | $ 394,328",
                        }
                    ],
                    "math_calls": [],
                }
            ),
            json.dumps(
                {
                    "answer": (
                        "Total net sales fell from $394,328 million to $383,285 million, "
                        "a change of {{math_1}} million [cit_1]."
                    ),
                    "citations": [
                        {
                            "chunk_id": "aapl_2023_10k_p31_t1",
                            "quote": "Total net sales | $ 383,285 | $ 394,328",
                        }
                    ],
                    "math_calls": [
                        {
                            "step_id": "math_1",
                            "description": "Change in net sales",
                            "expression": "383285 - 394328",
                            "inputs": {},
                            "unit": "million",
                        }
                    ],
                }
            ),
            json.dumps({"supported": True, "reason": "Matches table and verified math."}),
        ]
    )
    resp = AuditOrchestrator(store=store, llm_client=llm, max_repair_attempts=1).run(
        QueryRequest(
            question="How much did Apple's total net sales change in FY2023?",
            filters=QueryFilters(company="Apple Inc.", fiscal_years=[2023]),
        )
    )
    assert resp.verdict == "VERIFIED"
    repair_prompt = llm.prompts[1]
    assert "numeric_grounding" in repair_prompt
    assert (
        "Every calculated number in answer (including intermediate sums/differences) "
        "MUST have its own math_calls step or be omitted from answer."
        in repair_prompt
    )


def test_stage2_entailment_prompt_includes_math_trace_and_handles_exception(tmp_path: Path) -> None:
    store = _seed_apple_store(tmp_path)
    llm = FakeLLMClient(
        [
            json.dumps(
                {
                    "answer": "Apple's total net sales changed by {{math_1}} YoY in FY2023 [cit_1].",
                    "citations": [
                        {
                            "chunk_id": "aapl_2023_10k_p31_t1",
                            "quote": "Total net sales | $ 383,285 | $ 394,328",
                        }
                    ],
                    "math_calls": [
                        {
                            "step_id": "math_1",
                            "description": "YoY change",
                            "expression": "yoy_growth(rev_2023, rev_2022)",
                            "inputs": {"rev_2023": 383285.0, "rev_2022": 394328.0},
                            "unit": "%",
                        }
                    ],
                }
            ),
            json.dumps({"supported": True, "reason": "Matches table and verified math trace."}),
        ]
    )

    resp = AuditOrchestrator(store=store, llm_client=llm).run(
        QueryRequest(
            question="What was Apple's YoY net sales growth in FY2023?",
            filters=QueryFilters(company="Apple Inc.", fiscal_years=[2023]),
        )
    )
    assert resp.verdict == "VERIFIED"
    assert len(llm.prompts) == 2
    stage2_prompt = llm.prompts[1]
    assert "VERIFIED PYTHON MATH TRACE:" in stage2_prompt
    assert "math_1" in stage2_prompt
    assert "yoy_growth(rev_2023, rev_2022)" in stage2_prompt
    assert "-2.8005" in stage2_prompt
    assert "do NOT reject the draft answer for containing these computed results" in stage2_prompt

    # Exception (e.g., timeout) in verify_stage2_entailment fails closed cleanly
    class _TimeoutLLM:
        def complete(
            self,
            prompt: str,
            *,
            system_prompt: str | None = None,
            model: str | None = None,
            temperature: float = 0.0,
        ) -> str:
            raise TimeoutError("Request timed out after 120s")

    cit = Citation(
        citation_id="cit_1",
        doc_id="aapl_2023_10k",
        filename="AAPL_FY2023_10K.pdf",
        company="Apple Inc.",
        fiscal_year=2023,
        page=31,
        section="Item 8",
        source_type="table",
        confidence="EXTRACTED",
        unit_scale="millions",
        quote="Total net sales | $ 383,285 | $ 394,328",
        bbox=[72.0, 210.5, 540.2, 248.0],
    )
    ev = EvidenceChunk(
        chunk_id="aapl_2023_10k_p31_t1",
        doc_id="aapl_2023_10k",
        page=31,
        source_type="table",
        confidence="EXTRACTED",
        unit_scale="millions",
        content="Total net sales | $ 383,285 | $ 394,328",
    )
    check = verify_stage2_entailment("Sales were $383,285 million.", [cit], [ev], _TimeoutLLM())
    assert check.stage == "entailment"
    assert check.check_name == "claim_support"
    assert check.passed is False
    assert "timed out" in check.detail


def test_stray_step_id_placeholder_stripped_when_math_trace_empty(tmp_path: Path) -> None:
    store = _seed_apple_store(tmp_path)
    llm = FakeLLMClient(
        [
            json.dumps(
                {
                    "answer": "Apple's total net sales were $383,285 million {{step_id}} [cit_1].",
                    "citations": [
                        {
                            "chunk_id": "aapl_2023_10k_p31_t1",
                            "quote": "Total net sales | $ 383,285 | $ 394,328",
                        }
                    ],
                    "math_calls": [],
                }
            ),
            json.dumps({"supported": True, "reason": "Exact figure matches table."}),
        ]
    )

    resp = AuditOrchestrator(store=store, llm_client=llm).run(
        QueryRequest(
            question="What were Apple's total net sales in FY2023?",
            filters=QueryFilters(company="Apple Inc.", fiscal_years=[2023]),
        )
    )
    assert resp.verdict == "VERIFIED"
    assert "{{step_id}}" not in resp.answer
    assert resp.answer == "Apple's total net sales were $383,285 million [cit_1]."


def test_llm_timeout_in_orchestrator_abstains_cleanly(tmp_path: Path) -> None:
    store = _seed_apple_store(tmp_path)

    class _TimeoutLLM:
        settings = FakeSettings()

        def complete(
            self,
            prompt: str,
            *,
            system_prompt: str | None = None,
            model: str | None = None,
            temperature: float = 0.0,
        ) -> str:
            raise TimeoutError("APITimeoutError: request timed out")

    resp = AuditOrchestrator(store=store, llm_client=_TimeoutLLM(), max_repair_attempts=1).run(
        QueryRequest(
            question="What were Apple's total net sales in FY2023?",
            filters=QueryFilters(company="Apple Inc.", fiscal_years=[2023]),
        )
    )
    assert resp.verdict == "ABSTAINED"
    assert resp.answer == ABSTENTION_ANSWER
    assert resp.verification.passed is False
    assert resp.abstention_reason is not None
    assert "llm_error" in resp.abstention_reason
    assert any(c.check_name == "llm_error" and not c.passed for c in resp.verification.checks)


def test_chained_math_steps_pass_prior_results_to_later_steps(tmp_path: Path) -> None:
    store = _seed_apple_store(tmp_path)
    llm = FakeLLMClient(
        [
            json.dumps(
                {
                    "answer": "Net sales difference is {{math_1}} million, giving a {{math_2}} change [cit_1].",
                    "citations": [
                        {
                            "chunk_id": "aapl_2023_10k_p31_t1",
                            "quote": "| Total net sales | $383,285 | $394,328 |",
                        }
                    ],
                    "math_calls": [
                        {
                            "step_id": "math_1",
                            "description": "Revenue difference",
                            "expression": "383285 - 394328",
                            "inputs": {},
                            "unit": "millions",
                        },
                        {
                            "step_id": "math_2",
                            "description": "Percent change using math_1",
                            "expression": "round(math_1 / 394328 * 100, 2)",
                            "inputs": {},
                            "unit": "%",
                        },
                    ],
                }
            ),
            '{"supported": true, "reason": "Supported by cited table and verified sandbox math."}',
        ]
    )

    resp = AuditOrchestrator(store=store, llm_client=llm).run(
        QueryRequest(
            question="What was Apple's total net sales change in FY2023 vs FY2022?",
            filters=QueryFilters(company="Apple Inc.", fiscal_years=[2023]),
        )
    )
    assert resp.verdict == "VERIFIED"
    assert len(resp.math_trace) == 2
    assert resp.math_trace[0].result == -11043.0
    assert resp.math_trace[1].result == -2.8
    assert "-2.80%" in resp.answer


def test_unwrap_expr_placeholders_allows_chained_math_and_rejects_sets(tmp_path: Path) -> None:
    store = _seed_apple_store(tmp_path / "ok")
    llm = FakeLLMClient(
        [
            json.dumps(
                {
                    "answer": "Computed metric is {{math_3}} days [cit_1].",
                    "citations": [
                        {
                            "chunk_id": "aapl_2023_10k_p31_t1",
                            "quote": "Total net sales | $ 383,285 | $ 394,328",
                        }
                    ],
                    "math_calls": [
                        {
                            "step_id": "math_1",
                            "description": "Difference",
                            "expression": "394328 - 383285",
                            "inputs": {},
                            "unit": "millions",
                        },
                        {
                            "step_id": "math_2",
                            "description": "Average sales",
                            "expression": "(394328 + 383285) / 2",
                            "inputs": {},
                            "unit": "millions",
                        },
                        {
                            "step_id": "math_3",
                            "description": "Chained formula with double-brace placeholders",
                            "expression": "round(365 * {{math_1}} / (383285 + {{math_2}}), 2)",
                            "inputs": {},
                            "unit": "days",
                        },
                    ],
                }
            ),
            json.dumps({"supported": True, "reason": "Verified math trace matches table."}),
        ]
    )

    resp = AuditOrchestrator(store=store, llm_client=llm).run(
        QueryRequest(
            question="Compute the chained metric for Apple total net sales.",
            filters=QueryFilters(company="Apple Inc.", fiscal_years=[2023]),
        )
    )
    assert resp.verdict == "VERIFIED", resp.abstention_reason
    assert len(resp.math_trace) == 3
    assert resp.math_trace[0].result == 11043.0
    assert resp.math_trace[1].result == (394328.0 + 383285.0) / 2.0
    assert resp.math_trace[2].result == round(365 * 11043.0 / (383285 + (394328.0 + 383285.0) / 2.0), 2)

    # Actual set literals and single-brace sets must STILL be rejected by the AST sandbox.
    for bad_expr in ("{1, 2}", "set([1, 2])", "{math_1}"):
        bad_llm = FakeLLMClient(
            [
                json.dumps(
                    {
                        "answer": "Computed value is {{math_1}} [cit_1].",
                        "citations": [
                            {
                                "chunk_id": "aapl_2023_10k_p31_t1",
                                "quote": "Total net sales | $ 383,285 | $ 394,328",
                            }
                        ],
                        "math_calls": [
                            {
                                "step_id": "math_1",
                                "description": "Disallowed set expression",
                                "expression": bad_expr,
                                "inputs": {},
                                "unit": "",
                            }
                        ],
                    }
                )
            ]
        )
        bad_resp = AuditOrchestrator(store=store, llm_client=bad_llm, max_repair_attempts=1).run(
            QueryRequest(
                question="Compute set for Apple total net sales.",
                filters=QueryFilters(company="Apple Inc.", fiscal_years=[2023]),
            )
        )
        assert bad_resp.verdict == "ABSTAINED", f"Expected ABSTAINED for {bad_expr!r}"
        assert bad_resp.abstention_reason is not None and "sandbox" in bad_resp.abstention_reason.lower()
        assert len(bad_llm.prompts) == 1  # SandboxSecurityError is never retried


def test_short_chunk_handles_and_verbatim_quote_chunk_resolution(tmp_path: Path) -> None:
    store = _seed_apple_store(tmp_path, include_note_14_ref=True)
    # 1. Verify _format_evidence_chunks prepends C1, C2 handles
    chunks = store.search_bm25(
        "Total net sales Note 14 Debt",
        company="Apple Inc.",
        fiscal_years=[2023],
        limit=8,
    )
    assert len(chunks) >= 2
    formatted = _format_evidence_chunks(chunks)
    assert f"[C1 | chunk_id={chunks[0]['chunk_id']} |" in formatted
    assert f"[C2 | chunk_id={chunks[1]['chunk_id']} |" in formatted

    # 2. Citing lowercase handle "c1" resolves cleanly to chunks[0]
    def fixed_retriever(query: str, **kwargs: Any) -> list[dict[str, Any]]:
        by_id = {c["chunk_id"]: c for c in chunks}
        return [by_id["aapl_2023_10k_p31_t1"], by_id["aapl_2023_10k_p58_n14"]]

    llm_handle = FakeLLMClient(
        [
            json.dumps(
                {
                    "answer": "Apple's total net sales were $383,285 million in FY2023 [cit_1].",
                    "citations": [
                        {
                            "chunk_id": "c1",
                            "quote": "Total net sales | $ 383,285 | $ 394,328",
                        }
                    ],
                    "math_calls": [],
                }
            ),
            json.dumps({"supported": True, "reason": "Matches table."}),
        ]
    )
    resp_handle = AuditOrchestrator(
        store=store, llm_client=llm_handle, retriever_fn=fixed_retriever, max_hops=1
    ).run(
        QueryRequest(
            question="What were Apple's total net sales in FY2023?",
            filters=QueryFilters(company="Apple Inc.", fiscal_years=[2023]),
        )
    )
    assert resp_handle.verdict == "VERIFIED"
    assert "[C1 | chunk_id=aapl_2023_10k_p31_t1 |" in llm_handle.prompts[0]
    assert "[C2 | chunk_id=aapl_2023_10k_p58_n14 |" in llm_handle.prompts[0]
    assert resp_handle.citations[0].doc_id == "aapl_2023_10k"
    assert resp_handle.citations[0].page == 31

    # 3. Citing wrong valid retrieved chunk (C1) when verbatim quote (>=8 chars) lives in C2
    llm_neighbor = FakeLLMClient(
        [
            json.dumps(
                {
                    "answer": "Term debt principal maturing in FY2024 was $9,822 million [cit_1].",
                    "citations": [
                        {
                            "chunk_id": "C1",
                            "quote": "Total term debt principal maturing in FY2024 was $9,822 million.",
                        }
                    ],
                    "math_calls": [],
                }
            ),
            json.dumps({"supported": True, "reason": "Matches Note 14 verbatim."}),
        ]
    )
    resp_neighbor = AuditOrchestrator(
        store=store, llm_client=llm_neighbor, retriever_fn=fixed_retriever, max_hops=1
    ).run(
        QueryRequest(
            question="What term debt matures in FY2024?",
            filters=QueryFilters(company="Apple Inc.", fiscal_years=[2023]),
        )
    )
    assert resp_neighbor.verdict == "VERIFIED"
    assert resp_neighbor.citations[0].page == 58
    assert resp_neighbor.citations[0].source_type == "text"
    assert resp_neighbor.citations[0].bbox == [72.0, 120.0, 540.0, 260.0]

    # 4. Quote present in NO retrieved chunk keeps original chunk and fails Stage-1 closed
    llm_missing_quote = FakeLLMClient(
        [
            json.dumps(
                {
                    "answer": "Term debt principal maturing in FY2024 was $9,822 million [cit_1].",
                    "citations": [
                        {
                            "chunk_id": "C1",
                            "quote": "Completely fabricated quote not anywhere in filing.",
                        }
                    ],
                    "math_calls": [],
                }
            )
        ]
    )
    resp_missing = AuditOrchestrator(
        store=store,
        llm_client=llm_missing_quote,
        retriever_fn=fixed_retriever,
        max_hops=1,
        max_repair_attempts=0,
    ).run(
        QueryRequest(
            question="What term debt matures in FY2024?",
            filters=QueryFilters(company="Apple Inc.", fiscal_years=[2023]),
        )
    )
    assert resp_missing.verdict == "ABSTAINED"
    assert resp_missing.abstention_reason is not None
    assert "citation_existence" in resp_missing.abstention_reason

    # 5. Short quote (< 8 chars) does NOT auto-resolve to another chunk
    llm_short_quote = FakeLLMClient(
        [
            json.dumps(
                {
                    "answer": "Term debt principal maturing in FY2024 was $9,822 million [cit_1].",
                    "citations": [
                        {
                            "chunk_id": "C1",
                            "quote": "$9,822",
                        }
                    ],
                    "math_calls": [],
                }
            )
        ]
    )
    resp_short = AuditOrchestrator(
        store=store,
        llm_client=llm_short_quote,
        retriever_fn=fixed_retriever,
        max_hops=1,
        max_repair_attempts=0,
    ).run(
        QueryRequest(
            question="What term debt matures in FY2024?",
            filters=QueryFilters(company="Apple Inc.", fiscal_years=[2023]),
        )
    )
    assert resp_short.verdict == "ABSTAINED"
    assert resp_short.abstention_reason is not None
    assert "citation_existence" in resp_short.abstention_reason


def test_unknown_chunk_id_abstains_even_if_quote_exists(tmp_path: Path) -> None:
    store = _seed_apple_store(tmp_path)
    llm = FakeLLMClient(
        [
            json.dumps(
                {
                    "answer": "Apple's total net sales were $383,285 million in FY2023 [cit_1].",
                    "citations": [
                        {
                            "chunk_id": "aapl_2023_10k_p99_fake",
                            "quote": "Total net sales | $ 383,285 | $ 394,328",
                        }
                    ],
                    "math_calls": [],
                }
            )
        ]
    )
    resp = AuditOrchestrator(store=store, llm_client=llm, max_repair_attempts=0).run(
        QueryRequest(
            question="What were Apple's total net sales in FY2023?",
            filters=QueryFilters(company="Apple Inc.", fiscal_years=[2023]),
        )
    )
    assert resp.verdict == "ABSTAINED"
    assert resp.abstention_reason is not None
    assert "unknown chunk_id" in resp.abstention_reason
    assert "aapl_2023_10k_p99_fake" in resp.abstention_reason
    assert any(
        c.check_name == "citation_existence" and not c.passed for c in resp.verification.checks
    )


def test_self_refusal_answer_promoted_to_abstained(tmp_path: Path) -> None:
    store = AuditStore(tmp_path / "pep_refusal.db")
    store.upsert_document(
        doc={
            "doc_id": "pep_2022_10k",
            "filename": "PEPSICO_2022_10K.pdf",
            "company": "PepsiCo",
            "ticker": "PEP",
            "fiscal_year": 2022,
            "doc_type": "10-K",
            "page_count": 120,
            "page_dims": {"62": [612.0, 792.0]},
        },
        toc_nodes=[],
        chunks=[
            {
                "chunk_id": "pep_2022_p62_txt1",
                "page": 62,
                "section": "Item 3 — Legal Proceedings",
                "source_type": "text",
                "confidence": "EXTRACTED",
                "bbox": [0.0, 0.0, 500.0, 200.0],
                "unit_scale": "millions",
                "content": (
                    "Management believes that pending legal proceedings will not have "
                    "a material adverse effect on our financial condition."
                ),
                "summary": "Legal proceedings materiality disclosure.",
            }
        ],
        tables=[],
    )
    pep_chunks = store.search_bm25(
        "pending legal proceedings material adverse effect",
        company="PepsiCo",
        fiscal_years=[2022],
        limit=8,
    )
    assert len(pep_chunks) == 1

    refusal_answers = [
        "PepsiCo's revenue breakdown for Jordan in FY2022 is not disclosed in the provided evidence chunks.[cit_1]",
        "The requested metric is not disclosed in the evidence [cit_1].",
        "Revenue for Jordan is not provided in the provided chunks [cit_1].",
        "Segment data is not available in the provided filing [cit_1].",
        "The filing does not disclose PepsiCo's revenue for Jordan [cit_1].",
        "There is insufficient verified evidence to answer [cit_1].",
        "This figure cannot be determined from the provided evidence [cit_1].",
    ]
    for refusal_text in refusal_answers:
        llm = FakeLLMClient(
            [
                json.dumps(
                    {
                        "answer": refusal_text,
                        "citations": [
                            {
                                "chunk_id": "pep_2022_p62_txt1",
                                "quote": "pending legal proceedings will not have a material adverse effect",
                            }
                        ],
                        "math_calls": [],
                    }
                )
            ]
        )
        resp = AuditOrchestrator(
            store=store,
            llm_client=llm,
            retriever_fn=lambda query, **kwargs: pep_chunks,
            max_repair_attempts=1,
        ).run(
            QueryRequest(
                question="What was PepsiCo's revenue breakdown for Jordan?",
                filters=QueryFilters(company="PepsiCo", fiscal_years=[2022]),
            )
        )
        assert resp.verdict == "ABSTAINED", f"Expected ABSTAINED for {refusal_text!r}"
        assert resp.abstention_reason == refusal_text
        assert resp.answer == ABSTENTION_ANSWER
        assert any(
            c.stage == "deterministic"
            and c.check_name == "evidence_coverage"
            and c.passed is False
            and c.detail == refusal_text
            for c in resp.verification.checks
        )
        assert len(llm.prompts) == 1  # No Stage-2 call or repair retry

    # Substantive negative answer must NOT be falsely promoted to ABSTAINED
    for valid_answer in (
        "No, PepsiCo states legal proceedings will not have a material adverse effect [cit_1].",
        "The filing does not disclose a separate figure and states there is no material adverse effect [cit_1].",
    ):
        llm_ok = FakeLLMClient(
            [
                json.dumps(
                    {
                        "answer": valid_answer,
                        "citations": [
                            {
                                "chunk_id": "pep_2022_p62_txt1",
                                "quote": "pending legal proceedings will not have a material adverse effect",
                            }
                        ],
                        "math_calls": [],
                    }
                ),
                json.dumps({"supported": True, "reason": "Matches filing text."}),
            ]
        )
        resp_ok = AuditOrchestrator(
            store=store,
            llm_client=llm_ok,
            retriever_fn=lambda query, **kwargs: pep_chunks,
        ).run(
            QueryRequest(
                question="Are legal proceedings expected to have a material adverse effect?",
                filters=QueryFilters(company="PepsiCo", fiscal_years=[2022]),
            )
        )
        assert resp_ok.verdict == "VERIFIED", f"Unexpectedly abstained for {valid_answer!r}"

    # Non-empty math_trace must NOT trigger self-refusal promotion
    llm_math = FakeLLMClient(
        [
            json.dumps(
                {
                    "answer": (
                        "Total is {{math_1}}, although the Jordan breakdown "
                        "is not disclosed in the provided evidence [cit_1]."
                    ),
                    "citations": [
                        {
                            "chunk_id": "pep_2022_p62_txt1",
                            "quote": "pending legal proceedings will not have a material adverse effect",
                        }
                    ],
                    "math_calls": [
                        {
                            "step_id": "math_1",
                            "description": "Computed total",
                            "expression": "10 + 2",
                            "inputs": {},
                            "unit": "millions",
                        }
                    ],
                }
            ),
            json.dumps({"supported": True, "reason": "Supported math and disclosure."}),
        ]
    )
    resp_math = AuditOrchestrator(
        store=store,
        llm_client=llm_math,
        retriever_fn=lambda query, **kwargs: pep_chunks,
    ).run(
        QueryRequest(
            question="What is the total and Jordan breakdown?",
            filters=QueryFilters(company="PepsiCo", fiscal_years=[2022]),
        )
    )
    assert resp_math.verdict == "VERIFIED"


def test_repair_prompt_includes_strong_anti_mental_math_guidance(tmp_path: Path) -> None:
    store = _seed_apple_store(tmp_path)
    llm = FakeLLMClient(
        [
            json.dumps(
                {
                    "answer": "The combined revenue was $777,613 million [cit_1].",
                    "citations": [
                        {
                            "chunk_id": "aapl_2023_10k_p31_t1",
                            "quote": "Total net sales | $ 383,285 | $ 394,328",
                        }
                    ],
                    "math_calls": [],
                }
            ),
            json.dumps(
                {
                    "answer": "The combined revenue was {{math_1}} million [cit_1].",
                    "citations": [
                        {
                            "chunk_id": "aapl_2023_10k_p31_t1",
                            "quote": "Total net sales | $ 383,285 | $ 394,328",
                        }
                    ],
                    "math_calls": [
                        {
                            "step_id": "math_1",
                            "description": "Sum FY2023 and FY2022 net sales",
                            "expression": "383285 + 394328",
                            "inputs": {},
                            "unit": "millions",
                        }
                    ],
                }
            ),
            json.dumps({"supported": True, "reason": "Matches table and verified math."}),
        ]
    )
    resp = AuditOrchestrator(store=store, llm_client=llm, max_repair_attempts=1).run(
        QueryRequest(
            question="What was the combined FY2023 and FY2022 revenue?",
            filters=QueryFilters(company="Apple Inc.", fiscal_years=[2023]),
        )
    )
    assert resp.verdict == "VERIFIED"
    repair_prompt = llm.prompts[1]
    assert (
        "DO NOT compute numbers in your head or write unverified totals/percentages in answer. "
        "Put the arithmetic formula using raw numbers from the evidence inside math_calls "
        "(e.g. expression: '11512 + 2763 - 5207') and reference {{math_1}} in answer."
        in repair_prompt
    )


def test_stage2_entailment_sec_materiality_calibration() -> None:
    expected_sentence = (
        "Standard SEC materiality disclosures—such as management stating that litigation "
        "or legal proceedings will not have a material adverse effect—strictly entail a "
        "'No material ongoing legal battles' conclusion."
    )
    assert expected_sentence in _ENTAILMENT_SYSTEM_PROMPT
    assert "Do not allow speculation, outside knowledge, or unsupported causal claims." in (
        _ENTAILMENT_SYSTEM_PROMPT
    )

    recorded_system_prompts: list[str | None] = []

    class _CapturingLLM:
        def complete(
            self,
            prompt: str,
            *,
            system_prompt: str | None = None,
            temperature: float = 0.0,
            json_mode: bool = False,
        ) -> str:
            recorded_system_prompts.append(system_prompt)
            return json.dumps(
                {
                    "supported": True,
                    "reason": (
                        "Item 3 states legal proceedings will not have a material adverse effect, "
                        "which strictly entails no material ongoing legal battles."
                    ),
                }
            )

    cit = Citation(
        citation_id="cit_1",
        doc_id="pep_2022_10k",
        filename="PEPSICO_2022_10K.pdf",
        company="PepsiCo",
        fiscal_year=2022,
        page=62,
        section="Item 3 — Legal Proceedings",
        source_type="text",
        confidence="EXTRACTED",
        unit_scale="unknown",
        quote="will not have a material adverse effect on our financial condition",
        bbox=[72.0, 120.0, 540.0, 260.0],
    )
    ev = EvidenceChunk(
        chunk_id="pep_2022_p62_txt1",
        doc_id="pep_2022_10k",
        page=62,
        source_type="text",
        confidence="EXTRACTED",
        unit_scale="unknown",
        content=(
            "Item 3. Legal Proceedings. Management believes that pending litigation and legal "
            "proceedings will not have a material adverse effect on our financial condition, "
            "results of operations or cash flows."
        ),
    )

    check = verify_stage2_entailment(
        answer="No material ongoing legal battles [cit_1].",
        citations=[cit],
        evidence=[ev],
        llm_client=_CapturingLLM(),
        question="Does PepsiCo have any material ongoing legal battles in FY2022?",
    )
    assert check.stage == "entailment"
    assert check.check_name == "claim_support"
    assert check.passed is True
    assert recorded_system_prompts == [_ENTAILMENT_SYSTEM_PROMPT]


def _seed_3m_borderless_store(tmp_path: Path) -> AuditStore:
    store = AuditStore(tmp_path / "mmm.db")
    content = (
        "Consolidated Balance Sheet\n"
        "Property, plant and equipment — net\n"
        " \n"
        " 8,738 \n"
        " 8,866\n"
        "Goodwill\n"
        " 10,051 \n"
        " 10,513"
    )
    store.upsert_document(
        doc={
            "doc_id": "mmm_2018_10k",
            "filename": "3M_FY2018_10K.pdf",
            "company": "3M Company",
            "ticker": "MMM",
            "fiscal_year": 2018,
            "doc_type": "10-K",
            "page_count": 120,
            "page_dims": {"58": [612.0, 792.0]},
        },
        toc_nodes=[],
        chunks=[
            {
                "chunk_id": "mmm_2018_10k_p58_bs",
                "page": 58,
                "section": "Item 8 — Consolidated Balance Sheet",
                "source_type": "text",
                "confidence": "EXTRACTED",
                "bbox": [54.0, 140.0, 558.0, 420.0],
                "unit_scale": "millions",
                "content": content,
                "summary": "Consolidated balance sheet excerpt including PP&E net.",
            }
        ],
        tables=[],
    )
    return store


def test_indexed_line_citations_resolve_verbatim_quotes_and_borderless_3m_rows(
    tmp_path: Path,
) -> None:
    from auditproof.engine.orchestrator import _format_indexed_evidence_chunks

    store = _seed_3m_borderless_store(tmp_path)
    chunks = store.search_bm25(
        "Property plant and equipment",
        company="3M Company",
        fiscal_years=[2018],
        limit=8,
    )
    assert len(chunks) == 1
    raw_content = chunks[0]["content"]

    formatted, lines_by_id = _format_indexed_evidence_chunks(chunks)
    assert "[C1 | chunk_id=mmm_2018_10k_p58_bs |" in formatted

    # Label line + following numeric lines must be grouped into ONE [L#] line
    ppe_line_id = None
    for lid, (cid, exact_slice) in lines_by_id.items():
        assert cid == "mmm_2018_10k_p58_bs"
        assert exact_slice in raw_content  # ALWAYS exact contiguous verbatim substring
        if "Property, plant and equipment" in exact_slice:
            ppe_line_id = lid
            assert "8,738" in exact_slice
            assert "8,866" in exact_slice
    assert ppe_line_id is not None
    assert f"[{ppe_line_id}] Property, plant and equipment — net 8,738 8,866" in formatted

    # LLM cites using ONLY top-level line_ids and inline [L#] marker
    llm = FakeLLMClient(
        [
            json.dumps(
                {
                    "answer": f"3M's FY2018 net PP&E was $8,738 million [{ppe_line_id}].",
                    "line_ids": [ppe_line_id],
                    "math_calls": [],
                }
            ),
            json.dumps({"supported": True, "reason": "Matches balance sheet PP&E net."}),
        ]
    )
    resp = AuditOrchestrator(store=store, llm_client=llm).run(
        QueryRequest(
            question="What was 3M's net PP&E in FY2018?",
            filters=QueryFilters(company="3M Company", fiscal_years=[2018]),
        )
    )
    assert resp.verdict == "VERIFIED", resp.abstention_reason
    assert "[cit_1]" in resp.answer
    assert f"[{ppe_line_id}]" not in resp.answer
    assert len(resp.citations) == 1
    assert resp.citations[0].citation_id == "cit_1"
    assert resp.citations[0].page == 58
    assert resp.citations[0].bbox == [54.0, 140.0, 558.0, 420.0]
    assert "8,738" in resp.citations[0].quote
    assert resp.citations[0].quote in raw_content


def test_unknown_line_id_fails_closed_as_abstained(tmp_path: Path) -> None:
    store = _seed_3m_borderless_store(tmp_path)
    llm = FakeLLMClient(
        [
            json.dumps(
                {
                    "answer": "3M's FY2018 net PP&E was $8,738 million [L999].",
                    "line_ids": ["L999"],
                    "math_calls": [],
                }
            )
        ]
    )
    resp = AuditOrchestrator(store=store, llm_client=llm, max_repair_attempts=0).run(
        QueryRequest(
            question="What was 3M's net PP&E in FY2018?",
            filters=QueryFilters(company="3M Company", fiscal_years=[2018]),
        )
    )
    assert resp.verdict == "ABSTAINED"
    assert resp.answer == ABSTENTION_ANSWER
    assert resp.verification.passed is False
    assert resp.abstention_reason is not None
    assert "L999" in resp.abstention_reason
    assert any(
        c.check_name == "citation_existence" and not c.passed for c in resp.verification.checks
    )


def test_chart_vlm_line_id_still_blocked_by_chart_honesty(tmp_path: Path) -> None:
    chart_store = AuditStore(tmp_path / "chart_lid.db")
    chart_store.upsert_document(
        doc={
            "doc_id": "aapl_2023_chart",
            "filename": "AAPL_2023.pdf",
            "company": "Apple Inc.",
            "ticker": "AAPL",
            "fiscal_year": 2023,
            "doc_type": "10-K",
            "page_count": 10,
        },
        toc_nodes=[],
        chunks=[
            {
                "chunk_id": "chart_p5",
                "page": 5,
                "section": "MD&A",
                "source_type": "chart_vlm",
                "confidence": "INFERRED",
                "bbox": [0.0, 0.0, 100.0, 100.0],
                "unit_scale": "millions",
                "content": "Bar chart showing revenue approximately $383,000 million.",
                "summary": "VLM revenue chart",
            }
        ],
        tables=[],
    )
    llm = FakeLLMClient(
        [
            json.dumps(
                {
                    "answer": "Revenue was $383,000 million [L1].",
                    "line_ids": ["L1"],
                    "math_calls": [],
                }
            )
        ]
    )
    resp = AuditOrchestrator(store=chart_store, llm_client=llm, max_repair_attempts=1).run(
        QueryRequest(
            question="What was FY2023 revenue?",
            filters=QueryFilters(company="Apple Inc.", fiscal_years=[2023]),
        )
    )
    assert resp.verdict == "ABSTAINED"
    assert resp.abstention_reason is not None and "chart_honesty" in resp.abstention_reason
    assert len(llm.prompts) == 1  # Never retried on chart_honesty failure


def test_line_id_inside_citations_list_and_legacy_quotes_both_work(tmp_path: Path) -> None:
    store = _seed_apple_store(tmp_path)

    # 1. citations: [{"line_id": "l1"}] (lowercase normalized) and inline [l1]
    llm_lid = FakeLLMClient(
        [
            json.dumps(
                {
                    "answer": "Apple's total net sales were $383,285 million in FY2023 [l1].",
                    "citations": [{"line_id": "l1"}],
                    "math_calls": [],
                }
            ),
            json.dumps({"supported": True, "reason": "Matches table row."}),
        ]
    )
    resp_lid = AuditOrchestrator(store=store, llm_client=llm_lid).run(
        QueryRequest(
            question="What were Apple's total net sales in FY2023?",
            filters=QueryFilters(company="Apple Inc.", fiscal_years=[2023]),
        )
    )
    assert resp_lid.verdict == "VERIFIED", resp_lid.abstention_reason
    assert "[cit_1]" in resp_lid.answer
    assert resp_lid.citations[0].quote == "Total net sales | $ 383,285 | $ 394,328"

    # 2. Legacy citations: [{"chunk_id": "...", "quote": "..."}] still works identically
    llm_legacy = FakeLLMClient(
        [
            json.dumps(
                {
                    "answer": "Apple's total net sales were $383,285 million in FY2023 [cit_1].",
                    "citations": [
                        {
                            "chunk_id": "aapl_2023_10k_p31_t1",
                            "quote": "Total net sales | $ 383,285 | $ 394,328",
                        }
                    ],
                    "math_calls": [],
                }
            ),
            json.dumps({"supported": True, "reason": "Matches table row."}),
        ]
    )
    resp_legacy = AuditOrchestrator(store=store, llm_client=llm_legacy).run(
        QueryRequest(
            question="What were Apple's total net sales in FY2023?",
            filters=QueryFilters(company="Apple Inc.", fiscal_years=[2023]),
        )
    )
    assert resp_legacy.verdict == "VERIFIED", resp_legacy.abstention_reason
    assert resp_legacy.citations[0].quote == "Total net sales | $ 383,285 | $ 394,328"


def test_stage2_entailment_user_prompt_contains_materiality_reminder() -> None:
    recorded_user_prompts: list[str] = []

    class _CapturingLLM:
        def complete(
            self,
            prompt: str,
            *,
            system_prompt: str | None = None,
            temperature: float = 0.0,
            json_mode: bool = False,
        ) -> str:
            recorded_user_prompts.append(prompt)
            return json.dumps({"supported": True, "reason": "Entailed by materiality disclosure."})

    cit = Citation(
        citation_id="cit_1",
        doc_id="pep_2022_10k",
        filename="PEPSICO_2022_10K.pdf",
        company="PepsiCo",
        fiscal_year=2022,
        page=62,
        section="Item 3 — Legal Proceedings",
        source_type="text",
        confidence="EXTRACTED",
        unit_scale="unknown",
        quote="will not have a material adverse effect on our financial condition",
        bbox=[72.0, 120.0, 540.0, 260.0],
    )
    ev = EvidenceChunk(
        chunk_id="pep_2022_p62_txt1",
        doc_id="pep_2022_10k",
        page=62,
        source_type="text",
        confidence="EXTRACTED",
        unit_scale="unknown",
        content=(
            "Item 3. Legal Proceedings. Management believes that pending litigation and legal "
            "proceedings will not have a material adverse effect on our financial condition."
        ),
    )

    check = verify_stage2_entailment(
        answer="No material ongoing legal battles [cit_1].",
        citations=[cit],
        evidence=[ev],
        llm_client=_CapturingLLM(),
        question="Does PepsiCo have any material ongoing legal battles in FY2022?",
    )
    assert check.passed is True
    assert len(recorded_user_prompts) == 1
    reminder = (
        "Note: standard SEC disclosures stating legal proceedings will not have a "
        "material adverse effect entail 'No material ongoing legal battles'."
    )
    user_prompt = recorded_user_prompts[0]
    assert reminder in user_prompt
    assert user_prompt.index(reminder) < user_prompt.index("Return JSON ONLY")


def test_orchestrator_passes_question_and_expression_for_dpo_constants(tmp_path: Path) -> None:
    store = AuditStore(tmp_path / "dpo.db")
    store.upsert_document(
        doc={
            "doc_id": "pep_2017_10k",
            "filename": "PEPSICO_2017_10K.pdf",
            "company": "PepsiCo",
            "ticker": "PEP",
            "fiscal_year": 2017,
            "doc_type": "10-K",
            "page_count": 120,
            "page_dims": {"55": [612.0, 792.0]},
        },
        toc_nodes=[],
        chunks=[
            {
                "chunk_id": "pep_2017_p55_t1",
                "page": 55,
                "section": "Item 8 — Working Capital",
                "source_type": "table",
                "confidence": "EXTRACTED",
                "bbox": [0.0, 0.0, 500.0, 200.0],
                "unit_scale": "millions",
                "content": (
                    "| Accounts payable | 6,727 | 6,158 |\n"
                    "| Cost of sales | 28,796 | 28,209 |"
                ),
                "summary": "Accounts payable and cost of sales for FY2017 and FY2016.",
            }
        ],
        tables=[],
    )
    llm = FakeLLMClient(
        [
            json.dumps(
                {
                    "answer": (
                        "Using a 365-day year and the 2-year average of Accounts Payable, "
                        "DPO was {{math_1}} days [L1]."
                    ),
                    "line_ids": ["L1"],
                    "math_calls": [
                        {
                            "step_id": "math_1",
                            "description": "Compute FY2017 DPO using 2-year average AP",
                            "expression": "round(365 * ((6158 + 6727) / 2) / 28796, 2)",
                            "inputs": {},
                            "unit": "days",
                        }
                    ],
                }
            ),
            json.dumps({"supported": True, "reason": "Matches table and verified DPO formula."}),
        ]
    )

    resp = AuditOrchestrator(store=store, llm_client=llm).run(
        QueryRequest(
            question="DPO is defined as: 365 * ((ap_16 + ap_17) / 2) / cost_of_sales. Compute FY2017 DPO.",
            filters=QueryFilters(company="PepsiCo", fiscal_years=[2017]),
        )
    )
    assert resp.verdict == "VERIFIED", resp.abstention_reason
    assert len(resp.math_trace) == 1
    assert resp.math_trace[0].result == round(365 * ((6158 + 6727) / 2) / 28796, 2)


def test_orchestrator_verifies_ratio_step_expressed_as_percent_and_rejects_fabricated(
    tmp_path: Path,
) -> None:
    store = _seed_apple_store(tmp_path)
    llm_ok = FakeLLMClient(
        [
            json.dumps(
                {
                    "answer": "FY2023 net sales were 97.20% of FY2022 net sales [cit_1].",
                    "citations": [
                        {
                            "chunk_id": "aapl_2023_10k_p31_t1",
                            "quote": "Total net sales | $ 383,285 | $ 394,328",
                        }
                    ],
                    "math_calls": [
                        {
                            "step_id": "math_1",
                            "description": "Compute ratio",
                            "expression": "round(ratio(383285, 394328), 4)",
                            "inputs": {},
                            "unit": "",
                        }
                    ],
                }
            ),
            json.dumps({"supported": True, "reason": "Verified ratio expressed as percentage."}),
        ]
    )
    resp_ok = AuditOrchestrator(store=store, llm_client=llm_ok).run(
        QueryRequest(
            question="What is the total net sales ratio?",
            filters=QueryFilters(company="Apple Inc.", fiscal_years=[2023]),
        )
    )
    assert resp_ok.verdict == "VERIFIED", resp_ok.abstention_reason

    llm_fab = FakeLLMClient(
        [
            json.dumps(
                {
                    "answer": "Computed value was 906 million based on net sales of $383,285 million [cit_1].",
                    "citations": [
                        {
                            "chunk_id": "aapl_2023_10k_p31_t1",
                            "quote": "Total net sales | $ 383,285 | $ 394,328",
                        }
                    ],
                    "math_calls": [
                        {
                            "step_id": "math_1",
                            "description": "Compute EBITDA",
                            "expression": "11512 + 2763 - 5207",
                            "inputs": {},
                            "unit": "millions",
                        }
                    ],
                }
            )
        ]
    )
    resp_fab = AuditOrchestrator(store=store, llm_client=llm_fab, max_repair_attempts=0).run(
        QueryRequest(
            question="What is the EBITDA based on total net sales?",
            filters=QueryFilters(company="Apple Inc.", fiscal_years=[2023]),
        )
    )
    assert resp_fab.verdict == "ABSTAINED"
    assert resp_fab.abstention_reason is not None
    assert "numeric_grounding" in resp_fab.abstention_reason


def test_system_prompt_requires_math_calls_for_every_derived_figure() -> None:
    prompt_lower = _ORCHESTRATOR_SYSTEM_PROMPT.lower()
    assert "ebitda" in prompt_lower
    assert "derived figure" in prompt_lower
    assert "{{math_1}}" in _ORCHESTRATOR_SYSTEM_PROMPT
    assert "math_calls" in _ORCHESTRATOR_SYSTEM_PROMPT


def test_expanded_self_refusal_patterns_promoted_to_abstained(tmp_path: Path) -> None:
    store = _seed_apple_store(tmp_path)
    chunks = store.search_bm25(
        "Total net sales",
        company="Apple Inc.",
        fiscal_years=[2023],
        limit=8,
    )
    assert len(chunks) == 1

    refusal_answers = [
        "The evidence does not provide specific revenue breakdown for the country of Jordan in FY2019. [cit_1]",
        "The evidence does not provide specific information about AMD's total revenue generated in Iceland during Q4 FY2022. [cit_1]",
        "The evidence does not provide information about Boeing's total operating income attributable exclusively to Estonia in FY2022. [cit_1]",
        "The provided chunks do not contain segment data for this geography. [cit_1]",
        "The filing does not contain the requested figure. [cit_1]",
        "The excerpt does not mention any foreign sales breakdown. [cit_1]",
        "The excerpt does not report quarterly figures. [cit_1]",
        "The table does not include R&D by country. [cit_1]",
        "The documents do not provide that disclosure. [cit_1]",
        "That figure is not explicitly provided in the filing. [cit_1]",
        "This breakdown is not reported in the provided evidence. [cit_1]",
        "There is no specific information on that region. [cit_1]",
        "There is no breakdown by product line. [cit_1]",
        "The filing has no information regarding that subsidiary. [cit_1]",
        "We are unable to determine the exact amount from the text. [cit_1]",
        "This figure cannot be determined from the filing. [cit_1]",
    ]
    for refusal_text in refusal_answers:
        llm = FakeLLMClient(
            [
                json.dumps(
                    {
                        "answer": refusal_text,
                        "citations": [
                            {
                                "chunk_id": "aapl_2023_10k_p31_t1",
                                "quote": "Total net sales | $ 383,285 | $ 394,328",
                            }
                        ],
                        "math_calls": [],
                    }
                )
            ]
        )
        resp = AuditOrchestrator(
            store=store,
            llm_client=llm,
            retriever_fn=lambda query, **kwargs: chunks,
            max_repair_attempts=1,
        ).run(
            QueryRequest(
                question="What was revenue for that geography?",
                filters=QueryFilters(company="Apple Inc.", fiscal_years=[2023]),
            )
        )
        assert resp.verdict == "ABSTAINED", f"Expected ABSTAINED for {refusal_text!r}"
        assert resp.abstention_reason == refusal_text
        assert resp.answer == ABSTENTION_ANSWER
        assert any(
            c.stage == "deterministic"
            and c.check_name == "evidence_coverage"
            and c.passed is False
            and c.detail == refusal_text
            for c in resp.verification.checks
        )
        assert len(llm.prompts) == 1


def test_legitimate_negative_answers_not_falsely_promoted_to_abstained(tmp_path: Path) -> None:
    store = AuditStore(tmp_path / "neg.db")
    store.upsert_document(
        doc={
            "doc_id": "test_2023_10k",
            "filename": "TEST_FY2023_10K.pdf",
            "company": "Apple Inc.",
            "ticker": "AAPL",
            "fiscal_year": 2023,
            "doc_type": "10-K",
            "page_count": 80,
            "page_dims": {"31": [612.0, 792.0]},
        },
        toc_nodes=[],
        chunks=[
            {
                "chunk_id": "aapl_2023_10k_p31_t1",
                "page": 31,
                "section": "Item 8 — Consolidated Disclosures",
                "source_type": "table",
                "confidence": "EXTRACTED",
                "bbox": [72.0, 210.5, 540.2, 248.0],
                "unit_scale": "millions",
                "content": "Restructuring costs | $ 0 | Pending claims | 0",
                "summary": "Disclosures confirming zero restructuring costs and claims.",
            }
        ],
        tables=[],
    )
    chunks = store.search_bm25(
        "Restructuring costs",
        company="Apple Inc.",
        fiscal_years=[2023],
        limit=8,
    )
    assert len(chunks) == 1

    valid_negative_answers = [
        "No, management discloses that legal proceedings will not have a material adverse effect [cit_1].",
        "There are none [cit_1].",
        "Performance is not measured through gross margin [cit_1].",
        "The filing does not report any balance because there are no debt securities outstanding [cit_1].",
        "This ratio is not reported because it is not a useful metric for this business [cit_1].",
        "Operating income is not reported because it is not relevant to measure a financial institution [cit_1].",
        "Restructuring costs are not separately provided and were 0 for the period [cit_1].",
        "The disclosures state 0 pending claims [cit_1].",
    ]
    for valid_answer in valid_negative_answers:
        llm = FakeLLMClient(
            [
                json.dumps(
                    {
                        "answer": valid_answer,
                        "citations": [
                            {
                                "chunk_id": "aapl_2023_10k_p31_t1",
                                "quote": "Restructuring costs | $ 0 | Pending claims | 0",
                            }
                        ],
                        "math_calls": [],
                    }
                ),
                json.dumps({"supported": True, "reason": "Matches explicit negative disclosure."}),
            ]
        )
        resp = AuditOrchestrator(
            store=store,
            llm_client=llm,
            retriever_fn=lambda query, **kwargs: chunks,
        ).run(
            QueryRequest(
                question="Is this metric applicable or present?",
                filters=QueryFilters(company="Apple Inc.", fiscal_years=[2023]),
            )
        )
        assert resp.verdict == "VERIFIED", f"Unexpectedly abstained for {valid_answer!r}: {resp.abstention_reason}"


def test_system_prompt_and_repair_guidance_unit_scale_and_math_operands() -> None:
    from auditproof.engine.orchestrator import _build_stage1_repair_guidance
    from auditproof.verifier.deterministic import VerificationCheck

    prompt_lower = _ORCHESTRATOR_SYSTEM_PROMPT.lower()
    assert "unit_scale" in prompt_lower
    assert "381603 / 1000" in _ORCHESTRATOR_SYSTEM_PROMPT or "different unit scale" in prompt_lower
    assert "math_calls" in _ORCHESTRATOR_SYSTEM_PROMPT
    assert "line_ids" in _ORCHESTRATOR_SYSTEM_PROMPT
    assert "all segments" in prompt_lower or "all segments/categories" in prompt_lower

    expected_operand_guidance = (
        "Every numeric operand inside math_calls MUST appear in the [L#] lines you list "
        "in line_ids — cite the exact data rows, not just table headers."
    )
    operand_check = VerificationCheck(
        stage="deterministic",
        check_name="numeric_grounding",
        passed=False,
        detail="Ungrounded math operand(s) in math_1: 12345",
    )
    guidance = _build_stage1_repair_guidance([operand_check], [], {})
    assert expected_operand_guidance in guidance

    generic_check = VerificationCheck(
        stage="deterministic",
        check_name="numeric_grounding",
        passed=False,
        detail="Unverified number in answer: 99999",
    )
    generic_guidance = _build_stage1_repair_guidance([generic_check], [], {})
    assert expected_operand_guidance not in generic_guidance


def test_chained_math_prior_results_not_clobbered_by_placeholder_strings(tmp_path: Path) -> None:
    import pytest

    from auditproof.engine.math_sandbox import SandboxSecurityError, evaluate_math
    from auditproof.engine.orchestrator import _merge_math_inputs

    # Direct unit checks for _merge_math_inputs
    prior = {"math_1": 1000.0}
    assert _merge_math_inputs(prior, {"math_1": "math_1"}) == {"math_1": 1000.0}
    assert _merge_math_inputs(prior, {"prev": "{{math_1}}"}) == {
        "math_1": 1000.0,
        "prev": 1000.0,
    }
    assert _merge_math_inputs(prior, {"math_1": "{{math_1}}"}) == {"math_1": 1000.0}
    assert _merge_math_inputs(prior, {"math_1": "stale_label"}) == {"math_1": 1000.0}

    # Non-prior bad string must pass through and still fail closed in evaluate_math
    merged_bad = _merge_math_inputs(prior, {"bad_var": "not_a_number"})
    assert merged_bad["bad_var"] == "not_a_number"
    with pytest.raises(SandboxSecurityError):
        evaluate_math("6489 / bad_var", merged_bad, step_id="math_2")

    # End-to-end orchestrator check with chained math steps
    store = AuditStore(tmp_path / "chained.db")
    store.upsert_document(
        doc={
            "doc_id": "mmm_2022_10k",
            "filename": "MMM_2022_10K.pdf",
            "company": "3M",
            "ticker": "MMM",
            "fiscal_year": 2022,
            "doc_type": "10-K",
            "page_count": 90,
            "page_dims": {"58": [612.0, 792.0]},
        },
        toc_nodes=[],
        chunks=[
            {
                "chunk_id": "mmm_2022_p58_t1",
                "page": 58,
                "section": "Item 8 — Consolidated Statements",
                "source_type": "table",
                "confidence": "EXTRACTED",
                "bbox": [0.0, 0.0, 500.0, 200.0],
                "unit_scale": "millions",
                "content": (
                    "| Net sales | 6,489 |\n"
                    "| PP&E beginning | 1,200 |\n"
                    "| PP&E ending | 800 |"
                ),
                "summary": "Net sales and PP&E balances.",
            }
        ],
        tables=[],
    )

    llm_ok = FakeLLMClient(
        [
            json.dumps(
                {
                    "answer": "Average PP&E was {{math_1}} million and turnover was {{math_2}}x (also {{math_3}}x) [L1].",
                    "line_ids": ["L1", "L2", "L3"],
                    "math_calls": [
                        {
                            "step_id": "math_1",
                            "description": "Average PP&E",
                            "expression": "(1200 + 800) / 2",
                            "inputs": {},
                            "unit": "millions",
                        },
                        {
                            "step_id": "math_2",
                            "description": "Turnover referencing math_1 by bare name",
                            "expression": "round(6489 / math_1, 4)",
                            "inputs": {"math_1": "math_1"},
                            "unit": "",
                        },
                        {
                            "step_id": "math_3",
                            "description": "Turnover referencing {{math_1}} via alias",
                            "expression": "round(6489 / prev, 4)",
                            "inputs": {"prev": "{{math_1}}"},
                            "unit": "",
                        },
                    ],
                }
            ),
            json.dumps({"supported": True, "reason": "Matches table and chained math steps."}),
        ]
    )
    resp_ok = AuditOrchestrator(store=store, llm_client=llm_ok).run(
        QueryRequest(
            question="What is the net sales to average PP&E ratio?",
            filters=QueryFilters(company="3M", fiscal_years=[2022]),
        )
    )
    assert resp_ok.verdict == "VERIFIED", resp_ok.abstention_reason
    assert len(resp_ok.math_trace) == 3
    assert resp_ok.math_trace[0].result == 1000.0
    assert resp_ok.math_trace[1].result == 6.489
    assert resp_ok.math_trace[2].result == 6.489

    # End-to-end security check: non-prior string input still fails closed
    llm_bad = FakeLLMClient(
        [
            json.dumps(
                {
                    "answer": "Turnover was {{math_2}} [L1].",
                    "line_ids": ["L1"],
                    "math_calls": [
                        {
                            "step_id": "math_1",
                            "description": "Average PP&E",
                            "expression": "(1200 + 800) / 2",
                            "inputs": {},
                            "unit": "millions",
                        },
                        {
                            "step_id": "math_2",
                            "description": "Invalid string input for new variable",
                            "expression": "6489 / bad_var",
                            "inputs": {"bad_var": "not_a_number"},
                            "unit": "",
                        },
                    ],
                }
            )
        ]
    )
    resp_bad = AuditOrchestrator(store=store, llm_client=llm_bad, max_repair_attempts=1).run(
        QueryRequest(
            question="What is the net sales to average PP&E ratio?",
            filters=QueryFilters(company="3M", fiscal_years=[2022]),
        )
    )
    assert resp_bad.verdict == "ABSTAINED"
    assert resp_bad.abstention_reason is not None
    assert "expected numeric input" in resp_bad.abstention_reason.lower()
    assert len(llm_bad.prompts) == 1  # Security error does not retry


def test_is_self_refusal_non_refusal_metric_and_explicitly_outlined_zero() -> None:
    from auditproof.engine.orchestrator import _is_self_refusal_answer

    assert (
        _is_self_refusal_answer(
            "Gross margin is not a standard or useful metric because the company is a financial institution and does not report cost of goods sold.",
            [],
        )
        is False
    )
    assert (
        _is_self_refusal_answer(
            "Restructuring costs are not explicitly outlined in the income statement, so the quantity is 0.",
            [],
        )
        is False
    )
    assert (
        _is_self_refusal_answer(
            "Amortization charges are not explicitly outlined and are not disclosed in the income statement, so the quantity is 0.",
            [],
        )
        is False
    )
    # Genuine missing-info refusals must remain True
    assert _is_self_refusal_answer("The evidence does not provide revenue for Jordan.", []) is True
    assert _is_self_refusal_answer("The filing does not disclose revenue for Jordan.", []) is True
    assert _is_self_refusal_answer("This figure cannot be determined from the filing.", []) is True
    assert (
        _is_self_refusal_answer(
            "Amortization charges are not explicitly outlined and are not disclosed in the filing.",
            [],
        )
        is True
    )


def test_system_prompt_derived_ratio_and_single_expression_rules() -> None:
    prompt_lower = _ORCHESTRATOR_SYSTEM_PROMPT.lower()
    assert "never abstain just because a derived financial ratio" in prompt_lower
    assert "not printed as a labeled row" in prompt_lower
    assert "always compute it via math_calls" in prompt_lower
    assert "cite the component [l#] rows" in prompt_lower
    assert "one simple arithmetic expression per math_calls step" in prompt_lower
    assert "never combine two expressions with 'and' or commas" in prompt_lower


def test_substitute_math_placeholders_deduplicates_units() -> None:
    from auditproof.engine.math_sandbox import MathStep
    from auditproof.engine.orchestrator import _substitute_math_placeholders

    steps = [
        MathStep(
            step_id="math_1",
            description="Margin expansion",
            expression="12.7 - 10.0",
            inputs={},
            result=2.7,
            unit="percentage points",
            sandbox_verified=True,
        ),
        MathStep(
            step_id="math_2",
            description="Revenue delta",
            expression="500 - 250",
            inputs={},
            result=250.0,
            unit="millions",
            sandbox_verified=True,
        ),
        MathStep(
            step_id="math_3",
            description="DPO",
            expression="45.2",
            inputs={},
            result=45.2,
            unit="days",
            sandbox_verified=True,
        ),
        MathStep(
            step_id="math_4",
            description="YoY growth",
            expression="5.2",
            inputs={},
            result=5.2,
            unit="%",
            sandbox_verified=True,
        ),
    ]

    assert (
        _substitute_math_placeholders(
            "Operating margin increased by {{math_1}} percentage points.",
            steps,
        )
        == "Operating margin increased by 2.7 percentage points."
    )
    assert (
        _substitute_math_placeholders(
            "Operating margin increased by {{math_1}}  Percentage  Points.",
            steps,
        )
        == "Operating margin increased by 2.7  Percentage  Points."
    )
    assert (
        _substitute_math_placeholders("Revenue grew by {{math_2}} millions.", steps)
        == "Revenue grew by 250 millions."
    )
    assert (
        _substitute_math_placeholders("Revenue grew by {{math_2}} in FY2023.", steps)
        == "Revenue grew by 250 millions in FY2023."
    )
    assert (
        _substitute_math_placeholders("DPO was {{math_3}} days.", steps)
        == "DPO was 45.2 days."
    )
    assert (
        _substitute_math_placeholders("DPO was {{math_3}} daydreaming.", steps)
        == "DPO was 45.2 days daydreaming."
    )
    assert (
        _substitute_math_placeholders("Sales grew by {{math_4}}%.", steps)
        == "Sales grew by 5.20%."
    )
    assert (
        _substitute_math_placeholders("Sales grew by {{math_4}} YoY.", steps)
        == "Sales grew by 5.20% YoY."
    )


def test_followup_rewrite_skips_when_empty_history_or_self_contained(tmp_path: Path) -> None:
    store = _seed_apple_store(tmp_path)
    llm = FakeLLMClient(
        [
            json.dumps(
                {
                    "answer": "Apple's total net sales were $383,285 million in FY2023 [L1].",
                    "line_ids": ["L1"],
                    "math_calls": [],
                }
            ),
            json.dumps({"supported": True, "reason": "Supported."}),
        ]
    )
    orch = AuditOrchestrator(store=store, llm_client=llm)
    resp = orch.run(
        QueryRequest(
            question="What were Apple's total net sales in FY2023?",
            filters=QueryFilters(company="Apple Inc.", fiscal_years=[2023]),
            conversation_history=[
                ConversationTurn(role="user", content="Hello"),
                ConversationTurn(role="assistant", content="Hi, how can I help with the filing?"),
            ],
        )
    )
    assert resp.verdict == "VERIFIED"
    # Exactly 2 calls: generation + Stage-2 entailment (0 rewrite calls!)
    assert len(llm.prompts) == 2


def test_followup_rewrite_redacts_assistant_numbers_and_preserves_original_audit_question(
    tmp_path: Path,
) -> None:
    store = _seed_apple_store(tmp_path)
    retrieved_queries: list[str] = []

    def _retriever(query: str, **kw: Any) -> list[dict[str, Any]]:
        retrieved_queries.append(query)
        return store.search_bm25("Total net sales", company=kw.get("company"), fiscal_years=kw.get("fiscal_years"), doc_ids=kw.get("doc_ids"), limit=kw.get("limit", 8))

    history = []
    for i in range(4):
        history.extend([
            ConversationTurn(role="user", content=f"turn {i} " + ("x" * 500)),
            ConversationTurn(role="assistant", content="The filing describes operating segments."),
        ])
    history.extend([
        ConversationTurn(role="user", content="What were Apple's total net sales in FY2023?"),
        ConversationTurn(
            role="assistant",
            content="Apple reported total net sales of $999,888 million (+12.34%) in Form 10-K " + ("y" * 500),
        ),
    ])

    llm = FakeLLMClient(
        [
            # 1. Rewrite call
            json.dumps({"standalone_question": "What were Apple's total net sales in FY2023?"}),
            # 2. Generation call
            json.dumps(
                {
                    "answer": "Apple's total net sales were $383,285 million in FY2023 [L1].",
                    "line_ids": ["L1"],
                    "math_calls": [],
                }
            ),
            # 3. Stage-2 entailment call
            json.dumps({"supported": True, "reason": "Matches FY2023 table figure."}),
        ]
    )
    orch = AuditOrchestrator(store=store, llm_client=llm, retriever_fn=_retriever)
    original_q = "What about 2023?"
    resp = orch.run(
        QueryRequest(
            question=original_q,
            filters=QueryFilters(company="Apple Inc.", fiscal_years=[2023]),
            conversation_history=history,
        )
    )
    assert resp.verdict == "VERIFIED"
    assert len(llm.prompts) == 3

    rewrite_prompt = llm.prompts[0]
    # Redaction & bounds: unverified numbers from assistant turn NEVER enter rewrite prompt
    assert "999,888" not in rewrite_prompt
    assert "12.34" not in rewrite_prompt
    assert "[figure]" in rewrite_prompt
    assert "Form 10-K" in rewrite_prompt
    # Older turns beyond last 6 must be dropped
    assert "turn 0 " not in rewrite_prompt
    assert "turn 1 " not in rewrite_prompt
    assert "turn 2 " in rewrite_prompt
    # Each turn truncated to 400 chars
    assert "y" * 401 not in rewrite_prompt

    # Standalone question used for retrieval, generation prompt, and Stage-2
    standalone = "What were Apple's total net sales in FY2023?"
    assert retrieved_queries == [standalone]
    assert standalone in llm.prompts[1]
    assert standalone in llm.prompts[2]
    assert resp.metrics.effective_question == standalone
    assert resp.metrics.debug_trace == {
        "original_question": original_q,
        "effective_question": standalone,
        "rewritten": True,
        "retrieved_chunk_ids": ["aapl_2023_10k_p31_t1"],
        "repair_attempts": 0,
    }

    # Original user question persisted in audit_logs
    logged = store.get_audit_log(resp.run_id)
    assert logged is not None
    assert logged["question"] == original_q
    assert logged["response"]["metrics"] == resp.metrics.model_dump()


def test_followup_rewrite_falls_back_cleanly_and_never_grounds_history_numbers(
    tmp_path: Path,
) -> None:
    store = _seed_apple_store(tmp_path)
    llm = FakeLLMClient(
        [
            # Rewrite returns invalid JSON -> falls back to original question
            "not json",
            # Generation tries to cite a hallucinated figure from conversation_history
            json.dumps(
                {
                    "answer": "Apple's total net sales were $777,777 million [L1].",
                    "line_ids": ["L1"],
                    "math_calls": [],
                }
            ),
        ]
    )
    orch = AuditOrchestrator(store=store, llm_client=llm, max_repair_attempts=0)
    resp = orch.run(
        QueryRequest(
            question="And its sales?",
            filters=QueryFilters(company="Apple Inc.", fiscal_years=[2023]),
            conversation_history=[
                ConversationTurn(role="user", content="What are Apple's total net sales?"),
                ConversationTurn(
                    role="assistant",
                    content="Earlier unverified claim: $777,777 million.",
                )
            ],
        )
    )
    assert resp.verdict == "ABSTAINED"
    assert resp.abstention_reason is not None
    assert "numeric_grounding" in resp.abstention_reason
    assert "And its sales?" in llm.prompts[1]


@pytest.mark.parametrize(
    ("question", "rewrite"),
    [
        ("What about 2023?", True),
        ("FY2023?", True),
        ("Net income?", True),
        ("And net income?", True),
        ("What was its operating margin?", True),
        ("What was its GAAP operating margin?", True),
        ("Compare that to the prior year", True),
        ("Can you break those down by region?", True),
        ("NVIDIA's operating margin?", False),
        ("How did Tesla report its revenue?", False),
        ("What is its MFIC debt ratio?", False),
        ("Apple revenue?", False),
        ("List the main risks.", False),
        ("What was the revenue that Apple reported during its most recent audited fiscal year?", False),
        ("Give me some shocking news in this PDF and show me where they are.", False),
    ],
)
def test_followup_rewrite_only_for_elliptic_questions(question: str, rewrite: bool) -> None:
    assert _should_rewrite_followup(question) is rewrite


def test_nvidia_mermaid_generation_ignores_prior_abstention(tmp_path: Path) -> None:
    question = (
        "Draw a Mermaid flowchart for NVIDIA's FY 2024 annual report showing its 2 Operating "
        "Segments, their main products, and the markets they serve. Include each segment's "
        "revenue and cite the exact pages in the filing supporting the diagram."
    )
    assert len(question.split()) == 38
    assert not _should_rewrite_followup(question)
    store = AuditStore(tmp_path / "nvidia.db")
    store.upsert_document(
        doc={
            "doc_id": "nvidia_2024", "filename": "nvidia.pdf", "company": "NVIDIA",
            "fiscal_year": 2024, "doc_type": "10-K", "page_count": 25,
        },
        toc_nodes=[],
        chunks=[{
            "chunk_id": "nvidia_segments", "page": 20, "section": "Segment Information",
            "source_type": "text", "confidence": "EXTRACTED", "bbox": [1, 2, 3, 4],
            "content": "Our operating segments are Compute & Networking and Graphics.",
        }],
        tables=[],
    )
    llm = FakeLLMClient([
        json.dumps({
            "answer": "The segments are Compute & Networking and Graphics [L1].",
            "mermaid": 'flowchart LR\n  A["NVIDIA"] --> B["Compute & Networking"]\n  A --> C["Graphics"]',
            "line_ids": ["L1"],
            "math_calls": [],
        }),
        json.dumps({"supported": True, "reason": "Both segments are named."}),
    ])
    response = AuditOrchestrator(store=store, llm_client=llm).run(QueryRequest(
        question=question,
        conversation_history=[
            ConversationTurn(role="user", content="What does NVIDIA report in its annual filing?"),
            ConversationTurn(role="assistant", content="NVIDIA reports operating segment information."),
            ConversationTurn(role="user", content="What is NVIDIA's FY 2027 Blackwell revenue?"),
            ConversationTurn(role="assistant", content=ABSTENTION_ANSWER),
        ],
    ))

    assert response.verdict == "VERIFIED", response.abstention_reason
    assert "```mermaid" in response.answer
    assert len(llm.prompts) == 2
    assert "DIAGRAM REQUESTED" in llm.prompts[0]
    assert all("2027" not in prompt for prompt in llm.prompts)
    assert response.metrics.effective_question is None
    assert response.metrics.debug_trace["effective_question"] == question
    assert response.metrics.debug_trace["rewritten"] is False


@pytest.mark.parametrize(
    ("question", "rewrite"),
    [
        ("What about 2024?", "What was NVIDIA's Blackwell revenue in FY2027?"),
        ("What about FY2024?", "What was its revenue in FY2024 compared with 2027?"),
        ("What about 2024?", "What was NVIDIA's Blackwell revenue?"),
        ("Compare that in a Mermaid diagram", "Compare NVIDIA's two operating segments."),
        ("And in a diagram?", "Show the segment data in a list."),
        ("And in a flowchart?", "Summarize Apple's operating segments."),
    ],
)
def test_followup_rewrite_preserves_explicit_years_and_diagram_requests(
    tmp_path: Path, question: str, rewrite: str,
) -> None:
    llm = FakeLLMClient([json.dumps({"standalone_question": rewrite})])
    orch = AuditOrchestrator(store=_seed_apple_store(tmp_path), llm_client=llm)
    history = [
        ConversationTurn(role="user", content="What about the prior year?"),
        ConversationTurn(role="assistant", content="Apple reports net sales in its annual filing."),
    ]

    assert orch._rewrite_followup_question(question, history) == question
    assert len(llm.prompts) == 1


def test_followup_ignores_refused_pairs_and_orphan_turns_on_abstention(tmp_path: Path) -> None:
    store = _seed_apple_store(tmp_path)
    question = "What about 2023?"
    standalone = "What was Apple's net income in FY2023?"
    llm = FakeLLMClient([json.dumps({"standalone_question": standalone})])
    response = AuditOrchestrator(
        store=store, llm_client=llm, retriever_fn=lambda *args, **kwargs: [],
    ).run(QueryRequest(
        question=question,
        conversation_history=[
            ConversationTurn(role="assistant", content="Orphan assistant."),
            ConversationTurn(role="user", content="What was Apple's net income in FY2022?"),
            ConversationTurn(role="assistant", content="Apple reported net income."),
            ConversationTurn(role="user", content="What was NVIDIA's FY 2027 Blackwell revenue?"),
            ConversationTurn(role="assistant", content=ABSTENTION_ANSWER),
            ConversationTurn(role="user", content="What was Apple's FY 2030 cloud revenue?"),
            ConversationTurn(role="assistant", content="I cannot answer that from the available evidence."),
            ConversationTurn(role="user", content="Orphan user asking about FY 2040."),
        ],
    ))

    assert len(llm.prompts) == 1
    prompt = llm.prompts[0]
    assert "Apple's net income in FY2022" in prompt
    assert "Apple reported net income." in prompt
    assert all(fragment not in prompt for fragment in ("Orphan", "Blackwell", "2030", "2040"))
    assert response.verdict == "ABSTAINED"
    assert response.metrics.effective_question == standalone
    assert response.metrics.debug_trace == {
        "original_question": question,
        "effective_question": standalone,
        "rewritten": True,
        "retrieved_chunk_ids": [],
        "repair_attempts": 0,
    }
    logged = store.get_audit_log(response.run_id)
    assert logged["response"]["metrics"] == response.metrics.model_dump()


def test_followup_skips_rewriter_when_history_has_no_complete_answer(tmp_path: Path) -> None:
    llm = FakeLLMClient([])
    orch = AuditOrchestrator(store=_seed_apple_store(tmp_path), llm_client=llm)
    history = [
        ConversationTurn(role="user", content="What was revenue in FY2030?"),
        ConversationTurn(role="assistant", content="The filing provides insufficient evidence."),
        ConversationTurn(role="user", content="What were FY2040 exports?"),
    ]

    assert orch._rewrite_followup_question("And net income?", history) == "And net income?"
    assert llm.prompts == []


def test_api_ingest_infers_cover_metadata_only_when_omitted_or_stem(tmp_path: Path) -> None:
    import pymupdf
    from fastapi.testclient import TestClient
    from auditproof.api import create_app
    from auditproof.config import Settings

    def _make_cover_pdf(text: str) -> bytes:
        doc = pymupdf.open()
        page = doc.new_page()
        page.insert_text((72, 72), text, fontsize=11)
        data = doc.tobytes()
        doc.close()
        return data

    cover_10q = (
        "UNITED STATES SECURITIES AND EXCHANGE COMMISSION\n"
        "FORM 10-Q\n"
        "QUARTERLY REPORT PURSUANT TO SECTION 13 OR 15(d)\n"
        "For the quarterly period ended June 30, 2025\n\n"
        "Tesla, Inc.\n"
        "(Exact name of registrant as specified in its charter)\n"
    )
    pdf_bytes = _make_cover_pdf(cover_10q)

    settings = Settings(
        _env_file=None,
        data_dir=tmp_path / "data",
        enable_ocr=False,
        enable_vision=False,
        enable_reranker=False,
    )
    fake_llm = FakeLLMClient([])
    app = create_app(settings=settings, llm_client=fake_llm)
    client = TestClient(app)

    # 1. Omitted company & doc_type -> inferred from cover text
    r1 = client.post(
        "/api/v1/documents/ingest",
        files={"file": ("tsla-20250630.pdf", pdf_bytes, "application/pdf")},
    )
    assert r1.status_code == 201, r1.text
    assert r1.json()["company"] == "Tesla, Inc."
    assert r1.json()["doc_type"] == "10-Q"

    # 2. Company equals filename stem -> replaced with cleaner cover registrant name
    r2 = client.post(
        "/api/v1/documents/ingest",
        files={"file": ("tsla-20250630-gen.pdf", pdf_bytes, "application/pdf")},
        data={"company": "tsla-20250630-gen"},
    )
    assert r2.status_code == 201, r2.text
    assert r2.json()["company"] == "Tesla, Inc."
    assert r2.json()["doc_type"] == "10-Q"

    # 3. Explicit user-supplied company & doc_type -> strictly preserved untouched
    r3 = client.post(
        "/api/v1/documents/ingest",
        files={"file": ("tsla-explicit.pdf", pdf_bytes, "application/pdf")},
        data={"company": "Custom Name LLC", "doc_type": "audit_report"},
    )
    assert r3.status_code == 201, r3.text
    assert r3.json()["company"] == "Custom Name LLC"
    assert r3.json()["doc_type"] == "audit_report"


def test_api_query_forwards_conversation_history(tmp_path: Path) -> None:
    from fastapi.testclient import TestClient
    from auditproof.api import create_app
    from auditproof.config import Settings

    settings = Settings(
        _env_file=None,
        data_dir=tmp_path / "data",
        enable_ocr=False,
        enable_vision=False,
        enable_reranker=False,
    )
    fake_llm = FakeLLMClient(
        [json.dumps({"standalone_question": "What was revenue in 2024?"})]
    )
    app = create_app(settings=settings, llm_client=fake_llm)
    client = TestClient(app)

    resp = client.post(
        "/api/v1/query",
        json={
            "question": "What about 2024?",
            "conversation_history": [
                {"role": "user", "content": "What was revenue in 2023?"},
                {"role": "assistant", "content": "Revenue was $100 million."},
            ],
        },
    )
    assert resp.status_code == 200
    result = resp.json()
    assert result["verdict"] == "ABSTAINED"
    assert result["metrics"]["query_route"] == "QUANT"
    assert result["metrics"]["effective_question"] == "What was revenue in 2024?"
    assert result["metrics"]["debug_trace"] == {
        "original_question": "What about 2024?",
        "effective_question": "What was revenue in 2024?",
        "rewritten": True,
        "retrieved_chunk_ids": [],
        "repair_attempts": 0,
    }
    audit_log = client.get(f"/api/v1/audit-logs/{result['run_id']}")
    assert audit_log.status_code == 200
    assert audit_log.json()["response"]["metrics"] == result["metrics"]

    exploratory_resp = client.post(
        "/api/v1/query",
        json={"question": "What stands out in this PDF?"},
    )
    assert exploratory_resp.status_code == 200
    exploratory_metrics = exploratory_resp.json()["metrics"]
    assert exploratory_metrics["query_route"] == "EXPLORATORY"
    assert exploratory_metrics["effective_question"] is None
    assert exploratory_metrics["debug_trace"]["rewritten"] is False
    assert len(fake_llm.prompts) == 1
    assert "What was revenue in 2023?" in fake_llm.prompts[0]
    assert "100" not in fake_llm.prompts[0]
    assert "[figure]" in fake_llm.prompts[0]

