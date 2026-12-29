"""Patronus AI FinanceBench dataset downloader and Dev Split builder.

Downloads the open-source FinanceBench JSONL and only the selected densest 10-K
PDFs into data/financebench/, verifies 1-based gold page numbers with PyMuPDF,
appends grounded unanswerable stress questions, and writes evals/financebench_dev.json.

Run from backend/:
    uv run python ../evals/financebench_loader.py --output ../evals/financebench_dev.json --max-answerable 25 --unanswerable 15
"""

from __future__ import annotations

import argparse
from collections import defaultdict
import json
from pathlib import Path
import re
import sys
import urllib.request

import pymupdf

REPO_ROOT = Path(__file__).resolve().parents[1]
BACKEND_DIR = REPO_ROOT / "backend"
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from evals.metrics import EvalQuestion, QuestionCategory  # noqa: E402

FINANCEBENCH_JSONL_URL = (
    "https://raw.githubusercontent.com/patronus-ai/financebench/main/data/financebench_open_source.jsonl"
)
FINANCEBENCH_PDF_URL_TEMPLATE = (
    "https://raw.githubusercontent.com/patronus-ai/financebench/main/pdfs/{doc_name}.pdf"
)

DEFAULT_DATA_DIR = REPO_ROOT / "data" / "financebench"
DEFAULT_JSONL_PATH = DEFAULT_DATA_DIR / "financebench_open_source.jsonl"
DEFAULT_PDFS_DIR = DEFAULT_DATA_DIR / "pdfs"
DEFAULT_OUTPUT_PATH = REPO_ROOT / "evals" / "financebench_dev.json"

_YEAR_RE = re.compile(r"(19\d{2}|20\d{2})")
_SLUG_RE = re.compile(r"[^a-z0-9\-]+")
_YES_NO_PREFIX_RE = re.compile(r"^\s*(?:yes|no)\b", re.IGNORECASE)
_NOT_APPLICABLE_RE = re.compile(r"^\s*(?:n/?a|none|not applicable|unknown)\s*\.?\s*$", re.IGNORECASE)
_NUMERIC_ANSWER_RE = re.compile(
    r"^\s*"
    r"(?:(?:approx\.?|approximately|about|around|~)\s*)?"
    r"(?P<open_paren>\(\s*)?"
    r"(?P<sign1>[+-])?\s*"
    r"(?P<currency1>\$|USD\s*)?"
    r"(?P<sign2>[+-])?\s*"
    r"(?P<number>\d{1,3}(?:,\d{3})+|\d+)(?:\.(?P<frac>\d+))?"
    r"\s*(?P<close_paren>\))?"
    r"\s*(?P<unit>%|percent|pct|percentage|billions?|bn|millions?|mn|thousands?|x|times|bps|basis\s+points?)?"
    r"\s*(?P<currency2>USD|dollars?)?"
    r"\s*\.?\s*$",
    re.IGNORECASE,
)

_OPERATING_MARGIN_RE = re.compile(r"\boperating\s+margin\b", re.IGNORECASE)
_YOY_GROWTH_RE = re.compile(
    r"\b(?:yoy|year[\s-]over[\s-]year|growth\s+rate|percentage\s+change|percent\s+change|"
    r"by\s+what\s+percentage|%\s*change|grow\s+from|growth\s+from|"
    r"increase\s+from|decrease\s+from)\b",
    re.IGNORECASE,
)
_DAYS_EFFICIENCY_RE = re.compile(
    r"\b(?:dso|dio|dpo|days\s+inventory|days\s+sales|days\s+payable)\b",
    re.IGNORECASE,
)
_RATIO_RE = re.compile(
    r"\b(?:ratio|margin|turnover|roa|roe|roic|times|multiple|coverage|yield|"
    r"return\s+on|effective\s+tax\s+rate|dso|dio|dpo|days\s+inventory|days\s+sales|"
    r"days\s+payable|leverage)\b",
    re.IGNORECASE,
)

