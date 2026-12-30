"""Regression tests closing every P1 and P2 finding from independent Sol High review."""

from __future__ import annotations

import threading
import time
from pathlib import Path

import httpx
import pytest

from auditproof.engine.math_sandbox import evaluate_math
from auditproof.engine.orchestrator import AuditOrchestrator, QueryFilters, QueryRequest
from auditproof.ingest.models import UnitScale
from auditproof.llm_client import _enter_stream_within_wall
from auditproof.retrieval.hybrid import _find_primary_statement_chunks, _is_running_header
from auditproof.storage.db import AuditStore
from auditproof.storage.financial_overview import build_workspace_overview
from auditproof.verifier.deterministic import Citation, EvidenceChunk, VerifiedMathResult, verify_stage1
from auditproof.verifier.entailment import _format_evidence_block


def _make_citation(quote: str, *, unit_scale: str | None = "millions") -> Citation:
    return Citation(
        citation_id="cit_1",
        doc_id="doc_1",
        filename="filing.pdf",
        company="Acme Corp",
        fiscal_year=2024,
        page=10,
        section="Item 8",
        source_type="text",
        confidence="EXTRACTED",
        unit_scale=unit_scale,
        quote=quote,
        bbox=[10.0, 10.0, 200.0, 40.0],
    )


def test_stage1_rejects_hallucinated_calendar_date_day() -> None:
    quote = "For the fiscal year ended December 15, 2024, revenue was $100 million."
    ev = [
        EvidenceChunk(
            chunk_id="c1",
            doc_id="doc_1",
            page=10,
            source_type="text",
            confidence="EXTRACTED",
            unit_scale="millions",
            content=quote,
        )
    ]
    cit = [_make_citation(quote)]

    res_bad = verify_stage1(
        answer="For the fiscal year ended December 28, 2024, revenue was $100 million [cit_1].",
        citations=cit,
        evidence=ev,
    )
    ng_bad = next(c for c in res_bad.checks if c.check_name == "numeric_grounding")
    assert ng_bad.passed is False
    assert "December 28" in ng_bad.detail

    res_ok = verify_stage1(
        answer="For the fiscal year ended December 15, 2024, revenue was $100 million [cit_1].",
        citations=cit,
        evidence=ev,
    )
    assert res_ok.passed is True


def test_stage1_rejects_conflicting_explicit_billion_vs_million_scale() -> None:
    quote = "Total revenue was $100 million in FY 2024."
    ev = [
        EvidenceChunk(
            chunk_id="c1",
            doc_id="doc_1",
            page=10,
            source_type="text",
            confidence="EXTRACTED",
            unit_scale=UnitScale.MILLIONS.value,
            content=quote,
        )
    ]
    cit = [_make_citation(quote, unit_scale="millions")]

    res_bad = verify_stage1(
        answer="Total revenue was $100 billion in FY 2024 [cit_1].",
        citations=cit,
        evidence=ev,
    )
    ng_bad = next(c for c in res_bad.checks if c.check_name == "numeric_grounding")
    assert ng_bad.passed is False

    res_ok = verify_stage1(
        answer="Total revenue was $0.1 billion in FY 2024 [cit_1].",
        citations=cit,
        evidence=ev,
    )
    assert res_ok.passed is True


@pytest.fixture
def revenue_disclosure() -> tuple[Citation, EvidenceChunk]:
    quote = "Segment revenue was $47,525 million and total revenue was $60,922 million."
    citation = _make_citation(quote).model_copy(update={"page": 31})
    return citation, EvidenceChunk(
        chunk_id="c31",
        doc_id=citation.doc_id,
        page=citation.page,
        source_type="text",
        confidence="EXTRACTED",
        unit_scale="millions",
        content=quote,
    )


def test_stage1_requires_each_terminal_math_result_in_prose(revenue_disclosure) -> None:
    citation, evidence = revenue_disclosure
    steps = [
        VerifiedMathResult.model_validate(step.model_dump())
        for step in (
            evaluate_math("60922 - 47525", step_id="math_1", unit="millions"),
            evaluate_math("math_1 / 60922 * 100", {"math_1": 13397}, step_id="math_2", unit="%"),
            evaluate_math("47525 - (60922 - 47525)", step_id="math_3", unit="millions"),
        )
    ]
    draft = "Other segments made up 22.0% of revenue. The segment earned ${gap} million more [cit_1]."
    wrong = verify_stage1(draft.format(gap="47,525"), [citation], [evidence], steps)
    assert wrong.verdict == "ABSTAINED"
    numeric = next(check for check in wrong.checks if check.check_name == "numeric_grounding")
    assert not numeric.passed
    assert "math_3=34128" in numeric.detail
    assert "math_1=" not in numeric.detail

    correct = verify_stage1(draft.format(gap="34,128"), [citation], [evidence], steps)
    assert correct.passed, correct.abstention_reason


def test_stage1_ignores_an_unused_math_input_binding(revenue_disclosure) -> None:
    citation, evidence = revenue_disclosure
    unused = VerifiedMathResult(step_id="math_1", result=13397, expression="60922 - 47525")
    reported = VerifiedMathResult(
        step_id="math_2", result=34128, expression="47525 - (60922 - 47525)", inputs={"math_1": 13397}
    )
    result = verify_stage1("The gap was $34,128 million [cit_1].", [citation], [evidence], [unused, reported])
    assert not result.passed
    assert "math_1=13397" in result.abstention_reason


def test_stage1_reused_step_id_cannot_hide_an_unreported_result(revenue_disclosure) -> None:
    citation, evidence = revenue_disclosure
    steps = [
        VerifiedMathResult(step_id="math_1", result=13397, expression="60922 - 47525"),
        VerifiedMathResult(step_id="math_1", result=34128, expression="47525 - (60922 - 47525)"),
    ]
    result = verify_stage1("The gap was $34,128 million [cit_1].", [citation], [evidence], steps)
    assert not result.passed
    assert "math_1=13397" in result.abstention_reason


@pytest.mark.parametrize("alias", ["math_1", "{{math_1}}"])
def test_stage1_recognizes_a_used_math_alias(revenue_disclosure, alias) -> None:
    citation, evidence = revenue_disclosure
    internal = VerifiedMathResult(step_id="math_1", result=13397, expression="60922 - 47525")
    reported = VerifiedMathResult(
        step_id="math_2", result=34128, expression="47525 - other_segments", inputs={"other_segments": alias}
    )
    result = verify_stage1("The gap was $34,128 million [cit_1].", [citation], [evidence], [internal, reported])
    assert result.passed, result.abstention_reason


@pytest.mark.parametrize(
    ("result", "unit", "display", "passes"),
    [
        (78.0096, "%", "77.9%", False),
        (78.0096, "%", "78.0%", True),
        (78.0096, "%", "78.01%", True),
        (78.0096, "%", "78.00%", False),
        (0.780096, "", "78.01%", True),
        (0.780096, "", "78.01 %", True),
        (0.780096, "%", "78.01%", False),
        (51.15, "%", "51%", True),
        (-2.8005, "%", "-2.8%", True),
        (2.8005, "%", "2.80%", True),
        (34128, "million", "$34.13 billion", True),
        (34128, "million", "$34,128 billion", False),
    ],
)
def test_stage1_math_uses_display_precision(revenue_disclosure, result, unit, display, passes) -> None:
    citation, evidence = revenue_disclosure
    step = VerifiedMathResult(step_id="math_1", result=result, unit=unit)
    verification = verify_stage1(f"The result was {display} [cit_1].", [citation], [evidence], [step])
    numeric = next(check for check in verification.checks if check.check_name == "numeric_grounding")
    assert numeric.passed == passes, numeric.detail
    assert verification.passed == passes, verification.abstention_reason


@pytest.mark.parametrize(
    ("reference", "uncited_pages"),
    [("page 31", ()), ("p. 31", ()), ("p.31", ()), ("pp. 31–32", (32,)), ("page 99", (99,))],
)
def test_stage1_checks_page_references_against_verified_citations(
    revenue_disclosure, reference, uncited_pages
) -> None:
    citation, evidence = revenue_disclosure
    result = verify_stage1(f"See the disclosure on {reference} [cit_1].", [citation], [evidence])
    assert result.passed == (not uncited_pages), result.abstention_reason
    if uncited_pages:
        numeric = next(check for check in result.checks if check.check_name == "numeric_grounding")
        assert "Ungrounded page reference(s)" in numeric.detail
        assert all(f"page {page}" in numeric.detail for page in uncited_pages)


