import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";
import { QuickOverview } from "./quick-overview";
import type {
  DocumentRecord,
  WorkspaceOverviewResponse,
} from "@/lib/api-types";
import type { CompanyWorkspace } from "@/lib/workspace-types";

const WORKSPACE: CompanyWorkspace = {
  id: "default",
  name: "Default Workspace",
  ticker: "AAPL",
  description: "Apple Inc. filings",
  icon: "building",
  color: "obsidian",
  createdAt: "2026-12-29T00:00:00Z",
  kpis: [],
  chartSeries: [],
  tocNodes: [],
};

const DOC: DocumentRecord = {
  doc_id: "doc_aapl_2024",
  filename: "10-Q4-2024-As-Filed.pdf",
  display_name: "Apple inc.",
  workspace_id: "default",
  company: "Apple Inc.",
  fiscal_year: 2024,
  doc_type: "10-K",
  page_count: 121,
  ingested_at: "2026-12-29T17:00:00Z",
};

const OVERVIEW: WorkspaceOverviewResponse = {
  workspace_id: "default",
  selected_doc_id: null,
  total_documents: 1,
  financial_document_count: 1,
  general_document_count: 0,
  mode: "financial",
  kpis: [
    {
      id: "kpi_rev",
      label: "Total Net Sales",
      value: "$391,035M",
      delta: "+2.0% YoY",
      delta_direction: "up",
      trend_note: "FY2024 vs FY2023",
      source_note: "Apple inc. · p. 32",
      citation: {
        citation_id: "ov_rev",
        doc_id: "doc_aapl_2024",
        filename: "10-Q4-2024-As-Filed.pdf",
        company: "Apple Inc.",
        fiscal_year: 2024,
        page: 32,
        section: "Consolidated Statements of Operations",
        source_type: "table",
        confidence: "EXTRACTED",
        unit_scale: "millions",
        quote: "Total net sales $ 391,035 $ 383,285 $ 394,328",
        bbox: [40, 120, 560, 140],
      },
    },
  ],
  chart_series: [
    {
      period: "2022",
      revenue: 394328,
      net_income: 99803,
      gross_margin_pct: 43.3,
      source_label: "Apple inc. · p. 32",
      citation: {
        citation_id: "ov_2022",
        doc_id: "doc_aapl_2024",
        filename: "10-Q4-2024-As-Filed.pdf",
        company: "Apple Inc.",
        fiscal_year: 2024,
        page: 32,
        section: "Consolidated Statements of Operations",
        source_type: "table",
        confidence: "EXTRACTED",
        unit_scale: "millions",
        quote: "Total net sales 394,328",
        bbox: [40, 120, 560, 140],
      },
    },
    {
      period: "2023",
      revenue: 383285,
      net_income: 96995,
      gross_margin_pct: 44.1,
      source_label: "Apple inc. · p. 32",
      citation: {
        citation_id: "ov_2023",
        doc_id: "doc_aapl_2024",
        filename: "10-Q4-2024-As-Filed.pdf",
        company: "Apple Inc.",
        fiscal_year: 2024,
        page: 32,
        section: "Consolidated Statements of Operations",
        source_type: "table",
        confidence: "EXTRACTED",
        unit_scale: "millions",
        quote: "Total net sales 383,285",
        bbox: [40, 120, 560, 140],
      },
    },
    {
      period: "2024",
      revenue: 391035,
      net_income: 93736,
      gross_margin_pct: 46.2,
      source_label: "Apple inc. · p. 32",
      citation: {
        citation_id: "ov_2024",
        doc_id: "doc_aapl_2024",
        filename: "10-Q4-2024-As-Filed.pdf",
        company: "Apple Inc.",
        fiscal_year: 2024,
        page: 32,
        section: "Consolidated Statements of Operations",
        source_type: "table",
        confidence: "EXTRACTED",
        unit_scale: "millions",
        quote: "Total net sales 391,035",
        bbox: [40, 120, 560, 140],
      },
    },
  ],
  documents_summary: [
    {
      doc_id: "doc_aapl_2024",
      display_name: "Apple inc.",
      fiscal_year: 2024,
      has_financial_data: true,
      metrics_found: 4,
    },
  ],
};

