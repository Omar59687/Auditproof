"""Deterministic query router and footnote cross-reference extractor."""

from __future__ import annotations

import re
from enum import StrEnum


class QueryRoute(StrEnum):
    QUANT = "QUANT"
    NARRATIVE = "NARRATIVE"
    MIXED = "MIXED"
    EXPLORATORY = "EXPLORATORY"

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

_EXPLORATORY_RE = re.compile(
    r"\b(?:shocking|surprising|red[ -]flags?|biggest\s+risks?|notable|interesting|"
    r"controversial|warnings?|key\s+takeaways?|highlights?|what\s+stands\s+out|"
    r"anything\s+weird|major\s+changes?)\b",
    re.IGNORECASE,
)
_LITIGATION_RE = re.compile(r"\blitigation\b", re.IGNORECASE)
_FOCUSED_LEGAL_RE = re.compile(r"\blegal\s+proceedings?\b", re.IGNORECASE)
_CALCULATION_REQUEST_RE = re.compile(
    r"\b(?:calculate|compute|quantify|how\s+(?:much|many))\b"
    r"|\b(?:what|which)\s+(?:percentage|percent|share|proportion|ratio|amount)\b"
    r"|\blitigation\s+(?:expenses?|costs?|charges?|reserves?)\b"
    r"|\bwhat\s+(?:is|was)\s+the\s+"
    r"(?:(?!about\b|of\b|in\b|for\b)\w+\s+){0,5}"
    r"(?:ratio|margin|growth\s+rate)\b",
    re.IGNORECASE,
)
_METRIC_LOOKUP_RE = re.compile(
    r"\bwhat\s+(?:is|was|were|are)\b[^?;]*\b(?:ratio|margin|percentage|amount|"
    r"revenue|net\s+(?:income|sales)|eps|cash\s+flow)\b",
    re.IGNORECASE,
)


_ARABIC_SCRIPT_RE = re.compile(r"[\u0600-\u06FF]")
_ARABIC_DIACRITICS_RE = re.compile(r"[\u064B-\u065F\u0670\u0640]")
_ARABIC_NORM_TRANS = str.maketrans({"إ": "ا", "أ": "ا", "آ": "ا", "ٱ": "ا", "ى": "ي"})

_ARABIC_EXPLORATORY_RE = re.compile(
    r"\b(?:"
    r"عن\s+شو\s+بحكي"
    r"|عن\s+ماذا\s+يتحدث"
    r"|اخبار\s+صادمة"
    r"|اكبر\s+المخاطر"
    r"|اهم\s+المخاطر"
    r"|ملخص\s+سريع"
    r"|اشرح\s+لي\s+بشكل\s+سريع"
    r"|بشكل\s+سريع"
    r"|شو\s+اهم\s+شي"
    r"|ما\s+هي\s+ابرز\s+المخاطر"
    r"|ابرز\s+المخاطر"
    r"|نقاط\s+حمراء"
    r")\b"
)