def test_stage1_accepts_a_fully_cited_page_range(revenue_disclosure) -> None:
    citation, evidence = revenue_disclosure
    second_citation = citation.model_copy(update={"page": 32, "citation_id": "cit_2"})
    second_chunk = evidence.model_copy(update={"page": 32, "chunk_id": "c32"})
    result = verify_stage1(
        "The disclosures are on pages 31–32 [cit_1] [cit_2].",
        [citation, second_citation],
        [evidence, second_chunk],
    )
    assert result.passed, result.abstention_reason


def test_stage1_uses_only_grounded_page_labels_as_locations(revenue_disclosure) -> None:
    citation, evidence = revenue_disclosure
    printed = evidence.model_copy(update={"content": f"{evidence.content} See printed page 99 on the index."})
    grounded = verify_stage1("See page 99 [cit_1].", [citation], [printed])
    assert grounded.passed, grounded.abstention_reason

    synthesized = verify_stage1(
        "See page 99 [cit_1].",
        [citation],
        [evidence],
        question="What does page 99 show?",
        constants_question="Where is it?",
    )
    assert not synthesized.passed

    wrong_location = verify_stage1(
        "See page 99 [cit_1].",
        [citation],
        [evidence.model_copy(update={"numeric_values": [99]})],
    )
    assert not wrong_location.passed

    wrong_amount = verify_stage1("Revenue was $99 million [cit_1].", [citation], [printed])
    assert not wrong_amount.passed


def test_stage1_a_page_reference_cannot_report_a_math_result(revenue_disclosure) -> None:
    citation, evidence = revenue_disclosure
    step = VerifiedMathResult(step_id="math_1", result=31)
    result = verify_stage1("See page 31 [cit_1].", [citation], [evidence], [step])
    assert not result.passed
    assert "math_1=31" in result.abstention_reason


def test_stage2_evidence_truncation_preserves_trailing_exception() -> None:
    long_middle = "Standard policy text allowing withdrawals. " * 600
    tail_exception = "CRITICAL EXCEPTION: All withdrawals are frozen during an active audit."
    chunk = EvidenceChunk(
        chunk_id="c_long",
        doc_id="doc_1",
        page=12,
        source_type="text",
        confidence="EXTRACTED",
        unit_scale="unknown",
        content="Withdrawals are generally permitted.\n" + long_middle + "\n" + tail_exception,
    )
    formatted = _format_evidence_block([chunk])
    assert "Withdrawals are generally permitted." in formatted
    assert tail_exception in formatted


def test_derived_gross_margin_rejects_currency_and_column_mismatch(tmp_path: Path) -> None:
    store = AuditStore(tmp_path / "test.db")
    ws = store.create_workspace(name="Test Corp", ticker="TST", description="")

    # Case 1: Mixed currencies ($ revenue vs € cost)
    store.upsert_document(
        doc={
            "doc_id": "mixed_curr",
            "filename": "mixed.pdf",
            "company": "Mixed Corp",
            "fiscal_year": 2024,
            "doc_type": "10-K",
            "page_count": 5,
            "workspace_id": ws["workspace_id"],
        },
        toc_nodes=[],
        chunks=[],
        tables=[
            {
                "table_id": "t_curr",
                "page": 2,
                "section": "Consolidated Income Statements",
                "caption": "Consolidated Income Statements (in millions)",
                "unit_scale": "millions",
                "headers": ["Line", "2024"],
                "rows": [
                    ["Revenues", "$100"],
                    ["Cost of services", "€60"],
                ],
                "numeric_rows": [[None, 100.0], [None, 60.0]],
                "bbox": [10.0, 10.0, 500.0, 200.0],
            }
        ],
    )
    ov1 = build_workspace_overview(store, workspace_id=ws["workspace_id"], doc_id="mixed_curr")
    assert all(k["id"] != "gross_margin" for k in ov1["kpis"])
    assert ov1["chart_series"][0]["gross_margin_pct"] is None

    # Case 2: Different columns with same year (Q4 2024 col 1 vs Full Year 2024 col 2)
    store.upsert_document(
        doc={
            "doc_id": "mixed_col",
            "filename": "cols.pdf",
            "company": "Cols Corp",
            "fiscal_year": 2024,
            "doc_type": "10-K",
            "page_count": 5,
            "workspace_id": ws["workspace_id"],
        },
        toc_nodes=[],
        chunks=[],
        tables=[
            {
                "table_id": "t_col",
                "page": 2,
                "section": "Consolidated Income Statements",
                "caption": "Consolidated Income Statements (in millions)",
                "unit_scale": "millions",
                "headers": ["Line", "Three Months Ended Dec 31, 2024", "Year Ended Dec 31, 2024"],
                "rows": [
                    ["Revenues", "$100", ""],
                    ["Cost of services", "", "$60"],
                ],
                "numeric_rows": [[None, 100.0, None], [None, None, 60.0]],
                "bbox": [10.0, 10.0, 500.0, 200.0],
            }
        ],
    )
    ov2 = build_workspace_overview(store, workspace_id=ws["workspace_id"], doc_id="mixed_col")
    assert all(k["id"] != "gross_margin" for k in ov2["kpis"])
    assert ov2["chart_series"][0]["gross_margin_pct"] is None


def test_all_zero_numeric_table_is_preserved_in_table_insights(tmp_path: Path) -> None:
    store = AuditStore(tmp_path / "zeros.db")
    ws = store.create_workspace(name="Zero Loss Corp", ticker="ZLC", description="")
    store.upsert_document(
        doc={
            "doc_id": "zero_doc",
            "filename": "zero.pdf",
            "company": "Zero Loss Corp",
            "fiscal_year": 2024,
            "doc_type": "other",
            "page_count": 4,
            "workspace_id": ws["workspace_id"],
        },
        toc_nodes=[],
        chunks=[],
        tables=[
            {
                "table_id": "t_zero",
                "page": 2,
                "section": "Impairment Summary",
                "caption": "Credit Impairments",
                "unit_scale": "millions",
                "headers": ["Category", "2024", "2023"],
                "rows": [
                    ["Goodwill impairment", "$0", "$0"],
                    ["Intangible impairment", "$0", "$0"],
                    ["Lease impairment", "$0", "$0"],
                ],
                "numeric_rows": [[None, 0.0, 0.0], [None, 0.0, 0.0], [None, 0.0, 0.0]],
                "bbox": [10.0, 10.0, 500.0, 200.0],
            }
        ],
    )
    ov = build_workspace_overview(store, workspace_id=ws["workspace_id"], doc_id="zero_doc")
    assert ov["table_insights"] is not None
    assert len(ov["table_insights"]["rows"]) == 3


def test_enter_stream_within_wall_aborts_slow_headers() -> None:
    release = threading.Event()
    exited = threading.Event()

    class HangingHeaderStream:
        def __enter__(self) -> object:
            release.wait(timeout=2.0)
            return object()

        def __exit__(self, *args: object) -> None:
            exited.set()

    t0 = time.monotonic()
    with pytest.raises(httpx.ReadTimeout, match="LLM stream exceeded total wall timeout"):
        _enter_stream_within_wall(HangingHeaderStream(), wall_timeout=0.05)
    assert time.monotonic() - t0 < 0.8
    release.set()
    assert exited.wait(timeout=1.0)


def test_running_header_and_auditor_mention_do_not_drop_real_disclosures() -> None:
    disclosure = {
        "source_type": "text",
        "content": "Revenue was $17 million.\nACCENTURE 2024 FORM 10-K\nItem 1. Business\n17",
    }
    assert _is_running_header(disclosure) is False

    chunk_map = {
        "c_stmt": {
            "chunk_id": "c_stmt",
            "doc_id": "doc_1",
            "page": 50,
            "section": "Item 8 — Financial Statements",
            "source_type": "table",
            "content": (
                "Consolidated Income Statements\n"
                "See accompanying notes and Auditor's Report.\n"
                "Revenues | $64,896 | $64,111 | $61,594"
            ),
        }
    }
    pinned = _find_primary_statement_chunks(chunk_map, ["income"], ["doc_1"])
    assert pinned == ["c_stmt"]


