"""TDD tests for financial number & unit-scale normalization (Milestone 1)."""

from __future__ import annotations

import pytest

from auditproof.ingest.normalizer import (
    UnitScale,
    detect_unit_scale,
    parse_financial_number,
)


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("$383,285", 383285.0),
        ("394,328", 394328.0),
        ("(1,234)", -1234.0),
        ("$(4,567.89)", -4567.89),
        ("  ( 250 ) ", -250.0),
        ("-42.5", -42.5),
        ("12.4%", 12.4),
        ("(3.2%)", -3.2),
        ("—", None),
        ("-", None),
        ("N/A", None),
        ("", None),
        ("Total net sales", None),
    ],
)
def test_parse_financial_number(raw: str, expected: float | None) -> None:
    assert parse_financial_number(raw) == expected


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("Consolidated Statements of Operations (in millions, except per share data)", UnitScale.MILLIONS),
        ("Dollars in Thousands", UnitScale.THOUSANDS),
        ("Amounts in $ billions", UnitScale.BILLIONS),
        ("Per share amounts in exact dollars", UnitScale.UNITS),
        ("Total net sales by segment", UnitScale.UNKNOWN),
    ],
)
def test_detect_unit_scale(text: str, expected: UnitScale) -> None:
    assert detect_unit_scale(text) == expected
