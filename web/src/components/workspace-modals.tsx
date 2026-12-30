"use client";

import React, { useEffect, useRef, useState } from "react";
import {
  IconAlertTriangle,
  IconCheck,
  IconChevronDown,
  IconFileUpload,
  IconLoader2,
  IconUpload,
} from "@tabler/icons-react";
import type { DocType } from "@/lib/api-types";
import type { CompanyWorkspace } from "@/lib/workspace-types";
import {
  WORKSPACE_COLORS,
  WORKSPACE_ICONS,
  getWorkspaceColorStyle,
  getWorkspaceIconComponent,
  resolveWorkspaceIconKey,
  type WorkspaceColorKey,
  type WorkspaceIconKey,
} from "@/lib/workspace-theme";
import { cn } from "@/lib/utils";
import { Button } from "@/components/ui/button";
import {
  Collapsible,
  CollapsibleContent,
  CollapsibleTrigger,
} from "@/components/ui/collapsible";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import {
  AlertDialog,
  AlertDialogAction,
  AlertDialogCancel,
  AlertDialogContent,
  AlertDialogDescription,
  AlertDialogFooter,
  AlertDialogHeader,
  AlertDialogTitle,
} from "@/components/ui/alert-dialog";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import {
  Select,
  SelectContent,
  SelectGroup,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select";

function normalizeWorkspaceColorKey(color?: string): WorkspaceColorKey {
  if (!color) return "obsidian";
  const normalized = color.trim().toLowerCase();
  const match = WORKSPACE_COLORS.find((entry) => entry.key === normalized);
  return match?.key ?? "obsidian";
}

function isPdfFile(file: File): boolean {
  return (
    file.type === "application/pdf" ||
    file.name.toLowerCase().endsWith(".pdf")
  );
}

function formatFileSize(bytes: number): string {
  const kb = bytes / 1024;
  if (kb >= 1024) {
    return `${(kb / 1024).toFixed(1)} MB`;
  }
  return `${kb.toFixed(1)} KB`;
}

export function inferPdfUploadMetadata(filename: string): {
  docType: DocType;
  fiscalYear: string;
} {
  let docType: DocType = "other";
  if (
    /(?:^|[^a-z0-9])(?:form[-_\s]?)?10[-_\s]?k(?![a-z0-9])|(?:^|[^a-z0-9])10[-_\s]?q4(?![a-z0-9])|(?:^|[^a-z0-9])annual[-_\s]*report(?![a-z0-9])/i.test(
      filename,
    )
  ) {
    docType = "10-K";
  } else if (/(?:^|[^a-z0-9])(?:form[-_\s]?)?10[-_\s]?q(?:[1-3])?(?![a-z0-9])/i.test(filename)) {
    docType = "10-Q";
  } else if (/(?:^|[^a-z0-9])audit(?:ed)?(?:[-_\s]*(?:report|statement|filing))?(?![a-z0-9])/i.test(filename)) {
    docType = "audit_report";
  }

  const fyRegex = /(?:^|[^a-z0-9])fy[-_\s]?(199\d|20[0-2]\d|203[0-5])(?:[^0-9]|$)/i;
  const yearRegex = /(?:^|[^0-9])(199\d|20[0-2]\d|203[0-5])(?:[^0-9]|$)/;
  const fyMatch = filename.match(fyRegex);
  const yearMatch = fyMatch ?? filename.match(yearRegex);
  const fiscalYear = yearMatch ? yearMatch[1] : "";

  return { docType, fiscalYear };
}

function defaultDisplayNameForPdf(filename: string): string {
  return filename.replace(/\.pdf$/i, "") || filename;
}

/* ── Shared Workspace Appearance Picker ─────────────────────────────────── */

function WorkspaceAppearancePicker({
  name,
  ticker,
  icon,
  color,
  onIconChange,
  onColorChange,
}: {
  name: string;
  ticker: string;
  icon: WorkspaceIconKey;
  color: WorkspaceColorKey;
  onIconChange: (icon: WorkspaceIconKey) => void;
  onColorChange: (color: WorkspaceColorKey) => void;
}) {
  const colorStyle = getWorkspaceColorStyle(color);
  const PreviewIcon = getWorkspaceIconComponent(icon);
  const previewTicker =
    ticker.trim().toUpperCase().slice(0, 6) ||
    name
      .trim()
      .replace(/[^A-Za-z0-9]/g, "")
      .toUpperCase()
      .slice(0, 4) ||
    "WS";
  const selectedIconLabel =
    WORKSPACE_ICONS.find((item) => item.key === icon)?.label ?? "Building";

  return (
    <div className="flex flex-col gap-3.5 rounded-xl border border-border/80 bg-muted/25 p-3.5">
      <div className="flex items-center gap-3">
        <div
          className={cn(
            "flex size-10 shrink-0 items-center justify-center rounded-xl transition-colors",
            colorStyle.badgeClass,
          )}
        >
          <PreviewIcon className="size-5" stroke={1.8} />
        </div>
        <div className="flex min-w-0 flex-col gap-0.5">
          <div className="flex items-center gap-2">
            <span className="truncate text-sm font-medium text-foreground">
              {name.trim() || "New workspace"}
            </span>
            <span className="shrink-0 rounded border border-border bg-background px-1.5 py-0.5 font-mono text-[10px] text-muted-foreground">
              {previewTicker}
            </span>
          </div>
          <span className="text-xs text-muted-foreground">
            {colorStyle.label} · {selectedIconLabel}
          </span>
        </div>
      </div>

      <div className="flex flex-col gap-2">
        <span className="text-xs font-medium text-muted-foreground">Icon</span>
        <div className="grid grid-cols-7 gap-1.5" role="group" aria-label="Workspace icon">
          {WORKSPACE_ICONS.map((item) => {
            const Icon = getWorkspaceIconComponent(item.key);
            const selected = icon === item.key;
            return (
              <button
                key={item.key}
                type="button"
                aria-label={item.label}
                aria-pressed={selected}
                title={item.label}
                onClick={() => onIconChange(item.key)}
                className={cn(
                  "flex h-9 cursor-pointer items-center justify-center rounded-lg border transition-colors focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring",
                  selected
                    ? "border-foreground/50 bg-accent text-foreground"
                    : "border-border/70 bg-background/60 text-muted-foreground hover:border-foreground/25 hover:bg-muted/70 hover:text-foreground",
                )}
              >
                <Icon className="size-4" stroke={1.8} />
              </button>
            );
          })}
        </div>
      </div>

      <div className="flex flex-col gap-2">
        <span className="text-xs font-medium text-muted-foreground">Accent color</span>
        <div className="flex flex-wrap items-center gap-2.5" role="group" aria-label="Workspace accent color">
          {WORKSPACE_COLORS.map((c) => {
            const selected = color === c.key;
            return (
              <button
                key={c.key}
                type="button"
                aria-label={c.label}
                aria-pressed={selected}
                title={c.label}
                onClick={() => onColorChange(c.key)}
                className={cn(
                  "flex size-6 cursor-pointer items-center justify-center rounded-full transition-transform hover:scale-110 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring focus-visible:ring-offset-2 focus-visible:ring-offset-background",
                  c.swatchClass,
                  selected && cn("ring-2 ring-offset-2 ring-offset-background", c.ringClass),
                )}
              >
                {selected && (
                  <IconCheck
                    className={cn(
                      "size-3.5",
                      c.key === "obsidian" ? "text-background" : "text-zinc-950",
                    )}
                    stroke={2.75}
                  />
                )}
              </button>
            );
          })}
        </div>
      </div>
    </div>
  );
}

/* ── Create Workspace Dialog ────────────────────────────────────────────── */

interface CreateWorkspaceDialogProps {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  onCreate: (input: {
    name: string;
    ticker: string;
    description: string;
    icon: WorkspaceIconKey;
    color: WorkspaceColorKey;
  }) => Promise<boolean> | boolean | void;
}

export function CreateWorkspaceDialog({
  open,
  onOpenChange,
  onCreate,
}: CreateWorkspaceDialogProps) {
  const [name, setName] = useState("");
  const [ticker, setTicker] = useState("");
  const [description, setDescription] = useState("");
  const [icon, setIcon] = useState<WorkspaceIconKey>("building");
  const [color, setColor] = useState<WorkspaceColorKey>("obsidian");
  const [submitting, setSubmitting] = useState(false);

  useEffect(() => {
    if (open) {
      setName("");
      setTicker("");
      setDescription("");
      setIcon("building");
      setColor("obsidian");
      setSubmitting(false);
    }
  }, [open]);

  async function handleSubmit(e: React.FormEvent) {
    e.preventDefault();
    const cleanName = name.trim();
    if (!cleanName || submitting) return;
    const cleanTicker =
      ticker.trim().toUpperCase().slice(0, 6) ||
      cleanName
        .replace(/[^A-Za-z0-9]/g, "")
        .toUpperCase()
        .slice(0, 4) ||
      "WS";
    setSubmitting(true);
    try {
      const ok = await onCreate({
        name: cleanName,
        ticker: cleanTicker,
        description:
          description.trim() || "Custom workspace — upload any PDFs to start auditing.",
        icon,
        color,
      });
      if (ok !== false) onOpenChange(false);
    } finally {
      setSubmitting(false);
    }
  }

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="sm:max-w-[460px]">
        <DialogHeader>
          <DialogTitle>Create workspace</DialogTitle>
          <DialogDescription>
            Each workspace keeps its own uploaded PDFs, chats, citations, and overview.
          </DialogDescription>
        </DialogHeader>
        <form onSubmit={handleSubmit} className="flex flex-col gap-4">
          <WorkspaceAppearancePicker
            name={name}
            ticker={ticker}
            icon={icon}
            color={color}
            onIconChange={setIcon}
            onColorChange={setColor}
          />
          <div className="flex flex-col gap-2">
            <Label htmlFor="ws-create-name">Workspace name</Label>
            <Input
              id="ws-create-name"
              value={name}
              onChange={(e) => setName(e.target.value)}
              placeholder="e.g. Tesla Inc., Client Audit, Research Papers"
              autoFocus
              required
            />
          </div>
          <div className="flex flex-col gap-2">
            <Label htmlFor="ws-create-ticker">Short code (optional)</Label>
            <Input
              id="ws-create-ticker"
              value={ticker}
              onChange={(e) => setTicker(e.target.value)}
              placeholder="e.g. TSLA"
              maxLength={6}
              className="font-mono uppercase"
            />
          </div>
          <div className="flex flex-col gap-2">
            <Label htmlFor="ws-create-desc">Description (optional)</Label>
            <Input
              id="ws-create-desc"
              value={description}
              onChange={(e) => setDescription(e.target.value)}
              placeholder="Annual reports, contracts, or audit documents"
            />
          </div>
          <DialogFooter className="pt-2">
            <Button
              type="button"
              variant="outline"
              onClick={() => onOpenChange(false)}
            >
              Cancel
            </Button>
            <Button type="submit" disabled={!name.trim() || submitting}>
              Create workspace
            </Button>
          </DialogFooter>
        </form>
      </DialogContent>
    </Dialog>
  );
}