def test_orchestrator_abstains_on_unresolved_line_marker_and_missing_mermaid(tmp_path: Path) -> None:
    store = AuditStore(tmp_path / "orch.db")
    store.upsert_document(
        doc={
            "doc_id": "aapl_2023",
            "filename": "AAPL_2023.pdf",
            "company": "Apple Inc.",
            "fiscal_year": 2023,
            "doc_type": "10-K",
            "page_count": 10,
        },
        toc_nodes=[],
        chunks=[
            {
                "chunk_id": "aapl_p1_txt_1",
                "page": 1,
                "section": "Item 8",
                "source_type": "text",
                "confidence": "EXTRACTED",
                "unit_scale": "millions",
                "content": "Total net sales were $383,285 million in FY2023.",
                "bbox": [10.0, 10.0, 300.0, 40.0],
            }
        ],
        tables=[],
    )

    class StubLLM:
        def __init__(self, responses: list[str]) -> None:
            self._responses = list(responses)

        def complete(self, prompt: str, **kwargs: object) -> str:
            return self._responses.pop(0)

    # Unresolved [L99] must NOT pass as VERIFIED
    llm_bad_ref = StubLLM([
        '{"answer": "Total net sales were $383,285 million [L1] [L99].", "line_ids": ["L1"], "math_calls": []}'
    ])
    orch = AuditOrchestrator(store=store, llm_client=llm_bad_ref, max_repair_attempts=0)
    resp_ref = orch.run(
        QueryRequest(
            question="What were Apple's total net sales in FY2023?",
            strict_mode=False,
            filters=QueryFilters(company="Apple Inc.", fiscal_years=[2023]),
        )
    )
    assert resp_ref.verdict == "ABSTAINED"
    assert "[L99]" in (resp_ref.abstention_reason or "")

    # Requested Mermaid diagram missing after retries must NOT pass as VERIFIED
    llm_no_diag = StubLLM([
        '{"answer": "Total net sales were $383,285 million [L1].", "line_ids": ["L1"], "math_calls": []}'
    ])
    orch2 = AuditOrchestrator(store=store, llm_client=llm_no_diag, max_repair_attempts=0)
    resp_diag = orch2.run(
        QueryRequest(
            question="Draw a Mermaid flowchart of Apple's FY2023 total net sales.",
            strict_mode=False,
            filters=QueryFilters(company="Apple Inc.", fiscal_years=[2023]),
        )
    )
    assert resp_diag.verdict == "ABSTAINED"
    assert "mermaid" in (resp_diag.abstention_reason or "").lower()


def test_followup_marker_allows_conversational_prefix() -> None:
    from auditproof.engine.orchestrator import _should_rewrite_followup

    assert _should_rewrite_followup("cool what about 2023?")
    assert _should_rewrite_followup("thanks, what about 2023?")
    assert _should_rewrite_followup("ok and what about gaming?")
    assert not _should_rewrite_followup(
        "Create a clean Mermaid flowchart of NVIDIA's fiscal year 2024 business structure across its 5 specialized market segments."
    )


def test_inline_valid_line_and_range_autoresolve_while_invalid_abstains(tmp_path: Path) -> None:
    store = AuditStore(tmp_path / "inline_lines.db")
    store.upsert_document(
        doc={
            "doc_id": "tsla_2025",
            "filename": "TSLA_2025.pdf",
            "company": "Tesla, Inc.",
            "fiscal_year": 2025,
            "doc_type": "10-K",
            "page_count": 5,
        },
        toc_nodes=[],
        chunks=[
            {
                "chunk_id": "tsla_p1_txt_1",
                "page": 1,
                "section": "Item 1A. Risk Factors",
                "source_type": "text",
                "confidence": "EXTRACTED",
                "unit_scale": "unknown",
                "content": (
                    "Tesla autonomous driving technology faces regulatory approval delays.\n"
                    "Global supply chain risks could affect Tesla battery cell production."
                ),
                "bbox": [10.0, 10.0, 400.0, 80.0],
            }
        ],
        tables=[],
    )

    class StubLLM:
        def __init__(self, responses: list[str]) -> None:
            self._responses = list(responses)

        def complete(self, prompt: str, **kwargs: object) -> str:
            return self._responses.pop(0)

    # Valid inline [L1] omitted from line_ids AND valid [L1-L2] range resolve cleanly
    llm_ok = StubLLM([
        '{"answer": "Tesla faces regulatory approval delays and battery supply chain disruptions [L1-L2].", "line_ids": [], "math_calls": []}'
    ])
    orch_ok = AuditOrchestrator(store=store, llm_client=llm_ok, max_repair_attempts=0)
    resp_ok = orch_ok.run(
        QueryRequest(
            question="What are Tesla's main risks?",
            strict_mode=False,
            filters=QueryFilters(doc_ids=["tsla_2025"]),
        )
    )
    assert resp_ok.verdict == "VERIFIED", resp_ok.abstention_reason
    assert "[L1" not in resp_ok.answer
    assert "[cit_1]" in resp_ok.answer

    # Invalid range [L1-L99] where L99 does not exist MUST still abstain
    llm_bad_range = StubLLM([
        '{"answer": "Tesla faces regulatory approval delays [L1-L99].", "line_ids": ["L1"], "math_calls": []}'
    ])
    orch_bad = AuditOrchestrator(store=store, llm_client=llm_bad_range, max_repair_attempts=0)
    resp_bad = orch_bad.run(
        QueryRequest(
            question="What are Tesla's main risks?",
            strict_mode=False,
            filters=QueryFilters(doc_ids=["tsla_2025"]),
        )
    )
    assert resp_bad.verdict == "ABSTAINED"
    assert "L1-L99" in (resp_bad.abstention_reason or "")


def test_alias_chained_math_step_preserves_intermediate_provenance(tmp_path: Path) -> None:
    store = AuditStore(tmp_path / "alias_math.db")
    store.upsert_document(
        doc={
            "doc_id": "nvda_2024",
            "filename": "NVDA_2024.pdf",
            "company": "NVIDIA",
            "fiscal_year": 2024,
            "doc_type": "10-K",
            "page_count": 5,
        },
        toc_nodes=[],
        chunks=[
            {
                "chunk_id": "nvda_p179_t3",
                "page": 179,
                "section": "Note 17 - Segment Information",
                "source_type": "table",
                "confidence": "EXTRACTED",
                "unit_scale": "millions",
                "content": (
                    "Gaming | 10,447\n"
                    "Automotive | 1,091\n"
                    "Total revenue | 60,922"
                ),
                "bbox": [10.0, 10.0, 400.0, 120.0],
            }
        ],
        tables=[],
    )

    class StubLLM:
        def complete(self, prompt: str, **kwargs: object) -> str:
            return (
                '{"answer": "Gaming and Automotive combined represented {{math_2}} of NVIDIA FY2024 revenue [L1] [L2] [L3].",'
                ' "line_ids": ["L1", "L2", "L3"],'
                ' "math_calls": ['
                '  {"step_id": "math_1", "description": "Sum segments", "expression": "10447 + 1091", "inputs": {}, "unit": "millions"},'
                '  {"step_id": "math_2", "description": "Share of total", "expression": "(combined / 60922) * 100", "inputs": {"combined": "math_1"}, "unit": "%"}'
                " ]}"
            )

    orch = AuditOrchestrator(store=store, llm_client=StubLLM(), max_repair_attempts=0)
    resp = orch.run(
        QueryRequest(
            question="What percentage of NVIDIA's FY2024 total revenue came from Gaming and Automotive combined?",
            strict_mode=False,
            filters=QueryFilters(doc_ids=["nvda_2024"]),
        )
    )
    assert resp.verdict == "VERIFIED", resp.abstention_reason
    assert "18.94%" in resp.answer


