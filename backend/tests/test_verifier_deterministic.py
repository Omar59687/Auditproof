"""Tests for Stage-1 deterministic verification gate and hard abstention."""

from __future__ import annotations

import pytest

from auditproof.verifier.deterministic import (
    Citation,
    EvidenceChunk,
    VerifiedMathResult,
    extract_answer_numbers,
    verify_stage1,
)


def _apple_citation(**overrides) -> Citation:
    defaults = {
        "citation_id": "cit_1",
        "doc_id": "aapl_2023_10k",
        "filename": "AAPL_FY2023_10K.pdf",
        "company": "Apple Inc.",
        "fiscal_year": 2023,
        "page": 31,
        "section": "Item 8 — Consolidated Statements of Operations",
        "source_type": "table",
        "confidence": "EXTRACTED",
        "unit_scale": "millions",
        "quote": "Total net sales | $ 383,285 | $ 394,328",
        "bbox": [72.0, 210.5, 540.2, 248.0],
    }
    defaults.update(overrides)
    return Citation(**defaults)


def _apple_evidence(**overrides) -> EvidenceChunk:
    defaults = {
        "chunk_id": "aapl_2023_10k_p31_t1",
        "doc_id": "aapl_2023_10k",
        "page": 31,
        "source_type": "table",
        "confidence": "EXTRACTED",
        "unit_scale": "millions",
        "content": (
            "Consolidated Statements of Operations (In millions)\n"
            "Total net sales | $ 383,285 | $ 394,328\n"
            "Net income | $ 96,995 | $ 99,803"
        ),
        "numeric_values": [383285.0, 394328.0, 96995.0, 99803.0],
    }
    defaults.update(overrides)
    return EvidenceChunk(**defaults)


def _check_map(result):
    return {check.check_name: check for check in result.checks}


class TestExtractAnswerNumbers:
    def test_extracts_financial_figures_and_ignores_citations_and_years(self):
        answer = (
            "Apple's total net sales declined by 2.80% YoY in FY2023, "
            "decreasing from $394,328 million in FY2022 to $383,285 million in FY2023 [cit_1]."
        )
        assert extract_answer_numbers(answer) == pytest.approx([2.8, 394328.0, 383285.0])

    def test_handles_negatives_parentheses_decimals_and_plain_years(self):
        text = (
            "Operating loss was (1,234) and EPS was 169.15, a -2.80% change "
            "from 2022 to 2023 in year 2024 [cit_2]."
        )
        assert extract_answer_numbers(text) == pytest.approx([-1234.0, 169.15, -2.8])

    def test_extracts_uncommaed_four_digit_dollar_amounts_without_truncating(self):
        text = "EBITDA less capex is $9068 million and net PP&E is $8738 million."
        assert extract_answer_numbers(text) == pytest.approx([9068.0, 8738.0])


