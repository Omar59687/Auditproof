import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import { EvidencePane } from "./evidence-pane";
import { DEMO_CHART_INFERRED_RESPONSE, DEMO_VERIFIED_RESPONSE } from "@/lib/fixtures";
import type { Citation } from "@/lib/api-types";

describe("EvidencePane — Grounded Evidence & Chart Honesty", () => {
  it("never displays Apple hardcoded financial figures under a non-Apple citation", () => {
    const msftCitation: Citation = {
      citation_id: "cit_1",
      doc_id: "msft_2024_10k",
      filename: "MSFT_FY2024_10K.pdf",
      company: "Microsoft Corporation",
      fiscal_year: 2024,
      page: 52,
      section: "Item 8 — Income Statements",
      source_type: "text",
      confidence: "EXTRACTED",
      unit_scale: "millions",
      quote: "Total revenue was $245,122 million in fiscal year 2024.",
      bbox: [72, 140, 520, 178],
    };

    render(
      <EvidencePane
        selected={{ runId: "run_msft", citation: msftCitation, origin: "live" }}
        backendOnline={false}
      />,
    );

    expect(screen.getByText(/Total revenue was \$245,122 million/i)).toBeInTheDocument();
    expect(screen.queryByText(/CONSOLIDATED STATEMENTS OF OPERATIONS/i)).not.toBeInTheDocument();
    expect(screen.queryByText(/\$383,285/)).not.toBeInTheDocument();

    // Offline Download PDF action must be disabled (never an active dead link)
    expect(screen.getByRole("button", { name: /Download PDF/i })).toBeDisabled();
  });

  it("renders proportional bar heights and correct Percent (%) unit for the demo chart_vlm crop", () => {
    render(
      <EvidencePane
        selected={{
          runId: DEMO_CHART_INFERRED_RESPONSE.run_id,
          citation: DEMO_CHART_INFERRED_RESPONSE.citations[0],
          origin: "demo",
        }}
        backendOnline={false}
      />,
    );

    const bar2021 = screen.getByTestId("chart-bar-FY2021");
    const bar2022 = screen.getByTestId("chart-bar-FY2022");
    const bar2023 = screen.getByTestId("chart-bar-FY2023");

    const h21 = Number.parseInt(bar2021.style.height, 10);
    const h22 = Number.parseInt(bar2022.style.height, 10);
    const h23 = Number.parseInt(bar2023.style.height, 10);

    expect(h22).toBeGreaterThan(h23);
    expect(h23).toBeGreaterThan(h21);

    expect(screen.getByText(/Percent \(%\)/)).toBeInTheDocument();
    expect(screen.queryByText(/USD in percent/i)).not.toBeInTheDocument();
  });

  it("labels both printed page 28 and PDF page 31 for the Apple demo table excerpt", () => {
    render(
      <EvidencePane
        selected={{
          runId: DEMO_VERIFIED_RESPONSE.run_id,
          citation: DEMO_VERIFIED_RESPONSE.citations[0],
          origin: "demo",
        }}
        backendOnline={false}
      />,
    );

    expect(screen.getByText(/Printed p\. 28 \(PDF p\. 31\)/i)).toBeInTheDocument();
  });
});