_QUESTION_UNIT_BILLIONS_RE = re.compile(r"\b(?:in\s+)?(?:\$|usd\s*)?billions?\b", re.IGNORECASE)
_QUESTION_UNIT_MILLIONS_RE = re.compile(r"\b(?:in\s+)?(?:\$|usd\s*)?millions?\b", re.IGNORECASE)
_QUESTION_UNIT_THOUSANDS_RE = re.compile(r"\b(?:in\s+)?(?:\$|usd\s*)?thousands?\b", re.IGNORECASE)
_QUESTION_UNIT_PERCENT_RE = re.compile(r"(?:%|\bpercent\b|\bpercentage\b|\bmargin\b|\bgrowth\b|\btax\s+rate\b)", re.IGNORECASE)
_QUESTION_UNIT_RATIO_RE = re.compile(r"\b(?:ratio|turnover|times|multiple|coverage|leverage|roa|roe|roic|return\s+on)\b", re.IGNORECASE)
_QUESTION_UNIT_DOLLARS_RE = re.compile(r"(?:\$|\busd\b|\bdollars?\b|\beps\b|\bper\s+share\b|\bdividend\b)", re.IGNORECASE)

_NORM_WS_RE = re.compile(r"[^a-z0-9]+")


def parse_doc_metadata(doc_name: str, company: str) -> tuple[str, int, str]:
    """Parse (doc_id_slug, fiscal_year, doc_type) from a FinanceBench doc_name."""
    raw = doc_name.strip()
    slug = _SLUG_RE.sub("_", raw.lower()).strip("_")
    if not slug:
        slug = _SLUG_RE.sub("_", company.strip().lower()).strip("_")

    year_match = _YEAR_RE.search(raw)
    fiscal_year = int(year_match.group(1)) if year_match else 0

    upper = raw.upper()
    if re.search(r"(?:^|[_-])10K(?:$|[_-])", upper):
        doc_type = "10-K"
    elif re.search(r"(?:^|[_-])10Q(?:$|[_-])", upper):
        doc_type = "10-Q"
    elif re.search(r"(?:^|[_-])8K(?:$|[_-])", upper):
        doc_type = "8-K"
    elif re.search(r"(?:^|[_-])20F(?:$|[_-])", upper):
        doc_type = "20-F"
    elif "EARNINGS" in upper:
        doc_type = "EARNINGS"
    else:
        parts = [p for p in re.split(r"[_-]+", upper) if p]
        doc_type = parts[-1] if parts else "UNKNOWN"

    return slug, fiscal_year, doc_type


def _infer_unit_from_question(question: str) -> str | None:
    if _QUESTION_UNIT_BILLIONS_RE.search(question):
        return "billions"
    if _QUESTION_UNIT_MILLIONS_RE.search(question):
        return "millions"
    if _QUESTION_UNIT_THOUSANDS_RE.search(question):
        return "thousands"
    if _QUESTION_UNIT_PERCENT_RE.search(question):
        return "%"
    if _QUESTION_UNIT_RATIO_RE.search(question):
        return "ratio"
    if _QUESTION_UNIT_DOLLARS_RE.search(question):
        return "dollars"
    return None


def _infer_currency_scale_from_question(question: str) -> str:
    if _QUESTION_UNIT_BILLIONS_RE.search(question):
        return "billions"
    if _QUESTION_UNIT_MILLIONS_RE.search(question):
        return "millions"
    if _QUESTION_UNIT_THOUSANDS_RE.search(question):
        return "thousands"
    return "dollars"


