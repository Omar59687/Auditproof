import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { EvidencePane } from "./evidence-pane";
import { DEMO_CHART_INFERRED_RESPONSE, DEMO_VERIFIED_RESPONSE } from "@/lib/fixtures";
import type { Citation, DocumentRecord } from "@/lib/api-types";
import * as apiClient from "@/lib/api-client";

const mockRender = vi.fn(() => ({ promise: Promise.resolve(), cancel: vi.fn() }));
const mockGetPage = vi.fn(async () => ({
  getViewport: ({ scale }: { scale: number }) => ({ width: 612 * scale, height: 792 * scale }),
  render: mockRender,
}));
const mockDestroy = vi.fn();
const mockGetDocument = vi.fn(() => ({
  promise: Promise.resolve({
    numPages: 80,
    getPage: mockGetPage,
    destroy: mockDestroy,
  }),
  destroy: vi.fn(),
}));

vi.mock("pdfjs-dist", () => ({
  GlobalWorkerOptions: { workerSrc: "" },
  getDocument: mockGetDocument,
}));

beforeEach(() => {
  vi.clearAllMocks();
  vi.spyOn(apiClient, "fetchPageMetadata").mockResolvedValue({
    ok: true,
    data: {
      doc_id: "aapl_2023_10k",
      page: 31,
      page_width: 612,
      page_height: 792,
      blocks: [],
    },
  });
  Object.defineProperty(HTMLCanvasElement.prototype, "getContext", {
    value: () => ({}),
    configurable: true,
  });
});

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

  it("resets zoom back to 100% when clicking the zoom percentage button", () => {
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

    const zoomInButton = screen.getByRole("button", { name: "Zoom in" });
    const resetZoomButton = screen.getByRole("button", {
      name: "Reset zoom to 100%",
    });

    expect(resetZoomButton).toHaveTextContent("100%");
    fireEvent.click(zoomInButton);
    expect(resetZoomButton).toHaveTextContent("115%");

    fireEvent.click(resetZoomButton);
    expect(resetZoomButton).toHaveTextContent("100%");
  });

  it("copies the exact citation quote when clicking Copy quote", async () => {
    const writeText = vi.fn().mockResolvedValue(undefined);
    Object.defineProperty(navigator, "clipboard", {
      value: { writeText },
      configurable: true,
    });

    const citation: Citation = {
      citation_id: "cit_copy",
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
        selected={{ runId: "run_copy", citation, origin: "live" }}
        backendOnline={false}
      />,
    );

    const copyButton = screen.getByRole("button", { name: /Copy quote/i });
    fireEvent.click(copyButton);

    await waitFor(() => {
      expect(writeText).toHaveBeenCalledTimes(1);
      expect(writeText).toHaveBeenCalledWith(citation.quote);
    });
    expect(screen.getByText("Copied")).toBeInTheDocument();
  });

  it("never displays USD in millions when quote is a percentage figure", () => {
    const pctCitation: Citation = {
      citation_id: "cit_pct",
      doc_id: "aapl_2023_10k",
      filename: "AAPL_FY2023_10K.pdf",
      company: "Apple Inc.",
      fiscal_year: 2023,
      page: 31,
      section: "Item 7 — Gross Margin",
      source_type: "text",
      confidence: "EXTRACTED",
      unit_scale: "millions",
      quote: "Gross margin percentage was 44.1% in fiscal 2023.",
      bbox: [72, 140, 520, 178],
    };

    render(
      <EvidencePane
        selected={{ runId: "run_pct", citation: pctCitation, origin: "live" }}
        backendOnline={false}
      />,
    );

    expect(screen.getByText(/Percent \(%\)/)).toBeInTheDocument();
    expect(screen.queryByText(/USD in millions/i)).not.toBeInTheDocument();
  });

  it("loads pdfjs getDocument only once across page turns and zoom, and supports page jump + onOpenFullReader", async () => {
    const onOpenFullReader = vi.fn();
    const doc: DocumentRecord = {
      doc_id: "aapl_2023_10k",
      filename: "AAPL_FY2023_10K.pdf",
      company: "Apple Inc.",
      fiscal_year: 2023,
      doc_type: "10-K",
      page_count: 80,
      ingested_at: "2026-12-25T12:00:00Z",
    };

    render(
      <EvidencePane
        selected={{
          runId: DEMO_VERIFIED_RESPONSE.run_id,
          citation: DEMO_VERIFIED_RESPONSE.citations[0],
          origin: "live",
        }}
        document={doc}
        backendOnline
        onOpenFullReader={onOpenFullReader}
      />,
    );

    // Wait for initial PDF page render (p. 31)
    await waitFor(() => {
      expect(mockGetDocument).toHaveBeenCalledTimes(1);
      expect(mockGetPage).toHaveBeenCalledWith(31);
    });

    // Jump via inline editable page input
    const pageInput = screen.getByRole("textbox", { name: "Jump to PDF page" });
    fireEvent.change(pageInput, { target: { value: "35" } });
    fireEvent.keyDown(pageInput, { key: "Enter" });
    fireEvent.submit(pageInput.closest("form")!);

    await waitFor(() => {
      expect(mockGetPage).toHaveBeenCalledWith(35);
    });

    // Turn page via Next button
    fireEvent.click(screen.getByRole("button", { name: "Next PDF page" }));
    await waitFor(() => {
      expect(mockGetPage).toHaveBeenCalledWith(36);
    });

    // Zoom past 150%
    const zoomIn = screen.getByRole("button", { name: "Zoom in" });
    for (let i = 0; i < 6; i += 1) {
      fireEvent.click(zoomIn);
    }
    expect(screen.getByRole("button", { name: "Reset zoom to 100%" })).toHaveTextContent("190%");
    await waitFor(() => {
      expect(mockRender).toHaveBeenCalled();
    });

    // Critically: getDocument was only called ONCE for all page turns and zoom changes!
    expect(mockGetDocument).toHaveBeenCalledTimes(1);

    // Open in full PDF reader calls callback with docId and activePage (36)
    fireEvent.click(screen.getByRole("button", { name: "Open in full PDF reader" }));
    expect(onOpenFullReader).toHaveBeenCalledWith("aapl_2023_10k", 36);
  });
});