class TestVerifyStage1:
    def test_1_valid_apple_yoy_answer_verified(self):
        answer = (
            "Apple's total net sales declined by 2.80% YoY in FY2023, "
            "decreasing from $394,328 million in FY2022 to $383,285 million in FY2023 [cit_1]."
        )
        math_steps = [
            VerifiedMathResult(
                step_id="math_1",
                result=-2.8005,
                unit="%",
                sandbox_verified=True,
            )
        ]

        result = verify_stage1(answer, [_apple_citation()], [_apple_evidence()], math_steps)

        assert result.verdict == "VERIFIED"
        assert result.passed is True
        assert result.abstention_reason is None
        checks = _check_map(result)
        assert set(checks.keys()) == {
            "evidence_coverage",
            "citation_existence",
            "chart_honesty",
            "numeric_grounding",
        }
        assert all(c.passed for c in result.checks)
        assert all(c.stage == "deterministic" for c in result.checks)

    def test_2_hallucinated_number_abstains_on_numeric_grounding(self):
        answer = "Apple's total net sales were $500,000 million in FY2023 [cit_1]."

        result = verify_stage1(answer, [_apple_citation()], [_apple_evidence()])

        assert result.verdict == "ABSTAINED"
        assert result.passed is False
        assert result.abstention_reason is not None
        checks = _check_map(result)
        assert checks["citation_existence"].passed is True
        assert checks["numeric_grounding"].passed is False
        assert "500000" in checks["numeric_grounding"].detail

    def test_3_fabricated_page_or_non_matching_quote_abstains(self):
        answer = "Apple's total net sales were $383,285 million in FY2023 [cit_1]."

        wrong_page = verify_stage1(
            answer,
            [_apple_citation(page=99)],
            [_apple_evidence()],
        )
        assert wrong_page.verdict == "ABSTAINED"
        assert wrong_page.passed is False
        assert _check_map(wrong_page)["citation_existence"].passed is False

        wrong_quote = verify_stage1(
            answer,
            [_apple_citation(quote="Total net sales | $ 999,999 | $ 394,328")],
            [_apple_evidence()],
        )
        assert wrong_quote.verdict == "ABSTAINED"
        assert wrong_quote.passed is False
        assert _check_map(wrong_quote)["citation_existence"].passed is False

    def test_4_unverified_math_step_abstains_on_numeric_grounding(self):
        answer = (
            "Apple's total net sales declined by 2.80% YoY in FY2023, "
            "decreasing from $394,328 million in FY2022 to $383,285 million in FY2023 [cit_1]."
        )
        unverified_math = [
            VerifiedMathResult(
                step_id="math_1",
                result=-2.8005,
                unit="%",
                sandbox_verified=False,
            )
        ]

        result = verify_stage1(answer, [_apple_citation()], [_apple_evidence()], unverified_math)

        assert result.verdict == "ABSTAINED"
        assert result.passed is False
        checks = _check_map(result)
        assert checks["numeric_grounding"].passed is False

    def test_5_chart_only_numeric_claim_abstains_on_chart_honesty(self):
        answer = "Apple's total net sales were $383,285 million in FY2023 [cit_1]."
        chart_citation = _apple_citation(
            source_type="chart_vlm",
            confidence="INFERRED",
            quote="Bar chart estimate: $383,285 million",
        )
        chart_evidence = _apple_evidence(
            source_type="chart_vlm",
            confidence="INFERRED",
            content="Bar chart estimate: $383,285 million",
            numeric_values=[383285.0],
        )

        result = verify_stage1(answer, [chart_citation], [chart_evidence])

        assert result.verdict == "ABSTAINED"
        assert result.passed is False
        assert result.abstention_reason is not None
        checks = _check_map(result)
        assert checks["chart_honesty"].passed is False
        assert "chart_vlm" in checks["chart_honesty"].detail
        assert checks["numeric_grounding"].passed is False

    def test_6_missing_evidence_or_empty_citations_abstains(self):
        answer = "Apple's total net sales were $383,285 million in FY2023 [cit_1]."

        no_evidence = verify_stage1(answer, [_apple_citation()], [])
        assert no_evidence.verdict == "ABSTAINED"
        assert no_evidence.passed is False
        assert _check_map(no_evidence)["evidence_coverage"].passed is False

        no_citations = verify_stage1(answer, [], [_apple_evidence()])
        assert no_citations.verdict == "ABSTAINED"
        assert no_citations.passed is False
        assert _check_map(no_citations)["evidence_coverage"].passed is False

        empty_answer = verify_stage1("   ", [_apple_citation()], [_apple_evidence()])
        assert empty_answer.verdict == "ABSTAINED"
        assert empty_answer.passed is False
        assert _check_map(empty_answer)["evidence_coverage"].passed is False

    def test_unit_scale_billions_matches_millions_evidence(self):
        answer = "Apple's total net sales were $383.29 billion in FY2023 [cit_1]."

        result = verify_stage1(answer, [_apple_citation()], [_apple_evidence()])

        assert result.verdict == "VERIFIED"
        assert result.passed is True
        assert _check_map(result)["numeric_grounding"].passed is True

    def test_markdown_table_pipe_normalization_allows_plain_quotes_and_rejects_fabricated_numbers(self):
        table_ev = _apple_evidence(
            doc_id="pep_2022_10k",
            page=62,
            source_type="table",
            content=(
                "| Line Item | 2022 | 2021 | 2020 |\n"
                "| --- | ---: | ---: | ---: |\n"
                "| Operating Profit | 11,512 | 11,162 | 10,080 |"
            ),
            numeric_values=[11512.0, 11162.0, 10080.0],
        )
        answer = "Operating Profit was $11,512 million in 2022 [cit_1]."

        # Quote with colon instead of Markdown pipes matches table chunk
        with_colon = verify_stage1(
            answer,
            [_apple_citation(doc_id="pep_2022_10k", page=62, quote="Operating Profit: 11,512")],
            [table_ev],
        )
        assert with_colon.verdict == "VERIFIED"
        assert _check_map(with_colon)["citation_existence"].passed is True

        # Quote with spaces instead of Markdown pipes matches table chunk
        with_spaces = verify_stage1(
            answer,
            [_apple_citation(doc_id="pep_2022_10k", page=62, quote="Operating Profit 11,512")],
            [table_ev],
        )
        assert with_spaces.verdict == "VERIFIED"
        assert _check_map(with_spaces)["citation_existence"].passed is True

        # Fabricated number must STILL fail
        fabricated = verify_stage1(
            answer,
            [_apple_citation(doc_id="pep_2022_10k", page=62, quote="Operating Profit: 99,999")],
            [table_ev],
        )
        assert fabricated.verdict == "ABSTAINED"
        assert _check_map(fabricated)["citation_existence"].passed is False

        # Out-of-order words must STILL fail
        out_of_order = verify_stage1(
            answer,
            [_apple_citation(doc_id="pep_2022_10k", page=62, quote="11,512 Operating Profit")],
            [table_ev],
        )
        assert out_of_order.verdict == "ABSTAINED"
        assert _check_map(out_of_order)["citation_existence"].passed is False

        # Short quote (< 3 non-whitespace chars after normalization) must NOT match via table fallback
        too_short = verify_stage1(
            answer,
            [_apple_citation(doc_id="pep_2022_10k", page=62, quote="11:")],
            [table_ev],
        )
        assert too_short.verdict == "ABSTAINED"
        assert _check_map(too_short)["citation_existence"].passed is False

        # Separator-only quote must NOT match via table fallback
        sep_only = verify_stage1(
            answer,
            [_apple_citation(doc_id="pep_2022_10k", page=62, quote="--- : ---")],
            [table_ev],
        )
        assert sep_only.verdict == "ABSTAINED"
        assert _check_map(sep_only)["citation_existence"].passed is False

        # Non-table sources (text/ocr/chart_vlm) must NOT get pipe/colon normalization
        for non_table_type in ("text", "ocr", "chart_vlm"):
            non_table_ev = _apple_evidence(
                doc_id="pep_2022_10k",
                page=62,
                source_type=non_table_type,
                confidence="INFERRED" if non_table_type == "chart_vlm" else "EXTRACTED",
                content="| Operating Profit | 11,512 | 11,162 | 10,080 |",
                numeric_values=[11512.0, 11162.0, 10080.0],
            )
            res = verify_stage1(
                answer,
                [
                    _apple_citation(
                        doc_id="pep_2022_10k",
                        page=62,
                        source_type=non_table_type,
                        confidence="INFERRED" if non_table_type == "chart_vlm" else "EXTRACTED",
                        quote="Operating Profit: 11,512",
                    )
                ],
                [non_table_ev],
            )
            assert res.verdict == "ABSTAINED"
            assert _check_map(res)["citation_existence"].passed is False

        # Single minus sign must stay significant (do not match positive with negative)
        neg_quote = verify_stage1(
            answer,
            [_apple_citation(doc_id="pep_2022_10k", page=62, quote="Operating Profit: -11,512")],
            [table_ev],
        )
        assert neg_quote.verdict == "ABSTAINED"
        assert _check_map(neg_quote)["citation_existence"].passed is False

    def test_table_quote_currency_symbol_stripping_and_rejection(self):
        table_ev = _apple_evidence(
            doc_id="pep_2022_10k",
            page=62,
            source_type="table",
            content=(
                "| Line Item | 2022 | 2021 |\n"
                "| --- | ---: | ---: |\n"
                "| Operating Profit | 11,512 | 11,162 |\n"
                "| Net income | 8,978 | 7,618 |"
            ),
            numeric_values=[11512.0, 11162.0, 8978.0, 7618.0],
        )
        answer = "Operating Profit was $11,512 million in 2022 [cit_1]."

        # Leading currency symbols match table cells without repeated symbols
        for quote in (
            "Operating Profit $11,512",
            "Operating Profit $ 11,512",
            "Operating Profit €11,512",
            "Operating Profit £11,512",
        ):
            res = verify_stage1(
                answer,
                [_apple_citation(doc_id="pep_2022_10k", page=62, quote=quote)],
                [table_ev],
            )
            assert res.verdict == "VERIFIED", f"Expected VERIFIED for quote={quote!r}"
            assert _check_map(res)["citation_existence"].passed is True

        # Fabricated number with currency symbol must STILL fail
        fabricated = verify_stage1(
            answer,
            [_apple_citation(doc_id="pep_2022_10k", page=62, quote="Operating Profit $99,999")],
            [table_ev],
        )
        assert fabricated.verdict == "ABSTAINED"
        assert _check_map(fabricated)["citation_existence"].passed is False

        # Out-of-order tokens with currency symbol must STILL fail
        out_of_order = verify_stage1(
            answer,
            [_apple_citation(doc_id="pep_2022_10k", page=62, quote="$11,512 Operating Profit")],
            [table_ev],
        )
        assert out_of_order.verdict == "ABSTAINED"
        assert _check_map(out_of_order)["citation_existence"].passed is False

        # Short quote (< 3 non-whitespace chars after stripping currency) must fail
        too_short = verify_stage1(
            answer,
            [_apple_citation(doc_id="pep_2022_10k", page=62, quote="$11")],
            [table_ev],
        )
        assert too_short.verdict == "ABSTAINED"
        assert _check_map(too_short)["citation_existence"].passed is False

    def test_ellipsis_segment_matching_in_order_and_rejections(self):
        table_ev = _apple_evidence(
            doc_id="pep_2022_10k",
            page=62,
            source_type="table",
            content=(
                "| Line Item | 2022 | 2021 |\n"
                "| --- | ---: | ---: |\n"
                "| Operating Profit | 11,512 | 11,162 |\n"
                "| Net income attributable to PepsiCo | 8,978 | 7,618 |"
            ),
            numeric_values=[11512.0, 11162.0, 8978.0, 7618.0],
        )
        answer = "Net income attributable to PepsiCo was $8,978 million in 2022 [cit_1]."

        # ASCII ellipsis and Unicode ellipsis match segments in ascending order
        for quote in (
            "Net income ... 8,978",
            "Net income … 8,978",
            "Operating Profit ... 11,512 ... Net income ... 8,978",
            "Operating Profit ... $11,512",
        ):
            res = verify_stage1(
                answer,
                [_apple_citation(doc_id="pep_2022_10k", page=62, quote=quote)],
                [table_ev],
            )
            assert res.verdict == "VERIFIED", f"Expected VERIFIED for ellipsis quote={quote!r}"
            assert _check_map(res)["citation_existence"].passed is True

        # Non-table text chunk also supports ellipsis segments in order
        text_ev = _apple_evidence(
            doc_id="pep_2022_10k",
            page=30,
            source_type="text",
            content=(
                "Management believes that pending legal proceedings and claims "
                "will not have a material adverse effect on the consolidated financial statements."
            ),
            numeric_values=[],
        )
        text_res = verify_stage1(
            "Pending legal proceedings are not material [cit_1].",
            [
                _apple_citation(
                    doc_id="pep_2022_10k",
                    page=30,
                    source_type="text",
                    quote="pending legal proceedings ... will not have a material adverse effect",
                )
            ],
            [text_ev],
        )
        assert text_res.verdict == "VERIFIED"

        # Out-of-order ellipsis segments must FAIL
        out_of_order = verify_stage1(
            answer,
            [_apple_citation(doc_id="pep_2022_10k", page=62, quote="8,978 ... Net income")],
            [table_ev],
        )
        assert out_of_order.verdict == "ABSTAINED"
        assert _check_map(out_of_order)["citation_existence"].passed is False

        # Fabricated number or word in ellipsis segment must FAIL
        fabricated = verify_stage1(
            answer,
            [_apple_citation(doc_id="pep_2022_10k", page=62, quote="Net income ... 9,999")],
            [table_ev],
        )
        assert fabricated.verdict == "ABSTAINED"
        assert _check_map(fabricated)["citation_existence"].passed is False

        # Segment shorter than 3 non-whitespace chars must FAIL
        short_seg = verify_stage1(
            answer,
            [_apple_citation(doc_id="pep_2022_10k", page=62, quote="Net income ... 8")],
            [table_ev],
        )
        assert short_seg.verdict == "ABSTAINED"
        assert _check_map(short_seg)["citation_existence"].passed is False

        # More than 4 segments must FAIL
        too_many_segs = verify_stage1(
            answer,
            [
                _apple_citation(
                    doc_id="pep_2022_10k",
                    page=62,
                    quote="Line Item ... 2022 ... Operating Profit ... 11,512 ... Net income",
                )
            ],
            [table_ev],
        )
        assert too_many_segs.verdict == "ABSTAINED"
        assert _check_map(too_many_segs)["citation_existence"].passed is False

    def test_extract_answer_numbers_ignores_company_and_filing_identifiers(self) -> None:
        from auditproof.verifier.deterministic import extract_answer_numbers

        nums = extract_answer_numbers(
            "In 3M's FY2018 10-K (Item 8, Note 14, Q4), capital expenditure was $1,577 million [cit_1]."
        )
        assert nums == [1577.0]

    def test_unicode_em_dash_and_smart_quotes_normalize_for_verbatim_matching(self) -> None:
        ev = EvidenceChunk(
            chunk_id="3m_p58_txt_1",
            doc_id="3m_2018_10k",
            page=58,
            source_type="text",
            confidence="EXTRACTED",
            unit_scale="millions",
            content="3M\u2019s Property, plant and equipment \u2014 net\n\u00a08,738\n8,866",
        )
        cit = Citation(
            citation_id="cit_1",
            doc_id="3m_2018_10k",
            filename="3M_2018_10K.pdf",
            company="3M",
            fiscal_year=2018,
            page=58,
            section="Item 8",
            source_type="text",
            confidence="EXTRACTED",
            unit_scale="millions",
            quote="3M's Property, plant and equipment - net 8,738",
            bbox=[0.0, 0.0, 612.0, 792.0],
        )
        res = verify_stage1("3M's FY2018 net PP&E was $8,738 million [cit_1].", [cit], [ev])
        assert res.verdict == "VERIFIED"
        assert _check_map(res)["citation_existence"].passed is True
        assert _check_map(res)["numeric_grounding"].passed is True

    def test_dpo_question_and_verified_expression_constants_verified(self) -> None:
        ev = EvidenceChunk(
            chunk_id="pep_dpo_t1",
            doc_id="pep_2017_10k",
            page=55,
            source_type="table",
            confidence="EXTRACTED",
            unit_scale="millions",
            content=(
                "| Accounts payable | 2016: 6,158 | 2017: 6,727 |\n"
                "| Cost of sales | 28,209 | 28,796 |\n"
                "| Change in inventory | 168 |"
            ),
            numeric_values=[6158.0, 6727.0, 28209.0, 28796.0, 168.0],
        )
        cit = _apple_citation(
            doc_id="pep_2017_10k",
            page=55,
            quote="Accounts payable | 2016: 6,158 | 2017: 6,727",
        )
        question = (
            "DPO is defined as: 365 * (average Accounts Payable over 2 years) / "
            "(Cost of sales + Change in inventory). What was DPO in FY2017?"
        )
        math_steps = [
            VerifiedMathResult(
                step_id="math_1",
                expression="365 * ((6158 + 6727) / 2) / (28796 - 168)",
                result=82.13,
                unit="days",
                sandbox_verified=True,
            )
        ]
        answer = (
            "Using a 365-day year and the 2-year average of Accounts Payable "
            "($6,158 million and $6,727 million), DPO was 82.13 days [cit_1]."
        )

        res = verify_stage1(answer, [cit], [ev], math_steps, question=question)
        assert res.verdict == "VERIFIED", res.abstention_reason
        assert _check_map(res)["numeric_grounding"].passed is True

    def test_verified_expression_constants_only_allowed_when_sandbox_verified(self) -> None:
        ev = _apple_evidence()
        cit = _apple_citation()
        answer = "Using a 365-day year and 2-period average, total net sales were $383,285 million [cit_1]."

        # Unverified math step must NOT expose expression constants (365, 2)
        unverified_steps = [
            VerifiedMathResult(
                step_id="math_1",
                expression="365 * (383285 / 2)",
                result=69949512.5,
                unit="",
                sandbox_verified=False,
            )
        ]
        res_unverified = verify_stage1(answer, [cit], [ev], unverified_steps)
        assert res_unverified.verdict == "ABSTAINED"
        checks = _check_map(res_unverified)
        assert checks["numeric_grounding"].passed is False
        assert "365" in checks["numeric_grounding"].detail

        # Fabricated figure (906 when sandbox returned 9068) must STILL abstain
        verified_steps = [
            VerifiedMathResult(
                step_id="math_1",
                expression="11512 + 2763 - 5207",
                result=9068.0,
                unit="millions",
                sandbox_verified=True,
            )
        ]
        fab_res = verify_stage1(
            "Apple's total net sales were $383,285 million and EBITDA was $906 million [cit_1].",
            [cit],
            [ev],
            verified_steps,
        )
        assert fab_res.verdict == "ABSTAINED"
        fab_checks = _check_map(fab_res)
        assert fab_checks["numeric_grounding"].passed is False
        assert "906" in fab_checks["numeric_grounding"].detail

    def test_ratio_to_percentage_matching_for_verified_math_and_strict_bounds(self) -> None:
        ev = _apple_evidence(
            content=(
                "Consolidated Statements of Operations (In millions)\n"
                "Total net sales | $ 383,285 | $ 394,328\n"
                "Operating income | $ 63,357\n"
                "Net income | $ 96,995 | $ 99,803"
            ),
            numeric_values=[383285.0, 394328.0, 63357.0, 96995.0, 99803.0],
        )
        cit = _apple_citation()
        ratio_step = [
            VerifiedMathResult(
                step_id="math_1",
                expression="ratio(63357, 383285)",
                result=0.1653,
                unit="",
                sandbox_verified=True,
            )
        ]

        # Decimal ratio 0.1653 expressed as 16.53% -> VERIFIED
        ok_res = verify_stage1(
            "The margin was 16.53% based on total net sales of $383,285 million [cit_1].",
            [cit],
            [ev],
            ratio_step,
        )
        assert ok_res.verdict == "VERIFIED", ok_res.abstention_reason
        assert _check_map(ok_res)["numeric_grounding"].passed is True

        # Wrong percentage (e.g. 17.53% vs 0.1653) must STILL fail (no 1pp abs_tol leak)
        wrong_pct = verify_stage1(
            "The margin was 17.53% based on total net sales of $383,285 million [cit_1].",
            [cit],
            [ev],
            ratio_step,
        )
        assert wrong_pct.verdict == "ABSTAINED"
        assert _check_map(wrong_pct)["numeric_grounding"].passed is False

        # Non-percentage token 16.53 must NOT match decimal ratio 0.1653
        no_pct_suffix = verify_stage1(
            "The margin was 16.53 based on total net sales of $383,285 million [cit_1].",
            [cit],
            [ev],
            ratio_step,
        )
        assert no_pct_suffix.verdict == "ABSTAINED"
        assert _check_map(no_pct_suffix)["numeric_grounding"].passed is False

        # Unverified ratio step must NOT allow 16.53%
        unverified_ratio = [
            VerifiedMathResult(
                step_id="math_1",
                expression="ratio(63357, 383285)",
                result=0.1653,
                unit="",
                sandbox_verified=False,
            )
        ]
        unv_res = verify_stage1(
            "The margin was 16.53% based on total net sales of $383,285 million [cit_1].",
            [cit],
            [ev],
            unverified_ratio,
        )
        assert unv_res.verdict == "ABSTAINED"
        assert _check_map(unv_res)["numeric_grounding"].passed is False

    def test_ungrounded_math_operands_fail_numeric_grounding_and_abstain(self):
        ev = EvidenceChunk(
            chunk_id="pep_thousands_p1",
            doc_id="pep_2022_10k",
            page=1,
            source_type="table",
            confidence="EXTRACTED",
            unit_scale="thousands",
            content="Consolidated Statements of Income (In thousands)",
            numeric_values=[],
        )
        cit = _apple_citation(
            doc_id="pep_2022_10k",
            page=1,
            fiscal_year=2022,
            unit_scale="thousands",
            quote="(In thousands)",
        )
        math_steps = [
            VerifiedMathResult(
                step_id="math_1",
                expression="629551 / 524189",
                result=1.201,
                unit="x",
                sandbox_verified=True,
            )
        ]
        res = verify_stage1(
            "The ratio was 1.201 [cit_1].",
            [cit],
            [ev],
            math_steps,
            question="What was the ratio?",
        )
        assert res.verdict == "ABSTAINED"
        assert res.passed is False
        ng = _check_map(res)["numeric_grounding"]
        assert ng.passed is False
        assert "Ungrounded math operand" in ng.detail
        assert "629551" in ng.detail
        assert "524189" in ng.detail

    def test_ungrounded_math_inputs_and_expression_literals_cannot_self_ground(self):
        ev = _apple_evidence()
        cit = _apple_citation()
        # Ungrounded numeric value inside step.inputs must fail
        steps_bad_input = [
            VerifiedMathResult(
                step_id="math_1",
                expression="a / b",
                inputs={"a": 777123.0, "b": 383285.0},
                result=2.0275,
                unit="",
                sandbox_verified=True,
            )
        ]
        res_input = verify_stage1(
            "The ratio was 2.0275 based on total net sales of $383,285 million [cit_1].",
            [cit],
            [ev],
            steps_bad_input,
        )
        assert res_input.verdict == "ABSTAINED"
        ng_input = _check_map(res_input)["numeric_grounding"]
        assert ng_input.passed is False
        assert "777123" in ng_input.detail

        # Fabricated literal inside expression must NOT be added to verified_constants
        steps_fab_const = [
            VerifiedMathResult(
                step_id="math_1",
                expression="383285 + 444555",
                result=827840.0,
                unit="millions",
                sandbox_verified=True,
            )
        ]
        res_const = verify_stage1(
            "Using 444555, total net sales were $383,285 million [cit_1].",
            [cit],
            [ev],
            steps_fab_const,
        )
        assert res_const.verdict == "ABSTAINED"
        ng_const = _check_map(res_const)["numeric_grounding"]
        assert ng_const.passed is False
        assert "444555" in ng_const.detail

    def test_grounded_math_operands_formula_constants_and_chained_steps_pass(self):
        ev = _apple_evidence()
        cit = _apple_citation()
        math_steps = [
            VerifiedMathResult(
                step_id="math_1",
                expression="(394328 - 383285) * 1000",
                result=11043000.0,
                unit="thousands",
                sandbox_verified=True,
            ),
            VerifiedMathResult(
                step_id="math_2",
                expression="(11043000 / 2) * 365 / 383285 * 100",
                result=525.81,
                unit="%",
                sandbox_verified=True,
            ),
        ]
        res = verify_stage1(
            (
                "Using 1000 to convert scale, 2-period averaging, 365 days, and 100 for percent, "
                "the intermediate change was 11,043,000 thousand and the final metric was 525.81% "
                "on net sales of $383,285 million [cit_1]."
            ),
            [cit],
            [ev],
            math_steps,
            question="Compute the scaled metric from net sales.",
        )
        assert res.verdict == "VERIFIED", res.abstention_reason
        assert _check_map(res)["numeric_grounding"].passed is True

    def test_fiscal_year_alignment_rejects_out_of_window_absent_years(self):
        ev_2016 = _apple_evidence(
            doc_id="co_2016_10k",
            content=(
                "Consolidated Statements of Operations (In millions)\n"
                "Total net sales | $ 383,285 | $ 394,328"
            ),
        )
        cit_2016 = _apple_citation(doc_id="co_2016_10k", fiscal_year=2016)

        # FY2029 in FY2016 filing (absent from cited text) -> FAIL
        res_future = verify_stage1(
            "Total net sales were $383,285 million [cit_1].",
            [cit_2016],
            [ev_2016],
            question="What were total net sales in FY2029 in this FY2016 filing?",
        )
        assert res_future.verdict == "ABSTAINED"
        fy_future = _check_map(res_future)["fiscal_year_alignment"]
        assert fy_future.passed is False
        assert "2029" in fy_future.detail

        # 2-digit FY29 in FY2016 filing (absent from cited text) -> FAIL
        res_fy2 = verify_stage1(
            "Total net sales were $383,285 million [cit_1].",
            [cit_2016],
            [ev_2016],
            question="What were total net sales in FY29 according to this 2016 filing?",
        )
        assert res_fy2.verdict == "ABSTAINED"
        fy_fy2 = _check_map(res_fy2)["fiscal_year_alignment"]
        assert fy_fy2.passed is False
        assert "2029" in fy_fy2.detail

        # FY2011 in FY2015 filing (strictly before 2015 - 3 = 2012, absent from text) -> FAIL
        cit_2015 = _apple_citation(doc_id="co_2016_10k", fiscal_year=2015)
        res_past = verify_stage1(
            "Total net sales were $383,285 million [cit_1].",
            [cit_2015],
            [ev_2016],
            question="What were total net sales in FY 2011 according to this FY2015 filing?",
        )
        assert res_past.verdict == "ABSTAINED"
        fy_past = _check_map(res_past)["fiscal_year_alignment"]
        assert fy_past.passed is False
        assert "2011" in fy_past.detail

    def test_fiscal_year_alignment_allows_comparative_window_in_text_and_filing_refs(self):
        ev_2022 = _apple_evidence(
            doc_id="co_2022_10k",
            content=(
                "Consolidated Statements of Operations (In millions)\n"
                "Total net sales | $ 383,285 | $ 394,328\n"
                "Outlook: FY2023 net sales guidance is expected to grow."
            ),
        )
        cit_2022 = _apple_citation(doc_id="co_2022_10k", fiscal_year=2022)

        # FY2021 in FY2022 filing (within 3-year comparative window) -> PASS
        res_comp = verify_stage1(
            "Total net sales were $394,328 million [cit_1].",
            [cit_2022],
            [ev_2022],
            question="In the FY2022 10-K, what were total net sales in FY2021?",
        )
        assert res_comp.verdict == "VERIFIED", res_comp.abstention_reason
        assert _check_map(res_comp)["fiscal_year_alignment"].passed is True

        # FY2023 forecast present in cited text -> PASS
        res_forecast = verify_stage1(
            "Total net sales were $383,285 million [cit_1].",
            [cit_2022],
            [ev_2022],
            question="In this 2020 10-K, what is the FY2023 forecast?",
        )
        assert res_forecast.verdict == "VERIFIED", res_forecast.abstention_reason
        assert _check_map(res_forecast)["fiscal_year_alignment"].passed is True

        # 2-digit FY23 present in cited text (e.g. '23 or FY23) -> PASS
        ev_short_fy = _apple_evidence(
            doc_id="co_2022_10k",
            content=(
                "Total net sales | $ 383,285 | $ 394,328\n"
                "Management expects growth in '23."
            ),
        )
        res_short = verify_stage1(
            "Total net sales were $383,285 million [cit_1].",
            [cit_2022],
            [ev_short_fy],
            question="What is the outlook for FY2023?",
        )
        assert res_short.verdict == "VERIFIED", res_short.abstention_reason
        assert _check_map(res_short)["fiscal_year_alignment"].passed is True

        # Filing reference year itself (e.g. FY2016 filing) must not trigger false mismatch
        cit_2020 = _apple_citation(doc_id="co_2022_10k", fiscal_year=2020)
        res_filing_ref = verify_stage1(
            "Total net sales were $383,285 million [cit_1].",
            [cit_2020],
            [ev_2022],
            question="According to this FY2016 filing, what were total net sales?",
        )
        assert res_filing_ref.verdict == "VERIFIED", res_filing_ref.abstention_reason
        assert _check_map(res_filing_ref)["fiscal_year_alignment"].passed is True


