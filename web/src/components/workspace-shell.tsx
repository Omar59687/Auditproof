"use client";

import React, { useCallback, useEffect, useMemo, useRef, useState } from "react";
import {
  Bell,
  ChevronDown,
  FileText,
  MessageSquare,
  PanelLeft,
  RefreshCw,
  Search,
  SlidersHorizontal,
  Sparkles,
  SquarePen,
} from "lucide-react";
import type {
  AuditLogFormat,
  Citation,
  DocType,
  DocumentRecord,
  HealthResponse,
  IngestResponse,
} from "@/lib/api-types";
import {
  DEFAULT_API_BASE_URL,
  fetchAuditLog,
  fetchDocuments,
  formatDemoAuditLog,
  ingestDocument,
  runAuditQuery,
  simulateDemoQuery,
} from "@/lib/api-client";
import {
  DEMO_DOCUMENTS,
  DEMO_HEALTH,
  INITIAL_DEMO_THREADS,
} from "@/lib/fixtures";
import type {
  AuditThread,
  NavView,
  NotificationItem,
  RunOrigin,
  SelectedCitationState,
  WorkspacePreferences,
} from "@/lib/workspace-types";
import { AuditProofMark } from "./audit-brand-icon";
import { AgentsView } from "./agents-view";
import { ChatView } from "./chat-view";
import { CommandPalette } from "./command-palette";
import { DocumentsView } from "./documents-view";
import { NotificationsView } from "./notifications-view";
import { SettingsView } from "./settings-view";

interface AuditProofWorkspaceProps {
  /** Skip initial network check in unit tests to keep tests instant and deterministic. */
  initialOfflineDemo?: boolean;
}

const INITIAL_NOTIFICATIONS: NotificationItem[] = [
  {
    id: "notif-ingest-aapl-2023",
    kind: "ingestion",
    title: "PDF indexing completed",
    summary: "AAPL_FY2023_10K.pdf is ready to query (80 pages, 38 tables).",
    detail:
      "Indexed AAPL_FY2023_10K.pdf locally across all four lanes: 214 text chunks, 38 normalized financial tables, 0 OCR pages, 4 chart VLM crops (tagged INFERRED), and 26 TOC tree nodes.",
    timestamp: "Just now",
    read: false,
    targetView: "documents",
    relatedDocId: "aapl_2023_10k",
  },
  {
    id: "notif-abstain-jordan",
    kind: "abstention",
    title: "Hard abstention triggered",
    summary:
      "Q4 regional breakdown for Jordan abstained due to missing audited evidence.",
    detail:
      "Stage 1 deterministic evidence_coverage check halted the response after inspecting Item 7 MD&A and Note 11 Segment Information in Apple's FY2023 Form 10-K. Zero unverified claims were returned.",
    timestamp: "6m ago",
    read: false,
    targetView: "chat",
    relatedThreadId: "thread-jordan-abstain",
    relatedRunId: "run_20261225_002",
  },
  {
    id: "notif-verified-sales",
    kind: "verified",
    title: "Audit run verified",
    summary: "Apple FY22–23 net sales (−2.80% YoY) passed all 3 gate checks.",
    detail:
      "Python math sandbox verified (rev_2023 - rev_2022) / rev_2022 * 100 = -2.8005% against Item 8 Consolidated Statements of Operations (PDF p. 31, printed p. 28). Citation existence, numeric grounding, and entailment checks all passed.",
    timestamp: "12m ago",
    read: true,
    targetView: "chat",
    relatedThreadId: "thread-apple-yoy",
    relatedRunId: "run_20261225_001",
  },
];

const NAV_ITEMS: Array<{
  id: NavView;
  label: string;
  shortcut: string;
  icon: React.ComponentType<{ className?: string; strokeWidth?: number }>;
}> = [
  { id: "chat", label: "Chat", shortcut: "G C", icon: MessageSquare },
  { id: "agents", label: "Agents", shortcut: "G A", icon: Sparkles },
  { id: "documents", label: "Documents / PDFs", shortcut: "G D", icon: FileText },
  { id: "notifications", label: "Notifications", shortcut: "G N", icon: Bell },
  {
    id: "settings",
    label: "Connections & Settings",
    shortcut: "G S",
    icon: SlidersHorizontal,
  },
];

function downloadTextFile(filename: string, content: string, mime: string) {
  if (typeof window === "undefined" || typeof document === "undefined") return;
  const blob = new Blob([content], { type: mime });
  const url = URL.createObjectURL(blob);
  const a = document.createElement("a");
  a.href = url;
  a.download = filename;
  document.body.appendChild(a);
  a.click();
  a.remove();
  URL.revokeObjectURL(url);
}