_ARABIC_FINANCIAL_BRIDGE_RULES: tuple[tuple[re.Pattern[str], str], ...] = tuple(
    (re.compile(pattern), expansion)
    for pattern, expansion in (
        (
            r"\b(?:[وفبلك])?(?:ال)?(?:ايرادات|ايراد|مبيعات|عائدات)(?:ها|هم)?\b",
            "revenue net sales",
        ),
        (
            r"\b(?:[وفبلك])?(?:صافي\s+(?:ال)?(?:ربح|دخل)|(?:ال)?ربح\s+الصافي|"
            r"(?:ال)?(?:خسارة|خسائر|خسر|ارباح|ربحية|ربح))(?:ها|هم)?\b",
            "net income profit loss",
        ),
        (
            r"\b(?:[وفبلك])?(?:(?:ال)?(?:ربح|دخل)\s+(?:ال)?تشغيلي|(?:ال)?تشغيلي)\b",
            "operating income",
        ),
        (
            r"\b(?:[وفبلك])?(?:ال)?(?:هامش|نسبة)\b",
            "margin percentage",
        ),
        (
            r"\b(?:[وفبلك])?(?:تكلفة\s+(?:ال)?(?:ايرادات|مبيعات)|(?:ال)?تكاليف)(?:ها|هم)?\b",
            "cost of revenues cost of sales",
        ),
        (
            r"\b(?:[وفبلك])?(?:(?:ال)?(?:ميزانية|اصول|التزامات|ديون)(?:ها|هم)?|حقوق\s+(?:ال)?مساهمين)\b",
            "balance sheet assets liabilities debt equity",
        ),
        (
            r"\b(?:[وفبلك])?(?:(?:ال)?تدفقات\s+(?:ال)?نقدية|(?:ال)?تدفق\s+(?:ال)?نقدي|"
            r"(?:ال)?نقد(?:ية)?|(?:ال)?نفقات\s+(?:ال)?راسمالية)\b",
            "cash flows operating cash capex",
        ),
        (
            r"\b(?:[وفبلك])?(?:ال)?(?:قطاعات|اقسام)(?:ها|هم)?\b",
            "operating segments segment information",
        ),
        (
            r"\b(?:[وفبلك])?(?:ال)?(?:مخاطر|قضايا|دعاوي|قانونية|غرامة|غرامات)(?:ها|هم)?\b",
            "risk factors legal proceedings litigation",
        ),
    )
)


def has_arabic_script(text: str) -> bool:
    """Return True if text contains any Arabic script characters."""
    return bool(_ARABIC_SCRIPT_RE.search(text or ""))


def _normalize_arabic(text: str) -> str:
    stripped = _ARABIC_DIACRITICS_RE.sub("", text)
    return stripped.translate(_ARABIC_NORM_TRANS)


def expand_arabic_financial_terms(question: str) -> str:
    """Translate Arabic financial/audit keywords to English equivalents (empty if non-Arabic)."""
    if not has_arabic_script(question):
        return ""
    norm = _normalize_arabic(question)
    phrases: list[str] = []
    seen: set[str] = set()
    for pattern, expansion in _ARABIC_FINANCIAL_BRIDGE_RULES:
        if pattern.search(norm) and expansion not in seen:
            seen.add(expansion)
            phrases.append(expansion)
    return " ".join(phrases)


def is_arabic_exploratory_query(question: str) -> bool:
    """Return True when an Arabic question uses casual or exploratory summary phrasing."""
    if not has_arabic_script(question):
        return False
    return bool(_ARABIC_EXPLORATORY_RE.search(_normalize_arabic(question)))


def classify_query(question: str) -> QueryRoute:
    """Classify an auditor question by its requested evidence and intent."""
    if not question or not question.strip():
        return QueryRoute.MIXED

    arabic_bridge = expand_arabic_financial_terms(question)
    if is_arabic_exploratory_query(question):
        return QueryRoute.EXPLORATORY

    match_text = f"{question} {arabic_bridge}" if arabic_bridge else question

    exploratory = _EXPLORATORY_RE.search(match_text)
    if not exploratory and not _FOCUSED_LEGAL_RE.search(match_text):
        exploratory = _LITIGATION_RE.search(match_text)
    if (
        exploratory
        and not _CALCULATION_REQUEST_RE.search(match_text)
        and not _METRIC_LOOKUP_RE.search(match_text[:exploratory.start()])
    ):
        return QueryRoute.EXPLORATORY

    quant_hits = sum(1 for pat in _QUANT_PHRASE_PATTERNS if pat.search(match_text))
    narrative_hits = sum(1 for pat in _NARRATIVE_PHRASE_PATTERNS if pat.search(match_text))

    if quant_hits > 0 and narrative_hits > 0:
        return QueryRoute.MIXED
    if quant_hits > 0:
        return QueryRoute.QUANT
    if narrative_hits > 0:
        return QueryRoute.NARRATIVE
    return QueryRoute.MIXED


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
