import type {
  AuditLogFormat,
  AuditLogRecord,
  AuditLogsListResponse,
  Citation,
  ConversationTurn,
  DocType,
  DocumentRecord,
  DocumentUpdateInput,
  DocumentsListResponse,
  HealthResponse,
  IngestResponse,
  PageMetadataResponse,
  QueryRequest,
  QueryResponse,
  ThreadRecord,
  ThreadsListResponse,
  TocListResponse,
  TocNodeRecord,
  Verdict,
  WorkspaceCreateInput,
  WorkspaceOverviewResponse,
  WorkspaceRecord,
  WorkspaceUpdateInput,
  WorkspacesListResponse,
} from "./api-types";
import {
  DEMO_ABSTAINED_RESPONSE,
  DEMO_CHART_INFERRED_RESPONSE,
  DEMO_HEALTH,
  DEMO_VERIFIED_RESPONSE,
} from "./fixtures";

export const DEFAULT_API_BASE_URL =
  process.env.NEXT_PUBLIC_AUDITPROOF_API_URL?.replace(/\/+$/, "") ||
  "http://localhost:8000/api/v1";

type FetchLike = typeof fetch;

export class ApiRequestError extends Error {
  status: number | null;

  constructor(message: string, status: number | null = null) {
    super(message);
    this.name = "ApiRequestError";
    this.status = status;
  }
}

export interface HealthCheckResult {
  online: boolean;
  data: HealthResponse;
  error?: string;
}

export interface DocumentsFetchResult {
  online: boolean;
  documents: DocumentRecord[];
  error?: string;
}

export interface PageMetadataResult {
  ok: boolean;
  data?: PageMetadataResponse;
  error?: string;
}

export interface QueryExecutionResult {
  online: boolean;
  response: QueryResponse;
}

export type AnswerSegment =
  | { type: "text"; content: string }
  | { type: "citation"; citationId: string; citation?: Citation };

export interface ScaledBbox {
  leftPct: number;
  topPct: number;
  widthPct: number;
  heightPct: number;
}

function buildUrl(baseUrl: string, path: string): string {
  return `${baseUrl.replace(/\/+$/, "")}${path.startsWith("/") ? path : `/${path}`}`;
}

async function extractErrorDetail(res: Response, fallback: string): Promise<string> {
  try {
    const body = (await res.json()) as { detail?: unknown };
    if (typeof body.detail === "string" && body.detail.trim()) {
      return body.detail;
    }
    if (Array.isArray(body.detail) && body.detail.length > 0) {
      const first = body.detail[0] as { msg?: string };
      if (first?.msg) return first.msg;
    }
  } catch {
    // non-JSON response body
  }
  return `${fallback} (HTTP ${res.status})`;
}

async function requestJson<T>(
  url: string,
  init: RequestInit,
  fallbackError: string,
  fetchImpl: FetchLike,
): Promise<T> {
  let res: Response;
  try {
    res = await fetchImpl(url, init);
  } catch (err) {
    throw new ApiRequestError(
      err instanceof Error ? `${fallbackError} (${err.message})` : fallbackError,
      null,
    );
  }

  if (!res.ok) {
    throw new ApiRequestError(
      await extractErrorDetail(res, fallbackError),
      res.status,
    );
  }

  return (await res.json()) as T;
}

export function getDocumentFileUrl(
  docId: string,
  baseUrl: string = DEFAULT_API_BASE_URL,
): string {
  return buildUrl(baseUrl, `/documents/${encodeURIComponent(docId)}/file`);
}

export async function fetchHealth(
  baseUrl: string = DEFAULT_API_BASE_URL,
  fetchImpl: FetchLike = fetch,
): Promise<HealthCheckResult> {
  try {
    const res = await fetchImpl(buildUrl(baseUrl, "/health"), {
      method: "GET",
      headers: { Accept: "application/json" },
    });
    if (!res.ok) {
      throw new ApiRequestError(
        await extractErrorDetail(res, "Health check failed"),
        res.status,
      );
    }
    const data = (await res.json()) as HealthResponse;
    return { online: true, data };
  } catch (err) {
    return {
      online: false,
      data: DEMO_HEALTH,
      error: err instanceof Error ? err.message : "Backend unreachable",
    };
  }
}