class TestStage2EntailmentCalibration:
    def test_entailment_prompts_include_applicability_and_missing_info_rules(self):
        from auditproof.verifier.entailment import (
            _ENTAILMENT_SYSTEM_PROMPT,
            verify_stage2_entailment,
        )

        applicability_rule = (
            "Do NOT reject an answer solely for directly addressing a conditional applicability "
            "framing posed in the AUDITOR QUESTION (such as stating whether a metric is applicable "
            "or useful for the company's reported statement structure)."
        )
        missing_info_rule = (
            "Reject (supported: false) if the draft answer claims the requested figure, geography, "
            "or year is not provided or not disclosed in the evidence (missing information must "
            "trigger abstention, not a verified answer)."
        )

        assert applicability_rule in _ENTAILMENT_SYSTEM_PROMPT
        assert missing_info_rule in _ENTAILMENT_SYSTEM_PROMPT

        captured: list[tuple[str, str | None]] = []

        class _CapturingLLM:
            def complete(
                self,
                prompt: str,
                *,
                system_prompt: str | None = None,
                temperature: float = 0.0,
                json_mode: bool = False,
            ) -> str:
                captured.append((prompt, system_prompt))
                return '{"supported": false, "reason": "Missing requested information."}'

        check = verify_stage2_entailment(
            answer="The requested FY2029 figure is not disclosed in the evidence [cit_1].",
            citations=[_apple_citation()],
            evidence=[_apple_evidence()],
            llm_client=_CapturingLLM(),
            question="What were total net sales in FY2029?",
        )
        assert check.passed is False
        assert len(captured) == 1
        user_prompt, sys_prompt = captured[0]
        assert sys_prompt == _ENTAILMENT_SYSTEM_PROMPT
        assert applicability_rule in user_prompt
        assert missing_info_rule in user_prompt

    def test_entailment_prompts_include_verified_math_conclusion_and_conditional_fallback_rule(
        self,
    ):
        from auditproof.verifier.entailment import (
            _ENTAILMENT_SYSTEM_PROMPT,
            verify_stage2_entailment,
        )

        grounded_conclusion_rule = (
            "Standard financial conclusions that directly follow from a verified math_trace "
            "calculation or cited statement comparison (e.g., quick ratio above 1.0 indicating "
            "healthy liquidity, or a higher ratio indicating improvement), as well as answers "
            "following an explicit conditional fallback stated in the AUDITOR QUESTION "
            "(e.g., stating 0 when a line item is absent from the cited income statement), "
            "ARE strictly supported."
        )
        sec_materiality_sys = (
            "Standard SEC materiality disclosures—such as management stating that litigation "
            "or legal proceedings will not have a material adverse effect—strictly entail a "
            "'No material ongoing legal battles' conclusion."
        )
        anti_speculation_sys = (
            "Do not allow speculation, outside knowledge, or unsupported causal claims."
        )
        applicability_rule = (
            "Do NOT reject an answer solely for directly addressing a conditional applicability "
            "framing posed in the AUDITOR QUESTION (such as stating whether a metric is applicable "
            "or useful for the company's reported statement structure)."
        )
        missing_info_rule = (
            "Reject (supported: false) if the draft answer claims the requested figure, geography, "
            "or year is not provided or not disclosed in the evidence (missing information must "
            "trigger abstention, not a verified answer)."
        )
        scope_rejection_prompt = (
            "Reject (supported: false) if the answer substitutes a different "
            "fiscal year/geography than asked, or is an incomplete placeholder."
        )
        sec_materiality_prompt = (
            "Note: standard SEC disclosures stating legal proceedings will not have a "
            "material adverse effect entail 'No material ongoing legal battles'."
        )

        assert grounded_conclusion_rule in _ENTAILMENT_SYSTEM_PROMPT
        assert anti_speculation_sys in _ENTAILMENT_SYSTEM_PROMPT
        assert sec_materiality_sys in _ENTAILMENT_SYSTEM_PROMPT
        assert applicability_rule in _ENTAILMENT_SYSTEM_PROMPT
        assert missing_info_rule in _ENTAILMENT_SYSTEM_PROMPT

        captured: list[tuple[str, str | None]] = []

        class _CapturingLLM:
            def complete(
                self,
                prompt: str,
                *,
                system_prompt: str | None = None,
                temperature: float = 0.0,
                json_mode: bool = False,
                think: bool = False,
            ) -> str:
                captured.append((prompt, system_prompt))
                return '{"supported": true, "reason": "Follows directly from verified math_trace."}'

        check = verify_stage2_entailment(
            answer=(
                "The quick ratio is 1.57, indicating a reasonably healthy liquidity profile "
                "[cit_1]."
            ),
            citations=[_apple_citation()],
            evidence=[_apple_evidence()],
            llm_client=_CapturingLLM(),
            math_trace=[
                {
                    "step_id": "m1",
                    "expression": "314 / 200",
                    "inputs": {"a": 314, "b": 200},
                    "result": 1.57,
                    "unit": "x",
                }
            ],
            question=(
                "Calculate the quick ratio and assess liquidity. "
                "If restructuring costs are not explicitly outlined then state 0."
            ),
        )
        assert check.passed is True
        assert len(captured) == 1
        user_prompt, sys_prompt = captured[0]
        assert sys_prompt == _ENTAILMENT_SYSTEM_PROMPT
        assert grounded_conclusion_rule in user_prompt
        assert scope_rejection_prompt in user_prompt
        assert sec_materiality_prompt in user_prompt
        assert applicability_rule in user_prompt
        assert missing_info_rule in user_prompt
