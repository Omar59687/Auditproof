"use client";

import React, { useEffect, useRef, useState } from "react";
import {
  AlertCircle,
  ArrowUp,
  BarChart2,
  Check,
  ChevronDown,
  FileSearch,
  FileText,
  Plus,
  ShieldAlert,
  ShieldCheck,
  Sparkles,
  X,
} from "lucide-react";
import type { AuditLogFormat, Citation, DocumentRecord } from "@/lib/api-types";
import type {
  AuditThread,
  RunOrigin,
  SelectedCitationState,
} from "@/lib/workspace-types";
import { AuditMessage } from "./audit-message";
import { EvidencePane } from "./evidence-pane";

interface ChatViewProps {
  threads: AuditThread[];
  activeThreadId: string;
  onSelectThread: (threadId: string) => void;
  onNewChat: () => void;
  documents: DocumentRecord[];
  onSubmitQuestion: (
    question: string,
    options: {
      company: string;
      fiscalYears: number[];
      docIds?: string[];
    },
  ) => Promise<void>;
  isSubmitting: boolean;
  selectedCitation: SelectedCitationState | null;
  onSelectCitation: (runId: string, citation: Citation, origin: RunOrigin) => void;
  onExportAuditLog: (runId: string, format: AuditLogFormat, origin: RunOrigin) => void;
  onQuickUploadPdf: (file: File) => void;
  uploadError: string | null;
  onDismissUploadError: () => void;
  backendOnline: boolean;
}

const STARTER_PROMPTS = [
  {
    id: "starter-yoy",
    title: "YoY net sales growth",
    subtitle: "Compare Apple FY2022 and FY2023 audited revenue with Python math trace",
    prompt: "How did Apple's total net sales change from FY2022 to FY2023?",
    icon: FileText,
  },
  {
    id: "starter-abstain",
    title: "Test hard abstention",
    subtitle: "Ask for an unreported regional metric to verify zero-hallucination gating",
    prompt: "What was Apple's Q4 FY2023 regional revenue breakdown for Jordan?",
    icon: ShieldAlert,
  },
  {
    id: "starter-chart",
    title: "Check chart honesty",
    subtitle: "Inspect a chart_vlm visual crop flagged INFERRED without table corroboration",
    prompt: "From the Item 7 gross margin chart, what was exact Q4 Services gross margin?",
    icon: BarChart2,
  },
];

