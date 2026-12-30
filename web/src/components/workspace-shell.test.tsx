import { act, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type {
  AuditLogRecord,
  DocumentRecord,
  QueryResponse,
  ThreadRecord,
  WorkspaceOverviewResponse,
  WorkspaceRecord,
} from "@/lib/api-types";
import { TooltipProvider } from "@/components/ui/tooltip";
import { AuditProofWorkspace } from "./workspace-shell";
import { PdfCoverPreview } from "./pdf-cover-preview";

const { getPdf, getPage, renderPage } = vi.hoisted(() => ({
  getPdf: vi.fn(),
  getPage: vi.fn(),
  renderPage: vi.fn(),
}));
vi.mock("pdfjs-dist", () => ({
  getDocument: getPdf,
  GlobalWorkerOptions: { workerSrc: "" },
}));

function renderWorkspace() {
  return render(
    <TooltipProvider>
      <AuditProofWorkspace initialOfflineDemo />
    </TooltipProvider>,
  );
}

describe("AuditProofWorkspace — Multi-Workspace Monochrome Obsidian Shell", () => {
  it("loads Quick Overview by default and jumps directly to the cited PDF page when clicking a KPI card", async () => {
    const user = userEvent.setup();
    renderWorkspace();

    expect(screen.getByRole("button", { name: /^Quick Overview$/i })).toHaveAttribute(
      "aria-current",
      "page",
    );
    expect(screen.getByText("$383,285M")).toBeInTheDocument();
    expect(screen.getByText("AAPL_FY2023_10K.pdf")).toBeInTheDocument();

    await user.click(screen.getByText("$383,285M"));
    expect(screen.getByText(/Filing evidence/i)).toBeInTheDocument();
    expect(screen.getByText(/Printed p\. 28 \(PDF p\. 31\)/i)).toBeInTheDocument();
  });

  it("switches workspaces cleanly and supports creating a custom empty workspace", async () => {
    const user = userEvent.setup();
    renderWorkspace();

    await user.click(screen.getByRole("button", { name: /Switch company workspace/i }));
    await user.click(screen.getByText("Microsoft Corp."));

    expect(screen.getByText("$245,122M")).toBeInTheDocument();
    expect(screen.getByText("MSFT_FY2024_10K.pdf")).toBeInTheDocument();

    await user.click(screen.getByRole("button", { name: /Switch company workspace/i }));
    await user.click(screen.getByText(/Create workspace/i));

    await user.type(screen.getByLabelText(/Workspace name/i), "Tesla Inc.");
    await user.type(screen.getByLabelText(/Short code/i), "TSLA");
    await user.click(screen.getByRole("button", { name: /^Create workspace$/i }));

    expect(screen.getByText(/No documents in Tesla Inc\. yet/i)).toBeInTheDocument();
  });

  it("navigates across Audit Chat, Filings rename, resizable Audit Log, and Settings", async () => {
    const user = userEvent.setup();
    renderWorkspace();

    await user.click(screen.getByRole("button", { name: /^New Chat$/i }));
    const promptInput = screen.getByPlaceholderText(
      /Ask about indexed SEC filings in Apple Inc/i,
    );
    expect(promptInput).toBeInTheDocument();
    expect(screen.queryByText(/Filing evidence/i)).not.toBeInTheDocument();

    await user.type(
      promptInput,
      "How did Apple's total net sales change from FY2022 to FY2023?{Enter}",
    );
    expect(screen.getByText(/−2\.80% year over year/i)).toBeInTheDocument();
    expect(screen.getByText(/Filing evidence/i)).toBeInTheDocument();

    // Navigate to Filings and rename a document display title
    await user.click(screen.getByRole("button", { name: /^Filings/i }));
    await user.click(screen.getByText("AAPL_FY2023_10K.pdf"));
    await user.click(screen.getByRole("tab", { name: /^Settings$/i }));
    const displayNameInput = screen.getByLabelText(/Display name/i);
    await user.clear(displayNameInput);
    await user.type(displayNameInput, "Apple FY23 Audited 10-K");
    await user.click(screen.getByRole("button", { name: /Save metadata/i }));
    expect(screen.getAllByText("Apple FY23 Audited 10-K").length).toBeGreaterThan(0);

    await user.keyboard("{Escape}");

    // Navigate to Audit Log and confirm draggable resize handle exists
    await user.click(screen.getByRole("button", { name: /^Audit Log/i }));
    expect(screen.getByText(/Python AST Math Sandbox Trace/i)).toBeInTheDocument();
    expect(
      screen.getByRole("separator", { name: /Resize split panels/i }),
    ).toBeInTheDocument();

    // Navigate to Settings and toggle Strict Verification Mode
    await user.click(screen.getByRole("button", { name: /^Settings$/i }));
    expect(
      screen.getByRole("heading", { name: /Workspace & Engine Settings/i }),
    ).toBeInTheDocument();
    const strictSwitch = screen.getByRole("switch", {
      name: /Strict Verification Mode/i,
    });
    expect(strictSwitch).toHaveAttribute("aria-checked", "true");
    await user.click(strictSwitch);
    expect(strictSwitch).toHaveAttribute("aria-checked", "false");
  });

  it("rejects offline PDF uploads honestly without fabricating indexed documents", async () => {
    const user = userEvent.setup();
    renderWorkspace();

    await user.click(screen.getAllByRole("button", { name: /Upload PDF/i })[0]);
    expect(
      screen.getByRole("heading", { name: /^Upload PDF$/i }),
    ).toBeInTheDocument();

    const fileInput = screen.getByLabelText(/Choose PDF file/i) as HTMLInputElement;
    const fakePdf = new File(["%PDF-1.4 test"], "FAKE_2025_10K.pdf", {
      type: "application/pdf",
    });
    await user.upload(fileInput, fakePdf);
    const submitButtons = screen.getAllByRole("button", { name: /^Upload PDF$/i });
    await user.click(submitButtons[submitButtons.length - 1]);

    expect(screen.getByRole("alert")).toHaveTextContent(/backend is offline/i);
    await user.click(screen.getByRole("button", { name: /^Cancel$/i }));
    expect(screen.queryByText("FAKE_2025_10K.pdf")).not.toBeInTheDocument();
  });

  it("opens the sidebar Search command palette with universal results and zero Mac symbols", async () => {
    const user = userEvent.setup();
    const { container } = renderWorkspace();

    // Verify no Mac-only symbols render anywhere in the initial workspace shell
    expect(container.textContent).not.toMatch(/[⌘⌥⌃⇧⏎]/);

    // Open the workspace switcher and verify no Mac symbols appear in dropdown shortcuts
    await user.click(screen.getByRole("button", { name: /Switch company workspace/i }));
    expect(document.body.textContent).not.toMatch(/[⌘⌥⌃⇧⏎]/);
    await user.keyboard("{Escape}");

    await user.click(screen.getByRole("button", { name: /Search workspace/i }));
    const searchInput = screen.getByPlaceholderText(
      /Search workspaces, PDFs, sections, chats, or actions/i,
    );
    expect(searchInput).toBeInTheDocument();
    const searchDialog = screen.getByRole("dialog");
    expect(within(searchDialog).getByText("Document Sections")).toBeInTheDocument();
    expect(within(searchDialog).getByText("Chat History")).toBeInTheDocument();

    await user.type(searchInput, "Filings");
    await user.click(screen.getByText(/Filings & PDFs/i));
    expect(screen.getByPlaceholderText(/Find documents/i)).toBeInTheDocument();
  });

  it("supports switching Quick Overview between Financials and Summary and selecting individual PDFs", async () => {
    const user = userEvent.setup();
    renderWorkspace();

    // Default Apple demo workspace shows financial KPIs and PDF selector
    expect(screen.getByText("$383,285M")).toBeInTheDocument();
    expect(screen.getByRole("combobox", { name: /Filter overview by PDF/i })).toBeInTheDocument();

    // Toggle to Summary view
    await user.click(screen.getByRole("button", { name: /^Summary$/i }));
    expect(screen.getByText("Indexed Documents")).toBeInTheDocument();
    expect(screen.getByText("Total Pages")).toBeInTheDocument();

    // Toggle back to Financials view
    await user.click(screen.getByRole("button", { name: /^Financials$/i }));
    expect(screen.getByText("$383,285M")).toBeInTheDocument();
  });

  it("renders Filings as a tall-portrait PDF card grid by default and toggles cleanly to Table view", async () => {
    const user = userEvent.setup();
    renderWorkspace();

    await user.click(screen.getByRole("button", { name: /^Filings/i }));

    const gridBtn = screen.getByRole("button", { name: /Grid view/i });
    const tableBtn = screen.getByRole("button", { name: /Table view/i });
    expect(gridBtn).toHaveAttribute("aria-pressed", "true");
    expect(tableBtn).toHaveAttribute("aria-pressed", "false");
    expect(screen.queryByRole("table")).not.toBeInTheDocument();
    expect(screen.getByText("AAPL_FY2023_10K.pdf")).toBeInTheDocument();
    expect(screen.getByText(/2023 · 80 pages/i)).toBeInTheDocument();

    // Switch to Table view and back to Grid view
    await user.click(tableBtn);
    expect(tableBtn).toHaveAttribute("aria-pressed", "true");
    expect(screen.getByRole("table")).toBeInTheDocument();

    await user.click(gridBtn);
    expect(gridBtn).toHaveAttribute("aria-pressed", "true");
    expect(screen.queryByRole("table")).not.toBeInTheDocument();
  });
});

const apiUrl = "http://localhost:8000/api/v1";
const savedAt = "2026-12-29T08:00:00Z";
const liveWorkspace: WorkspaceRecord = {
  workspace_id: "ws_acme",
  name: "Acme Audits",
  ticker: "ACME",
  description: "Acme filings",
  icon: "briefcase",
  color: "cobalt",
  created_at: savedAt,
  document_count: 1,
};
const liveDocument: DocumentRecord = {
  doc_id: "acme_filing",
  filename: "original-acme.pdf",
  display_name: "Acme Signed Report",
  workspace_id: liveWorkspace.workspace_id,
  company: "Prior Company Name",
  fiscal_year: 2025,
  doc_type: "10-K",
  page_count: 15,
  ingested_at: savedAt,
};
const liveResponse: QueryResponse = {
  run_id: "run_current",
  verdict: "VERIFIED",
  answer: "The statements are included in the filing [cit_acme].",
  abstention_reason: null,
  citations: [{
    citation_id: "cit_acme",
    doc_id: liveDocument.doc_id,
    filename: liveDocument.filename,
    company: liveDocument.company,
    fiscal_year: liveDocument.fiscal_year,
    page: 4,
    section: "Audited statements",
    source_type: "text",
    confidence: "EXTRACTED",
    unit_scale: null,
    quote: "Independent auditor's report",
    bbox: [12, 40, 160, 60],
  }],
  math_trace: [],
  verification: { passed: true, checks: [] },
  metrics: { query_route: "NARRATIVE", retrieval_hops: 1, latency_ms: 40, model: "qwen3:8b" },
};

function stubLiveApi({
  empty = false,
  llmReachable = true,
  baseUrl = apiUrl,
  initialDocuments,
  afterIngestHealth,
  overviewBuilder,
}: {
  empty?: boolean;
  llmReachable?: boolean;
  baseUrl?: string;
  initialDocuments?: DocumentRecord[];
  afterIngestHealth?: Promise<void>;
  overviewBuilder?: (workspaceId: string, selectedDocId: string | null, docs: DocumentRecord[]) => WorkspaceOverviewResponse;
} = {}) {
  let workspaces = empty ? [] : [liveWorkspace];
  let documents = initialDocuments ?? (empty ? [] : [liveDocument]);
  const auditLogs: AuditLogRecord[] = empty ? [] : [{
    run_id: "run_saved",
    created_at: savedAt,
    question: "Previously audited filing",
    filters: {},
    verdict: "VERIFIED",
    response: { ...liveResponse, run_id: "run_saved" },
    latency_ms: 40,
  }];
  let threads: ThreadRecord[] = empty ? [] : [{
    thread_id: "thread_saved",
    workspace_id: liveWorkspace.workspace_id,
    title: "Saved discussion",
    scope_label: "Acme Audits · ACME",
    company: liveWorkspace.name,
    starred: false,
    updated_at: savedAt,
    messages: [],
  }];
  const calls: { method: string; path: string; body: unknown }[] = [];
  vi.stubGlobal("fetch", vi.fn(async (url: string, init?: RequestInit) => {
    const method = init?.method ?? "GET";
    const path = url.replace(baseUrl, "");
    const body = typeof init?.body === "string" ? JSON.parse(init.body) : init?.body;
    calls.push({ method, path, body });
    const endpoint = `${method} ${path}`;
    if (method === "GET" && (/^\/workspaces\/[^/]+\/overview(\?.*)?$/.test(path) || /^\/overview(\?.*)?$/.test(path))) {
      const [cleanPath, queryString] = path.split("?");
      const params = new URLSearchParams(queryString ?? "");
      const selectedDocId = params.get("doc_id");
      const wsMatch = cleanPath.match(/^\/workspaces\/([^/]+)\/overview$/);
      const wsId = wsMatch ? wsMatch[1] : "all";
      const scopedDocs = wsId === "all"
        ? documents
        : documents.filter((d) => d.workspace_id === wsId);
      if (overviewBuilder) {
        return Response.json(overviewBuilder(wsId, selectedDocId, scopedDocs));
      }
      const payload: WorkspaceOverviewResponse = {
        workspace_id: wsId,
        selected_doc_id: selectedDocId,
        total_documents: scopedDocs.length,
        financial_document_count: 0,
        general_document_count: scopedDocs.length,
        mode: scopedDocs.length === 0 ? "empty" : "general",
        documents_summary: scopedDocs.map((doc) => ({
          doc_id: doc.doc_id,
          display_name: doc.display_name || doc.filename,
          fiscal_year: doc.fiscal_year,
          has_financial_data: false,
          metrics_found: 0,
        })),
        kpis: [],
        chart_series: [],
      };
      return Response.json(payload);
    }
    switch (endpoint) {
      case "GET /health":
        if (documents.some((doc) => doc.doc_id === "new_filing")) await afterIngestHealth;
        return Response.json({
          status: "ok", llm_provider: "ollama", llm_model: "qwen3:8b",
          documents_indexed: documents.length, llm_reachable: llmReachable,
          available_models: llmReachable ? ["qwen3:8b", "llama3.2:3b", "nomic-embed-text"] : [],
        });
      case "GET /workspaces":
        return Response.json({ workspaces });
      case "POST /workspaces": {
        const workspace = {
          workspace_id: "ws_new", ...body, created_at: savedAt, document_count: 0,
        };
        workspaces = [...workspaces, workspace];
        return Response.json(workspace, { status: 201 });
      }
      case "PATCH /workspaces/ws_new": {
        const workspace = { ...workspaces.find((ws) => ws.workspace_id === "ws_new"), ...body };
        workspaces = workspaces.map((ws) => ws.workspace_id === "ws_new" ? workspace : ws);
        return Response.json(workspace);
      }
      case "DELETE /workspaces/ws_new":
        workspaces = workspaces.filter((ws) => ws.workspace_id !== "ws_new");
        return Response.json({ deleted: true, workspace_id: "ws_new" });
      case "GET /documents":
        return Response.json({ documents });
      case "POST /documents/ingest": {
        const doc: DocumentRecord = {
          ...liveDocument, doc_id: "new_filing", filename: body.get("file").name,
          display_name: body.get("display_name"), workspace_id: body.get("workspace_id"),
          company: body.get("company"), doc_type: body.get("doc_type"),
        };
        documents = [...documents, doc];
        return Response.json(doc, { status: 201 });
      }
      case "PATCH /documents/new_filing": {
        const doc = { ...documents.find((d) => d.doc_id === "new_filing"), ...body };
        documents = documents.map((d) => d.doc_id === "new_filing" ? doc : d);
        return Response.json(doc);
      }
      case "DELETE /documents/new_filing":
        documents = documents.filter((d) => d.doc_id !== "new_filing");
        return Response.json({ deleted: true, doc_id: "new_filing" });
      case "GET /toc":
        return Response.json({
          toc_nodes: documents.map((doc) => ({
            node_id: `toc_${doc.doc_id}`, doc_id: doc.doc_id, filename: doc.filename,
            company: doc.company, fiscal_year: doc.fiscal_year, parent_id: null,
            title: "Audited statements", level: 1, start_page: 4, end_page: 6,
            summary: "Independent auditor's report", chunk_count: 7,
          })),
        });
      case "GET /audit-logs":
        return Response.json({ audit_logs: auditLogs });
      case "GET /audit-logs/run_saved?format=json":
        return Response.json(auditLogs[0]);
      case "GET /threads":
        return Response.json({ threads });
      case "POST /threads":
        threads = [body, ...threads.filter((t) => t.thread_id !== body.thread_id)];
        return Response.json(body, { status: 201 });
      case "PATCH /threads/thread_saved": {
        const updated = { ...threads.find((t) => t.thread_id === "thread_saved"), ...body };
        threads = threads.map((t) => t.thread_id === "thread_saved" ? updated : t);
        return Response.json(updated);
      }
      case "DELETE /threads/thread_saved":
        threads = threads.filter((t) => t.thread_id !== "thread_saved");
        return Response.json({ deleted: true, thread_id: "thread_saved" });
      case "POST /query":
        auditLogs.unshift({
          run_id: liveResponse.run_id, created_at: savedAt, question: body.question,
          filters: body.filters, verdict: liveResponse.verdict,
          response: liveResponse, latency_ms: liveResponse.metrics.latency_ms,
        });
        return Response.json(liveResponse);
      case "GET /documents/acme_filing/pages/4":
        return Response.json({
          doc_id: "acme_filing", page: 4, page_width: 612, page_height: 792, blocks: [],
        });
      default:
        throw new Error(`Unexpected API request ${endpoint}`);
    }
  }));
  return calls;
}

function renderLiveWorkspace(baseUrl = apiUrl) {
  return render(
    <TooltipProvider>
      <AuditProofWorkspace apiBaseUrl={baseUrl} />
    </TooltipProvider>,
  );
}

describe("AuditProofWorkspace live API", () => {
  beforeEach(() => {
    renderPage.mockClear().mockReturnValue({ promise: Promise.resolve() });
    getPage.mockClear().mockResolvedValue({
      getViewport: ({ scale }: { scale: number }) => ({ width: 612 * scale, height: 792 * scale }),
      render: renderPage,
    });
    getPdf.mockClear().mockReturnValue({ promise: Promise.resolve({ numPages: 15, getPage }) });
    vi.spyOn(HTMLCanvasElement.prototype, "getContext").mockReturnValue({} as CanvasRenderingContext2D);
  });

  afterEach(() => {
    if (typeof window !== "undefined" && window.localStorage?.removeItem) {
      window.localStorage.removeItem("auditproof.preferences.v1");
    }
    vi.restoreAllMocks();
    vi.unstubAllGlobals();
  });

  it("hydrates persisted filings, sections, audit logs, threads, and Ollama models", async () => {
    const baseUrl = "http://127.0.0.1:18000/api/v1";
    const calls = stubLiveApi({ baseUrl });
    const user = userEvent.setup();
    renderLiveWorkspace(baseUrl);

    expect(screen.queryByText("AAPL_FY2023_10K.pdf")).not.toBeInTheDocument();
    expect(await screen.findByText("Acme Signed Report")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /Switch company workspace/i })).toHaveTextContent("Acme Audits");
    expect(screen.getByText("Local · qwen3:8b")).toBeInTheDocument();

    await user.click(screen.getByRole("button", { name: /^Filings/i }));
    await user.click(screen.getByText("Acme Signed Report"));
    // Clicking a PDF opens the full-page PDF reader with Settings & TOC right beside it
    expect(screen.getByRole("button", { name: /Back to Filings/i })).toBeInTheDocument();
    expect(screen.getByRole("link", { name: /Download PDF/i })).toHaveAttribute(
      "href", `${baseUrl}/documents/acme_filing/file`,
    );
    // Clicking "Open section in Audit Chat" jumps straight to Audit Chat + EvidencePane
    await user.click(screen.getByRole("button", { name: /Open section in Audit Chat/i }));
    expect(screen.getByRole("complementary", { name: /Filing evidence preview/i })).toBeInTheDocument();
    expect(screen.getByRole("link", { name: /Download PDF/i })).toHaveAttribute(
      "href", `${baseUrl}/documents/acme_filing/file`,
    );
    await waitFor(() => expect(getPage).toHaveBeenCalledWith(4));
    await waitFor(() => expect(screen.getByRole("complementary", { name: /Filing evidence preview/i })
      .querySelector("canvas")?.parentElement).not.toHaveClass("hidden"));
    expect(getPdf).toHaveBeenCalledWith({ url: `${baseUrl}/documents/acme_filing/file` });
    expect(screen.queryByTestId("pdf-bbox-highlight")).not.toBeInTheDocument();
    expect(screen.getByText(/Table of contents section jump/i)).toBeInTheDocument();
    expect(calls).not.toContainEqual({
      method: "GET", path: "/documents/acme_filing/pages/4", body: undefined,
    });

    await user.click(screen.getByRole("button", { name: /^Audit Log/i }));
    expect(screen.getByRole("heading", { name: "Previously audited filing" })).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Export JSON" }));
    expect(calls).toContainEqual({
      method: "GET", path: "/audit-logs/run_saved?format=json", body: undefined,
    });
    await user.click(screen.getByRole("button", { name: /^History/i }));
    expect(screen.getByText("Saved discussion")).toBeInTheDocument();

    await user.click(screen.getByRole("button", { name: /^Settings$/i }));
    act(() => screen.getByRole("combobox", { name: /Local Ollama Model/i }).focus());
    await user.keyboard("{Enter}");
    expect(screen.getByRole("option", { name: "llama3.2:3b" })).toBeInTheDocument();
    expect(screen.queryByRole("option", { name: /embed/i })).not.toBeInTheDocument();
  });

  it("creates a starter workspace when SQLite is empty and reports Ollama separately", async () => {
    const calls = stubLiveApi({ empty: true, llmReachable: false });
    const user = userEvent.setup();
    renderLiveWorkspace();

    expect(await screen.findByText("No documents in Default Workspace yet")).toBeInTheDocument();
    expect(screen.getByText("API online · Ollama offline")).toBeInTheDocument();
    expect(calls).toContainEqual({
      method: "POST", path: "/workspaces", body: {
        name: "Default Workspace", ticker: "MAIN",
        description: "Upload PDFs to start verified local auditing.",
        icon: "building", color: "obsidian",
      },
    });
    await user.click(screen.getByRole("button", { name: /^Settings$/i }));
    expect(screen.getByText(/Start Ollama/i)).toBeInTheDocument();
  });

  it("isolates unassigned legacy filings from empty workspaces and displays them in All Workspaces", async () => {
    const legacyDocument = {
      ...liveDocument,
      company: null,
      fiscal_year: null,
      workspace_id: null,
    };
    stubLiveApi({ empty: true, initialDocuments: [legacyDocument as unknown as DocumentRecord] });
    const user = userEvent.setup();
    renderLiveWorkspace();

    expect(await screen.findByText("No documents in Default Workspace yet")).toBeInTheDocument();
    expect(screen.queryByText("Acme Signed Report")).not.toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: /Switch company workspace/i }));
    await user.click(screen.getByRole("menuitem", { name: /All Workspaces/i }));
    expect(await screen.findByText("Acme Signed Report")).toBeInTheDocument();
  });

  it("does not show demo financial figures on a live cover with the same document ID", async () => {
    const document = { ...liveDocument, doc_id: "aapl_2023_10k" };
    getPdf.mockImplementationOnce(() => ({ promise: Promise.reject(new Error("PDF unavailable")) }));
    render(
      <PdfCoverPreview
        doc={document}
        displayName={document.filename}
        year={document.fiscal_year}
        docType={document.doc_type}
        backendOnline
      />,
    );
    await waitFor(() => expect(getPdf).toHaveBeenCalled());
    expect(screen.queryByText("$383,285")).not.toBeInTheDocument();
    expect(screen.getByText(document.company)).toBeInTheDocument();
  });

  it("loads the demo when health is unreachable", async () => {
    vi.stubGlobal("fetch", vi.fn().mockRejectedValue(new TypeError("Connection refused")));
    renderLiveWorkspace();

    expect(await screen.findByText("AAPL_FY2023_10K.pdf")).toBeInTheDocument();
    expect(screen.getByText("Offline demo · Local")).toBeInTheDocument();
    expect(fetch).toHaveBeenCalledTimes(1);
  });

  it("persists workspace and filing changes on the contract endpoints", async () => {
    let finishHealthRefresh!: () => void;
    const afterIngestHealth = new Promise<void>((resolve) => {
      finishHealthRefresh = resolve;
    });
    const calls = stubLiveApi({ afterIngestHealth });
    const user = userEvent.setup();
    renderLiveWorkspace();
    await screen.findByText("Acme Signed Report");

    await user.click(screen.getByRole("button", { name: /Switch company workspace/i }));
    await user.click(screen.getByRole("menuitem", { name: /Create workspace/i }));
    await user.click(screen.getByRole("button", { name: "Audit" }));
    await user.click(screen.getByRole("button", { name: "Emerald" }));
    await user.type(screen.getByLabelText(/Workspace name/i), "Fieldwork");
    await user.type(screen.getByLabelText(/Short code/i), "FIELD");
    await user.click(screen.getByRole("button", { name: /^Create workspace$/i }));
    expect(await screen.findByText("No documents in Fieldwork yet")).toBeInTheDocument();
    expect(calls).toContainEqual({
      method: "POST", path: "/workspaces",
      body: {
        name: "Fieldwork",
        ticker: "FIELD",
        description: "Custom workspace — upload any PDFs to start auditing.",
        icon: "scale",
        color: "emerald",
      },
    });

    await user.click(screen.getByRole("button", { name: /^Settings$/i }));
    const workspaceName = screen.getByLabelText(/Workspace name/i);
    await user.clear(workspaceName);
    await user.type(workspaceName, "Fieldwork 2026");
    await user.click(screen.getByRole("button", { name: "Cobalt" }));
    await user.click(screen.getByRole("button", { name: "Save changes" }));
    await waitFor(() => expect(screen.getByRole("button", { name: /Switch company workspace/i }))
      .toHaveTextContent("Fieldwork 2026"));
    expect(calls).toContainEqual({
      method: "PATCH", path: "/workspaces/ws_new",
      body: {
        name: "Fieldwork 2026",
        ticker: "FIELD",
        description: "Custom workspace — upload any PDFs to start auditing.",
        icon: "scale",
        color: "cobalt",
      },
    });

    await user.click(screen.getByRole("button", { name: "Upload PDF" }));
    const upload = screen.getByRole("dialog", { name: "Upload PDF" });
    await user.upload(within(upload).getByLabelText("Choose PDF file"),
      new File(["%PDF-1.4"], "fieldwork.pdf", { type: "application/pdf" }));
    const uploadName = within(upload).getByLabelText(/Display name/i);
    await user.clear(uploadName);
    await user.type(uploadName, "Fieldwork filing");
    await user.click(within(upload).getByRole("button", { name: "Upload PDF" }));
    try {
      await waitFor(() => expect(calls.filter((call) => call.path === "/health")).toHaveLength(2));
      expect(within(upload).getByRole("button", { name: /Uploading…/i })).toBeDisabled();
    } finally {
      await act(async () => finishHealthRefresh());
    }
    await waitFor(() => expect(upload).not.toBeInTheDocument());
    const uploadRequest = calls.find((call) => call.method === "POST" && call.path === "/documents/ingest");
    expect(uploadRequest?.body).toBeInstanceOf(FormData);
    const form = uploadRequest?.body as FormData;
    expect(form.get("workspace_id")).toBe("ws_new");
    expect(form.get("display_name")).toBe("Fieldwork filing");
    expect(form.get("company")).toBe("Fieldwork 2026");

    await user.click(screen.getByRole("button", { name: /^Filings/i }));
    await user.click(await screen.findByText("Fieldwork filing"));
    expect(screen.getByRole("button", { name: /Audited statements/i })).toBeInTheDocument();
    await user.click(screen.getByRole("tab", { name: /^Settings$/i }));
    const displayName = screen.getByLabelText(/Display name/i);
    await user.clear(displayName);
    await user.type(displayName, "Signed fieldwork filing");
    await user.click(screen.getByRole("button", { name: /Save metadata/i }));
    expect(await screen.findByRole("heading", { name: "Signed fieldwork filing" })).toBeInTheDocument();
    expect(calls).toContainEqual({
      method: "PATCH", path: "/documents/new_filing",
      body: { display_name: "Signed fieldwork filing", fiscal_year: 2025, doc_type: "other", workspace_id: "ws_new" },
    });
    act(() => screen.getByRole("combobox", { name: "Workspace" }).focus());
    await user.keyboard("{Enter}");
    await user.click(screen.getByRole("option", { name: "Acme Audits" }));
    await user.click(screen.getByRole("button", { name: /Save metadata/i }));
    await waitFor(() => expect(screen.queryByText("Signed fieldwork filing")).not.toBeInTheDocument());
    expect(calls).toContainEqual({
      method: "PATCH", path: "/documents/new_filing",
      body: {
        display_name: "Signed fieldwork filing", fiscal_year: 2025, doc_type: "other",
        workspace_id: "ws_acme",
      },
    });

    await user.click(screen.getByRole("button", { name: /Switch company workspace/i }));
    await user.click(screen.getByRole("menuitem", { name: /Acme Audits/i }));
    await user.click(screen.getByText("Signed fieldwork filing"));
    expect(screen.getByRole("button", { name: /Audited statements/i })).toBeInTheDocument();
    await user.click(screen.getByRole("tab", { name: /^Settings$/i }));
    await user.click(screen.getByRole("button", { name: /^Delete$/i }));
    const deleteDocDialog = screen.getByRole("alertdialog");
    expect(deleteDocDialog).toHaveTextContent(/Signed fieldwork filing/i);
    await user.click(within(deleteDocDialog).getByRole("button", { name: "Delete document" }));
    await waitFor(() => expect(screen.queryByText("Signed fieldwork filing")).not.toBeInTheDocument());
    expect(calls).toContainEqual({ method: "DELETE", path: "/documents/new_filing", body: undefined });

    await user.click(screen.getByRole("button", { name: /Switch company workspace/i }));
    await user.click(screen.getByRole("menuitem", { name: /Fieldwork 2026/i }));
    await user.click(screen.getByRole("button", { name: /^Settings$/i }));
    await user.click(screen.getByRole("button", { name: "Delete workspace" }));
    const confirmation = screen.getByRole("alertdialog");
    expect(confirmation).toHaveTextContent(/Indexed PDFs remain available/i);
    await user.click(within(confirmation).getByRole("button", { name: "Delete workspace" }));
    await waitFor(() => expect(screen.getByRole("button", { name: /Switch company workspace/i }))
      .toHaveTextContent("Acme Audits"));
    expect(calls).toContainEqual({ method: "DELETE", path: "/workspaces/ws_new", body: undefined });
  }, 15_000);

  it("persists both chat turns, scopes the query, opens evidence, and refreshes the audit log", async () => {
    const calls = stubLiveApi();
    const user = userEvent.setup();
    renderLiveWorkspace();
    await screen.findByText("Acme Signed Report");

    await user.click(screen.getByRole("button", { name: /^Settings$/i }));
    await user.click(screen.getByRole("switch", { name: /Strict Verification Mode/i }));
    await user.click(screen.getByRole("button", { name: /^New Chat$/i }));
    const question = "Where are the audited statements?";
    await user.type(screen.getByPlaceholderText(/Ask about indexed SEC filings in Acme Audits/i), `${question}{Enter}`);
    expect(await screen.findByText(/The statements are included in the filing/i)).toBeInTheDocument();
    expect(screen.getByRole("complementary", { name: /Filing evidence preview/i })).toBeInTheDocument();
    expect(calls).toContainEqual({
      method: "POST", path: "/query", body: {
        question, strict_mode: false, model: "qwen3:8b",
        filters: { workspace_id: "ws_acme", doc_ids: ["acme_filing"] },
      },
    });
    await waitFor(() => expect(calls.filter((call) => call.method === "POST" && call.path === "/threads"))
      .toEqual([
        expect.objectContaining({ body: expect.objectContaining({
          workspace_id: "ws_acme", messages: [expect.objectContaining({ role: "user", text: question })],
        }) }),
        expect.objectContaining({ body: expect.objectContaining({
          workspace_id: "ws_acme", messages: [
            expect.objectContaining({ role: "user" }),
            expect.objectContaining({ role: "assistant", origin: "live", response: liveResponse }),
          ],
        }) }),
      ]));
    await user.click(screen.getByRole("button", { name: /^Audit Log/i }));
    expect(screen.getByRole("heading", { name: question })).toBeInTheDocument();
  });

  it("saves thread names and stars across reloads and deletes the saved thread", async () => {
    const calls = stubLiveApi();
    const user = userEvent.setup();
    const { unmount } = renderLiveWorkspace();
    await screen.findByText("Acme Signed Report");
    await user.click(screen.getByRole("button", { name: /^History/i }));
    await user.click(screen.getByRole("button", { name: /Rename Saved discussion/i }));
    const rename = screen.getByDisplayValue("Saved discussion");
    await user.clear(rename);
    await user.type(rename, "Reviewed by partner");
    await user.click(screen.getByRole("button", { name: "Save conversation name" }));
    expect(await screen.findByText("Reviewed by partner")).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Star chat" }));
    await screen.findByRole("button", { name: "Unstar chat" });
    expect(calls).toContainEqual({
      method: "PATCH", path: "/threads/thread_saved", body: { title: "Reviewed by partner" },
    });
    expect(calls).toContainEqual({
      method: "PATCH", path: "/threads/thread_saved", body: { starred: true },
    });

    unmount();
    renderLiveWorkspace();
    await screen.findByText("Acme Signed Report");
    await user.click(screen.getByRole("button", { name: /^Starred/i }));
    expect(screen.getByText("Reviewed by partner")).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: /Delete thread Reviewed by partner/i }));
    const deleteDialog = screen.getByRole("alertdialog");
    expect(deleteDialog).toHaveTextContent(/Reviewed by partner/i);
    await user.click(within(deleteDialog).getByRole("button", { name: "Cancel" }));
    expect(screen.getByText("Reviewed by partner")).toBeInTheDocument();
    expect(calls.filter((c) => c.method === "DELETE")).toHaveLength(0);

    await user.click(screen.getByRole("button", { name: /Delete thread Reviewed by partner/i }));
    const confirmDialog = screen.getByRole("alertdialog");
    await user.click(within(confirmDialog).getByRole("button", { name: "Delete thread" }));
    await waitFor(() => expect(screen.queryByText("Reviewed by partner")).not.toBeInTheDocument());
    expect(calls).toContainEqual({
      method: "DELETE", path: "/threads/thread_saved", body: undefined,
    });
  });

  it("renders mixed-PDF deterministic overview and scopes to a single financial PDF when selected", async () => {
    const docFin24: DocumentRecord = {
      ...liveDocument,
      doc_id: "acme_2024_10k",
      filename: "ACME_FY2024_10K.pdf",
      display_name: "Acme FY2024 10-K",
      fiscal_year: 2024,
    };
    const docFin23: DocumentRecord = {
      ...liveDocument,
      doc_id: "acme_2023_10k",
      filename: "ACME_FY2023_10K.pdf",
      display_name: "Acme FY2023 10-K",
      fiscal_year: 2023,
    };
    const docHandbook: DocumentRecord = {
      ...liveDocument,
      doc_id: "acme_policy",
      filename: "ACME_Policy_Handbook.pdf",
      display_name: "Acme Policy Handbook",
      fiscal_year: 0,
      doc_type: "other",
    };

    const calls = stubLiveApi({
      initialDocuments: [docFin24, docFin23, docHandbook],
      overviewBuilder: (wsId, selectedDocId) => ({
        workspace_id: wsId,
        selected_doc_id: selectedDocId,
        total_documents: 3,
        financial_document_count: 2,
        general_document_count: 1,
        mode: "financial",
        documents_summary: [
          {
            doc_id: docFin24.doc_id,
            display_name: docFin24.display_name!,
            fiscal_year: 2024,
            has_financial_data: true,
            metrics_found: 4,
          },
          {
            doc_id: docFin23.doc_id,
            display_name: docFin23.display_name!,
            fiscal_year: 2023,
            has_financial_data: true,
            metrics_found: 4,
          },
          {
            doc_id: docHandbook.doc_id,
            display_name: docHandbook.display_name!,
            fiscal_year: 0,
            has_financial_data: false,
            metrics_found: 0,
          },
        ],
        kpis: [
          {
            id: "revenue",
            label: "Total Revenue",
            value: selectedDocId === "acme_2023_10k" ? "$95,000M" : "$112,000M",
            delta: selectedDocId === "acme_2023_10k" ? null : "+17.9%",
            delta_direction: selectedDocId === "acme_2023_10k" ? "flat" : "up",
            trend_note: selectedDocId === "acme_2023_10k" ? "Single period indexed" : "FY2024 vs FY2023",
            source_note: selectedDocId === "acme_2023_10k" ? "Acme FY2023 10-K · p. 4" : "Acme FY2024 10-K · p. 4",
            citation: liveResponse.citations[0],
          },
        ],
        chart_series: selectedDocId === "acme_2023_10k"
          ? [{
              period: "FY2023",
              revenue: 95000,
              net_income: 12000,
              gross_margin_pct: 41.2,
              source_label: "Acme FY2023 10-K · p. 4",
              citation: liveResponse.citations[0],
            }]
          : [
              {
                period: "FY2023",
                revenue: 95000,
                net_income: 12000,
                gross_margin_pct: 41.2,
                source_label: "Acme FY2023 10-K · p. 4",
                citation: liveResponse.citations[0],
              },
              {
                period: "FY2024",
                revenue: 112000,
                net_income: 15800,
                gross_margin_pct: 43.5,
                source_label: "Acme FY2024 10-K · p. 4",
                citation: liveResponse.citations[0],
              },
            ],
      }),
    });

    const user = userEvent.setup();
    renderLiveWorkspace();

    expect(await screen.findByText("$112,000M")).toBeInTheDocument();
    expect(screen.getByText(/2 of 3 PDFs have financial tables/i)).toBeInTheDocument();

    act(() => screen.getByRole("combobox", { name: /Filter overview by PDF/i }).focus());
    await user.keyboard("{Enter}");
    await user.click(screen.getByRole("option", { name: /Acme FY2023 10-K/i }));

    expect(await screen.findByText("$95,000M")).toBeInTheDocument();
    expect(screen.getByText("Single period")).toBeInTheDocument();
    expect(calls).toContainEqual({
      method: "GET",
      path: "/workspaces/ws_acme/overview?doc_id=acme_2023_10k",
      body: undefined,
    });

    // Test multi-PDF Chat Scope Picker: pick ONLY Acme Policy Handbook and ask a question
    await user.click(screen.getByRole("button", { name: /^New Chat$/i }));
    await user.click(screen.getByRole("button", { name: /Filter chat by PDF/i }));
    await user.click(screen.getByRole("menuitemcheckbox", { name: /Acme Policy Handbook/i }));
    await user.keyboard("{Escape}");
    expect(screen.getByText(/Searching only:/i)).toBeInTheDocument();

    const scopedPrompt = screen.getByPlaceholderText(/Ask about indexed SEC filings in Acme Audits/i);
    await user.type(scopedPrompt, "What is the retention policy?{Enter}");
    expect(await screen.findByText(/The statements are included in the filing/i)).toBeInTheDocument();
    expect(calls).toContainEqual({
      method: "POST",
      path: "/query",
      body: {
        question: "What is the retention policy?",
        strict_mode: true,
        model: "qwen3:8b",
        filters: { workspace_id: "ws_acme", doc_ids: ["acme_policy"] },
      },
    });
  });

  it("cancels an in-flight audit query via AbortController when clicking Stop", async () => {
    let capturedSignal: AbortSignal | null | undefined;
    stubLiveApi();
    const originalFetch = globalThis.fetch;
    vi.stubGlobal("fetch", vi.fn(async (url: string, init?: RequestInit) => {
      if ((init?.method ?? "GET") === "POST" && url.endsWith("/query")) {
        capturedSignal = init?.signal;
        return await new Promise<Response>((_, reject) => {
          init?.signal?.addEventListener("abort", () => {
            reject(new DOMException("The operation was aborted.", "AbortError"));
          });
        });
      }
      return originalFetch(url, init);
    }));

    const user = userEvent.setup();
    renderLiveWorkspace();
    await screen.findByText("Acme Signed Report");

    await user.click(screen.getByRole("button", { name: /^New Chat$/i }));
    const input = screen.getByPlaceholderText(/Ask about indexed SEC filings in Acme Audits/i);
    await user.type(input, "Analyze revenue trends{Enter}");

    const stopButton = await screen.findByRole("button", { name: /Stop audit query/i });
    await user.click(stopButton);

    await waitFor(() => expect(capturedSignal?.aborted).toBe(true));
    expect(await screen.findByRole("alert")).toHaveTextContent(/cancelled/i);
    expect(screen.getByRole("button", { name: /^Retry$/i })).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /Stop audit query/i })).not.toBeInTheDocument();
  });

  it("sends bounded conversation_history on follow-up turns and persists preferences to localStorage", async () => {
    const originalStorage = Object.getOwnPropertyDescriptor(window, "localStorage");
    if (!window.localStorage) {
      const store = new Map<string, string>();
      Object.defineProperty(window, "localStorage", {
        configurable: true,
        value: {
          getItem: (k: string) => store.get(k) ?? null,
          setItem: (k: string, v: string) => void store.set(k, v),
          removeItem: (k: string) => void store.delete(k),
          clear: () => store.clear(),
        },
      });
    }

    try {
      const queryBodies: Record<string, unknown>[] = [];
      stubLiveApi();
      const originalFetch = globalThis.fetch;
      let queryCount = 0;
      vi.stubGlobal("fetch", vi.fn(async (url: string, init?: RequestInit) => {
        if ((init?.method ?? "GET") === "POST" && url.endsWith("/query")) {
          queryBodies.push(JSON.parse(String(init?.body ?? "{}")));
          queryCount += 1;
          if (queryCount === 2) {
            return Response.json({
              ...liveResponse,
              run_id: "run_abstained",
              verdict: "ABSTAINED",
              answer: "Insufficient evidence.",
              abstention_reason: "Not disclosed.",
              citations: [],
              verification: { passed: false, checks: [] },
            });
          }
          return Response.json({
            ...liveResponse,
            run_id: `run_verified_${queryCount}`,
          });
        }
        return originalFetch(url, init);
      }));

      const user = userEvent.setup();
      const { unmount } = renderLiveWorkspace();
      await screen.findByText("Acme Signed Report");

      await user.click(screen.getByRole("button", { name: /^New Chat$/i }));
      const composer = screen.getByPlaceholderText(/Ask about indexed SEC filings in Acme Audits/i);
      await user.type(composer, "First question?{Enter}");
      expect(await screen.findByText(/The statements are included in the filing/i)).toBeInTheDocument();
      expect(queryBodies[0]).not.toHaveProperty("conversation_history");

      await user.type(
        screen.getByPlaceholderText(/Ask a follow-up audit question/i),
        "Unverifiable question?{Enter}",
      );
      expect(await screen.findByText(/Not disclosed/i)).toBeInTheDocument();
      expect(queryBodies[1].conversation_history).toEqual([
        { role: "user", content: "First question?" },
        { role: "assistant", content: liveResponse.answer },
      ]);

      await user.type(
        screen.getByPlaceholderText(/Ask a follow-up audit question/i),
        "Third question?{Enter}",
      );
      await waitFor(() => expect(queryBodies).toHaveLength(3));
      // Abstained turn (both user question and abstained answer) must NOT leak into conversation_history
      expect(queryBodies[2].conversation_history).toEqual([
        { role: "user", content: "First question?" },
        { role: "assistant", content: liveResponse.answer },
      ]);

      await user.click(screen.getByRole("button", { name: /^Settings$/i }));
      const strictSwitch = screen.getByRole("switch", { name: /Strict Verification Mode/i });
      await user.click(strictSwitch);
      expect(JSON.parse(window.localStorage.getItem("auditproof.preferences.v1") || "{}")).toMatchObject({
        strictMode: false,
      });

      unmount();
      renderLiveWorkspace();
      await screen.findByText("Acme Signed Report");
      await user.click(screen.getByRole("button", { name: /^Settings$/i }));
      expect(screen.getByRole("switch", { name: /Strict Verification Mode/i })).toHaveAttribute(
        "aria-checked",
        "false",
      );
    } finally {
      if (originalStorage) {
        Object.defineProperty(window, "localStorage", originalStorage);
      } else {
        delete (window as unknown as { localStorage?: Storage }).localStorage;
      }
    }
  });

  it("shows document breadcrumb when inspecting a PDF in Filings and returns to the grid on click", async () => {
    stubLiveApi();
    const user = userEvent.setup();
    renderLiveWorkspace();
    await screen.findByText("Acme Signed Report");

    await user.click(screen.getByRole("button", { name: /Search workspace/i }));
    const searchInput = screen.getByPlaceholderText(/Search workspaces, PDFs, sections, chats, or actions/i);
    await user.type(searchInput, "Acme Signed Report");
    await user.click(within(screen.getByRole("dialog")).getByText("Acme Signed Report"));

    const breadcrumb = screen.getByRole("navigation", { name: /breadcrumb/i });
    expect(within(breadcrumb).getByText("Filings")).toBeInTheDocument();
    expect(within(breadcrumb).getByText("Acme Signed Report")).toBeInTheDocument();

    await user.click(within(breadcrumb).getByRole("button", { name: "Filings" }));
    expect(screen.getByPlaceholderText(/Find documents/i)).toBeInTheDocument();
    expect(within(breadcrumb).queryByText("Acme Signed Report")).not.toBeInTheDocument();
  });
});