def test_primary_statement_skips_page_number_stubs_and_pins_segments_and_lose_money() -> None:
    from auditproof.retrieval.hybrid import (
        _detect_required_statements,
        _find_primary_statement_chunks,
        _is_mangled_prose_table,
    )

    assert "income" in _detect_required_statements("did nvidia lose money in 2024?")
    assert "segment" in _detect_required_statements(
        "Create a Mermaid flowchart of NVIDIA's 5 specialized market segments."
    )

    chunk_map = {
        "p150_stub": {
            "chunk_id": "p150_stub",
            "doc_id": "nvda",
            "page": 150,
            "section": "Consolidated Statements of Income",
            "source_type": "text",
            "content": "50",
        },
        "p150_table": {
            "chunk_id": "p150_table",
            "doc_id": "nvda",
            "page": 150,
            "section": "Consolidated Statements of Income",
            "source_type": "table",
            "content": (
                "NVIDIA Corporation and Subsidiaries\nConsolidated Statements of Income\n"
                "(In millions)\n| Line | FY2024 | FY2023 |\n| Revenue | $60,922 | $26,974 |\n"
                "| Net income | $29,760 | $4,368 |\n" + ("| Detail | 1,000 | 900 |\n" * 8)
            ),
        },
        "p179_stub": {
            "chunk_id": "p179_stub",
            "doc_id": "nvda",
            "page": 179,
            "section": "Note 17 - Segment Information",
            "source_type": "text",
            "content": "79",
        },
        "p179_geo": {
            "chunk_id": "p179_geo",
            "doc_id": "nvda",
            "page": 179,
            "section": "Note 17 - Segment Information",
            "source_type": "table",
            "content": (
                "Revenue by geographic areas was as follows:\n"
                "| Country | FY2024 | FY2023 |\n| United States | 26,966 | 8,292 |\n"
                "| Taiwan | 13,405 | 6,986 |\n| Total revenue | 60,922 | 26,974 |\n"
                + ("| Region | 5,000 | 4,000 |\n" * 6)
            ),
        },
        "p179_spec": {
            "chunk_id": "p179_spec",
            "doc_id": "nvda",
            "page": 179,
            "section": "Note 17 - Segment Information",
            "source_type": "table",
            "content": (
                "The following table summarizes revenue by each of the specialized markets we serve:\n"
                "| Market | FY2024 | FY2023 |\n| Data Center | 47,525 | 15,005 |\n"
                "| Gaming | 10,447 | 9,067 |\n| Professional Visualization | 1,553 | 1,544 |\n"
                "| Automotive | 1,091 | 903 |\n| OEM and Other | 306 | 455 |\n"
                "| Total revenue | 60,922 | 26,974 |"
            ),
        },
    }
    assert _find_primary_statement_chunks(chunk_map, ["income"], ["nvda"]) == ["p150_table"]
    assert _find_primary_statement_chunks(chunk_map, ["segment"], ["nvda"]) == ["p179_spec"]

    mangled_chunk = {
        "source_type": "table",
        "content": (
            "| The | Compan | y hold | s | loans |  | and |  | other | invest | ments | with | PIK |\n"
            "| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |\n"
            "| that | have | contrac | tual | income |  | in |  | each | period | ended | Dec | ember |"
        ),
    }
    clean_yield_table = {
        "source_type": "table",
        "content": (
            "| Metric | Dec 31, 2025 | Dec 31, 2024 |\n"
            "| --- | --- | --- |\n"
            "| Weighted average yield on debt portfolio | 9.6% | 10.6% |\n"
            "| Weighted average yield on total portfolio | 9.3% | 10.3% |"
        ),
    }
    assert _is_mangled_prose_table(mangled_chunk) is True
    assert _is_mangled_prose_table(clean_yield_table) is False


def test_stage1_normalizes_abbreviated_and_full_calendar_months() -> None:
    quote = "Year Ended Jan 28, 2024: Total revenue $60,922 million, Net income $29,760 million."
    ev = [
        EvidenceChunk(
            chunk_id="nvda_inc",
            doc_id="nvda_2024",
            page=150,
            source_type="table",
            confidence="EXTRACTED",
            unit_scale="millions",
            content=quote,
        )
    ]
    cit = [_make_citation(quote).model_copy(update={"doc_id": "nvda_2024", "page": 150, "source_type": "table"})]

    # "January 28, 2024" matches "Jan 28, 2024"
    res_ok = verify_stage1(
        answer="For the fiscal year ended January 28, 2024, NVIDIA did not lose money; net income was $29,760 million [cit_1].",
        citations=cit,
        evidence=ev,
    )
    assert res_ok.passed is True, res_ok.abstention_reason

    # Wrong year ("January 28, 2025") or wrong day ("January 15, 2024") STILL fails closed
    res_wrong_year = verify_stage1(
        answer="For the fiscal year ended January 28, 2025, net income was $29,760 million [cit_1].",
        citations=cit,
        evidence=ev,
    )
    assert res_wrong_year.passed is False

    res_wrong_day = verify_stage1(
        answer="For the fiscal year ended January 15, 2024, net income was $29,760 million [cit_1].",
        citations=cit,
        evidence=ev,
    )
    assert res_wrong_day.passed is False


def test_math_placeholder_avoids_singular_plural_double_unit() -> None:
    from auditproof.engine.math_sandbox import MathStep
    from auditproof.engine.orchestrator import _substitute_math_placeholders

    steps = [
        MathStep(
            step_id="math_1",
            description="Combined revenue",
            expression="10447 + 1553 + 1091 + 306",
            inputs={},
            result=13397.0,
            unit="millions",
        ),
        MathStep(
            step_id="math_2",
            description="Difference",
            expression="33195104 - 31701360",
            inputs={},
            result=1493744.0,
            unit="thousands",
        ),
    ]
    rendered = _substitute_math_placeholders(
        "Combined revenue was ${{math_1}} million, and the difference was ${{math_2}} thousand.",
        steps,
    )
    assert "millions million" not in rendered
    assert "thousands thousand" not in rendered
    assert "$13397 million" in rendered
    assert "$1,493,744 thousand" in rendered

    # P2.2: "USD millions" and "$" currency prefix must not double-render
    steps_p2 = [
        MathStep(
            step_id="math_3",
            description="USD millions",
            expression="60 + 2",
            inputs={},
            result=62.0,
            unit="USD millions",
        ),
        MathStep(
            step_id="math_4",
            description="Dollar unit",
            expression="60 + 2",
            inputs={},
            result=62.0,
            unit="$",
        ),
    ]
    rendered_p2 = _substitute_math_placeholders(
        "Amount was {{math_3}} USD millions and ${{math_4}}.",
        steps_p2,
    )
    assert "USD millions USD millions" not in rendered_p2
    assert "$62 $" not in rendered_p2
    assert "62 USD millions" in rendered_p2
    assert "$62." in rendered_p2


def test_p1_math_alias_cannot_hide_ungrounded_noop_or_override_prior_step(tmp_path: Path) -> None:
    store = AuditStore(tmp_path / "p1_alias.db")
    store.upsert_document(
        doc={
            "doc_id": "acme_2024",
            "filename": "ACME_2024.pdf",
            "company": "Acme Corp",
            "fiscal_year": 2024,
            "doc_type": "10-K",
            "page_count": 5,
        },
        toc_nodes=[],
        chunks=[
            {
                "chunk_id": "acme_p1_txt_1",
                "page": 1,
                "section": "Item 8",
                "source_type": "text",
                "confidence": "EXTRACTED",
                "unit_scale": "millions",
                "content": "Acme Corp revenue was $100 million and cost was $40 million in 2024.",
                "bbox": [10.0, 10.0, 300.0, 40.0],
            }
        ],
        tables=[],
    )

    class StubLLM:
        def __init__(self, reply: str) -> None:
            self._reply = reply

        def complete(self, prompt: str, **kwargs: object) -> str:
            return self._reply

    # 1) Bare constant noop seed=1234 aliased into value + 1 must NOT pass
    reply_noop = (
        '{"answer": "Result was {{math_2}} [L1].", "line_ids": ["L1"], "math_calls": ['
        '{"step_id": "seed", "description": "seed", "expression": "1234", "inputs": {}, "unit": ""},'
        '{"step_id": "math_2", "description": "add", "expression": "value + 1", "inputs": {"value": "seed"}, "unit": ""}'
        "]}"
    )
    resp_noop = AuditOrchestrator(store=store, llm_client=StubLLM(reply_noop), max_repair_attempts=0).run(
        QueryRequest(question="What was Acme revenue?", strict_mode=False, filters=QueryFilters(doc_ids=["acme_2024"]))
    )
    assert resp_noop.verdict == "ABSTAINED"

    # 2) Binding a grounded literal under an earlier step's name (math_1=100) must NOT hide math_1=60
    reply_shadow = (
        '{"answer": "Total was {{math_2}} [L1].", "line_ids": ["L1"], "math_calls": ['
        '{"step_id": "math_1", "description": "gross profit", "expression": "100 - 40", "inputs": {}, "unit": "millions"},'
        '{"step_id": "math_2", "description": "double", "expression": "math_1 + 40", "inputs": {"math_1": 100}, "unit": "millions"}'
        "]}"
    )
    resp_shadow = AuditOrchestrator(store=store, llm_client=StubLLM(reply_shadow), max_repair_attempts=0).run(
        QueryRequest(question="What was Acme gross profit?", strict_mode=False, filters=QueryFilters(doc_ids=["acme_2024"]))
    )
    assert resp_shadow.verdict == "ABSTAINED"
    assert "math_1=60" in (resp_shadow.abstention_reason or "")


