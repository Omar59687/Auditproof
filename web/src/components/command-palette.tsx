"use client";

import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import {
  Bell,
  Bot,
  CornerDownLeft,
  FileText,
  FolderOpen,
  MessageSquare,
  Plus,
  Search,
  Settings,
  Sparkles,
} from "lucide-react";
import type { DocumentRecord } from "@/lib/api-types";
import type { NavView } from "@/lib/workspace-types";

export interface CommandPaletteProps {
  open: boolean;
  onClose: () => void;
  documents: DocumentRecord[];
  onNavigate: (view: NavView) => void;
  onAuditDocument: (doc: DocumentRecord) => void;
  onRunQuickPrompt: (prompt: string) => void;
  onNewChat: () => void;
}

type PaletteGroupId = "views" | "filings" | "prompts";

interface PaletteItem {
  id: string;
  group: PaletteGroupId;
  label: string;
  subtitle?: string;
  keywords: string;
  icon: React.ReactNode;
  onSelect: () => void;
}

const GROUP_LABELS: Array<{ id: PaletteGroupId; label: string }> = [
  { id: "views", label: "Workspace views" },
  { id: "filings", label: "Indexed filings" },
  { id: "prompts", label: "Audit checks" },
];

const QUICK_PROMPTS = [
  "Compare Apple FY22–23 total net sales",
  "Test hard abstention (Jordan Q4 sales)",
  "Check Services margin chart honesty",
];