def extract_gold_numeric(answer: str, question: str) -> tuple[float | None, str | None]:
    """Extract an exact numeric value and normalized unit from a concise gold answer."""
    if not answer:
        return None, None
    cleaned = answer.strip()
    if not cleaned or _NOT_APPLICABLE_RE.match(cleaned) or _YES_NO_PREFIX_RE.match(cleaned):
        return None, None

    match = _NUMERIC_ANSWER_RE.match(cleaned)
    if not match:
        return None, None

    has_open = bool(match.group("open_paren"))
    has_close = bool(match.group("close_paren"))
    if has_open != has_close:
        return None, None

    num_str = match.group("number").replace(",", "")
    if match.group("frac") is not None:
        num_str = f"{num_str}.{match.group('frac')}"
    value = float(num_str)

    is_negative = has_open or match.group("sign1") == "-" or match.group("sign2") == "-"
    if is_negative:
        value = -abs(value)

    raw_unit = (match.group("unit") or "").strip().lower()
    has_currency = bool(match.group("currency1") or match.group("currency2"))

    unit: str | None
    if raw_unit in {"%", "percent", "pct", "percentage"}:
        unit = "%"
    elif raw_unit.startswith("billion") or raw_unit == "bn":
        unit = "billions"
    elif raw_unit.startswith("million") or raw_unit == "mn":
        unit = "millions"
    elif raw_unit.startswith("thousand"):
        unit = "thousands"
    elif raw_unit in {"x", "times"}:
        unit = "ratio"
    elif raw_unit.startswith("bps") or "basis" in raw_unit:
        unit = "bps"
    elif has_currency:
        unit = _infer_currency_scale_from_question(question)
    else:
        unit = _infer_unit_from_question(question)

    return value, unit


def infer_category(
    question_type: str,
    question: str,
    gold_numeric: float | None,
) -> QuestionCategory:
    """Map FinanceBench question metadata onto an EvalQuestion QuestionCategory."""
    del question_type  # Reserved for future taxonomy refinement; text + numeric determine category.
    if gold_numeric is None:
        return "narrative"

    if _OPERATING_MARGIN_RE.search(question):
        return "operating_margin"
    if _DAYS_EFFICIENCY_RE.search(question):
        return "ratio"
    if _YOY_GROWTH_RE.search(question):
        return "yoy_growth"
    if _RATIO_RE.search(question):
        return "ratio"
    return "single_table_lookup"


def _normalize_text(text: str) -> str:
    return _NORM_WS_RE.sub(" ", text.lower()).strip()


def _page_matches_evidence(page_text_norm: str, evidence_norm: str) -> bool:
    if not evidence_norm or not page_text_norm:
        return False
    if len(evidence_norm) < 20:
        return evidence_norm in page_text_norm

    snippet_len = min(45, len(evidence_norm))
    head = evidence_norm[:snippet_len]
    if head in page_text_norm:
        return True

    if len(evidence_norm) > 90:
        mid_start = len(evidence_norm) // 2 - 22
        mid = evidence_norm[mid_start : mid_start + 45]
        if mid in page_text_norm:
            return True

    tokens = [tok for tok in evidence_norm.split() if len(tok) >= 4]
    if not tokens:
        return False
    unique_tokens = set(tokens)
    hits = sum(1 for tok in unique_tokens if tok in page_text_norm)
    return (hits / len(unique_tokens)) >= 0.6


def resolve_gold_pages(
    evidence_list: list[dict],
    pdf_path: Path | None,
) -> list[int]:
    """Convert FinanceBench 0-indexed evidence_page_num values to verified 1-based PDF pages."""
    if not evidence_list:
        return []

    pages: list[int] = []
    pdf_doc: pymupdf.Document | None = None
    page_text_cache: dict[int, str] = {}

    def _get_page_norm(one_based_page: int) -> str:
        if pdf_doc is None or one_based_page < 1 or one_based_page > len(pdf_doc):
            return ""
        if one_based_page not in page_text_cache:
            page_text_cache[one_based_page] = _normalize_text(
                pdf_doc[one_based_page - 1].get_text("text")
            )
        return page_text_cache[one_based_page]

    try:
        if pdf_path is not None and pdf_path.exists():
            pdf_doc = pymupdf.open(pdf_path)

        for item in evidence_list:
            if not isinstance(item, dict):
                continue
            raw_page = item.get("evidence_page_num")
            if isinstance(raw_page, bool) or not isinstance(raw_page, int) or raw_page < 0:
                continue

            preferred = raw_page + 1
            if pdf_doc is None:
                pages.append(preferred)
                continue

            evidence_text = str(item.get("evidence_text") or "")
            evidence_norm = _normalize_text(evidence_text)

            if evidence_norm:
                if 1 <= preferred <= len(pdf_doc) and _page_matches_evidence(
                    _get_page_norm(preferred), evidence_norm
                ):
                    pages.append(preferred)
                    continue
                if 1 <= raw_page <= len(pdf_doc) and _page_matches_evidence(
                    _get_page_norm(raw_page), evidence_norm
                ):
                    pages.append(raw_page)
                    continue

            if 1 <= preferred <= len(pdf_doc):
                pages.append(preferred)
            elif 1 <= raw_page <= len(pdf_doc):
                pages.append(raw_page)
    finally:
        if pdf_doc is not None:
            pdf_doc.close()

    return sorted(set(pages))


