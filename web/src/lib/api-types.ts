/**
 * AuditProof API Contract Types — Single Source of Truth from docs/API_CONTRACT.md
 * Never invent undocumented API request or response fields.
 */

export type SourceType = "text" | "table" | "ocr" | "chart_vlm";

export type ConfidenceTag = "EXTRACTED" | "INFERRED" | "AMBIGUOUS";

export type Verdict = "VERIFIED" | "ABSTAINED";

export type DocType = "10-K" | "10-Q" | "audit_report" | "other";

export type VerificationStage = "deterministic" | "entailment";

export type QueryRoute = "QUANT" | "NARRATIVE" | "MIXED";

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

export interface QueryMetrics {
  query_route: QueryRoute;
  retrieval_hops: number;
  latency_ms: number;
  model: string;
}

/** GET /api/v1/health */
export interface HealthResponse {
  status: string;
  llm_provider: string;
  llm_model: string;
  documents_indexed: number;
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
  company: string;
  fiscal_year: number;
  doc_type: DocType;
  page_count: number;
  ingested_at: string;
}

export interface DocumentsListResponse {
  documents: DocumentRecord[];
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
}

export interface QueryRequest {
  question: string;
  filters?: QueryFilters;
  strict_mode: boolean;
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

/** GET /api/v1/audit-logs/{run_id}?format=json|markdown */
export type AuditLogFormat = "json" | "markdown";
