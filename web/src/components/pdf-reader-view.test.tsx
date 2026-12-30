import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { DocumentRecord } from "@/lib/api-types";
import type {
  CompanyWorkspace,
  DocumentDisplayOverride,
  WorkspaceTocNode,
} from "@/lib/workspace-types";
import { DocumentsView } from "./documents-view";

const { getDocumentMock, getPageMock, renderMock } = vi.hoisted(() => ({
  getDocumentMock: vi.fn(),
  getPageMock: vi.fn(),
  renderMock: vi.fn(),
}));

vi.mock("pdfjs-dist", () => ({
  getDocument: getDocumentMock,
  GlobalWorkerOptions: { workerSrc: "" },
}));

const testWorkspace: CompanyWorkspace = {
  id: "ws_acme",
  name: "Acme Audits",
  ticker: "ACME",
  description: "Test workspace",
  createdAt: "2026-12-29T08:00:00Z",
  kpis: [],
  chartSeries: [],
  tocNodes: [],
};

const secondWorkspace: CompanyWorkspace = {
  id: "ws_beta",
  name: "Beta Holdings",
  ticker: "BETA",
  description: "Second workspace",
  createdAt: "2026-12-29T08:00:00Z",
  kpis: [],
  chartSeries: [],
  tocNodes: [],
};

const testDoc: DocumentRecord = {
  doc_id: "acme_2025_10k",
  filename: "ACME_FY2025_10K.pdf",
  display_name: "Acme FY2025 Annual Report",
  workspace_id: "ws_acme",
  company: "Acme Corp",
  fiscal_year: 2025,
  doc_type: "10-K",
  page_count: 4,
  ingested_at: "2026-12-29T08:00:00Z",
};

const testTocNodes: WorkspaceTocNode[] = [
  {
    id: "toc_1",
    docId: "acme_2025_10k",
    title: "Consolidated Statements",
    sectionType: "Financials",
    status: "Table",
    page: 3,
    chunks: 5,
    citation: {
      citation_id: "cit_1",
      doc_id: "acme_2025_10k",
      filename: "ACME_FY2025_10K.pdf",
      company: "Acme Corp",
      fiscal_year: 2025,
      page: 3,
      section: "Consolidated Statements",
      source_type: "table",
      confidence: "EXTRACTED",
      unit_scale: "millions",
      quote: "Total revenue reached $120,000 million.",
      bbox: [0, 0, 0, 0],
    },
  },
];

function renderDocumentsView(
  overrides: Partial<React.ComponentProps<typeof DocumentsView>> = {},
) {
  const props: React.ComponentProps<typeof DocumentsView> = {
    workspace: testWorkspace,
    allWorkspaces: [testWorkspace, secondWorkspace],
    documents: [testDoc],
    docOverrides: {},
    tocNodes: testTocNodes,
    backendOnline: false,
    onOpenUpload: vi.fn(),
    onUpdateDocumentOverride: vi.fn(),
    onDeleteDocument: vi.fn(),
    onInspectCitation: vi.fn(),
    onAuditDocument: vi.fn(),
    ...overrides,
  };
  return { ...render(<DocumentsView {...props} />), props };
}

