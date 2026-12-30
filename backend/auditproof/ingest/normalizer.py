"""Financial number and unit-scale normalization for SEC 10-K tables and text.

Handles accounting negatives like `(214,137)` -> `-214137.0`, currency symbols,
percentages, and table scale headers like `(in millions)` or `Dollars in Thousands`.
"""

from __future__ import annotations

from enum import Enum
import re


class UnitScale(str, Enum):
    BILLIONS = "billions"
    MILLIONS = "millions"
    THOUSANDS = "thousands"
    UNITS = "units"
    UNKNOWN = "unknown"

    @property
    def multiplier(self) -> float:
        return {
            UnitScale.BILLIONS: 1_000_000_000.0,
            UnitScale.MILLIONS: 1_000_000.0,
            UnitScale.THOUSANDS: 1_000.0,
            UnitScale.UNITS: 1.0,
            UnitScale.UNKNOWN: 1.0,
        }[self]


_NUMBER_RE = re.compile(r"^[+-]?\d+(?:\.\d+)?$")
_DOLLAR_SCALE_RE = re.compile(
    r"\bin\s+(billions|millions|thousands)\s+of\s+(?:u\.s\.\s+)?dollars\b",
    re.IGNORECASE,
)
_SCALE_PATTERNS: list[tuple[re.Pattern[str], UnitScale]] = [
    (re.compile(r"\bin\s+(?:\$?\s*)?billions?\b|\$\s*billions?\b", re.IGNORECASE), UnitScale.BILLIONS),
    (re.compile(r"\bin\s+(?:\$?\s*)?millions?\b|\$\s*millions?\b", re.IGNORECASE), UnitScale.MILLIONS),
    (re.compile(r"\bin\s+(?:\$?\s*)?thousands?\b|\$\s*thousands?\b", re.IGNORECASE), UnitScale.THOUSANDS),
    (re.compile(r"\bexact\s+dollars?\b|\bin\s+whole\s+dollars?\b", re.IGNORECASE), UnitScale.UNITS),
]


def parse_financial_number(raw: str) -> float | None:
    """Parse a raw financial cell string into a float, or None if not numeric."""
    if not raw:
        return None

    cleaned = raw.strip()
    if not cleaned or cleaned in {"-", "—", "–", "N/A", "n/a", "NA"}:
        return None

    negative = False
    # Strip leading currency symbols before checking accounting parentheses: "$(4,567.89)"
    if cleaned.startswith("$"):
        cleaned = cleaned[1:].strip()

    if cleaned.startswith("(") and cleaned.endswith(")"):
        negative = True
        cleaned = cleaned[1:-1].strip()

    # Strip remaining currency, percent, commas, and internal whitespace
    cleaned = cleaned.replace("$", "").replace("%", "").replace(",", "").replace(" ", "")

    if not _NUMBER_RE.match(cleaned):
        return None

    value = float(cleaned)
    return -abs(value) if negative else value


def detect_unit_scale(text: str) -> UnitScale:
    """Detect reporting unit scale from a table caption, header, or page text."""
    if not text:
        return UnitScale.UNKNOWN
    dollar_scale = _DOLLAR_SCALE_RE.search(text)
    if dollar_scale:
        return UnitScale(dollar_scale[1].lower())
    for pattern, scale in _SCALE_PATTERNS:
        if pattern.search(text):
            return scale
    return UnitScale.UNKNOWN


def scale_to_units(value: float, scale: UnitScale) -> float:
    """Convert a reported table figure into base dollar units using its UnitScale."""
    return value * scale.multiplier