def test_p1_math_rejects_opposite_sign_without_negative_direction() -> None:
    quote = "Revenue was $11 million in 2024 and $73 million in 2023."
    ev = [
        EvidenceChunk(
            chunk_id="c1",
            doc_id="doc_1",
            page=1,
            source_type="text",
            confidence="EXTRACTED",
            unit_scale="millions",
            content=quote,
        )
    ]
    cit = [_make_citation(quote).model_copy(update={"page": 1})]
    step = VerifiedMathResult(step_id="math_1", result=-62.0, unit="millions", expression="11 - 73")

    res_bad = verify_stage1("The change was positive 62 million [cit_1].", cit, ev, [step])
    assert res_bad.passed is False

    res_ok_neg = verify_stage1("The change was -62 million [cit_1].", cit, ev, [step])
    assert res_ok_neg.passed is True, res_ok_neg.abstention_reason

    res_ok_dec = verify_stage1("Revenue decreased by 62 million [cit_1].", cit, ev, [step])
    assert res_ok_dec.passed is True, res_ok_dec.abstention_reason


def test_p1_same_page_chunk_isolation_unknown_cit_and_full_line_ranges(tmp_path: Path) -> None:
    # 1) Unknown [cit_99] fails citation_existence; pinned chunk_id blocks sibling chunk leakage
    c_a = EvidenceChunk(
        chunk_id="c_a",
        doc_id="doc_1",
        page=1,
        source_type="text",
        confidence="EXTRACTED",
        unit_scale="millions",
        content="Acme Inc.\nGeneral company overview with no figures.",
    )
    c_b = EvidenceChunk(
        chunk_id="c_b",
        doc_id="doc_1",
        page=1,
        source_type="text",
        confidence="EXTRACTED",
        unit_scale="millions",
        content="Acme Inc.\nOther segment revenue was $763 million.",
    )
    cit_a = _make_citation("Acme Inc.").model_copy(update={"page": 1})
    res_leak = verify_stage1(
        "Revenue was $763 million [cit_1].",
        [cit_a],
        [c_a, c_b],
        citation_chunk_ids={"cit_1": "c_a"},
    )
    assert res_leak.passed is False

    res_bad_cit = verify_stage1(
        "Acme Inc. overview [cit_1] [cit_99].",
        [cit_a],
        [c_a],
        citation_chunk_ids={"cit_1": "c_a"},
    )
    assert res_bad_cit.passed is False
    assert "cit_99" in (res_bad_cit.abstention_reason or "")

    # 2) [L1-L3] emits all 3 lines across chunks
    store = AuditStore(tmp_path / "ranges.db")
    store.upsert_document(
        doc={
            "doc_id": "d_rng",
            "filename": "rng.pdf",
            "company": "Acme Corp",
            "fiscal_year": 2024,
            "doc_type": "10-K",
            "page_count": 2,
        },
        toc_nodes=[],
        chunks=[
            {
                "chunk_id": "d_rng_p1",
                "page": 1,
                "section": "Item 1A",
                "source_type": "text",
                "confidence": "EXTRACTED",
                "unit_scale": "unknown",
                "content": (
                    "Acme faces severe global supply chain disruptions across semiconductor manufacturing partners.\n"
                    "Acme faces escalating cross-border import tariffs and export control licensing restrictions."
                ),
                "bbox": [10.0, 10.0, 300.0, 60.0],
            },
            {
                "chunk_id": "d_rng_p2",
                "page": 2,
                "section": "Item 1A",
                "source_type": "text",
                "confidence": "EXTRACTED",
                "unit_scale": "unknown",
                "content": "Acme risk line three about regulatory compliance.",
                "bbox": [10.0, 10.0, 300.0, 40.0],
            },
        ],
        tables=[],
    )

    class StubRangeLLM:
        def complete(self, prompt: str, **kwargs: object) -> str:
            return '{"answer": "Acme faces supply, tariff, and regulatory risks [L1-L3].", "line_ids": [], "math_calls": []}'

    resp = AuditOrchestrator(store=store, llm_client=StubRangeLLM(), max_repair_attempts=0).run(
        QueryRequest(question="What risks does Acme face?", strict_mode=False, filters=QueryFilters(doc_ids=["d_rng"]))
    )
    assert resp.verdict == "VERIFIED", resp.abstention_reason
    assert len(resp.citations) == 3
    assert {c.page for c in resp.citations} == {1, 2}


def test_p1_dates_without_comma_future_years_and_question_pages_fail_closed() -> None:
    quote = "For the year ended Jan 28 2025, revenue was $100 million."
    ev = [
        EvidenceChunk(
            chunk_id="c1",
            doc_id="doc_1",
            page=1,
            source_type="text",
            confidence="EXTRACTED",
            unit_scale="millions",
            content=quote,
        )
    ]
    cit = [_make_citation(quote).model_copy(update={"page": 1, "fiscal_year": 2025})]

    # Comma-less mismatched date year must FAIL
    res_date = verify_stage1("For January 28 2024, revenue was $100 million [cit_1].", cit, ev)
    assert res_date.passed is False

    # Future years FY2049 / in 2031 in answer must FAIL
    res_fy = verify_stage1("In FY2049 revenue was $100 million [cit_1].", cit, ev, question="What was revenue?")
    assert res_fy.passed is False
    res_2031 = verify_stage1("In 2031 revenue was $100 million [cit_1].", cit, ev, question="What was revenue?")
    assert res_2031.passed is False

    # Echoing page 99 from the user's question with a page 1 citation must FAIL
    res_page = verify_stage1(
        "The disclosure is on page 99 [cit_1].",
        cit,
        ev,
        question="Is the disclosure on page 99?",
        constants_question="Is the disclosure on page 99?",
    )
    assert res_page.passed is False