function getLatestCitationForThread(
  thread: AuditThread | undefined,
): SelectedCitationState | null {
  if (!thread) return null;
  for (let i = thread.messages.length - 1; i >= 0; i -= 1) {
    const msg = thread.messages[i];
    if (msg.response && msg.response.citations.length > 0) {
      return {
        runId: msg.response.run_id,
        citation: msg.response.citations[0],
        origin: msg.origin ?? "live",
      };
    }
  }
  return null;
}

export function AuditProofWorkspace({
  initialOfflineDemo = false,
}: AuditProofWorkspaceProps) {
  const [activeView, setActiveView] = useState<NavView>("chat");
  const [mobileNavOpen, setMobileNavOpen] = useState(false);
  const [workspaceMenuOpen, setWorkspaceMenuOpen] = useState(false);
  const [commandOpen, setCommandOpen] = useState(false);

  const [health, setHealth] = useState<HealthResponse>(DEMO_HEALTH);
  const [backendOnline, setBackendOnline] = useState(false);
  const [isRefreshingHealth, setIsRefreshingHealth] = useState(false);

  const [documents, setDocuments] = useState<DocumentRecord[]>(DEMO_DOCUMENTS);
  const [documentsError, setDocumentsError] = useState<string | null>(null);
  const [isUploading, setIsUploading] = useState(false);
  const [lastIngest, setLastIngest] = useState<IngestResponse | null>(null);
  const [uploadError, setUploadError] = useState<string | null>(null);

  const [threads, setThreads] = useState<AuditThread[]>(INITIAL_DEMO_THREADS);
  const [activeThreadId, setActiveThreadId] = useState<string>(
    INITIAL_DEMO_THREADS[0].id,
  );
  // Scope pending state & selected citations per thread so switching mid-flight never leaks
  const [pendingThreads, setPendingThreads] = useState<Record<string, boolean>>(
    {},
  );
  const [selectedCitationsByThread, setSelectedCitationsByThread] = useState<
    Record<string, SelectedCitationState | null>
  >(() => ({
    [INITIAL_DEMO_THREADS[0].id]: getLatestCitationForThread(
      INITIAL_DEMO_THREADS[0],
    ),
    [INITIAL_DEMO_THREADS[1].id]: getLatestCitationForThread(
      INITIAL_DEMO_THREADS[1],
    ),
    [INITIAL_DEMO_THREADS[2].id]: getLatestCitationForThread(
      INITIAL_DEMO_THREADS[2],
    ),
  }));

  const [notifications, setNotifications] =
    useState<NotificationItem[]>(INITIAL_NOTIFICATIONS);

  const [preferences, setPreferences] = useState<WorkspacePreferences>({
    notifyIngestion: true,
    notifyAbstained: true,
  });

  const [toast, setToast] = useState<string | null>(null);
  const workspaceMenuRef = useRef<HTMLDivElement | null>(null);
  const sidebarNavRef = useRef<HTMLElement | null>(null);

  const showToast = useCallback((message: string) => {
    setToast(message);
  }, []);

  useEffect(() => {
    if (!toast) return;
    const timer = window.setTimeout(() => setToast(null), 3600);
    return () => window.clearTimeout(timer);
  }, [toast]);

  const refreshBackendState = useCallback(async () => {
    setIsRefreshingHealth(true);
    setDocumentsError(null);
    try {
      const probeRes = await fetch("/api/backend-status", {
        method: "GET",
        cache: "no-store",
      });
      const probe = (await probeRes.json()) as {
        reachable: boolean;
        health?: HealthResponse;
      };

      if (!probe.reachable || !probe.health) {
        setBackendOnline(false);
        setHealth(DEMO_HEALTH);
        return;
      }

      setBackendOnline(true);
      setHealth(probe.health);

      const docsRes = await fetchDocuments(DEFAULT_API_BASE_URL);
      if (docsRes.online) {
        // Apply live backend documents faithfully even when empty ([])
        setDocuments(docsRes.documents);
      } else {
        setDocumentsError(docsRes.error ?? "Failed to fetch indexed documents.");
      }
    } catch {
      setBackendOnline(false);
      setHealth(DEMO_HEALTH);
    } finally {
      setIsRefreshingHealth(false);
    }
  }, []);

  useEffect(() => {
    if (initialOfflineDemo) return;
    void refreshBackendState();
  }, [initialOfflineDemo, refreshBackendState]);

  // Global Cmd/Ctrl+K + Escape; G-chord navigation scoped to focused sidebar nav
  useEffect(() => {
    let gChordActive = false;
    let gTimer: number | null = null;

    function handleKeyDown(e: KeyboardEvent) {
      if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === "k") {
        e.preventDefault();
        setCommandOpen((prev) => !prev);
        return;
      }
      if (e.key === "Escape") {
        setWorkspaceMenuOpen(false);
        setMobileNavOpen(false);
        gChordActive = false;
        return;
      }

      if (e.metaKey || e.ctrlKey || e.altKey) return;
      const inSidebarNav =
        sidebarNavRef.current !== null &&
        sidebarNavRef.current.contains(document.activeElement);
      if (!inSidebarNav) return;

      const key = e.key.toLowerCase();
      if (gChordActive) {
        gChordActive = false;
        if (gTimer) window.clearTimeout(gTimer);
        if (key === "c") setActiveView("chat");
        else if (key === "a") setActiveView("agents");
        else if (key === "d") setActiveView("documents");
        else if (key === "n") setActiveView("notifications");
        else if (key === "s") setActiveView("settings");
        return;
      }

      if (key === "g") {
        gChordActive = true;
        if (gTimer) window.clearTimeout(gTimer);
        gTimer = window.setTimeout(() => {
          gChordActive = false;
        }, 900);
      }
    }

    function handleMouseDown(e: MouseEvent) {
      if (
        workspaceMenuRef.current &&
        !workspaceMenuRef.current.contains(e.target as Node)
      ) {
        setWorkspaceMenuOpen(false);
      }
    }

    window.addEventListener("keydown", handleKeyDown);
    window.addEventListener("mousedown", handleMouseDown);
    return () => {
      if (gTimer) window.clearTimeout(gTimer);
      window.removeEventListener("keydown", handleKeyDown);
      window.removeEventListener("mousedown", handleMouseDown);
    };
  }, []);

  const unreadCount = useMemo(
    () => notifications.filter((n) => !n.read).length,
    [notifications],
  );

  const activeSelectedCitation =
    selectedCitationsByThread[activeThreadId] ?? null;

  const handleSelectThread = useCallback(
    (threadId: string) => {
      setActiveThreadId(threadId);
      setActiveView("chat");
      setSelectedCitationsByThread((prev) => {
        if (threadId in prev) return prev;
        const found = threads.find((t) => t.id === threadId);
        return {
          ...prev,
          [threadId]: getLatestCitationForThread(found),
        };
      });
    },
    [threads],
  );

  const handleSelectCitation = useCallback(
    (runId: string, citation: Citation, origin: RunOrigin) => {
      setSelectedCitationsByThread((prev) => ({
        ...prev,
        [activeThreadId]: { runId, citation, origin },
      }));
    },
    [activeThreadId],
  );

  const handleNewChat = useCallback(() => {
    const existingEmpty = threads.find((t) => t.messages.length === 0);
    if (existingEmpty) {
      setActiveThreadId(existingEmpty.id);
      setActiveView("chat");
      return;
    }
    const newId = `thread-${Date.now()}`;
    const defaultCompany = documents[0]?.company ?? "Apple Inc.";
    const defaultYears = Array.from(
      new Set(
        documents
          .filter((d) => d.company === defaultCompany)
          .map((d) => d.fiscal_year)
          .filter((y) => y > 0),
      ),
    ).sort((a, b) => a - b);

    const freshThread: AuditThread = {
      id: newId,
      title: "New audit chat",
      scopeLabel: `${defaultCompany.replace(/\s+Inc\.?$/i, "")} · FY22–23`,
      company: defaultCompany,
      fiscalYears: defaultYears.length > 0 ? defaultYears : [2022, 2023],
      docIds: [],
      messages: [],
    };
    setThreads((prev) => [freshThread, ...prev]);
    setSelectedCitationsByThread((prev) => ({ ...prev, [newId]: null }));
    setActiveThreadId(newId);
    setActiveView("chat");
  }, [documents, threads]);

  const handleSubmitQuestion = useCallback(
    async (
      question: string,
      options: { company: string; fiscalYears: number[]; docIds?: string[] },
    ) => {
      const targetThreadId = activeThreadId;
      const nowLabel = new Date().toLocaleTimeString([], {
        hour: "2-digit",
        minute: "2-digit",
      });
      const userMsgId = `msg-u-${Date.now()}`;

      setThreads((prev) =>
        prev.map((t) => {
          if (t.id !== targetThreadId) return t;
          const nextTitle =
            t.messages.length === 0
              ? question.slice(0, 44) + (question.length > 44 ? "…" : "")
              : t.title;
          return {
            ...t,
            title: nextTitle,
            company: options.company,
            fiscalYears: options.fiscalYears,
            docIds: options.docIds ?? t.docIds ?? [],
            messages: [
              ...t.messages,
              { id: userMsgId, role: "user", text: question, timestamp: nowLabel },
            ],
          };
        }),
      );

      setPendingThreads((prev) => ({ ...prev, [targetThreadId]: true }));
      try {
        const queryPayload = {
          question,
          filters: {
            company: options.company || undefined,
            fiscal_years:
              options.fiscalYears.length > 0 ? options.fiscalYears : undefined,
            doc_ids: options.docIds ?? [],
          },
          strict_mode: true,
        };

        if (backendOnline) {
          // Live backend path: NEVER silently fake a demo VERIFIED answer on error
          const result = await runAuditQuery(queryPayload, DEFAULT_API_BASE_URL);
          const assistantMsgId = `msg-a-${Date.now()}`;
          setThreads((prev) =>
            prev.map((t) =>
              t.id === targetThreadId
                ? {
                    ...t,
                    messages: [
                      ...t.messages,
                      {
                        id: assistantMsgId,
                        role: "assistant",
                        text: result.response.answer,
                        timestamp: nowLabel,
                        response: result.response,
                        origin: "live",
                      },
                    ],
                  }
                : t,
            ),
          );

          // Update citation strictly for originating thread
          setSelectedCitationsByThread((prev) => ({
            ...prev,
            [targetThreadId]:
              result.response.citations.length > 0
                ? {
                    runId: result.response.run_id,
                    citation: result.response.citations[0],
                    origin: "live",
                  }
                : null,
          }));

          if (
            result.response.verdict === "ABSTAINED" &&
            preferences.notifyAbstained
          ) {
            setNotifications((prev) => [
              {
                id: `notif-abs-${Date.now()}`,
                kind: "abstention",
                title: "Hard abstention triggered",
                summary:
                  result.response.abstention_reason ||
                  "Insufficient verified evidence.",
                detail: `Question: "${question}". ${result.response.abstention_reason ?? ""}`,
                timestamp: "Just now",
                read: false,
                targetView: "chat",
                relatedThreadId: targetThreadId,
                relatedRunId: result.response.run_id,
              },
              ...prev,
            ]);
          }
        } else {
          // Explicitly labeled offline demo sample path
          const demoResponse = simulateDemoQuery(queryPayload);
          const assistantMsgId = `msg-a-${Date.now()}`;
          setThreads((prev) =>
            prev.map((t) =>
              t.id === targetThreadId
                ? {
                    ...t,
                    messages: [
                      ...t.messages,
                      {
                        id: assistantMsgId,
                        role: "assistant",
                        text: demoResponse.answer,
                        timestamp: nowLabel,
                        response: demoResponse,
                        origin: "demo",
                      },
                    ],
                  }
                : t,
            ),
          );

          setSelectedCitationsByThread((prev) => ({
            ...prev,
            [targetThreadId]:
              demoResponse.citations.length > 0
                ? {
                    runId: demoResponse.run_id,
                    citation: demoResponse.citations[0],
                    origin: "demo",
                  }
                : null,
          }));

          if (
            demoResponse.verdict === "ABSTAINED" &&
            preferences.notifyAbstained
          ) {
            setNotifications((prev) => [
              {
                id: `notif-abs-${Date.now()}`,
                kind: "abstention",
                title: "Hard abstention triggered",
                summary:
                  demoResponse.abstention_reason ||
                  "Insufficient verified evidence.",
                detail: `Question: "${question}". ${demoResponse.abstention_reason ?? ""}`,
                timestamp: "Just now",
                read: false,
                targetView: "chat",
                relatedThreadId: targetThreadId,
                relatedRunId: demoResponse.run_id,
              },
              ...prev,
            ]);
          }
        }
      } catch (err) {
        const errMsg =
          err instanceof Error
            ? err.message
            : "Audit query failed against the local backend.";
        setThreads((prev) =>
          prev.map((t) =>
            t.id === targetThreadId
              ? {
                  ...t,
                  messages: [
                    ...t.messages,
                    {
                      id: `msg-err-${Date.now()}`,
                      role: "assistant",
                      text: errMsg,
                      error: errMsg,
                      timestamp: nowLabel,
                    },
                  ],
                }
              : t,
          ),
        );
      } finally {
        setPendingThreads((prev) => ({ ...prev, [targetThreadId]: false }));
      }
    },
    [activeThreadId, backendOnline, preferences.notifyAbstained],
  );

  const handleIngestFile = useCallback(
    async (input: {
      file: File;
      company?: string;
      fiscal_year?: number;
      doc_type: DocType;
    }): Promise<boolean> => {
      setIsUploading(true);
      setUploadError(null);
      setLastIngest(null);
      try {
        if (!input.file.name.toLowerCase().endsWith(".pdf")) {
          throw new Error("Only PDF filings (.pdf) are supported for ingestion.");
        }

        if (!backendOnline) {
          throw new Error(
            "Local AuditProof backend is offline — start FastAPI on http://localhost:8000 to ingest PDFs locally.",
          );
        }

        // Require a genuine 201 Created response from FastAPI; NEVER fabricate stats
        const ingested = await ingestDocument(input, DEFAULT_API_BASE_URL);
        setLastIngest(ingested);

        const newRecord: DocumentRecord = {
          doc_id: ingested.doc_id,
          filename: ingested.filename,
          company: ingested.company,
          fiscal_year: ingested.fiscal_year,
          doc_type: ingested.doc_type,
          page_count: ingested.page_count,
          ingested_at: new Date().toISOString(),
        };
        setDocuments((prev) => [
          newRecord,
          ...prev.filter((d) => d.doc_id !== newRecord.doc_id),
        ]);
        setHealth((prev) => ({
          ...prev,
          documents_indexed: prev.documents_indexed + 1,
        }));

        if (preferences.notifyIngestion) {
          setNotifications((prev) => [
            {
              id: `notif-ing-${Date.now()}`,
              kind: "ingestion",
              title: "PDF indexing completed",
              summary: `${ingested.filename} indexed (${ingested.stats.tables_extracted} tables, ${ingested.stats.text_chunks} chunks).`,
              detail: `Completed 4-lane ingestion for ${ingested.filename} (${ingested.company}, FY${ingested.fiscal_year}) in ${ingested.stats.ingest_ms} ms.`,
              timestamp: "Just now",
              read: false,
              targetView: "documents",
              relatedDocId: ingested.doc_id,
            },
            ...prev,
          ]);
        }
        showToast(`Indexed ${ingested.filename}`);
        return true;
      } catch (err) {
        const message =
          err instanceof Error ? err.message : "Failed to ingest PDF filing.";
        setUploadError(message);
        showToast(message);
        return false;
      } finally {
        setIsUploading(false);
      }
    },
    [backendOnline, preferences.notifyIngestion, showToast],
  );

  const handleQuickUploadPdf = useCallback(
    (file: File) => {
      void handleIngestFile({ file, doc_type: "10-K" });
    },
    [handleIngestFile],
  );

  const handleAuditDocument = useCallback(
    (doc: DocumentRecord) => {
      const newId = `thread-doc-${doc.doc_id}-${Date.now()}`;
      const newThread: AuditThread = {
        id: newId,
        title: `${doc.company} FY${doc.fiscal_year} audit`,
        scopeLabel: `${doc.company.replace(/\s+Inc\.?$/i, "")} · FY${doc.fiscal_year}`,
        company: doc.company,
        fiscalYears: doc.fiscal_year > 0 ? [doc.fiscal_year] : [],
        docIds: [doc.doc_id],
        messages: [],
      };
      setThreads((prev) => [newThread, ...prev]);
      setSelectedCitationsByThread((prev) => ({ ...prev, [newId]: null }));
      setActiveThreadId(newId);
      setActiveView("chat");
      showToast(`Scoped audit chat to ${doc.filename}`);
    },
    [showToast],
  );

  const handleRunQuickPrompt = useCallback(
    (prompt: string) => {
      setActiveView("chat");
      void handleSubmitQuestion(prompt, {
        company: documents[0]?.company ?? "Apple Inc.",
        fiscalYears: [2022, 2023],
        docIds: [],
      });
    },
    [documents, handleSubmitQuestion],
  );

  const handleExportAuditLog = useCallback(
    async (runId: string, format: AuditLogFormat, origin: RunOrigin) => {
      const ext = format === "json" ? "json" : "md";
      const mime =
        format === "json"
          ? "application/json;charset=utf-8"
          : "text/markdown;charset=utf-8";

      if (origin === "live") {
        // Live runs MUST fetch the real persisted audit log — never silently fake a partial file
        try {
          const content = await fetchAuditLog(runId, format, DEFAULT_API_BASE_URL);
          downloadTextFile(`${runId}.${ext}`, content, mime);
          showToast(`Exported ${runId}.${ext}`);
        } catch (err) {
          showToast(
            err instanceof Error
              ? err.message
              : `Could not export live audit log ${runId}.`,
          );
        }
        return;
      }

      // Demo sample export explicitly labeled as sample
      for (const thread of threads) {
        const idx = thread.messages.findIndex(
          (m) => m.response?.run_id === runId,
        );
        if (idx !== -1) {
          const msg = thread.messages[idx];
          const prevQuestion = thread.messages[idx - 1]?.text ?? thread.title;
          if (msg.response) {
            const content = formatDemoAuditLog(msg.response, prevQuestion, format);
            downloadTextFile(`${runId}-demo.${ext}`, content, mime);
            showToast(`Exported sample trace ${runId}-demo.${ext}`);
            return;
          }
        }
      }
    },
    [showToast, threads],
  );

  const handleUpdatePreferences = useCallback(
    (patch: Partial<WorkspacePreferences>) => {
      setPreferences((prev) => ({ ...prev, ...patch }));
    },
    [],
  );

  const handleSelectNotification = useCallback((id: string) => {
    setNotifications((prev) =>
      prev.map((n) => (n.id === id ? { ...n, read: true } : n)),
    );
  }, []);

  const handleMarkAllRead = useCallback(() => {
    setNotifications((prev) => prev.map((n) => ({ ...n, read: true })));
  }, []);

  const handleOpenNotificationTarget = useCallback(
    (item: NotificationItem) => {
      if (item.relatedThreadId) {
        handleSelectThread(item.relatedThreadId);
        return;
      }
      if (item.targetView) {
        setActiveView(item.targetView);
      }
    },
    [handleSelectThread],
  );

  const sidebarContent = (
    <div className="flex h-full w-[var(--sidebar-width)] shrink-0 flex-col bg-[var(--bg-shell)] px-[var(--row-inset-x)] pt-2 pb-3 select-none">
      {/* Compact Top-Left Workspace Bar: exact 43px height matching main panel header center */}
      <div className="mb-1 flex h-[var(--header-height)] items-center justify-between gap-1 px-1">
        <div className="relative min-w-0" ref={workspaceMenuRef}>
          <button
            type="button"
            onClick={() => setWorkspaceMenuOpen((o) => !o)}
            aria-expanded={workspaceMenuOpen}
            className="linear-transition flex h-[28px] max-w-[152px] cursor-pointer items-center gap-2 rounded-[7px] px-1.5 text-[13px] font-medium text-[var(--text-primary)] hover:bg-[var(--bg-elevated-hover)]"
          >
            <AuditProofMark size={18} />
            <span className="truncate">AuditProof</span>
            <ChevronDown
              className="h-3 w-3 shrink-0 text-[var(--text-muted)]"
              strokeWidth={1.7}
              aria-hidden="true"
            />
          </button>

          {workspaceMenuOpen && (
            <div
              role="menu"
              aria-label="Workspace menu"
              className="absolute top-[34px] left-0 z-40 w-[236px] rounded-[10px] border border-[var(--border-solid)] bg-[var(--bg-elevated)] p-1.5 shadow-[var(--shadow-popover)]"
            >
              <div className="px-2.5 py-1.5">
                <div className="text-[12px] font-medium text-[var(--text-primary)]">
                  AuditProof Local
                </div>
                <div className="text-[11px] text-[var(--text-muted)]">
                  {backendOnline
                    ? `Live FastAPI · ${health.llm_model}`
                    : "Offline demo · Sample fixtures"}
                </div>
              </div>
              <div className="my-1 border-t border-[var(--border-hairline)]" />
              <button
                type="button"
                role="menuitem"
                onClick={() => {
                  setActiveView("settings");
                  setWorkspaceMenuOpen(false);
                }}
                className="linear-transition flex w-full cursor-pointer items-center justify-between rounded-[6px] px-2.5 py-1.5 text-[12px] text-[var(--text-secondary)] hover:bg-[var(--bg-active-row)] hover:text-[var(--text-primary)]"
              >
                <span>Connections &amp; Settings</span>
                <span className="text-[11px] text-[var(--text-muted)]">G S</span>
              </button>
              <button
                type="button"
                role="menuitem"
                onClick={() => {
                  setCommandOpen(true);
                  setWorkspaceMenuOpen(false);
                }}
                className="linear-transition flex w-full cursor-pointer items-center justify-between rounded-[6px] px-2.5 py-1.5 text-[12px] text-[var(--text-secondary)] hover:bg-[var(--bg-active-row)] hover:text-[var(--text-primary)]"
              >
                <span>Search workspace</span>
                <span className="text-[11px] text-[var(--text-muted)]">Ctrl K</span>
              </button>
              <button
                type="button"
                role="menuitem"
                onClick={() => {
                  void refreshBackendState();
                  setWorkspaceMenuOpen(false);
                }}
                className="linear-transition flex w-full cursor-pointer items-center justify-between rounded-[6px] px-2.5 py-1.5 text-[12px] text-[var(--text-secondary)] hover:bg-[var(--bg-active-row)] hover:text-[var(--text-primary)]"
              >
                <span>Reconnect local API</span>
                <RefreshCw className="h-3 w-3 text-[var(--text-muted)]" aria-hidden="true" />
              </button>
            </div>
          )}
        </div>

        {/* Right rail micro-actions: Search + New Chat */}
        <div className="flex items-center gap-1">
          <button
            type="button"
            aria-label="Search workspace"
            title="Search workspace (Ctrl+K)"
            onClick={() => setCommandOpen(true)}
            className="linear-transition inline-flex h-[28px] w-[28px] cursor-pointer items-center justify-center rounded-[7px] text-[var(--text-muted)] hover:bg-[var(--bg-elevated-hover)] hover:text-[var(--text-primary)]"
          >
            <Search className="h-3.5 w-3.5" strokeWidth={1.6} aria-hidden="true" />
          </button>

          <button
            type="button"
            aria-label="New chat"
            title="New audit chat"
            onClick={() => {
              handleNewChat();
              setMobileNavOpen(false);
            }}
            className="linear-transition inline-flex h-[28px] w-[28px] cursor-pointer items-center justify-center rounded-[7px] border border-[var(--border-subtle)] bg-[var(--bg-elevated)] text-[var(--text-secondary)] hover:border-[var(--border-solid-hover)] hover:bg-[var(--bg-control)] hover:text-[var(--text-primary)]"
          >
            <SquarePen className="h-3.5 w-3.5" strokeWidth={1.6} aria-hidden="true" />
          </button>
        </div>
      </div>

      {/* Primary Sidebar Navigation — 28px slim smooth-rounded Linear rows */}
      <nav
        ref={sidebarNavRef}
        aria-label="Workspace navigation"
        className="flex flex-col gap-0.5"
      >
        {NAV_ITEMS.map((item) => {
          const Icon = item.icon;
          const active = activeView === item.id;
          return (
            <button
              key={item.id}
              type="button"
              aria-current={active ? "page" : undefined}
              onClick={() => {
                setActiveView(item.id);
                setMobileNavOpen(false);
              }}
              className={`linear-transition flex h-[var(--sidebar-row-height)] w-full cursor-pointer items-center justify-between rounded-[var(--radius-control)] px-2.5 text-left text-[13px] font-medium ${
                active
                  ? "bg-[var(--bg-active-row)] text-[var(--text-primary)]"
                  : "text-[var(--text-secondary)] hover:bg-[var(--bg-elevated-hover)] hover:text-[var(--text-primary)]"
              }`}
            >
              <span className="flex min-w-0 items-center gap-2.5">
                <Icon
                  className={`h-3.5 w-3.5 shrink-0 ${
                    active
                      ? "text-[var(--icon-accent-indigo)]"
                      : "text-[var(--text-muted)]"
                  }`}
                  strokeWidth={1.6}
                />
                <span className="truncate">{item.label}</span>
              </span>

              {item.id === "notifications" && unreadCount > 0 && (
                <span
                  aria-label={`${unreadCount} unread notifications`}
                  className="h-[6px] w-[6px] shrink-0 rounded-full bg-[var(--accent-primary)]"
                />
              )}
            </button>
          );
        })}
      </nav>

      {/* Bottom local runtime status footer */}
      <div className="mt-auto pt-3">
        <button
          type="button"
          onClick={() => {
            setActiveView("settings");
            setMobileNavOpen(false);
          }}
          className="linear-transition flex h-[28px] w-full cursor-pointer items-center gap-2 rounded-[var(--radius-control)] px-2.5 text-[12px] text-[var(--text-muted)] hover:bg-[var(--bg-elevated-hover)] hover:text-[var(--text-secondary)]"
        >
          <span
            aria-hidden="true"
            className={`h-[6px] w-[6px] shrink-0 rounded-full ${
              backendOnline
                ? "bg-[var(--semantic-green-ink)]"
                : "bg-[var(--text-quiet)]"
            }`}
          />
          <span className="truncate">
            {backendOnline
              ? `Local · ${health.llm_provider === "ollama" ? "Ollama" : health.llm_provider}`
              : "Local · Demo mode"}
          </span>
        </button>
      </div>
    </div>
  );

  return (
    <div className="flex h-screen w-screen overflow-hidden bg-[var(--bg-shell)]">
      {/* Desktop persistent left sidebar (244px) */}
      <aside className="hidden h-full md:flex">{sidebarContent}</aside>

      {/* Mobile slide-over rail */}
      {mobileNavOpen && (
        <div className="fixed inset-0 z-40 flex md:hidden">
          <div className="relative z-10 h-full border-r border-[var(--border-subtle)] bg-[var(--bg-shell)] shadow-[var(--shadow-modal)]">
            {sidebarContent}
          </div>
          <button
            type="button"
            aria-label="Close navigation drawer"
            className="flex-1 bg-black/60"
            onClick={() => setMobileNavOpen(false)}
          />
        </div>
      )}

      {/* Right Floating 12px-Rounded Main Panel (#121213 with 1px solid #212224 border) */}
      <main className="flex min-w-0 flex-1 flex-col p-2 md:pl-0">
        {/* Compact mobile top toggle strip */}
        <div className="mb-1.5 flex items-center justify-between px-1 md:hidden">
          <button
            type="button"
            aria-label="Open navigation menu"
            onClick={() => setMobileNavOpen(true)}
            className="inline-flex h-[30px] cursor-pointer items-center gap-2 rounded-[7px] px-2 text-[13px] font-medium text-[var(--text-primary)] hover:bg-[var(--bg-elevated-hover)]"
          >
            <PanelLeft className="h-4 w-4 text-[var(--text-muted)]" aria-hidden="true" />
            <span>AuditProof</span>
          </button>
          <button
            type="button"
            aria-label="Open quick search"
            onClick={() => setCommandOpen(true)}
            className="inline-flex h-[30px] w-[30px] cursor-pointer items-center justify-center rounded-[7px] text-[var(--text-muted)] hover:bg-[var(--bg-elevated-hover)]"
          >
            <Search className="h-3.5 w-3.5" aria-hidden="true" />
          </button>
        </div>

        <div className="linear-main-panel flex min-h-0 flex-1 flex-col overflow-hidden">
          {activeView === "chat" && (
            <ChatView
              threads={threads}
              activeThreadId={activeThreadId}
              onSelectThread={handleSelectThread}
              onNewChat={handleNewChat}
              documents={documents}
              onSubmitQuestion={handleSubmitQuestion}
              isSubmitting={Boolean(pendingThreads[activeThreadId])}
              selectedCitation={activeSelectedCitation}
              onSelectCitation={handleSelectCitation}
              onExportAuditLog={handleExportAuditLog}
              onQuickUploadPdf={handleQuickUploadPdf}
              uploadError={uploadError}
              onDismissUploadError={() => setUploadError(null)}
              backendOnline={backendOnline}
            />
          )}

          {activeView === "settings" && (
            <SettingsView
              health={health}
              backendOnline={backendOnline}
              documents={documents}
              preferences={preferences}
              onUpdatePreferences={handleUpdatePreferences}
              onOpenDocuments={() => setActiveView("documents")}
              onUploadPdf={handleQuickUploadPdf}
              uploadError={uploadError}
              onDismissUploadError={() => setUploadError(null)}
              onRefreshHealth={refreshBackendState}
              isRefreshingHealth={isRefreshingHealth}
              isUploading={isUploading}
            />
          )}

          {activeView === "documents" && (
            <DocumentsView
              documents={documents}
              backendOnline={backendOnline}
              documentsError={documentsError}
              isUploading={isUploading}
              lastIngest={lastIngest}
              uploadError={uploadError}
              onDismissUploadFeedback={() => {
                setLastIngest(null);
                setUploadError(null);
              }}
              onIngestFile={handleIngestFile}
              onAuditDocument={handleAuditDocument}
            />
          )}

          {activeView === "agents" && (
            <AgentsView
              health={health}
              backendOnline={backendOnline}
              threads={threads}
              onOpenThread={handleSelectThread}
              onExportAuditLog={handleExportAuditLog}
            />
          )}

          {activeView === "notifications" && (
            <NotificationsView
              notifications={notifications}
              onSelectNotification={handleSelectNotification}
              onMarkAllRead={handleMarkAllRead}
              onOpenTarget={handleOpenNotificationTarget}
            />
          )}
        </div>
      </main>

      {/* Command Palette (Ctrl+K / Cmd+K) */}
      <CommandPalette
        open={commandOpen}
        onClose={() => setCommandOpen(false)}
        documents={documents}
        onNavigate={(view) => {
          setActiveView(view);
          setCommandOpen(false);
        }}
        onAuditDocument={(doc) => {
          handleAuditDocument(doc);
          setCommandOpen(false);
        }}
        onRunQuickPrompt={(prompt) => {
          handleRunQuickPrompt(prompt);
          setCommandOpen(false);
        }}
        onNewChat={() => {
          handleNewChat();
          setCommandOpen(false);
        }}
      />

      {/* Quiet bottom-right toast feedback */}
      {toast && (
        <div
          role="status"
          aria-live="polite"
          className="fixed right-5 bottom-5 z-50 rounded-[8px] border border-[var(--border-solid)] bg-[var(--bg-elevated)] px-3.5 py-2 text-[12px] font-medium text-[var(--text-primary)] shadow-[var(--shadow-popover)]"
        >
          {toast}
        </div>
      )}
    </div>
  );
}