describe("PdfReaderView inside DocumentsView", () => {
  beforeEach(() => {
    renderMock.mockClear().mockReturnValue({ promise: Promise.resolve() });
    getPageMock.mockClear().mockResolvedValue({
      getViewport: ({ scale }: { scale: number }) => ({
        width: 612 * scale,
        height: 792 * scale,
      }),
      render: renderMock,
    });
    getDocumentMock.mockClear().mockReturnValue({
      promise: Promise.resolve({ numPages: 4, getPage: getPageMock }),
    });
    vi.spyOn(HTMLCanvasElement.prototype, "getContext").mockReturnValue(
      {} as CanvasRenderingContext2D,
    );
  });

  afterEach(() => {
    vi.restoreAllMocks();
  });

  it("opens full-page PDF reader with stacked pages and right settings panel when clicking a PDF card", async () => {
    const user = userEvent.setup();
    const { container } = renderDocumentsView();

    // Initially on the Filings grid
    expect(screen.getByPlaceholderText(/Find documents/i)).toBeInTheDocument();
    await user.click(screen.getByText("Acme FY2025 Annual Report"));

    // Must render full-page reader, NOT a modal drawer dialog
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
    expect(
      screen.getByRole("heading", { name: "Acme FY2025 Annual Report" }),
    ).toBeInTheDocument();
    expect(screen.getByTestId("pdf-reader-viewport")).toBeInTheDocument();

    // All 4 pages are stacked vertically underneath each other
    expect(screen.getByTestId("offline-sheet-1")).toBeInTheDocument();
    expect(screen.getByTestId("offline-sheet-2")).toBeInTheDocument();
    expect(screen.getByTestId("offline-sheet-3")).toBeInTheDocument();
    expect(screen.getByTestId("offline-sheet-4")).toBeInTheDocument();

    // Right inspector sidebar is open by default on the TOC tab when TOC nodes exist
    expect(
      screen.getByRole("complementary", {
        name: /Document settings and table of contents/i,
      }),
    ).toBeInTheDocument();
    expect(
      screen.getByRole("button", { name: /Consolidated Statements/i }),
    ).toBeInTheDocument();

    // Switch to Settings tab to view metadata fields
    await user.click(screen.getByRole("tab", { name: /Settings/i }));
    expect(screen.getByLabelText(/Display name/i)).toHaveValue(
      "Acme FY2025 Annual Report",
    );

    // Zero Mac-only symbols anywhere in the reader
    expect(container.textContent).not.toMatch(/[⌘⌥⌃⇧⏎]/);
  });

  it("supports Next/Previous page navigation, TOC page jump, zoom, and toggling the right settings panel", async () => {
    const user = userEvent.setup();
    const scrollIntoViewMock = vi.fn();
    Element.prototype.scrollIntoView = scrollIntoViewMock;

    renderDocumentsView();
    await user.click(screen.getByText("Acme FY2025 Annual Report"));

    const prevBtn = screen.getByRole("button", { name: /Previous page/i });
    const nextBtn = screen.getByRole("button", { name: /Next page/i });
    expect(prevBtn).toBeDisabled();
    expect(screen.getByTestId("reader-page-indicator")).toHaveTextContent(
      "Page 1 / 4",
    );

    await user.click(nextBtn);
    expect(screen.getByTestId("reader-page-indicator")).toHaveTextContent(
      "Page 2 / 4",
    );
    expect(prevBtn).not.toBeDisabled();
    expect(scrollIntoViewMock).toHaveBeenCalledTimes(1);

    await user.click(prevBtn);
    expect(screen.getByTestId("reader-page-indicator")).toHaveTextContent(
      "Page 1 / 4",
    );

    // Clicking a TOC item jumps smoothly to that page inside the reader
    await user.click(
      screen.getByRole("button", { name: /Consolidated Statements/i }),
    );
    expect(screen.getByTestId("reader-page-indicator")).toHaveTextContent(
      "Page 3 / 4",
    );

    // Zoom controls
    await user.click(screen.getByRole("button", { name: /Zoom in/i }));
    expect(
      screen.getByRole("button", { name: /Reset zoom to 100%/i }),
    ).toHaveTextContent("115%");
    await user.click(
      screen.getByRole("button", { name: /Reset zoom to 100%/i }),
    );
    expect(
      screen.getByRole("button", { name: /Reset zoom to 100%/i }),
    ).toHaveTextContent("100%");

    // Toggle right Settings panel closed and back open
    const toggleBtn = screen.getByRole("button", {
      name: /Toggle document settings/i,
    });
    expect(toggleBtn).toHaveAttribute("aria-pressed", "true");
    await user.click(toggleBtn);
    expect(toggleBtn).toHaveAttribute("aria-pressed", "false");
    expect(
      screen.queryByRole("complementary", {
        name: /Document settings and table of contents/i,
      }),
    ).not.toBeInTheDocument();

    await user.click(toggleBtn);
    expect(toggleBtn).toHaveAttribute("aria-pressed", "true");
    expect(
      screen.getByRole("complementary", {
        name: /Document settings and table of contents/i,
      }),
    ).toBeInTheDocument();
  });

  it("saves updated display name metadata and returns to the Filings grid on Back to Filings", async () => {
    const user = userEvent.setup();
    let savedPatch: DocumentDisplayOverride | null = null;
    const onUpdateDocumentOverride = vi.fn(
      (_docId: string, patch: DocumentDisplayOverride) => {
        savedPatch = patch;
      },
    );

    renderDocumentsView({ onUpdateDocumentOverride });
    await user.click(screen.getByText("Acme FY2025 Annual Report"));

    await user.click(screen.getByRole("tab", { name: /Settings/i }));
    const saveBtn = screen.getByRole("button", { name: /Save metadata/i });
    expect(saveBtn).toBeDisabled();

    const nameInput = screen.getByLabelText(/Display name/i);
    await user.clear(nameInput);
    await user.type(nameInput, "Acme 2025 Audited 10-K");
    expect(saveBtn).not.toBeDisabled();
    await user.click(saveBtn);

    expect(onUpdateDocumentOverride).toHaveBeenCalledWith("acme_2025_10k", {
      displayName: "Acme 2025 Audited 10-K",
      fiscalYear: 2025,
      docType: "10-K",
      workspaceId: "ws_acme",
    });
    expect(savedPatch).not.toBeNull();

    // Return to Filings grid
    await user.click(screen.getByRole("button", { name: /Back to Filings/i }));
    expect(screen.getByPlaceholderText(/Find documents/i)).toBeInTheDocument();
    expect(screen.queryByTestId("pdf-reader-viewport")).not.toBeInTheDocument();
  });

  it("supports inline page-jump input and strictly validates fiscal year range (1990-2100)", async () => {
    const user = userEvent.setup();
    const onUpdateDocumentOverride = vi.fn();
    Element.prototype.scrollIntoView = vi.fn();

    renderDocumentsView({ onUpdateDocumentOverride });
    await user.click(screen.getByText("Acme FY2025 Annual Report"));

    const jumpInput = screen.getByLabelText(/Jump to page/i);
    await user.clear(jumpInput);
    await user.type(jumpInput, "3{Enter}");
    expect(screen.getByTestId("reader-page-indicator")).toHaveTextContent(
      "Page 3 / 4",
    );

    await user.click(screen.getByRole("tab", { name: /Settings/i }));
    const yearInput = screen.getByLabelText(/Fiscal year/i);
    await user.clear(yearInput);
    await user.type(yearInput, "1800");
    await user.click(screen.getByRole("button", { name: /Save metadata/i }));

    expect(screen.getByRole("alert")).toHaveTextContent(/1990.*2100/);
    expect(onUpdateDocumentOverride).not.toHaveBeenCalled();
  });

  it("loads live PDF once via pdfjs-dist and renders a Download PDF link when backend is online", async () => {
    const user = userEvent.setup();
    const apiBaseUrl = "http://127.0.0.1:18000/api/v1";
    renderDocumentsView({ backendOnline: true, apiBaseUrl });

    // Clear cover preview call from the Filings grid before opening the reader
    await waitFor(() => {
      expect(getDocumentMock).toHaveBeenCalled();
    });
    getDocumentMock.mockClear();
    getPageMock.mockClear();

    await user.click(screen.getByText("Acme FY2025 Annual Report"));

    await waitFor(() => {
      expect(getDocumentMock).toHaveBeenCalledTimes(1);
    });
    expect(getDocumentMock).toHaveBeenCalledWith({
      url: `${apiBaseUrl}/documents/acme_2025_10k/file`,
    });
    await waitFor(() => {
      expect(getPageMock).toHaveBeenCalledWith(1);
    });
    expect(screen.getByRole("link", { name: /Download PDF/i })).toHaveAttribute(
      "href",
      `${apiBaseUrl}/documents/acme_2025_10k/file`,
    );
  });
});
