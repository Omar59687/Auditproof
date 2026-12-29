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
});
