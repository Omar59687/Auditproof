"use client";

import React, { useCallback, useEffect, useMemo, useRef, useState } from "react";
import {
  IconAdjustmentsHorizontal,
  IconBookmark,
  IconCheck,
  IconChevronRight,
  IconCirclePlusFilled,
  IconDashboard,
  IconEdit,
  IconFiles,
  IconHistory,
  IconMessageCircleSpark,
  IconPencil,
  IconPlus,
  IconSearch,
  IconSelector,
  IconShieldCheck,
  IconStack2,
  IconTrash,
  IconUpload,
} from "@tabler/icons-react";
import { toast } from "sonner";
import type {
  AuditLogFormat,
  AuditLogRecord,
  Citation,
  ConversationTurn,
  DocType,
  DocumentRecord,
  HealthResponse,
  QueryResponse,
  QueryRequest,
  ThreadRecord,
  TocNodeRecord,
  WorkspaceCreateInput,
  WorkspaceOverviewResponse,
  WorkspaceRecord,
} from "@/lib/api-types";
import {
  getWorkspaceColorStyle,
  getWorkspaceIconComponent,
  type WorkspaceColorKey,
  type WorkspaceIconKey,
} from "@/lib/workspace-theme";
import type {
  AuditLogEntry,
  AuditChatMessage,
  AuditThread,
  ChatSubView,
  CompanyWorkspace,
  DocumentDisplayOverride,
  NavView,
  RunOrigin,
  SelectedCitationState,
  WorkspacePreferences,
  WorkspaceTocNode,
} from "@/lib/workspace-types";
import {
  DEFAULT_API_BASE_URL,
  createWorkspaceApi,
  deleteDocumentApi,
  deleteThreadApi,
  deleteWorkspaceApi,
  fetchAuditLog,
  fetchAuditLogs,
  fetchDocuments,
  fetchHealth,
  fetchThreads,
  fetchTocNodes,
  fetchWorkspaceOverview,
  fetchWorkspaces,
  formatDemoAuditLog,
  ingestDocument,
  runAuditQuery,
  simulateDemoQuery,
  updateDocumentApi,
  updateThreadApi,
  updateWorkspaceApi,
  upsertThreadApi,
} from "@/lib/api-client";
import {
  ALL_DEMO_DOCUMENTS,
  DEMO_HEALTH,
  DEMO_MSFT_VERIFIED_RESPONSE,
  INITIAL_DEMO_THREADS,
  INITIAL_WORKSPACES,
  buildDemoWorkspaceOverview,
} from "@/lib/fixtures";
import { QuickOverview } from "./quick-overview";
import { ChatView } from "./chat-view";
import { DocumentsView } from "./documents-view";
import { AuditLogView } from "./audit-log-view";
import { SettingsView } from "./settings-view";
import { CommandPalette } from "./command-palette";
import { ThemeToggle } from "./theme-toggle";
import {
  CreateWorkspaceDialog,
  DeleteDocumentDialog,
  DeleteThreadDialog,
  DeleteWorkspaceDialog,
  RenameWorkspaceDialog,
  UploadPdfDialog,
} from "./workspace-modals";
import { Button } from "@/components/ui/button";
import {
  Breadcrumb,
  BreadcrumbItem,
  BreadcrumbList,
  BreadcrumbPage,
  BreadcrumbSeparator,
} from "@/components/ui/breadcrumb";
import {
  Collapsible,
  CollapsibleContent,
  CollapsibleTrigger,
} from "@/components/ui/collapsible";
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuGroup,
  DropdownMenuItem,
  DropdownMenuLabel,
  DropdownMenuSeparator,
  DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu";
import { Separator } from "@/components/ui/separator";
import { cn } from "@/lib/utils";
import {
  Sidebar,
  SidebarContent,
  SidebarFooter,
  SidebarGroup,
  SidebarGroupLabel,
  SidebarHeader,
  SidebarInset,
  SidebarMenu,
  SidebarMenuBadge,
  SidebarMenuButton,
  SidebarMenuItem,
  SidebarMenuSub,
  SidebarMenuSubButton,
  SidebarMenuSubItem,
  SidebarProvider,
  SidebarRail,
  SidebarTrigger,
} from "@/components/ui/sidebar";

export interface AuditProofWorkspaceProps {
  apiBaseUrl?: string;
  initialOfflineDemo?: boolean;
}

const STORAGE_KEY_WORKSPACES = "auditproof.v2.workspaces";
const STORAGE_KEY_DOC_OVERRIDES = "auditproof.v2.docOverrides";
const STORAGE_KEY_DELETED_DOCS = "auditproof.v2.deletedDocs";
const STORAGE_KEY_PREFERENCES = "auditproof.preferences.v1";
const DEFAULT_WORKSPACE = {
  name: "Default Workspace",
  ticker: "MAIN",
  description: "Upload PDFs to start verified local auditing.",
  icon: "building",
  color: "obsidian",
};

function createUniqueId(prefix: string): string {
  const suffix =
    typeof crypto !== "undefined" && typeof crypto.randomUUID === "function"
      ? crypto.randomUUID()
      : `${Date.now().toString(36)}_${Math.random().toString(36).slice(2, 10)}`;
  return `${prefix}_${suffix}`;
}

function isAbortError(err: unknown): boolean {
  return (
    (typeof DOMException !== "undefined" &&
      err instanceof DOMException &&
      err.name === "AbortError") ||
    (err instanceof Error && err.name === "AbortError")
  );
}

function buildConversationHistory(messages: AuditChatMessage[]): ConversationTurn[] {
  const turns: ConversationTurn[] = [];
  for (let i = 0; i < messages.length - 1; i += 1) {
    const userMsg = messages[i];
    const assistantMsg = messages[i + 1];
    if (userMsg.role !== "user" || assistantMsg.role !== "assistant") {
      continue;
    }
    const userContent = userMsg.text.trim().slice(0, 2000).trim();
    const assistantContent =
      !assistantMsg.error && assistantMsg.response?.verdict === "VERIFIED"
        ? assistantMsg.response.answer.trim().slice(0, 2000).trim()
        : "";
    if (userContent && assistantContent) {
      turns.push(
        { role: "user", content: userContent },
        { role: "assistant", content: assistantContent },
      );
      i += 1;
    }
  }
  return turns.slice(-6);
}

function readStoredPreferences(): Partial<
  Pick<WorkspacePreferences, "strictMode" | "selectedModel" | "notifyIngestion">
> | null {
  if (typeof window === "undefined") return null;
  try {
    const raw = window.localStorage?.getItem(STORAGE_KEY_PREFERENCES);
    if (!raw) return null;
    const parsed = JSON.parse(raw) as Record<string, unknown>;
    const patch: Partial<
      Pick<WorkspacePreferences, "strictMode" | "selectedModel" | "notifyIngestion">
    > = {};
    if (typeof parsed.strictMode === "boolean") patch.strictMode = parsed.strictMode;
    if (typeof parsed.selectedModel === "string" && parsed.selectedModel.trim()) {
      patch.selectedModel = parsed.selectedModel.trim();
    }
    if (typeof parsed.notifyIngestion === "boolean") {
      patch.notifyIngestion = parsed.notifyIngestion;
    }
    return patch;
  } catch {
    return null;
  }
}

function writeStoredPreferences(preferences: WorkspacePreferences): void {
  if (typeof window === "undefined") return;
  try {
    window.localStorage?.setItem(
      STORAGE_KEY_PREFERENCES,
      JSON.stringify({
        strictMode: preferences.strictMode,
        selectedModel: preferences.selectedModel,
        notifyIngestion: preferences.notifyIngestion,
      }),
    );
  } catch {
    // ignore storage quota / private mode errors
  }
}

function WorkspaceIcon({
  workspace,
  className = "size-4",
}: {
  workspace: CompanyWorkspace | null;
  className?: string;
}) {
  if (!workspace) return <IconStack2 className={className} stroke={1.8} />;
  const Icon = getWorkspaceIconComponent(workspace.icon, workspace.ticker);
  return <Icon className={className} stroke={1.8} />;
}

function selectOfflineDemoResponse(
  question: string,
  workspaceId: string | "all",
  company: string | null,
  docIds: string[],
): QueryResponse {
  const lower = question.toLowerCase();
  if (
    (workspaceId === "ws_msft" || lower.includes("microsoft") || lower.includes("msft")) &&
    (lower.includes("revenue") || lower.includes("grow"))
  ) {
    return {
      ...DEMO_MSFT_VERIFIED_RESPONSE,
      run_id: `run_demo_msft_${Date.now().toString(36)}`,
    };
  }
  return simulateDemoQuery({
    question,
    strict_mode: true,
    filters: {
      company,
      doc_ids: docIds.length > 0 ? docIds : undefined,
    },
  });
}

function inferWorkspaceIdForDoc(
  doc: DocumentRecord,
  workspaces: CompanyWorkspace[],
  overrides: Record<string, DocumentDisplayOverride>,
  liveMode = false,
): string {
  if (doc.workspace_id && workspaces.some((w) => w.id === doc.workspace_id)) {
    return doc.workspace_id;
  }
  if (liveMode) {
    // In live mode never guess or assign unassigned filings into an unrelated workspace.
    return "";
  }
  const ov = overrides[doc.doc_id];
  if (ov?.workspaceId && workspaces.some((w) => w.id === ov.workspaceId)) {
    return ov.workspaceId;
  }
  const company = doc.company.toLowerCase();
  const byName = workspaces.find((w) => w.name.toLowerCase() === company);
  const byTicker = workspaces.find((w) => w.ticker && company.includes(w.ticker.toLowerCase()));
  return byName?.id ?? byTicker?.id ?? workspaces[0]?.id ?? "";
}

function toWorkspace(record: WorkspaceRecord): CompanyWorkspace {
  return {
    id: record.workspace_id,
    name: record.name,
    ticker: record.ticker,
    description: record.description,
    icon: record.icon ?? "building",
    color: record.color ?? "obsidian",
    createdAt: record.created_at,
    kpis: [],
    chartSeries: [],
    tocNodes: [],
  };
}

function normalizeDocument(doc: DocumentRecord): DocumentRecord {
  // Legacy SQLite rows can omit metadata that the UI expects to format.
  return { ...doc, company: doc.company ?? "", fiscal_year: doc.fiscal_year ?? 0 };
}