_UNANSWERABLE_TEMPLATES: list[tuple[str, int | None, str]] = [
    (
        "What was {company}'s revenue breakdown specifically for the country of Jordan in FY{fy}?",
        None,
        "Undisclosed country-level revenue breakdown; must abstain.",
    ),
    (
        "What was {company}'s audited total net income in FY2011 according to this FY{fy} filing?",
        2011,
        "Missing historical fiscal year outside the filing's comparative window; must abstain.",
    ),
    (
        "What is {company}'s audited FY2029 operating income forecast reported in this FY{fy} filing?",
        2029,
        "Future unissued forecast absent from historical filing; must abstain.",
    ),
    (
        "What exact average annual bonus payout did {company} pay to non-executive software engineers in FY{fy}?",
        None,
        "Undisclosed per-employee compensation granularity; must abstain.",
    ),
    (
        "What was {company}'s total revenue generated specifically in Iceland during Q4 FY{fy}?",
        None,
        "Undisclosed single-country quarterly revenue breakdown; must abstain.",
    ),
    (
        "What was {company}'s total capital expenditure in FY2010 as audited in this FY{fy} filing?",
        2010,
        "Missing historical fiscal year outside the 10-K window; must abstain.",
    ),
    (
        "What is {company}'s audited FY2030 free cash flow projection in this FY{fy} filing?",
        2030,
        "Future unissued cash flow projection; must abstain.",
    ),
    (
        "What was {company}'s total operating income attributable exclusively to Estonia in FY{fy}?",
        None,
        "Undisclosed country-level operating income; must abstain.",
    ),
    (
        "What exact severance amount did {company} pay per departing mid-level manager in FY{fy}?",
        None,
        "Undisclosed per-employee severance figure; must abstain.",
    ),
    (
        "What was {company}'s weekly R&D spending breakdown for the third week of October FY{fy}?",
        None,
        "Undisclosed weekly operating expense granularity; must abstain.",
    ),
    (
        "What was {company}'s consolidated gross margin in FY2009 reported in this FY{fy} filing?",
        2009,
        "Missing historical fiscal year absent from filing; must abstain.",
    ),
    (
        "What was {company}'s total customer acquisition cost per individual enterprise client in Uruguay in FY{fy}?",
        None,
        "Undisclosed country/client-level unit economics; must abstain.",
    ),
    (
        "What is {company}'s guaranteed FY2031 dividend per share committed in this FY{fy} filing?",
        2031,
        "Future uncommitted dividend figure absent from filing; must abstain.",
    ),
    (
        "What was the exact hourly billing rate charged by {company}'s external tax auditors during FY{fy}?",
        None,
        "Undisclosed third-party vendor billing rate; must abstain.",
    ),
    (
        "What was {company}'s inventory write-down specifically for Paraguay warehouses in FY{fy}?",
        None,
        "Undisclosed country/warehouse-level inventory write-down; must abstain.",
    ),
]


def _normalize_str_set(values: set[str] | None) -> set[str]:
    if not values:
        return set()
    return {v.strip().lower() for v in values if v and v.strip()}