/* ── Rename / Customize Workspace Dialog ────────────────────────────────── */

interface RenameWorkspaceDialogProps {
  workspace: CompanyWorkspace | null;
  open: boolean;
  onOpenChange: (open: boolean) => void;
  onRename: (
    workspaceId: string,
    updates: {
      name: string;
      ticker: string;
      description: string;
      icon: WorkspaceIconKey;
      color: WorkspaceColorKey;
    },
  ) => Promise<boolean> | boolean | void;
}

export function RenameWorkspaceDialog({
  workspace,
  open,
  onOpenChange,
  onRename,
}: RenameWorkspaceDialogProps) {
  const [name, setName] = useState(workspace?.name ?? "");
  const [ticker, setTicker] = useState(workspace?.ticker ?? "");
  const [description, setDescription] = useState(workspace?.description ?? "");
  const [icon, setIcon] = useState<WorkspaceIconKey>(() =>
    resolveWorkspaceIconKey(workspace?.icon, workspace?.ticker),
  );
  const [color, setColor] = useState<WorkspaceColorKey>(() =>
    normalizeWorkspaceColorKey(workspace?.color),
  );
  const [submitting, setSubmitting] = useState(false);

  useEffect(() => {
    if (open && workspace) {
      setName(workspace.name);
      setTicker(workspace.ticker);
      setDescription(workspace.description);
      setIcon(resolveWorkspaceIconKey(workspace.icon, workspace.ticker));
      setColor(normalizeWorkspaceColorKey(workspace.color));
      setSubmitting(false);
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [open, workspace?.id]);

  async function handleSubmit(e: React.FormEvent) {
    e.preventDefault();
    if (!workspace || !name.trim() || submitting) return;
    setSubmitting(true);
    try {
      const ok = await onRename(workspace.id, {
        name: name.trim(),
        ticker: ticker.trim().toUpperCase().slice(0, 6) || workspace.ticker,
        description: description.trim(),
        icon,
        color,
      });
      if (ok !== false) onOpenChange(false);
    } finally {
      setSubmitting(false);
    }
  }

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="sm:max-w-[460px]">
        <DialogHeader>
          <DialogTitle>Customize workspace</DialogTitle>
          <DialogDescription>
            Update the display name, icon, accent color, short code, or description for this workspace.
          </DialogDescription>
        </DialogHeader>
        <form onSubmit={handleSubmit} className="flex flex-col gap-4">
          <WorkspaceAppearancePicker
            name={name}
            ticker={ticker}
            icon={icon}
            color={color}
            onIconChange={setIcon}
            onColorChange={setColor}
          />
          <div className="flex flex-col gap-2">
            <Label htmlFor="ws-rename-name">Workspace name</Label>
            <Input
              id="ws-rename-name"
              value={name}
              onChange={(e) => setName(e.target.value)}
              autoFocus
              required
            />
          </div>
          <div className="flex flex-col gap-2">
            <Label htmlFor="ws-rename-ticker">Short code</Label>
            <Input
              id="ws-rename-ticker"
              value={ticker}
              onChange={(e) => setTicker(e.target.value)}
              maxLength={6}
              className="font-mono uppercase"
            />
          </div>
          <div className="flex flex-col gap-2">
            <Label htmlFor="ws-rename-desc">Description</Label>
            <Input
              id="ws-rename-desc"
              value={description}
              onChange={(e) => setDescription(e.target.value)}
            />
          </div>
          <DialogFooter className="pt-2">
            <Button
              type="button"
              variant="outline"
              onClick={() => onOpenChange(false)}
            >
              Cancel
            </Button>
            <Button type="submit" disabled={!name.trim() || submitting}>
              Save changes
            </Button>
          </DialogFooter>
        </form>
      </DialogContent>
    </Dialog>
  );
}

/* ── Delete Workspace AlertDialog ───────────────────────────────────────── */

interface DeleteWorkspaceDialogProps {
  workspace: CompanyWorkspace | null;
  backendOnline?: boolean;
  open: boolean;
  onOpenChange: (open: boolean) => void;
  onConfirmDelete: (workspaceId: string) => void;
}

export function DeleteWorkspaceDialog({
  workspace,
  backendOnline,
  open,
  onOpenChange,
  onConfirmDelete,
}: DeleteWorkspaceDialogProps) {
  return (
    <AlertDialog open={open} onOpenChange={onOpenChange}>
      <AlertDialogContent>
        <AlertDialogHeader>
          <AlertDialogTitle>Delete {workspace?.name ?? "workspace"}?</AlertDialogTitle>
          <AlertDialogDescription>
            {backendOnline
              ? "This removes the workspace and its saved chat threads from your local database. Indexed PDFs remain available until deleted individually."
              : "This removes the demo workspace and its chat history from this view."}
          </AlertDialogDescription>
        </AlertDialogHeader>
        <AlertDialogFooter>
          <AlertDialogCancel>Cancel</AlertDialogCancel>
          <AlertDialogAction
            variant="destructive"
            onClick={() => {
              if (workspace) onConfirmDelete(workspace.id);
              onOpenChange(false);
            }}
            className="border-red-500/40 bg-red-600 text-white hover:bg-red-500 dark:bg-red-600 dark:text-white dark:hover:bg-red-500"
          >
            Delete workspace
          </AlertDialogAction>
        </AlertDialogFooter>
      </AlertDialogContent>
    </AlertDialog>
  );
}

/* ── Delete Document AlertDialog ────────────────────────────────────────── */

export interface DeleteDocumentDialogProps {
  documentTitle: string | null;
  backendOnline: boolean;
  open: boolean;
  onOpenChange: (open: boolean) => void;
  onConfirmDelete: () => void;
}

export function DeleteDocumentDialog({
  documentTitle,
  backendOnline,
  open,
  onOpenChange,
  onConfirmDelete,
}: DeleteDocumentDialogProps) {
  return (
    <AlertDialog open={open} onOpenChange={onOpenChange}>
      <AlertDialogContent>
        <AlertDialogHeader>
          <AlertDialogTitle>
            Delete {documentTitle ? `"${documentTitle}"` : "document"}?
          </AlertDialogTitle>
          <AlertDialogDescription>
            {backendOnline
              ? "This permanently deletes the PDF from your local disk and removes its indexed text, tables, and citations from SQLite. This action cannot be undone."
              : "This removes the document from the offline demo view."}
          </AlertDialogDescription>
        </AlertDialogHeader>
        <AlertDialogFooter>
          <AlertDialogCancel>Cancel</AlertDialogCancel>
          <AlertDialogAction
            variant="destructive"
            onClick={() => {
              onConfirmDelete();
              onOpenChange(false);
            }}
            className="border-red-500/40 bg-red-600 text-white hover:bg-red-500 dark:bg-red-600 dark:text-white dark:hover:bg-red-500"
          >
            Delete document
          </AlertDialogAction>
        </AlertDialogFooter>
      </AlertDialogContent>
    </AlertDialog>
  );
}

/* ── Delete Thread AlertDialog ──────────────────────────────────────────── */

export interface DeleteThreadDialogProps {
  threadTitle: string | null;
  messageCount?: number;
  open: boolean;
  onOpenChange: (open: boolean) => void;
  onConfirmDelete: () => void;
}

export function DeleteThreadDialog({
  threadTitle,
  messageCount,
  open,
  onOpenChange,
  onConfirmDelete,
}: DeleteThreadDialogProps) {
  const hasCount = typeof messageCount === "number" && messageCount >= 0;
  return (
    <AlertDialog open={open} onOpenChange={onOpenChange}>
      <AlertDialogContent>
        <AlertDialogHeader>
          <AlertDialogTitle>
            Delete {threadTitle ? `"${threadTitle}"` : "chat thread"}?
          </AlertDialogTitle>
          <AlertDialogDescription>
            {hasCount
              ? `This permanently deletes this chat thread and its ${messageCount} ${messageCount === 1 ? "message" : "messages"} from your workspace history. Indexed PDFs are not affected.`
              : "This permanently deletes this chat thread from your workspace history. Indexed PDFs are not affected."}
          </AlertDialogDescription>
        </AlertDialogHeader>
        <AlertDialogFooter>
          <AlertDialogCancel>Cancel</AlertDialogCancel>
          <AlertDialogAction
            variant="destructive"
            onClick={() => {
              onConfirmDelete();
              onOpenChange(false);
            }}
            className="border-red-500/40 bg-red-600 text-white hover:bg-red-500 dark:bg-red-600 dark:text-white dark:hover:bg-red-500"
          >
            Delete thread
          </AlertDialogAction>
        </AlertDialogFooter>
      </AlertDialogContent>
    </AlertDialog>
  );
}

/* ── Simplified Upload PDF Dialog ───────────────────────────────────────── */

interface UploadPdfDialogProps {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  workspaces: CompanyWorkspace[];
  activeWorkspaceId: string;
  backendOnline: boolean;
  apiBaseUrl?: string;
  initialFile?: File | null;
  onIngestDocument: (input: {
    file: File;
    company: string;
    fiscalYear?: number;
    docType: DocType;
    workspaceId: string;
    displayName?: string;
  }) => Promise<{ ok: boolean; error?: string }>;
}

export function UploadPdfDialog({
  open,
  onOpenChange,
  workspaces,
  activeWorkspaceId,
  backendOnline,
  apiBaseUrl = "http://localhost:8000",
  initialFile = null,
  onIngestDocument,
}: UploadPdfDialogProps) {
  const fileInputRef = useRef<HTMLInputElement | null>(null);
  const wasOpenRef = useRef(false);
  const defaultWorkspaceId =
    (workspaces.find((w) => w.id === activeWorkspaceId) ?? workspaces[0])?.id ?? "";
  const displayHost = apiBaseUrl.replace(/^https?:\/\//i, "").replace(/\/api\/v\d+\/?$/i, "");

  const [selectedFile, setSelectedFile] = useState<File | null>(null);
  const [targetWorkspaceId, setTargetWorkspaceId] = useState(defaultWorkspaceId);
  const [displayName, setDisplayName] = useState("");
  const [advancedOpen, setAdvancedOpen] = useState(false);
  const [fiscalYear, setFiscalYear] = useState("");
  const [docType, setDocType] = useState<DocType>("other");
  const [submitting, setSubmitting] = useState(false);
  const [elapsedSeconds, setElapsedSeconds] = useState(0);
  const [isDragging, setIsDragging] = useState(false);
  const [error, setError] = useState<string | null>(null);

  // Reset form ONLY on open transition (never wipe user's selected file on background workspace list updates)
  useEffect(() => {
    if (open && !wasOpenRef.current) {
      setTargetWorkspaceId(defaultWorkspaceId);
      setSelectedFile(initialFile ?? null);
      if (initialFile) {
        const inferred = inferPdfUploadMetadata(initialFile.name);
        setDisplayName(defaultDisplayNameForPdf(initialFile.name));
        setFiscalYear(inferred.fiscalYear);
        setDocType(inferred.docType);
      } else {
        setDisplayName("");
        setFiscalYear("");
        setDocType("other");
      }
      setAdvancedOpen(false);
      setError(null);
      setSubmitting(false);
      setElapsedSeconds(0);
      setIsDragging(false);
      if (fileInputRef.current) {
        fileInputRef.current.value = "";
      }
    }
    wasOpenRef.current = open;
  }, [open, defaultWorkspaceId, initialFile]);

  // Elapsed seconds counter during slow 100+ page uploads
  useEffect(() => {
    if (!submitting) {
      setElapsedSeconds(0);
      return;
    }
    const timer = window.setInterval(() => {
      setElapsedSeconds((prev) => prev + 1);
    }, 1000);
    return () => window.clearInterval(timer);
  }, [submitting]);

  function applySelectedFile(file: File) {
    if (!isPdfFile(file)) {
      setError("Only PDF (.pdf) files are supported.");
      return;
    }
    const shouldReplaceName =
      !selectedFile ||
      !displayName ||
      displayName === selectedFile.name ||
      displayName === defaultDisplayNameForPdf(selectedFile.name);
    const inferred = inferPdfUploadMetadata(file.name);
    setSelectedFile(file);
    if (shouldReplaceName) {
      setDisplayName(defaultDisplayNameForPdf(file.name));
    }
    setDocType(inferred.docType);
    setFiscalYear(inferred.fiscalYear);
    setError(null);
  }

  async function handleSubmit(e: React.FormEvent) {
    e.preventDefault();
    if (!selectedFile) {
      setError("Choose a PDF file first.");
      return;
    }
    const targetWs =
      workspaces.find((w) => w.id === targetWorkspaceId) ?? workspaces[0];
    if (backendOnline && !targetWs) {
      setError("Create a workspace before uploading a PDF.");
      return;
    }

    let parsedYear: number | undefined;
    if (fiscalYear.trim()) {
      const n = Number.parseInt(fiscalYear.trim(), 10);
      if (!Number.isFinite(n) || n < 1990 || n > 2100) {
        setError("Enter a valid 4-digit year, or leave it blank to auto-detect.");
        return;
      }
      parsedYear = n;
    }

    setSubmitting(true);
    setError(null);

    const trimmedDisplayName = displayName.trim();
    const wsName = targetWs?.name ?? "Workspace";
    const company =
      wsName === "Default Workspace" && trimmedDisplayName
        ? trimmedDisplayName
        : wsName;

    try {
      const res = await onIngestDocument({
        file: selectedFile,
        company,
        fiscalYear: parsedYear,
        docType,
        workspaceId: targetWorkspaceId,
        displayName: trimmedDisplayName || undefined,
      });

      if (!res.ok) {
        setError(
          res.error ||
            `Local backend is offline. Start FastAPI on ${displayHost} to upload PDFs.`,
        );
        return;
      }
      onOpenChange(false);
    } catch (err) {
      setError(
        err instanceof Error
          ? err.message
          : `Upload failed. Verify FastAPI is running on ${displayHost}.`,
      );
    } finally {
      setSubmitting(false);
    }
  }

  return (
    <Dialog
      open={open}
      onOpenChange={(nextOpen) => {
        if (!nextOpen && submitting) return;
        onOpenChange(nextOpen);
      }}
    >
      <DialogContent
        className="sm:max-w-[460px]"
        onEscapeKeyDown={(e) => {
          if (submitting) e.preventDefault();
        }}
        onInteractOutside={(e) => {
          if (submitting) e.preventDefault();
        }}
      >
        <DialogHeader>
          <DialogTitle>Upload PDF</DialogTitle>
          <DialogDescription>
            Add any PDF to your workspace. Text, tables, and charts are indexed automatically on your device.
          </DialogDescription>
        </DialogHeader>

        <form onSubmit={handleSubmit} className="flex flex-col gap-4">
          {!backendOnline && (
            <div className="flex items-start gap-2.5 rounded-lg border border-amber-500/25 bg-amber-500/10 px-3.5 py-2.5 text-xs text-amber-800 dark:text-amber-200">
              <IconAlertTriangle className="mt-0.5 size-4 shrink-0 text-amber-600 dark:text-amber-400" stroke={1.8} />
              <span>
                Local backend (<code className="font-mono">{displayHost}</code>) is offline. Uploads are blocked until the backend is running.
              </span>
            </div>
          )}

          {/* Clean File Dropzone */}
          <div
            role="button"
            tabIndex={0}
            aria-label="Choose or drop a PDF file"
            onClick={() => fileInputRef.current?.click()}
            onKeyDown={(e) => {
              if (e.key === "Enter" || e.key === " ") {
                e.preventDefault();
                fileInputRef.current?.click();
              }
            }}
            onDragOver={(e) => {
              e.preventDefault();
              e.stopPropagation();
              if (!isDragging) setIsDragging(true);
            }}
            onDragLeave={(e) => {
              e.preventDefault();
              e.stopPropagation();
              if (!e.currentTarget.contains(e.relatedTarget as Node | null)) {
                setIsDragging(false);
              }
            }}
            onDrop={(e) => {
              e.preventDefault();
              e.stopPropagation();
              setIsDragging(false);
              const dropped = e.dataTransfer.files?.[0];
              if (dropped) {
                applySelectedFile(dropped);
              }
            }}
            className={cn(
              "flex cursor-pointer flex-col items-center justify-center gap-2.5 rounded-xl border border-dashed px-4 py-7 text-center transition-colors",
              isDragging
                ? "border-foreground/70 bg-accent/60 ring-1 ring-foreground/20"
                : "border-border bg-muted/40 hover:border-foreground/25 hover:bg-muted/70",
            )}
          >
            <div className="flex size-10 items-center justify-center rounded-xl border border-border bg-background">
              {selectedFile || isDragging ? (
                <IconFileUpload className="size-5 text-foreground" stroke={1.75} />
              ) : (
                <IconUpload className="size-5 text-muted-foreground" stroke={1.75} />
              )}
            </div>
            <div className="flex flex-col gap-0.5">
              <span className="text-sm font-medium text-foreground">
                {isDragging
                  ? "Drop PDF file here"
                  : selectedFile
                    ? selectedFile.name
                    : "Choose a PDF file"}
              </span>
              <span className="text-xs text-muted-foreground">
                {selectedFile
                  ? `${formatFileSize(selectedFile.size)} · Click or drop to replace`
                  : "Drag and drop, or click to browse PDF documents"}
              </span>
            </div>
            <input
              ref={fileInputRef}
              type="file"
              accept="application/pdf,.pdf"
              aria-label="Choose PDF file"
              className="sr-only"
              onChange={(e) => {
                const file = e.target.files?.[0] ?? null;
                if (file) {
                  applySelectedFile(file);
                } else {
                  setSelectedFile(null);
                  setError(null);
                }
              }}
            />
          </div>

          <div className="flex flex-col gap-2">
            <Label htmlFor="upload-ws">Workspace</Label>
            <Select
              value={targetWorkspaceId}
              onValueChange={setTargetWorkspaceId}
            >
              <SelectTrigger id="upload-ws" className="w-full">
                <SelectValue placeholder="Select workspace" />
              </SelectTrigger>
              <SelectContent>
                <SelectGroup>
                  {workspaces.map((ws) => (
                    <SelectItem key={ws.id} value={ws.id}>
                      {ws.name}
                    </SelectItem>
                  ))}
                </SelectGroup>
              </SelectContent>
            </Select>
          </div>

          <div className="flex flex-col gap-2">
            <Label htmlFor="upload-display-name">Display name (optional)</Label>
            <Input
              id="upload-display-name"
              value={displayName}
              onChange={(e) => setDisplayName(e.target.value)}
              placeholder="Defaults to the PDF filename"
            />
          </div>

          {/* Optional Financial Tags (collapsed by default — never required!) */}
          <Collapsible open={advancedOpen} onOpenChange={setAdvancedOpen}>
            <CollapsibleTrigger asChild>
              <button
                type="button"
                className="flex w-full cursor-pointer items-center justify-between rounded-lg px-1 py-1 text-xs font-medium text-muted-foreground transition-colors hover:text-foreground"
              >
                <span>Optional tags (Year &amp; Report Type — auto-detected)</span>
                <IconChevronDown
                  className={`size-4 transition-transform ${
                    advancedOpen ? "rotate-180" : ""
                  }`}
                  stroke={1.75}
                />
              </button>
            </CollapsibleTrigger>
            <CollapsibleContent className="pt-3">
              <div className="grid grid-cols-2 gap-3 rounded-xl border border-border/80 bg-background/60 p-3.5">
                <div className="flex flex-col gap-1.5">
                  <Label htmlFor="upload-doctype" className="text-xs">
                    Category
                  </Label>
                  <Select
                    value={docType}
                    onValueChange={(v) => setDocType(v as DocType)}
                  >
                    <SelectTrigger id="upload-doctype" className="w-full text-xs">
                      <SelectValue />
                    </SelectTrigger>
                    <SelectContent>
                      <SelectGroup>
                        <SelectItem value="other">General PDF (Auto)</SelectItem>
                        <SelectItem value="10-K">Annual Report (10-K)</SelectItem>
                        <SelectItem value="10-Q">Quarterly (10-Q)</SelectItem>
                        <SelectItem value="audit_report">Audit Report</SelectItem>
                      </SelectGroup>
                    </SelectContent>
                  </Select>
                </div>
                <div className="flex flex-col gap-1.5">
                  <Label htmlFor="upload-fy" className="text-xs">
                    Reporting year
                  </Label>
                  <Input
                    id="upload-fy"
                    type="number"
                    min={1990}
                    max={2100}
                    value={fiscalYear}
                    onChange={(e) => setFiscalYear(e.target.value)}
                    placeholder="Auto"
                    className="font-mono text-xs tabular-nums"
                  />
                </div>
              </div>
            </CollapsibleContent>
          </Collapsible>

          {error && (
            <div
              role="alert"
              className="rounded-lg border border-destructive/40 bg-destructive/10 px-3.5 py-2.5 text-xs text-red-700 dark:text-red-300"
            >
              {error}
            </div>
          )}

          <DialogFooter className="pt-1">
            <Button
              type="button"
              variant="outline"
              disabled={submitting}
              onClick={() => onOpenChange(false)}
            >
              Cancel
            </Button>
            <Button type="submit" disabled={submitting}>
              {submitting ? (
                <>
                  <IconLoader2 className="size-4 animate-spin" />
                  <span className="tabular-nums">
                    Uploading… {elapsedSeconds}s
                  </span>
                </>
              ) : (
                "Upload PDF"
              )}
            </Button>
          </DialogFooter>
        </form>
      </DialogContent>
    </Dialog>
  );
}