function toWorkspaceTocNode(node: TocNodeRecord, doc: DocumentRecord): WorkspaceTocNode {
  const title = node.title.toLowerCase();
  let sectionType: WorkspaceTocNode["sectionType"] = "Financials";
  if (/cover/.test(title)) sectionType = "Cover";
  else if (/discussion and analysis|md&a/.test(title)) sectionType = "MD&A";
  else if (/footnotes|notes to/.test(title)) sectionType = "Footnotes";
  else if (/risk factors/.test(title)) sectionType = "Risk Factors";
  return {
    id: node.node_id,
    docId: node.doc_id,
    title: node.title,
    sectionType,
    status: "Indexed",
    page: node.start_page,
    chunks: node.chunk_count,
    citation: {
      citation_id: node.node_id,
      doc_id: node.doc_id,
      filename: node.filename,
      company: doc.company,
      fiscal_year: doc.fiscal_year,
      page: node.start_page,
      section: node.title,
      source_type: "text",
      confidence: "EXTRACTED",
      unit_scale: null,
      quote: node.summary || node.title,
      bbox: [0, 0, 0, 0],
    },
  };
}

function toAuditThread(
  record: ThreadRecord,
  verifiedLogsByRunId?: Map<string, AuditLogRecord>,
): AuditThread {
  const rawMessages = Array.isArray(record.messages)
    ? (record.messages as AuditChatMessage[])
    : [];
  const messages: AuditChatMessage[] = rawMessages.map((message) => {
    if (!message.response) return message;
    if (verifiedLogsByRunId) {
      const stored = verifiedLogsByRunId.get(message.response.run_id);
      if (stored) {
        return { ...message, response: stored.response, origin: "live" };
      }
      // Never present unverified persisted payloads as live verified audit runs.
      const { response: _dropped, origin: _orig, ...rest } = message;
      return {
        ...rest,
        error:
          message.error ||
          "Stored response could not be matched to a verified SQLite audit log.",
      };
    }
    return { ...message, origin: "live" };
  });
  return {
    id: record.thread_id,
    workspaceId: record.workspace_id,
    title: record.title,
    scopeLabel: record.scope_label,
    company: record.company,
    fiscalYears: [],
    starred: record.starred,
    updatedAt: record.updated_at,
    messages,
  };
}

function toThreadRecord(thread: AuditThread, updatedAt: string): ThreadRecord {
  return {
    thread_id: thread.id,
    workspace_id: thread.workspaceId,
    title: thread.title,
    scope_label: thread.scopeLabel,
    company: thread.company,
    starred: thread.starred ?? false,
    updated_at: updatedAt,
    messages: thread.messages,
  };
}

function liveChatModels(health: HealthResponse): string[] {
  return [...new Set([
    health.llm_model,
    ...(health.available_models ?? []).filter((model) => !/embed/i.test(model)),
  ].filter((model): model is string => typeof model === "string" && model.trim().length > 0))];
}

function readDemoStorage<T>(key: string, fallback: T): T {
  if (typeof window === "undefined") return fallback;
  try {
    const value = window.localStorage?.getItem(key);
    return value ? (JSON.parse(value) as T) : fallback;
  } catch {
    return fallback;
  }
}

function downloadBlob(content: string, filename: string, mimeType: string) {
  if (typeof window === "undefined") return;
  const blob = new Blob([content], { type: mimeType });
  const url = URL.createObjectURL(blob);
  const a = document.createElement("a");
  a.href = url;
  a.download = filename;
  a.click();
  window.setTimeout(() => URL.revokeObjectURL(url), 1000);
}

