/**
 * AuditProof API Contract Types — Single Source of Truth from docs/API_CONTRACT.md
 * Never invent undocumented API request or response fields.
 */

export type SourceType = "text" | "table" | "ocr" | "chart_vlm";

export type ConfidenceTag = "EXTRACTED" | "INFERRED" | "AMBIGUOUS";

export type Verdict = "VERIFIED" | "ABSTAINED";

export type DocType = "10-K" | "10-Q" | "audit_report" | "other";

export type VerificationStage = "deterministic" | "entailment";

export type QueryRoute = "QUANT" | "NARRATIVE" | "MIXED" | "EXPLORATORY";

export interface Citation {
  citation_id: string;
  doc_id: string;
  filename: string;
  company: string;
  fiscal_year: number;
  page: number;
  section: string;
  source_type: SourceType;
  confidence: ConfidenceTag;
  unit_scale: string | null;
  quote: string;
  bbox: [number, number, number, number];
}

export interface MathStep {
  step_id: string;
  description: string;
  expression: string;
  inputs: Record<string, number>;
  result: number;
  unit: string;
  sandbox_verified: boolean;
}

export interface VerificationCheck {
  stage: VerificationStage;
  check_name: string;
  passed: boolean;
  detail: string;
}

export interface VerificationResult {
  passed: boolean;
  checks: VerificationCheck[];
}

export interface QueryDebugTrace {
  original_question?: string;
  effective_question?: string;
  rewritten?: boolean;
  retrieved_chunk_ids?: string[];
  repair_attempts?: number;
  stage_timings_ms?: Record<string, number>;
}

export interface QueryMetrics {
  query_route: QueryRoute;
  retrieval_hops: number;
  latency_ms: number;
  model: string;
  effective_question?: string | null;
  debug_trace?: QueryDebugTrace | null;
}

/** GET /api/v1/health */
export interface HealthResponse {
  status: string;
  llm_provider: string;
  llm_model: string;
  documents_indexed: number;
  llm_reachable?: boolean;
  available_models?: string[];
}

/** GET / POST / PATCH / DELETE /api/v1/workspaces */
export interface WorkspaceRecord {
  workspace_id: string;
  name: string;
  ticker: string;
  description: string;
  icon?: string;
  color?: string;
  created_at: string;
  document_count: number;
}

export interface WorkspacesListResponse {
  workspaces: WorkspaceRecord[];
}

export interface WorkspaceCreateInput {
  name: string;
  ticker?: string;
  description?: string;
  icon?: string;
  color?: string;
}

export interface WorkspaceUpdateInput {
  name?: string;
  ticker?: string;
  description?: string;
  icon?: string;
  color?: string;
}

/** GET /api/v1/workspaces/{workspace_id}/overview & GET /api/v1/overview */
export type WorkspaceOverviewMode = "empty" | "financial" | "general";

export interface OverviewDocumentSummary {
  doc_id: string;
  display_name: string;
  fiscal_year: number;
  has_financial_data: boolean;
  metrics_found: number;
}

export interface OverviewKpiItem {
  id: string;
  label: string;
  value: string;
  delta: string | null;
  delta_direction: "up" | "down" | "flat";
  trend_note: string;
  source_note: string;
  citation: Citation;
}

export interface OverviewChartPointItem {
  period: string;
  revenue: number | null;
  net_income: number | null;
  operating_income?: number | null;
  gross_margin_pct: number | null;
  operating_margin_pct?: number | null;
  net_margin_pct?: number | null;
  source_label: string;
  citation: Citation;
}

export interface TableInsightRow {
  label: string;
  values: (number | null)[];
}

export interface WorkspaceTableInsights {
  title: string;
  doc_id: string;
  filename: string;
  page: number;
  section: string;
  unit_label: string;
  series_labels: string[];
  rows: TableInsightRow[];
  citation: Citation;
}

export interface DocumentProfileSection {
  id: string;
  doc_id: string;
  title: string;
  start_page: number;
  end_page: number;
  page_span: number;
  chunk_count: number;
  table_count: number;
  citation: Citation;
}

export interface DocumentProfileLaneCounts {
  text: number;
  table: number;
  ocr: number;
  chart_vlm: number;
}

