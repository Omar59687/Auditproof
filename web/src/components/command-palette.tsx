"use client";

import React from "react";
import { useTheme } from "next-themes";
import {
  IconAdjustmentsHorizontal,
  IconDashboard,
  IconFileSearch,
  IconFiles,
  IconFileText,
  IconHistory,
  IconMessageCircleSpark,
  IconMoon,
  IconPlus,
  IconShieldCheck,
  IconSparkles,
  IconSun,
  IconUpload,
} from "@tabler/icons-react";
import type { DocumentRecord } from "@/lib/api-types";
import {
  getWorkspaceColorStyle,
  getWorkspaceIconComponent,
} from "@/lib/workspace-theme";
import type {
  AuditLogEntry,
  AuditThread,
  CompanyWorkspace,
  DocumentDisplayOverride,
  NavView,
  WorkspaceTocNode,
} from "@/lib/workspace-types";
import { cn } from "@/lib/utils";
import {
  CommandDialog,
  CommandEmpty,
  CommandGroup,
  CommandInput,
  CommandItem,
  CommandList,
  CommandSeparator,
} from "@/components/ui/command";

export interface CommandPaletteProps {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  workspaces: CompanyWorkspace[];
  activeWorkspaceId: string | "all";
  documents: DocumentRecord[];
  docOverrides: Record<string, DocumentDisplayOverride>;
  tocNodes?: WorkspaceTocNode[];
  threads?: AuditThread[];
  auditLogs?: AuditLogEntry[];
  onSelectWorkspace: (workspaceId: string | "all") => void;
  onCreateWorkspace: () => void;
  onNavigate: (view: NavView) => void;
  onAuditDocument: (doc: DocumentRecord) => void;
  onOpenDocument?: (doc: DocumentRecord) => void;
  onRunQuickPrompt: (prompt: string) => void;
  onNewChat: () => void;
  onSelectTocNode?: (node: WorkspaceTocNode) => void;
  onSelectThread?: (threadId: string) => void;
  onSelectAuditRun?: (entry: AuditLogEntry) => void;
  onOpenUpload?: () => void;
}

function buildWorkspaceQuickPrompts(
  activeWorkspace: CompanyWorkspace | null,
  documents: DocumentRecord[],
): string[] {
  const scopeLabel = activeWorkspace?.name ?? "the uploaded filings";
  if (documents.length === 0) {
    return [
      `Summarize what ${scopeLabel} covers once documents are indexed.`,
      "Which required disclosures or financial statements are missing from this workspace?",
      "Explain how AuditProof verifies numbers and handles abstentions.",
    ];
  }
  const latestDoc = documents[0];
  const latestLabel = latestDoc.display_name || latestDoc.filename;
  const years = Array.from(
    new Set(documents.map((d) => d.fiscal_year).filter((y) => y > 0)),
  ).sort((a, b) => a - b);

  const prompts: string[] = [
    years.length >= 2
      ? `How did total revenue and net income change from FY${years[0]} to FY${years[years.length - 1]} in ${scopeLabel}?`
      : `Summarize the key verified financial figures and disclosures in ${latestLabel}.`,
    `What key risks, contingencies, or auditor notes are highlighted in ${latestLabel}?`,
    `List any figures in ${scopeLabel} that rely on chart or OCR extraction versus audited tables.`,
  ];
  return prompts;
}

