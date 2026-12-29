"""Deterministic query router and footnote cross-reference extractor."""

from __future__ import annotations

import re
from typing import Literal

QueryRoute = Literal["QUANT", "NARRATIVE", "MIXED"]

_QUANT_PHRASE_PATTERNS: tuple[re.Pattern[str], ...] = tuple(
    re.compile(pattern, re.IGNORECASE)
    for pattern in (
        r"\brevenues?\b",
        r"\bnet\s+sales\b",
        r"\bsales\b",
        r"\bmargins?\b",
        r"\bebitda\b",
        r"\bratios?\b",
        r"\byoy\b",
        r"\bgrowth\b",
        r"\beps\b",
        r"\bearnings\s+per\s+share\b",
        r"\bdebt\b",
        r"\bcash\s+flows?\b",
        r"\bbalance\s+sheets?\b",
        r"\bincome\s+statements?\b",
        r"\bstatements?\s+of\s+operations\b",
        r"\bcapex\b",
        r"\bcapital\s+expenditures?\b",
        r"\btotal\b",
        r"\bpercentages?\b",
        r"\bpercent\b",
        r"\bcompare\b",
        r"\bcomparison\b",
        r"\bchange\b",
        r"\boperating\s+income\b",
        r"\bnet\s+income\b",
        r"\bgross\s+profit\b",
        r"\bassets\b",
        r"\bliabilities\b",
        r"\bequity\b",
        r"\bdividends?\b",
        r"\bfree\s+cash\s+flow\b",
        r"\bhow\s+much\b",
        r"\bcalculate\b",
        r"\bcompute\b",
        r"\bdifference\b",
        r"\bbps\b",
        r"\bbasis\s+points?\b",
        r"%",
        r"\$",
    )
)

_NARRATIVE_PHRASE_PATTERNS: tuple[re.Pattern[str], ...] = tuple(
    re.compile(pattern, re.IGNORECASE)
    for pattern in (
        r"\brisk\s+factors?\b",
        r"\brisks?\b",
        r"\bstrateg(?:y|ic)\b",
        r"\blegal\s+proceedings?\b",
        r"\blegal\s+battles?\b",
        r"\blitigation\b",
        r"\blawsuits?\b",
        r"\bgeograph(?:y|ies|ic)\b",
        r"\boperates?\s+in\b",
        r"\bregions?\b",
        r"\baccounting\s+polic(?:y|ies)\b",
        r"\bmanagement(?:'s|’s)?\s+discussion\b",
        r"\bmd&a\b",
        r"\bdescribe\b",
        r"\bexplain\b",
        r"\boverview\b",
        r"\bbusiness\s+model\b",
        r"\bcybersecurity\b",
        r"\bgovernance\b",
        r"\binternal\s+controls?\b",
        r"\bregulatory\b",
        r"\bcompetiti(?:on|ve)\b",
        r"\bsupply\s+chain\b",
    )
)

_FOOTNOTE_OR_ITEM_RE = re.compile(
    r"""
    (?P<notes>\b(?:foot)?notes\s+(?P<note_list>\d+(?:\s*(?:,|and|&)\s*\d+)+)\b)
    | (?P<note>\b(?:foot)?note\s+(?P<note_num>\d+)\b)
    | (?P<item>\bitem\s+(?P<item_id>\d{1,2}[A-Za-z]?)\b)
    """,
    re.IGNORECASE | re.VERBOSE,
)

_NUMBER_RE = re.compile(r"\d+")


def classify_query(question: str) -> QueryRoute:
    """Classify an auditor question deterministically as QUANT, NARRATIVE, or MIXED."""
    if not question or not question.strip():
        return "MIXED"

    quant_hits = sum(1 for pat in _QUANT_PHRASE_PATTERNS if pat.search(question))
    narrative_hits = sum(1 for pat in _NARRATIVE_PHRASE_PATTERNS if pat.search(question))

    if quant_hits > 0 and narrative_hits > 0:
        return "MIXED"
    if quant_hits > 0:
        return "QUANT"
    if narrative_hits > 0:
        return "NARRATIVE"
    return "MIXED"


def extract_footnote_references(text: str) -> list[str]:
    """Extract and normalize Note and SEC Item cross-references in order of appearance."""
    if not text:
        return []

    seen: set[str] = set()
    refs: list[str] = []

    def _add(target: str) -> None:
        if target not in seen:
            seen.add(target)
            refs.append(target)

    for match in _FOOTNOTE_OR_ITEM_RE.finditer(text):
        if match.group("notes"):
            for num in _NUMBER_RE.findall(match.group("note_list")):
                _add(f"Note {num}")
        elif match.group("note"):
            _add(f"Note {match.group('note_num')}")
        elif match.group("item"):
            _add(f"Item {match.group('item_id').upper()}")

    return refs


def preferred_source_types(route: QueryRoute) -> list[str] | None:
    """Return prioritized source types for a query route."""
    if route == "QUANT":
        return ["table"]
    if route == "NARRATIVE":
        return ["text", "ocr"]
    return None