def test_p1_followup_rewrite_guards_and_stage2_three_chunk_preservation(tmp_path: Path) -> None:
    from auditproof.engine.orchestrator import ConversationTurn, _resolve_confidence, _sanitize_conversation_history
    from auditproof.retrieval.hybrid import _is_tiny_page_stub

    # Direct API disagreement history pair is dropped
    sanitized = _sanitize_conversation_history([
        ConversationTurn(role="user", content="What was revenue?"),
        ConversationTurn(role="assistant", content="The sources disagreed on revenue."),
    ])
    assert sanitized == []

    # Rewrite changing FY24 -> FY2025, dropping mind map, or injecting $900 million is rejected
    store = AuditStore(tmp_path / "rw.db")

    class BadRewriteLLM:
        def __init__(self, out: str) -> None:
            self._out = out

        def complete(self, prompt: str, **kwargs: object) -> str:
            return f'{{"standalone_question": "{self._out}"}}'

    history = [
        ConversationTurn(role="user", content="What was NVIDIA revenue in 2024?"),
        ConversationTurn(role="assistant", content="NVIDIA revenue was $60,922 million [cit_1]."),
    ]
    orch_fy = AuditOrchestrator(store=store, llm_client=BadRewriteLLM("What was NVIDIA revenue in FY2025?"))
    assert orch_fy._rewrite_followup_question("and what about FY24?", history) == "and what about FY24?"

    orch_mm = AuditOrchestrator(store=store, llm_client=BadRewriteLLM("Summarize NVIDIA segments in prose."))
    assert orch_mm._rewrite_followup_question("now make a mind map of it", history) == "now make a mind map of it"

    orch_num = AuditOrchestrator(store=store, llm_client=BadRewriteLLM("Was NVIDIA revenue $900 million in 2023?"))
    assert orch_num._rewrite_followup_question("and what about 2023?", history) == "and what about 2023?"

    # Stage 2 preserves trailing exception on 3rd long cited chunk
    chunks = [
        EvidenceChunk(chunk_id="c1", doc_id="d", page=1, source_type="text", confidence="EXTRACTED", content="Policy A. " * 700),
        EvidenceChunk(chunk_id="c2", doc_id="d", page=2, source_type="text", confidence="EXTRACTED", content="Policy B. " * 700),
        EvidenceChunk(chunk_id="c3", doc_id="d", page=3, source_type="text", confidence="EXTRACTED", content=("Policy C. " * 700) + " EXCEPTION: Withdrawals frozen during audit."),
    ]
    formatted = _format_evidence_block(chunks)
    assert "c3" in formatted
    assert "Withdrawals frozen during audit." in formatted

    # P2 checks: compact pipe row not treated as stub; chart_vlm always INFERRED
    assert _is_tiny_page_stub("| NI | 3.25 |") is False
    assert _is_tiny_page_stub("50") is True
    assert _resolve_confidence("EXTRACTED", "chart_vlm") == "INFERRED"


def test_math_spaced_inputs_unicode_div_and_benign_syntax_repair(tmp_path: Path) -> None:
    store = AuditStore(tmp_path / "msft_math.db")
    store.upsert_document(
        doc={
            "doc_id": "msft_2024",
            "filename": "MSFT_2024.pdf",
            "company": "Microsoft",
            "fiscal_year": 2024,
            "doc_type": "10-K",
            "page_count": 100,
        },
        toc_nodes=[],
        chunks=[
            {
                "chunk_id": "msft_p85_txt_2",
                "page": 85,
                "section": "Note 18 — Segment Information",
                "source_type": "text",
                "confidence": "EXTRACTED",
                "unit_scale": "millions",
                "content": (
                    "Productivity and Business Processes: Revenue $77,728 million, Operating Income $40,540 million.\n"
                    "Intelligent Cloud: Revenue $105,362 million, Operating Income $49,584 million."
                ),
                "bbox": [10.0, 10.0, 400.0, 80.0],
            }
        ],
        tables=[],
    )

    class StubLLM:
        def __init__(self, responses: list[str]) -> None:
            self._responses = list(responses)
            self.calls = 0

        def complete(self, prompt: str, **kwargs: object) -> str:
            self.calls += 1
            return self._responses.pop(0)

    # 1) Spaced input keys + Unicode ÷ normalize cleanly on attempt 0
    llm_spaced = StubLLM([
        '{"answer": "Productivity operating margin was {{math_1}} [L1].", "line_ids": ["L1"], '
        '"math_calls": [{"step_id": "math_1", "description": "Margin", '
        '"expression": "(Operating Income \u00f7 Revenue) * 100", '
        '"inputs": {"Operating Income": 40540, "Revenue": 77728}, "unit": "%"}]}'
    ])
    resp_spaced = AuditOrchestrator(store=store, llm_client=llm_spaced, max_repair_attempts=0).run(
        QueryRequest(question="What was Productivity operating margin?", strict_mode=False, filters=QueryFilters(doc_ids=["msft_2024"]))
    )
    assert resp_spaced.verdict == "VERIFIED", resp_spaced.abstention_reason
    assert "52.16%" in resp_spaced.answer

    # 2) Prose-only 'Operating Income / Revenue' without inputs triggers 1 repair retry and succeeds
    llm_repair = StubLLM([
        '{"answer": "Productivity operating margin was {{math_1}} [L1].", "line_ids": ["L1"], '
        '"math_calls": [{"step_id": "math_1", "description": "Margin", '
        '"expression": "Operating Income / Revenue", "inputs": {}, "unit": "%"}]}',
        '{"answer": "Productivity operating margin was {{math_1}} [L1].", "line_ids": ["L1"], '
        '"math_calls": [{"step_id": "math_1", "description": "Margin", '
        '"expression": "(40540 / 77728) * 100", "inputs": {}, "unit": "%"}]}',
    ])
    resp_repaired = AuditOrchestrator(store=store, llm_client=llm_repair, max_repair_attempts=1).run(
        QueryRequest(question="What was Productivity operating margin?", strict_mode=False, filters=QueryFilters(doc_ids=["msft_2024"]))
    )
    assert resp_repaired.verdict == "VERIFIED", resp_repaired.abstention_reason
    assert llm_repair.calls == 2

    # 3) Real security attack (__import__) STILL abstains immediately with 0 retries
    llm_attack = StubLLM([
        '{"answer": "Result {{math_1}} [L1].", "line_ids": ["L1"], '
        '"math_calls": [{"step_id": "math_1", "description": "hack", '
        '"expression": "__import__(\'os\').system(\'echo hi\')", "inputs": {}, "unit": ""}]}',
        '{"answer": "Should never be called", "line_ids": ["L1"], "math_calls": []}',
    ])
    resp_attack = AuditOrchestrator(store=store, llm_client=llm_attack, max_repair_attempts=1).run(
        QueryRequest(question="What was Productivity operating margin?", strict_mode=False, filters=QueryFilters(doc_ids=["msft_2024"]))
    )
    assert resp_attack.verdict == "ABSTAINED"
    assert llm_attack.calls == 1


def test_sec_accession_filename_year_inference_never_parses_cik_as_year() -> None:
    from auditproof.api import _infer_year_from_filename

    # SEC EDGAR accession 0001193125-24-242888.pdf must infer 2024, NEVER 1931 from CIK
    assert _infer_year_from_filename("0001193125-24-242888.pdf") == 2024
    assert _infer_year_from_filename("0000320193-23-000106.pdf") == 2023
    assert _infer_year_from_filename("NVIDIA-2024-Annual-Report.pdf") == 2024
    assert _infer_year_from_filename("banner_2048px.pdf") == 0

    # Pre-1990 corrupted fiscal_year on already-ingested doc must not falsely reject 2024
    quote = "Productivity and Business Processes: $77,728 revenue, $40,540 operating income."
    ev = [
        EvidenceChunk(
            chunk_id="msft_p85_txt_2",
            doc_id="msft",
            page=85,
            source_type="text",
            confidence="EXTRACTED",
            unit_scale="millions",
            content="Year Ended June 30, 2024 | 2023 | 2022",
        ),
        EvidenceChunk(
            chunk_id="msft_p85_txt_3",
            doc_id="msft",
            page=85,
            source_type="text",
            confidence="EXTRACTED",
            unit_scale="millions",
            content=quote,
        ),
    ]
    cit = [
        _make_citation(quote).model_copy(
            update={"doc_id": "msft", "page": 85, "fiscal_year": 1931}
        )
    ]
    res = verify_stage1(
        "In fiscal year 2024, Productivity revenue was $77,728 million [cit_1].",
        cit,
        ev,
        question="What was Productivity revenue in fiscal year 2024?",
    )
    assert res.passed is True, res.abstention_reason