export async function fetchDocuments(
  baseUrl: string = DEFAULT_API_BASE_URL,
  fetchImpl: FetchLike = fetch,
  workspaceId?: string,
): Promise<DocumentsFetchResult> {
  const query =
    workspaceId && workspaceId.trim().length > 0
      ? `?workspace_id=${encodeURIComponent(workspaceId.trim())}`
      : "";
  try {
    const res = await fetchImpl(buildUrl(baseUrl, `/documents${query}`), {
      method: "GET",
      headers: { Accept: "application/json" },
    });
    if (!res.ok) {
      return {
        online: false,
        documents: [],
        error: await extractErrorDetail(res, "Failed to load documents"),
      };
    }
    const body = (await res.json()) as DocumentsListResponse;
    return { online: true, documents: body.documents ?? [] };
  } catch (err) {
    return {
      online: false,
      documents: [],
      error: err instanceof Error ? err.message : "Failed to load documents",
    };
  }
}

export interface IngestDocumentInput {
  file: File;
  company?: string;
  fiscal_year?: number;
  doc_type?: DocType;
  workspace_id?: string;
  display_name?: string;
}

export async function ingestDocument(
  input: IngestDocumentInput,
  baseUrl: string = DEFAULT_API_BASE_URL,
  fetchImpl: FetchLike = fetch,
): Promise<IngestResponse> {
  const formData = new FormData();
  formData.append("file", input.file);
  if (input.company && input.company.trim().length > 0) {
    formData.append("company", input.company.trim());
  }
  if (typeof input.fiscal_year === "number" && Number.isFinite(input.fiscal_year)) {
    formData.append("fiscal_year", String(input.fiscal_year));
  }
  formData.append("doc_type", input.doc_type ?? "10-K");
  if (input.workspace_id && input.workspace_id.trim().length > 0) {
    formData.append("workspace_id", input.workspace_id.trim());
  }
  if (input.display_name && input.display_name.trim().length > 0) {
    formData.append("display_name", input.display_name.trim());
  }

  let res: Response;
  try {
    res = await fetchImpl(buildUrl(baseUrl, "/documents/ingest"), {
      method: "POST",
      body: formData,
    });
  } catch (err) {
    throw new ApiRequestError(
      err instanceof Error
        ? `Local backend unreachable: ${err.message}`
        : "Local backend unreachable",
      null,
    );
  }

  if (!res.ok) {
    throw new ApiRequestError(
      await extractErrorDetail(res, "Ingestion failed"),
      res.status,
    );
  }

  return (await res.json()) as IngestResponse;
}

export async function fetchPageMetadata(
  docId: string,
  page: number,
  baseUrl: string = DEFAULT_API_BASE_URL,
  fetchImpl: FetchLike = fetch,
): Promise<PageMetadataResult> {
  try {
    const res = await fetchImpl(
      buildUrl(baseUrl, `/documents/${encodeURIComponent(docId)}/pages/${page}`),
      {
        method: "GET",
        headers: { Accept: "application/json" },
      },
    );
    if (!res.ok) {
      return {
        ok: false,
        error: await extractErrorDetail(res, "Page metadata unavailable"),
      };
    }
    const data = (await res.json()) as PageMetadataResponse;
    if (
      !Number.isFinite(data.page_width) ||
      !Number.isFinite(data.page_height) ||
      data.page_width <= 0 ||
      data.page_height <= 0
    ) {
      return { ok: false, error: "Invalid page dimensions returned by API" };
    }
    return { ok: true, data };
  } catch (err) {
    return {
      ok: false,
      error: err instanceof Error ? err.message : "Page metadata unavailable",
    };
  }
}