export function AuditProofWorkspace({
  apiBaseUrl = DEFAULT_API_BASE_URL,
  initialOfflineDemo = false,
}: AuditProofWorkspaceProps) {
  const [baseWorkspaces, setWorkspaces] = useState<CompanyWorkspace[]>(
    initialOfflineDemo ? INITIAL_WORKSPACES : [],
  );
  const [activeWorkspaceId, setActiveWorkspaceId] = useState(initialOfflineDemo ? "ws_apple" : "all");
  const [demoDocOverrides, setDemoDocOverrides] = useState<
    Record<string, DocumentDisplayOverride>
  >({});
  const [deletedDocIds, setDeletedDocIds] = useState<string[]>([]);

  const [activeView, setActiveView] = useState<NavView>("overview");
  const [chatSubView, setChatSubView] = useState<ChatSubView>("new");
  const [chatNavOpen, setChatNavOpen] = useState(true);
  const [commandOpen, setCommandOpen] = useState(false);
  const [createWsOpen, setCreateWsOpen] = useState(false);
  const [renameWsTarget, setRenameWsTarget] = useState<CompanyWorkspace | null>(null);
  const [deleteWsTarget, setDeleteWsTarget] = useState<CompanyWorkspace | null>(null);
  const [deleteDocTarget, setDeleteDocTarget] = useState<DocumentRecord | null>(null);
  const [pendingDeleteThread, setPendingDeleteThread] = useState<AuditThread | null>(null);
  const [uploadOpen, setUploadOpen] = useState(false);
  const [droppedPdfFile, setDroppedPdfFile] = useState<File | null>(null);
  const [globalDraggingPdf, setGlobalDraggingPdf] = useState(false);
  const globalDragDepth = useRef(0);
  const [inspectDocId, setInspectDocId] = useState<string | null>(null);
  const [inspectDocPage, setInspectDocPage] = useState<number | undefined>(undefined);
  const [selectedAuditRunId, setSelectedAuditRunId] = useState<string | null>(null);
  const [liveOverview, setLiveOverview] = useState<WorkspaceOverviewResponse | null>(null);
  const [selectedOverviewDocId, setSelectedOverviewDocId] = useState<string | null>(null);
  const [scopedDocIds, setScopedDocIds] = useState<string[]>([]);
  const [overviewRefreshNonce, setOverviewRefreshNonce] = useState(0);

  const [mode, setMode] = useState<"checking" | "live" | "demo">(
    initialOfflineDemo ? "demo" : "checking",
  );
  const backendOnline = mode === "live";
  const [checkingHealth, setCheckingHealth] = useState(false);
  const refreshing = useRef(false);
  const [health, setHealth] = useState<HealthResponse | null>(
    initialOfflineDemo ? DEMO_HEALTH : null,
  );
  const [documents, setDocuments] = useState<DocumentRecord[]>(
    initialOfflineDemo ? ALL_DEMO_DOCUMENTS : [],
  );
  const [tocRecords, setTocRecords] = useState<TocNodeRecord[]>([]);
  const [auditLogRecords, setAuditLogRecords] = useState<AuditLogRecord[]>([]);

  const [threads, setThreads] = useState<AuditThread[]>(
    initialOfflineDemo ? INITIAL_DEMO_THREADS : [],
  );
  const [activeThreadId, setActiveThreadId] = useState<string | null>(null);
  const [selectedCitation, setSelectedCitation] =
    useState<SelectedCitationState | null>(null);
  const [evidenceOpen, setEvidenceOpen] = useState(false);
  const [isSubmitting, setIsSubmitting] = useState(false);
  const [submittingThreadId, setSubmittingThreadId] = useState<string | null>(null);
  const submittedThreadId = useRef<string | null>(null);
  const queryAbortRef = useRef<AbortController | null>(null);
  const pendingThreadChanges = useRef(new Set<string>());
  const chatNavigation = useRef(0);
  const prefsHydratedRef = useRef(false);

  const [preferences, setPreferences] = useState<WorkspacePreferences>({
    strictMode: true,
    chartHonestyGuard: true,
    selectedModel: DEMO_HEALTH.llm_model,
    notifyIngestion: true,
    notifyAbstained: true,
  });

  useEffect(() => {
    const stored = readStoredPreferences();
    if (stored) {
      setPreferences((prev) => ({ ...prev, ...stored }));
    }
    prefsHydratedRef.current = true;
  }, []);

  useEffect(() => {
    if (!prefsHydratedRef.current) return;
    writeStoredPreferences(preferences);
  }, [preferences]);

  useEffect(() => {
    return () => {
      queryAbortRef.current?.abort();
      queryAbortRef.current = null;
    };
  }, []);

  useEffect(() => {
    function resetDrag() {
      globalDragDepth.current = 0;
      setGlobalDraggingPdf(false);
    }
    window.addEventListener("dragend", resetDrag);
    window.addEventListener("drop", resetDrag);
    return () => {
      window.removeEventListener("dragend", resetDrag);
      window.removeEventListener("drop", resetDrag);
    };
  }, []);

  useEffect(() => {
    if (initialOfflineDemo || mode !== "demo") return;
    try {
      window.localStorage.setItem(STORAGE_KEY_WORKSPACES, JSON.stringify(baseWorkspaces));
      window.localStorage.setItem(
        STORAGE_KEY_DOC_OVERRIDES,
        JSON.stringify(demoDocOverrides),
      );
      window.localStorage.setItem(
        STORAGE_KEY_DELETED_DOCS,
        JSON.stringify(deletedDocIds),
      );
    } catch {
      // ignore storage quota errors
    }
  }, [baseWorkspaces, demoDocOverrides, deletedDocIds, initialOfflineDemo, mode]);

  const applyLiveHealth = useCallback((data: HealthResponse) => {
    setHealth(data);
    const models = liveChatModels(data);
    setPreferences((prev) => models.includes(prev.selectedModel)
      ? prev
      : { ...prev, selectedModel: data.llm_model });
  }, []);

  const refreshBackendState = useCallback(async () => {
    if (initialOfflineDemo || refreshing.current || submittedThreadId.current) return;
    refreshing.current = true;
    setCheckingHealth(true);
    try {
      const healthRes = await fetchHealth(apiBaseUrl);
      if (!healthRes.online) {
        setHealth(DEMO_HEALTH);
        const saved = readDemoStorage(STORAGE_KEY_WORKSPACES, INITIAL_WORKSPACES);
        const demoWorkspaces = Array.isArray(saved) && saved.length ? saved : INITIAL_WORKSPACES;
        setWorkspaces(demoWorkspaces);
        setActiveWorkspaceId((current) =>
          demoWorkspaces.some((ws) => ws.id === current) || (current === "all" && mode !== "checking")
            ? current
            : demoWorkspaces[0].id,
        );
        setDemoDocOverrides(readDemoStorage(STORAGE_KEY_DOC_OVERRIDES, {}));
        setDeletedDocIds(readDemoStorage(STORAGE_KEY_DELETED_DOCS, []));
        setDocuments(ALL_DEMO_DOCUMENTS);
        if (mode !== "demo") {
          setThreads(INITIAL_DEMO_THREADS);
          if (mode === "live") {
            setPreferences((prev) => ({ ...prev, selectedModel: DEMO_HEALTH.llm_model }));
            setActiveThreadId(null);
            setSelectedCitation(null);
            setEvidenceOpen(false);
            setSelectedAuditRunId(null);
            setInspectDocId(null);
            setInspectDocPage(undefined);
            setLiveOverview(null);
            setSelectedOverviewDocId(null);
          }
        }
        setMode("demo");
        return;
      }

      const [wsResult, docsResult, tocResult, threadsResult, logResult] = await Promise.allSettled([
        fetchWorkspaces(apiBaseUrl).then(async (records) => {
          if (records.length) return { records, createdStarter: false };
          const starter = await createWorkspaceApi(DEFAULT_WORKSPACE, apiBaseUrl);
          return { records: [starter], createdStarter: true };
        }),
        fetchDocuments(apiBaseUrl),
        fetchTocNodes(undefined, apiBaseUrl),
        fetchThreads(undefined, apiBaseUrl),
        fetchAuditLogs({}, apiBaseUrl),
      ]);
      if (mode !== "live") {
        setWorkspaces([]);
        setActiveWorkspaceId("all");
        setDocuments([]);
        setThreads([]);
        setTocRecords([]);
        setAuditLogRecords([]);
        setActiveThreadId(null);
        setSelectedCitation(null);
        setEvidenceOpen(false);
        setSelectedAuditRunId(null);
        setInspectDocId(null);
        setInspectDocPage(undefined);
        setLiveOverview(null);
        setSelectedOverviewDocId(null);
      }
      applyLiveHealth(healthRes.data);
      if (wsResult.status === "fulfilled") {
        const nextWorkspaces = wsResult.value.records.map(toWorkspace);
        setWorkspaces(nextWorkspaces);
        setActiveWorkspaceId((current) => {
          if (wsResult.value.createdStarter) return nextWorkspaces[0].id;
          if (nextWorkspaces.some((ws) => ws.id === current) || (current === "all" && mode === "live")) {
            return current;
          }
          return nextWorkspaces[0].id;
        });
      }
      if (docsResult.status === "fulfilled" && docsResult.value.online) {
        setDocuments(docsResult.value.documents.map(normalizeDocument));
      } else {
        toast.error("Failed to load indexed documents.");
      }
      if (tocResult.status === "fulfilled") setTocRecords(tocResult.value);
      const verifiedLogsByRunId =
        logResult.status === "fulfilled"
          ? new Map(logResult.value.map((log) => [log.run_id, log]))
          : undefined;
      if (logResult.status === "fulfilled") setAuditLogRecords(logResult.value);
      if (threadsResult.status === "fulfilled") {
        setThreads(threadsResult.value.map((t) => toAuditThread(t, verifiedLogsByRunId)));
      }
      for (const result of [wsResult, tocResult, threadsResult, logResult]) {
        if (result.status === "rejected") {
          toast.error(result.reason instanceof Error ? result.reason.message : "Failed to load workspace data.");
        }
      }
      setMode("live");
      setOverviewRefreshNonce((n) => n + 1);
    } finally {
      setCheckingHealth(false);
      refreshing.current = false;
    }
  }, [apiBaseUrl, applyLiveHealth, initialOfflineDemo, mode]);

  useEffect(() => {
    if (mode === "checking") void refreshBackendState();
  }, [mode, refreshBackendState]);

  const anyModalOpen =
    uploadOpen ||
    createWsOpen ||
    Boolean(renameWsTarget) ||
    Boolean(deleteWsTarget) ||
    Boolean(deleteDocTarget) ||
    Boolean(pendingDeleteThread);

  useEffect(() => {
    function onKeyDown(e: KeyboardEvent) {
      if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === "k") {
        if (anyModalOpen) return;
        e.preventDefault();
        setCommandOpen((prev) => !prev);
      }
    }
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [anyModalOpen]);

  const availableChatModels = backendOnline && health ? liveChatModels(health) : undefined;
  const llmReachable = backendOnline && health?.llm_reachable === true;

  const docOverrides = useMemo<Record<string, DocumentDisplayOverride>>(() => {
    if (!backendOnline) return demoDocOverrides;
    return Object.fromEntries(documents.map((doc) => [
      doc.doc_id,
      {
        displayName: doc.display_name && doc.display_name !== doc.filename ? doc.display_name : undefined,
        workspaceId: doc.workspace_id ?? undefined,
      },
    ]));
  }, [backendOnline, demoDocOverrides, documents]);

  const liveTocNodes = useMemo(() => {
    const byId = new Map(documents.map((doc) => [doc.doc_id, doc]));
    return tocRecords.flatMap((node) => {
      const doc = byId.get(node.doc_id);
      return doc ? [toWorkspaceTocNode(node, doc)] : [];
    });
  }, [documents, tocRecords]);

  const workspaces = useMemo(() => {
    if (!backendOnline) return baseWorkspaces;
    const sectionLists = new Map<string, WorkspaceTocNode[]>(
      baseWorkspaces.map((workspace) => [workspace.id, []]),
    );
    const assignments = new Map(documents.map((doc) => [
      doc.doc_id, inferWorkspaceIdForDoc(doc, baseWorkspaces, docOverrides, true),
    ]));
    for (const node of liveTocNodes) {
      sectionLists.get(assignments.get(node.docId) ?? "")?.push(node);
    }
    return baseWorkspaces.map((ws) => ({
      ...ws,
      tocNodes: sectionLists.get(ws.id) ?? [],
    }));
  }, [backendOnline, baseWorkspaces, documents, docOverrides, liveTocNodes]);

  const activeWorkspace = useMemo(
    () =>
      activeWorkspaceId === "all"
        ? null
        : workspaces.find((w) => w.id === activeWorkspaceId) ?? workspaces[0] ?? null,
    [workspaces, activeWorkspaceId],
  );

  const visibleDocuments = useMemo(
    () => backendOnline ? documents : documents.filter((d) => !deletedDocIds.includes(d.doc_id)),
    [backendOnline, documents, deletedDocIds],
  );

  const workspaceDocuments = useMemo(() => {
    if (activeWorkspaceId === "all") return visibleDocuments;
    return visibleDocuments.filter(
      (doc) =>
        inferWorkspaceIdForDoc(doc, workspaces, docOverrides, backendOnline) === activeWorkspaceId,
    );
  }, [visibleDocuments, activeWorkspaceId, workspaces, docOverrides, backendOnline]);

  const workspaceThreads = useMemo(() => {
    if (activeWorkspaceId === "all") return threads;
    return threads.filter((t) => t.workspaceId === activeWorkspaceId);
  }, [threads, activeWorkspaceId]);

  const activeThread = useMemo(() => {
    if (!activeThreadId) return null;
    return workspaceThreads.find((t) => t.id === activeThreadId) ?? null;
  }, [workspaceThreads, activeThreadId]);

  const workspaceTocNodes = useMemo(() => {
    if (activeWorkspace) return activeWorkspace.tocNodes;
    return backendOnline ? liveTocNodes : workspaces.flatMap((w) => w.tocNodes);
  }, [activeWorkspace, backendOnline, liveTocNodes, workspaces]);

  const workspaceAuditLogs = useMemo<AuditLogEntry[]>(() => {
    if (backendOnline) {
      const documentIds = new Set(workspaceDocuments.map((doc) => doc.doc_id));
      const threadsByRun = new Map<string, AuditThread>();
      for (const thread of threads) {
        for (const message of thread.messages) {
          if (message.response) threadsByRun.set(message.response.run_id, thread);
        }
      }
      const entries = new Map<string, AuditLogEntry>();
      for (const log of auditLogRecords) {
        if (activeWorkspaceId !== "all") {
          const explicitWs = log.filters.workspace_id;
          if (explicitWs) {
            if (explicitWs !== activeWorkspaceId) continue;
          } else if (!log.response.citations.some((citation) => documentIds.has(citation.doc_id))) {
            continue;
          }
        }
        if (entries.has(log.run_id)) continue;
        const thread = threadsByRun.get(log.run_id);
        entries.set(log.run_id, {
          runId: log.run_id,
          workspaceId: log.filters.workspace_id ?? thread?.workspaceId ?? activeWorkspaceId,
          threadId: thread?.id ?? "",
          question: log.question,
          timestamp: new Date(log.created_at).toLocaleString("en-US"),
          origin: "live",
          response: log.response,
        });
      }
      return [...entries.values()];
    }
    const entries: AuditLogEntry[] = [];
    for (const thread of workspaceThreads) {
      let lastQuestion = thread.title;
      for (const msg of thread.messages) {
        if (msg.role === "user") {
          lastQuestion = msg.text;
        } else if (msg.role === "assistant" && msg.response) {
          entries.push({
            runId: msg.response.run_id,
            workspaceId: thread.workspaceId,
            threadId: thread.id,
            question: lastQuestion,
            timestamp: msg.timestamp,
            origin: msg.origin ?? "demo",
            response: msg.response,
          });
        }
      }
    }
    return entries;
  }, [activeWorkspaceId, auditLogRecords, backendOnline, threads, workspaceDocuments, workspaceThreads]);

  useEffect(() => {
    if (!backendOnline) {
      setLiveOverview(null);
      return;
    }
    let cancelled = false;
    void fetchWorkspaceOverview(
      activeWorkspaceId,
      { docId: selectedOverviewDocId },
      apiBaseUrl,
    ).then((data) => {
      if (!cancelled) {
        setLiveOverview(data);
      }
    });
    return () => {
      cancelled = true;
    };
  }, [backendOnline, activeWorkspaceId, selectedOverviewDocId, apiBaseUrl, overviewRefreshNonce]);

  const starredCount = useMemo(
    () => workspaceThreads.filter((t) => t.starred).length,
    [workspaceThreads],
  );

  const resolvedOverview = useMemo<WorkspaceOverviewResponse | null>(() => {
    if (backendOnline) return liveOverview;
    return buildDemoWorkspaceOverview(
      activeWorkspace,
      workspaces,
      workspaceDocuments,
      selectedOverviewDocId,
    );
  }, [
    backendOnline,
    liveOverview,
    activeWorkspace,
    workspaces,
    workspaceDocuments,
    selectedOverviewDocId,
  ]);

  function handleSwitchWorkspace(nextId: string | "all") {
    chatNavigation.current++;
    setActiveWorkspaceId(nextId);
    setActiveThreadId(null);
    setSelectedCitation(null);
    setEvidenceOpen(false);
    setInspectDocId(null);
    setInspectDocPage(undefined);
    setSelectedAuditRunId(null);
    setSelectedOverviewDocId(null);
    setScopedDocIds([]);
  }

  async function handleCreateWorkspace(input: WorkspaceCreateInput): Promise<boolean> {
    if (backendOnline) {
      try {
        const workspace = toWorkspace(await createWorkspaceApi(input, apiBaseUrl));
        setWorkspaces((prev) => [...prev, workspace]);
        handleSwitchWorkspace(workspace.id);
        setActiveView("overview");
        toast.success(`Created workspace "${workspace.name}"`);
        return true;
      } catch (err) {
        toast.error(err instanceof Error ? err.message : "Failed to create workspace.");
        return false;
      }
    }
    const id = `ws_${Date.now().toString(36)}`;
    const newWs: CompanyWorkspace = {
      id,
      name: input.name,
      ticker: input.ticker ?? "",
      description: input.description ?? "",
      icon: input.icon ?? "building",
      color: input.color ?? "obsidian",
      createdAt: new Date().toISOString(),
      kpis: [],
      chartSeries: [],
      tocNodes: [],
    };
    setWorkspaces((prev) => [...prev, newWs]);
    handleSwitchWorkspace(id);
    setActiveView("overview");
    toast.success(`Created workspace "${newWs.name}"`);
    return true;
  }

  async function handleRenameWorkspace(
    workspaceId: string,
    updates: {
      name: string;
      ticker: string;
      description: string;
      icon?: WorkspaceIconKey;
      color?: WorkspaceColorKey;
    },
  ): Promise<boolean> {
    if (backendOnline) {
      try {
        const workspace = toWorkspace(await updateWorkspaceApi(workspaceId, updates, apiBaseUrl));
        setWorkspaces((prev) => prev.map((ws) => ws.id === workspaceId ? workspace : ws));
        toast.success(`Updated workspace "${workspace.name}"`);
        return true;
      } catch (err) {
        toast.error(err instanceof Error ? err.message : "Failed to update workspace.");
        return false;
      }
    }
    setWorkspaces((prev) =>
      prev.map((ws) => (ws.id === workspaceId ? { ...ws, ...updates } : ws)),
    );
    toast.success(`Updated workspace "${updates.name}"`);
    return true;
  }

  async function handleDeleteWorkspace(workspaceId: string) {
    if (!backendOnline && workspaces.length === 1) {
      toast.error("Keep at least one workspace active.");
      return;
    }
    if (backendOnline) {
      if (submittedThreadId.current) {
        toast.error("Wait for the current audit to finish before deleting a workspace.");
        return;
      }
      try {
        await deleteWorkspaceApi(workspaceId, apiBaseUrl);
      } catch (err) {
        toast.error(err instanceof Error ? err.message : "Failed to delete workspace.");
        return;
      }
      setDocuments((prev) => prev.map((doc) =>
        doc.workspace_id === workspaceId ? { ...doc, workspace_id: null } : doc,
      ));
    }
    const remaining = workspaces.filter((ws) => ws.id !== workspaceId);
    const nextFallback = remaining[0]?.id ?? "all";
    setWorkspaces((prev) => prev.filter((ws) => ws.id !== workspaceId));
    if (activeWorkspaceId === workspaceId) {
      setActiveWorkspaceId(nextFallback);
      setActiveThreadId(null);
      setSelectedCitation(null);
      setEvidenceOpen(false);
      setInspectDocId(null);
      setInspectDocPage(undefined);
      setSelectedAuditRunId(null);
      setSelectedOverviewDocId(null);
      setScopedDocIds([]);
    }
    setThreads((prev) => prev.filter((t) => t.workspaceId !== workspaceId));
    toast.success("Workspace removed");
  }

  async function handleIngestDocument(input: {
    file: File;
    company: string;
    fiscalYear?: number;
    docType: DocType;
    workspaceId: string;
    displayName?: string;
  }): Promise<{ ok: boolean; error?: string }> {
    if (!backendOnline) {
      return {
        ok: false,
        error:
          "Local backend is offline (http://localhost:8000). Start FastAPI to ingest real PDFs — AuditProof never fabricates indexed filings.",
      };
    }

    try {
      const data = await ingestDocument(
        {
          file: input.file,
          company: input.company,
          ...(typeof input.fiscalYear === "number"
            ? { fiscal_year: input.fiscalYear }
            : {}),
          doc_type: input.docType,
          workspace_id: input.workspaceId,
          display_name: input.displayName,
        },
        apiBaseUrl,
      );

      const newRecord = normalizeDocument({
        doc_id: data.doc_id,
        filename: data.filename,
        display_name: data.display_name,
        workspace_id: data.workspace_id,
        company: data.company,
        fiscal_year: data.fiscal_year,
        doc_type: data.doc_type,
        page_count: data.page_count,
        ingested_at: new Date().toISOString(),
      });
      setDocuments((prev) => [newRecord, ...prev.filter((doc) => doc.doc_id !== newRecord.doc_id)]);

      if (preferences.notifyIngestion) {
        toast.success(`Indexed ${newRecord.display_name || newRecord.filename}`);
      }
    } catch (err) {
      return {
        ok: false,
        error:
          err instanceof Error
            ? err.message
            : "Failed to ingest PDF on local backend.",
      };
    }

    const [tocResult, wsResult, healthResult] = await Promise.allSettled([
      fetchTocNodes(undefined, apiBaseUrl),
      fetchWorkspaces(apiBaseUrl),
      fetchHealth(apiBaseUrl),
    ]);
    if (tocResult.status === "fulfilled") setTocRecords(tocResult.value);
    else toast.error("PDF indexed. Failed to refresh the table of contents.");
    if (wsResult.status === "fulfilled") setWorkspaces(wsResult.value.map(toWorkspace));
    else toast.error("PDF indexed. Failed to refresh workspaces.");
    if (healthResult.status === "fulfilled" && healthResult.value.online) {
      applyLiveHealth(healthResult.value.data);
    }
    setOverviewRefreshNonce((n) => n + 1);
    return { ok: true };
  }

  async function handleUpdateDocOverride(docId: string, patch: DocumentDisplayOverride) {
    if (backendOnline) {
      const current = documents.find((doc) => doc.doc_id === docId);
      if (!current) return;
      try {
        const updated = await updateDocumentApi(docId, {
          display_name: patch.displayName,
          fiscal_year: patch.fiscalYear,
          doc_type: patch.docType,
          workspace_id: patch.workspaceId,
        }, apiBaseUrl);
        setDocuments((prev) => prev.map((doc) => doc.doc_id === docId ? normalizeDocument(updated) : doc));
        if (activeWorkspaceId !== "all" && patch.workspaceId && patch.workspaceId !== activeWorkspaceId) {
          if (selectedOverviewDocId === docId) {
            setSelectedOverviewDocId(null);
          }
          if (inspectDocId === docId) {
            setInspectDocId(null);
            setInspectDocPage(undefined);
          }
          setScopedDocIds((prev) => prev.filter((id) => id !== docId));
        }
        setOverviewRefreshNonce((n) => n + 1);
        toast.success("Filing metadata saved");
      } catch (err) {
        toast.error(err instanceof Error ? err.message : "Failed to update filing metadata.");
      }
      return;
    }
    setDemoDocOverrides((prev) => ({
      ...prev,
      [docId]: { ...prev[docId], ...patch },
    }));
    toast.success("Filing metadata saved");
  }

  function requestDeleteDocument(docId: string) {
    const target = documents.find((d) => d.doc_id === docId) ?? null;
    if (target) setDeleteDocTarget(target);
  }

  async function handleDeleteDocument(docId: string) {
    if (backendOnline) {
      try {
        await deleteDocumentApi(docId, apiBaseUrl);
      } catch (err) {
        toast.error(err instanceof Error ? err.message : "Failed to delete filing.");
        return;
      }
      setDocuments((prev) => prev.filter((doc) => doc.doc_id !== docId));
      setTocRecords((prev) => prev.filter((node) => node.doc_id !== docId));
      setHealth((prev) => prev && {
        ...prev,
        documents_indexed: Math.max(0, prev.documents_indexed - 1),
      });
      if (selectedCitation?.citation.doc_id === docId) {
        setEvidenceOpen(false);
        setSelectedCitation(null);
      }
      if (selectedOverviewDocId === docId) {
        setSelectedOverviewDocId(null);
      }
      if (inspectDocId === docId) {
        setInspectDocId(null);
        setInspectDocPage(undefined);
      }
      setScopedDocIds((prev) => prev.filter((id) => id !== docId));
      setOverviewRefreshNonce((n) => n + 1);
      toast.success("Filing deleted");
      const result = await fetchHealth(apiBaseUrl);
      if (result.online) applyLiveHealth(result.data);
    } else {
      setDeletedDocIds((prev) => (prev.includes(docId) ? prev : [...prev, docId]));
      if (selectedOverviewDocId === docId) {
        setSelectedOverviewDocId(null);
      }
      if (inspectDocId === docId) {
        setInspectDocId(null);
        setInspectDocPage(undefined);
      }
      setScopedDocIds((prev) => prev.filter((id) => id !== docId));
      toast.success("Removed filing from workspace");
    }
  }

  function handleViewPdf(doc: DocumentRecord) {
    const displayName =
      docOverrides[doc.doc_id]?.displayName || doc.display_name || doc.filename;
    const page1Citation: Citation = {
      citation_id: `preview_${doc.doc_id}_p1`,
      doc_id: doc.doc_id,
      filename: displayName,
      company: doc.company,
      fiscal_year: doc.fiscal_year,
      page: 1,
      section: "Page 1 Preview",
      source_type: "text",
      confidence: "EXTRACTED",
      unit_scale: null,
      quote: `${displayName} · Page 1`,
      bbox: [0, 0, 0, 0],
    };
    handleInspectCitation(
      page1Citation,
      `preview_${doc.doc_id}`,
      backendOnline ? "live" : "demo",
    );
  }

  function handleDropPdfFile(file: File) {
    if (!file.name.toLowerCase().endsWith(".pdf") && file.type !== "application/pdf") {
      toast.error("Please drop a PDF file (.pdf).");
      return;
    }
    setDroppedPdfFile(file);
    setUploadOpen(true);
  }

  function handleCreateNewChat(initialDocIds?: string[]) {
    chatNavigation.current++;
    setScopedDocIds(initialDocIds ?? []);
    setActiveThreadId(null);
    setSelectedCitation(null);
    setEvidenceOpen(false);
    setChatSubView("new");
    setActiveView("chat");
  }

  function handleSelectThread(threadId: string) {
    const found = threads.find((t) => t.id === threadId);
    if (!found) return;
    chatNavigation.current++;
    setSelectedAuditRunId(null);
    if (activeWorkspaceId !== "all" && activeWorkspaceId !== found.workspaceId) {
      setActiveWorkspaceId(found.workspaceId);
      setInspectDocId(null);
      setInspectDocPage(undefined);
      setSelectedOverviewDocId(null);
    }
    const targetDocPool =
      activeWorkspaceId === "all"
        ? visibleDocuments
        : visibleDocuments.filter(
            (doc) =>
              inferWorkspaceIdForDoc(doc, workspaces, docOverrides, backendOnline) ===
              found.workspaceId,
          );
    const targetDocIds = new Set(targetDocPool.map((doc) => doc.doc_id));
    const citedDocIds = Array.from(
      new Set(
        found.messages
          .flatMap((m) => m.response?.citations.map((c) => c.doc_id) ?? [])
          .filter((docId) => targetDocIds.has(docId)),
      ),
    );
    setScopedDocIds(citedDocIds.length === 1 ? [citedDocIds[0]] : []);

    setActiveThreadId(threadId);
    setChatSubView("new");
    setActiveView("chat");
    const latestResponseMsg = [...found.messages]
      .reverse()
      .find((m) => Boolean(m.response));
    const latestCit = latestResponseMsg?.response?.citations[0];
    if (latestResponseMsg?.response && latestCit) {
      setSelectedCitation({
        runId: latestResponseMsg.response.run_id,
        citation: latestCit,
        origin: (latestResponseMsg.origin ?? "demo") as RunOrigin,
      });
      setEvidenceOpen(true);
    } else {
      setSelectedCitation(null);
      setEvidenceOpen(false);
    }
  }

  function handleInspectCitation(
    citation: Citation,
    runId = "inspect_01",
    origin: RunOrigin = backendOnline ? "live" : "demo",
  ) {
    chatNavigation.current++;
    setSelectedCitation({ runId, citation, origin });
    setEvidenceOpen(true);
    setChatSubView("new");
    setActiveView("chat");
  }

  async function handleUpdateThread(threadId: string, patch: { title?: string; starred?: boolean }) {
    if (backendOnline) {
      if (submittedThreadId.current === threadId || pendingThreadChanges.current.has(threadId)) return;
      pendingThreadChanges.current.add(threadId);
      try {
        const updated = toAuditThread(await updateThreadApi(threadId, patch, apiBaseUrl));
        setThreads((prev) => prev.map((thread) => thread.id === threadId ? updated : thread));
      } catch (err) {
        toast.error(err instanceof Error ? err.message : "Failed to update conversation.");
        return;
      } finally {
        pendingThreadChanges.current.delete(threadId);
      }
    } else {
      setThreads((prev) => prev.map((thread) => thread.id === threadId ? { ...thread, ...patch } : thread));
    }
    if (patch.title !== undefined) toast.success("Conversation renamed");
  }

  async function handleDeleteThread(threadId: string) {
    if (backendOnline) {
      if (submittedThreadId.current === threadId || pendingThreadChanges.current.has(threadId)) return;
      pendingThreadChanges.current.add(threadId);
      try {
        await deleteThreadApi(threadId, apiBaseUrl);
      } catch (err) {
        toast.error(err instanceof Error ? err.message : "Failed to delete conversation.");
        return;
      } finally {
        pendingThreadChanges.current.delete(threadId);
      }
    }
    setThreads((prev) => prev.filter((thread) => thread.id !== threadId));
    if (activeThreadId === threadId) {
      setActiveThreadId(null);
      setEvidenceOpen(false);
      setSelectedCitation(null);
    }
    toast.success("Conversation deleted");
  }

  function handleCancelQuery() {
    const controller = queryAbortRef.current;
    if (!controller) return;
    controller.abort();
    queryAbortRef.current = null;
  }

  function handleRegenerateMessage(assistantMsgId: string) {
    if (!activeThread || submittedThreadId.current || refreshing.current || mode === "checking") {
      return;
    }
    const msgIdx = activeThread.messages.findIndex((m) => m.id === assistantMsgId);
    if (msgIdx < 0) return;
    let userIdx = -1;
    for (let i = msgIdx - 1; i >= 0; i -= 1) {
      if (activeThread.messages[i].role === "user") {
        userIdx = i;
        break;
      }
    }
    if (userIdx < 0) return;
    const prompt = activeThread.messages[userIdx].text;
    const baseThread: AuditThread = {
      ...activeThread,
      messages: activeThread.messages.slice(0, userIdx),
    };
    void handleSubmitQuestion(prompt, undefined, { baseThread });
  }

  function handleEditAndResubmit(userMsgId: string, updatedQuestion: string) {
    if (!activeThread || submittedThreadId.current || refreshing.current || mode === "checking") {
      return;
    }
    const trimmed = updatedQuestion.trim();
    if (!trimmed) return;
    const userIdx = activeThread.messages.findIndex(
      (m) => m.id === userMsgId && m.role === "user",
    );
    if (userIdx < 0) return;
    const baseThread: AuditThread = {
      ...activeThread,
      messages: activeThread.messages.slice(0, userIdx),
    };
    void handleSubmitQuestion(trimmed, undefined, { baseThread });
  }

  function handleRetryError(userPrompt: string) {
    if (!activeThread || submittedThreadId.current || refreshing.current || mode === "checking") {
      return;
    }
    const trimmed = userPrompt.trim();
    if (!trimmed) return;
    const msgs = [...activeThread.messages];
    if (msgs.length > 0 && msgs[msgs.length - 1].error) {
      msgs.pop();
    }
    if (
      msgs.length > 0 &&
      msgs[msgs.length - 1].role === "user" &&
      msgs[msgs.length - 1].text.trim() === trimmed
    ) {
      msgs.pop();
    }
    const baseThread: AuditThread = {
      ...activeThread,
      messages: msgs,
    };
    void handleSubmitQuestion(trimmed, undefined, { baseThread });
  }

  async function handleSubmitQuestion(
    question: string,
    explicitDocIds?: string[],
    options?: { forceNewThread?: boolean; baseThread?: AuditThread },
  ) {
    if (submittedThreadId.current || refreshing.current || mode === "checking") return;
    const reuseActiveThread =
      options?.baseThread ?? (options?.forceNewThread ? null : activeThread);
    if (reuseActiveThread && pendingThreadChanges.current.has(reuseActiveThread.id)) return;
    const workspace = activeWorkspace ?? workspaces[0];
    if (backendOnline && !workspace) {
      toast.error("Create a workspace before starting an audit chat.");
      return;
    }

    const nowIso = new Date().toISOString();
    const userMessage: AuditChatMessage = {
      id: createUniqueId("msg_u"),
      role: "user",
      text: question,
      timestamp: nowIso,
    };
    const priorHistory = reuseActiveThread
      ? buildConversationHistory(reuseActiveThread.messages)
      : [];
    const thread: AuditThread = reuseActiveThread ? {
      ...reuseActiveThread,
      updatedAt: nowIso,
      messages: [...reuseActiveThread.messages, userMessage],
    } : {
      id: createUniqueId("thread"),
      workspaceId: workspace?.id ?? "ws_apple",
      title: question.length > 48 ? `${question.slice(0, 48)}…` : question,
      scopeLabel: workspace ? `${workspace.name} · ${workspace.ticker}` : "All Workspaces",
      company: workspace?.name ?? "All Workspaces",
      fiscalYears: [],
      starred: false,
      updatedAt: nowIso,
      messages: [userMessage],
    };
    const abortController = new AbortController();
    queryAbortRef.current = abortController;
    const navigation = chatNavigation.current;
    submittedThreadId.current = thread.id;
    setSubmittingThreadId(thread.id);
    setThreads((prev) => reuseActiveThread
      ? prev.map((item) => item.id === thread.id ? thread : item)
      : [thread, ...prev]);
    setActiveThreadId(thread.id);
    setChatSubView("new");
    setActiveView("chat");
    setIsSubmitting(true);

    const workspaceDocIdSet = new Set(workspaceDocuments.map((doc) => doc.doc_id));
    const activeScoped = scopedDocIds.filter((id) => workspaceDocIdSet.has(id));
    const docIds = explicitDocIds && explicitDocIds.length > 0
      ? explicitDocIds
      : activeScoped.length > 0
        ? activeScoped
        : workspaceDocuments.map((doc) => doc.doc_id);
    const request: QueryRequest = {
      question,
      strict_mode: preferences.strictMode,
      model: preferences.selectedModel,
      filters: {
        workspace_id: activeWorkspace?.id,
        doc_ids: docIds.length ? docIds : undefined,
      },
      ...(priorHistory.length > 0 ? { conversation_history: priorHistory } : {}),
    };
    const origin: RunOrigin = backendOnline ? "live" : "demo";
    let userSaved = false;

    try {
      let response: QueryResponse;
      if (backendOnline) {
        await upsertThreadApi(toThreadRecord(thread, nowIso), apiBaseUrl);
        userSaved = true;
        if (abortController.signal.aborted) {
          throw new DOMException("Audit query cancelled.", "AbortError");
        }
        response = (
          await runAuditQuery(request, apiBaseUrl, undefined, abortController.signal)
        ).response;
        const entry: AuditLogRecord = {
          run_id: response.run_id,
          created_at: new Date().toISOString(),
          question,
          filters: request.filters ?? {},
          verdict: response.verdict,
          response,
          latency_ms: response.metrics.latency_ms,
        };
        setAuditLogRecords((prev) => [entry, ...prev.filter((log) => log.run_id !== entry.run_id)]);
      } else {
        response = selectOfflineDemoResponse(question, activeWorkspaceId, activeWorkspace?.name ?? null, docIds);
      }

      const completedIso = new Date().toISOString();
      const completed: AuditThread = {
        ...thread,
        updatedAt: completedIso,
        messages: [...thread.messages, {
          id: createUniqueId("msg_a"),
          role: "assistant",
          text: response.answer,
          timestamp: completedIso,
          response,
          origin,
        }],
      };
      setThreads((prev) => prev.map((item) => item.id === thread.id ? completed : item));

      if (navigation === chatNavigation.current) {
        if (response.citations.length > 0) {
          setSelectedCitation({
            runId: response.run_id,
            citation: response.citations[0],
            origin,
          });
          setEvidenceOpen(true);
        } else {
          setSelectedCitation(null);
          setEvidenceOpen(false);
        }
      }
      if (backendOnline) {
        try {
          await upsertThreadApi(toThreadRecord(completed, completedIso), apiBaseUrl);
        } catch (err) {
          toast.error(err instanceof Error ? err.message : "Failed to save the audit response.");
        }
      }
    } catch (err) {
      const errorIso = new Date().toISOString();
      const wasCancelled = isAbortError(err) || abortController.signal.aborted;
      const failed: AuditThread = {
        ...thread,
        updatedAt: errorIso,
        messages: [...thread.messages, {
          id: createUniqueId("msg_err"),
          role: "assistant",
          text: "",
          timestamp: errorIso,
          error: wasCancelled
            ? "Audit query cancelled."
            : err instanceof Error
              ? err.message
              : "Failed to run the local audit query.",
        }],
      };
      setThreads((prev) => prev.map((item) => item.id === thread.id ? failed : item));
      if (userSaved) {
        try {
          await upsertThreadApi(toThreadRecord(failed, errorIso), apiBaseUrl);
        } catch (saveError) {
          toast.error(saveError instanceof Error ? saveError.message : "Failed to save the conversation.");
        }
      }
    } finally {
      if (queryAbortRef.current === abortController) {
        queryAbortRef.current = null;
      }
      submittedThreadId.current = null;
      setSubmittingThreadId(null);
      setIsSubmitting(false);
    }
  }

  async function handleExportAuditLog(
    runId: string,
    format: AuditLogFormat,
    origin: RunOrigin,
  ) {
    if (origin === "live") {
      try {
        const text = await fetchAuditLog(runId, format, apiBaseUrl);
        downloadBlob(
          text,
          `${runId}.${format === "json" ? "json" : "md"}`,
          format === "json" ? "application/json" : "text/markdown",
        );
        toast.success(`Exported ${runId}.${format === "json" ? "json" : "md"}`);
        return;
      } catch (err) {
        toast.error(
          err instanceof Error ? err.message : "Failed to export audit log.",
        );
        return;
      }
    }

    const match = workspaceAuditLogs.find((e) => e.runId === runId);
    if (!match) {
      toast.error("Audit log entry not found for export.");
      return;
    }
    const content = formatDemoAuditLog(match.response, match.question, format);
    downloadBlob(
      content,
      `${runId}.${format === "json" ? "json" : "md"}`,
      format === "json" ? "application/json" : "text/markdown",
    );
    toast.success(`Exported ${runId}.${format === "json" ? "json" : "md"}`);
  }

  const viewTitle = useMemo(() => {
    switch (activeView) {
      case "overview":
        return "Quick Overview";
      case "chat":
        return chatSubView === "history"
          ? "History"
          : chatSubView === "starred"
            ? "Starred"
            : "Audit Chat";
      case "filings":
        return "Filings";
      case "audit-log":
        return "Audit Log";
      case "settings":
        return "Settings";
    }
  }, [activeView, chatSubView]);

  const inspectedDocRecord = useMemo(() => {
    if (activeView !== "filings" || !inspectDocId) return null;
    return documents.find((d) => d.doc_id === inspectDocId) ?? null;
  }, [activeView, documents, inspectDocId]);

  const inspectedDocTitle = inspectedDocRecord
    ? docOverrides[inspectedDocRecord.doc_id]?.displayName ||
      inspectedDocRecord.display_name ||
      inspectedDocRecord.filename
    : null;

  if (mode === "checking") {
    return <p role="status" className="p-6 text-sm text-muted-foreground">Connecting to the local API…</p>;
  }

  const connectionLabel = llmReachable
    ? `Local · ${preferences.selectedModel}`
    : backendOnline ? "API online · Ollama offline" : "Offline demo · Local";
  const connectionTooltip = backendOnline && !llmReachable
    ? "Start Ollama to run live audits."
    : connectionLabel;

  const activeColorStyle = activeWorkspace
    ? getWorkspaceColorStyle(activeWorkspace.color)
    : null;

  return (
    <SidebarProvider defaultOpen className="h-screen w-screen overflow-hidden bg-sidebar">
      {/* ── Charcoal Gray Collapsible Sidebar (sidebar-07 + dashboard-01) ─── */}
      <Sidebar collapsible="icon" variant="inset">
        <SidebarHeader>
          {/* Option-A Company Workspace Switcher (sidebar-07 TeamSwitcher style) */}
          <SidebarMenu>
            <SidebarMenuItem>
              <DropdownMenu>
                <DropdownMenuTrigger asChild>
                  <SidebarMenuButton
                    size="lg"
                    aria-label="Switch company workspace"
                    className="rounded-xl px-2 data-[state=open]:bg-sidebar-accent data-[state=open]:text-sidebar-accent-foreground"
                  >
                    <div
                      className={cn(
                        "flex aspect-square size-9 shrink-0 items-center justify-center rounded-lg shadow-xs",
                        activeColorStyle
                          ? activeColorStyle.badgeClass
                          : "bg-foreground text-background",
                      )}
                    >
                      <WorkspaceIcon workspace={activeWorkspace} className="size-5" />
                    </div>
                    <div className="grid flex-1 text-left leading-tight">
                      <span className="truncate text-sm font-semibold text-foreground">
                        {activeWorkspace ? activeWorkspace.name : "All Workspaces"}
                      </span>
                      <span className="truncate text-xs text-muted-foreground">
                        {activeWorkspace
                          ? `${activeWorkspace.ticker} · ${workspaceDocuments.length} ${
                              workspaceDocuments.length === 1 ? "filing" : "filings"
                            }`
                          : `${workspaces.length} workspaces`}
                      </span>
                    </div>
                    <IconSelector className="ml-auto size-4 text-muted-foreground" stroke={1.75} />
                  </SidebarMenuButton>
                </DropdownMenuTrigger>
                <DropdownMenuContent
                  align="start"
                  side="right"
                  sideOffset={10}
                  className="w-72 rounded-xl border-border bg-popover p-1.5 shadow-2xl"
                >
                  <DropdownMenuLabel className="px-2.5 py-2 text-xs font-medium text-muted-foreground">
                    Workspaces
                  </DropdownMenuLabel>
                  <DropdownMenuGroup className="flex flex-col gap-0.5">
                    {workspaces.map((ws) => {
                      const docCount = visibleDocuments.filter(
                        (d) =>
                          inferWorkspaceIdForDoc(d, workspaces, docOverrides, backendOnline) ===
                          ws.id,
                      ).length;
                      const isSelected = activeWorkspaceId === ws.id;
                      const wsColorStyle = getWorkspaceColorStyle(ws.color);
                      return (
                        <DropdownMenuItem
                          key={ws.id}
                          onClick={() => handleSwitchWorkspace(ws.id)}
                          className="gap-3 rounded-lg px-2.5 py-2.5"
                        >
                          <div
                            className={cn(
                              "flex size-8 shrink-0 items-center justify-center rounded-lg border",
                              wsColorStyle.subtleBadgeClass,
                            )}
                          >
                            <WorkspaceIcon workspace={ws} className="size-4" />
                          </div>
                          <div className="flex min-w-0 flex-1 flex-col">
                            <span className="truncate text-sm font-medium text-foreground">
                              {ws.name}
                            </span>
                            <span className="text-xs text-muted-foreground">
                              {ws.ticker} · {docCount} {docCount === 1 ? "filing" : "filings"}
                            </span>
                          </div>
                          {isSelected && (
                            <IconCheck className="size-4 shrink-0 text-foreground" stroke={2} />
                          )}
                        </DropdownMenuItem>
                      );
                    })}
                    <DropdownMenuItem
                      onClick={() => handleSwitchWorkspace("all")}
                      className="gap-3 rounded-lg px-2.5 py-2.5"
                    >
                      <div className="flex size-8 shrink-0 items-center justify-center rounded-lg border border-border bg-background text-foreground">
                        <IconStack2 className="size-4" stroke={1.8} />
                      </div>
                      <div className="flex min-w-0 flex-1 flex-col">
                        <span className="text-sm font-medium text-foreground">
                          All Workspaces
                        </span>
                        <span className="text-xs text-muted-foreground">
                          Compare across companies
                        </span>
                      </div>
                      {activeWorkspaceId === "all" && (
                        <IconCheck className="size-4 shrink-0 text-foreground" stroke={2} />
                      )}
                    </DropdownMenuItem>
                  </DropdownMenuGroup>

                  <DropdownMenuSeparator className="my-1.5" />

                  <DropdownMenuGroup className="flex flex-col gap-0.5">
                    {activeWorkspace && (
                      <>
                        <DropdownMenuItem
                          onClick={() => setRenameWsTarget(activeWorkspace)}
                          className="gap-3 rounded-lg px-2.5 py-2"
                        >
                          <div className="flex size-7 shrink-0 items-center justify-center rounded-md border border-border bg-transparent">
                            <IconPencil className="size-3.5 text-muted-foreground" stroke={1.75} />
                          </div>
                          <span className="text-sm text-foreground">
                            Customize {activeWorkspace.name}
                          </span>
                        </DropdownMenuItem>
                        {(backendOnline || workspaces.length > 1) && (
                          <DropdownMenuItem
                            variant="destructive"
                            onClick={() => setDeleteWsTarget(activeWorkspace)}
                            className="gap-3 rounded-lg px-2.5 py-2"
                          >
                            <div className="flex size-7 shrink-0 items-center justify-center rounded-md border border-red-500/20 bg-transparent">
                              <IconTrash className="size-3.5" stroke={1.75} />
                            </div>
                            <span className="text-sm">Delete workspace</span>
                          </DropdownMenuItem>
                        )}
                      </>
                    )}
                    <DropdownMenuItem
                      onClick={() => setCreateWsOpen(true)}
                      className="gap-3 rounded-lg px-2.5 py-2"
                    >
                      <div className="flex size-7 shrink-0 items-center justify-center rounded-md border border-border bg-transparent">
                        <IconPlus className="size-4 text-muted-foreground" stroke={1.9} />
                      </div>
                      <span className="text-sm font-medium text-muted-foreground">
                        Create workspace
                      </span>
                    </DropdownMenuItem>
                  </DropdownMenuGroup>
                </DropdownMenuContent>
              </DropdownMenu>
            </SidebarMenuItem>

            {/* Crisp white dashboard-01 primary CTA */}
            <SidebarMenuItem className="pt-1">
              <SidebarMenuButton
                tooltip="Upload PDF filing"
                onClick={() => setUploadOpen(true)}
                className="h-10 rounded-lg bg-primary px-3 font-medium text-primary-foreground shadow-xs hover:bg-primary/90 hover:text-primary-foreground active:bg-primary/90 active:text-primary-foreground"
              >
                <IconCirclePlusFilled className="size-[18px]" />
                <span>Upload PDF</span>
              </SidebarMenuButton>
            </SidebarMenuItem>
          </SidebarMenu>
        </SidebarHeader>

        {/* Spacious Workspace-Scoped Navigation with Refined Tabler Icons */}
        <SidebarContent>
          <SidebarGroup>
            <SidebarGroupLabel>Workspace</SidebarGroupLabel>
            <SidebarMenu>
              <SidebarMenuItem>
                <SidebarMenuButton
                  tooltip="Quick Overview"
                  isActive={activeView === "overview"}
                  aria-current={activeView === "overview" ? "page" : undefined}
                  onClick={() => setActiveView("overview")}
                >
                  <IconDashboard stroke={1.75} />
                  <span>Quick Overview</span>
                </SidebarMenuButton>
              </SidebarMenuItem>

              <Collapsible
                open={chatNavOpen}
                onOpenChange={setChatNavOpen}
                className="group/collapsible"
              >
                <SidebarMenuItem>
                  <div className="relative flex items-center">
                    <SidebarMenuButton
                      tooltip="Audit Chat"
                      isActive={activeView === "chat"}
                      aria-current={activeView === "chat" ? "page" : undefined}
                      onClick={() => {
                        setActiveView("chat");
                        setChatNavOpen(true);
                      }}
                      className="pr-8"
                    >
                      <IconMessageCircleSpark stroke={1.75} />
                      <span>Audit Chat</span>
                    </SidebarMenuButton>
                    <CollapsibleTrigger asChild>
                      <button
                        type="button"
                        aria-label={
                          chatNavOpen
                            ? "Collapse Audit Chat menu"
                            : "Expand Audit Chat menu"
                        }
                        className="absolute right-1.5 inline-flex size-6 cursor-pointer items-center justify-center rounded-md text-muted-foreground transition-colors hover:bg-sidebar-accent hover:text-foreground group-data-[collapsible=icon]:hidden"
                      >
                        <IconChevronRight
                          className="size-4 transition-transform duration-200 group-data-[state=open]/collapsible:rotate-90"
                          stroke={1.75}
                        />
                      </button>
                    </CollapsibleTrigger>
                  </div>
                  <CollapsibleContent>
                    <SidebarMenuSub>
                      <SidebarMenuSubItem>
                        <SidebarMenuSubButton
                          asChild
                          isActive={
                            activeView === "chat" &&
                            chatSubView === "new" &&
                            !activeThread
                          }
                        >
                          <button
                            type="button"
                            onClick={() => handleCreateNewChat()}
                            className="flex w-full cursor-pointer items-center gap-2 text-left"
                          >
                            <IconEdit className="size-3.5 text-muted-foreground" stroke={1.75} />
                            <span>New Chat</span>
                          </button>
                        </SidebarMenuSubButton>
                      </SidebarMenuSubItem>
                      <SidebarMenuSubItem>
                        <SidebarMenuSubButton
                          asChild
                          isActive={activeView === "chat" && chatSubView === "history"}
                        >
                          <button
                            type="button"
                            onClick={() => {
                              setActiveView("chat");
                              setChatSubView("history");
                            }}
                            className="flex w-full cursor-pointer items-center justify-between text-left"
                          >
                            <span className="flex items-center gap-2">
                              <IconHistory
                                className="size-3.5 text-muted-foreground"
                                stroke={1.75}
                              />
                              <span>History</span>
                            </span>
                            <span className="tabular-nums font-mono text-xs text-muted-foreground">
                              {workspaceThreads.length}
                            </span>
                          </button>
                        </SidebarMenuSubButton>
                      </SidebarMenuSubItem>
                      <SidebarMenuSubItem>
                        <SidebarMenuSubButton
                          asChild
                          isActive={activeView === "chat" && chatSubView === "starred"}
                        >
                          <button
                            type="button"
                            onClick={() => {
                              setActiveView("chat");
                              setChatSubView("starred");
                            }}
                            className="flex w-full cursor-pointer items-center justify-between text-left"
                          >
                            <span className="flex items-center gap-2">
                              <IconBookmark
                                className="size-3.5 text-muted-foreground"
                                stroke={1.75}
                              />
                              <span>Starred</span>
                            </span>
                            <span className="tabular-nums font-mono text-xs text-muted-foreground">
                              {starredCount}
                            </span>
                          </button>
                        </SidebarMenuSubButton>
                      </SidebarMenuSubItem>
                    </SidebarMenuSub>
                  </CollapsibleContent>
                </SidebarMenuItem>
              </Collapsible>

              <SidebarMenuItem>
                <SidebarMenuButton
                  tooltip="Filings"
                  isActive={activeView === "filings"}
                  aria-current={activeView === "filings" ? "page" : undefined}
                  onClick={() => {
                    setInspectDocId(null);
                    setInspectDocPage(undefined);
                    setActiveView("filings");
                  }}
                >
                  <IconFiles stroke={1.75} />
                  <span>Filings</span>
                </SidebarMenuButton>
                <SidebarMenuBadge className="tabular-nums font-mono text-xs">
                  {workspaceDocuments.length}
                </SidebarMenuBadge>
              </SidebarMenuItem>

              <SidebarMenuItem>
                <SidebarMenuButton
                  tooltip="Audit Log"
                  isActive={activeView === "audit-log"}
                  aria-current={activeView === "audit-log" ? "page" : undefined}
                  onClick={() => setActiveView("audit-log")}
                >
                  <IconShieldCheck stroke={1.75} />
                  <span>Audit Log</span>
                </SidebarMenuButton>
                <SidebarMenuBadge className="tabular-nums font-mono text-xs">
                  {workspaceAuditLogs.length}
                </SidebarMenuBadge>
              </SidebarMenuItem>

              <SidebarMenuItem>
                <SidebarMenuButton
                  tooltip="Settings"
                  isActive={activeView === "settings"}
                  aria-current={activeView === "settings" ? "page" : undefined}
                  onClick={() => setActiveView("settings")}
                >
                  <IconAdjustmentsHorizontal stroke={1.75} />
                  <span>Settings</span>
                </SidebarMenuButton>
              </SidebarMenuItem>
            </SidebarMenu>
          </SidebarGroup>
        </SidebarContent>

        {/* Footer: Search + Local Engine Indicator */}
        <SidebarFooter>
          <SidebarMenu>
            <SidebarMenuItem>
              <SidebarMenuButton
                tooltip="Search workspace (Ctrl+K)"
                aria-label="Search workspace"
                onClick={() => setCommandOpen(true)}
              >
                <IconSearch stroke={1.75} />
                <span>Search</span>
                <kbd className="ml-auto rounded-md border border-border bg-background/70 px-1.5 py-0.5 font-mono text-[11px] text-muted-foreground">
                  Ctrl K
                </kbd>
              </SidebarMenuButton>
            </SidebarMenuItem>
            <SidebarMenuItem>
              <SidebarMenuButton
                tooltip={connectionTooltip}
                onClick={() => setActiveView("settings")}
              >
                <span
                  className={cn("size-2 shrink-0 rounded-full", llmReachable ? "bg-emerald-400" : "bg-amber-400")}
                />
                <span className="truncate font-mono text-xs text-muted-foreground">
                  {connectionLabel}
                </span>
              </SidebarMenuButton>
            </SidebarMenuItem>
          </SidebarMenu>
        </SidebarFooter>
        <SidebarRail />
      </Sidebar>

      {/* ── Elevated Main Inset Canvas (exact dashboard-01) ─────────────── */}
      <SidebarInset
        className="relative flex h-full min-h-0 flex-col overflow-hidden border border-border bg-background md:m-2.5 md:ml-0 md:rounded-2xl"
        onDragEnter={(e) => {
          if (uploadOpen || !e.dataTransfer.types.includes("Files")) return;
          e.preventDefault();
          globalDragDepth.current += 1;
          setGlobalDraggingPdf(true);
        }}
        onDragOver={(e) => {
          if (uploadOpen || !e.dataTransfer.types.includes("Files")) return;
          e.preventDefault();
          e.dataTransfer.dropEffect = "copy";
        }}
        onDragLeave={(e) => {
          if (uploadOpen || !e.dataTransfer.types.includes("Files")) return;
          e.preventDefault();
          globalDragDepth.current = Math.max(0, globalDragDepth.current - 1);
          if (globalDragDepth.current === 0) {
            setGlobalDraggingPdf(false);
          }
        }}
        onDrop={(e) => {
          if (uploadOpen) return;
          const file = e.dataTransfer.files?.[0];
          globalDragDepth.current = 0;
          setGlobalDraggingPdf(false);
          if (!file) return;
          e.preventDefault();
          handleDropPdfFile(file);
        }}
      >
        {globalDraggingPdf && (
          <div className="pointer-events-none absolute inset-3 z-40 flex flex-col items-center justify-center gap-3 rounded-xl border-2 border-dashed border-emerald-400/70 bg-background/90 backdrop-blur-xs">
            <div className="flex size-12 items-center justify-center rounded-xl border border-emerald-500/40 bg-emerald-500/15 text-emerald-700 dark:text-emerald-300">
              <IconUpload className="size-6" stroke={1.75} />
            </div>
            <p className="text-sm font-medium text-foreground">
              Drop PDF to upload into {activeWorkspace ? activeWorkspace.name : "AuditProof"}
            </p>
            <p className="text-xs text-muted-foreground">
              Runs local 4-lane indexing (PyMuPDF, tables, OCR, charts)
            </p>
          </div>
        )}
        {/* Clean Minimal 56px Header Bar */}
        <header className="flex h-14 shrink-0 items-center justify-between gap-4 border-b border-border px-5">
          <div className="flex min-w-0 items-center gap-2.5">
            <SidebarTrigger className="-ml-1 text-muted-foreground hover:text-foreground" />
            <Separator orientation="vertical" className="mx-1 h-4" />
            <Breadcrumb>
              <BreadcrumbList>
                <BreadcrumbItem className="hidden sm:inline-flex">
                  <button
                    type="button"
                    onClick={() => setActiveView("overview")}
                    className="inline-flex cursor-pointer items-center gap-1.5 text-sm text-muted-foreground transition-colors hover:text-foreground"
                  >
                    {activeColorStyle && (
                      <span
                        className={cn("size-2 shrink-0 rounded-full", activeColorStyle.dotClass)}
                        aria-hidden="true"
                      />
                    )}
                    <span>
                      {activeWorkspace ? activeWorkspace.name : "All Workspaces"}
                    </span>
                  </button>
                </BreadcrumbItem>
                <BreadcrumbSeparator className="hidden sm:inline-flex" />
                {activeView === "filings" && inspectedDocTitle ? (
                  <>
                    <BreadcrumbItem>
                      <button
                        type="button"
                        onClick={() => {
                          setInspectDocId(null);
                          setInspectDocPage(undefined);
                        }}
                        className="cursor-pointer text-sm text-muted-foreground transition-colors hover:text-foreground"
                      >
                        Filings
                      </button>
                    </BreadcrumbItem>
                    <BreadcrumbSeparator />
                    <BreadcrumbItem className="min-w-0">
                      <BreadcrumbPage className="truncate text-sm font-medium text-foreground">
                        {inspectedDocTitle}
                      </BreadcrumbPage>
                    </BreadcrumbItem>
                  </>
                ) : (
                  <BreadcrumbItem>
                    <BreadcrumbPage className="text-sm font-medium text-foreground">
                      {viewTitle}
                    </BreadcrumbPage>
                  </BreadcrumbItem>
                )}
              </BreadcrumbList>
            </Breadcrumb>
          </div>

          <div className="flex items-center gap-1.5">
            <Button
              type="button"
              variant="ghost"
              size="sm"
              onClick={() => setCommandOpen(true)}
              className="h-8 gap-2 rounded-lg px-2.5 text-xs text-muted-foreground hover:text-foreground"
            >
              <IconSearch className="size-3.5" stroke={1.8} />
              <span className="hidden sm:inline">Search</span>
              <kbd className="rounded border border-border bg-card px-1.5 py-0.5 font-mono text-[10px]">
                Ctrl K
              </kbd>
            </Button>
            <ThemeToggle />
          </div>
        </header>

        {/* Active View Surface */}
        <main className="flex min-h-0 flex-1 flex-col overflow-hidden bg-background">
          {activeView === "overview" && (
            <QuickOverview
              workspace={activeWorkspace}
              allWorkspaces={workspaces}
              backendOnline={backendOnline}
              documents={workspaceDocuments}
              docOverrides={docOverrides}
              auditLogs={workspaceAuditLogs}
              overview={resolvedOverview}
              selectedOverviewDocId={selectedOverviewDocId}
              onSelectOverviewDocId={setSelectedOverviewDocId}
              onInspectCitation={(cit, runId) =>
                handleInspectCitation(cit, runId, backendOnline ? "live" : "demo")
              }
              onOpenUpload={() => setUploadOpen(true)}
              onDropPdfFile={handleDropPdfFile}
              onAskWorkspace={(prompt, explicitDocIds) => {
                if (prompt) {
                  if (explicitDocIds && explicitDocIds.length > 0) {
                    setScopedDocIds(explicitDocIds);
                  }
                  void handleSubmitQuestion(prompt, explicitDocIds, { forceNewThread: true });
                } else {
                  handleCreateNewChat(
                    explicitDocIds && explicitDocIds.length > 0 ? explicitDocIds : undefined,
                  );
                }
              }}
              onOpenFiling={(doc) => {
                setInspectDocId(doc.doc_id);
                setInspectDocPage(undefined);
                setActiveView("filings");
              }}
              onViewPdf={(doc) => {
                setInspectDocId(doc.doc_id);
                setInspectDocPage(undefined);
                setActiveView("filings");
              }}
              onRenameFiling={(doc) => {
                setInspectDocId(doc.doc_id);
                setInspectDocPage(undefined);
                setActiveView("filings");
              }}
              onDeleteFiling={requestDeleteDocument}
              onOpenAuditRun={(entry) => {
                setSelectedAuditRunId(entry.runId);
                setActiveView("audit-log");
              }}
            />
          )}

          {activeView === "chat" && (
            <ChatView
              workspace={activeWorkspace}
              chatSubView={chatSubView}
              threads={workspaceThreads}
              activeThread={activeThread}
              documents={workspaceDocuments}
              docOverrides={docOverrides}
              scopedDocIds={scopedDocIds}
              onChangeScopedDocIds={setScopedDocIds}
              selectedCitation={selectedCitation}
              evidenceOpen={evidenceOpen}
              strictMode={preferences.strictMode}
              selectedModel={preferences.selectedModel}
              availableModels={availableChatModels}
              llmReachable={llmReachable}
              backendOnline={backendOnline}
              apiBaseUrl={apiBaseUrl}
              isSubmitting={isSubmitting}
              submittingThreadId={submittingThreadId}
              onChangeSubView={setChatSubView}
              onSelectThread={handleSelectThread}
              onCreateNewChat={() => handleCreateNewChat()}
              onToggleStarThread={(id) => {
                const thread = threads.find((item) => item.id === id);
                if (thread) void handleUpdateThread(id, { starred: !thread.starred });
              }}
              onRenameThread={(id, title) => void handleUpdateThread(id, { title })}
              onDeleteThread={(id) => void handleDeleteThread(id)}
              onRequestDeleteThread={setPendingDeleteThread}
              onSubmitQuestion={(q, opts) =>
                void handleSubmitQuestion(
                  q,
                  opts?.ignoreScope ? workspaceDocuments.map((d) => d.doc_id) : undefined,
                )
              }
              onCancelQuery={handleCancelQuery}
              onRegenerateMessage={handleRegenerateMessage}
              onEditAndResubmit={handleEditAndResubmit}
              onRetryError={handleRetryError}
              onOpenSettings={() => setActiveView("settings")}
              onOpenFullReader={(docId, page) => {
                setInspectDocId(docId);
                setInspectDocPage(page);
                setActiveView("filings");
              }}
              onSelectCitation={(runId, cit, origin) =>
                handleInspectCitation(cit, runId, origin)
              }
              onToggleEvidence={setEvidenceOpen}
              onToggleStrictMode={() =>
                setPreferences((p) => ({ ...p, strictMode: !p.strictMode }))
              }
              onChangeModel={(model) =>
                setPreferences((p) => ({ ...p, selectedModel: model }))
              }
              onOpenUpload={() => setUploadOpen(true)}
              onExportAuditLog={(runId, format, origin) =>
                void handleExportAuditLog(runId, format, origin)
              }
            />
          )}

          {activeView === "filings" && (
            <DocumentsView
              workspace={activeWorkspace}
              allWorkspaces={workspaces}
              documents={workspaceDocuments}
              docOverrides={docOverrides}
              tocNodes={workspaceTocNodes}
              initialInspectDocId={inspectDocId}
              initialPage={inspectDocPage}
              backendOnline={backendOnline}
              apiBaseUrl={apiBaseUrl}
              onOpenUpload={() => setUploadOpen(true)}
              onDropPdfFile={handleDropPdfFile}
              onCloseInspector={() => {
                setInspectDocId(null);
                setInspectDocPage(undefined);
              }}
              onUpdateDocumentOverride={handleUpdateDocOverride}
              onDeleteDocument={requestDeleteDocument}
              onViewPdf={handleViewPdf}
              onInspectCitation={(cit, runId) =>
                handleInspectCitation(cit, runId, backendOnline ? "live" : "demo")
              }
              onAskAboutDocument={(doc) => handleCreateNewChat([doc.doc_id])}
              onAuditDocument={(doc) => {
                const name = docOverrides[doc.doc_id]?.displayName || doc.display_name || doc.filename;
                setScopedDocIds([doc.doc_id]);
                void handleSubmitQuestion(
                  `Summarize key audited financial figures in ${name}`,
                  [doc.doc_id],
                  { forceNewThread: true },
                );
              }}
            />
          )}

          {activeView === "audit-log" && (
            <AuditLogView
              entries={workspaceAuditLogs}
              initialSelectedRunId={selectedAuditRunId}
              onExportAuditLog={(runId, format, origin) =>
                void handleExportAuditLog(runId, format, origin)
              }
              onInspectCitation={(cit, runId, origin) =>
                handleInspectCitation(cit, runId, origin)
              }
              onOpenInChat={handleSelectThread}
            />
          )}

          {activeView === "settings" && (
            <SettingsView
              workspace={activeWorkspace}
              documentCount={workspaceDocuments.length}
              health={health}
              backendOnline={backendOnline}
              llmReachable={llmReachable}
              availableModels={availableChatModels}
              checkingHealth={checkingHealth}
              preferences={preferences}
              onRefreshHealth={() => void refreshBackendState()}
              onRenameWorkspace={handleRenameWorkspace}
              onRequestDeleteWorkspace={(ws) => setDeleteWsTarget(ws)}
              onUpdatePreferences={(patch) =>
                setPreferences((prev) => ({ ...prev, ...patch }))
              }
            />
          )}
        </main>
      </SidebarInset>

      {/* ── Modals & Global Command Palette ─────────────────────────────── */}
      <CommandPalette
        open={commandOpen}
        onOpenChange={setCommandOpen}
        workspaces={workspaces}
        activeWorkspaceId={activeWorkspaceId}
        documents={workspaceDocuments}
        docOverrides={docOverrides}
        tocNodes={workspaceTocNodes}
        threads={workspaceThreads}
        auditLogs={workspaceAuditLogs}
        onSelectWorkspace={handleSwitchWorkspace}
        onCreateWorkspace={() => setCreateWsOpen(true)}
        onNavigate={(view) => {
          if (view === "filings") {
            setInspectDocId(null);
            setInspectDocPage(undefined);
          }
          setActiveView(view);
        }}
        onOpenDocument={(doc) => {
          setInspectDocId(doc.doc_id);
          setInspectDocPage(undefined);
          setActiveView("filings");
        }}
        onAuditDocument={(doc) => {
          const name = docOverrides[doc.doc_id]?.displayName || doc.display_name || doc.filename;
          setScopedDocIds([doc.doc_id]);
          void handleSubmitQuestion(
            `Audit key figures in ${name}`,
            [doc.doc_id],
            { forceNewThread: true },
          );
        }}
        onRunQuickPrompt={(prompt) => {
          setScopedDocIds([]);
          void handleSubmitQuestion(
            prompt,
            workspaceDocuments.map((d) => d.doc_id),
            { forceNewThread: true },
          );
        }}
        onNewChat={() => handleCreateNewChat()}
        onSelectTocNode={(node) =>
          handleInspectCitation(
            node.citation,
            `toc_${node.id}`,
            backendOnline ? "live" : "demo",
          )
        }
        onSelectThread={handleSelectThread}
        onSelectAuditRun={(entry) => {
          setSelectedAuditRunId(entry.runId);
          setActiveView("audit-log");
        }}
        onOpenUpload={() => setUploadOpen(true)}
      />

      <CreateWorkspaceDialog
        open={createWsOpen}
        onOpenChange={setCreateWsOpen}
        onCreate={handleCreateWorkspace}
      />

      <RenameWorkspaceDialog
        workspace={renameWsTarget}
        open={Boolean(renameWsTarget)}
        onOpenChange={(open) => {
          if (!open) setRenameWsTarget(null);
        }}
        onRename={handleRenameWorkspace}
      />

      <DeleteWorkspaceDialog
        workspace={deleteWsTarget}
        backendOnline={backendOnline}
        open={Boolean(deleteWsTarget)}
        onOpenChange={(open) => {
          if (!open) setDeleteWsTarget(null);
        }}
        onConfirmDelete={handleDeleteWorkspace}
      />

      <DeleteDocumentDialog
        documentTitle={
          deleteDocTarget
            ? docOverrides[deleteDocTarget.doc_id]?.displayName ||
              deleteDocTarget.display_name ||
              deleteDocTarget.filename
            : null
        }
        backendOnline={backendOnline}
        open={Boolean(deleteDocTarget)}
        onOpenChange={(open) => {
          if (!open) setDeleteDocTarget(null);
        }}
        onConfirmDelete={() => {
          if (deleteDocTarget) {
            void handleDeleteDocument(deleteDocTarget.doc_id);
          }
        }}
      />

      <DeleteThreadDialog
        threadTitle={pendingDeleteThread?.title ?? null}
        messageCount={pendingDeleteThread?.messages.length}
        open={Boolean(pendingDeleteThread)}
        onOpenChange={(open) => {
          if (!open) setPendingDeleteThread(null);
        }}
        onConfirmDelete={() => {
          if (pendingDeleteThread) {
            void handleDeleteThread(pendingDeleteThread.id);
          }
        }}
      />

      <UploadPdfDialog
        open={uploadOpen}
        onOpenChange={(open) => {
          setUploadOpen(open);
          if (!open) setDroppedPdfFile(null);
        }}
        workspaces={workspaces}
        activeWorkspaceId={activeWorkspace?.id ?? workspaces[0]?.id ?? ""}
        backendOnline={backendOnline}
        apiBaseUrl={apiBaseUrl}
        initialFile={droppedPdfFile}
        onIngestDocument={handleIngestDocument}
      />
    </SidebarProvider>
  );
}