def test_bare_ratio_with_percent_unit_never_verifies_100x_understated_pct(tmp_path: Path) -> None:
    store = AuditStore(tmp_path / "ratio_pct.db")
    store.upsert_document(
        doc={
            "doc_id": "msft_2024",
            "filename": "MSFT_2024.pdf",
            "company": "Microsoft",
            "fiscal_year": 2024,
            "doc_type": "10-K",
            "page_count": 100,
        },
        toc_nodes=[],
        chunks=[
            {
                "chunk_id": "msft_p85",
                "page": 85,
                "section": "Note 18",
                "source_type": "text",
                "confidence": "EXTRACTED",
                "unit_scale": "millions",
                "content": "Productivity and Business Processes: Revenue $77,728 million, Operating Income $40,540 million.",
                "bbox": [10.0, 10.0, 400.0, 60.0],
            }
        ],
        tables=[],
    )

    class StubLLM:
        def __init__(self, responses: list[str]) -> None:
            self._responses = list(responses)

        def complete(self, prompt: str, **kwargs: object) -> str:
            return self._responses.pop(0)

    # Bare ratio(40540, 77728) with unit="%" must NOT pass as "0.52%"; repair fixes to margin() -> 52.16%
    llm = StubLLM([
        '{"answer": "Operating margin was {{math_1}} [L1].", "line_ids": ["L1"], '
        '"math_calls": [{"step_id": "math_1", "description": "Margin", "expression": "ratio(40540, 77728)", "inputs": {}, "unit": "%"}]}',
        '{"answer": "Operating margin was {{math_1}} [L1].", "line_ids": ["L1"], '
        '"math_calls": [{"step_id": "math_1", "description": "Margin", "expression": "margin(40540, 77728)", "inputs": {}, "unit": "%"}]}',
    ])
    resp = AuditOrchestrator(store=store, llm_client=llm, max_repair_attempts=1).run(
        QueryRequest(question="What was Productivity operating margin?", strict_mode=False, filters=QueryFilters(doc_ids=["msft_2024"]))
    )
    assert resp.verdict == "VERIFIED", resp.abstention_reason
    assert "52.16%" in resp.answer
    assert "0.52%" not in resp.answer


def test_exploratory_route_injects_non_literal_guidance_into_prompt(tmp_path: Path) -> None:
    store = AuditStore(tmp_path / "exp_hint.db")
    store.upsert_document(
        doc={
            "doc_id": "goog_2024",
            "filename": "goog-10-k-2024.pdf",
            "company": "Alphabet Inc.",
            "fiscal_year": 2024,
            "doc_type": "10-K",
            "page_count": 99,
        },
        toc_nodes=[],
        chunks=[
            {
                "chunk_id": "goog_p81_txt_3",
                "page": 81,
                "section": "Note 10. Commitments and Contingencies",
                "source_type": "text",
                "confidence": "EXTRACTED",
                "unit_scale": "millions",
                "content": "The U.S. District Court ruled against Google in the DOJ search antitrust litigation in August 2024.",
                "bbox": [10.0, 10.0, 400.0, 60.0],
            }
        ],
        tables=[],
    )

    seen_prompts: list[str] = []

    class CaptureLLM:
        def complete(self, prompt: str, **kwargs: object) -> str:
            seen_prompts.append(prompt)
            return '{"answer": "A standout disclosure on page 81 is the August 2024 DOJ search antitrust ruling against Google [L1].", "line_ids": ["L1"], "math_calls": []}'

    resp = AuditOrchestrator(store=store, llm_client=CaptureLLM(), max_repair_attempts=0).run(
        QueryRequest(
            question="Okay so can you tell me some shocking news about this PDF with the evidence?",
            strict_mode=False,
            filters=QueryFilters(doc_ids=["goog_2024"]),
        )
    )
    assert resp.verdict == "VERIFIED", resp.abstention_reason
    assert any("EXPLORATORY QUESTION:" in p and "shocking" in p for p in seen_prompts)


def test_numeric_grounding_repair_points_to_uncited_table_line_instead_of_math_calls(
    tmp_path: Path,
) -> None:
    store = AuditStore(tmp_path / "uncited_raw_num.db")
    store.upsert_document(
        doc={
            "doc_id": "goog_2024",
            "filename": "goog-10-k-2024.pdf",
            "company": "Alphabet Inc.",
            "fiscal_year": 2024,
            "doc_type": "10-K",
            "page_count": 99,
        },
        toc_nodes=[],
        chunks=[
            {
                "chunk_id": "goog_p39_txt_4",
                "page": 39,
                "section": "Item 7. MD&A",
                "source_type": "text",
                "confidence": "EXTRACTED",
                "unit_scale": "millions",
                "content": "Cost of revenues increased significantly in 2024 due to TAC and data center expenses.",
                "bbox": [10.0, 10.0, 400.0, 50.0],
            },
            {
                "chunk_id": "goog_p54_t1",
                "page": 54,
                "section": "Consolidated Statements of Income",
                "source_type": "table",
                "confidence": "EXTRACTED",
                "unit_scale": "millions",
                "content": "| Cost of revenues | 126,203 | 133,332 | 146,306 |",
                "bbox": [10.0, 60.0, 400.0, 90.0],
            },
        ],
        tables=[],
    )

    prompts: list[str] = []

    class RepairLLM:
        def complete(self, prompt: str, **kwargs: object) -> str:
            prompts.append(prompt)
            if len(prompts) == 1:
                return (
                    '{"answer": "Cost of revenues rose from $133,332 million to $146,306 million [L1].", '
                    '"line_ids": ["L1"], "math_calls": []}'
                )
            return (
                '{"answer": "Cost of revenues rose from $133,332 million to $146,306 million [L1] [L2].", '
                '"line_ids": ["L1", "L2"], "math_calls": []}'
            )

    resp = AuditOrchestrator(store=store, llm_client=RepairLLM(), max_repair_attempts=1).run(
        QueryRequest(
            question="What happened to cost of revenues?",
            strict_mode=False,
            filters=QueryFilters(doc_ids=["goog_2024"]),
        )
    )
    assert resp.verdict == "VERIFIED", resp.abstention_reason
    assert len(prompts) == 2
    assert "RAW PRINTED FIGURES in evidence line(s) L2" in prompts[1]
    assert "Do NOT put raw printed numbers into math_calls" in prompts[1]


def test_prepush_p1_arabic_amounts_chart_years_zero_fy_and_plain_division_pct(
    tmp_path: Path,
) -> None:
    # 1) Arabic-Indic and Western amounts followed by مليون after من must NOT be skipped as years
    quote = "Revenues were $100 million in 2024."
    ev_text = EvidenceChunk(
        chunk_id="c1",
        doc_id="d1",
        page=1,
        source_type="text",
        confidence="EXTRACTED",
        unit_scale="millions",
        content=quote,
    )
    cit_2024 = _make_citation(quote).model_copy(update={"doc_id": "d1", "page": 1, "fiscal_year": 2024})
    res_ar_indic = verify_stage1(
        "انخفضت الإيرادات من ٢٠٢٥ مليون إلى ١٠٠ مليون [cit_1].",
        [cit_2024],
        [ev_text],
    )
    assert res_ar_indic.passed is False

    res_ar_west = verify_stage1(
        "انخفضت الإيرادات من 2024 مليون إلى 100 مليون [cit_1].",
        [cit_2024],
        [ev_text],
    )
    assert res_ar_west.passed is False

    # 2) Uncited chart_vlm sibling on same page must NEVER authorize FY2049,
    #    and fiscal_year=0 or 1931 must STILL reject FY2049
    ev_chart = EvidenceChunk(
        chunk_id="c_chart",
        doc_id="d1",
        page=1,
        source_type="chart_vlm",
        confidence="INFERRED",
        unit_scale="millions",
        content="Chart estimate FY2049 revenue $100 million.",
    )
    res_chart_fy = verify_stage1(
        "In FY2049 revenue was $100 million [cit_1].",
        [cit_2024],
        [ev_text, ev_chart],
        question="What was FY2049 revenue?",
    )
    assert res_chart_fy.passed is False

    for bad_fy in (0, 1931):
        cit_bad_fy = cit_2024.model_copy(update={"fiscal_year": bad_fy})
        res_bad_fy = verify_stage1(
            "In FY2049 revenue was $100 million [cit_1].",
            [cit_bad_fy],
            [ev_text],
            question="What was FY2049 revenue?",
        )
        assert res_bad_fy.passed is False

    # 3) Plain unscaled division '40540 / 77728' with unit='%' must NOT verify 0.52%
    store = AuditStore(tmp_path / "div_pct.db")
    store.upsert_document(
        doc={
            "doc_id": "msft_div",
            "filename": "MSFT_2024.pdf",
            "company": "Microsoft",
            "fiscal_year": 2024,
            "doc_type": "10-K",
            "page_count": 100,
        },
        toc_nodes=[],
        chunks=[
            {
                "chunk_id": "msft_p85",
                "page": 85,
                "section": "Note 18",
                "source_type": "text",
                "confidence": "EXTRACTED",
                "unit_scale": "millions",
                "content": "Productivity Revenue $77,728 million, Operating Income $40,540 million.",
                "bbox": [10.0, 10.0, 400.0, 60.0],
            }
        ],
        tables=[],
    )

    class DivStubLLM:
        def __init__(self, replies: list[str]) -> None:
            self._replies = list(replies)

        def complete(self, prompt: str, **kwargs: object) -> str:
            return self._replies.pop(0)

    llm_div = DivStubLLM([
        '{"answer": "Margin was {{math_1}} [L1].", "line_ids": ["L1"], '
        '"math_calls": [{"step_id": "math_1", "description": "Margin", "expression": "40540 / 77728", "inputs": {}, "unit": "%"}]}'
    ])
    resp_div = AuditOrchestrator(store=store, llm_client=llm_div, max_repair_attempts=0).run(
        QueryRequest(question="What was operating margin?", strict_mode=False, filters=QueryFilters(doc_ids=["msft_div"]))
    )
    assert resp_div.verdict == "ABSTAINED"