function normalizePrompt(value: string): string {
  return value.toLowerCase().replace(/[’']/g, "'").replace(/\s+/g, " ").trim();
}

const DEMO_YOY_PROMPTS = new Set([
  "how did apple's total net sales change from fy2022 to fy2023?",
  "what was apple's yoy total net sales growth in fy2023 compared to fy2022?",
  "what was apple's fy2023 total net sales growth?",
  "compare apple fy22–23 total net sales",
  "compare apple fy22-23 total net sales",
]);

const DEMO_ABSTAIN_PROMPTS = new Set([
  "what was apple's q4 fy2023 regional revenue breakdown for jordan?",
  "test hard abstention (jordan q4 sales)",
]);

const DEMO_CHART_PROMPTS = new Set([
  "from the item 7 gross margin chart, what was exact q4 services gross margin?",
  "check services margin chart honesty",
]);

/**
 * Offline demo-only sample responder.
 * Strictly matches explicit sample prompts (respecting company/doc scope) and
 * returns an honest ABSTAINED notice for all other arbitrary questions rather
 * than ever misrepresenting a seeded Apple answer as verified for another query.
 */
export function simulateDemoQuery(request: QueryRequest): QueryResponse {
  const q = normalizePrompt(request.question);
  const runSuffix = String(Date.now()).slice(-4);
  const companyFilter = (request.filters?.company ?? "").toLowerCase();
  const isAppleOrUnfiltered =
    companyFilter === "" || companyFilter.includes("apple");
  const docIds = request.filters?.doc_ids ?? [];
  const allowsApple2023 =
    docIds.length === 0 || docIds.includes("aapl_2023_10k");

  if (isAppleOrUnfiltered && allowsApple2023 && DEMO_YOY_PROMPTS.has(q)) {
    return {
      ...DEMO_VERIFIED_RESPONSE,
      run_id: `run_demo_ver_${runSuffix}`,
    };
  }

  if (isAppleOrUnfiltered && allowsApple2023 && DEMO_ABSTAIN_PROMPTS.has(q)) {
    return {
      ...DEMO_ABSTAINED_RESPONSE,
      run_id: `run_demo_abs_${runSuffix}`,
    };
  }

  if (isAppleOrUnfiltered && allowsApple2023 && DEMO_CHART_PROMPTS.has(q)) {
    return {
      ...DEMO_CHART_INFERRED_RESPONSE,
      run_id: `run_demo_chart_${runSuffix}`,
    };
  }

  return {
    run_id: `run_demo_offline_${runSuffix}`,
    verdict: "ABSTAINED",
    answer:
      "Local AuditProof backend is offline — arbitrary filing queries cannot be verified in demo mode.",
    abstention_reason:
      "Demo mode only serves the three built-in Apple Form 10-K sample audits. Start the local FastAPI backend on http://localhost:8000 to retrieve, compute, and verify custom questions against indexed PDFs.",
    citations: [],
    math_trace: [],
    verification: {
      passed: false,
      checks: [
        {
          stage: "deterministic",
          check_name: "backend_availability",
          passed: false,
          detail:
            "Skipped retrieval and verification because the local API at http://localhost:8000 is offline (demo mode).",
        },
      ],
    },
    metrics: {
      query_route: "QUANT",
      retrieval_hops: 0,
      latency_ms: 0,
      model: DEMO_HEALTH.llm_model,
    },
  };
}

/**
 * Execute a real POST /api/v1/query request against the FastAPI backend.
 * Throws ApiRequestError on HTTP or network failure — NEVER fabricates a VERIFIED
 * demo fixture when a live query fails.
 */
export async function runAuditQuery(
  request: QueryRequest,
  baseUrl: string = DEFAULT_API_BASE_URL,
  fetchImpl: FetchLike = fetch,
  signal?: AbortSignal,
): Promise<QueryExecutionResult> {
  // Strictly send only documented QueryRequest fields from docs/API_CONTRACT.md
  const trimmedModel = request.model?.trim();
  const normalizedHistory: ConversationTurn[] = Array.isArray(request.conversation_history)
    ? request.conversation_history
        .filter(
          (turn): turn is ConversationTurn =>
            (turn?.role === "user" || turn?.role === "assistant") &&
            typeof turn.content === "string" &&
            turn.content.trim().length > 0,
        )
        .map((turn) => ({
          role: turn.role,
          content: turn.content.trim(),
        }))
        .slice(-6)
    : [];
  const body: QueryRequest = {
    question: request.question,
    filters: {
      ...(request.filters?.company !== undefined
        ? { company: request.filters.company }
        : {}),
      ...(request.filters?.fiscal_years !== undefined
        ? { fiscal_years: request.filters.fiscal_years }
        : {}),
      ...(request.filters?.doc_ids !== undefined
        ? { doc_ids: request.filters.doc_ids }
        : {}),
      ...(request.filters?.workspace_id !== undefined
        ? { workspace_id: request.filters.workspace_id }
        : {}),
    },
    strict_mode: request.strict_mode,
    ...(trimmedModel ? { model: trimmedModel } : {}),
    ...(normalizedHistory.length > 0
      ? { conversation_history: normalizedHistory }
      : {}),
  };

  let res: Response;
  try {
    res = await fetchImpl(buildUrl(baseUrl, "/query"), {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body),
      ...(signal ? { signal } : {}),
    });
  } catch (err) {
    if (
      (typeof DOMException !== "undefined" &&
        err instanceof DOMException &&
        err.name === "AbortError") ||
      (err instanceof Error && err.name === "AbortError")
    ) {
      throw err;
    }
    throw new ApiRequestError(
      err instanceof Error
        ? `Audit query failed — backend unreachable (${err.message})`
        : "Audit query failed — backend unreachable",
      null,
    );
  }

  if (!res.ok) {
    throw new ApiRequestError(
      await extractErrorDetail(res, "Audit query failed"),
      res.status,
    );
  }

  const response = (await res.json()) as QueryResponse;
  return { online: true, response };
}

export async function fetchAuditLog(
  runId: string,
  format: AuditLogFormat = "json",
  baseUrl: string = DEFAULT_API_BASE_URL,
  fetchImpl: FetchLike = fetch,
): Promise<string> {
  let res: Response;
  try {
    res = await fetchImpl(
      buildUrl(baseUrl, `/audit-logs/${encodeURIComponent(runId)}?format=${format}`),
      { method: "GET" },
    );
  } catch (err) {
    throw new ApiRequestError(
      err instanceof Error
        ? `Audit log export failed (${err.message})`
        : "Audit log export failed",
      null,
    );
  }

  if (!res.ok) {
    throw new ApiRequestError(
      await extractErrorDetail(res, "Audit log export failed"),
      res.status,
    );
  }
  return await res.text();
}

export async function fetchWorkspaces(
  baseUrl: string = DEFAULT_API_BASE_URL,
  fetchImpl: FetchLike = fetch,
): Promise<WorkspaceRecord[]> {
  const data = await requestJson<WorkspacesListResponse>(
    buildUrl(baseUrl, "/workspaces"),
    {
      method: "GET",
      headers: { Accept: "application/json" },
    },
    "Failed to load workspaces",
    fetchImpl,
  );
  return data.workspaces ?? [];
}

export async function createWorkspaceApi(
  input: WorkspaceCreateInput,
  baseUrl: string = DEFAULT_API_BASE_URL,
  fetchImpl: FetchLike = fetch,
): Promise<WorkspaceRecord> {
  return await requestJson<WorkspaceRecord>(
    buildUrl(baseUrl, "/workspaces"),
    {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(input),
    },
    "Failed to create workspace",
    fetchImpl,
  );
}

export async function updateWorkspaceApi(
  workspaceId: string,
  patch: WorkspaceUpdateInput,
  baseUrl: string = DEFAULT_API_BASE_URL,
  fetchImpl: FetchLike = fetch,
): Promise<WorkspaceRecord> {
  return await requestJson<WorkspaceRecord>(
    buildUrl(baseUrl, `/workspaces/${encodeURIComponent(workspaceId)}`),
    {
      method: "PATCH",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(patch),
    },
    "Failed to update workspace",
    fetchImpl,
  );
}

export async function deleteWorkspaceApi(
  workspaceId: string,
  baseUrl: string = DEFAULT_API_BASE_URL,
  fetchImpl: FetchLike = fetch,
): Promise<{ deleted: boolean; workspace_id: string }> {
  return await requestJson<{ deleted: boolean; workspace_id: string }>(
    buildUrl(baseUrl, `/workspaces/${encodeURIComponent(workspaceId)}`),
    {
      method: "DELETE",
      headers: { Accept: "application/json" },
    },
    "Failed to delete workspace",
    fetchImpl,
  );
}

export async function fetchWorkspaceOverview(
  workspaceId: string | "all",
  options: { docId?: string | null } = {},
  baseUrl: string = DEFAULT_API_BASE_URL,
  fetchImpl: FetchLike = fetch,
): Promise<WorkspaceOverviewResponse | null> {
  const trimmedDocId = options.docId?.trim();
  const query = trimmedDocId ? `?doc_id=${encodeURIComponent(trimmedDocId)}` : "";
  const path =
    workspaceId === "all"
      ? `/overview${query}`
      : `/workspaces/${encodeURIComponent(workspaceId)}/overview${query}`;
  try {
    const res = await fetchImpl(buildUrl(baseUrl, path), {
      method: "GET",
      headers: { Accept: "application/json" },
    });
    if (!res.ok) {
      return null;
    }
    return (await res.json()) as WorkspaceOverviewResponse;
  } catch {
    return null;
  }
}

export async function updateDocumentApi(
  docId: string,
  patch: DocumentUpdateInput,
  baseUrl: string = DEFAULT_API_BASE_URL,
  fetchImpl: FetchLike = fetch,
): Promise<DocumentRecord> {
  return await requestJson<DocumentRecord>(
    buildUrl(baseUrl, `/documents/${encodeURIComponent(docId)}`),
    {
      method: "PATCH",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(patch),
    },
    "Failed to update document",
    fetchImpl,
  );
}

export async function deleteDocumentApi(
  docId: string,
  baseUrl: string = DEFAULT_API_BASE_URL,
  fetchImpl: FetchLike = fetch,
): Promise<{ deleted: boolean; doc_id: string }> {
  return await requestJson<{ deleted: boolean; doc_id: string }>(
    buildUrl(baseUrl, `/documents/${encodeURIComponent(docId)}`),
    {
      method: "DELETE",
      headers: { Accept: "application/json" },
    },
    "Failed to delete document",
    fetchImpl,
  );
}

export async function fetchTocNodes(
  workspaceId?: string,
  baseUrl: string = DEFAULT_API_BASE_URL,
  fetchImpl: FetchLike = fetch,
): Promise<TocNodeRecord[]> {
  const query =
    workspaceId && workspaceId.trim().length > 0
      ? `?workspace_id=${encodeURIComponent(workspaceId.trim())}`
      : "";
  const data = await requestJson<TocListResponse>(
    buildUrl(baseUrl, `/toc${query}`),
    {
      method: "GET",
      headers: { Accept: "application/json" },
    },
    "Failed to load table of contents",
    fetchImpl,
  );
  return data.toc_nodes ?? [];
}

export async function fetchAuditLogs(
  options: { workspaceId?: string; verdict?: Verdict; limit?: number } = {},
  baseUrl: string = DEFAULT_API_BASE_URL,
  fetchImpl: FetchLike = fetch,
): Promise<AuditLogRecord[]> {
  const params = new URLSearchParams();
  if (options.workspaceId && options.workspaceId.trim().length > 0) {
    params.set("workspace_id", options.workspaceId.trim());
  }
  if (options.verdict) {
    params.set("verdict", options.verdict);
  }
  if (typeof options.limit === "number" && Number.isFinite(options.limit)) {
    params.set("limit", String(options.limit));
  }
  const qs = params.toString();
  const data = await requestJson<AuditLogsListResponse>(
    buildUrl(baseUrl, qs ? `/audit-logs?${qs}` : "/audit-logs"),
    {
      method: "GET",
      headers: { Accept: "application/json" },
    },
    "Failed to load audit logs",
    fetchImpl,
  );
  return data.audit_logs ?? [];
}

export async function fetchThreads(
  workspaceId?: string,
  baseUrl: string = DEFAULT_API_BASE_URL,
  fetchImpl: FetchLike = fetch,
): Promise<ThreadRecord[]> {
  const query =
    workspaceId && workspaceId.trim().length > 0
      ? `?workspace_id=${encodeURIComponent(workspaceId.trim())}`
      : "";
  const data = await requestJson<ThreadsListResponse>(
    buildUrl(baseUrl, `/threads${query}`),
    {
      method: "GET",
      headers: { Accept: "application/json" },
    },
    "Failed to load threads",
    fetchImpl,
  );
  return data.threads ?? [];
}

export async function upsertThreadApi(
  thread: ThreadRecord,
  baseUrl: string = DEFAULT_API_BASE_URL,
  fetchImpl: FetchLike = fetch,
): Promise<ThreadRecord> {
  return await requestJson<ThreadRecord>(
    buildUrl(baseUrl, "/threads"),
    {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(thread),
    },
    "Failed to save thread",
    fetchImpl,
  );
}

export async function updateThreadApi(
  threadId: string,
  patch: Partial<Pick<ThreadRecord, "title" | "starred" | "updated_at" | "messages">>,
  baseUrl: string = DEFAULT_API_BASE_URL,
  fetchImpl: FetchLike = fetch,
): Promise<ThreadRecord> {
  return await requestJson<ThreadRecord>(
    buildUrl(baseUrl, `/threads/${encodeURIComponent(threadId)}`),
    {
      method: "PATCH",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(patch),
    },
    "Failed to update thread",
    fetchImpl,
  );
}

export async function deleteThreadApi(
  threadId: string,
  baseUrl: string = DEFAULT_API_BASE_URL,
  fetchImpl: FetchLike = fetch,
): Promise<{ deleted: boolean; thread_id: string }> {
  return await requestJson<{ deleted: boolean; thread_id: string }>(
    buildUrl(baseUrl, `/threads/${encodeURIComponent(threadId)}`),
    {
      method: "DELETE",
      headers: { Accept: "application/json" },
    },
    "Failed to delete thread",
    fetchImpl,
  );
}

export function formatDemoAuditLog(
  response: QueryResponse,
  question: string,
  format: AuditLogFormat,
): string {
  if (format === "json") {
    return JSON.stringify(
      { demo_sample: true, question, ...response },
      null,
      2,
    );
  }
  const lines: string[] = [
    `# AuditProof Demo Sample Trace · ${response.run_id}`,
    "",
    "> Exported from offline demo mode (not fetched from local SQLite audit_logs).",
    "",
    `- **Verdict:** ${response.verdict}`,
    `- **Question:** ${question}`,
    `- **Route:** ${response.metrics.query_route} (${response.metrics.retrieval_hops} hop(s), ${response.metrics.latency_ms} ms, ${response.metrics.model})`,
    "",
    "## Answer",
    response.answer,
  ];

  if (response.abstention_reason) {
    lines.push("", "## Abstention Reason", response.abstention_reason);
  }

  if (response.math_trace.length > 0) {
    lines.push("", "## Python Math Sandbox Trace");
    for (const step of response.math_trace) {
      lines.push(
        `- **${step.step_id}**: ${step.description}`,
        `  - Expression: \`${step.expression}\``,
        `  - Inputs: \`${JSON.stringify(step.inputs)}\``,
        `  - Result: \`${step.result} ${step.unit}\` (sandbox_verified=${step.sandbox_verified})`,
      );
    }
  }

  if (response.citations.length > 0) {
    lines.push("", "## Citations");
    for (const cit of response.citations) {
      lines.push(
        `- **[${cit.citation_id}]** ${cit.filename} (p. ${cit.page}, ${cit.source_type}, ${cit.confidence}) — ${cit.section}`,
        `  - Quote: \`${cit.quote}\``,
        `  - BBox: \`[${cit.bbox.join(", ")}]\``,
      );
    }
  }

  lines.push("", "## Verification Gate");
  for (const check of response.verification.checks) {
    lines.push(
      `- [${check.passed ? "PASS" : "FAIL"}] **${check.stage} · ${check.check_name}**: ${check.detail}`,
    );
  }
  return lines.join("\n");
}

export function parseAnswerSegments(
  answer: string,
  citations: Citation[],
): AnswerSegment[] {
  const byId = new Map(citations.map((c) => [c.citation_id, c]));
  const regex = /\[(cit_[a-zA-Z0-9_-]+)\]/g;
  const segments: AnswerSegment[] = [];
  let cursor = 0;

  for (const match of answer.matchAll(regex)) {
    const index = match.index ?? 0;
    if (index > cursor) {
      segments.push({ type: "text", content: answer.slice(cursor, index) });
    }
    const citationId = match[1];
    segments.push({
      type: "citation",
      citationId,
      citation: byId.get(citationId),
    });
    cursor = index + match[0].length;
  }

  if (cursor < answer.length) {
    segments.push({ type: "text", content: answer.slice(cursor) });
  }
  if (segments.length === 0) {
    segments.push({ type: "text", content: answer });
  }
  return segments;
}

export function scaleBboxToPercent(
  bbox: [number, number, number, number],
  pageWidth: number,
  pageHeight: number,
): ScaledBbox {
  const [x0, y0, x1, y1] = bbox;
  const safeW = pageWidth > 0 ? pageWidth : 612;
  const safeH = pageHeight > 0 ? pageHeight : 792;
  const leftPct = Math.max(0, Math.min(100, (x0 / safeW) * 100));
  const topPct = Math.max(0, Math.min(100, (y0 / safeH) * 100));
  const widthPct = Math.max(0, Math.min(100 - leftPct, ((x1 - x0) / safeW) * 100));
  const heightPct = Math.max(0, Math.min(100 - topPct, ((y1 - y0) / safeH) * 100));
  return { leftPct, topPct, widthPct, heightPct };
}
