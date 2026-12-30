"use client";

import React, { useEffect, useMemo, useRef, useState } from "react";
import {
  IconAlertTriangle,
  IconArrowUp,
  IconBookmark,
  IconBookmarkFilled,
  IconCheck,
  IconChevronDown,
  IconCopy,
  IconCpu,
  IconDownload,
  IconEdit,
  IconFiles,
  IconFileSearch,
  IconHistory,
  IconLayoutSidebarRightCollapse,
  IconLayoutSidebarRightExpand,
  IconLoader2,
  IconPencil,
  IconPlayerStopFilled,
  IconPlus,
  IconRefresh,
  IconSearch,
  IconSettings,
  IconShieldCheck,
  IconSparkles,
  IconTrash,
  IconUpload,
  IconX,
} from "@tabler/icons-react";
import { toast } from "sonner";
import type {
  AuditLogFormat,
  Citation,
  DocumentRecord,
} from "@/lib/api-types";
import type {
  AuditThread,
  ChatSubView,
  CompanyWorkspace,
  DocumentDisplayOverride,
  RunOrigin,
  SelectedCitationState,
} from "@/lib/workspace-types";
import { detectTextDirection } from "@/lib/bidi";
import { SUGGESTED_AUDIT_PROMPTS } from "@/lib/fixtures";
import { AuditMessage } from "./audit-message";
import { EvidencePane } from "./evidence-pane";
import { Button } from "@/components/ui/button";
import {
  DropdownMenu,
  DropdownMenuCheckboxItem,
  DropdownMenuContent,
  DropdownMenuGroup,
  DropdownMenuItem,
  DropdownMenuSeparator,
  DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu";
import { Input } from "@/components/ui/input";
import {
  PromptInput,
  PromptInputAction,
  PromptInputActions,
  PromptInputTextarea,
} from "@/components/ui/prompt-input";
import { PromptSuggestion } from "@/components/ui/prompt-suggestion";
import {
  ChatContainerContent,
  ChatContainerRoot,
  ChatContainerScrollAnchor,
} from "@/components/ui/chat-container";
import {
  Message,
  MessageAction,
  MessageActions,
  MessageContent,
} from "@/components/ui/message";
import { ScrollButton } from "@/components/ui/scroll-button";
import { Loader } from "@/components/ui/loader";
import {
  ResizableHandle,
  ResizablePanel,
  ResizablePanelGroup,
} from "@/components/ui/resizable";
import { cn } from "@/lib/utils";

export interface ChatViewProps {
  workspace: CompanyWorkspace | null;
  chatSubView: ChatSubView;
  threads: AuditThread[];
  activeThread: AuditThread | null;
  documents: DocumentRecord[];
  docOverrides?: Record<string, DocumentDisplayOverride>;
  scopedDocIds?: string[];
  onChangeScopedDocIds?: (docIds: string[]) => void;
  selectedCitation: SelectedCitationState | null;
  evidenceOpen: boolean;
  strictMode: boolean;
  selectedModel: string;
  availableModels?: string[];
  llmReachable?: boolean;
  backendOnline: boolean;
  apiBaseUrl?: string;
  isSubmitting: boolean;
  submittingThreadId?: string | null;
  onChangeSubView: (sub: ChatSubView) => void;
  onSelectThread: (threadId: string) => void;
  onCreateNewChat: () => void;
  onToggleStarThread: (threadId: string) => void;
  onRenameThread: (threadId: string, title: string) => void;
  onDeleteThread: (threadId: string) => void;
  onSubmitQuestion: (question: string, options?: { ignoreScope?: boolean }) => void;
  onSelectCitation: (runId: string, citation: Citation, origin: RunOrigin) => void;
  onToggleEvidence: (open: boolean) => void;
  onToggleStrictMode: () => void;
  onChangeModel: (model: string) => void;
  onOpenUpload: () => void;
  onExportAuditLog: (runId: string, format: AuditLogFormat, origin: RunOrigin) => void;
  onCancelQuery?: () => void;
  onRegenerateMessage?: (assistantMessageId: string) => void;
  onEditAndResubmit?: (userMessageId: string, updatedQuestion: string) => void;
  onRetryError?: (userPrompt: string) => void;
  onRequestDeleteThread?: (thread: AuditThread) => void;
  onOpenSettings?: () => void;
  onOpenFullReader?: (docId: string, page: number) => void;
}

function formatRelativeTimestamp(raw?: string): string {
  if (!raw) return "Today";
  const ms = Date.parse(raw);
  if (!Number.isFinite(ms)) return raw;

  const date = new Date(ms);
  const now = new Date();
  const diffMs = now.getTime() - ms;

  if (diffMs >= 0 && diffMs < 60_000) return "Just now";
  if (diffMs >= 0 && diffMs < 3_600_000) {
    return `${Math.max(1, Math.floor(diffMs / 60_000))}m ago`;
  }

  const todayStart = new Date(now.getFullYear(), now.getMonth(), now.getDate()).getTime();
  const yesterdayStart = todayStart - 86_400_000;

  if (ms >= todayStart) {
    return date.toLocaleTimeString("en-US", { hour: "numeric", minute: "2-digit" });
  }
  if (ms >= yesterdayStart) {
    const timeStr = date.toLocaleTimeString("en-US", { hour: "numeric", minute: "2-digit" });
    return `Yesterday, ${timeStr}`;
  }
  return date.toLocaleDateString("en-US", { month: "short", day: "numeric" });
}

export const DEMO_CHAT_MODELS = [
  { id: "qwen2.5:14b", label: "Qwen 2.5 14B" },
  { id: "qwen2.5:32b", label: "Qwen 2.5 32B" },
  { id: "llama3.1:8b", label: "Llama 3.1 8B" },
  { id: "deepseek-r1:14b", label: "DeepSeek R1 14B" },
];

export function ChatView({
  workspace,
  chatSubView,
  threads,
  activeThread,
  documents,
  docOverrides,
  scopedDocIds,
  onChangeScopedDocIds,
  selectedCitation,
  evidenceOpen,
  strictMode,
  selectedModel,
  availableModels,
  llmReachable,
  backendOnline,
  apiBaseUrl,
  isSubmitting,
  submittingThreadId = null,
  onChangeSubView,
  onSelectThread,
  onCreateNewChat,
  onToggleStarThread,
  onRenameThread,
  onDeleteThread,
  onSubmitQuestion,
  onSelectCitation,
  onToggleEvidence,
  onToggleStrictMode,
  onChangeModel,
  onOpenUpload,
  onExportAuditLog,
  onCancelQuery,
  onRegenerateMessage,
  onEditAndResubmit,
  onRetryError,
  onRequestDeleteThread,
  onOpenSettings,
  onOpenFullReader,
}: ChatViewProps) {
  const [draft, setDraft] = useState("");
  const [editingTitle, setEditingTitle] = useState(false);
  const [titleDraft, setTitleDraft] = useState("");
  const [historyFilter, setHistoryFilter] = useState("");
  const [renamingHistoryId, setRenamingHistoryId] = useState<string | null>(null);
  const [historyRenameDraft, setHistoryRenameDraft] = useState("");
  const [elapsedSeconds, setElapsedSeconds] = useState(0);
  const [copiedId, setCopiedId] = useState<string | null>(null);
  const [editingUserMessageId, setEditingUserMessageId] = useState<string | null>(null);
  const [editUserDraft, setEditUserDraft] = useState("");
  const copyTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null);

  useEffect(() => {
    if (!isSubmitting) {
      setElapsedSeconds(0);
      return;
    }
    setElapsedSeconds(0);
    const interval = setInterval(() => {
      setElapsedSeconds((prev) => prev + 1);
    }, 1000);
    return () => clearInterval(interval);
  }, [isSubmitting]);

  useEffect(() => {
    return () => {
      if (copyTimerRef.current) {
        clearTimeout(copyTimerRef.current);
      }
    };
  }, []);

  const getDocLabel = (doc: DocumentRecord) =>
    docOverrides?.[doc.doc_id]?.displayName || doc.display_name || doc.filename;

  const activeScopedDocIds = useMemo(() => {
    if (!scopedDocIds || scopedDocIds.length === 0) return [];
    const docIdSet = new Set(documents.map((d) => d.doc_id));
    return scopedDocIds.filter((id) => docIdSet.has(id));
  }, [scopedDocIds, documents]);

  const scopedDocs = useMemo(() => {
    if (activeScopedDocIds.length === 0) return documents;
    const set = new Set(activeScopedDocIds);
    return documents.filter((d) => set.has(d.doc_id));
  }, [activeScopedDocIds, documents]);

  const scopeTriggerLabel = useMemo(() => {
    if (activeScopedDocIds.length === 0) {
      if (documents.length === 1) {
        return getDocLabel(documents[0]);
      }
      return `All ${documents.length} PDFs`;
    }
    if (activeScopedDocIds.length === 1) {
      return getDocLabel(scopedDocs[0]);
    }
    return `${activeScopedDocIds.length} of ${documents.length} PDFs`;
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [activeScopedDocIds.length, documents, scopedDocs, docOverrides]);

  function handleToggleScopedDoc(docId: string) {
    if (!onChangeScopedDocIds) return;
    const current = new Set(activeScopedDocIds);
    if (current.has(docId)) {
      current.delete(docId);
    } else {
      current.add(docId);
    }
    if (current.size === 0 || current.size >= documents.length) {
      onChangeScopedDocIds([]);
    } else {
      onChangeScopedDocIds(
        documents.filter((d) => current.has(d.doc_id)).map((d) => d.doc_id),
      );
    }
  }

  const suggestions = useMemo(() => {
    if (backendOnline && documents.length > 0) {
      const targetDocs = activeScopedDocIds.length > 0 ? scopedDocs : documents;
      const firstDocName = getDocLabel(targetDocs[0]);
      const distinctCompanies = new Set(
        targetDocs
          .map((d) => d.company.trim().toLowerCase())
          .filter(Boolean),
      );
      const hasMultipleSameCompanyDocs =
        targetDocs.length > 1 && distinctCompanies.size <= 1;
      const secondDocName = hasMultipleSameCompanyDocs
        ? getDocLabel(targetDocs[1])
        : null;
      return [
        `Summarize the key figures and findings in ${firstDocName}`,
        `Extract and verify the main tables or metrics from ${firstDocName}`,
        secondDocName
          ? `Compare key reported figures across ${firstDocName} and ${secondDocName}`
          : `What are the main risks or highlights mentioned in ${firstDocName}?`,
      ];
    }
    if (workspace && SUGGESTED_AUDIT_PROMPTS[workspace.id]) {
      return SUGGESTED_AUDIT_PROMPTS[workspace.id];
    }
    return SUGGESTED_AUDIT_PROMPTS.default;
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [backendOnline, documents, scopedDocs, activeScopedDocIds.length, docOverrides, workspace]);

  const selectedCitationKey = selectedCitation
    ? `${selectedCitation.runId}:${selectedCitation.citation.citation_id}`
    : null;

  const activeEvidenceDoc = useMemo(() => {
    if (!selectedCitation) return null;
    return (
      documents.find((d) => d.doc_id === selectedCitation.citation.doc_id) ?? null
    );
  }, [documents, selectedCitation]);

  const models = availableModels?.map((id) => ({ id, label: id })) ?? DEMO_CHAT_MODELS;
  const activeModelLabel = models.find((model) => model.id === selectedModel)?.label ?? selectedModel;

  function handleSend() {
    const clean = draft.trim();
    if (!clean || isSubmitting) return;
    setDraft("");
    onSubmitQuestion(clean);
  }

  function handleCopyText(text: string, messageId?: string) {
    if (typeof navigator === "undefined" || !navigator.clipboard?.writeText) {
      toast.error("Could not access clipboard");
      return;
    }
    void navigator.clipboard
      .writeText(text)
      .then(() => {
        toast.success("Copied to clipboard");
        if (messageId) {
          setCopiedId(messageId);
          if (copyTimerRef.current) clearTimeout(copyTimerRef.current);
          copyTimerRef.current = setTimeout(() => {
            setCopiedId((current) => (current === messageId ? null : current));
            copyTimerRef.current = null;
          }, 1800);
        }
      })
      .catch(() => toast.error("Could not access clipboard"));
  }

  function findPrecedingUserPrompt(messages: AuditThread["messages"], idx: number): string | null {
    for (let i = idx - 1; i >= 0; i -= 1) {
      if (messages[i]?.role === "user" && messages[i].text.trim()) {
        return messages[i].text;
      }
    }
    return null;
  }

  /* ── Sub-views: Upgraded ChatGPT-Style Grouped History & Starred ──────── */
  if (chatSubView === "history" || chatSubView === "starred") {
    const listThreads = threads.filter((t) => {
      if (chatSubView === "starred" && !t.starred) return false;
      const q = historyFilter.trim().toLowerCase();
      if (!q) return true;
      return (
        t.title.toLowerCase().includes(q) ||
        t.messages.some((m) => m.text.toLowerCase().includes(q))
      );
    });

    const now = new Date();
    const todayStart = new Date(now.getFullYear(), now.getMonth(), now.getDate()).getTime();
    const yesterdayStart = todayStart - 86_400_000;
    const groups: { label: string; items: AuditThread[] }[] = [
      { label: "Today", items: [] },
      { label: "Yesterday", items: [] },
      { label: "Earlier", items: [] },
    ];
    for (const thread of listThreads) {
      const time = Date.parse(thread.updatedAt ?? "");
      if (Number.isFinite(time)) {
        if (time >= todayStart) {
          groups[0].items.push(thread);
        } else if (time >= yesterdayStart) {
          groups[1].items.push(thread);
        } else {
          groups[2].items.push(thread);
        }
      } else {
        const isTodayFallback = !thread.updatedAt || /AM|PM/.test(thread.updatedAt);
        groups[isTodayFallback ? 0 : 2].items.push(thread);
      }
    }

    const trimmedQuery = historyFilter.trim();

    return (
      <div className="flex min-h-0 flex-1 flex-col overflow-y-auto px-6 py-8 lg:px-10">
        <div className="mx-auto flex w-full max-w-[840px] flex-col gap-8">
          <div className="flex flex-wrap items-center justify-between gap-4">
            <div className="flex flex-col gap-1">
              <h1 className="text-2xl font-semibold tracking-tight text-foreground">
                {chatSubView === "starred"
                  ? "Starred Conversations"
                  : "Chat History"}
              </h1>
              <p className="text-sm text-muted-foreground">
                {workspace
                  ? `${workspace.name} · ${listThreads.length} ${
                      listThreads.length === 1 ? "conversation" : "conversations"
                    }`
                  : `All workspaces · ${listThreads.length} conversations`}
              </p>
            </div>
            <div className="flex items-center gap-3">
              <div className="relative w-64">
                <IconSearch
                  className="pointer-events-none absolute top-1/2 left-3 size-4 -translate-y-1/2 text-muted-foreground"
                  stroke={1.75}
                />
                <Input
                  value={historyFilter}
                  onChange={(e) => setHistoryFilter(e.target.value)}
                  placeholder="Search conversations..."
                  aria-label="Search chat threads"
                  dir="auto"
                  className={cn("h-9 bg-card pl-9 text-sm", historyFilter && "pr-8")}
                />
                {historyFilter && (
                  <button
                    type="button"
                    aria-label="Clear search"
                    onClick={() => setHistoryFilter("")}
                    className="absolute top-1/2 right-2 -translate-y-1/2 cursor-pointer rounded-full p-0.5 text-muted-foreground hover:bg-accent hover:text-foreground"
                  >
                    <IconX className="size-3.5" stroke={2} />
                  </button>
                )}
              </div>
              <Button onClick={onCreateNewChat} className="gap-2">
                <IconEdit className="size-4" stroke={1.9} />
                New chat
              </Button>
            </div>
          </div>

          {listThreads.length === 0 ? (
            <div className="flex flex-col items-center justify-center gap-4 rounded-2xl border border-dashed border-border bg-card/40 px-8 py-16 text-center">
              <p className="text-sm text-muted-foreground">
                {trimmedQuery
                  ? `No conversations match "${trimmedQuery}".`
                  : chatSubView === "starred"
                    ? "No starred conversations in this workspace yet. Bookmark any audit chat to pin it here."
                    : "No audit conversations in this workspace yet."}
              </p>
              {trimmedQuery ? (
                <Button variant="outline" onClick={() => setHistoryFilter("")}>
                  Clear search
                </Button>
              ) : (
                <Button onClick={onCreateNewChat}>Start a new chat</Button>
              )}
            </div>
          ) : (
            <div className="flex flex-col gap-7">
              {groups.filter((group) => group.items.length).map((group) => (
                <section key={group.label} className="flex flex-col gap-2.5">
                  <h2 className="px-1 text-xs font-medium tracking-wide text-muted-foreground uppercase">
                    {group.label}
                  </h2>
                  <div className="flex flex-col gap-2">
                    {group.items.map((t) => {
                      const isThreadInProgress =
                        submittingThreadId != null
                          ? submittingThreadId === t.id
                          : isSubmitting && activeThread?.id === t.id;
                      const lastMessage = t.messages[t.messages.length - 1];
                      const lastAssistant = [...t.messages]
                        .reverse()
                        .find((m) => m.role === "assistant" && (m.response || m.error));
                      const verdict = lastAssistant?.response?.verdict;
                      const hasError =
                        !isThreadInProgress &&
                        lastMessage?.role === "assistant" &&
                        Boolean(lastMessage.error);
                      const isInterrupted =
                        !isThreadInProgress && lastMessage?.role === "user";
                      const isRenaming = renamingHistoryId === t.id;
                      const firstUserText = t.messages[0]?.text?.trim() ?? "";
                      const isDuplicateSubtitle =
                        firstUserText.length > 0 &&
                        firstUserText.toLowerCase() === t.title.trim().toLowerCase();
                      const countLabel = `${t.messages.length} ${
                        t.messages.length === 1 ? "message" : "messages"
                      }`;
                      const subtitleText =
                        t.messages.length === 0
                          ? "Draft conversation"
                          : isDuplicateSubtitle
                            ? countLabel
                            : `${firstUserText} · ${countLabel}`;

                      return (
                        <div
                          key={t.id}
                          role="button"
                          tabIndex={0}
                          onClick={() => {
                            if (!isRenaming) onSelectThread(t.id);
                          }}
                          onKeyDown={(e) => {
                            if (e.target !== e.currentTarget || isRenaming) return;
                            if (e.key === "Enter" || e.key === " ") {
                              e.preventDefault();
                              onSelectThread(t.id);
                            }
                          }}
                          className="group flex cursor-pointer items-center justify-between gap-4 rounded-xl border border-border/80 bg-card/50 px-5 py-4 transition-colors hover:border-foreground/20 hover:bg-card focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
                        >
                          <div className="flex min-w-0 flex-1 flex-col gap-1.5">
                            <div className="flex items-center gap-2.5">
                              {isRenaming ? (
                                <form
                                  onSubmit={(e) => {
                                    e.preventDefault();
                                    if (historyRenameDraft.trim()) {
                                      onRenameThread(t.id, historyRenameDraft.trim());
                                    }
                                    setRenamingHistoryId(null);
                                  }}
                                  onClick={(e) => e.stopPropagation()}
                                  onBlur={(e) => {
                                    if (!e.currentTarget.contains(e.relatedTarget)) setRenamingHistoryId(null);
                                  }}
                                  className="flex items-center gap-2"
                                >
                                  <Input
                                    value={historyRenameDraft}
                                    onChange={(e) => setHistoryRenameDraft(e.target.value)}
                                    onKeyDown={(e) => {
                                      if (e.key === "Escape") {
                                        e.preventDefault();
                                        e.stopPropagation();
                                        setRenamingHistoryId(null);
                                      }
                                    }}
                                    dir="auto"
                                    className="h-8 w-72 text-sm"
                                    autoFocus
                                  />
                                  <Button type="submit" size="icon-sm" variant="ghost" aria-label="Save conversation name">
                                    <IconCheck className="size-4" />
                                  </Button>
                                </form>
                              ) : (
                                <span dir="auto" className="truncate text-sm font-medium text-foreground">
                                  {t.title}
                                </span>
                              )}

                              {isThreadInProgress ? (
                                <span className="inline-flex shrink-0 items-center gap-1.5 rounded-full border border-sky-500/25 bg-sky-500/10 px-2 py-0.5 text-[11px] font-medium text-sky-700 dark:text-sky-300">
                                  <IconLoader2 className="size-3 animate-spin" stroke={2} />
                                  In progress
                                </span>
                              ) : hasError ? (
                                <span className="inline-flex shrink-0 items-center gap-1 rounded-full bg-red-500/10 px-2 py-0.5 text-[11px] font-medium text-red-700 dark:text-red-400">
                                  Failed
                                </span>
                              ) : isInterrupted ? (
                                <span className="inline-flex shrink-0 items-center gap-1 rounded-full bg-zinc-500/15 px-2 py-0.5 text-[11px] font-medium text-muted-foreground dark:text-zinc-300">
                                  Interrupted
                                </span>
                              ) : verdict === "VERIFIED" ? (
                                <span className="inline-flex shrink-0 items-center gap-1 rounded-full bg-emerald-500/10 px-2 py-0.5 text-[11px] font-medium text-emerald-700 dark:text-emerald-400">
                                  Verified
                                </span>
                              ) : verdict === "ABSTAINED" ? (
                                <span className="inline-flex shrink-0 items-center gap-1 rounded-full bg-amber-500/10 px-2 py-0.5 text-[11px] font-medium text-amber-700 dark:text-amber-400">
                                  Abstained
                                </span>
                              ) : null}
                            </div>

                            <span dir="auto" className="truncate text-xs text-muted-foreground">
                              {subtitleText}
                            </span>
                          </div>

                          <div
                            className="flex shrink-0 items-center gap-1"
                            onClick={(e) => e.stopPropagation()}
                          >
                            <span className="mr-3 font-mono text-xs tabular-nums text-muted-foreground">
                              {formatRelativeTimestamp(t.updatedAt)}
                            </span>
                            <Button
                              type="button"
                              variant="ghost"
                              size="icon-sm"
                              aria-label={`Rename ${t.title}`}
                              disabled={isThreadInProgress}
                              onClick={() => {
                                setHistoryRenameDraft(t.title);
                                setRenamingHistoryId(t.id);
                              }}
                              className="opacity-70 transition-opacity hover:opacity-100 group-focus-within:opacity-100"
                            >
                              <IconPencil className="size-4 text-muted-foreground" stroke={1.75} />
                            </Button>
                            <Button
                              type="button"
                              variant="ghost"
                              size="icon-sm"
                              aria-label={t.starred ? "Unstar chat" : "Star chat"}
                              disabled={isThreadInProgress}
                              onClick={() => onToggleStarThread(t.id)}
                            >
                              {t.starred ? (
                                <IconBookmarkFilled className="size-4 text-foreground" />
                              ) : (
                                <IconBookmark
                                  className="size-4 text-muted-foreground"
                                  stroke={1.75}
                                />
                              )}
                            </Button>
                            <Button
                              type="button"
                              variant="ghost"
                              size="icon-sm"
                              aria-label={`Delete thread ${t.title}`}
                              disabled={isThreadInProgress}
                              onClick={() =>
                                onRequestDeleteThread
                                  ? onRequestDeleteThread(t)
                                  : onDeleteThread(t.id)
                              }
                            >
                              <IconTrash
                                className="size-4 text-muted-foreground hover:text-red-600 dark:hover:text-red-400"
                                stroke={1.75}
                              />
                            </Button>
                          </div>
                        </div>
                      );
                    })}
                  </div>
                </section>
              ))}
            </div>
          )}
        </div>
      </div>
    );
  }

  /* ── Official prompt-kit ChatGPT Floating Rounded-3xl Composer ───────── */
  const renderOllamaOfflineBar = () =>
    backendOnline && llmReachable === false ? (
      <div
        role="status"
        className="mb-2 flex w-full items-center justify-between gap-3 rounded-xl border border-amber-500/30 bg-amber-500/10 px-3.5 py-2 text-xs text-amber-800 dark:text-amber-200"
      >
        <div className="flex min-w-0 items-center gap-2">
          <IconAlertTriangle className="size-3.5 shrink-0 text-amber-600 dark:text-amber-400" stroke={1.9} />
          <span className="truncate">
            Local Ollama is unreachable — start Ollama to run live verified audits.
          </span>
        </div>
        {onOpenSettings && (
          <button
            type="button"
            onClick={onOpenSettings}
            className="inline-flex shrink-0 cursor-pointer items-center gap-1 font-medium text-amber-900 underline underline-offset-2 hover:text-amber-950 dark:text-amber-100 dark:hover:text-white"
          >
            <IconSettings className="size-3" stroke={1.9} />
            Open Settings
          </button>
        )}
      </div>
    ) : null;

  const renderChatGptComposer = (placeholder: string) => (
    <div className="w-full">
      {renderOllamaOfflineBar()}
      <PromptInput
        value={draft}
        onValueChange={setDraft}
        onSubmit={handleSend}
        isLoading={isSubmitting}
        className="border-input bg-card relative z-10 w-full rounded-3xl border p-0 pt-1.5 shadow-sm transition-colors focus-within:border-foreground/25"
      >
      <div className="flex flex-col">
        {activeScopedDocIds.length > 0 && (
          <div className="flex items-center justify-between gap-2 border-b border-border/70 px-4 py-2 text-xs">
            <span className="min-w-0 truncate text-muted-foreground">
              Searching only:{" "}
              <span className="font-medium text-foreground">
                {scopedDocs.map(getDocLabel).join(", ")}
              </span>
            </span>
            {onChangeScopedDocIds && (
              <button
                type="button"
                onClick={() => onChangeScopedDocIds([])}
                className="inline-flex shrink-0 cursor-pointer items-center gap-1 rounded-full px-2 py-0.5 text-[11px] font-medium text-muted-foreground transition-colors hover:bg-accent hover:text-foreground"
              >
                <IconX className="size-3" stroke={2} />
                Use all PDFs
              </button>
            )}
          </div>
        )}

        <PromptInputTextarea
          placeholder={placeholder}
          aria-label="Ask about indexed SEC filings"
          dir="auto"
          className={cn(
            "min-h-[52px] px-4 pt-3 text-[15px] leading-[1.45] text-foreground placeholder:text-muted-foreground",
            detectTextDirection(draft) === "rtl" && "text-right",
          )}
        />

        <PromptInputActions className="mt-3 flex w-full items-center justify-between gap-2 px-3 pb-3">
          <div className="flex flex-wrap items-center gap-2">
            <PromptInputAction tooltip="Upload PDF to this workspace">
              <Button
                type="button"
                variant="outline"
                size="icon"
                aria-label="Upload PDF filing"
                onClick={onOpenUpload}
                className="size-9 rounded-full border-border bg-transparent text-muted-foreground hover:bg-accent hover:text-foreground"
              >
                <IconPlus className="size-4" stroke={2} />
              </Button>
            </PromptInputAction>

            <PromptInputAction tooltip="Two-Stage Verification Gate (hard abstention if unverified)">
              <Button
                type="button"
                variant="outline"
                onClick={onToggleStrictMode}
                className={cn(
                  "h-9 gap-2 rounded-full border-border px-3.5 text-xs font-medium",
                  strictMode
                    ? "bg-accent text-foreground"
                    : "bg-transparent text-muted-foreground",
                )}
              >
                <IconShieldCheck
                  className={cn(
                    "size-4",
                    strictMode ? "text-emerald-600 dark:text-emerald-400" : "text-muted-foreground",
                  )}
                  stroke={1.85}
                />
                <span>{strictMode ? "Strict Gate" : "Standard"}</span>
              </Button>
            </PromptInputAction>

            <DropdownMenu>
              <DropdownMenuTrigger asChild>
                <Button
                  type="button"
                  variant="outline"
                  onClick={(e) => e.stopPropagation()}
                  title={backendOnline && llmReachable === false ? "Start Ollama to run live audits." : undefined}
                  className="h-9 gap-1.5 rounded-full border-border bg-transparent px-3.5 text-xs font-normal text-muted-foreground hover:bg-accent hover:text-foreground"
                >
                  <IconCpu className="size-3.5" stroke={1.8} />
                  {backendOnline && llmReachable === false && (
                    <span
                      aria-hidden="true"
                      className="size-1.5 rounded-full bg-amber-500 dark:bg-amber-400"
                    />
                  )}
                  <span>{activeModelLabel}</span>
                  <IconChevronDown className="size-3.5 opacity-70" stroke={1.8} />
                </Button>
              </DropdownMenuTrigger>
              <DropdownMenuContent
                align="start"
                onClick={(e) => e.stopPropagation()}
                className="w-52 rounded-xl p-1"
              >
                <DropdownMenuGroup>
                  {models.map((m) => (
                    <DropdownMenuItem
                      key={m.id}
                      onClick={() => onChangeModel(m.id)}
                      className="justify-between rounded-lg py-2 text-xs"
                    >
                      <span>{m.label}</span>
                      {selectedModel === m.id && (
                        <IconCheck className="size-3.5 text-foreground" stroke={2} />
                      )}
                    </DropdownMenuItem>
                  ))}
                </DropdownMenuGroup>
              </DropdownMenuContent>
            </DropdownMenu>

            {documents.length > 0 && onChangeScopedDocIds && (
              <DropdownMenu>
                <DropdownMenuTrigger asChild>
                  <Button
                    type="button"
                    variant="outline"
                    aria-label="Filter chat by PDF"
                    onClick={(e) => e.stopPropagation()}
                    className={cn(
                      "h-9 gap-1.5 rounded-full border-border px-3.5 text-xs font-normal hover:bg-accent hover:text-foreground",
                      activeScopedDocIds.length > 0
                        ? "bg-accent text-foreground"
                        : "bg-transparent text-muted-foreground",
                    )}
                  >
                    <IconFiles className="size-3.5 shrink-0" stroke={1.8} />
                    <span className="max-w-[180px] truncate">{scopeTriggerLabel}</span>
                    <IconChevronDown className="size-3.5 shrink-0 opacity-70" stroke={1.8} />
                  </Button>
                </DropdownMenuTrigger>
                <DropdownMenuContent
                  align="start"
                  onClick={(e) => e.stopPropagation()}
                  className="w-72 rounded-xl p-1"
                >
                  <DropdownMenuItem
                    onClick={() => onChangeScopedDocIds([])}
                    className="justify-between rounded-lg py-2 text-xs"
                  >
                    <span>All PDFs in workspace ({documents.length})</span>
                    {activeScopedDocIds.length === 0 && (
                      <IconCheck className="size-3.5 shrink-0 text-foreground" stroke={2} />
                    )}
                  </DropdownMenuItem>
                  <DropdownMenuSeparator />
                  <DropdownMenuGroup>
                    {documents.map((doc) => {
                      const label = getDocLabel(doc);
                      const year = docOverrides?.[doc.doc_id]?.fiscalYear ?? doc.fiscal_year;
                      const metaParts = [
                        ...(year > 0 ? [`FY${year}`] : []),
                        `${doc.page_count} ${doc.page_count === 1 ? "page" : "pages"}`,
                      ];
                      return (
                        <DropdownMenuCheckboxItem
                          key={doc.doc_id}
                          checked={activeScopedDocIds.includes(doc.doc_id)}
                          onSelect={(e) => e.preventDefault()}
                          onCheckedChange={() => handleToggleScopedDoc(doc.doc_id)}
                          className="rounded-lg py-2 text-xs"
                        >
                          <div className="flex min-w-0 flex-col gap-0.5">
                            <span className="truncate font-medium text-foreground">
                              {label}
                            </span>
                            <span className="font-mono text-[11px] tabular-nums text-muted-foreground">
                              {metaParts.join(" · ")}
                            </span>
                          </div>
                        </DropdownMenuCheckboxItem>
                      );
                    })}
                  </DropdownMenuGroup>
                </DropdownMenuContent>
              </DropdownMenu>
            )}
          </div>

          {isSubmitting && onCancelQuery ? (
            <PromptInputAction tooltip="Stop audit query">
              <Button
                type="button"
                size="icon"
                aria-label="Stop audit query"
                onClick={onCancelQuery}
                className="size-9 rounded-full"
              >
                <IconPlayerStopFilled className="size-3.5" />
              </Button>
            </PromptInputAction>
          ) : (
            <PromptInputAction
              tooltip={isSubmitting ? "Audit query in progress..." : "Send audit question (Enter)"}
            >
              <Button
                type="button"
                size="icon"
                aria-label="Send audit question"
                disabled={!draft.trim() || isSubmitting}
                onClick={handleSend}
                className="size-9 rounded-full"
              >
                {isSubmitting ? (
                  <IconLoader2 className="size-4 animate-spin" stroke={2} />
                ) : (
                  <IconArrowUp className="size-[18px]" stroke={2.2} />
                )}
              </Button>
            </PromptInputAction>
          )}
        </PromptInputActions>
      </div>
    </PromptInput>
    </div>
  );

  /* ── Empty Centered New Chat (Pure ChatGPT + prompt-kit elegance) ─────── */
  const hasMessages = Boolean(activeThread && activeThread.messages.length > 0);
  if (!hasMessages && !evidenceOpen) {
    return (
      <div className="flex min-h-0 flex-1 flex-col items-center justify-center px-6 py-12">
        <div className="flex w-full max-w-[740px] flex-col items-center gap-8">
          <div className="flex flex-col items-center gap-2.5 text-center">
            <h1 className="text-3xl font-semibold tracking-tight text-foreground sm:text-4xl">
              {workspace
                ? `What can I audit in ${workspace.name}?`
                : "What would you like to audit?"}
            </h1>
            <p className="text-sm text-muted-foreground">
              {documents.length} indexed{" "}
              {documents.length === 1 ? "filing" : "filings"} · Zero mental math ·
              Click any citation to verify on the PDF page
            </p>
          </div>

          {renderChatGptComposer(
            workspace
              ? `Ask about indexed SEC filings in ${workspace.name.replace(/\.$/, "")}...`
              : "Ask about indexed SEC filings across all workspaces...",
          )}

          {documents.length === 0 ? (
            <div className="flex w-full flex-col items-center justify-center gap-3 rounded-2xl border border-dashed border-border bg-card/40 px-6 py-7 text-center">
              <div className="flex size-10 items-center justify-center rounded-full border border-border bg-card text-muted-foreground">
                <IconUpload className="size-5" stroke={1.75} />
              </div>
              <div className="flex flex-col gap-1">
                <p className="text-sm font-medium text-foreground">
                  Upload your first PDF to start verified auditing
                </p>
                <p className="text-xs text-muted-foreground">
                  Tables, text, and charts are indexed locally with exact page bounding boxes.
                </p>
              </div>
              <Button onClick={onOpenUpload} className="mt-1 gap-2">
                <IconUpload className="size-4" stroke={1.9} />
                Upload PDF
              </Button>
            </div>
          ) : (
            <div className="flex w-full flex-wrap items-center justify-center gap-2.5">
              {suggestions.map((prompt) => (
                <PromptSuggestion
                  key={prompt}
                  size="sm"
                  variant="outline"
                  disabled={isSubmitting}
                  onClick={() => onSubmitQuestion(prompt)}
                  className="h-auto max-w-full gap-2 whitespace-normal rounded-full border-border bg-card/70 px-4 py-2 text-left text-xs font-normal text-muted-foreground transition-colors hover:border-foreground/20 hover:bg-card hover:text-foreground disabled:cursor-not-allowed disabled:opacity-50"
                >
                  <IconSparkles className="size-3.5 shrink-0 text-muted-foreground" stroke={1.75} />
                  <span>{prompt}</span>
                </PromptSuggestion>
              ))}
            </div>
          )}
        </div>
      </div>
    );
  }

  /* ── Active Conversation Pane (prompt-kit full-chat-app + AuditMessage) ─ */
  const chatPane = (
    <div className="relative flex h-full min-h-0 flex-col bg-background">
      {/* Calm thread sub-bar */}
      <div className="flex h-12 shrink-0 items-center justify-between gap-3 border-b border-border px-5">
        <div className="flex min-w-0 items-center gap-2">
          {activeThread && editingTitle ? (
            <form
              onSubmit={(e) => {
                e.preventDefault();
                if (titleDraft.trim()) {
                  onRenameThread(activeThread.id, titleDraft.trim());
                }
                setEditingTitle(false);
              }}
              onBlur={(e) => {
                if (!e.currentTarget.contains(e.relatedTarget)) setEditingTitle(false);
              }}
              className="flex items-center gap-1.5"
            >
              <Input
                value={titleDraft}
                onChange={(e) => setTitleDraft(e.target.value)}
                onKeyDown={(e) => {
                  if (e.key === "Escape") {
                    e.preventDefault();
                    setEditingTitle(false);
                  }
                }}
                dir="auto"
                className="h-8 w-64 text-sm"
                autoFocus
              />
              <Button type="submit" size="icon-sm" variant="ghost" aria-label="Save conversation name">
                <IconCheck className="size-4" />
              </Button>
            </form>
          ) : (
            <button
              type="button"
              onClick={() => {
                if (!activeThread) return;
                setTitleDraft(activeThread.title);
                setEditingTitle(true);
              }}
              title="Click to rename conversation"
              disabled={isSubmitting}
              className="group flex min-w-0 cursor-pointer items-center gap-2 text-left disabled:cursor-not-allowed disabled:opacity-50"
            >
              <span dir="auto" className="truncate text-sm font-medium text-foreground">
                {activeThread?.title ?? "Citation inspection"}
              </span>
              {activeThread && (
                <IconPencil
                  className="size-3.5 shrink-0 text-muted-foreground opacity-0 transition-opacity group-hover:opacity-100"
                  stroke={1.75}
                />
              )}
            </button>
          )}
        </div>

        <div className="flex shrink-0 items-center gap-1.5">
          {activeThread && (
            <Button
              type="button"
              variant="ghost"
              size="icon-sm"
              aria-label={activeThread.starred ? "Unstar chat" : "Star chat"}
              disabled={isSubmitting}
              onClick={() => onToggleStarThread(activeThread.id)}
            >
              {activeThread.starred ? (
                <IconBookmarkFilled className="size-4 text-foreground" />
              ) : (
                <IconBookmark className="size-4 text-muted-foreground" stroke={1.75} />
              )}
            </Button>
          )}
          <Button
            type="button"
            variant="ghost"
            size="sm"
            onClick={() => onChangeSubView("history")}
            className="h-8 gap-1.5 px-2.5 text-xs text-muted-foreground hover:text-foreground"
          >
            <IconHistory className="size-4" stroke={1.75} />
            <span className="hidden sm:inline">History</span>
          </Button>
          <Button
            type="button"
            variant="ghost"
            size="sm"
            onClick={onCreateNewChat}
            className="h-8 gap-1.5 px-2.5 text-xs text-muted-foreground hover:text-foreground"
          >
            <IconEdit className="size-4" stroke={1.75} />
            <span className="hidden sm:inline">New chat</span>
          </Button>
          <Button
            type="button"
            variant="outline"
            size="sm"
            aria-label={
              evidenceOpen ? "Hide PDF evidence pane" : "Show PDF evidence pane"
            }
            onClick={() => onToggleEvidence(!evidenceOpen)}
            className="h-8 gap-1.5 px-2.5 text-xs"
          >
            {evidenceOpen ? (
              <IconLayoutSidebarRightCollapse className="size-4" stroke={1.75} />
            ) : (
              <IconLayoutSidebarRightExpand className="size-4" stroke={1.75} />
            )}
            <span className="hidden sm:inline">
              {evidenceOpen ? "Hide PDF" : "PDF Evidence"}
            </span>
          </Button>
        </div>
      </div>

      {/* ChatGPT Message Stream with prompt-kit ScrollButton */}
      <div className="relative min-h-0 flex-1 overflow-hidden">
        <ChatContainerRoot key={activeThread?.id ?? "empty"} className="h-full px-4 py-8 md:px-6">
          <ChatContainerContent className="mx-auto w-full max-w-3xl gap-8 pb-6">
            {!hasMessages ? (
              <div className="flex flex-col items-center justify-center gap-3 rounded-2xl border border-dashed border-border bg-card/40 px-6 py-12 text-center">
                <IconFileSearch
                  className="size-6 text-muted-foreground"
                  stroke={1.6}
                />
                <p className="text-sm font-medium text-foreground">
                  Inspecting cited PDF evidence
                </p>
                <p className="max-w-md text-xs leading-relaxed text-muted-foreground">
                  Ask a follow-up audit question below to compute ratios in the Python AST sandbox or cross-check other fiscal years.
                </p>
              </div>
            ) : (
              activeThread!.messages.map((msg, idx) => {
                const isLast = idx === activeThread!.messages.length - 1;
                const precedingPrompt = findPrecedingUserPrompt(activeThread!.messages, idx);

                if (msg.role === "user") {
                  const isEditingThis = editingUserMessageId === msg.id;
                  const userDir = detectTextDirection(msg.text);
                  return (
                    <Message
                      key={msg.id}
                      className="group flex w-full flex-col items-end gap-1.5"
                    >
                      {isEditingThis ? (
                        <form
                          onSubmit={(e) => {
                            e.preventDefault();
                            const trimmed = editUserDraft.trim();
                            if (!trimmed || isSubmitting) return;
                            setEditingUserMessageId(null);
                            onEditAndResubmit?.(msg.id, trimmed);
                          }}
                          className="flex w-full max-w-[85%] flex-col gap-2 rounded-2xl border border-border bg-card p-3 sm:max-w-[78%]"
                        >
                          <textarea
                            value={editUserDraft}
                            onChange={(e) => setEditUserDraft(e.target.value)}
                            onKeyDown={(e) => {
                              if (e.key === "Escape") {
                                e.preventDefault();
                                setEditingUserMessageId(null);
                              }
                            }}
                            aria-label="Edit prompt text"
                            dir="auto"
                            rows={3}
                            autoFocus
                            className={cn(
                              "w-full resize-y rounded-lg bg-transparent text-[15px] leading-relaxed text-foreground outline-none",
                              detectTextDirection(editUserDraft) === "rtl" && "text-right",
                            )}
                          />
                          <div className="flex items-center justify-end gap-2">
                            <Button
                              type="button"
                              variant="ghost"
                              size="sm"
                              onClick={() => setEditingUserMessageId(null)}
                            >
                              Cancel
                            </Button>
                            <Button
                              type="submit"
                              size="sm"
                              disabled={!editUserDraft.trim() || isSubmitting}
                            >
                              Save &amp; resend
                            </Button>
                          </div>
                        </form>
                      ) : (
                        <>
                          <MessageContent
                            dir={userDir}
                            className={cn(
                              "max-w-[85%] rounded-3xl bg-muted px-5 py-3 text-[15px] leading-relaxed text-foreground sm:max-w-[78%]",
                              userDir === "rtl" && "text-right",
                            )}
                          >
                            {msg.text}
                          </MessageContent>
                          <MessageActions className="flex gap-1 opacity-0 transition-opacity duration-150 group-hover:opacity-100 group-focus-within:opacity-100">
                            <MessageAction tooltip="Copy prompt" delayDuration={100}>
                              <Button
                                type="button"
                                variant="ghost"
                                size="icon-sm"
                                aria-label="Copy prompt"
                                onClick={() => handleCopyText(msg.text, msg.id)}
                                className="rounded-full"
                              >
                                {copiedId === msg.id ? (
                                  <IconCheck className="size-3.5 text-emerald-600 dark:text-emerald-400" stroke={2} />
                                ) : (
                                  <IconCopy className="size-3.5" stroke={1.75} />
                                )}
                              </Button>
                            </MessageAction>
                            {onEditAndResubmit && (
                              <MessageAction tooltip="Edit prompt" delayDuration={100}>
                                <Button
                                  type="button"
                                  variant="ghost"
                                  size="icon-sm"
                                  aria-label="Edit prompt"
                                  disabled={isSubmitting}
                                  onClick={() => {
                                    setEditUserDraft(msg.text);
                                    setEditingUserMessageId(msg.id);
                                  }}
                                  className="rounded-full"
                                >
                                  <IconPencil className="size-3.5" stroke={1.75} />
                                </Button>
                              </MessageAction>
                            )}
                            <MessageAction tooltip="Re-run question" delayDuration={100}>
                              <Button
                                type="button"
                                variant="ghost"
                                size="icon-sm"
                                aria-label="Re-run question"
                                disabled={isSubmitting}
                                onClick={() => onSubmitQuestion(msg.text)}
                                className="rounded-full"
                              >
                                <IconRefresh className="size-3.5" stroke={1.75} />
                              </Button>
                            </MessageAction>
                          </MessageActions>
                        </>
                      )}
                    </Message>
                  );
                }

                if (msg.error) {
                  return (
                    <div
                      key={msg.id}
                      role="alert"
                      className="flex flex-col gap-2.5 rounded-2xl border border-destructive/40 bg-destructive/10 px-5 py-3.5 text-sm text-red-700 dark:text-red-300"
                    >
                      <p className="m-0 leading-relaxed">{msg.error}</p>
                      <div className="flex flex-wrap items-center gap-2">
                        {onRetryError && precedingPrompt && (
                          <Button
                            type="button"
                            variant="outline"
                            size="sm"
                            disabled={isSubmitting}
                            onClick={() => onRetryError(precedingPrompt)}
                            className="h-7 gap-1.5 border-red-500/30 bg-transparent px-2.5 text-xs text-red-700 hover:bg-red-500/15 hover:text-red-900 dark:border-red-400/30 dark:text-red-200 dark:hover:text-white"
                          >
                            <IconRefresh className="size-3.5" stroke={1.8} />
                            Retry
                          </Button>
                        )}
                        <Button
                          type="button"
                          variant="ghost"
                          size="sm"
                          onClick={() => handleCopyText(msg.error ?? "", msg.id)}
                          className="h-7 gap-1.5 px-2.5 text-xs text-red-700 hover:bg-red-500/15 hover:text-red-900 dark:text-red-200 dark:hover:text-white"
                        >
                          {copiedId === msg.id ? (
                            <IconCheck className="size-3.5 text-emerald-600 dark:text-emerald-400" stroke={2} />
                          ) : (
                            <IconCopy className="size-3.5" stroke={1.8} />
                          )}
                          Copy error
                        </Button>
                        {llmReachable === false && onOpenSettings && (
                          <Button
                            type="button"
                            variant="ghost"
                            size="sm"
                            onClick={onOpenSettings}
                            className="h-7 gap-1.5 px-2.5 text-xs text-amber-800 hover:bg-amber-500/15 hover:text-amber-950 dark:text-amber-200 dark:hover:text-white"
                          >
                            <IconSettings className="size-3.5" stroke={1.8} />
                            Open Settings
                          </Button>
                        )}
                      </div>
                    </div>
                  );
                }

                if (msg.response) {
                  const res = msg.response;
                  const origin = msg.origin ?? "demo";
                  const copyPayload =
                    res.verdict === "ABSTAINED"
                      ? res.abstention_reason || res.answer
                      : res.answer;
                  return (
                    <Message
                      key={msg.id}
                      className="group flex w-full flex-col items-start gap-2"
                    >
                      <div className="w-full">
                        <AuditMessage
                          response={res}
                          origin={origin}
                          selectedCitationKey={selectedCitationKey}
                          onSelectCitation={onSelectCitation}
                          onExportAuditLog={onExportAuditLog}
                        />
                      </div>

                      <MessageActions
                        className={cn(
                          "-ml-1.5 flex flex-wrap items-center gap-1 opacity-0 transition-opacity duration-150 group-hover:opacity-100 group-focus-within:opacity-100",
                          isLast && "opacity-100",
                        )}
                      >
                        <MessageAction tooltip="Copy answer" delayDuration={100}>
                          <Button
                            type="button"
                            variant="ghost"
                            size="icon-sm"
                            aria-label="Copy answer"
                            onClick={() => handleCopyText(copyPayload, msg.id)}
                            className="rounded-full"
                          >
                            {copiedId === msg.id ? (
                              <IconCheck className="size-3.5 text-emerald-600 dark:text-emerald-400" stroke={2} />
                            ) : (
                              <IconCopy className="size-3.5" stroke={1.75} />
                            )}
                          </Button>
                        </MessageAction>
                        {onRegenerateMessage && (
                          <MessageAction tooltip="Regenerate answer" delayDuration={100}>
                            <Button
                              type="button"
                              variant="ghost"
                              size="icon-sm"
                              aria-label="Regenerate answer"
                              disabled={isSubmitting}
                              onClick={() => onRegenerateMessage(msg.id)}
                              className="rounded-full"
                            >
                              <IconRefresh className="size-3.5" stroke={1.75} />
                            </Button>
                          </MessageAction>
                        )}
                        {res.citations[0] && (
                          <MessageAction tooltip="Open cited PDF page" delayDuration={100}>
                            <Button
                              type="button"
                              variant="ghost"
                              size="icon-sm"
                              aria-label="Inspect PDF citation"
                              onClick={() =>
                                onSelectCitation(res.run_id, res.citations[0], origin)
                              }
                              className="rounded-full"
                            >
                              <IconFileSearch className="size-3.5" stroke={1.75} />
                            </Button>
                          </MessageAction>
                        )}
                        <MessageAction tooltip="Export Audit JSON" delayDuration={100}>
                          <Button
                            type="button"
                            variant="ghost"
                            size="icon-sm"
                            aria-label="Export JSON audit log"
                            onClick={() =>
                              onExportAuditLog(res.run_id, "json", origin)
                            }
                            className="rounded-full"
                          >
                            <IconDownload className="size-3.5" stroke={1.75} />
                          </Button>
                        </MessageAction>
                        {res.verdict === "ABSTAINED" &&
                          activeScopedDocIds.length > 0 &&
                          onChangeScopedDocIds &&
                          precedingPrompt && (
                            <Button
                              type="button"
                              variant="outline"
                              size="sm"
                              disabled={isSubmitting}
                              onClick={() => {
                                onChangeScopedDocIds([]);
                                onSubmitQuestion(precedingPrompt, { ignoreScope: true });
                              }}
                              className="ml-1 h-7 rounded-full px-2.5 text-xs"
                            >
                              Retry across all PDFs
                            </Button>
                          )}
                      </MessageActions>
                    </Message>
                  );
                }

                const fallbackDir = detectTextDirection(msg.text);
                return (
                  <Message key={msg.id} className="w-full">
                    <MessageContent
                      dir={fallbackDir}
                      className={cn(
                        "bg-transparent p-0 text-[15px] text-foreground",
                        fallbackDir === "rtl" && "text-right",
                      )}
                    >
                      {msg.text}
                    </MessageContent>
                  </Message>
                );
              })
            )}

            {isSubmitting && (
              <div
                role="status"
                aria-live="polite"
                className="flex flex-col gap-1.5 rounded-2xl border border-border/70 bg-muted/40 px-4 py-3 dark:bg-card/50"
              >
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <Loader
                    variant="text-shimmer"
                    size="sm"
                    text="Retrieving filings & verifying math in Python sandbox..."
                  />
                  <span className="font-mono text-xs tabular-nums text-muted-foreground">
                    {elapsedSeconds}s
                  </span>
                </div>
                <div className="flex flex-wrap items-center gap-x-2 gap-y-0.5 text-xs text-muted-foreground">
                  <span className="font-mono text-foreground/80">{selectedModel}</span>
                  <span>·</span>
                  <span>{scopeTriggerLabel}</span>
                  <span>·</span>
                  <span>Running locally via Ollama — verified audits typically take 15–40s</span>
                </div>
              </div>
            )}

            <ChatContainerScrollAnchor />
          </ChatContainerContent>

          <div className="pointer-events-none absolute right-6 bottom-4 z-20 flex justify-end">
            <ScrollButton className="pointer-events-auto border-border bg-card shadow-md hover:bg-accent" />
          </div>
        </ChatContainerRoot>
      </div>

      {/* Bottom Sticky ChatGPT Composer */}
      <div className="shrink-0 bg-background px-4 pt-2 pb-5 md:px-6">
        <div className="mx-auto w-full max-w-3xl">
          {renderChatGptComposer("Ask a follow-up audit question...")}
        </div>
      </div>
    </div>
  );

  if (!evidenceOpen) {
    return chatPane;
  }

  /* ── Draggable 50/50 Split-Screen (ChatGPT + Live PDF Highlight Viewer) ─ */
  return (
    <ResizablePanelGroup orientation="horizontal" className="min-h-0 flex-1">
      <ResizablePanel defaultSize="54%" minSize="34%">
        {chatPane}
      </ResizablePanel>
      <ResizableHandle withHandle />
      <ResizablePanel defaultSize="46%" minSize="28%">
        <EvidencePane
          selected={selectedCitation}
          document={activeEvidenceDoc}
          backendOnline={backendOnline}
          apiBaseUrl={apiBaseUrl}
          onClose={() => onToggleEvidence(false)}
          onOpenFullReader={onOpenFullReader}
        />
      </ResizablePanel>
    </ResizablePanelGroup>
  );
}
