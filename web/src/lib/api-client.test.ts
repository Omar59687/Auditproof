import { describe, expect, it, vi } from "vitest";
import {
  ApiRequestError,
  DEFAULT_API_BASE_URL,
  createWorkspaceApi,
  deleteDocumentApi,
  deleteThreadApi,
  deleteWorkspaceApi,
  fetchAuditLog,
  fetchAuditLogs,
  fetchDocuments,
  fetchHealth,
  fetchPageMetadata,
  fetchThreads,
  fetchTocNodes,
  fetchWorkspaceOverview,
  fetchWorkspaces,
  getDocumentFileUrl,
  ingestDocument,
  parseAnswerSegments,
  runAuditQuery,
  scaleBboxToPercent,
  simulateDemoQuery,
  updateDocumentApi,
  updateThreadApi,
  updateWorkspaceApi,
  upsertThreadApi,
} from "./api-client";
import { DEMO_DOCUMENTS, DEMO_HEALTH, DEMO_VERIFIED_RESPONSE } from "./fixtures";

describe("AuditProof API Contract Client", () => {
  it("calls GET /api/v1/health and returns documented HealthResponse", async () => {
    const fetchMock = vi.fn().mockResolvedValue(
      new Response(JSON.stringify(DEMO_HEALTH), {
        status: 200,
        headers: { "Content-Type": "application/json" },
      }),
    );

    const result = await fetchHealth(DEFAULT_API_BASE_URL, fetchMock);
    expect(fetchMock).toHaveBeenCalledWith(
      "http://localhost:8000/api/v1/health",
      expect.objectContaining({ method: "GET" }),
    );
    expect(result).toEqual({
      online: true,
      data: DEMO_HEALTH,
    });
  });

  it("calls GET /api/v1/documents and preserves legitimate empty live lists", async () => {
    const fetchMock = vi
      .fn()
      .mockResolvedValueOnce(
        new Response(JSON.stringify({ documents: DEMO_DOCUMENTS }), {
          status: 200,
          headers: { "Content-Type": "application/json" },
        }),
      )
      .mockResolvedValueOnce(
        new Response(JSON.stringify({ documents: [] }), {
          status: 200,
          headers: { "Content-Type": "application/json" },
        }),
      );

    const populated = await fetchDocuments(DEFAULT_API_BASE_URL, fetchMock);
    expect(populated.online).toBe(true);
    expect(populated.documents).toHaveLength(2);

    const empty = await fetchDocuments(DEFAULT_API_BASE_URL, fetchMock);
    expect(empty.online).toBe(true);
    expect(empty.documents).toEqual([]);
  });

  it("calls POST /api/v1/query with exact documented schema and throws on HTTP 500 instead of faking verified demo data", async () => {
    const fetchMock = vi
      .fn()
      .mockResolvedValueOnce(
        new Response(JSON.stringify(DEMO_VERIFIED_RESPONSE), {
          status: 200,
          headers: { "Content-Type": "application/json" },
        }),
      )
      .mockResolvedValueOnce(
        new Response(JSON.stringify({ detail: "Internal verification error" }), {
          status: 500,
          headers: { "Content-Type": "application/json" },
        }),
      );

    const payload = {
      question: "What was Apple's YoY total net sales growth in FY2023 compared to FY2022?",
      filters: {
        company: "Apple Inc.",
        fiscal_years: [2022, 2023],
        doc_ids: [],
      },
      strict_mode: true,
    };

    const result = await runAuditQuery(payload, DEFAULT_API_BASE_URL, fetchMock);
    expect(fetchMock).toHaveBeenCalledWith(
      "http://localhost:8000/api/v1/query",
      expect.objectContaining({
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(payload),
      }),
    );
    expect(result.response.verdict).toBe("VERIFIED");

    await expect(
      runAuditQuery(
        {
          question: "What was Microsoft FY2024 cloud revenue?",
          filters: { company: "Microsoft", fiscal_years: [2024], doc_ids: [] },
          strict_mode: true,
        },
        DEFAULT_API_BASE_URL,
        fetchMock,
      ),
    ).rejects.toThrow(ApiRequestError);
  });

  it("restricts simulateDemoQuery strictly to explicit sample prompts and abstains for arbitrary questions", () => {
    const arbitrary = simulateDemoQuery({
      question: "What were Apple's FY2023 product net sales?",
      filters: { company: "Apple Inc.", fiscal_years: [2023], doc_ids: [] },
      strict_mode: true,
    });
    expect(arbitrary.verdict).toBe("ABSTAINED");
    expect(arbitrary.citations).toEqual([]);

    const wrongCompany = simulateDemoQuery({
      question: "How did Apple's total net sales change from FY2022 to FY2023?",
      filters: { company: "Microsoft", fiscal_years: [2023], doc_ids: [] },
      strict_mode: true,
    });
    expect(wrongCompany.verdict).toBe("ABSTAINED");

    const explicitSample = simulateDemoQuery({
      question: "How did Apple's total net sales change from FY2022 to FY2023?",
      filters: { company: "Apple Inc.", fiscal_years: [2022, 2023], doc_ids: [] },
      strict_mode: true,
    });
    expect(explicitSample.verdict).toBe("VERIFIED");
  });

  it("calls POST /api/v1/documents/ingest with exact contract fields and surfaces HTTP 422 validation errors", async () => {
    const ingestReply = {
      doc_id: "aapl_2024_10k",
      filename: "AAPL_FY2024_10K.pdf",
      company: "Apple Inc.",
      fiscal_year: 2024,
      doc_type: "10-K",
      page_count: 84,
      stats: {
        text_chunks: 220,
        tables_extracted: 40,
        ocr_pages: 0,
        chart_vlm_crops: 3,
        toc_nodes: 28,
        ingest_ms: 4100,
      },
    };
    const fetchMock = vi
      .fn()
      .mockResolvedValueOnce(
        new Response(JSON.stringify(ingestReply), {
          status: 201,
          headers: { "Content-Type": "application/json" },
        }),
      )
      .mockResolvedValueOnce(
        new Response(JSON.stringify({ detail: "Only valid PDF files are accepted." }), {
          status: 422,
          headers: { "Content-Type": "application/json" },
        }),
      );

    const file = new File(["%PDF-1.7 mock"], "AAPL_FY2024_10K.pdf", {
      type: "application/pdf",
    });

    const result = await ingestDocument(
      { file, company: "Apple Inc.", fiscal_year: 2024, doc_type: "10-K" },
      DEFAULT_API_BASE_URL,
      fetchMock,
    );

    const sentBody = fetchMock.mock.calls[0][1].body as FormData;
    expect(Array.from(sentBody.keys()).sort()).toEqual([
      "company",
      "doc_type",
      "file",
      "fiscal_year",
    ]);
    expect(result.doc_id).toBe("aapl_2024_10k");

    const fakePdf = new File(["plain text"], "fake.pdf", {
      type: "application/pdf",
    });
    await expect(
      ingestDocument({ file: fakePdf }, DEFAULT_API_BASE_URL, fetchMock),
    ).rejects.toMatchObject({
      status: 422,
      message: "Only valid PDF files are accepted.",
    });
  });

  it("builds file URL, returns honest page metadata failure without fabricating dimensions, and fetches audit logs", async () => {
    expect(getDocumentFileUrl("aapl_2023_10k")).toBe(
      "http://localhost:8000/api/v1/documents/aapl_2023_10k/file",
    );

    const pageReply = {
      doc_id: "aapl_2023_10k",
      page: 31,
      page_width: 612.0,
      page_height: 792.0,
      blocks: [],
    };
    const fetchMock = vi
      .fn()
      .mockResolvedValueOnce(new Response(JSON.stringify(pageReply), { status: 200 }))
      .mockResolvedValueOnce(new Response(JSON.stringify({ detail: "Not found" }), { status: 404 }))
      .mockResolvedValueOnce(new Response("# Audit Log", { status: 200 }));

    const meta = await fetchPageMetadata("aapl_2023_10k", 31, DEFAULT_API_BASE_URL, fetchMock);
    expect(meta.ok).toBe(true);
    expect(meta.data?.page_width).toBe(612.0);

    const missing = await fetchPageMetadata("aapl_2023_10k", 999, DEFAULT_API_BASE_URL, fetchMock);
    expect(missing.ok).toBe(false);
    expect(missing.data).toBeUndefined();

    const md = await fetchAuditLog("run_20261225_001", "markdown", DEFAULT_API_BASE_URL, fetchMock);
    expect(md).toContain("# Audit Log");
  });

  it("parses multiple inline [cit_1] [cit_2] markers preserving exact positions", () => {
    const segments = parseAnswerSegments(
      "Products revenue was $298,085M [cit_1] while Services reached $85,200M [cit_2].",
      [
        DEMO_VERIFIED_RESPONSE.citations[0],
        { ...DEMO_VERIFIED_RESPONSE.citations[0], citation_id: "cit_2", page: 32 },
      ],
    );
    expect(segments).toHaveLength(5);
    expect(segments[1]).toMatchObject({ type: "citation", citationId: "cit_1" });
    expect(segments[3]).toMatchObject({ type: "citation", citationId: "cit_2" });
  });

  it("scales PDF bbox coordinates into accurate viewport percentages", () => {
    const rect = scaleBboxToPercent([72, 198, 540, 277.2], 612, 792);
    expect(rect.leftPct).toBeCloseTo(11.76, 1);
    expect(rect.topPct).toBeCloseTo(25.0, 1);
    expect(rect.widthPct).toBeCloseTo(76.47, 1);
    expect(rect.heightPct).toBeCloseTo(10.0, 1);
  });

  it("honors strict_mode: false, filters.workspace_id, and model in POST /api/v1/query", async () => {
    const fetchMock = vi
      .fn()
      .mockResolvedValueOnce(
        new Response(JSON.stringify(DEMO_VERIFIED_RESPONSE), {
          status: 200,
          headers: { "Content-Type": "application/json" },
        }),
      )
      .mockResolvedValueOnce(
        new Response(JSON.stringify(DEMO_VERIFIED_RESPONSE), {
          status: 200,
          headers: { "Content-Type": "application/json" },
        }),
      );

    await runAuditQuery(
      {
        question: "Summarize revenue drivers",
        filters: {
          company: "Apple Inc.",
          fiscal_years: [2023],
          doc_ids: [],
          workspace_id: "ws_apple",
        },
        strict_mode: false,
        model: "  qwen3:8b  ",
      },
      DEFAULT_API_BASE_URL,
      fetchMock,
    );

    expect(JSON.parse(fetchMock.mock.calls[0][1].body as string)).toEqual({
      question: "Summarize revenue drivers",
      filters: {
        company: "Apple Inc.",
        fiscal_years: [2023],
        doc_ids: [],
        workspace_id: "ws_apple",
      },
      strict_mode: false,
      model: "qwen3:8b",
    });

    await runAuditQuery(
      {
        question: "Summarize revenue drivers",
        filters: { doc_ids: [] },
        strict_mode: false,
        model: "   ",
      },
      DEFAULT_API_BASE_URL,
      fetchMock,
    );

    expect(JSON.parse(fetchMock.mock.calls[1][1].body as string)).toEqual({
      question: "Summarize revenue drivers",
      filters: { doc_ids: [] },
      strict_mode: false,
    });
  });

  it("appends optional workspace_id and display_name to ingest FormData and scopes GET /documents", async () => {
    const ingestReply = {
      doc_id: "aapl_2024_10k",
      filename: "AAPL_FY2024_10K.pdf",
      display_name: "Apple FY24 Audited 10-K",
      workspace_id: "ws_apple",
      company: "Apple Inc.",
      fiscal_year: 2024,
      doc_type: "10-K",
      page_count: 84,
      stats: {
        text_chunks: 220,
        tables_extracted: 40,
        ocr_pages: 0,
        chart_vlm_crops: 3,
        toc_nodes: 28,
        ingest_ms: 4100,
      },
    };
    const fetchMock = vi
      .fn()
      .mockResolvedValueOnce(new Response(JSON.stringify(ingestReply), { status: 201 }))
      .mockResolvedValueOnce(
        new Response(JSON.stringify({ documents: DEMO_DOCUMENTS }), { status: 200 }),
      );

    const file = new File(["%PDF-1.7 mock"], "AAPL_FY2024_10K.pdf", {
      type: "application/pdf",
    });
    const ingested = await ingestDocument(
      {
        file,
        company: "Apple Inc.",
        fiscal_year: 2024,
        doc_type: "10-K",
        workspace_id: "ws_apple",
        display_name: "Apple FY24 Audited 10-K",
      },
      DEFAULT_API_BASE_URL,
      fetchMock,
    );

    const sentBody = fetchMock.mock.calls[0][1].body as FormData;
    expect(sentBody.get("workspace_id")).toBe("ws_apple");
    expect(sentBody.get("display_name")).toBe("Apple FY24 Audited 10-K");
    expect(ingested.display_name).toBe("Apple FY24 Audited 10-K");
    expect(ingested.workspace_id).toBe("ws_apple");

    await fetchDocuments(DEFAULT_API_BASE_URL, fetchMock, "ws_apple");
    expect(fetchMock).toHaveBeenLastCalledWith(
      "http://localhost:8000/api/v1/documents?workspace_id=ws_apple",
      expect.objectContaining({ method: "GET" }),
    );
  });

  it("supports Workspaces CRUD and surfaces ApiRequestError on failures", async () => {
    const workspace = {
      workspace_id: "ws_tesla",
      name: "Tesla Inc.",
      ticker: "TSLA",
      description: "Annual filings",
      icon: "cpu",
      color: "cobalt",
      created_at: "2026-12-25T12:00:00Z",
      document_count: 0,
    };
    const updated = {
      ...workspace,
      description: "Updated filings",
      icon: "chart",
      color: "emerald",
    };

    const fetchMock = vi
      .fn()
      .mockResolvedValueOnce(
        new Response(JSON.stringify({ workspaces: [workspace] }), { status: 200 }),
      )
      .mockResolvedValueOnce(new Response(JSON.stringify(workspace), { status: 201 }))
      .mockResolvedValueOnce(new Response(JSON.stringify(updated), { status: 200 }))
      .mockResolvedValueOnce(
        new Response(JSON.stringify({ deleted: true, workspace_id: "ws_tesla" }), {
          status: 200,
        }),
      )
      .mockResolvedValueOnce(
        new Response(JSON.stringify({ detail: "Workspace not found" }), { status: 404 }),
      );

    const list = await fetchWorkspaces(DEFAULT_API_BASE_URL, fetchMock);
    expect(list).toEqual([workspace]);
    expect(fetchMock).toHaveBeenNthCalledWith(
      1,
      "http://localhost:8000/api/v1/workspaces",
      expect.objectContaining({ method: "GET" }),
    );

    const created = await createWorkspaceApi(
      {
        name: "Tesla Inc.",
        ticker: "TSLA",
        description: "Annual filings",
        icon: "cpu",
        color: "cobalt",
      },
      DEFAULT_API_BASE_URL,
      fetchMock,
    );
    expect(created).toEqual(workspace);
    expect(fetchMock).toHaveBeenNthCalledWith(
      2,
      "http://localhost:8000/api/v1/workspaces",
      expect.objectContaining({
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          name: "Tesla Inc.",
          ticker: "TSLA",
          description: "Annual filings",
          icon: "cpu",
          color: "cobalt",
        }),
      }),
    );

    const patched = await updateWorkspaceApi(
      "ws_tesla",
      { description: "Updated filings", icon: "chart", color: "emerald" },
      DEFAULT_API_BASE_URL,
      fetchMock,
    );
    expect(patched).toEqual(updated);
    expect(fetchMock).toHaveBeenNthCalledWith(
      3,
      "http://localhost:8000/api/v1/workspaces/ws_tesla",
      expect.objectContaining({
        method: "PATCH",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          description: "Updated filings",
          icon: "chart",
          color: "emerald",
        }),
      }),
    );

    const deleted = await deleteWorkspaceApi("ws_tesla", DEFAULT_API_BASE_URL, fetchMock);
    expect(deleted).toEqual({ deleted: true, workspace_id: "ws_tesla" });
    expect(fetchMock).toHaveBeenNthCalledWith(
      4,
      "http://localhost:8000/api/v1/workspaces/ws_tesla",
      expect.objectContaining({ method: "DELETE" }),
    );

    await expect(
      deleteWorkspaceApi("ws_missing", DEFAULT_API_BASE_URL, fetchMock),
    ).rejects.toMatchObject({
      status: 404,
      message: "Workspace not found",
    });
  });

  it("supports document PATCH and DELETE and propagates HTTP and network errors", async () => {
    const updatedDoc = {
      ...DEMO_DOCUMENTS[0],
      display_name: "Apple FY23 Audited 10-K",
      workspace_id: "ws_apple",
    };

    const fetchMock = vi
      .fn()
      .mockResolvedValueOnce(new Response(JSON.stringify(updatedDoc), { status: 200 }))
      .mockResolvedValueOnce(
        new Response(JSON.stringify({ deleted: true, doc_id: "aapl_2023_10k" }), {
          status: 200,
        }),
      )
      .mockResolvedValueOnce(
        new Response(JSON.stringify({ detail: "Document not found" }), { status: 404 }),
      )
      .mockRejectedValueOnce(new TypeError("Failed to fetch"));

    const patched = await updateDocumentApi(
      "aapl_2023_10k",
      { display_name: "Apple FY23 Audited 10-K", workspace_id: "ws_apple" },
      DEFAULT_API_BASE_URL,
      fetchMock,
    );
    expect(patched).toEqual(updatedDoc);
    expect(fetchMock).toHaveBeenNthCalledWith(
      1,
      "http://localhost:8000/api/v1/documents/aapl_2023_10k",
      expect.objectContaining({
        method: "PATCH",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          display_name: "Apple FY23 Audited 10-K",
          workspace_id: "ws_apple",
        }),
      }),
    );

    const deleted = await deleteDocumentApi(
      "aapl_2023_10k",
      DEFAULT_API_BASE_URL,
      fetchMock,
    );
    expect(deleted).toEqual({ deleted: true, doc_id: "aapl_2023_10k" });
    expect(fetchMock).toHaveBeenNthCalledWith(
      2,
      "http://localhost:8000/api/v1/documents/aapl_2023_10k",
      expect.objectContaining({ method: "DELETE" }),
    );

    await expect(
      updateDocumentApi("missing_doc", { display_name: "Nope" }, DEFAULT_API_BASE_URL, fetchMock),
    ).rejects.toMatchObject({
      status: 404,
      message: "Document not found",
    });

    await expect(
      deleteDocumentApi("aapl_2023_10k", DEFAULT_API_BASE_URL, fetchMock),
    ).rejects.toThrow(ApiRequestError);
  });

  it("fetches TOC nodes, audit logs, and performs Threads CRUD", async () => {
    const tocNode = {
      node_id: "toc_1",
      doc_id: "aapl_2023_10k",
      filename: "AAPL_FY2023_10K.pdf",
      company: "Apple Inc.",
      fiscal_year: 2023,
      parent_id: null,
      title: "Item 8. Financial Statements",
      level: 1,
      start_page: 31,
      end_page: 62,
      summary: "Consolidated financial statements and notes",
      chunk_count: 24,
    };
    const auditLog = {
      run_id: "run_20261225_001",
      created_at: "2026-12-25T12:05:00Z",
      question: "What was Apple's FY2023 revenue?",
      filters: { workspace_id: "ws_apple" },
      verdict: "VERIFIED" as const,
      response: DEMO_VERIFIED_RESPONSE,
      latency_ms: 3420,
    };
    const thread = {
      thread_id: "thr_1",
      workspace_id: "ws_apple",
      title: "FY23 Revenue Review",
      scope_label: "Apple FY23",
      company: "Apple Inc.",
      starred: false,
      updated_at: "2026-12-25T12:10:00Z",
      messages: [{ role: "user", content: "Check FY23 net sales" }],
    };
    const patchedThread = { ...thread, starred: true, title: "FY23 Revenue (Pinned)" };

    const fetchMock = vi
      .fn()
      .mockResolvedValueOnce(
        new Response(JSON.stringify({ toc_nodes: [tocNode] }), { status: 200 }),
      )
      .mockResolvedValueOnce(
        new Response(JSON.stringify({ audit_logs: [auditLog] }), { status: 200 }),
      )
      .mockResolvedValueOnce(
        new Response(JSON.stringify({ threads: [thread] }), { status: 200 }),
      )
      .mockResolvedValueOnce(new Response(JSON.stringify(thread), { status: 201 }))
      .mockResolvedValueOnce(new Response(JSON.stringify(patchedThread), { status: 200 }))
      .mockResolvedValueOnce(
        new Response(JSON.stringify({ deleted: true, thread_id: "thr_1" }), { status: 200 }),
      )
      .mockResolvedValueOnce(
        new Response(JSON.stringify({ detail: "Thread not found" }), { status: 404 }),
      );

    const nodes = await fetchTocNodes("ws_apple", DEFAULT_API_BASE_URL, fetchMock);
    expect(nodes).toEqual([tocNode]);
    expect(fetchMock).toHaveBeenNthCalledWith(
      1,
      "http://localhost:8000/api/v1/toc?workspace_id=ws_apple",
      expect.objectContaining({ method: "GET" }),
    );

    const logs = await fetchAuditLogs(
      { workspaceId: "ws_apple", verdict: "VERIFIED", limit: 25 },
      DEFAULT_API_BASE_URL,
      fetchMock,
    );
    expect(logs).toEqual([auditLog]);
    expect(fetchMock).toHaveBeenNthCalledWith(
      2,
      "http://localhost:8000/api/v1/audit-logs?workspace_id=ws_apple&verdict=VERIFIED&limit=25",
      expect.objectContaining({ method: "GET" }),
    );

    const threads = await fetchThreads("ws_apple", DEFAULT_API_BASE_URL, fetchMock);
    expect(threads).toEqual([thread]);
    expect(fetchMock).toHaveBeenNthCalledWith(
      3,
      "http://localhost:8000/api/v1/threads?workspace_id=ws_apple",
      expect.objectContaining({ method: "GET" }),
    );

    const upserted = await upsertThreadApi(thread, DEFAULT_API_BASE_URL, fetchMock);
    expect(upserted).toEqual(thread);
    expect(fetchMock).toHaveBeenNthCalledWith(
      4,
      "http://localhost:8000/api/v1/threads",
      expect.objectContaining({
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(thread),
      }),
    );

    const updated = await updateThreadApi(
      "thr_1",
      { starred: true, title: "FY23 Revenue (Pinned)" },
      DEFAULT_API_BASE_URL,
      fetchMock,
    );
    expect(updated).toEqual(patchedThread);
    expect(fetchMock).toHaveBeenNthCalledWith(
      5,
      "http://localhost:8000/api/v1/threads/thr_1",
      expect.objectContaining({
        method: "PATCH",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ starred: true, title: "FY23 Revenue (Pinned)" }),
      }),
    );

    const deleted = await deleteThreadApi("thr_1", DEFAULT_API_BASE_URL, fetchMock);
    expect(deleted).toEqual({ deleted: true, thread_id: "thr_1" });
    expect(fetchMock).toHaveBeenNthCalledWith(
      6,
      "http://localhost:8000/api/v1/threads/thr_1",
      expect.objectContaining({ method: "DELETE" }),
    );

    await expect(
      updateThreadApi("missing", { starred: true }, DEFAULT_API_BASE_URL, fetchMock),
    ).rejects.toMatchObject({
      status: 404,
      message: "Thread not found",
    });
  });

  it("fetches workspace and global overview with optional doc_id and returns null on errors", async () => {
    const overviewPayload = {
      workspace_id: "ws_apple",
      selected_doc_id: "aapl_2023_10k",
      total_documents: 3,
      financial_document_count: 2,
      general_document_count: 1,
      mode: "financial" as const,
      documents_summary: [
        {
          doc_id: "aapl_2023_10k",
          display_name: "AAPL_FY2023_10K.pdf",
          fiscal_year: 2023,
          has_financial_data: true,
          metrics_found: 4,
        },
      ],
      kpis: [
        {
          id: "revenue",
          label: "Total Revenue",
          value: "$383,285M",
          delta: null,
          delta_direction: "flat" as const,
          trend_note: "Single period (2023)",
          source_note: "AAPL_FY2023_10K.pdf · p. 31",
          citation: DEMO_VERIFIED_RESPONSE.citations[0],
        },
      ],
      chart_series: [
        {
          period: "2023",
          revenue: 383285,
          net_income: 96995,
          gross_margin_pct: 44.1,
          source_label: "AAPL_FY2023_10K.pdf · p. 31",
          citation: DEMO_VERIFIED_RESPONSE.citations[0],
        },
      ],
    };

    const fetchMock = vi
      .fn()
      .mockResolvedValueOnce(new Response(JSON.stringify(overviewPayload), { status: 200 }))
      .mockResolvedValueOnce(
        new Response(JSON.stringify({ ...overviewPayload, workspace_id: null, selected_doc_id: null }), {
          status: 200,
        }),
      )
      .mockResolvedValueOnce(new Response(JSON.stringify({ detail: "Not found" }), { status: 404 }))
      .mockRejectedValueOnce(new TypeError("Failed to fetch"));

    const wsOverview = await fetchWorkspaceOverview(
      "ws_apple",
      { docId: "aapl_2023_10k" },
      DEFAULT_API_BASE_URL,
      fetchMock,
    );
    expect(wsOverview).toEqual(overviewPayload);
    expect(fetchMock).toHaveBeenNthCalledWith(
      1,
      "http://localhost:8000/api/v1/workspaces/ws_apple/overview?doc_id=aapl_2023_10k",
      expect.objectContaining({ method: "GET" }),
    );

    const globalOverview = await fetchWorkspaceOverview(
      "all",
      {},
      DEFAULT_API_BASE_URL,
      fetchMock,
    );
    expect(globalOverview?.mode).toBe("financial");
    expect(fetchMock).toHaveBeenNthCalledWith(
      2,
      "http://localhost:8000/api/v1/overview",
      expect.objectContaining({ method: "GET" }),
    );

    const notFound = await fetchWorkspaceOverview(
      "ws_missing",
      undefined,
      DEFAULT_API_BASE_URL,
      fetchMock,
    );
    expect(notFound).toBeNull();

    const networkError = await fetchWorkspaceOverview(
      "all",
      { docId: "doc_1" },
      DEFAULT_API_BASE_URL,
      fetchMock,
    );
    expect(networkError).toBeNull();
    expect(fetchMock).toHaveBeenNthCalledWith(
      4,
      "http://localhost:8000/api/v1/overview?doc_id=doc_1",
      expect.objectContaining({ method: "GET" }),
    );
  });

  it("serializes trimmed non-empty conversation_history capped to last 6 turns and omits empty history", async () => {
    const fetchMock = vi
      .fn()
      .mockResolvedValueOnce(
        new Response(JSON.stringify(DEMO_VERIFIED_RESPONSE), {
          status: 200,
          headers: { "Content-Type": "application/json" },
        }),
      )
      .mockResolvedValueOnce(
        new Response(JSON.stringify(DEMO_VERIFIED_RESPONSE), {
          status: 200,
          headers: { "Content-Type": "application/json" },
        }),
      );

    await runAuditQuery(
      {
        question: "What about Services?",
        filters: { doc_ids: ["aapl_2023_10k"] },
        strict_mode: true,
        conversation_history: [
          { role: "user", content: "Turn 1" },
          { role: "assistant", content: "   " },
          { role: "system" as "user", content: "Ignore invalid role" },
          { role: "assistant", content: "Turn 2" },
          { role: "user", content: "Turn 3" },
          { role: "assistant", content: "Turn 4" },
          { role: "user", content: "Turn 5" },
          { role: "assistant", content: "Turn 6" },
          { role: "user", content: "  Turn 7  " },
          { role: "assistant", content: "  Turn 8  " },
        ],
      },
      DEFAULT_API_BASE_URL,
      fetchMock,
    );

    const firstBody = JSON.parse(fetchMock.mock.calls[0][1].body as string);
    expect(firstBody.conversation_history).toEqual([
      { role: "user", content: "Turn 3" },
      { role: "assistant", content: "Turn 4" },
      { role: "user", content: "Turn 5" },
      { role: "assistant", content: "Turn 6" },
      { role: "user", content: "Turn 7" },
      { role: "assistant", content: "Turn 8" },
    ]);

    await runAuditQuery(
      {
        question: "Fresh question",
        filters: { doc_ids: ["aapl_2023_10k"] },
        strict_mode: true,
        conversation_history: [{ role: "user", content: "   " }],
      },
      DEFAULT_API_BASE_URL,
      fetchMock,
    );

    const secondBody = JSON.parse(fetchMock.mock.calls[1][1].body as string);
    expect(secondBody).not.toHaveProperty("conversation_history");
  });

  it("forwards AbortSignal to fetchImpl and rethrows AbortError without wrapping as ApiRequestError", async () => {
    const controller = new AbortController();
    const abortErr = new DOMException("The operation was aborted.", "AbortError");
    const fetchMock = vi.fn().mockRejectedValueOnce(abortErr);

    await expect(
      runAuditQuery(
        {
          question: "Long query",
          filters: { doc_ids: [] },
          strict_mode: true,
        },
        DEFAULT_API_BASE_URL,
        fetchMock,
        controller.signal,
      ),
    ).rejects.toMatchObject({ name: "AbortError" });

    expect(fetchMock).toHaveBeenCalledWith(
      "http://localhost:8000/api/v1/query",
      expect.objectContaining({
        method: "POST",
        signal: controller.signal,
      }),
    );
  });
});