export interface WorkspaceDocumentProfile {
  total_pages: number;
  total_chunks: number;
  total_tables: number;
  lane_counts: DocumentProfileLaneCounts;
  sections: DocumentProfileSection[];
}

export interface WorkspaceOverviewResponse {
  workspace_id: string | null;
  selected_doc_id: string | null;
  total_documents: number;
  financial_document_count: number;
  general_document_count: number;
  mode: WorkspaceOverviewMode;
  documents_summary: OverviewDocumentSummary[];
  kpis: OverviewKpiItem[];
  chart_series: OverviewChartPointItem[];
  table_insights?: WorkspaceTableInsights | null;
  document_profile?: WorkspaceDocumentProfile | null;
}

/** POST /api/v1/documents/ingest */
export interface IngestStats {
  text_chunks: number;
  tables_extracted: number;
  ocr_pages: number;
  chart_vlm_crops: number;
  toc_nodes: number;
  ingest_ms: number;
}

export interface IngestResponse {
  doc_id: string;
  filename: string;
  display_name?: string | null;
  workspace_id?: string | null;
  company: string;
  fiscal_year: number;
  doc_type: DocType;
  page_count: number;
  stats: IngestStats;
}

/** GET /api/v1/documents */
export interface DocumentRecord {
  doc_id: string;
  filename: string;
  display_name?: string | null;
  workspace_id?: string | null;
  company: string;
  fiscal_year: number;
  doc_type: DocType;
  page_count: number;
  ingested_at: string;
}

export interface DocumentsListResponse {
  documents: DocumentRecord[];
}

/** PATCH /api/v1/documents/{doc_id} */
export interface DocumentUpdateInput {
  display_name?: string | null;
  company?: string;
  fiscal_year?: number;
  doc_type?: DocType;
  workspace_id?: string | null;
}

/** GET /api/v1/documents/{doc_id}/toc & GET /api/v1/toc */
export interface TocNodeRecord {
  node_id: string;
  doc_id: string;
  filename: string;
  company: string;
  fiscal_year: number;
  parent_id: string | null;
  title: string;
  level: number;
  start_page: number;
  end_page: number;
  summary: string;
  chunk_count: number;
}

export interface TocListResponse {
  toc_nodes: TocNodeRecord[];
}

/** GET /api/v1/documents/{doc_id}/pages/{page} */
export interface PageBlock {
  chunk_id: string;
  source_type: SourceType;
  bbox: [number, number, number, number];
}

export interface PageMetadataResponse {
  doc_id: string;
  page: number;
  page_width: number;
  page_height: number;
  blocks: PageBlock[];
}

/** POST /api/v1/query */
export interface QueryFilters {
  company?: string | null;
  fiscal_years?: number[];
  doc_ids?: string[];
  workspace_id?: string | null;
}

export interface ConversationTurn {
  role: "user" | "assistant";
  content: string;
}

export interface QueryRequest {
  question: string;
  filters?: QueryFilters;
  strict_mode: boolean;
  model?: string | null;
  conversation_history?: ConversationTurn[];
}

export interface QueryResponse {
  run_id: string;
  verdict: Verdict;
  answer: string;
  abstention_reason: string | null;
  citations: Citation[];
  math_trace: MathStep[];
  verification: VerificationResult;
  metrics: QueryMetrics;
}

/** GET /api/v1/audit-logs & GET /api/v1/audit-logs/{run_id}?format=json|markdown */
export type AuditLogFormat = "json" | "markdown";

export interface AuditLogRecord {
  run_id: string;
  created_at: string;
  question: string;
  filters: QueryFilters;
  verdict: Verdict;
  response: QueryResponse;
  latency_ms: number;
}

export interface AuditLogsListResponse {
  audit_logs: AuditLogRecord[];
}

/** GET / POST / PATCH / DELETE /api/v1/threads */
export interface ThreadRecord {
  thread_id: string;
  workspace_id: string;
  title: string;
  scope_label: string;
  company: string;
  starred: boolean;
  updated_at: string;
  messages: unknown[];
}

export interface ThreadsListResponse {
  threads: ThreadRecord[];
}