export function CommandPalette({
  open,
  onOpenChange,
  workspaces,
  activeWorkspaceId,
  documents,
  docOverrides,
  tocNodes = [],
  threads = [],
  auditLogs = [],
  onSelectWorkspace,
  onCreateWorkspace,
  onNavigate,
  onAuditDocument,
  onOpenDocument,
  onRunQuickPrompt,
  onNewChat,
  onSelectTocNode,
  onSelectThread,
  onSelectAuditRun,
  onOpenUpload,
}: CommandPaletteProps) {
  const { resolvedTheme, setTheme } = useTheme();
  const isDark = resolvedTheme !== "light";

  function run(fn: () => void) {
    // Close palette before executing callback to avoid focus-trap races with target dialogs
    onOpenChange(false);
    fn();
  }

  const activeWorkspace =
    activeWorkspaceId === "all"
      ? null
      : (workspaces.find((w) => w.id === activeWorkspaceId) ?? null);
  const quickPrompts = React.useMemo(
    () => buildWorkspaceQuickPrompts(activeWorkspace, documents),
    [activeWorkspace, documents],
  );

  return (
    <CommandDialog
      open={open}
      onOpenChange={onOpenChange}
      title="Workspace search"
      description="Search workspaces, PDFs, sections, chat history, audit runs, or actions."
    >
      <CommandInput
        dir="auto"
        placeholder="Search workspaces, PDFs, sections, chats, or actions..."
      />
      <CommandList>
        <CommandEmpty>No matching workspaces, PDFs, sections, chats, or actions.</CommandEmpty>

        <CommandGroup heading="Quick Actions">
          {onOpenUpload && (
            <CommandItem
              value="action upload pdf file ingest"
              onSelect={() => run(onOpenUpload)}
            >
              <IconUpload className="size-4 text-muted-foreground" stroke={1.75} />
              <span>Upload PDF</span>
            </CommandItem>
          )}
          <CommandItem
            value="action new audit chat"
            onSelect={() => run(onNewChat)}
          >
            <IconMessageCircleSpark className="size-4 text-muted-foreground" stroke={1.75} />
            <span>New Audit Chat</span>
          </CommandItem>
          <CommandItem
            value="action create new company workspace"
            onSelect={() => run(onCreateWorkspace)}
          >
            <IconPlus className="size-4 text-muted-foreground" stroke={1.9} />
            <span>Create new workspace…</span>
          </CommandItem>
          <CommandItem
            value="action theme toggle dark light appearance mode"
            onSelect={() => run(() => setTheme(isDark ? "light" : "dark"))}
          >
            {isDark ? (
              <IconSun className="size-4 text-muted-foreground" stroke={1.75} />
            ) : (
              <IconMoon className="size-4 text-muted-foreground" stroke={1.75} />
            )}
            <span>{isDark ? "Switch to light mode" : "Switch to dark mode"}</span>
          </CommandItem>
        </CommandGroup>

        <CommandSeparator />

        <CommandGroup heading="Workspaces">
          {workspaces.map((ws) => {
            const IconComponent = getWorkspaceIconComponent(ws.icon, ws.ticker);
            const colorStyle = getWorkspaceColorStyle(ws.color);
            return (
              <CommandItem
                key={ws.id}
                value={`workspace ${ws.name} ${ws.ticker} ${ws.id}`}
                onSelect={() => run(() => onSelectWorkspace(ws.id))}
              >
                <span
                  className={cn(
                    "flex size-5 shrink-0 items-center justify-center rounded-md",
                    colorStyle.subtleBadgeClass,
                  )}
                >
                  <IconComponent className="size-3" stroke={1.9} />
                </span>
                <span className="truncate">{ws.name}</span>
                <span className="ml-auto shrink-0 font-mono text-xs text-muted-foreground">
                  {ws.ticker}
                  {activeWorkspaceId === ws.id ? " · Active" : ""}
                </span>
              </CommandItem>
            );
          })}
        </CommandGroup>

        {documents.length > 0 && (
          <>
            <CommandSeparator />
            <CommandGroup heading="Documents">
              {documents.map((doc) => {
                const displayName =
                  docOverrides[doc.doc_id]?.displayName ||
                  doc.display_name ||
                  doc.filename;
                const year = docOverrides[doc.doc_id]?.fiscalYear ?? doc.fiscal_year;
                const searchValue = `document ${displayName} ${doc.filename} ${doc.company} ${year > 0 ? year : ""} ${doc.doc_id}`;
                return (
                  <CommandItem
                    key={doc.doc_id}
                    value={searchValue}
                    onSelect={() =>
                      run(() =>
                        onOpenDocument ? onOpenDocument(doc) : onAuditDocument(doc),
                      )
                    }
                  >
                    <IconFileText className="size-4 text-muted-foreground" stroke={1.75} />
                    <span className="truncate">{displayName}</span>
                    {year > 0 && (
                      <span className="ml-auto shrink-0 font-mono text-xs text-muted-foreground">
                        {year}
                      </span>
                    )}
                  </CommandItem>
                );
              })}
            </CommandGroup>
          </>
        )}

        {tocNodes.length > 0 && (
          <>
            <CommandSeparator />
            <CommandGroup heading="Document Sections">
              {tocNodes.map((node) => (
                <CommandItem
                  key={node.id}
                  value={`section ${node.title} ${node.sectionType} p ${node.page} ${node.id}`}
                  onSelect={() => run(() => onSelectTocNode?.(node))}
                >
                  <IconFileSearch className="size-4 text-muted-foreground" stroke={1.75} />
                  <span className="truncate">{node.title}</span>
                  <span className="ml-auto flex shrink-0 items-center gap-2 text-xs text-muted-foreground">
                    <span>{node.sectionType}</span>
                    <span className="font-mono tabular-nums">p. {node.page}</span>
                  </span>
                </CommandItem>
              ))}
            </CommandGroup>
          </>
        )}

        {threads.length > 0 && (
          <>
            <CommandSeparator />
            <CommandGroup heading="Chat History">
              {threads.map((thread) => (
                <CommandItem
                  key={thread.id}
                  value={`chat thread ${thread.title} ${thread.company} ${thread.id}`}
                  onSelect={() => run(() => onSelectThread?.(thread.id))}
                >
                  <IconHistory className="size-4 text-muted-foreground" stroke={1.75} />
                  <span dir="auto" className="truncate">{thread.title}</span>
                  <span className="ml-auto shrink-0 font-mono text-xs text-muted-foreground tabular-nums">
                    {thread.messages.length}{" "}
                    {thread.messages.length === 1 ? "msg" : "msgs"}
                  </span>
                </CommandItem>
              ))}
            </CommandGroup>
          </>
        )}

        {auditLogs.length > 0 && (
          <>
            <CommandSeparator />
            <CommandGroup heading="Audit Runs">
              {auditLogs.map((entry) => {
                const isVerified = entry.response.verdict === "VERIFIED";
                return (
                  <CommandItem
                    key={entry.runId}
                    value={`audit run ${entry.question} ${entry.response.verdict} ${entry.runId}`}
                    onSelect={() => run(() => onSelectAuditRun?.(entry))}
                  >
                    <IconShieldCheck className="size-4 text-muted-foreground" stroke={1.75} />
                    <span dir="auto" className="truncate">{entry.question}</span>
                    <span
                      className={cn(
                        "ml-auto shrink-0 rounded-full px-2 py-0.5 text-[10px] font-medium",
                        isVerified
                          ? "bg-emerald-500/10 text-emerald-700 dark:text-emerald-400"
                          : "bg-amber-500/10 text-amber-700 dark:text-amber-400",
                      )}
                    >
                      {isVerified ? "Verified" : "Abstained"}
                    </span>
                  </CommandItem>
                );
              })}
            </CommandGroup>
          </>
        )}

        <CommandSeparator />

        <CommandGroup heading="Navigation">
          <CommandItem
            value="nav quick overview dashboard kpis"
            onSelect={() => run(() => onNavigate("overview"))}
          >
            <IconDashboard className="size-4 text-muted-foreground" stroke={1.75} />
            <span>Quick Overview</span>
          </CommandItem>
          <CommandItem
            value="nav filings pdfs documents upload"
            onSelect={() => run(() => onNavigate("filings"))}
          >
            <IconFiles className="size-4 text-muted-foreground" stroke={1.75} />
            <span>Filings &amp; PDFs</span>
          </CommandItem>
          <CommandItem
            value="nav audit log history verification replay"
            onSelect={() => run(() => onNavigate("audit-log"))}
          >
            <IconShieldCheck className="size-4 text-muted-foreground" stroke={1.75} />
            <span>Audit Log</span>
          </CommandItem>
          <CommandItem
            value="nav settings ollama strict mode"
            onSelect={() => run(() => onNavigate("settings"))}
          >
            <IconAdjustmentsHorizontal className="size-4 text-muted-foreground" stroke={1.75} />
            <span>Settings</span>
          </CommandItem>
        </CommandGroup>

        <CommandSeparator />

        <CommandGroup heading="Quick Audit Checks">
          {quickPrompts.map((prompt) => (
            <CommandItem
              key={prompt}
              value={`prompt ${prompt}`}
              onSelect={() => run(() => onRunQuickPrompt(prompt))}
            >
              <IconSparkles className="size-4 text-muted-foreground" stroke={1.75} />
              <span className="truncate">{prompt}</span>
            </CommandItem>
          ))}
        </CommandGroup>
      </CommandList>
    </CommandDialog>
  );
}