describe("QuickOverview — centered blurred year snapshot modal", () => {
  it("opens a centered modal dialog with audited figures, YoY deltas, period switching, PDF proof, and Continue in Audit Chat", async () => {
    const user = userEvent.setup();
    const onInspectCitation = vi.fn();
    const onAskWorkspace = vi.fn();

    render(
      <QuickOverview
        backendOnline
        workspace={WORKSPACE}
        allWorkspaces={[WORKSPACE]}
        documents={[DOC]}
        docOverrides={{}}
        auditLogs={[]}
        overview={OVERVIEW}
        onInspectCitation={onInspectCitation}
        onOpenUpload={vi.fn()}
        onAskWorkspace={onAskWorkspace}
        onOpenFiling={vi.fn()}
        onRenameFiling={vi.fn()}
        onDeleteFiling={vi.fn()}
        onOpenAuditRun={vi.fn()}
      />,
    );

    const year2024Btn = screen.getByRole("button", { name: /Inspect FY2024/i });
    await user.click(year2024Btn);

    // Must render inside an accessible centered modal dialog
    const dialog = screen.getByRole("dialog");
    expect(dialog).toBeInTheDocument();
    expect(screen.getByText(/FY2024 Audited Breakdown/i)).toBeInTheDocument();
    expect(screen.getAllByText("$391,035M").length).toBeGreaterThanOrEqual(1);
    expect(screen.getByText("$93,736M")).toBeInTheDocument();
    expect(screen.getByText("46.2%")).toBeInTheDocument();
    expect(screen.getByText(/\+2\.0% vs FY2023/i)).toBeInTheDocument();

    // Switch to previous year (FY2023) right inside the modal
    await user.click(screen.getByRole("button", { name: /Previous fiscal year/i }));
    expect(screen.getByText(/FY2023 Audited Breakdown/i)).toBeInTheDocument();
    expect(screen.getByText("$96,995M")).toBeInTheDocument();

    // Switch back to FY2024 and inspect PDF proof
    await user.click(screen.getByRole("button", { name: /Next fiscal year/i }));
    await user.click(screen.getByRole("button", { name: /Inspect PDF proof/i }));
    expect(onInspectCitation).toHaveBeenCalledWith(
      OVERVIEW.chart_series[2].citation,
      "chart-2024",
    );

    // Re-open FY2024 modal and transfer straight into Audit Chat with period context + scoped doc
    await user.click(screen.getByRole("button", { name: /Inspect FY2024/i }));
    await user.click(screen.getByRole("button", { name: /Continue in Audit Chat/i }));
    expect(onAskWorkspace).toHaveBeenCalledWith(
      expect.stringContaining("FY2024"),
      ["doc_aapl_2024"],
    );
  });

  it("formats negative millions as -$500M and displays flat 0.0% KPI delta in muted zinc instead of Single period", async () => {
    const user = userEvent.setup();
    const negOverview: WorkspaceOverviewResponse = {
      ...OVERVIEW,
      kpis: [
        {
          ...OVERVIEW.kpis[0],
          id: "kpi_flat",
          label: "Operating Cash Flow",
          value: "-$500M",
          delta: "0.00%",
          delta_direction: "flat",
          trend_note: "Unchanged YoY",
        },
      ],
      chart_series: [
        {
          ...OVERVIEW.chart_series[1],
          period: "2023",
          revenue: -500,
          net_income: -500,
          gross_margin_pct: 44.1,
        },
        {
          ...OVERVIEW.chart_series[2],
          period: "2024",
          revenue: -500,
          net_income: -500,
          gross_margin_pct: 44.1,
        },
      ],
    };

    render(
      <QuickOverview
        backendOnline
        workspace={WORKSPACE}
        allWorkspaces={[WORKSPACE]}
        documents={[DOC]}
        docOverrides={{}}
        auditLogs={[]}
        overview={negOverview}
        onInspectCitation={vi.fn()}
        onOpenUpload={vi.fn()}
        onAskWorkspace={vi.fn()}
        onOpenFiling={vi.fn()}
        onRenameFiling={vi.fn()}
        onDeleteFiling={vi.fn()}
        onOpenAuditRun={vi.fn()}
      />,
    );

    const flatBadge = screen.getByText("0.00%");
    expect(flatBadge).toBeInTheDocument();
    expect(flatBadge.className).not.toMatch(/emerald/);
    expect(screen.queryByText("Single period")).not.toBeInTheDocument();

    await user.click(screen.getByRole("button", { name: /Inspect FY2024/i }));
    expect(screen.getAllByText("-$500M").length).toBeGreaterThanOrEqual(2);
    expect(screen.queryByText("$-500M")).not.toBeInTheDocument();
    expect(screen.getAllByText("0.0% vs FY2023").length).toBeGreaterThanOrEqual(1);
    const flatModalDelta = screen.getAllByText("0.0% vs FY2023")[0];
    expect(flatModalDelta.className).toMatch(/text-muted-foreground/);
    expect(flatModalDelta.className).not.toMatch(/emerald|rose/);
  });

  it("scopes 'Ask about this PDF' row action to [doc.doc_id]", async () => {
    const user = userEvent.setup();
    const onAskWorkspace = vi.fn();

    render(
      <QuickOverview
        backendOnline
        workspace={WORKSPACE}
        allWorkspaces={[WORKSPACE]}
        documents={[DOC]}
        docOverrides={{}}
        auditLogs={[]}
        overview={OVERVIEW}
        onInspectCitation={vi.fn()}
        onOpenUpload={vi.fn()}
        onAskWorkspace={onAskWorkspace}
        onOpenFiling={vi.fn()}
        onRenameFiling={vi.fn()}
        onDeleteFiling={vi.fn()}
        onOpenAuditRun={vi.fn()}
      />,
    );

    await user.click(screen.getByRole("button", { name: /Actions for Apple inc\./i }));
    await user.click(screen.getByRole("menuitem", { name: /Ask about this PDF/i }));

    expect(onAskWorkspace).toHaveBeenCalledWith(
      "Summarize key verified facts in Apple inc.",
      ["doc_aapl_2024"],
    );
  });

  it("handles null chart metrics honestly without crashing or showing fake $0M", async () => {
    const user = userEvent.setup();
    const onAskWorkspace = vi.fn();

    const partialOverview: WorkspaceOverviewResponse = {
      ...OVERVIEW,
      chart_series: [
        {
          ...OVERVIEW.chart_series[1],
          period: "2023",
          revenue: 383285,
          net_income: null,
          gross_margin_pct: null,
        },
        {
          ...OVERVIEW.chart_series[2],
          period: "2024",
          revenue: 391035,
          net_income: null,
          gross_margin_pct: null,
        },
      ],
    };

    render(
      <QuickOverview
        backendOnline
        workspace={WORKSPACE}
        allWorkspaces={[WORKSPACE]}
        documents={[DOC]}
        docOverrides={{}}
        auditLogs={[]}
        overview={partialOverview}
        onInspectCitation={vi.fn()}
        onOpenUpload={vi.fn()}
        onAskWorkspace={onAskWorkspace}
        onOpenFiling={vi.fn()}
        onRenameFiling={vi.fn()}
        onDeleteFiling={vi.fn()}
        onOpenAuditRun={vi.fn()}
      />,
    );

    await user.click(screen.getByRole("button", { name: /Inspect FY2024/i }));
    expect(screen.getByRole("dialog")).toBeInTheDocument();
    expect(screen.getAllByText("—").length).toBeGreaterThanOrEqual(2);
    expect(screen.queryByText("$0M")).not.toBeInTheDocument();

    await user.click(screen.getByRole("button", { name: /Continue in Audit Chat/i }));
    expect(onAskWorkspace).toHaveBeenCalledWith(
      expect.not.stringContaining("$0M"),
      ["doc_aapl_2024"],
    );
  });
});