export function ChatView({
  threads,
  activeThreadId,
  onSelectThread,
  onNewChat,
  documents,
  onSubmitQuestion,
  isSubmitting,
  selectedCitation,
  onSelectCitation,
  onExportAuditLog,
  onQuickUploadPdf,
  uploadError,
  onDismissUploadError,
  backendOnline,
}: ChatViewProps) {
  const [draft, setDraft] = useState("");
  const [threadMenuOpen, setThreadMenuOpen] = useState(false);
  const [scopeMenuOpen, setScopeMenuOpen] = useState(false);
  const [policyInfoOpen, setPolicyInfoOpen] = useState(false);
  const [mobileEvidenceOpen, setMobileEvidenceOpen] = useState(false);

  const fileInputRef = useRef<HTMLInputElement | null>(null);
  const threadScrollRef = useRef<HTMLDivElement | null>(null);
  const threadMenuRef = useRef<HTMLDivElement | null>(null);
  const scopeMenuRef = useRef<HTMLDivElement | null>(null);
  const policyMenuRef = useRef<HTMLDivElement | null>(null);

  const activeThread =
    threads.find((t) => t.id === activeThreadId) ?? threads[0] ?? null;

  const companies = Array.from(new Set(documents.map((d) => d.company)));
  const [selectedCompany, setSelectedCompany] = useState<string>(
    activeThread?.company || companies[0] || "Apple Inc.",
  );
  const [selectedYears, setSelectedYears] = useState<number[]>(
    activeThread?.fiscalYears ?? [2022, 2023],
  );
  const [selectedDocIds, setSelectedDocIds] = useState<string[]>(
    activeThread?.docIds ?? [],
  );

  useEffect(() => {
    if (activeThread) {
      setSelectedCompany(activeThread.company);
      setSelectedYears(activeThread.fiscalYears);
      setSelectedDocIds(activeThread.docIds ?? []);
    }
  }, [
    activeThread?.id,
    activeThread?.company,
    activeThread?.fiscalYears,
    activeThread?.docIds,
  ]);

  // Close popovers & mobile drawer on outside click or Escape
  useEffect(() => {
    function handlePointerDown(e: MouseEvent) {
      const target = e.target as Node;
      if (threadMenuRef.current && !threadMenuRef.current.contains(target)) {
        setThreadMenuOpen(false);
      }
      if (scopeMenuRef.current && !scopeMenuRef.current.contains(target)) {
        setScopeMenuOpen(false);
      }
      if (policyMenuRef.current && !policyMenuRef.current.contains(target)) {
        setPolicyInfoOpen(false);
      }
    }
    function handleKeyDown(e: KeyboardEvent) {
      if (e.key === "Escape") {
        setThreadMenuOpen(false);
        setScopeMenuOpen(false);
        setPolicyInfoOpen(false);
        setMobileEvidenceOpen(false);
      }
    }
    window.addEventListener("mousedown", handlePointerDown);
    window.addEventListener("keydown", handleKeyDown);
    return () => {
      window.removeEventListener("mousedown", handlePointerDown);
      window.removeEventListener("keydown", handleKeyDown);
    };
  }, []);

  useEffect(() => {
    if (threadScrollRef.current) {
      threadScrollRef.current.scrollTop = threadScrollRef.current.scrollHeight;
    }
  }, [activeThread?.messages.length, isSubmitting]);

  const scopedSingleDoc =
    selectedDocIds.length === 1
      ? documents.find((d) => d.doc_id === selectedDocIds[0]) ?? null
      : null;

  const scopeLabel = (() => {
    if (scopedSingleDoc) {
      return scopedSingleDoc.filename.replace(/\.pdf$/i, "");
    }
    const shortComp = selectedCompany
      ? selectedCompany.replace(/\s+Inc\.?$/i, "")
      : "All filings";
    if (selectedYears.length === 0) return `${shortComp} · All years`;
    if (selectedYears.length === 1) return `${shortComp} · FY${selectedYears[0]}`;
    const sorted = [...selectedYears].sort((a, b) => a - b);
    return `${shortComp} · FY${String(sorted[0]).slice(-2)}–${String(sorted[sorted.length - 1]).slice(-2)}`;
  })();

  const availableYears = Array.from(
    new Set(
      documents
        .filter((d) => !selectedCompany || d.company === selectedCompany)
        .map((d) => d.fiscal_year)
        .filter((y) => y > 0),
    ),
  ).sort((a, b) => b - a);

  const activeDoc = selectedCitation
    ? documents.find((d) => d.doc_id === selectedCitation.citation.doc_id) ?? null
    : null;

  async function handleSubmit(e?: React.FormEvent) {
    e?.preventDefault();
    const trimmed = draft.trim();
    if (!trimmed || isSubmitting) return;
    setDraft("");
    await onSubmitQuestion(trimmed, {
      company: selectedCompany,
      fiscalYears: selectedYears,
      docIds: selectedDocIds,
    });
  }

  function handleComposerKeyDown(e: React.KeyboardEvent<HTMLTextAreaElement>) {
    if (e.key === "Enter" && !e.shiftKey) {
      e.preventDefault();
      void handleSubmit();
    }
  }

  function handleCitationClick(runId: string, citation: Citation, origin: RunOrigin) {
    onSelectCitation(runId, citation, origin);
    if (typeof window !== "undefined" && window.innerWidth < 1024) {
      setMobileEvidenceOpen(true);
    }
  }

  const isEmptyThread = !activeThread || activeThread.messages.length === 0;
  const showDesktopSplit = !isEmptyThread || selectedCitation !== null;
  const canSend = draft.trim().length > 0 && !isSubmitting;
  const selectedCitationKey = selectedCitation
    ? `${selectedCitation.runId}:${selectedCitation.citation.citation_id}`
    : null;

  const composerElement = (
    <div className="flex flex-col gap-2">
      {uploadError && (
        <div
          role="alert"
          className="flex items-center justify-between gap-2 rounded-[8px] border border-[rgba(243,78,82,0.28)] bg-[var(--semantic-red-surface)] px-3 py-2 text-[12px] text-[var(--semantic-red-ink)]"
        >
          <span className="flex items-center gap-2">
            <AlertCircle className="h-3.5 w-3.5 shrink-0" aria-hidden="true" />
            <span>{uploadError}</span>
          </span>
          <button
            type="button"
            aria-label="Dismiss upload error"
            onClick={onDismissUploadError}
            className="inline-flex h-5 w-5 shrink-0 cursor-pointer items-center justify-center rounded hover:bg-white/10"
          >
            <X className="h-3 w-3" aria-hidden="true" />
          </button>
        </div>
      )}

      <form
        onSubmit={handleSubmit}
        className="linear-transition flex flex-col gap-2 rounded-[var(--radius-composer)] border border-[var(--border-solid)] bg-[var(--bg-card)] px-4 pt-3 pb-2.5 focus-within:border-[var(--accent-focus)]"
      >
        <textarea
          rows={1}
          value={draft}
          onChange={(e) => setDraft(e.target.value)}
          onKeyDown={handleComposerKeyDown}
          placeholder={
            isEmptyThread
              ? "Ask about indexed SEC filings..."
              : `Ask a follow-up about ${selectedCompany.replace(/\s+Inc\.?$/i, "")}'s filings...`
          }
          aria-label="Audit question composer"
          className="max-h-[120px] min-h-[26px] w-full resize-none bg-transparent text-[14px] leading-[1.5] text-[var(--text-primary)] placeholder:text-[var(--text-muted)] focus:outline-none focus-visible:shadow-none"
        />

        <div className="flex items-center justify-between gap-2 pt-0.5">
          {/* Left inline scope + policy indicators */}
          <div className="flex flex-wrap items-center gap-1.5">
            {/* Filing Scope Selector */}
            <div className="relative" ref={scopeMenuRef}>
              <button
                type="button"
                onClick={() => setScopeMenuOpen((o) => !o)}
                aria-expanded={scopeMenuOpen}
                className="linear-transition inline-flex h-[26px] cursor-pointer items-center gap-1.5 rounded-[6px] px-2 text-[12px] text-[var(--text-secondary)] hover:bg-[var(--bg-control-hover)] hover:text-[var(--text-primary)]"
              >
                <FileText
                  className="h-3.5 w-3.5 text-[var(--text-muted)]"
                  strokeWidth={1.6}
                  aria-hidden="true"
                />
                <span className="max-w-[180px] truncate">{scopeLabel}</span>
                <ChevronDown
                  className="h-3 w-3 text-[var(--text-muted)]"
                  strokeWidth={1.6}
                  aria-hidden="true"
                />
              </button>

              {scopeMenuOpen && (
                <div className="absolute bottom-[34px] left-0 z-30 w-[248px] rounded-[10px] border border-[var(--border-solid)] bg-[var(--bg-elevated)] p-2 shadow-[var(--shadow-popover)]">
                  {scopedSingleDoc && (
                    <div className="mb-1.5 flex items-center justify-between gap-2 rounded-[6px] bg-[var(--accent-surface)] px-2 py-1.5 text-[11px] text-[var(--accent-ink)]">
                      <span className="truncate">
                        Pinned: {scopedSingleDoc.filename}
                      </span>
                      <button
                        type="button"
                        onClick={() => setSelectedDocIds([])}
                        className="shrink-0 cursor-pointer underline hover:text-white"
                      >
                        Clear
                      </button>
                    </div>
                  )}

                  <div className="px-2 py-1 text-[11px] font-medium text-[var(--text-muted)]">
                    Company scope
                  </div>
                  {(companies.length > 0 ? companies : ["Apple Inc."]).map((comp) => (
                    <button
                      key={comp}
                      type="button"
                      onClick={() => {
                        setSelectedCompany(comp);
                        setSelectedDocIds([]);
                      }}
                      className="linear-transition flex w-full cursor-pointer items-center justify-between rounded-[6px] px-2 py-1.5 text-[12px] text-[var(--text-secondary)] hover:bg-[var(--bg-active-row)] hover:text-[var(--text-primary)]"
                    >
                      <span>{comp}</span>
                      {selectedCompany === comp && selectedDocIds.length === 0 && (
                        <Check
                          className="h-3.5 w-3.5 text-[var(--accent-ink)]"
                          aria-hidden="true"
                        />
                      )}
                    </button>
                  ))}

                  <div className="mt-1.5 border-t border-[var(--border-hairline)] px-2 pt-2 pb-1 text-[11px] font-medium text-[var(--text-muted)]">
                    Fiscal years
                  </div>
                  <div className="flex flex-wrap gap-1.5 px-2 pb-1">
                    {(availableYears.length > 0 ? availableYears : [2023, 2022]).map(
                      (yr) => {
                        const active = selectedYears.includes(yr);
                        return (
                          <button
                            key={yr}
                            type="button"
                            aria-pressed={active}
                            onClick={() => {
                              setSelectedDocIds([]);
                              setSelectedYears((prev) =>
                                prev.includes(yr)
                                  ? prev.filter((item) => item !== yr)
                                  : [...prev, yr].sort((a, b) => a - b),
                              );
                            }}
                            className={`linear-transition tabular-nums cursor-pointer rounded-[6px] px-2 py-1 text-[11px] font-medium ${
                              active
                                ? "bg-[var(--accent-surface)] text-[var(--accent-ink)]"
                                : "bg-[var(--bg-control)] text-[var(--text-muted)] hover:text-[var(--text-primary)]"
                            }`}
                          >
                            FY{yr}
                          </button>
                        );
                      },
                    )}
                  </div>
                </div>
              )}
            </div>

            {/* Enforced Strict Audit Policy Disclosure (strict_mode: true required by SPEC.md) */}
            <div className="relative" ref={policyMenuRef}>
              <button
                type="button"
                onClick={() => setPolicyInfoOpen((o) => !o)}
                aria-expanded={policyInfoOpen}
                className="linear-transition inline-flex h-[26px] cursor-pointer items-center gap-1.5 rounded-[6px] px-2 text-[12px] text-[var(--text-secondary)] hover:bg-[var(--bg-control-hover)] hover:text-[var(--text-primary)]"
              >
                <ShieldCheck
                  className="h-3.5 w-3.5 text-[var(--icon-accent-indigo)]"
                  strokeWidth={1.6}
                  aria-hidden="true"
                />
                <span>Strict audit</span>
              </button>

              {policyInfoOpen && (
                <div className="absolute bottom-[34px] left-0 z-30 w-[264px] rounded-[10px] border border-[var(--border-solid)] bg-[var(--bg-elevated)] p-3 text-[12px] shadow-[var(--shadow-popover)]">
                  <div className="font-medium text-[var(--text-primary)]">
                    Two-stage verification enforced
                  </div>
                  <p className="m-0 mt-1 leading-[1.45] text-[var(--text-muted)]">
                    All runs send <code className="font-mono text-[11px]">strict_mode: true</code> so Stage 1 deterministic grounding, Stage 2 entailment, and hard abstention always guard every answer.
                  </p>
                </div>
              )}
            </div>
          </div>

          {/* Right actions: ghost attach PDF + 28px circular send button */}
          <div className="flex items-center gap-1.5">
            <input
              ref={fileInputRef}
              type="file"
              accept="application/pdf,.pdf"
              className="hidden"
              onChange={(e) => {
                const file = e.target.files?.[0];
                if (file) onQuickUploadPdf(file);
                e.target.value = "";
              }}
            />
            <button
              type="button"
              aria-label="Attach PDF filing"
              title="Ingest a PDF filing"
              onClick={() => fileInputRef.current?.click()}
              className="linear-transition inline-flex h-[28px] w-[28px] cursor-pointer items-center justify-center rounded-full text-[var(--text-muted)] hover:bg-[var(--bg-control-hover)] hover:text-[var(--text-primary)]"
            >
              <Plus className="h-3.5 w-3.5" strokeWidth={1.7} aria-hidden="true" />
            </button>

            <button
              type="submit"
              aria-label="Send audit question"
              disabled={!canSend}
              className={`linear-transition inline-flex h-[28px] w-[28px] cursor-pointer items-center justify-center rounded-full ${
                canSend
                  ? "bg-[var(--accent-primary)] text-white hover:bg-[var(--accent-hover)]"
                  : "bg-[var(--bg-active-row)] text-[var(--text-muted)]"
              } disabled:cursor-not-allowed`}
            >
              <ArrowUp className="h-3.5 w-3.5" strokeWidth={1.9} aria-hidden="true" />
            </button>
          </div>
        </div>
      </form>
    </div>
  );

  return (
    <div
      className={`linear-panel-reveal relative flex h-full min-h-0 flex-col ${
        showDesktopSplit
          ? "lg:grid lg:grid-cols-[minmax(0,1.16fr)_minmax(380px,0.84fr)]"
          : ""
      }`}
    >
      {/* Left Pane: Conversation (always full height on narrow screens; centered full width on New Chat) */}
      <section
        aria-label="Audit conversation"
        className={`flex min-h-0 flex-1 flex-col ${
          showDesktopSplit ? "lg:border-r lg:border-[var(--border-subtle)]" : ""
        }`}
      >
        {/* Ultra-minimal 43px Header */}
        <header className="flex h-[var(--header-height)] shrink-0 items-center justify-between border-b border-[var(--border-subtle)] px-6">
          <div className="relative" ref={threadMenuRef}>
            <button
              type="button"
              onClick={() => setThreadMenuOpen((o) => !o)}
              aria-expanded={threadMenuOpen}
              className="linear-transition inline-flex h-[28px] cursor-pointer items-center gap-1.5 rounded-[6px] px-1.5 text-[13px] font-medium text-[var(--text-primary)] hover:bg-[var(--bg-elevated-hover)]"
            >
              <span>{isEmptyThread ? "New chat" : "Audit chat"}</span>
              <ChevronDown
                className="h-3.5 w-3.5 text-[var(--text-muted)]"
                strokeWidth={1.6}
                aria-hidden="true"
              />
            </button>

            {threadMenuOpen && (
              <div
                role="menu"
                aria-label="Audit threads"
                className="absolute top-[34px] left-0 z-30 w-[280px] rounded-[10px] border border-[var(--border-solid)] bg-[var(--bg-elevated)] p-1.5 shadow-[var(--shadow-popover)]"
              >
                <button
                  type="button"
                  role="menuitem"
                  onClick={() => {
                    onNewChat();
                    setThreadMenuOpen(false);
                  }}
                  className="linear-transition flex w-full cursor-pointer items-center gap-2 rounded-[6px] px-2.5 py-1.5 text-[12px] font-medium text-[var(--accent-ink)] hover:bg-[var(--bg-active-row)]"
                >
                  <Plus className="h-3.5 w-3.5" strokeWidth={1.7} aria-hidden="true" />
                  <span>New audit chat</span>
                </button>
                <div className="my-1 border-t border-[var(--border-hairline)]" />
                {threads.map((thread) => (
                  <button
                    key={thread.id}
                    type="button"
                    role="menuitem"
                    onClick={() => {
                      onSelectThread(thread.id);
                      setThreadMenuOpen(false);
                    }}
                    className={`linear-transition flex w-full cursor-pointer items-center justify-between gap-2 rounded-[6px] px-2.5 py-1.5 text-left text-[12px] ${
                      thread.id === activeThread?.id
                        ? "bg-[var(--bg-active-row)] text-[var(--text-primary)]"
                        : "text-[var(--text-secondary)] hover:bg-[var(--bg-elevated-hover)] hover:text-[var(--text-primary)]"
                    }`}
                  >
                    <span className="truncate">{thread.title}</span>
                    {thread.id === activeThread?.id && (
                      <Check
                        className="h-3.5 w-3.5 shrink-0 text-[var(--accent-ink)]"
                        aria-hidden="true"
                      />
                    )}
                  </button>
                ))}
              </div>
            )}
          </div>

          {/* Compact trigger on narrow viewports (< lg) to view Filing Evidence without blocking Send */}
          {selectedCitation && (
            <button
              type="button"
              onClick={() => setMobileEvidenceOpen(true)}
              className="linear-transition inline-flex h-[26px] cursor-pointer items-center gap-1.5 rounded-[6px] border border-[var(--border-solid)] bg-[var(--bg-control)] px-2.5 text-[12px] font-medium text-[var(--text-secondary)] hover:bg-[var(--bg-control-hover)] hover:text-[var(--text-primary)] lg:hidden"
            >
              <FileSearch className="h-3.5 w-3.5 text-[var(--accent-ink)]" aria-hidden="true" />
              <span>Evidence · p. {selectedCitation.citation.page}</span>
            </button>
          )}
        </header>

        {/* Thread Body or Linear-style Centered New Chat Empty State */}
        {isEmptyThread ? (
          <div className="flex min-h-0 flex-1 flex-col items-center justify-center overflow-y-auto px-6 py-8">
            <div className="flex w-full max-w-[580px] flex-col gap-5">
              {composerElement}

              <div className="flex flex-col gap-2.5">
                <span className="text-[12px] text-[var(--text-muted)]">
                  Get started with an audit check
                </span>
                <div className="grid grid-cols-1 gap-2.5 sm:grid-cols-3">
                  {STARTER_PROMPTS.map((item) => {
                    const Icon = item.icon;
                    return (
                      <button
                        key={item.id}
                        type="button"
                        onClick={() =>
                          void onSubmitQuestion(item.prompt, {
                            company: selectedCompany,
                            fiscalYears: selectedYears,
                            docIds: selectedDocIds,
                          })
                        }
                        className="linear-transition flex cursor-pointer flex-col items-start gap-2 rounded-[10px] border border-[var(--border-hairline)] bg-[var(--bg-elevated)] p-3.5 text-left hover:border-[var(--border-solid-hover)] hover:bg-[var(--bg-elevated-hover)]"
                      >
                        <Icon
                          className="h-4 w-4 text-[var(--text-secondary)]"
                          strokeWidth={1.5}
                          aria-hidden="true"
                        />
                        <div className="flex flex-col gap-1">
                          <span className="text-[13px] font-medium text-[var(--text-primary)]">
                            {item.title}
                          </span>
                          <span className="text-[12px] leading-[1.45] text-[var(--text-muted)]">
                            {item.subtitle}
                          </span>
                        </div>
                      </button>
                    );
                  })}
                </div>
              </div>
            </div>
          </div>
        ) : (
          <>
            <div
              ref={threadScrollRef}
              className="min-h-0 flex-1 overflow-y-auto px-6 py-6"
            >
              <div className="mx-auto flex max-w-[580px] flex-col gap-6">
                {activeThread.messages.map((msg) =>
                  msg.role === "user" ? (
                    <div key={msg.id} className="flex justify-end">
                      <div className="max-w-[78%] rounded-[12px] bg-[var(--bg-card)] px-4 py-2.5 text-[14px] leading-[1.5] text-[var(--text-primary)]">
                        {msg.text}
                      </div>
                    </div>
                  ) : msg.error ? (
                    <div
                      key={msg.id}
                      role="alert"
                      className="flex items-start gap-2.5 rounded-[10px] border border-[rgba(243,78,82,0.28)] bg-[var(--semantic-red-surface)] px-4 py-3 text-[13px] text-[var(--semantic-red-ink)]"
                    >
                      <AlertCircle
                        className="mt-0.5 h-4 w-4 shrink-0"
                        aria-hidden="true"
                      />
                      <div className="flex flex-col gap-0.5">
                        <span className="font-medium">Audit query failed</span>
                        <span className="text-[12px] opacity-90">{msg.error}</span>
                      </div>
                    </div>
                  ) : msg.response ? (
                    <AuditMessage
                      key={msg.id}
                      response={msg.response}
                      origin={msg.origin ?? "live"}
                      selectedCitationKey={selectedCitationKey}
                      onSelectCitation={handleCitationClick}
                      onExportAuditLog={onExportAuditLog}
                    />
                  ) : (
                    <p
                      key={msg.id}
                      className="m-0 text-[15px] leading-[1.6] text-[var(--text-body)]"
                    >
                      {msg.text}
                    </p>
                  ),
                )}

                {isSubmitting && (
                  <div
                    className="flex flex-col gap-2.5"
                    role="status"
                    aria-label="Running verification gate"
                  >
                    <div className="flex items-center gap-2 text-[12px] text-[var(--text-muted)]">
                      <Sparkles
                        className="h-3.5 w-3.5 animate-pulse text-[var(--accent-ink)]"
                        strokeWidth={1.6}
                        aria-hidden="true"
                      />
                      <span>
                        Retrieving filings, evaluating Python math sandbox, and running
                        verification gate…
                      </span>
                    </div>
                    <div className="flex flex-col gap-2">
                      <div className="h-3.5 w-4/5 animate-pulse rounded bg-[var(--bg-elevated)]" />
                      <div className="h-3.5 w-3/5 animate-pulse rounded bg-[var(--bg-elevated)]" />
                    </div>
                  </div>
                )}
              </div>
            </div>

            {/* Bottom floating composer — always reserved with shrink-0 */}
            <div className="shrink-0 px-6 pb-5 pt-2">
              <div className="mx-auto max-w-[580px]">{composerElement}</div>
            </div>
          </>
        )}
      </section>

      {/* Desktop Right Pane: Filing Evidence (hidden on empty New Chat so workspace stays calm) */}
      {showDesktopSplit && (
        <div className="hidden min-h-0 lg:block">
          <EvidencePane
            selected={selectedCitation}
            document={activeDoc}
            backendOnline={backendOnline}
          />
        </div>
      )}

      {/* Compact Viewport (< lg) Slide-Over Evidence Drawer */}
      {mobileEvidenceOpen && (
        <div
          role="dialog"
          aria-modal="true"
          aria-label="Filing evidence drawer"
          className="fixed inset-0 z-40 flex justify-end bg-black/60 lg:hidden"
          onMouseDown={(e) => {
            if (e.target === e.currentTarget) setMobileEvidenceOpen(false);
          }}
        >
          <div className="h-full w-full max-w-[520px] border-l border-[var(--border-subtle)] bg-[var(--bg-evidence)] shadow-[var(--shadow-modal)]">
            <EvidencePane
              selected={selectedCitation}
              document={activeDoc}
              backendOnline={backendOnline}
              onClose={() => setMobileEvidenceOpen(false)}
            />
          </div>
        </div>
      )}
    </div>
  );
}