def test_v4_root_cause_fixes_format_number_operand_lines_str_inputs_and_entailment(
    tmp_path: Path,
) -> None:
    from auditproof.verifier.deterministic import _format_number
    from auditproof.verifier.entailment import _ENTAILMENT_SYSTEM_PROMPT

    # 1) _format_number must never corrupt 7-digit integers into 6-sig-fig scientific notation
    assert _format_number(1469502.0) == "1469502"
    assert _format_number(2213556.0) == "2213556"
    assert _format_number(0.8) == "0.8"

    # 2) Stage-2 prompt explicitly guards against concept/population substitution (e.g. sign-on bonus vs severance)
    lower_prompt = _ENTAILMENT_SYSTEM_PROMPT.lower()
    assert "sign-on bonus" in lower_prompt and "severance" in lower_prompt

    store = AuditStore(tmp_path / "v4_fixes.db")
    store.upsert_document(
        doc={
            "doc_id": "adbe_2015",
            "filename": "ADOBE_2015_10K.pdf",
            "company": "Adobe",
            "fiscal_year": 2015,
            "doc_type": "10-K",
            "page_count": 100,
        },
        toc_nodes=[],
        chunks=[
            {
                "chunk_id": "adbe_p59",
                "page": 59,
                "section": "Consolidated Balance Sheets",
                "source_type": "text",
                "confidence": "EXTRACTED",
                "unit_scale": "thousands",
                "content": "Total current liabilities 2,213,556 in FY2015.",
                "bbox": [10.0, 10.0, 400.0, 50.0],
            },
            {
                "chunk_id": "adbe_p63",
                "page": 63,
                "section": "Consolidated Statements of Cash Flows",
                "source_type": "text",
                "confidence": "EXTRACTED",
                "unit_scale": "thousands",
                "content": "Net cash provided by operating activities 1,469,502 in FY2015.",
                "bbox": [10.0, 60.0, 400.0, 100.0],
            },
        ],
        tables=[],
    )

    # 3) Uncited math operand 1469502 points directly to its uncited [L2] line on repair
    seen_prompts: list[str] = []

    class OperandRepairLLM:
        def complete(self, prompt: str, **kwargs: object) -> str:
            seen_prompts.append(prompt)
            if len(seen_prompts) == 1:
                return (
                    '{"answer": "Operating cash flow ratio is {{math_1}} [L1].", "line_ids": ["L1"], '
                    '"math_calls": [{"step_id": "math_1", "description": "OCF ratio", '
                    '"expression": "round(1469502 / 2213556, 2)", "inputs": {}, "unit": "ratio"}]}'
                )
            return (
                '{"answer": "Operating cash flow ratio is {{math_1}} [L1] [L2].", "line_ids": ["L1", "L2"], '
                '"math_calls": [{"step_id": "math_1", "description": "OCF ratio", '
                '"expression": "round(1469502 / 2213556, 2)", "inputs": {}, "unit": "ratio"}]}'
            )

    resp_op = AuditOrchestrator(store=store, llm_client=OperandRepairLLM(), max_repair_attempts=1).run(
        QueryRequest(
            question="What is Adobe FY2015 operating cash flow ratio?",
            strict_mode=False,
            filters=QueryFilters(doc_ids=["adbe_2015"]),
        )
    )
    assert resp_op.verdict == "VERIFIED", resp_op.abstention_reason
    assert "0.66" in resp_op.answer
    assert "RAW PRINTED FIGURES in evidence line(s) L2" in seen_prompts[1]

    # 4) Benign formula string in inputs triggers 1 repair retry and succeeds; malicious string still fails closed with 0 retries
    str_calls = 0

    class StrInputLLM:
        def complete(self, prompt: str, **kwargs: object) -> str:
            nonlocal str_calls
            str_calls += 1
            if str_calls == 1:
                return (
                    '{"answer": "Ratio is {{math_1}} [L1] [L2].", "line_ids": ["L1", "L2"], '
                    '"math_calls": [{"step_id": "math_1", "description": "Ratio", '
                    '"expression": "ratio(ocf, liab)", '
                    '"inputs": {"ocf": "1469502 + 0", "liab": 2213556}, "unit": "ratio"}]}'
                )
            return (
                '{"answer": "Ratio is {{math_1}} [L1] [L2].", "line_ids": ["L1", "L2"], '
                '"math_calls": [{"step_id": "math_1", "description": "Ratio", '
                '"expression": "round(1469502 / 2213556, 2)", "inputs": {}, "unit": "ratio"}]}'
            )

    resp_str = AuditOrchestrator(store=store, llm_client=StrInputLLM(), max_repair_attempts=1).run(
        QueryRequest(
            question="What is Adobe FY2015 operating cash flow ratio?",
            strict_mode=False,
            filters=QueryFilters(doc_ids=["adbe_2015"]),
        )
    )
    assert resp_str.verdict == "VERIFIED", resp_str.abstention_reason
    assert str_calls == 2

    attack_calls = 0

    class AttackInputLLM:
        def complete(self, prompt: str, **kwargs: object) -> str:
            nonlocal attack_calls
            attack_calls += 1
            return (
                '{"answer": "Ratio is {{math_1}} [L1].", "line_ids": ["L1"], '
                '"math_calls": [{"step_id": "math_1", "description": "hack", '
                '"expression": "ratio(ocf, 2213556)", '
                '"inputs": {"ocf": "__import__(\'os\').system(\'ls\')"}, "unit": "ratio"}]}'
            )

    resp_atk = AuditOrchestrator(store=store, llm_client=AttackInputLLM(), max_repair_attempts=1).run(
        QueryRequest(
            question="What is Adobe FY2015 operating cash flow ratio?",
            strict_mode=False,
            filters=QueryFilters(doc_ids=["adbe_2015"]),
        )
    )
    assert resp_atk.verdict == "ABSTAINED"
    assert attack_calls == 1

    # 5) Self-refusal "does not specify" abstains, while negative-materiality disclosures stay valid
    from auditproof.engine.orchestrator import _is_benign_math_syntax_typo, _is_self_refusal_answer

    assert _is_self_refusal_answer(
        "The evidence does not specify the exact severance amount paid per departing mid-level manager in FY2019.",
        [],
    ) is True
    assert _is_self_refusal_answer(
        "The filing does not state any material litigation [cit_1].", []
    ) is False
    assert _is_self_refusal_answer(
        "The filing does not identify a material weakness [cit_1].", []
    ) is False

    # 6) An unrelated formula in input 'b' must NOT make non-numeric 'a' retryable; small decimals avoid sci notation
    assert _is_benign_math_syntax_typo(
        "a + b",
        "Expected numeric input 'a', got str.",
        {"a": "not a number", "b": "1 + 2"},
    ) is False
    assert _is_benign_math_syntax_typo(
        "a + b",
        "Expected numeric input 'b', got str.",
        {"a": 100, "b": "1 + 2"},
    ) is True
    assert _format_number(0.00001) == "0.00001"