describe("QuickOverview — adaptive charts & non-financial visuals", () => {
  it("hides blank Gross Margin % tab when gross_margin_pct is null and switches cleanly to Op & Net Margin %", async () => {
    const user = userEvent.setup();
    const opMarginOverview: WorkspaceOverviewResponse = {
      ...OVERVIEW,
      chart_series: [
        {
          ...OVERVIEW.chart_series[0],
          period: "2023",
          revenue: 383285,
          net_income: 96995,
          operating_income: 114301,
          gross_margin_pct: null,
          operating_margin_pct: 29.8,
          net_margin_pct: 25.3,
        },
        {
          ...OVERVIEW.chart_series[1],
          period: "2024",
          revenue: 391035,
          net_income: 93736,
          operating_income: 123216,
          gross_margin_pct: null,
          operating_margin_pct: 31.5,
          net_margin_pct: 24.0,
        },
      ],
    };

    render(
      <QuickOverview
        backendOnline
        workspace={WORKSPACE}
        allWorkspaces={[WORKSPACE]}
        documents={[DOC]}
        docOverrides={{}}
        auditLogs={[]}
        overview={opMarginOverview}
        onInspectCitation={vi.fn()}
        onOpenUpload={vi.fn()}
        onAskWorkspace={vi.fn()}
        onOpenFiling={vi.fn()}
        onRenameFiling={vi.fn()}
        onDeleteFiling={vi.fn()}
        onOpenAuditRun={vi.fn()}
      />,
    );

    expect(
      screen.queryByRole("button", { name: /Gross Margin %/i }),
    ).not.toBeInTheDocument();

    const opNetButton = screen.getByRole("button", {
      name: /Op & Net Margin %/i,
    });
    expect(opNetButton).toBeInTheDocument();
    await user.click(opNetButton);
    expect(opNetButton).toHaveAttribute("aria-pressed", "true");
    expect(
      screen.getByText(/Audited Operating & Net Margin Trend/i),
    ).toBeInTheDocument();

    // Year Snapshot modal falls back cleanly to Operating Margin when Gross Margin is absent
    await user.click(screen.getByRole("button", { name: /Inspect FY2024/i }));
    expect(screen.getByText("Operating Margin")).toBeInTheDocument();
    expect(screen.getByText("31.5%")).toBeInTheDocument();
    expect(screen.getByText(/\+1\.7 pp vs FY2023/i)).toBeInTheDocument();
  });

  it("renders Extracted Key Table Visual, Document Section Depth, and 4-Lane Coverage in general mode and fires callbacks", async () => {
    const user = userEvent.setup();
    const onInspectCitation = vi.fn();
    const onAskWorkspace = vi.fn();

    const tableCitation = {
      citation_id: "ti_mfic_82",
      doc_id: "mfic_form_10k_dec2025",
      filename: "mfic-form-10k-dec2025.pdf",
      company: "MidCap Financial",
      fiscal_year: 2025,
      page: 82,
      section: "Item 7 — MD&A",
      source_type: "table" as const,
      confidence: "EXTRACTED" as const,
      unit_scale: "percent",
      quote: "First lien debt | 95.0% | 92.0%",
      bbox: [48, 160, 560, 290] as [number, number, number, number],
    };

    const sectionCitation = {
      citation_id: "toc_item8",
      doc_id: "mfic_form_10k_dec2025",
      filename: "mfic-form-10k-dec2025.pdf",
      company: "MidCap Financial",
      fiscal_year: 2025,
      page: 95,
      section: "Item 8. Financial Statements",
      source_type: "text" as const,
      confidence: "EXTRACTED" as const,
      unit_scale: null,
      quote: "Item 8. Consolidated Financial Statements",
      bbox: [48, 72, 560, 96] as [number, number, number, number],
    };

    const generalOverview: WorkspaceOverviewResponse = {
      workspace_id: "default",
      selected_doc_id: null,
      total_documents: 1,
      financial_document_count: 0,
      general_document_count: 1,
      mode: "general",
      documents_summary: [
        {
          doc_id: "mfic_form_10k_dec2025",
          display_name: "mfic-form-10k-dec2025.pdf",
          fiscal_year: 2025,
          has_financial_data: false,
          metrics_found: 0,
        },
      ],
      kpis: [],
      chart_series: [],
      table_insights: {
        title: "Portfolio Composition & Weighted Average Yields",
        doc_id: "mfic_form_10k_dec2025",
        filename: "mfic-form-10k-dec2025.pdf",
        page: 82,
        section: "Item 7 — MD&A",
        unit_label: "%",
        series_labels: ["2025", "2024"],
        rows: [
          { label: "First lien debt", values: [95.0, 92.0] },
          { label: "Total debt yield", values: [9.7, 10.8] },
        ],
        citation: tableCitation,
      },
      document_profile: {
        total_pages: 254,
        total_chunks: 1475,
        total_tables: 522,
        lane_counts: {
          text: 950,
          table: 522,
          ocr: 1,
          chart_vlm: 2,
        },
        sections: [
          {
            id: "toc_item8",
            doc_id: "mfic_form_10k_dec2025",
            title: "Item 8. Financial Statements",
            start_page: 95,
            end_page: 246,
            page_span: 152,
            chunk_count: 924,
            table_count: 368,
            citation: sectionCitation,
          },
        ],
      },
    };

    const generalDoc: DocumentRecord = {
      doc_id: "mfic_form_10k_dec2025",
      filename: "mfic-form-10k-dec2025.pdf",
      display_name: "mfic-form-10k-dec2025.pdf",
      workspace_id: "default",
      company: "MidCap Financial",
      fiscal_year: 2025,
      doc_type: "other",
      page_count: 254,
      ingested_at: "2026-12-30T08:00:00Z",
    };

    render(
      <QuickOverview
        backendOnline
        workspace={WORKSPACE}
        allWorkspaces={[WORKSPACE]}
        documents={[generalDoc]}
        docOverrides={{}}
        auditLogs={[]}
        overview={generalOverview}
        onInspectCitation={onInspectCitation}
        onOpenUpload={vi.fn()}
        onAskWorkspace={onAskWorkspace}
        onOpenFiling={vi.fn()}
        onRenameFiling={vi.fn()}
        onDeleteFiling={vi.fn()}
        onOpenAuditRun={vi.fn()}
      />,
    );

    // Extracted Key Table Visual
    expect(
      screen.getByText("Portfolio Composition & Weighted Average Yields"),
    ).toBeInTheDocument();
    expect(
      screen.getByText(/mfic-form-10k-dec2025\.pdf · p\. 82/i),
    ).toBeInTheDocument();

    // Document Section Depth
    expect(screen.getByText("Document Section Depth")).toBeInTheDocument();
    expect(screen.getByText("p. 95–246")).toBeInTheDocument();
    expect(screen.getByText("152 pages · 368 tables")).toBeInTheDocument();

    // 4-Lane Extraction Coverage & Chart Honesty note
    expect(screen.getByText("4-Lane Extraction Coverage")).toBeInTheDocument();
    expect(screen.getByText("950")).toBeInTheDocument();
    expect(screen.getAllByText("522").length).toBeGreaterThanOrEqual(2);
    expect(screen.getByText("INFERRED")).toBeInTheDocument();
    expect(screen.getByText("1,475")).toBeInTheDocument();

    // Inspect PDF proof button on Key Table card
    await user.click(screen.getByRole("button", { name: /Inspect PDF proof/i }));
    expect(onInspectCitation).toHaveBeenCalledWith(
      tableCitation,
      "table-insight-mfic_form_10k_dec2025",
    );

    // Ask AI button on Key Table card
    await user.click(screen.getByRole("button", { name: /Ask AI/i }));
    expect(onAskWorkspace).toHaveBeenCalledWith(
      'Explain the key numbers and takeaways from the table "Portfolio Composition & Weighted Average Yields" on page 82.',
      ["mfic_form_10k_dec2025"],
    );

    // Clicking a Document Section bar jumps to PDF proof
    await user.click(
      screen.getByRole("button", { name: /Item 8\. Financial Statements/i }),
    );
    expect(onInspectCitation).toHaveBeenCalledWith(
      sectionCitation,
      "profile-sec-toc_item8",
    );
  });
});
