import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";
import { AuditMessage } from "./audit-message";
import {
  DEMO_ABSTAINED_RESPONSE,
  DEMO_CHART_INFERRED_RESPONSE,
  DEMO_VERIFIED_RESPONSE,
} from "@/lib/fixtures";
import type { QueryResponse } from "@/lib/api-types";

describe("AuditMessage — AuditProof Domain Non-Negotiables", () => {
  it("renders verified answer with inline clickable citation chip and exact Python math trace", async () => {
    const user = userEvent.setup();
    const onSelectCitation = vi.fn();
    const onExportAuditLog = vi.fn();

    render(
      <AuditMessage
        response={DEMO_VERIFIED_RESPONSE}
        origin="demo"
        selectedCitationKey={null}
        onSelectCitation={onSelectCitation}
        onExportAuditLog={onExportAuditLog}
      />,
    );

    expect(screen.getByText(/−2\.80% year over year/i)).toBeInTheDocument();
    expect(screen.getByText(/Sample fixture/i)).toBeInTheDocument();

    const citationBtn = screen.getByRole("button", { name: /2023 10-K · p\. 31/i });
    await user.click(citationBtn);
    expect(onSelectCitation).toHaveBeenCalledWith(
      "run_20261225_001",
      DEMO_VERIFIED_RESPONSE.citations[0],
      "demo",
    );

    // Exact backend expression rendered directly without operand guessing
    expect(
      screen.getByText(/\(rev_2023 - rev_2022\) \/ rev_2022 \* 100 = -2\.8005 %/),
    ).toBeInTheDocument();

    // Expand audit details
    await user.click(screen.getByRole("button", { name: /Audit details/i }));

    expect(screen.getByText(/citation_existence/i)).toBeInTheDocument();
    expect(screen.getByText(/numeric_grounding/i)).toBeInTheDocument();
    expect(screen.getByText(/claim_support/i)).toBeInTheDocument();

    await user.click(screen.getByRole("button", { name: /Export JSON/i }));
    expect(onExportAuditLog).toHaveBeenCalledWith("run_20261225_001", "json", "demo");
  });

  it("preserves exact inline positions for multiple citations and keys selection by run_id + citation_id", async () => {
    const user = userEvent.setup();
    const onSelectCitation = vi.fn();

    const multiCitResponse: QueryResponse = {
      ...DEMO_VERIFIED_RESPONSE,
      run_id: "run_multi_001",
      answer: "Products revenue was $298,085M [cit_1] and Services was $85,200M [cit_2].",
      citations: [
        DEMO_VERIFIED_RESPONSE.citations[0],
        {
          ...DEMO_VERIFIED_RESPONSE.citations[0],
          citation_id: "cit_2",
          page: 44,
          quote: "Services | $ 85,200",
        },
      ],
    };

    render(
      <AuditMessage
        response={multiCitResponse}
        origin="live"
        selectedCitationKey="run_other_999:cit_1"
        onSelectCitation={onSelectCitation}
        onExportAuditLog={vi.fn()}
      />,
    );

    const cit1 = screen.getByRole("button", { name: /2023 10-K · p\. 31/i });
    const cit2 = screen.getByRole("button", { name: /2023 10-K · p\. 44/i });

    // Selection from another run must not highlight cit_1 in this run
    expect(cit1).toHaveAttribute("aria-pressed", "false");
    expect(cit2).toHaveAttribute("aria-pressed", "false");

    await user.click(cit2);
    expect(onSelectCitation).toHaveBeenCalledWith(
      "run_multi_001",
      multiCitResponse.citations[1],
      "live",
    );
  });

  it("never falsely attests AST verified when a math step has sandbox_verified: false", async () => {
    const user = userEvent.setup();
    const unverifiedMath: QueryResponse = {
      ...DEMO_VERIFIED_RESPONSE,
      run_id: "run_unverified_math",
      math_trace: [
        {
          step_id: "math_1",
          description: "Ratio check",
          expression: "(rev_2023 - rev_2022) / rev_2022 * 100",
          inputs: { rev_2022: 394328, rev_2023: 383285 },
          result: -2.8005,
          unit: "%",
          sandbox_verified: false,
        },
      ],
    };

    render(
      <AuditMessage
        response={unverifiedMath}
        origin="live"
        selectedCitationKey={null}
        onSelectCitation={vi.fn()}
        onExportAuditLog={vi.fn()}
      />,
    );

    await user.click(screen.getByRole("button", { name: /Audit details/i }));
    expect(screen.queryByText(/AST verified/i)).not.toBeInTheDocument();
    expect(screen.getByText(/Unverified math step/i)).toBeInTheDocument();
    expect(screen.getByText(/sandbox_verified: false/i)).toBeInTheDocument();
  });

  it("renders Hard Abstention cleanly with abstention_reason and what was checked", () => {
    render(
      <AuditMessage
        response={DEMO_ABSTAINED_RESPONSE}
        origin="demo"
        selectedCitationKey={null}
        onSelectCitation={vi.fn()}
        onExportAuditLog={vi.fn()}
      />,
    );

    expect(screen.getByText(/^Abstained$/i)).toBeInTheDocument();
    expect(
      screen.getByText(/No audited table or text in the indexed FY2023 filings reports Q4 regional breakdown for Jordan/i),
    ).toBeInTheDocument();
    expect(screen.getByText(/Note 11 Segment Information/i)).toBeInTheDocument();
  });

  it("enforces Chart Honesty for chart_vlm citations by flagging INFERRED status", () => {
    render(
      <AuditMessage
        response={DEMO_CHART_INFERRED_RESPONSE}
        origin="demo"
        selectedCitationKey={null}
        onSelectCitation={vi.fn()}
        onExportAuditLog={vi.fn()}
      />,
    );

    expect(screen.getByText(/Chart · Inferred/i)).toBeInTheDocument();
    expect(screen.getByText(/without corroboration from an audited table/i)).toBeInTheDocument();
  });

  it("deduplicates unplaced citations sharing the same doc_id and page while keeping separate pages distinct", async () => {
    const user = userEvent.setup();
    const onSelectCitation = vi.fn();
    const baseCitation = DEMO_VERIFIED_RESPONSE.citations[0];

    const page33Citations = Array.from({ length: 8 }, (_, idx) => ({
      ...baseCitation,
      citation_id: `cit_p33_${idx + 1}`,
      doc_id: "aapl_2024",
      filename: "10-Q4-2024-As-Filed.pdf",
      fiscal_year: 2024,
      page: 33,
      quote: idx < 2 ? `Shared excerpt ${idx + 1}` : `Shared excerpt 2`,
    }));

    const page45Citation = {
      ...baseCitation,
      citation_id: "cit_p45_1",
      doc_id: "aapl_2024",
      filename: "10-Q4-2024-As-Filed.pdf",
      fiscal_year: 2024,
      page: 45,
      quote: "Separate page excerpt",
    };

    const groupedResponse: QueryResponse = {
      ...DEMO_VERIFIED_RESPONSE,
      run_id: "run_dedup_001",
      answer: "Total net sales were $391,035 million.",
      citations: [...page33Citations, page45Citation],
    };

    render(
      <AuditMessage
        response={groupedResponse}
        origin="live"
        selectedCitationKey="run_dedup_001:cit_p33_5"
        onSelectCitation={onSelectCitation}
        onExportAuditLog={vi.fn()}
      />,
    );

    const p33Buttons = screen.getAllByRole("button", { name: /2024 10-K · p\. 33/i });
    const p45Buttons = screen.getAllByRole("button", { name: /2024 10-K · p\. 45/i });

    expect(p33Buttons).toHaveLength(1);
    expect(p45Buttons).toHaveLength(1);

    // Count pill reflects all 8 citations grouped into one chip
    expect(p33Buttons[0]).toHaveTextContent("×8");
    // Combined unique quotes in tooltip title
    expect(p33Buttons[0]).toHaveAttribute(
      "title",
      expect.stringContaining("Shared excerpt 1"),
    );
    expect(p33Buttons[0]).toHaveAttribute(
      "title",
      expect.stringContaining("Shared excerpt 2"),
    );
    // Active highlight stays on when any citation in the group matches selectedCitationKey
    expect(p33Buttons[0]).toHaveAttribute("aria-pressed", "true");
    expect(p45Buttons[0]).toHaveAttribute("aria-pressed", "false");

    // Clicking the grouped chip selects the first citation in that group
    await user.click(p33Buttons[0]);
    expect(onSelectCitation).toHaveBeenCalledWith(
      "run_dedup_001",
      page33Citations[0],
      "live",
    );
  });

  it("renders fenced text diagram blocks in a monospace pre block alongside inline citation chips", () => {
    const diagramResponse: QueryResponse = {
      ...DEMO_VERIFIED_RESPONSE,
      run_id: "run_diagram_001",
      answer:
        "Apple Inc. Form 10-K for FY2024 covers four parts [cit_1].\n\n```text\nForm 10-K\n├── Part I: Business & Risk Factors\n└── Part II: MD&A & Financial Statements\n```",
    };

    const { container } = render(
      <AuditMessage
        response={diagramResponse}
        origin="live"
        selectedCitationKey={null}
        onSelectCitation={vi.fn()}
        onExportAuditLog={vi.fn()}
      />,
    );

    const pre = container.querySelector("pre");
    expect(pre).not.toBeNull();
    expect(pre?.textContent).toContain("Part I: Business & Risk Factors");
    expect(screen.getByRole("button", { name: /2023 10-K · p\. 31/i })).toBeInTheDocument();
  });

  it("renders fenced mermaid diagram blocks inside the MermaidDiagram viewer with Diagram/Code toggle", async () => {
    const user = userEvent.setup();
    const mermaidResponse: QueryResponse = {
      ...DEMO_VERIFIED_RESPONSE,
      run_id: "run_mermaid_001",
      answer:
        "Tesla FY2025 Form 10-K structure [cit_1].\n\n```mermaid\nflowchart TD\n  A[\"Form 10-K\"] --> B[\"Part I: Business\"]\n  A --> C[\"Part II: Financial Statements\"]\n```",
    };

    render(
      <AuditMessage
        response={mermaidResponse}
        origin="live"
        selectedCitationKey={null}
        onSelectCitation={vi.fn()}
        onExportAuditLog={vi.fn()}
      />,
    );

    expect(screen.getByLabelText(/Mermaid visual diagram/i)).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /^Diagram$/i })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /^Code$/i })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /Copy diagram source/i })).toBeInTheDocument();

    // Toggling Code reveals the exact Mermaid flowchart syntax
    await user.click(screen.getByRole("button", { name: /^Code$/i }));
    expect(screen.getByText(/flowchart TD/i)).toBeInTheDocument();
    expect(
      screen.getByText(/Visual structure derived from cited filing sections/i),
    ).toBeInTheDocument();
  });

  it("renders Markdown bold, bullet lists, and GFM tables alongside clickable inline citation chips", async () => {
    const user = userEvent.setup();
    const onSelectCitation = vi.fn();

    const mdResponse: QueryResponse = {
      ...DEMO_VERIFIED_RESPONSE,
      run_id: "run_md_001",
      answer: [
        "### Revenue Summary",
        "",
        "Apple reported **strong Services growth** across FY2023 [cit_1].",
        "",
        "- Products: $298,085M [cit_1]",
        "- Services: $85,200M",
        "",
        "| Segment | FY2023 |",
        "| --- | --- |",
        "| Total net sales | $383,285M [cit_1] |",
      ].join("\n"),
    };

    const { container } = render(
      <AuditMessage
        response={mdResponse}
        origin="live"
        selectedCitationKey={null}
        onSelectCitation={onSelectCitation}
        onExportAuditLog={vi.fn()}
      />,
    );

    expect(screen.getByRole("heading", { level: 3, name: /Revenue Summary/i })).toBeInTheDocument();

    const strongEl = container.querySelector("strong");
    expect(strongEl?.textContent).toContain("strong Services growth");

    const listItems = screen.getAllByRole("listitem");
    expect(listItems).toHaveLength(2);
    expect(listItems[0].textContent).toContain("Products:");

    const table = screen.getByRole("table");
    expect(table).toBeInTheDocument();
    expect(screen.getByRole("columnheader", { name: /Segment/i })).toBeInTheDocument();
    expect(screen.getByRole("columnheader", { name: /FY2023/i })).toBeInTheDocument();
    expect(screen.getByRole("cell", { name: /Total net sales/i })).toBeInTheDocument();

    // Repeated inline [cit_1] chips across paragraph, list, and table are all clickable
    const citButtons = screen.getAllByRole("button", { name: /2023 10-K · p\. 31/i });
    expect(citButtons).toHaveLength(3);
    await user.click(citButtons[2]);
    expect(onSelectCitation).toHaveBeenCalledWith(
      "run_md_001",
      DEMO_VERIFIED_RESPONSE.citations[0],
      "live",
    );
  });

  it("keeps citations that appear only inside fenced code or Mermaid blocks in the clickable citation bar", () => {
    const fencedCitResponse: QueryResponse = {
      ...DEMO_VERIFIED_RESPONSE,
      run_id: "run_fenced_cit_001",
      answer: [
        "Filing hierarchy overview:",
        "",
        "```mermaid",
        "flowchart TD",
        "  A[\"Item 8 [cit_1]\"] --> B[\"Revenue\"]",
        "```",
      ].join("\n"),
    };

    render(
      <AuditMessage
        response={fencedCitResponse}
        origin="live"
        selectedCitationKey={null}
        onSelectCitation={vi.fn()}
        onExportAuditLog={vi.fn()}
      />,
    );

    // cit_1 is only inside the fenced mermaid block, so it must still render as an unplaced clickable chip
    expect(
      screen.getByRole("button", { name: /2023 10-K · p\. 31/i }),
    ).toBeInTheDocument();
  });

  it("deduplicates identical abstention_reason and failed check detail and renders Retry across all PDFs when scoped", async () => {
    const user = userEvent.setup();
    const onRetryAllPdfs = vi.fn();
    const dupReason = "No matching disclosure found in the selected filing.";

    const abstainedDup: QueryResponse = {
      ...DEMO_ABSTAINED_RESPONSE,
      run_id: "run_abs_dup",
      abstention_reason: dupReason,
      verification: {
        passed: false,
        checks: [
          {
            stage: "deterministic",
            check_name: "evidence_coverage",
            passed: false,
            detail: dupReason,
          },
          {
            stage: "entailment",
            check_name: "claim_support",
            passed: false,
            detail: "Checked footnotes 1 through 14 with zero exact matches.",
          },
        ],
      },
    };

    render(
      <AuditMessage
        response={abstainedDup}
        origin="live"
        selectedCitationKey={null}
        onSelectCitation={vi.fn()}
        onExportAuditLog={vi.fn()}
        isScoped
        onRetryAllPdfs={onRetryAllPdfs}
      />,
    );

    // Duplicate message appears only once inside the abstained card
    expect(screen.getAllByText(dupReason)).toHaveLength(1);
    // Distinct failed check detail still appears
    expect(
      screen.getByText(/Checked footnotes 1 through 14 with zero exact matches/i),
    ).toBeInTheDocument();

    const retryBtn = screen.getByRole("button", { name: /Retry across all PDFs/i });
    await user.click(retryBtn);
    expect(onRetryAllPdfs).toHaveBeenCalledTimes(1);
  });

  it("renders MathStep.description, hides empty inputs, formats long floats and latency, and shows check details inline", async () => {
    const user = userEvent.setup();

    const mathResponse: QueryResponse = {
      ...DEMO_VERIFIED_RESPONSE,
      run_id: "run_math_ui",
      math_trace: [
        {
          step_id: "math_1",
          description: "Year-over-year percentage change in net sales",
          expression: "(rev_2023 - rev_2022) / rev_2022 * 100",
          inputs: {},
          result: -2.80054719,
          unit: "%",
          sandbox_verified: true,
        },
        {
          step_id: "math_2",
          description: "Dollar delta",
          expression: "rev_2023 - rev_2022",
          inputs: { rev_2023: 383285, rev_2022: 394328 },
          result: -11043,
          unit: "USD millions",
          sandbox_verified: true,
        },
      ],
      metrics: {
        ...DEMO_VERIFIED_RESPONSE.metrics,
        latency_ms: 12400,
      },
    };

    render(
      <AuditMessage
        response={mathResponse}
        origin="live"
        selectedCitationKey={null}
        onSelectCitation={vi.fn()}
        onExportAuditLog={vi.fn()}
      />,
    );

    // Collapsed proof bar shows rounded float + "+1 more" badge
    expect(
      screen.getByText(/\(rev_2023 - rev_2022\) \/ rev_2022 \* 100 = -2\.8005 %/),
    ).toBeInTheDocument();
    expect(screen.getByText("+1 more")).toBeInTheDocument();

    await user.click(screen.getByRole("button", { name: /Audit details/i }));

    // Description rendered above expression
    expect(
      screen.getByText("Year-over-year percentage change in net sales"),
    ).toBeInTheDocument();
    // Copy formula button present
    expect(
      screen.getByRole("button", { name: /Copy formula for math_1/i }),
    ).toBeInTheDocument();
    // Non-empty inputs for math_2 still visible
    expect(screen.getByText(/rev_2023=383,285/i)).toBeInTheDocument();
    // Check detail shown inline (not only hidden in hover title)
    expect(
      screen.getByText(/1\/1 citations matched stored pages and quotes/i),
    ).toBeInTheDocument();
    // Formatted latency >= 1000ms
    expect(screen.getByText(/12\.4 s/)).toBeInTheDocument();
  });

  it("labels non-10-K files concisely, caps tooltip quotes to 3 + remainder, and distinguishes non-chart inferred citations", () => {
    const baseCit = DEMO_VERIFIED_RESPONSE.citations[0];
    const manyQuotes = Array.from({ length: 5 }, (_, idx) => ({
      ...baseCit,
      citation_id: `cit_q_${idx + 1}`,
      doc_id: "annual_rep",
      filename: "Annual_Report_2024.pdf",
      fiscal_year: 2024,
      page: 12,
      source_type: "text" as const,
      confidence: "INFERRED" as const,
      quote: `Unique quote ${idx + 1}`,
    }));

    const nonChartResponse: QueryResponse = {
      ...DEMO_VERIFIED_RESPONSE,
      run_id: "run_non_chart",
      answer: "Derived from annual report commentary.",
      citations: manyQuotes,
    };

    render(
      <AuditMessage
        response={nonChartResponse}
        origin="live"
        selectedCitationKey={null}
        onSelectCitation={vi.fn()}
        onExportAuditLog={vi.fn()}
      />,
    );

    const chip = screen.getByRole("button", { name: /Annual_Report_2024 · p\. 12/i });
    expect(chip).toHaveAttribute("title", expect.stringContaining("Unique quote 1"));
    expect(chip).toHaveAttribute("title", expect.stringContaining("Unique quote 3"));
    expect(chip).toHaveAttribute("title", expect.stringContaining("+2 more"));
    expect(chip).not.toHaveAttribute("title", expect.stringContaining("Unique quote 4"));

    expect(
      screen.getByText(/Contains inferred\/ambiguous extraction — verify against primary table/i),
    ).toBeInTheDocument();
    expect(screen.queryByText(/Chart · Inferred/i)).not.toBeInTheDocument();
  });

  it("shows Interpreted query inside Audit details only when metrics.effective_question is non-empty", async () => {
    const user = userEvent.setup();
    const rewrittenResponse: QueryResponse = {
      ...DEMO_VERIFIED_RESPONSE,
      run_id: "run_rewritten_001",
      metrics: {
        ...DEMO_VERIFIED_RESPONSE.metrics,
        query_route: "EXPLORATORY",
        effective_question: "What was Apple's FY2023 total net sales growth compared to FY2022?",
        debug_trace: {
          original_question: "How did it compare to last year?",
          effective_question: "What was Apple's FY2023 total net sales growth compared to FY2022?",
          rewritten: true,
          retrieved_chunk_ids: ["aapl_2023_10k_p31_t1"],
          repair_attempts: 0,
        },
      },
    };

    const { unmount } = render(
      <AuditMessage
        response={rewrittenResponse}
        origin="live"
        selectedCitationKey={null}
        onSelectCitation={vi.fn()}
        onExportAuditLog={vi.fn()}
      />,
    );

    // Collapsed by default
    expect(screen.queryByText(/Interpreted query/i)).not.toBeInTheDocument();

    await user.click(screen.getByRole("button", { name: /Audit details/i }));
    expect(screen.getByText("Interpreted query")).toBeInTheDocument();
    expect(
      screen.getByText("What was Apple's FY2023 total net sales growth compared to FY2022?"),
    ).toBeInTheDocument();

    unmount();

    // Omitted effective_question renders nothing extra
    render(
      <AuditMessage
        response={DEMO_VERIFIED_RESPONSE}
        origin="live"
        selectedCitationKey={null}
        onSelectCitation={vi.fn()}
        onExportAuditLog={vi.fn()}
      />,
    );
    await user.click(screen.getByRole("button", { name: /Audit details/i }));
    expect(screen.queryByText(/Interpreted query/i)).not.toBeInTheDocument();

    // Null effective_question renders nothing extra
    const nullEffectiveResponse: QueryResponse = {
      ...DEMO_VERIFIED_RESPONSE,
      run_id: "run_null_effective_001",
      metrics: {
        ...DEMO_VERIFIED_RESPONSE.metrics,
        effective_question: null,
      },
    };
    render(
      <AuditMessage
        response={nullEffectiveResponse}
        origin="live"
        selectedCitationKey={null}
        onSelectCitation={vi.fn()}
        onExportAuditLog={vi.fn()}
      />,
    );
    const detailsButtons = screen.getAllByRole("button", { name: /Audit details/i });
    await user.click(detailsButtons[detailsButtons.length - 1]);
    expect(screen.queryByText(/Interpreted query/i)).not.toBeInTheDocument();
  });

  it("renders mixed Arabic/English answers RTL while isolating inline citations, financial figures, and code blocks LTR", () => {
    const arabicResponse: QueryResponse = {
      ...DEMO_VERIFIED_RESPONSE,
      run_id: "run_arabic_bidi_001",
      answer: [
        "### ملخص الإيرادات",
        "",
        "الـ PDF يتحدث عن تقرير شركة Alphabet Inc. للسنة المالية 2024، وبلغت الإيرادات $350,018 million بنسبة نمو -2.80% [cit_1] [cit_99].",
        "",
        "- البند الأول: إيرادات المنتجات [cit_1]",
        "- English follow-up note with no Arabic characters.",
        "",
        "> اقتباس مهم من التقرير المالي للسنة 2024",
        "",
        "| البند | القيمة |",
        "| --- | --- |",
        "| صافي المبيعات | $350,018 million |",
        "",
        "```text",
        "Form 10-K -> Item 8 -> Revenue",
        "```",
      ].join("\n"),
    };

    const { container } = render(
      <AuditMessage
        response={arabicResponse}
        origin="live"
        selectedCitationKey={null}
        onSelectCitation={vi.fn()}
        onExportAuditLog={vi.fn()}
      />,
    );

    const heading = screen.getByRole("heading", { level: 3, name: /ملخص الإيرادات/i });
    expect(heading).toHaveAttribute("dir", "rtl");
    expect(heading.className).toContain("text-right");

    const arabicParagraph = screen.getByText(/الـ PDF يتحدث عن تقرير شركة Alphabet Inc\./);
    expect(arabicParagraph).toHaveAttribute("dir", "rtl");
    expect(arabicParagraph.className).toContain("text-right");

    // Inline list items each align naturally by script
    const listItems = screen.getAllByRole("listitem");
    expect(listItems[0]).toHaveAttribute("dir", "rtl");
    expect(listItems[0].className).toContain("text-right");
    expect(listItems[1]).toHaveAttribute("dir", "ltr");
    expect(listItems[1].className).toContain("text-left");

    // Blockquote uses RTL direction and logical border/padding classes
    const blockquote = container.querySelector("blockquote");
    expect(blockquote).toHaveAttribute("dir", "rtl");
    expect(blockquote?.className).toContain("border-s-2");
    expect(blockquote?.className).toContain("ps-3.5");

    // List uses logical padding-inline-start
    const list = container.querySelector("ul");
    expect(list).toHaveAttribute("dir", "rtl");
    expect(list?.className).toContain("ps-5");

    // Table headers/cells align cleanly
    const header = screen.getByRole("columnheader", { name: "البند" });
    expect(header).toHaveAttribute("dir", "rtl");
    const cell = screen.getByRole("cell", { name: "صافي المبيعات" });
    expect(cell).toHaveAttribute("dir", "rtl");

    // Financial figures inside Arabic prose are strictly LTR isolated
    const revenueFigures = screen.getAllByText("$350,018 million");
    for (const fig of revenueFigures) {
      expect(fig.tagName).toBe("STRONG");
      expect(fig).toHaveAttribute("dir", "ltr");
      expect(fig.style.unicodeBidi).toBe("isolate");
    }

    const negPercent = screen.getByText("-2.80%");
    expect(negPercent.tagName).toBe("STRONG");
    expect(negPercent).toHaveAttribute("dir", "ltr");
    expect(negPercent.style.unicodeBidi).toBe("isolate");

    // Inline citation chips stay strictly LTR isolated
    const citButtons = screen.getAllByRole("button", { name: /2023 10-K · p\. 31/i });
    expect(citButtons.length).toBeGreaterThanOrEqual(2);
    for (const btn of citButtons) {
      expect(btn).toHaveAttribute("dir", "ltr");
      expect(btn.style.unicodeBidi).toBe("isolate");
    }

    // Missing citation badge is strictly LTR isolated
    const missingBadge = screen.getByText("[cit_99]");
    expect(missingBadge).toHaveAttribute("dir", "ltr");
    expect(missingBadge.style.unicodeBidi).toBe("isolate");

    // Fenced code blocks remain strictly LTR and left-aligned
    const pre = container.querySelector("pre");
    expect(pre).toHaveAttribute("dir", "ltr");
    expect(pre?.className).toContain("text-left");
  });

  it("renders Arabic abstention_reason RTL while keeping unplaced citation pills LTR isolated", () => {
    const arabicAbstained: QueryResponse = {
      ...DEMO_ABSTAINED_RESPONSE,
      run_id: "run_arabic_abs_001",
      abstention_reason:
        "لم يتم العثور على بيانات مدققة حول إيرادات Alphabet Inc. للربع الرابع في هذا الملف.",
      answer:
        "لم يتم العثور على بيانات مدققة حول إيرادات Alphabet Inc. للربع الرابع في هذا الملف.",
      citations: [DEMO_VERIFIED_RESPONSE.citations[0]],
    };

    render(
      <AuditMessage
        response={arabicAbstained}
        origin="live"
        selectedCitationKey={null}
        onSelectCitation={vi.fn()}
        onExportAuditLog={vi.fn()}
      />,
    );

    const reasonParagraph = screen.getByText(/لم يتم العثور على بيانات مدققة/);
    expect(reasonParagraph).toHaveAttribute("dir", "rtl");
    expect(reasonParagraph.className).toContain("text-right");

    const citBtn = screen.getByRole("button", { name: /2023 10-K · p\. 31/i });
    expect(citBtn).toHaveAttribute("dir", "ltr");
    expect(citBtn.style.unicodeBidi).toBe("isolate");
    expect(citBtn.parentElement).toHaveAttribute("dir", "rtl");
  });

  it("keeps the minus sign attached inside the LTR isolate for negative dollar figures in Arabic prose", () => {
    const negArabic: QueryResponse = {
      ...DEMO_VERIFIED_RESPONSE,
      run_id: "run_arabic_neg_dollar",
      answer: "بلغ صافي الدخل -$500 مليون في السنة المالية 2024 [cit_1].",
    };

    render(
      <AuditMessage
        response={negArabic}
        origin="live"
        selectedCitationKey={null}
        onSelectCitation={vi.fn()}
        onExportAuditLog={vi.fn()}
      />,
    );

    const negFigure = screen.getByText("-$500");
    expect(negFigure.tagName).toBe("STRONG");
    expect(negFigure).toHaveAttribute("dir", "ltr");
    expect(negFigure.style.unicodeBidi).toBe("isolate");
  });
});
