"""TDD tests for Stage-2 entailment citation mapping, Stage-2 self-repair, and document-overview retrieval."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from auditproof.engine.orchestrator import AuditOrchestrator, QueryRequest
from auditproof.retrieval.hybrid import HybridRetriever
from auditproof.storage.db import AuditStore
from auditproof.verifier.deterministic import Citation, EvidenceChunk
from auditproof.verifier.entailment import verify_stage2_entailment


class _RecordingLLM:
    def __init__(self, responses: list[str]) -> None:
        self._responses = list(responses)
        self.prompts: list[str] = []
        self.system_prompts: list[str] = []
        self.model = "mock-qwen"

    def complete(
        self,
        prompt: str,
        system_prompt: str = "",
        **_kwargs: Any,
    ) -> str:
        self.prompts.append(prompt)
        self.system_prompts.append(system_prompt)
        if not self._responses:
            raise AssertionError("Unexpected extra LLM call.")
        return self._responses.pop(0)


def test_entailment_prompt_maps_cit_markers_and_guides_verifier() -> None:
    llm = _RecordingLLM(['{"supported": true, "reason": "Supported by cited evidence."}'])
    evidence = [
        EvidenceChunk(
            chunk_id="c_p1",
            doc_id="aapl_2024",
            page=1,
            source_type="text",
            confidence="EXTRACTED",
            unit_scale="unknown",
            content="UNITED STATES SECURITIES AND EXCHANGE COMMISSION\nFORM 10-K\nFor the fiscal year ended September 28, 2024\nApple Inc.",
        )
    ]
    citations = [
        Citation(
            citation_id="cit_1",
            doc_id="aapl_2024",
            filename="10-Q4-2024-As-Filed.pdf",
            company="Apple Inc.",
            fiscal_year=2024,
            page=1,
            section="Cover Page",
            source_type="text",
            confidence="EXTRACTED",
            unit_scale="unknown",
            quote="For the fiscal year ended September 28, 2024",
            bbox=[0.0, 0.0, 100.0, 20.0],
        )
    ]

    check = verify_stage2_entailment(
        answer="This filing is Apple Inc.'s Form 10-K for the fiscal year ended September 28, 2024 [cit_1].",
        citations=citations,
        evidence=evidence,
        llm_client=llm,
        question="Summarize what this PDF is.",
    )

    assert check.passed is True
    assert len(llm.prompts) == 1
    sent_prompt = llm.prompts[0]
    assert "[cit_1]" in sent_prompt
    assert "VERIFIED CITATIONS MAP" in sent_prompt
    assert "system-generated" in sent_prompt.lower() or "already" in sent_prompt.lower()


def test_entailment_prompt_grounds_exploratory_framing_and_page_metadata() -> None:
    from auditproof.verifier.entailment import _ENTAILMENT_SYSTEM_PROMPT

    prompt = _ENTAILMENT_SYSTEM_PROMPT.lower()
    assert "exploratory" in prompt
    assert all(term in prompt for term in ("shocking", "surprising", "red flags"))
    assert "underlying factual claims" in prompt
    assert "cited page numbers" in prompt
    assert "do not allow speculation, outside knowledge, or unsupported causal claims" in prompt


def test_orchestrator_retries_once_on_stage2_claim_support_failure(tmp_path: Path) -> None:
    store = AuditStore(tmp_path / "stage2_retry.db")
    store.upsert_document(
        doc={
            "doc_id": "aapl_2024",
            "filename": "10-Q4-2024-As-Filed.pdf",
            "company": "Apple Inc.",
            "ticker": "AAPL",
            "fiscal_year": 2024,
            "doc_type": "10-K",
            "page_count": 121,
        },
        toc_nodes=[],
        chunks=[
            {
                "chunk_id": "aapl_p1_txt_1",
                "page": 1,
                "section": "Cover Page",
                "source_type": "text",
                "confidence": "EXTRACTED",
                "bbox": [40.0, 40.0, 540.0, 200.0],
                "unit_scale": "unknown",
                "content": (
                    "UNITED STATES SECURITIES AND EXCHANGE COMMISSION\n"
                    "FORM 10-K\n"
                    "For the fiscal year ended September 28, 2024\n"
                    "Apple Inc."
                ),
                "summary": "Cover Page",
            }
        ],
        tables=[],
    )

    llm = _RecordingLLM(
        [
            # Attempt 1 generation: qualitative slip (calls Form 10-K a quarterly report)
            json.dumps(
                {
                    "answer": "This PDF is Apple Inc.'s quarterly report for the fiscal year ended September 28, 2024 [L1].",
                    "line_ids": ["L1"],
                    "math_calls": [],
                }
            ),
            # Attempt 1 Stage-2 entailment catches the qualitative mismatch!
            json.dumps(
                {
                    "supported": False,
                    "reason": "Evidence is an annual Form 10-K report, not a quarterly report.",
                }
            ),
            # Attempt 2 repaired generation: fixes it to annual Form 10-K report
            json.dumps(
                {
                    "answer": "This PDF is Apple Inc.'s annual Form 10-K report for the fiscal year ended September 28, 2024 [L1].",
                    "line_ids": ["L1"],
                    "math_calls": [],
                }
            ),
            # Attempt 2 Stage-2 entailment passes!
            json.dumps(
                {
                    "supported": True,
                    "reason": "All claims match the cited Cover Page.",
                }
            ),
        ]
    )

    chunk_record = {
        "chunk_id": "aapl_p1_txt_1",
        "doc_id": "aapl_2024",
        "filename": "10-Q4-2024-As-Filed.pdf",
        "company": "Apple Inc.",
        "fiscal_year": 2024,
        "page": 1,
        "section": "Cover Page",
        "source_type": "text",
        "confidence": "EXTRACTED",
        "bbox": [40.0, 40.0, 540.0, 200.0],
        "unit_scale": "unknown",
        "content": (
            "UNITED STATES SECURITIES AND EXCHANGE COMMISSION\n"
            "FORM 10-K\n"
            "For the fiscal year ended September 28, 2024\n"
            "Apple Inc."
        ),
    }

    orch = AuditOrchestrator(
        store=store,
        llm_client=llm,
        retriever_fn=lambda q, **kw: [chunk_record],
        max_repair_attempts=1,
    )
    resp = orch.run(QueryRequest(question="What is this PDF?", strict_mode=True))

    assert resp.verdict == "VERIFIED"
    assert "annual Form 10-K" in resp.answer
    assert any(c.check_name == "claim_support" and c.passed for c in resp.verification.checks)
    # Confirm repair prompt included Stage-2's feedback
    assert "quarterly report" in llm.prompts[2]


def test_orchestrator_abstains_when_stage2_repair_also_fails(tmp_path: Path) -> None:
    store = AuditStore(tmp_path / "stage2_fail.db")
    store.upsert_document(
        doc={
            "doc_id": "aapl_2024",
            "filename": "10-Q4-2024-As-Filed.pdf",
            "company": "Apple Inc.",
            "ticker": "AAPL",
            "fiscal_year": 2024,
            "doc_type": "10-K",
            "page_count": 121,
        },
        toc_nodes=[],
        chunks=[
            {
                "chunk_id": "aapl_p1_txt_1",
                "page": 1,
                "section": "Cover Page",
                "source_type": "text",
                "confidence": "EXTRACTED",
                "bbox": [40.0, 40.0, 540.0, 200.0],
                "unit_scale": "unknown",
                "content": "FORM 10-K\nFor the fiscal year ended September 28, 2024\nApple Inc.",
                "summary": "Cover Page",
            }
        ],
        tables=[],
    )

    llm = _RecordingLLM(
        [
            json.dumps(
                {
                    "answer": "Apple Inc. announced a flying car division in 2024 [L1].",
                    "line_ids": ["L1"],
                    "math_calls": [],
                }
            ),
            json.dumps({"supported": False, "reason": "No flying car division in evidence."}),
            json.dumps(
                {
                    "answer": "Apple Inc. still announced a flying car division [L1].",
                    "line_ids": ["L1"],
                    "math_calls": [],
                }
            ),
            json.dumps({"supported": False, "reason": "Still unsupported."}),
        ]
    )

    chunk_record = {
        "chunk_id": "aapl_p1_txt_1",
        "doc_id": "aapl_2024",
        "filename": "10-Q4-2024-As-Filed.pdf",
        "company": "Apple Inc.",
        "fiscal_year": 2024,
        "page": 1,
        "section": "Cover Page",
        "source_type": "text",
        "confidence": "EXTRACTED",
        "bbox": [40.0, 40.0, 540.0, 200.0],
        "unit_scale": "unknown",
        "content": (
            "UNITED STATES SECURITIES AND EXCHANGE COMMISSION\n"
            "FORM 10-K\n"
            "For the fiscal year ended September 28, 2024\n"
            "Apple Inc."
        ),
    }

    orch = AuditOrchestrator(
        store=store,
        llm_client=llm,
        retriever_fn=lambda q, **kw: [chunk_record],
        max_repair_attempts=1,
    )
    resp = orch.run(QueryRequest(question="What is this PDF?", strict_mode=True))

    assert resp.verdict == "ABSTAINED"
    assert resp.abstention_reason is not None
    assert "claim_support" in resp.abstention_reason


def test_hybrid_retriever_pins_cover_toc_and_intro_for_document_overview_query(
    tmp_path: Path,
) -> None:
    store = AuditStore(tmp_path / "doc_overview.db")
    store.upsert_document(
        doc={
            "doc_id": "aapl_2024",
            "filename": "10-Q4-2024-As-Filed.pdf",
            "company": "Apple Inc.",
            "ticker": "AAPL",
            "fiscal_year": 2024,
            "doc_type": "10-K",
            "page_count": 121,
        },
        toc_nodes=[
            {
                "node_id": "toc_item16",
                "title": "Item 16. Form 10-K Summary",
                "level": 1,
                "start_page": 59,
                "end_page": 59,
                "summary": "Form 10-K summary and exhibits.",
            },
            {
                "node_id": "toc_note1",
                "title": "Note 1 - Summary of Significant Accounting Policies",
                "level": 1,
                "start_page": 37,
                "end_page": 37,
                "summary": "Summary of accounting policies.",
            },
        ],
        chunks=[
            {
                "chunk_id": "p1_cover",
                "page": 1,
                "section": "Cover Page",
                "source_type": "text",
                "confidence": "EXTRACTED",
                "bbox": [40.0, 40.0, 540.0, 400.0],
                "content": (
                    "UNITED STATES SECURITIES AND EXCHANGE COMMISSION\n"
                    "FORM 10-K\nANNUAL REPORT PURSUANT TO SECTION 13 OR 15(d)\n"
                    "For the fiscal year ended September 28, 2024\nApple Inc."
                ),
                "summary": "Cover Page",
            },
            {
                "chunk_id": "p3_toc",
                "page": 3,
                "section": "TABLE OF CONTENTS",
                "source_type": "table",
                "confidence": "EXTRACTED",
                "bbox": [40.0, 40.0, 540.0, 500.0],
                "content": (
                    "Apple Inc. Form 10-K For the Fiscal Year Ended September 28, 2024\n"
                    "Part I\n| Item 1. | Business | 1 |\n| Item 1A. | Risk Factors | 5 |\n"
                    "Part II\n| Item 7. | MD&A | 21 |\n| Item 8. | Financial Statements | 29 |"
                ),
                "summary": "Table of Contents",
            },
            {
                "chunk_id": "p4_intro",
                "page": 4,
                "section": "Item 1. Business",
                "source_type": "text",
                "confidence": "EXTRACTED",
                "bbox": [40.0, 40.0, 540.0, 500.0],
                "content": (
                    "Company Background\nThe Company designs, manufactures and markets smartphones, "
                    "personal computers, tablets, wearables and accessories, and sells a variety "
                    "of related services including Advertising, AppleCare, Cloud Services, Digital Content "
                    "and Payment Services across global markets."
                ),
                "summary": "Company Background",
            },
            {
                "chunk_id": "p32_income",
                "page": 32,
                "section": "Consolidated Statements of Operations",
                "source_type": "table",
                "confidence": "EXTRACTED",
                "bbox": [40.0, 40.0, 540.0, 500.0],
                "unit_scale": "millions",
                "content": (
                    "Apple Inc.\nCONSOLIDATED STATEMENTS OF OPERATIONS\n"
                    "(In millions)\n2024 2023 2022\n"
                    "| Total net sales | $391,035 | $383,285 | $394,328 |\n"
                    "| Net income | $93,736 | $96,995 | $99,803 |\n"
                )
                + ("| Line item | 10,000 | 9,500 | 9,000 |\n" * 6),
                "summary": "Consolidated Statements of Operations",
            },
            *[
                {
                    "chunk_id": f"p59_distractor_{i}",
                    "page": 59,
                    "section": "Item 16. Form 10-K Summary",
                    "source_type": "text",
                    "confidence": "EXTRACTED",
                    "bbox": [40.0, 40.0, 540.0, 120.0],
                    "content": f"Form 10-K Summary exhibit reference line {i} explaining summary exhibits.",
                    "summary": "Item 16 Summary distractor",
                }
                for i in range(6)
            ],
            *[
                {
                    "chunk_id": f"p37_distractor_{i}",
                    "page": 37,
                    "section": "Note 1 - Summary of Significant Accounting Policies",
                    "source_type": "text",
                    "confidence": "EXTRACTED",
                    "bbox": [40.0, 40.0, 540.0, 120.0],
                    "content": f"Summary of significant accounting policies note {i} explaining debt securities.",
                    "summary": "Note 1 Summary distractor",
                }
                for i in range(4)
            ],
        ],
        tables=[],
    )

    retriever = HybridRetriever(store=store)
    result = retriever.retrieve(
        "Okay summarize to me what is this m- PDF exactly. Give me a summary and generate for me a diagram explaining what does this PDF do exactly.",
        doc_ids=["aapl_2024"],
        top_k=8,
    )

    ids = [c["chunk_id"] for c in result["chunks"]]
    assert "p1_cover" in ids
    assert "p3_toc" in ids
    assert "p4_intro" in ids
    assert "p32_income" in ids


def test_parse_llm_json_handles_fenced_diagram_inside_valid_json_answer() -> None:
    from auditproof.verifier.entailment import parse_llm_json

    raw = json.dumps(
        {
            "answer": "Summary [L1]\n\n```mermaid\nflowchart TD\n  A[\"Form 10-K\"] --> B[\"Part I: Business\"]\n```",
            "line_ids": ["L1"],
            "math_calls": [],
        }
    )
    parsed = parse_llm_json(raw)
    assert parsed["line_ids"] == ["L1"]
    assert "flowchart TD" in parsed["answer"]
    assert "Part I: Business" in parsed["answer"]


def test_numeric_grounding_ignores_mermaid_node_ids_but_checks_real_numbers() -> None:
    from auditproof.verifier.deterministic import verify_stage1

    evidence = [
        EvidenceChunk(
            chunk_id="c1",
            doc_id="tsla_2025",
            page=3,
            source_type="text",
            confidence="EXTRACTED",
            unit_scale="unknown",
            content="ANNUAL REPORT ON FORM 10-K FOR THE YEAR ENDED DECEMBER 31, 2025\nPart I\nPart II",
        )
    ]
    citations = [
        Citation(
            citation_id="cit_1",
            doc_id="tsla_2025",
            filename="tsla-20251231-gen.pdf",
            company="Tesla, Inc.",
            fiscal_year=2025,
            page=3,
            section="Table of Contents",
            source_type="text",
            confidence="EXTRACTED",
            unit_scale="unknown",
            quote="ANNUAL REPORT ON FORM 10-K FOR THE YEAR ENDED DECEMBER 31, 2025",
            bbox=[0.0, 0.0, 100.0, 20.0],
        )
    ]

    # Mermaid node IDs containing digits (N1, N2) must NOT trigger ungrounded number failures
    answer_ok = (
        "Tesla's FY 2025 Form 10-K covers Part I and Part II [cit_1].\n\n"
        "```mermaid\n"
        "flowchart TD\n"
        "  N1[\"Form 10-K (2025)\"] --> N2[\"Part I\"]\n"
        "  N1 --> N3[\"Part II\"]\n"
        "```"
    )
    res_ok = verify_stage1(answer=answer_ok, citations=citations, math_steps=[], evidence=evidence)
    ng_ok = next(c for c in res_ok.checks if c.check_name == "numeric_grounding")
    assert ng_ok.passed is True

    # Real fabricated number inside a Mermaid node label MUST still fail numeric_grounding!
    answer_bad = (
        "Tesla's FY 2025 Form 10-K overview [cit_1].\n\n"
        "```mermaid\n"
        "flowchart TD\n"
        "  N1[\"Revenue: $999,999 million\"] --> N2[\"Part I\"]\n"
        "```"
    )
    res_bad = verify_stage1(answer=answer_bad, citations=citations, math_steps=[], evidence=evidence)
    ng_bad = next(c for c in res_bad.checks if c.check_name == "numeric_grounding")
    assert ng_bad.passed is False
    assert "999,999" in ng_bad.detail or "999999" in ng_bad.detail


def test_prompts_require_mermaid_diagrams_and_native_unit_math() -> None:
    from auditproof.engine.orchestrator import _ORCHESTRATOR_SYSTEM_PROMPT
    from auditproof.verifier.entailment import _ENTAILMENT_SYSTEM_PROMPT

    assert "```mermaid" not in _ORCHESTRATOR_SYSTEM_PROMPT
    assert "NEVER convert to scientific notation" in _ORCHESTRATOR_SYSTEM_PROMPT
    assert "```mermaid" in _ENTAILMENT_SYSTEM_PROMPT


def test_numeric_grounding_preserves_inline_billion_scale_and_rejects_10x_error() -> None:
    from auditproof.verifier.deterministic import VerifiedMathResult, verify_stage1

    evidence = [
        EvidenceChunk(
            chunk_id="mfic_p6",
            doc_id="mfic_2025",
            page=6,
            source_type="text",
            confidence="EXTRACTED",
            unit_scale="unknown",
            content="Investments sold or repaid during the year ended December 31, 2025 totaled $1.1 billion versus $0.9 billion during the year ended December 31, 2024.",
        )
    ]
    citations = [
        Citation(
            citation_id="cit_1",
            doc_id="mfic_2025",
            filename="mfic-form-10k-dec2025.pdf",
            company="MidCap Financial Investment Corporation",
            fiscal_year=2025,
            page=6,
            section="Item 1. Business",
            source_type="text",
            confidence="EXTRACTED",
            unit_scale="unknown",
            quote="Investments sold or repaid during the year ended December 31, 2025 totaled $1.1 billion versus $0.9 billion during the year ended December 31, 2024.",
            bbox=[0.0, 0.0, 100.0, 20.0],
        )
    ]

    # Exact scaled operands (1.1e9 - 9e8 = 200,000,000 -> $200 million / +22.2%) must PASS
    exact_steps = [
        VerifiedMathResult(
            step_id="math_1",
            description="Difference in dollars",
            expression="1.1e9 - 9e8",
            inputs={},
            result=200000000.0,
            unit="USD",
            sandbox_verified=True,
        ),
        VerifiedMathResult(
            step_id="math_2",
            description="Percentage increase",
            expression="(1.1e9 - 9e8) / 9e8 * 100",
            inputs={},
            result=22.2222,
            unit="%",
            sandbox_verified=True,
        ),
    ]
    res_ok = verify_stage1(
        answer="Investments sold or repaid rose by $200 million (22.2%) from $0.9 billion in 2024 to $1.1 billion in 2025 [cit_1].",
        citations=citations,
        evidence=evidence,
        math_steps=exact_steps,
    )
    assert next(c for c in res_ok.checks if c.check_name == "numeric_grounding").passed is True

    # 10x hallucination (1.1e10 instead of 1.1e9) must STILL FAIL!
    bad_steps = [
        VerifiedMathResult(
            step_id="math_1",
            description="Wrong 10x difference",
            expression="1.1e10 - 9e9",
            inputs={},
            result=2000000000.0,
            unit="USD",
            sandbox_verified=True,
        )
    ]
    res_bad = verify_stage1(
        answer="Investments rose by $2 billion [cit_1].",
        citations=citations,
        evidence=evidence,
        math_steps=bad_steps,
    )
    assert next(c for c in res_bad.checks if c.check_name == "numeric_grounding").passed is False


def test_orchestrator_formats_large_math_without_scientific_notation_and_wraps_mermaid_field(
    tmp_path: Path,
) -> None:
    from auditproof.engine.math_sandbox import MathStep
    from auditproof.engine.orchestrator import _format_math_value, _normalize_mermaid_block

    step = MathStep(
        step_id="math_1",
        description="Dollar increase",
        expression="1100000000 - 900000000",
        inputs={},
        result=200000000.0,
        unit="dollars",
        sandbox_verified=True,
    )
    formatted = _format_math_value(step, include_unit=False)
    assert formatted == "200,000,000"
    assert "e+" not in formatted.lower()

    mermaid = _normalize_mermaid_block("flowchart TD\n  A[Tesla Form 10-K (2025)] --> B[Part I: Business]")
    assert mermaid.startswith("flowchart TD")
    assert 'A["Tesla Form 10-K (2025)"] --> B["Part I: Business"]' in mermaid

    store = AuditStore(tmp_path / "mermaid_field.db")
    store.upsert_document(
        doc={
            "doc_id": "tsla_2025",
            "filename": "tsla-20251231-gen.pdf",
            "company": "Tesla, Inc.",
            "ticker": "TSLA",
            "fiscal_year": 2025,
            "doc_type": "10-K",
            "page_count": 139,
        },
        toc_nodes=[],
        chunks=[
            {
                "chunk_id": "tsla_p3_toc",
                "page": 3,
                "section": "Table of Contents",
                "source_type": "text",
                "confidence": "EXTRACTED",
                "bbox": [40.0, 40.0, 540.0, 200.0],
                "unit_scale": "unknown",
                "content": "ANNUAL REPORT ON FORM 10-K FOR THE YEAR ENDED DECEMBER 31, 2025\nPart I\nItem 1. Business\nPart II\nItem 8. Financial Statements",
                "summary": "Table of Contents",
            }
        ],
        tables=[],
    )
    chunk_record = {
        "chunk_id": "tsla_p3_toc",
        "doc_id": "tsla_2025",
        "filename": "tsla-20251231-gen.pdf",
        "company": "Tesla, Inc.",
        "fiscal_year": 2025,
        "page": 3,
        "section": "Table of Contents",
        "source_type": "text",
        "confidence": "EXTRACTED",
        "bbox": [40.0, 40.0, 540.0, 200.0],
        "unit_scale": "unknown",
        "content": "ANNUAL REPORT ON FORM 10-K FOR THE YEAR ENDED DECEMBER 31, 2025\nPart I\nItem 1. Business\nPart II\nItem 8. Financial Statements",
    }
    llm = _RecordingLLM(
        [
            json.dumps(
                {
                    "answer": "This is Tesla, Inc.'s FY 2025 Form 10-K covering Part I and Part II [L1].",
                    "mermaid": "flowchart TD\n  A[Form 10-K (2025)] --> B[Part I: Business]\n  A --> C[Part II: Financial Statements]",
                    "line_ids": ["L1"],
                    "math_calls": [],
                }
            ),
            json.dumps({"supported": True, "reason": "Supported by cited TOC."}),
        ]
    )
    orch = AuditOrchestrator(
        store=store,
        llm_client=llm,
        retriever_fn=lambda q, **kw: [chunk_record],
    )
    resp = orch.run(
        QueryRequest(question="Give me an overview and generate a mermaid diagram.", strict_mode=True)
    )
    assert resp.verdict == "VERIFIED"
    assert "```mermaid" in resp.answer
    assert 'A["Form 10-K (2025)"]' in resp.answer


def test_prompts_have_no_scientific_notation_poison_literals() -> None:
    from auditproof.engine.orchestrator import (
        _ORCHESTRATOR_SYSTEM_PROMPT,
        _build_stage1_repair_guidance,
    )
    from auditproof.verifier.deterministic import VerificationCheck

    guidance = _build_stage1_repair_guidance(
        [
            VerificationCheck(
                stage="deterministic",
                check_name="numeric_grounding",
                passed=False,
                detail="Ungrounded math operand(s) not found in cited non-chart evidence: 11000000000.",
            )
        ],
        [],
        {},
    )
    for text in (_ORCHESTRATOR_SYSTEM_PROMPT, guidance):
        assert "NEVER convert to scientific notation" in text
        for poison in ("1.1e9", "1.1e+10", "9e+09", "1.1e10"):
            assert poison not in text


def test_normalize_mermaid_block_handles_nested_brackets_and_strips_html() -> None:
    from auditproof.engine.orchestrator import _normalize_mermaid_block

    raw = (
        "flowchart TD\n"
        "  A[<b>Form 10-K</b><br/>2025] --> B[Item 6 [Reserved]]\n"
        '  B --> C["Item 7<br>MD&A [Summary]"]\n'
        "  C --> D[<span>Part II [Financials]</span>]"
    )
    out = _normalize_mermaid_block(raw)
    assert 'A["Form 10-K 2025"] --> B["Item 6 (Reserved)"]' in out
    assert 'C["Item 7 MD&A (Summary)"]' in out
    assert 'D["Part II (Financials)"]' in out
    assert "<br" not in out.lower()
    assert "<b>" not in out.lower()
    assert "<span>" not in out.lower()
    assert "[[ " not in out
    assert "]]" not in out


def test_extract_number_entries_ignores_full_date_days_and_mermaid_list_indices() -> None:
    from auditproof.verifier.deterministic import extract_answer_numbers

    text = (
        "For the fiscal years ended December 31, 2025 and September 28, 2024, "
        "revenue was $391,035 million (up 2.02%).\n\n"
        "```mermaid\n"
        "flowchart TD\n"
        '  A["Form 10-K"] --> B["1. Business"]\n'
        '  A --> C["5. Market"]\n'
        '  A --> D["12. Exhibits: $1.5 billion"]\n'
        "```"
    )
    nums = extract_answer_numbers(text)
    assert 31.0 not in nums
    assert 28.0 not in nums
    assert 1.0 not in nums
    assert 5.0 not in nums
    assert 12.0 not in nums
    assert 391035.0 in nums
    assert 2.02 in nums
    assert 1.5 in nums


def test_multi_pdf_primary_statements_and_overview_interleave_across_docs(tmp_path: Path) -> None:
    from auditproof.retrieval.hybrid import (
        _find_document_overview_chunks,
        _find_primary_statement_chunks,
    )

    def _make_doc_chunks(doc_id: str) -> dict[str, dict[str, Any]]:
        income_rows = "| Total revenue | $100,000 | $90,000 |\n" * 6
        balance_rows = "| Total assets | $250,000 | $220,000 |\n" * 6
        cashflow_rows = "| Operating cash flow | $40,000 | $35,000 |\n" * 6
        return {
            f"{doc_id}_p1": {
                "chunk_id": f"{doc_id}_p1",
                "doc_id": doc_id,
                "page": 1,
                "section": "Cover Page",
                "source_type": "text",
                "content": f"FORM 10-K for {doc_id} annual report pursuant to section 13 " * 4,
            },
            f"{doc_id}_p3": {
                "chunk_id": f"{doc_id}_p3",
                "doc_id": doc_id,
                "page": 3,
                "section": "TABLE OF CONTENTS",
                "source_type": "text",
                "content": (
                    f"{doc_id} Table of Contents\nItem 1. Business 1\nItem 1A. Risk Factors 5\n"
                    "Item 7. MD&A 20\nItem 8. Financial Statements 30\n"
                ),
            },
            f"{doc_id}_p4": {
                "chunk_id": f"{doc_id}_p4",
                "doc_id": doc_id,
                "page": 4,
                "section": "Item 1. Business",
                "source_type": "text",
                "content": f"Company overview and business description for {doc_id}. " * 8,
            },
            f"{doc_id}_inc": {
                "chunk_id": f"{doc_id}_inc",
                "doc_id": doc_id,
                "page": 30,
                "section": "Consolidated Statements of Operations",
                "source_type": "table",
                "content": f"CONSOLIDATED STATEMENTS OF OPERATIONS\n(In millions)\n{income_rows}",
            },
            f"{doc_id}_bal": {
                "chunk_id": f"{doc_id}_bal",
                "doc_id": doc_id,
                "page": 31,
                "section": "Consolidated Balance Sheets",
                "source_type": "table",
                "content": f"CONSOLIDATED BALANCE SHEETS\n(In millions)\n{balance_rows}",
            },
            f"{doc_id}_cf": {
                "chunk_id": f"{doc_id}_cf",
                "doc_id": doc_id,
                "page": 32,
                "section": "Consolidated Statements of Cash Flows",
                "source_type": "table",
                "content": f"CONSOLIDATED STATEMENTS OF CASH FLOWS\n(In millions)\n{cashflow_rows}",
            },
        }

    chunk_map = {**_make_doc_chunks("alpha_2025"), **_make_doc_chunks("beta_2025")}
    allowed = ["alpha_2025", "beta_2025"]

    stmt_picks = _find_primary_statement_chunks(
        chunk_map,
        ["income", "balance", "cashflow"],
        allowed,
    )
    assert any(cid.startswith("alpha_2025_") for cid in stmt_picks)
    assert any(cid.startswith("beta_2025_") for cid in stmt_picks)
    assert stmt_picks[0] == "alpha_2025_inc"
    assert stmt_picks[1] == "beta_2025_inc"

    overview_picks = _find_document_overview_chunks(chunk_map, allowed)
    assert overview_picks[0] == "alpha_2025_p1"
    assert overview_picks[1] == "beta_2025_p1"
    first_six = overview_picks[:6]
    assert sum(1 for cid in first_six if cid.startswith("alpha_2025_")) == 3
    assert sum(1 for cid in first_six if cid.startswith("beta_2025_")) == 3


def test_multi_pdf_hybrid_retrieval_interleaves_toc_and_balances_docs(tmp_path: Path) -> None:
    store = AuditStore(tmp_path / "multi_pdf.db")
    for doc_id, company in (("aaa_doc", "Alpha Inc."), ("zzz_doc", "Zeta Corp.")):
        toc_nodes = [
            {
                "node_id": f"{doc_id}_toc_{i}",
                "title": f"Item 1A. Risk Factors section {i}",
                "level": 1,
                "start_page": 10 + i,
                "end_page": 10 + i,
                "summary": "Supply chain and revenue risk factors.",
            }
            for i in range(6)
        ]
        # Give aaa_doc slightly more matching keywords so it would otherwise crowd out zzz_doc.
        chunks = [
            {
                "chunk_id": f"{doc_id}_p{10 + i}",
                "page": 10 + i,
                "section": f"Item 1A. Risk Factors section {i}",
                "source_type": "text",
                "confidence": "EXTRACTED",
                "bbox": [0.0, 0.0, 100.0, 100.0],
                "content": (
                    f"{company} risk factors supply chain revenue margin disruption "
                    + ("supply chain risk " if doc_id == "aaa_doc" else "")
                    + f"paragraph {i}."
                ),
                "summary": "Risk factors",
            }
            for i in range(6)
        ]
        store.upsert_document(
            doc={
                "doc_id": doc_id,
                "filename": f"{doc_id}.pdf",
                "company": company,
                "fiscal_year": 2025,
                "doc_type": "10-K",
                "page_count": 40,
            },
            toc_nodes=toc_nodes,
            chunks=chunks,
            tables=[],
        )

    retriever = HybridRetriever(store=store)
    result = retriever.retrieve(
        "Compare supply chain risk factors across both filings",
        doc_ids=["aaa_doc", "zzz_doc"],
        top_k=6,
    )
    returned_docs = [c["doc_id"] for c in result["chunks"]]
    assert returned_docs.count("aaa_doc") >= 2
    assert returned_docs.count("zzz_doc") >= 2


def test_local_vector_index_batches_large_allowed_chunk_ids_without_full_scan(
    tmp_path: Path,
    monkeypatch: Any,
) -> None:
    import sqlite3
    from auditproof.retrieval.hybrid import LocalVectorIndex

    db_path = tmp_path / "vec_batch.db"
    idx = LocalVectorIndex(db_path)
    items_a = [(f"docA_c{i}", [1.0, 0.0]) for i in range(950)]
    items_b = [(f"docB_c{i}", [1.0, 0.0]) for i in range(20)]
    idx.upsert_embeddings("docA", items_a)
    idx.upsert_embeddings("docB", items_b)

    executed_sql: list[str] = []
    real_connect = idx._connect

    class _TracingConn:
        def __init__(self, conn: sqlite3.Connection) -> None:
            self._conn = conn

        def execute(self, sql: str, params: Any = ()) -> Any:
            executed_sql.append(sql)
            return self._conn.execute(sql, params)

        def close(self) -> None:
            self._conn.close()

    monkeypatch.setattr(idx, "_connect", lambda: _TracingConn(real_connect()))

    allowed = {cid for cid, _ in items_a}
    hits = idx.search([1.0, 0.0], allowed_chunk_ids=allowed, limit=5)
    assert len(hits) == 5
    assert all(cid.startswith("docA_") for cid, _ in hits)
    assert len(executed_sql) == 2
    assert all("WHERE chunk_id IN" in sql for sql in executed_sql)

    executed_sql.clear()
    hits_by_doc = idx.search([1.0, 0.0], allowed_chunk_ids=allowed, doc_ids=["docA"], limit=5)
    assert len(hits_by_doc) == 5
    assert all(cid.startswith("docA_") for cid, _ in hits_by_doc)
    assert len(executed_sql) == 1
    assert "WHERE doc_id IN" in executed_sql[0]


def test_rewritten_question_cannot_whitelist_history_numbers_in_stage1_and_prose_parens_stay_checked() -> None:
    from auditproof.verifier.deterministic import verify_stage1

    evidence = [
        EvidenceChunk(
            chunk_id="c1",
            doc_id="aapl_2024",
            page=32,
            source_type="table",
            confidence="EXTRACTED",
            unit_scale="millions",
            content="Total net sales | $391,035 | $383,285 | $394,328",
        )
    ]
    citations = [
        Citation(
            citation_id="cit_1",
            doc_id="aapl_2024",
            filename="10-Q4-2024-As-Filed.pdf",
            company="Apple Inc.",
            fiscal_year=2024,
            page=32,
            section="Consolidated Statements of Operations",
            source_type="table",
            confidence="EXTRACTED",
            unit_scale="millions",
            quote="Total net sales | $391,035 | $383,285 | $394,328",
            bbox=[0.0, 0.0, 100.0, 20.0],
        )
    ]

    # Rewritten effective_question echoed an ungrounded figure (777777) from prior user turn;
    # constants_question is the original follow-up ("What about 2023?") so 777777 MUST NOT pass!
    res = verify_stage1(
        answer="Apple net sales were $777,777 million in FY 2023 [cit_1].",
        citations=citations,
        evidence=evidence,
        math_steps=[],
        question="Compare Apple FY 2023 net sales against 777777",
        constants_question="What about 2023?",
    )
    ng = next(c for c in res.checks if c.check_name == "numeric_grounding")
    assert ng.passed is False
    assert "777777" in ng.detail or "777,777" in ng.detail

    # Mermaid node-ID stripping must be scoped strictly inside ```mermaid``` fences, NOT prose!
    from auditproof.verifier.deterministic import _strip_mermaid_syntax_tokens

    assert _strip_mermaid_syntax_tokens("Apple tier1(USD) revenue") == "Apple tier1(USD) revenue"
    fenced_cleaned = _strip_mermaid_syntax_tokens('```mermaid\nflowchart LR\n  N1["1. Business"] --> N2["2. Risks"]\n```')
    assert "N1" not in fenced_cleaned
    assert "N2" not in fenced_cleaned