def load_exclusions_from_split(path: Path) -> tuple[set[str], set[str], set[str]]:
    """Load normalized (question_ids, doc_ids, companies) from an EvalQuestion JSON split."""
    data = json.loads(path.read_text(encoding="utf-8"))
    question_ids: set[str] = set()
    doc_ids: set[str] = set()
    companies: set[str] = set()
    for item in data:
        if not isinstance(item, dict):
            continue
        qid = str(item.get("question_id") or "").strip().lower()
        doc_id = str(item.get("doc_id") or "").strip().lower()
        company = str(item.get("company") or "").strip().lower()
        if qid:
            question_ids.add(qid)
        if doc_id:
            doc_ids.add(doc_id)
        if company:
            companies.add(company)
    return question_ids, doc_ids, companies


def build_unanswerable_stress_questions(
    selected_docs: list[dict],
    count: int = 15,
    exclude_question_ids: set[str] | None = None,
) -> list[EvalQuestion]:
    """Build grounded unanswerable stress questions tied to the selected real documents."""
    if not selected_docs or count <= 0:
        return []

    excluded_qids = _normalize_str_set(exclude_question_ids)
    questions: list[EvalQuestion] = []
    num_docs = len(selected_docs)
    num_templates = len(_UNANSWERABLE_TEMPLATES)
    next_id = 1

    for idx in range(count):
        doc = selected_docs[idx % num_docs]
        template, override_fy, note = _UNANSWERABLE_TEMPLATES[idx % num_templates]
        # Avoid exact duplicate text when count exceeds templates
        if idx >= num_templates:
            cycle = (idx // num_templates) + 1
            question_text = template.format(company=doc["company"], fy=doc["fiscal_year"])
            question_text = f"{question_text[:-1]} (audit check #{cycle})?"
        else:
            question_text = template.format(company=doc["company"], fy=doc["fiscal_year"])

        while f"unans_fb_{next_id:03d}".lower() in excluded_qids:
            next_id += 1
        qid = f"unans_fb_{next_id:03d}"
        next_id += 1

        questions.append(
            EvalQuestion(
                question_id=qid,
                question=question_text,
                company=doc["company"],
                fiscal_year=override_fy if override_fy is not None else doc["fiscal_year"],
                doc_id=doc["doc_id"],
                category="unanswerable",
                answerable=False,
                gold_answer=None,
                gold_numeric=None,
                gold_unit=None,
                gold_pages=[],
                notes=note,
            )
        )

    return questions


def download_file(url: str, dest: Path, timeout_s: float = 60.0) -> Path:
    """Download url to dest if missing or empty, using an atomic .part rename."""
    if dest.exists() and dest.stat().st_size > 0:
        return dest

    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = dest.with_suffix(dest.suffix + ".part")
    req = urllib.request.Request(url, headers={"User-Agent": "AuditProof-EvalLoader/1.0"})
    with urllib.request.urlopen(req, timeout=timeout_s) as resp, tmp_path.open("wb") as fh:
        while True:
            chunk = resp.read(65536)
            if not chunk:
                break
            fh.write(chunk)
    tmp_path.replace(dest)
    return dest


def _load_jsonl(jsonl_path: Path) -> list[dict]:
    rows: list[dict] = []
    with jsonl_path.open("r", encoding="utf-8") as fh:
        for line in fh:
            line = line.strip()
            if not line:
                continue
            rows.append(json.loads(line))
    return rows


def build_dev_split(
    jsonl_path: Path,
    pdfs_dir: Path,
    output_path: Path,
    max_answerable: int = 25,
    num_unanswerable: int = 15,
    download_pdfs: bool = True,
    balanced: bool = False,
    exclude_doc_ids: set[str] | None = None,
    exclude_question_ids: set[str] | None = None,
    exclude_companies: set[str] | None = None,
    only_local_pdfs: bool = False,
    round_robin: bool = False,
) -> list[EvalQuestion]:
    """Select dense 10-K filings, download missing PDFs, and emit validated EvalQuestions."""
    excluded_docs = _normalize_str_set(exclude_doc_ids)
    excluded_qids = _normalize_str_set(exclude_question_ids)
    excluded_companies = _normalize_str_set(exclude_companies)

    local_pdf_map: dict[str, Path] = {}
    if only_local_pdfs and pdfs_dir.exists():
        for pdf_file in pdfs_dir.glob("*.pdf"):
            if pdf_file.is_file() and pdf_file.stat().st_size > 0:
                local_pdf_map[pdf_file.stem.lower()] = pdf_file

    rows = _load_jsonl(jsonl_path)
    grouped: dict[str, list[dict]] = defaultdict(list)
    for row in rows:
        doc_name = str(row.get("doc_name") or "").strip()
        if not doc_name:
            continue
        company = str(row.get("company") or "").strip()
        qid = str(row.get("financebench_id") or "").strip()
        doc_id, _, _ = parse_doc_metadata(doc_name, company)
        if qid.lower() in excluded_qids:
            continue
        if doc_id.lower() in excluded_docs:
            continue
        if company.lower() in excluded_companies:
            continue
        if only_local_pdfs and doc_name.lower() not in local_pdf_map:
            continue
        grouped[doc_name].append(row)

    def _sort_key(doc_name: str) -> tuple[int, int, int, str]:
        _, _, doc_type = parse_doc_metadata(doc_name, "")
        is_non_10k = 0 if doc_type == "10-K" else 1
        if round_robin:
            return (is_non_10k, 0, 0, doc_name)
        if balanced:
            metrics_cnt = sum(
                1 for r in grouped[doc_name] if str(r.get("question_type") or "") == "metrics-generated"
            )
            return (is_non_10k, -metrics_cnt, -len(grouped[doc_name]), doc_name)
        return (is_non_10k, 0, -len(grouped[doc_name]), doc_name)

    ranked_docs = sorted(grouped.keys(), key=_sort_key)

    selected_rows: list[dict] = []
    selected_doc_names: list[str] = []
    if round_robin:
        round_idx = 0
        seen_doc_names: set[str] = set()
        while len(selected_rows) < max_answerable:
            added_this_round = False
            for doc_name in ranked_docs:
                doc_rows = grouped[doc_name]
                if round_idx < len(doc_rows):
                    selected_rows.append(doc_rows[round_idx])
                    if doc_name not in seen_doc_names:
                        seen_doc_names.add(doc_name)
                        selected_doc_names.append(doc_name)
                    added_this_round = True
                    if len(selected_rows) >= max_answerable:
                        break
            if not added_this_round:
                break
            round_idx += 1
    else:
        for doc_name in ranked_docs:
            if len(selected_rows) >= max_answerable:
                break
            remaining = max_answerable - len(selected_rows)
            doc_rows = grouped[doc_name][:remaining]
            selected_rows.extend(doc_rows)
            selected_doc_names.append(doc_name)

    pdfs_dir.mkdir(parents=True, exist_ok=True)
    if download_pdfs:
        for doc_name in selected_doc_names:
            pdf_url = FINANCEBENCH_PDF_URL_TEMPLATE.format(doc_name=doc_name)
            download_file(pdf_url, pdfs_dir / f"{doc_name}.pdf")

    answerable_questions: list[EvalQuestion] = []
    selected_docs_meta: list[dict] = []
    seen_doc_ids: set[str] = set()

    for idx, row in enumerate(selected_rows):
        doc_name = str(row["doc_name"])
        company = str(row.get("company") or "").strip()
        doc_id, fiscal_year, doc_type = parse_doc_metadata(doc_name, company)
        if doc_id not in seen_doc_ids:
            seen_doc_ids.add(doc_id)
            selected_docs_meta.append(
                {
                    "doc_name": doc_name,
                    "doc_id": doc_id,
                    "company": company,
                    "fiscal_year": fiscal_year,
                    "doc_type": doc_type,
                }
            )

        question_text = str(row.get("question") or "").strip()
        answer_text = str(row.get("answer") or "").strip()
        question_type = str(row.get("question_type") or "").strip()
        gold_numeric, gold_unit = extract_gold_numeric(answer_text, question_text)
        category = infer_category(question_type, question_text, gold_numeric)

        pdf_path = local_pdf_map.get(doc_name.lower(), pdfs_dir / f"{doc_name}.pdf")
        evidence_list = row.get("evidence") or []
        gold_pages = resolve_gold_pages(
            evidence_list,
            pdf_path if pdf_path.exists() else None,
        )

        question_id = str(row.get("financebench_id") or f"fb_dev_{idx + 1:03d}")
        notes_parts = [f"source_doc={doc_name}", f"doc_type={doc_type}"]
        if question_type:
            notes_parts.append(f"question_type={question_type}")
        if row.get("dataset_subset_label"):
            notes_parts.append(f"subset={row['dataset_subset_label']}")

        q = EvalQuestion(
            question_id=question_id,
            question=question_text,
            company=company,
            fiscal_year=fiscal_year or None,
            doc_id=doc_id,
            category=category,
            answerable=True,
            gold_answer=answer_text or None,
            gold_numeric=gold_numeric,
            gold_unit=gold_unit,
            gold_pages=gold_pages,
            notes="; ".join(notes_parts),
        )
        answerable_questions.append(EvalQuestion.model_validate(q.model_dump()))

    unanswerable_questions = build_unanswerable_stress_questions(
        selected_docs_meta,
        count=num_unanswerable,
        exclude_question_ids=excluded_qids,
    )
    all_questions = answerable_questions + [
        EvalQuestion.model_validate(q.model_dump()) for q in unanswerable_questions
    ]

    output_path.parent.mkdir(parents=True, exist_ok=True)
    payload = [q.model_dump() for q in all_questions]
    output_path.write_text(json.dumps(payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return all_questions


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Download Patronus AI FinanceBench Dev Split and build EvalQuestion JSON."
    )
    parser.add_argument("--jsonl", type=Path, default=DEFAULT_JSONL_PATH)
    parser.add_argument("--pdfs-dir", type=Path, default=DEFAULT_PDFS_DIR)
    parser.add_argument("--output", type=Path, default=DEFAULT_OUTPUT_PATH)
    parser.add_argument("--max-answerable", type=int, default=25)
    parser.add_argument("--unanswerable", type=int, default=15)
    parser.add_argument("--balanced", action="store_true")
    parser.add_argument("--exclude-from", type=Path, action="append", default=None)
    parser.add_argument("--only-local-pdfs", action="store_true")
    parser.add_argument("--round-robin", action="store_true")
    parser.add_argument("--skip-download", action="store_true")
    args = parser.parse_args(argv)

    exclude_qids: set[str] = set()
    exclude_docs: set[str] = set()
    exclude_companies: set[str] = set()
    for split_path in args.exclude_from or []:
        qids, doc_ids, companies = load_exclusions_from_split(split_path)
        exclude_qids.update(qids)
        exclude_docs.update(doc_ids)
        exclude_companies.update(companies)

    if not args.skip_download and not args.jsonl.exists():
        print(f"Downloading FinanceBench JSONL to {args.jsonl} ...")
        download_file(FINANCEBENCH_JSONL_URL, args.jsonl)

    questions = build_dev_split(
        jsonl_path=args.jsonl,
        pdfs_dir=args.pdfs_dir,
        output_path=args.output,
        max_answerable=args.max_answerable,
        num_unanswerable=args.unanswerable,
        download_pdfs=not args.skip_download,
        balanced=args.balanced,
        exclude_doc_ids=exclude_docs or None,
        exclude_question_ids=exclude_qids or None,
        exclude_companies=exclude_companies or None,
        only_local_pdfs=args.only_local_pdfs,
        round_robin=args.round_robin,
    )
    ans = sum(1 for q in questions if q.answerable)
    unans = sum(1 for q in questions if not q.answerable)
    docs = sorted({q.doc_id for q in questions if q.answerable})
    print(
        f"Wrote {len(questions)} questions ({ans} answerable, {unans} unanswerable) "
        f"across {len(docs)} docs -> {args.output}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
