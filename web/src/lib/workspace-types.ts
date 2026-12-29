import type { Citation, QueryResponse } from "./api-types";

export type NavView =
  | "chat"
  | "agents"
  | "documents"
  | "notifications"
  | "settings";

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
  title: string;
  scopeLabel: string;
  company: string;
  fiscalYears: number[];
  docIds?: string[];
  messages: AuditChatMessage[];
}

export type NotificationKind = "ingestion" | "abstention" | "verified" | "system";

export interface NotificationItem {
  id: string;
  kind: NotificationKind;
  title: string;
  summary: string;
  detail: string;
  timestamp: string;
  read: boolean;
  targetView?: NavView;
  relatedThreadId?: string;
  relatedDocId?: string;
  relatedRunId?: string;
}

export interface WorkspacePreferences {
  notifyIngestion: boolean;
  notifyAbstained: boolean;
}
