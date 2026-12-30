import type { Citation, DocType, QueryResponse } from "./api-types";

export type NavView =
  | "overview"
  | "chat"
  | "filings"
  | "audit-log"
  | "settings";

export type ChatSubView = "new" | "history" | "starred";

export type RunOrigin = "live" | "demo";

export interface SelectedCitationState {
  runId: string;
  citation: Citation;
  origin: RunOrigin;
}

export interface AuditChatMessage {
  id: string;
  role: "user" | "assistant";
  text: string;
  timestamp: string;
  response?: QueryResponse;
  origin?: RunOrigin;
  error?: string;
}

export interface AuditThread {
  id: string;
  workspaceId: string;
  title: string;
  scopeLabel: string;
  company: string;
  fiscalYears: number[];
  docIds?: string[];
  starred?: boolean;
  updatedAt?: string;
  messages: AuditChatMessage[];
}

export interface WorkspaceKpi {
  id: string;
  label: string;
  value: string;
  delta: string | null;
  deltaDirection: "up" | "down" | "flat";
  trendNote: string;
  sourceNote: string;
  citation: Citation;
}

export interface WorkspaceChartPoint {
  period: string;
  revenue: number | null;
  netIncome: number | null;
  operatingIncome?: number | null;
  grossMarginPct: number | null;
  operatingMarginPct?: number | null;
  netMarginPct?: number | null;
  sourceLabel: string;
  citation: Citation;
}

export interface WorkspaceTocNode {
  id: string;
  docId: string;
  title: string;
  sectionType: "Cover" | "MD&A" | "Financials" | "Footnotes" | "Risk Factors";
  status: "Indexed" | "Table" | "OCR" | "Chart VLM";
  page: number;
  chunks: number;
  citation: Citation;
}

export interface CompanyWorkspace {
  id: string;
  name: string;
  ticker: string;
  description: string;
  icon?: string;
  color?: string;
  createdAt: string;
  kpis: WorkspaceKpi[];
  chartSeries: WorkspaceChartPoint[];
  tocNodes: WorkspaceTocNode[];
}

export interface DocumentDisplayOverride {
  displayName?: string;
  fiscalYear?: number;
  docType?: DocType;
  workspaceId?: string;
}

export interface AuditLogEntry {
  runId: string;
  workspaceId: string;
  threadId: string;
  question: string;
  timestamp: string;
  origin: RunOrigin;
  response: QueryResponse;
}

export interface WorkspacePreferences {
  strictMode: boolean;
  chartHonestyGuard: boolean;
  selectedModel: string;
  notifyIngestion: boolean;
  notifyAbstained: boolean;
}
