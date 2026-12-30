"""TDD tests for deterministic multi-PDF financial overview endpoints."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from auditproof.api import create_app
from auditproof.config import Settings
from auditproof.storage import AuditStore

API = "/api/v1"


@pytest.fixture
def settings(tmp_path):
    return Settings(
        _env_file=None,
        data_dir=tmp_path,
        enable_ocr=False,
        enable_vision=False,
        enable_reranker=False,
    )


@pytest.fixture
def app_and_store(settings):
    store = AuditStore(settings.db_path)
    app = create_app(settings, llm_client=object())
    return TestClient(app), store


def _make_ws(client: TestClient, name: str = "Apple Inc.") -> str:
    resp = client.post(f"{API}/workspaces", json={"name": name, "ticker": "AAPL"})
    assert resp.status_code == 201, resp.text
    return resp.json()["workspace_id"]


def _seed_doc_with_tables(
    store: AuditStore,
    *,
    doc_id: str,
    workspace_id: str,
    filename: str | None = None,
    display_name: str | None = None,
    company: str = "Apple Inc.",
    fiscal_year: int = 2023,
    ingested_at: str = "2026-12-01T12:00:00Z",
    tables: list[dict] | None = None,
    page_count: int = 50,
    toc_nodes: list[dict] | None = None,
    chunks: list[dict] | None = None,
) -> None:
    store.upsert_document(
        doc={
            "doc_id": doc_id,
            "filename": filename or f"{doc_id}.pdf",
            "display_name": display_name,
            "company": company,
            "fiscal_year": fiscal_year,
            "doc_type": "10-K",
            "page_count": page_count,
            "workspace_id": workspace_id,
            "ingested_at": ingested_at,
        },
        toc_nodes=toc_nodes or [],
        chunks=chunks or [],
        tables=tables or [],
    )


def _income_stmt_table(
    *,
    table_id: str,
    page: int = 31,
    headers: list[str],
    rows: list[list[str]],
    numeric_rows: list[list[float | None]] | None = None,
    unit_scale: str = "millions",
    section: str = "Item 8 — Consolidated Statements of Operations",
    caption: str = "Consolidated Statements of Operations (in millions)",
    bbox: list[float] | None = None,
) -> dict:
    return {
        "table_id": table_id,
        "page": page,
        "section": section,
        "caption": caption,
        "unit_scale": unit_scale,
        "headers": headers,
        "rows": rows,
        "numeric_rows": numeric_rows if numeric_rows is not None else [],
        "bbox": bbox if bbox is not None else [72.0, 210.5, 540.2, 248.0],
    }


def test_overview_empty_workspace_returns_empty_mode(app_and_store):
    client, _ = app_and_store
    ws_id = _make_ws(client)

    resp = client.get(f"{API}/workspaces/{ws_id}/overview")
    assert resp.status_code == 200, resp.text
    assert resp.json() == {
        "workspace_id": ws_id,
        "selected_doc_id": None,
        "total_documents": 0,
        "financial_document_count": 0,
        "general_document_count": 0,
        "mode": "empty",
        "documents_summary": [],
        "kpis": [],
        "chart_series": [],
        "table_insights": None,
        "document_profile": None,
    }

    global_resp = client.get(f"{API}/overview")
    assert global_resp.status_code == 200
    assert global_resp.json()["workspace_id"] is None
    assert global_resp.json()["mode"] == "empty"


def test_overview_non_financial_pdfs_return_general_mode(app_and_store):
    client, store = app_and_store
    ws_id = _make_ws(client, "Legal Contracts")

    _seed_doc_with_tables(
        store,
        doc_id="msa_2025",
        workspace_id=ws_id,
        filename="Master_Services_Agreement.pdf",
        company="Acme Legal",
        fiscal_year=2025,
        tables=[
            {
                "table_id": "msa_t1",
                "page": 4,
                "section": "Section 3 — SLA Tiers",
                "caption": "Response Time Targets",
                "unit_scale": "unknown",
                "headers": ["Tier", "Response Time"],
                "rows": [["P1", "15 minutes"], ["P2", "2 hours"]],
                "numeric_rows": [[None, None], [None, None]],
                "bbox": [50.0, 100.0, 500.0, 180.0],
            }
        ],
    )

    resp = client.get(f"{API}/workspaces/{ws_id}/overview")
    assert resp.status_code == 200
    body = resp.json()
    assert body["mode"] == "general"
    assert body["total_documents"] == 1
    assert body["financial_document_count"] == 0
    assert body["general_document_count"] == 1
    assert body["kpis"] == []
    assert body["chart_series"] == []
    assert body["documents_summary"] == [
        {
            "doc_id": "msa_2025",
            "display_name": "Master_Services_Agreement.pdf",
            "fiscal_year": 2025,
            "has_financial_data": False,
            "metrics_found": 0,
        }
    ]


def test_overview_single_financial_pdf_multi_year_kpis_and_citations(app_and_store):
    client, store = app_and_store
    ws_id = _make_ws(client)

    _seed_doc_with_tables(
        store,
        doc_id="aapl_2023_10k",
        workspace_id=ws_id,
        filename="AAPL_FY2023_10K.pdf",
        fiscal_year=2023,
        tables=[
            _income_stmt_table(
                table_id="aapl23_ops",
                headers=["Line Item", "FY2023", "FY2022"],
                rows=[
                    ["Total net sales", "$383,285", "$394,328"],
                    ["Gross margin", "$169,148", "$170,782"],
                    ["Operating income", "$114,301", "$119,437"],
                    ["Net income", "$96,995", "$99,803"],
                ],
                numeric_rows=[
                    [None, 383285.0, 394328.0],
                    [None, 169148.0, 170782.0],
                    [None, 114301.0, 119437.0],
                    [None, 96995.0, 99803.0],
                ],
            )
        ],
    )

    resp = client.get(f"{API}/workspaces/{ws_id}/overview")
    assert resp.status_code == 200
    body = resp.json()
    assert body["mode"] == "financial"
    assert body["selected_doc_id"] is None
    assert body["total_documents"] == 1
    assert body["financial_document_count"] == 1
    assert body["general_document_count"] == 0

    kpis_by_id = {k["id"]: k for k in body["kpis"]}
    assert list(kpis_by_id.keys()) == ["revenue", "gross_margin", "operating_income", "net_income"]

    rev = kpis_by_id["revenue"]
    assert rev["label"] == "Total Revenue"
    assert rev["value"] == "$383,285M"
    assert rev["delta"] == "-2.80%"
    assert rev["delta_direction"] == "down"
    assert rev["trend_note"] == "Down $11,043M vs 2022"
    assert rev["source_note"] == "AAPL_FY2023_10K.pdf · p. 31"
    assert rev["citation"]["doc_id"] == "aapl_2023_10k"
    assert rev["citation"]["page"] == 31
    assert rev["citation"]["source_type"] == "table"
    assert rev["citation"]["confidence"] == "EXTRACTED"
    assert rev["citation"]["unit_scale"] == "millions"
    assert rev["citation"]["bbox"] == [72.0, 210.5, 540.2, 248.0]

    gm = kpis_by_id["gross_margin"]
    assert gm["value"] == "44.1%"
    assert gm["delta_direction"] == "up"
    assert gm["delta"] == "+0.8 pp"

    series = body["chart_series"]
    assert [p["period"] for p in series] == ["2022", "2023"]
    assert series[0]["revenue"] == 394328.0
    assert series[0]["net_income"] == 99803.0
    assert series[0]["gross_margin_pct"] == 43.3
    assert series[1]["revenue"] == 383285.0
    assert series[1]["net_income"] == 96995.0
    assert series[1]["gross_margin_pct"] == 44.1


def test_overview_derives_accenture_margins_from_the_same_statement(app_and_store):
    client, store = app_and_store
    ws_id = _make_ws(client, "Accenture")
    _seed_doc_with_tables(
        store, doc_id="accenture", workspace_id=ws_id, filename="Accenture-2024-10-K.pdf",
        fiscal_year=2024, page_count=106,
        tables=[
            _income_stmt_table(
                table_id="accenture_ops", page=68, headers=["", "Col 1", "Col 2", "Col 3"],
                unit_scale="thousands", section="Consolidated Income Statements",
                rows=[
                    ["", "2024", "2023", "2022"],
                    ["Revenues", "$64,896,464", "$64,111,745", "$61,594,305"],
                    ["Cost of services", "43,734,147", "43,380,138", "41,892,766"],
                    ["Cost of services % of revenue", "67.4", "67.7", "68.0"],
                    ["Total operating expenses", "55,300,617", "55,301,856", "52,227,124"],
                    ["OPERATING INCOME", "9,595,847", "8,809,889", "9,367,181"],
                    ["NET INCOME", "7,419,197", "7,003,530", "6,988,960"],
                ],
            ),
            _income_stmt_table(
                table_id="unrelated_cost", page=69, headers=["Line item", "2021"],
                rows=[["Cost of sales", "$45"]],
            ),
            _income_stmt_table(
                table_id="unrelated_revenue", page=70, headers=["Line item", "2021"],
                rows=[["Total revenues", "$50"]],
            ),
        ],
    )

    body = client.get(f"{API}/workspaces/{ws_id}/overview").json()
    series = body["chart_series"]
    assert [
        (p["period"], p["gross_margin_pct"], p["operating_margin_pct"], p["net_margin_pct"])
        for p in series
    ] == [
        ("2021", None, None, None), ("2022", 32.0, 15.2, 11.3),
        ("2023", 32.3, 13.7, 10.9), ("2024", 32.6, 14.8, 11.4),
    ]
    assert series[-1]["operating_income"] == 9595.85
    assert series[-1]["net_income"] == 7419.2
    gross_margin = next(k for k in body["kpis"] if k["id"] == "gross_margin")
    assert gross_margin["value"] == "32.6%"
    assert gross_margin["delta"] == "+0.3 pp"
    assert gross_margin["citation"]["page"] == 68
    assert gross_margin["citation"]["quote"] == "Cost of services | 43,734,147 | 43,380,138 | 41,892,766"


def test_overview_aligns_split_accounting_cells_with_bdc_years(app_and_store):
    client, store = app_and_store
    ws_id = _make_ws(client, "MidCap Financial")
    _seed_doc_with_tables(
        store, doc_id="mfic", workspace_id=ws_id, fiscal_year=2025, page_count=254,
        tables=[_income_stmt_table(
            table_id="mfic_ops", page=101, unit_scale="thousands",
            headers=["", "Year Ended December 31,", "", "", "", "", "", "", "", ""],
            rows=[
                ["", "2025", "", "", "2024", "", "", "2023", "", ""],
                ["Investment Income", "", "", "", "", "", "", "", "", ""],
                ["Total Investment Income", "$", "320,875", "", "$", "301,782", "", "$", "276,522", ""],
                ["Net Investment Income", "$", "141,995", "", "$", "133,296", "", "$", "(15,999", ")"],
                ["Net Increase in Net Assets Resulting from Operations", "", "63,000", "", "", "98,000", "", "", "5,000", ""],
            ],
            numeric_rows=[
                [None, 2025.0, None, None, 2024.0, None, None, 2023.0, None, None],
                [None] * 10,
                [None, None, 320875.0, None, None, 301782.0, None, None, 276522.0, None],
                [None, None, 141995.0, None, None, 133296.0, None, None, 15999.0, None],
                [None, None, 63000.0, None, None, 98000.0, None, None, 5000.0, None],
            ],
        ), _income_stmt_table(
            table_id="mfic_mda", page=87, unit_scale="unknown",
            section="Item 7. Management's Discussion and Analysis", caption="Results of Operations",
            headers=["", "Year Ended December 31,", "", "", ""],
            rows=[
                ["(in millions)*", "2025", "2024", "", ""],
                ["Total Investment Income", "$320.9", "$", "301.8", ""],
                ["Net Investment Income", "$142.0", "$", "133.3", ""],
            ],
        )],
    )

    body = client.get(f"{API}/workspaces/{ws_id}/overview?doc_id=mfic").json()
    assert body["mode"] == "financial"
    assert [(p["period"], p["revenue"], p["net_income"]) for p in body["chart_series"]] == [
        ("2023", 276.52, -16.0), ("2024", 301.78, 133.3), ("2025", 320.88, 142.0),
    ]
    assert body["chart_series"][0]["net_margin_pct"] == -5.8
    assert body["chart_series"][0]["gross_margin_pct"] is None
    assert body["chart_series"][0]["operating_income"] is None
    assert all(p["citation"]["page"] == 101 for p in body["chart_series"])


def test_general_overview_selects_clean_scoped_numeric_table_and_profiles_sections(app_and_store):
    client, store = app_and_store
    ws_id = _make_ws(client, "Service Levels")
    _seed_doc_with_tables(
        store, doc_id="sla", workspace_id=ws_id, page_count=35,
        tables=[_income_stmt_table(
            table_id="uptime", page=12, section="Service Levels", caption="Uptime targets",
            unit_scale="unknown", headers=["Service", "December 31, 2025 (%)", "", "December 31, 2024", ""],
            rows=[
                ["Core API", "99.9%", "", "99.5", ""],
                ["Reporting", "98%", "", "97", ""],
                ["Usage exports", "95%", "", "90", ""],
                ["Core API", "99.9%", "", "99.5", ""],
                ["Legacy exports", "0%", "", "0", ""],
                ["Service fees", "$120", "", "$95", ""],
            ],
        )],
        toc_nodes=[
            {"node_id": "index", "title": "Item 1.", "start_page": 2, "end_page": 2},
            {"node_id": "index_continued", "title": "Item 16.", "start_page": 2, "end_page": 4},
            {"node_id": "part", "title": "Part I", "start_page": 3, "end_page": 35},
            {"node_id": "terms", "parent_id": "part", "title": "Terms", "start_page": 3, "end_page": 11},
            {"node_id": "sla", "parent_id": "part", "title": "Service Levels", "start_page": 12, "end_page": 24},
            {"node_id": "reports", "parent_id": "part", "title": "Reporting", "start_page": 25, "end_page": 31},
            {"node_id": "support", "parent_id": "part", "title": "Support", "start_page": 32, "end_page": 35},
        ],
        chunks=[
            {"chunk_id": "text", "page": 12, "source_type": "text", "content": "Service Levels",
             "bbox": [12.0, 88.0, 180.0, 102.0]},
            {"chunk_id": "table", "page": 12, "source_type": "table", "content": "Uptime targets"},
            {"chunk_id": "ocr", "page": 24, "source_type": "ocr", "content": "Availability"},
            {"chunk_id": "outside", "page": 25, "source_type": "chart_vlm", "content": "Report chart"},
        ],
    )
    _seed_doc_with_tables(
        store, doc_id="schedule", workspace_id=ws_id,
        toc_nodes=[{"node_id": "sla", "title": "Holdings", "start_page": 7, "end_page": 15}],
        tables=[_income_stmt_table(
            table_id="schedule", page=7, section="Schedule of Investments", caption="Positions",
            unit_scale="unknown", headers=["Holding", "2025", "2024"],
            rows=[["Holding A", "95", "90"], ["Holding B", "85", "80"], ["Holding C", "75", "70"]],
        )],
    )

    workspace = client.get(f"{API}/workspaces/{ws_id}/overview").json()
    body = client.get(f"{API}/workspaces/{ws_id}/overview?doc_id=sla").json()
    assert body["mode"] == "general"
    insights = body["table_insights"]
    assert workspace["table_insights"] == insights
    assert workspace["document_profile"]["total_pages"] == 85
    profile_ids = [s["id"] for s in workspace["document_profile"]["sections"]]
    assert len(profile_ids) == len(set(profile_ids))
    assert insights == {
        "title": "Uptime targets", "doc_id": "sla", "filename": "sla.pdf", "page": 12,
        "section": "Service Levels", "unit_label": "%", "series_labels": ["2025", "2024"],
        "rows": [
            {"label": "Core API", "values": [99.9, 99.5]},
            {"label": "Reporting", "values": [98.0, 97.0]},
            {"label": "Usage exports", "values": [95.0, 90.0]},
        ],
        "citation": {
            "citation_id": insights["citation"]["citation_id"], "doc_id": "sla",
            "filename": "sla.pdf", "company": "Apple Inc.", "fiscal_year": 2023,
            "page": 12, "section": "Service Levels", "source_type": "table",
            "confidence": "EXTRACTED", "unit_scale": "unknown",
            "quote": "Core API | 99.9% | 99.5", "bbox": [72.0, 210.5, 540.2, 248.0],
        },
    }
    profile = body["document_profile"]
    assert (profile["total_pages"], profile["total_chunks"], profile["total_tables"]) == (35, 4, 1)
    assert profile["lane_counts"] == {"text": 1, "table": 1, "ocr": 1, "chart_vlm": 1}
    assert [(s["id"], s["page_span"], s["chunk_count"], s["table_count"]) for s in profile["sections"]] == [
        ("sla", 13, 3, 1), ("terms", 9, 0, 0), ("reports", 7, 1, 0), ("support", 4, 0, 0),
    ]
    assert profile["sections"][0]["citation"]["bbox"] == [12.0, 88.0, 180.0, 102.0]
    assert profile["sections"][0]["citation"]["page"] == 12


def test_pure_text_overview_has_page_bands_without_a_toc(app_and_store):
    client, store = app_and_store
    ws_id = _make_ws(client, "Contracts")
    _seed_doc_with_tables(
        store, doc_id="contract", workspace_id=ws_id, page_count=21,
        chunks=[
            {"chunk_id": f"text_{page}", "page": page, "source_type": "text", "content": f"Clause {page}"}
            for page in (1, 10, 12, 21)
        ],
    )

    body = client.get(f"{API}/workspaces/{ws_id}/overview").json()
    assert body["mode"] == "general"
    assert body["table_insights"] is None
    profile = body["document_profile"]
    assert (profile["total_pages"], profile["total_chunks"], profile["total_tables"]) == (21, 4, 0)
    assert profile["lane_counts"] == {"text": 4, "table": 0, "ocr": 0, "chart_vlm": 0}
    assert [
        (s["title"], s["start_page"], s["end_page"], s["chunk_count"], s["table_count"], s["citation"]["page"])
        for s in profile["sections"]
    ] == [("Pages 1–10", 1, 10, 2, 0, 1), ("Pages 11–20", 11, 20, 1, 0, 11), ("Page 21", 21, 21, 1, 0, 21)]
    assert profile["sections"][0]["citation"]["quote"] == "Clause 1"


def test_overview_single_period_sets_null_delta_and_unit_scale_normalization(app_and_store):
    client, store = app_and_store
    ws_id = _make_ws(client, "Startup Corp")

    _seed_doc_with_tables(
        store,
        doc_id="startup_2024",
        workspace_id=ws_id,
        filename="Startup_2024.pdf",
        company="Startup Corp",
        fiscal_year=2024,
        tables=[
            _income_stmt_table(
                table_id="t1",
                page=12,
                unit_scale="thousands",
                headers=["Metric", "Amount"],
                rows=[
                    ["Total Revenue", "$12,500,000"],
                    ["Net Income", "$(1,200,000)"],
                ],
                numeric_rows=[],  # force fallback parsing from `rows`
            )
        ],
    )

    body = client.get(f"{API}/workspaces/{ws_id}/overview").json()
    kpis_by_id = {k["id"]: k for k in body["kpis"]}
    assert kpis_by_id["revenue"]["value"] == "$12,500M"
    assert kpis_by_id["revenue"]["delta"] is None
    assert kpis_by_id["revenue"]["delta_direction"] == "flat"
    assert kpis_by_id["revenue"]["trend_note"] == "Single period indexed"
    assert kpis_by_id["net_income"]["value"] == "-$1,200M"
    assert body["chart_series"][0]["period"] == "2024"
    assert body["chart_series"][0]["revenue"] == 12500.0
    assert body["chart_series"][0]["net_income"] == -1200.0


def test_overview_merges_two_financial_pdfs_prefers_newest_and_mixes_general_pdf(app_and_store):
    client, store = app_and_store
    ws_id = _make_ws(client)

    # Older FY2022 filing reports FY2021 and FY2022 (FY2022 slightly different before restatement)
    _seed_doc_with_tables(
        store,
        doc_id="aapl_2022_10k",
        workspace_id=ws_id,
        filename="AAPL_FY2022_10K.pdf",
        fiscal_year=2022,
        ingested_at="2026-12-01T10:00:00Z",
        tables=[
            _income_stmt_table(
                table_id="t22",
                page=29,
                headers=["Item", "2022", "2021"],
                rows=[
                    ["Total net sales", "$390,000", "$365,817"],
                    ["Net income", "$98,000", "$94,680"],
                ],
                numeric_rows=[
                    [None, 390000.0, 365817.0],
                    [None, 98000.0, 94680.0],
                ],
            )
        ],
    )

    # Newer FY2023 filing overrides overlapping FY2022 with restated/comparative numbers
    _seed_doc_with_tables(
        store,
        doc_id="aapl_2023_10k",
        workspace_id=ws_id,
        filename="AAPL_FY2023_10K.pdf",
        fiscal_year=2023,
        ingested_at="2026-12-02T10:00:00Z",
        tables=[
            _income_stmt_table(
                table_id="t23",
                page=31,
                headers=["Item", "2023", "2022"],
                rows=[
                    ["Total net sales", "$383,285", "$394,328"],
                    ["Gross profit", "$169,148", "$170,782"],
                    ["Operating income", "$114,301", "$119,437"],
                    ["Net income", "$96,995", "$99,803"],
                ],
                numeric_rows=[
                    [None, 383285.0, 394328.0],
                    [None, 169148.0, 170782.0],
                    [None, 114301.0, 119437.0],
                    [None, 96995.0, 99803.0],
                ],
            )
        ],
    )

    # Non-financial PDF in the same workspace
    _seed_doc_with_tables(
        store,
        doc_id="board_memo",
        workspace_id=ws_id,
        filename="Board_Memo.pdf",
        fiscal_year=2023,
        tables=[],
    )

    merged = client.get(f"{API}/workspaces/{ws_id}/overview").json()
    assert merged["mode"] == "financial"
    assert merged["total_documents"] == 3
    assert merged["financial_document_count"] == 2
    assert merged["general_document_count"] == 1
    assert len(merged["documents_summary"]) == 3

    by_period = {p["period"]: p for p in merged["chart_series"]}
    assert list(by_period.keys()) == ["2021", "2022", "2023"]
    assert by_period["2021"]["revenue"] == 365817.0
    assert by_period["2021"]["citation"]["doc_id"] == "aapl_2022_10k"
    # Overlap year 2022 MUST prefer newer FY2023 filing
    assert by_period["2022"]["revenue"] == 394328.0
    assert by_period["2022"]["citation"]["doc_id"] == "aapl_2023_10k"
    assert by_period["2023"]["revenue"] == 383285.0

    # Single-PDF filter (?doc_id=) scopes KPIs & chart_series while preserving full documents_summary
    filtered = client.get(f"{API}/workspaces/{ws_id}/overview", params={"doc_id": "aapl_2022_10k"}).json()
    assert filtered["selected_doc_id"] == "aapl_2022_10k"
    assert len(filtered["documents_summary"]) == 3
    assert [p["period"] for p in filtered["chart_series"]] == ["2021", "2022"]
    assert filtered["chart_series"][1]["revenue"] == 390000.0
    rev_kpi = next(k for k in filtered["kpis"] if k["id"] == "revenue")
    assert rev_kpi["value"] == "$390,000M"
    assert rev_kpi["citation"]["doc_id"] == "aapl_2022_10k"


def test_overview_404_on_unknown_workspace_or_doc_id(app_and_store):
    client, store = app_and_store
    ws_id = _make_ws(client)
    other_ws_id = _make_ws(client, "Other")
    _seed_doc_with_tables(store, doc_id="other_doc", workspace_id=other_ws_id, tables=[])

    assert client.get(f"{API}/workspaces/missing_ws/overview").status_code == 404
    assert client.get(f"{API}/workspaces/{ws_id}/overview", params={"doc_id": "other_doc"}).status_code == 404
    assert client.get(f"{API}/overview", params={"doc_id": "does_not_exist"}).status_code == 404


def test_list_tables_for_documents_and_billions_scale(app_and_store):
    client, store = app_and_store
    ws_id = _make_ws(client, "Mega Corp")
    _seed_doc_with_tables(
        store,
        doc_id="mega_2024",
        workspace_id=ws_id,
        fiscal_year=2024,
        tables=[
            _income_stmt_table(
                table_id="mega_t1",
                unit_scale="billions",
                headers=["Line", "2024", "2023"],
                rows=[["Revenues", "50.5", "40.0"]],
                numeric_rows=[[None, 50.5, 40.0]],
            )
        ],
    )
    assert store.list_tables_for_documents([]) == []
    tables = store.list_tables_for_documents(["mega_2024"])
    assert len(tables) == 1
    assert set(tables[0].keys()) == {
        "table_id", "doc_id", "page", "section", "caption",
        "unit_scale", "headers", "rows", "numeric_rows", "bbox",
    }

    body = client.get(f"{API}/workspaces/{ws_id}/overview").json()
    rev = next(k for k in body["kpis"] if k["id"] == "revenue")
    assert rev["value"] == "$50,500M"
    assert rev["delta"] == "+26.25%"
    assert rev["delta_direction"] == "up"


def test_overview_recovers_caption_years_and_prefers_ops_over_note16_segment(app_and_store):
    client, store = app_and_store
    ws_id = _make_ws(client, "Tesla Inc.")

    # Tesla-style: Consolidated Statements of Operations stores years in caption,
    # while Note 16 Segment Reporting has years directly in headers.
    _seed_doc_with_tables(
        store,
        doc_id="tsla_20251231_gen",
        workspace_id=ws_id,
        filename="tsla-20251231-gen.pdf",
        company="tsla-20251231-gen",
        fiscal_year=2025,
        ingested_at="2026-12-29T20:15:51Z",
        tables=[
            _income_stmt_table(
                table_id="tsla_ops_p53",
                page=53,
                section="ITEM 8. FINANCIAL STATEMENTS AND SUPPLEMENTARY DATA",
                caption=(
                    "Tesla, Inc.\n"
                    "Consolidated Statements of Operations\n"
                    "(in millions, except per share data)\n"
                    "Year Ended December 31,\n"
                    "2025 2024 2023"
                ),
                headers=["Revenues", "", "", ""],
                rows=[
                    ["Automotive sales", "$65,821", "$72,480", "$78,509"],
                    ["Total revenues", "94,827", "97,690", "96,773"],
                    ["Gross profit", "17,094", "17,450", "17,660"],
                    ["Income from operations", "4,355", "7,076", "8,891"],
                    ["Net income", "3,855", "7,153", "14,974"],
                ],
                numeric_rows=[
                    [None, 65821.0, 72480.0, 78509.0],
                    [None, 94827.0, 97690.0, 96773.0],
                    [None, 17094.0, 17450.0, 17660.0],
                    [None, 4355.0, 7076.0, 8891.0],
                    [None, 3855.0, 7153.0, 14974.0],
                ],
            ),
            # Note 16 Segment table (must NEVER beat Consolidated Statements of Operations)
            _income_stmt_table(
                table_id="tsla_note16_p97",
                page=97,
                section="Note 16 – Segment Reporting and Information about Geographic Areas",
                caption="The following table presents revenues, cost of revenues and gross profit by reportable segment (in millions):",
                headers=["", "", "2025", "Year Ended December 31, 2024", "2023"],
                rows=[
                    ["Revenues", "", "$82,056", "$87,604", "$90,738"],
                    ["Gross profit", "", "$13,292", "$14,810", "$16,519"],
                ],
                numeric_rows=[
                    [None, None, 82056.0, 87604.0, 90738.0],
                    [None, None, 13292.0, 14810.0, 16519.0],
                ],
            ),
            # MD&A comparison table with delta columns ($ % $ %) MUST NOT misalign caption years
            _income_stmt_table(
                table_id="tsla_mda_p40",
                page=40,
                section="ITEM 7. MD&A",
                caption=(
                    "Results of Operations\n"
                    "Year Ended December 31, 2025 vs. 2024 Change 2024 vs. 2023 Change\n"
                    "(Dollars in millions) 2025 2024 2023 $ % $ %"
                ),
                headers=["Automotive sales", "$65,821", "$72,480", "$78,509", "$(6,659)", "(9)", "%", "$(6,029)", "(8)", "%"],
                rows=[
                    ["Total revenues", "$94,827", "$97,690", "$96,773", "$(2,863)", "(3)", "%", "$917", "1", "%"],
                ],
                numeric_rows=[],
            ),
        ],
    )

    body = client.get(f"{API}/workspaces/{ws_id}/overview", params={"doc_id": "tsla_20251231_gen"}).json()
    assert body["mode"] == "financial"
    by_period = {p["period"]: p for p in body["chart_series"]}
    assert [p["period"] for p in body["chart_series"]] == ["2023", "2024", "2025"]
    assert by_period["2025"]["revenue"] == 94827.0
    assert by_period["2024"]["revenue"] == 97690.0
    assert by_period["2023"]["revenue"] == 96773.0
    assert by_period["2025"]["net_income"] == 3855.0
    kpis = {k["id"]: k for k in body["kpis"]}
    assert kpis["revenue"]["value"] == "$94,827M"
    assert kpis["revenue"]["citation"]["page"] == 53
    assert kpis["net_income"]["value"] == "$3,855M"


def test_overview_recovers_first_row_years_and_ignores_pct_header_columns(app_and_store):
    client, store = app_and_store
    ws_id = _make_ws(client, "RowYear Co")

    _seed_doc_with_tables(
        store,
        doc_id="rowyear_2025",
        workspace_id=ws_id,
        company="RowYear Co",
        fiscal_year=2025,
        tables=[
            _income_stmt_table(
                table_id="ry_t1",
                page=10,
                headers=["Line Item", "", "", ""],
                rows=[
                    ["", "2025", "2024", "2023"],
                    ["Revenues", "500", "400", "300"],
                    ["Total revenues", "1,000", "900", "800"],
                    ["Gross profit", "400", "360", "320"],
                ],
                numeric_rows=[],
            ),
            # Column header carries '%' — must NOT be treated as dollar gross profit
            _income_stmt_table(
                table_id="ry_pct_hdr",
                page=11,
                headers=["Line Item", "2025 %", "2024 %"],
                rows=[
                    ["Gross profit", "45.0", "44.0"],
                ],
                numeric_rows=[[None, 45.0, 44.0]],
            ),
        ],
    )

    body = client.get(f"{API}/workspaces/{ws_id}/overview").json()
    by_period = {p["period"]: p for p in body["chart_series"]}
    assert [p["period"] for p in body["chart_series"]] == ["2023", "2024", "2025"]
    # Exact "Total revenues" beats bare "Revenues"
    assert by_period["2025"]["revenue"] == 1000.0
    assert by_period["2025"]["gross_margin_pct"] == 40.0


def test_overview_never_mixes_distinct_companies_and_doc_id_mode_general(app_and_store):
    client, store = app_and_store
    ws_id = _make_ws(client, "Mixed Workspace")

    # Apple FY2024 (older ingestion)
    _seed_doc_with_tables(
        store,
        doc_id="10_q4_2024_as_filed",
        workspace_id=ws_id,
        filename="10-Q4-2024-As-Filed.pdf",
        company="10-Q4-2024-As-Filed",
        fiscal_year=2024,
        ingested_at="2026-12-29T17:20:00Z",
        tables=[
            _income_stmt_table(
                table_id="aapl_ops",
                page=32,
                headers=["Net sales:", "September 28, 2024", "September 30, 2023"],
                rows=[
                    ["Total net sales", "391,035", "383,285"],
                    ["Gross margin", "180,683", "169,148"],
                    ["Operating income", "123,216", "114,301"],
                    ["Net income", "93,736", "96,995"],
                ],
                numeric_rows=[
                    [None, 391035.0, 383285.0],
                    [None, 180683.0, 169148.0],
                    [None, 123216.0, 114301.0],
                    [None, 93736.0, 96995.0],
                ],
            )
        ],
    )

    # Tesla FY2025 (newer ingestion) — even if only revenue+gross_profit are in Note 16,
    # Apple's FY2024 Net Income must NEVER be paired with Tesla's FY2024 Revenue!
    _seed_doc_with_tables(
        store,
        doc_id="tsla_20251231_gen",
        workspace_id=ws_id,
        filename="tsla-20251231-gen.pdf",
        company="tsla-20251231-gen",
        fiscal_year=2025,
        ingested_at="2026-12-29T20:15:51Z",
        tables=[
            _income_stmt_table(
                table_id="tsla_seg",
                page=97,
                section="Note 16 – Segment Reporting",
                headers=["", "2025", "2024", "2023"],
                rows=[
                    ["Total revenues", "94,827", "97,690", "96,773"],
                    ["Gross profit", "17,094", "17,450", "17,660"],
                ],
                numeric_rows=[
                    [None, 94827.0, 97690.0, 96773.0],
                    [None, 17094.0, 17450.0, 17660.0],
                ],
            )
        ],
    )

    # MFIC non-financial doc in same workspace
    _seed_doc_with_tables(
        store,
        doc_id="mfic_form_10k_dec2025",
        workspace_id=ws_id,
        filename="mfic-form-10k-dec2025.pdf",
        company="mfic-form-10k-dec2025",
        fiscal_year=2025,
        ingested_at="2026-12-29T20:26:41Z",
        tables=[],
    )

    # Workspace overview anchors to single primary financial entity (no Apple+Tesla mixing)
    merged = client.get(f"{API}/workspaces/{ws_id}/overview").json()
    assert merged["mode"] == "financial"
    assert len(merged["documents_summary"]) == 3
    for point in merged["chart_series"]:
        if point["revenue"] and point["net_income"] is not None:
            assert point["net_income"] / point["revenue"] < 0.5
    kpis_by_id = {k["id"]: k for k in merged["kpis"]}
    doc_ids_in_kpis = {k["citation"]["doc_id"] for k in kpis_by_id.values()}
    assert len(doc_ids_in_kpis) == 1

    # Explicitly selecting non-financial doc returns mode="general" (NOT mode="financial" with empty kpis!)
    mfic = client.get(
        f"{API}/workspaces/{ws_id}/overview", params={"doc_id": "mfic_form_10k_dec2025"}
    ).json()
    assert mfic["mode"] == "general"
    assert mfic["kpis"] == []
    assert mfic["chart_series"] == []
    assert len(mfic["documents_summary"]) == 3


def test_list_audit_logs_workspace_fallback_uses_filter_doc_ids_for_abstained_runs(app_and_store):
    client, store = app_and_store
    ws_a = _make_ws(client, "Workspace A")
    ws_b = _make_ws(client, "Workspace B")

    _seed_doc_with_tables(store, doc_id="doc_a", workspace_id=ws_a, tables=[])
    _seed_doc_with_tables(store, doc_id="doc_b", workspace_id=ws_b, tables=[])

    # Abstained run with NO filters.workspace_id and EMPTY citations, scoped to doc_a
    store.save_audit_log(
        run_id="run_abstained_no_ws",
        question="Unknown metric?",
        filters={"company": None, "fiscal_years": [], "doc_ids": ["doc_a"]},
        verdict="ABSTAINED",
        response={"run_id": "run_abstained_no_ws", "verdict": "ABSTAINED", "citations": []},
        latency_ms=100,
    )

    logs_a = store.list_audit_logs(workspace_id=ws_a)
    logs_b = store.list_audit_logs(workspace_id=ws_b)
    assert [r["run_id"] for r in logs_a] == ["run_abstained_no_ws"]
    assert logs_b == []