export function CommandPalette({
  open,
  onClose,
  documents,
  onNavigate,
  onAuditDocument,
  onRunQuickPrompt,
  onNewChat,
}: CommandPaletteProps) {
  const [query, setQuery] = useState("");
  const [activeIndex, setActiveIndex] = useState(0);
  const dialogRef = useRef<HTMLDivElement>(null);
  const inputRef = useRef<HTMLInputElement>(null);
  const previousFocusRef = useRef<HTMLElement | null>(null);
  const itemRefs = useRef<Record<string, HTMLButtonElement | null>>({});

  const closeAndRestoreFocus = useCallback(() => {
    const prev = previousFocusRef.current;
    onClose();
    if (prev && typeof prev.focus === "function") {
      requestAnimationFrame(() => prev.focus());
    }
  }, [onClose]);

  useEffect(() => {
    if (!open) return;
    const active = document.activeElement;
    if (
      active instanceof HTMLElement &&
      !dialogRef.current?.contains(active)
    ) {
      previousFocusRef.current = active;
    }
    setQuery("");
    setActiveIndex(0);
    inputRef.current?.focus();
  }, [open]);

  const allItems = useMemo<PaletteItem[]>(() => {
    const viewItems: PaletteItem[] = [
      {
        id: "view-chat",
        group: "views",
        label: "Chat",
        subtitle: "Split-screen audited Q&A and evidence viewer",
        keywords: "chat workspace audit qa evidence",
        icon: (
          <MessageSquare
            className="h-[15px] w-[15px] text-[var(--icon-accent-indigo)]"
            strokeWidth={1.75}
            aria-hidden="true"
          />
        ),
        onSelect: () => onNavigate("chat"),
      },
      {
        id: "view-agents",
        group: "views",
        label: "Agents",
        subtitle: "Pipeline checks and verification routing",
        keywords: "agents pipeline verification routing",
        icon: (
          <Bot
            className="h-[15px] w-[15px] text-[var(--icon-accent-violet)]"
            strokeWidth={1.75}
            aria-hidden="true"
          />
        ),
        onSelect: () => onNavigate("agents"),
      },
      {
        id: "view-documents",
        group: "views",
        label: "Documents / PDFs",
        subtitle: "Browse and ingest indexed filings",
        keywords: "documents pdfs filings upload ingest",
        icon: (
          <FolderOpen
            className="h-[15px] w-[15px] text-[var(--icon-accent-sky)]"
            strokeWidth={1.75}
            aria-hidden="true"
          />
        ),
        onSelect: () => onNavigate("documents"),
      },
      {
        id: "view-notifications",
        group: "views",
        label: "Notifications",
        subtitle: "Ingestion updates and abstention alerts",
        keywords: "notifications alerts inbox updates",
        icon: (
          <Bell
            className="h-[15px] w-[15px] text-[var(--icon-accent-amber)]"
            strokeWidth={1.75}
            aria-hidden="true"
          />
        ),
        onSelect: () => onNavigate("notifications"),
      },
      {
        id: "view-settings",
        group: "views",
        label: "Connections & Settings",
        subtitle: "Backend health, strict mode, and preferences",
        keywords: "connections settings preferences model backend",
        icon: (
          <Settings
            className="h-[15px] w-[15px] text-[var(--text-muted)]"
            strokeWidth={1.75}
            aria-hidden="true"
          />
        ),
        onSelect: () => onNavigate("settings"),
      },
      {
        id: "action-new-chat",
        group: "views",
        label: "New audit chat",
        subtitle: "Start a fresh verification thread",
        keywords: "new audit chat create thread start",
        icon: (
          <Plus
            className="h-[15px] w-[15px] text-[var(--semantic-green-ink)]"
            strokeWidth={1.75}
            aria-hidden="true"
          />
        ),
        onSelect: () => onNewChat(),
      },
    ];

    const filingItems: PaletteItem[] = documents.map((doc) => ({
      id: `doc-${doc.doc_id}`,
      group: "filings",
      label: doc.filename,
      subtitle: `${doc.company} · FY${doc.fiscal_year} · ${doc.page_count} ${
        doc.page_count === 1 ? "page" : "pages"
      }`,
      keywords: `${doc.filename} ${doc.company} fy${doc.fiscal_year} ${doc.fiscal_year} ${doc.doc_type}`,
      icon: (
        <FileText
          className="h-[15px] w-[15px] text-[var(--icon-accent-indigo)]"
          strokeWidth={1.75}
          aria-hidden="true"
        />
      ),
      onSelect: () => onAuditDocument(doc),
    }));

    const promptItems: PaletteItem[] = QUICK_PROMPTS.map((prompt, index) => ({
      id: `prompt-${index}`,
      group: "prompts",
      label: prompt,
      keywords: `prompt check audit ${prompt}`,
      icon: (
        <Sparkles
          className="h-[15px] w-[15px] text-[var(--icon-accent-violet)]"
          strokeWidth={1.75}
          aria-hidden="true"
        />
      ),
      onSelect: () => onRunQuickPrompt(prompt),
    }));

    return [...viewItems, ...filingItems, ...promptItems];
  }, [documents, onNavigate, onAuditDocument, onRunQuickPrompt, onNewChat]);

  const filteredItems = useMemo(() => {
    const q = query.trim().toLowerCase();
    if (!q) return allItems;
    return allItems.filter(
      (item) =>
        item.label.toLowerCase().includes(q) ||
        (item.subtitle?.toLowerCase().includes(q) ?? false) ||
        item.keywords.toLowerCase().includes(q),
    );
  }, [allItems, query]);

  const safeActiveIndex =
    filteredItems.length === 0
      ? -1
      : Math.min(activeIndex, filteredItems.length - 1);

  const activeItem =
    safeActiveIndex >= 0 ? filteredItems[safeActiveIndex] : undefined;

  useEffect(() => {
    if (!open || !activeItem) return;
    itemRefs.current[activeItem.id]?.scrollIntoView?.({ block: "nearest" });
  }, [open, activeItem]);

  // Modal focus containment + Escape handling
  useEffect(() => {
    if (!open) return;
    const handleGlobalKeyDown = (event: KeyboardEvent) => {
      if (event.key === "Escape") {
        event.preventDefault();
        closeAndRestoreFocus();
        return;
      }
      if (event.key === "Tab" && dialogRef.current) {
        const focusables = Array.from(
          dialogRef.current.querySelectorAll<HTMLElement>(
            'input:not([disabled]), button:not([disabled]):not([tabindex="-1"]), [tabindex]:not([tabindex="-1"])',
          ),
        );
        if (focusables.length === 0) {
          event.preventDefault();
          return;
        }
        const first = focusables[0];
        const last = focusables[focusables.length - 1];
        const current = document.activeElement;
        if (event.shiftKey) {
          if (current === first || !dialogRef.current.contains(current)) {
            event.preventDefault();
            last.focus();
          }
        } else if (current === last || !dialogRef.current.contains(current)) {
          event.preventDefault();
          first.focus();
        }
      }
    };
    window.addEventListener("keydown", handleGlobalKeyDown);
    return () => window.removeEventListener("keydown", handleGlobalKeyDown);
  }, [open, closeAndRestoreFocus]);

  if (!open) {
    return null;
  }

  const executeItem = (item: PaletteItem) => {
    item.onSelect();
    onClose();
  };

  const handleInputKeyDown = (event: React.KeyboardEvent<HTMLInputElement>) => {
    if (event.key === "Escape") {
      event.preventDefault();
      closeAndRestoreFocus();
      return;
    }
    if (event.key === "ArrowDown") {
      event.preventDefault();
      if (filteredItems.length === 0) return;
      setActiveIndex((prev) => (prev + 1) % filteredItems.length);
      return;
    }
    if (event.key === "ArrowUp") {
      event.preventDefault();
      if (filteredItems.length === 0) return;
      setActiveIndex(
        (prev) => (prev - 1 + filteredItems.length) % filteredItems.length,
      );
      return;
    }
    if (event.key === "Enter" && activeItem) {
      event.preventDefault();
      executeItem(activeItem);
    }
  };

  let flatCursor = 0;

  return (
    <div
      className="fixed inset-0 z-50 flex items-start justify-center bg-black/55 px-4 pt-[14vh]"
      onMouseDown={(event) => {
        if (event.target === event.currentTarget) {
          closeAndRestoreFocus();
        }
      }}
    >
      <div
        ref={dialogRef}
        role="dialog"
        aria-modal="true"
        aria-label="Workspace search"
        className="w-full max-w-[560px] overflow-hidden rounded-[12px] border border-[var(--border-solid)] bg-[var(--bg-elevated)] shadow-[var(--shadow-modal)]"
      >
        {/* Top search row with subtle focus underline rather than raw input box */}
        <div className="flex h-[48px] items-center gap-2.5 border-b border-[var(--border-subtle)] px-4 focus-within:border-[var(--accent-focus)]">
          <Search
            className="h-4 w-4 shrink-0 text-[var(--text-muted)]"
            strokeWidth={1.75}
            aria-hidden="true"
          />
          <input
            ref={inputRef}
            type="text"
            role="combobox"
            aria-expanded="true"
            aria-autocomplete="list"
            value={query}
            onChange={(event) => {
              setQuery(event.target.value);
              setActiveIndex(0);
            }}
            onKeyDown={handleInputKeyDown}
            placeholder="Search filings, views, or audit prompts..."
            aria-label="Search filings, views, or audit prompts"
            aria-controls="command-palette-listbox"
            aria-activedescendant={
              activeItem ? `palette-opt-${activeItem.id}` : undefined
            }
            className="min-w-0 flex-1 bg-transparent text-[13px] text-[var(--text-primary)] placeholder:text-[var(--text-muted)] focus:outline-none focus-visible:shadow-none"
          />
          <button
            type="button"
            onClick={closeAndRestoreFocus}
            aria-label="Close workspace search"
            className="linear-transition cursor-pointer rounded-[4px] border border-[var(--inline-chip-border)] bg-[var(--inline-chip-bg)] px-1.5 py-0.5 font-mono text-[11px] leading-none text-[var(--text-muted)] hover:text-[var(--text-primary)]"
          >
            Esc
          </button>
        </div>

        {/* Grouped results */}
        <div
          id="command-palette-listbox"
          role="listbox"
          aria-label="Search results"
          className="max-h-[380px] overflow-y-auto p-1.5"
        >
          {filteredItems.length === 0 ? (
            <div className="px-3 py-8 text-center text-[12px] text-[var(--text-muted)]">
              No matches for &ldquo;{query.trim()}&rdquo;
            </div>
          ) : (
            GROUP_LABELS.map((group) => {
              const items = filteredItems.filter(
                (item) => item.group === group.id,
              );
              if (items.length === 0) return null;

              return (
                <div key={group.id} className="mb-1.5 last:mb-0">
                  <div className="px-2.5 pt-2 pb-1 text-[11px] font-medium text-[var(--text-muted)]">
                    {group.label}
                  </div>
                  <div className="flex flex-col gap-0.5">
                    {items.map((item) => {
                      const itemIndex = flatCursor++;
                      const isActive = itemIndex === safeActiveIndex;
                      return (
                        <button
                          key={item.id}
                          ref={(node) => {
                            itemRefs.current[item.id] = node;
                          }}
                          id={`palette-opt-${item.id}`}
                          type="button"
                          role="option"
                          tabIndex={-1}
                          aria-selected={isActive}
                          onMouseEnter={() => setActiveIndex(itemIndex)}
                          onClick={() => executeItem(item)}
                          className={`linear-transition flex w-full cursor-pointer items-center justify-between gap-3 rounded-[6px] px-2.5 py-2 text-left ${
                            isActive
                              ? "bg-[var(--bg-active-row)] text-[var(--text-primary)]"
                              : "text-[var(--text-secondary)] hover:bg-[var(--bg-elevated-hover)]"
                          }`}
                        >
                          <div className="flex min-w-0 items-center gap-2.5">
                            <span className="shrink-0">{item.icon}</span>
                            <div className="min-w-0">
                              <div className="truncate text-[13px] font-medium">
                                {item.label}
                              </div>
                              {item.subtitle && (
                                <div className="truncate text-[12px] text-[var(--text-muted)]">
                                  {item.subtitle}
                                </div>
                              )}
                            </div>
                          </div>
                          {isActive && (
                            <CornerDownLeft
                              className="h-3.5 w-3.5 shrink-0 text-[var(--text-muted)]"
                              aria-hidden="true"
                            />
                          )}
                        </button>
                      );
                    })}
                  </div>
                </div>
              );
            })
          )}
        </div>

        {/* Quiet keyboard footer */}
        <div className="flex items-center justify-between border-t border-[var(--border-subtle)] bg-[var(--bg-base)] px-4 py-2 text-[11px] text-[var(--text-muted)]">
          <div className="flex items-center gap-3">
            <span>↑↓ Navigate</span>
            <span>↵ Select</span>
          </div>
          <span>Esc Close</span>
        </div>
      </div>
    </div>
  );
}
