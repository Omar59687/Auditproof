"use client";

import React, { useEffect, useMemo, useState } from "react";
import {
  IconCircleCheckFilled,
  IconDotsVertical,
  IconFileText,
  IconLayoutGrid,
  IconList,
  IconPlus,
  IconSearch,
  IconSparkles,
  IconTrash,
  IconUpload,
} from "@tabler/icons-react";
import type { Citation, DocType, DocumentRecord } from "@/lib/api-types";
import type {
  CompanyWorkspace,
  DocumentDisplayOverride,
  WorkspaceTocNode,
} from "@/lib/workspace-types";
import { PdfCoverPreview } from "./pdf-cover-preview";
import { PdfReaderView } from "./pdf-reader-view";
import { Button } from "@/components/ui/button";
import { Badge } from "@/components/ui/badge";
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuGroup,
  DropdownMenuItem,
  DropdownMenuSeparator,
  DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu";
import { Input } from "@/components/ui/input";
import {
  Select,
  SelectContent,
  SelectGroup,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select";
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "@/components/ui/table";
import { cn } from "@/lib/utils";
import { Tabs, TabsList, TabsTrigger } from "@/components/ui/tabs";
import { toast } from "sonner";

type DocumentSortOption = "newest" | "name" | "year" | "pages";

export interface DocumentsViewProps {
  workspace: CompanyWorkspace | null;
  allWorkspaces: CompanyWorkspace[];
  documents: DocumentRecord[];
  docOverrides: Record<string, DocumentDisplayOverride>;
  tocNodes: WorkspaceTocNode[];
  initialInspectDocId?: string | null;
  initialPage?: number;
  backendOnline?: boolean;
  apiBaseUrl?: string;
  onOpenUpload: () => void;
  onUpdateDocumentOverride: (docId: string, patch: DocumentDisplayOverride) => void;
  onDeleteDocument: (docId: string) => void;
  onInspectCitation: (citation: Citation, runId?: string) => void;
  onAuditDocument: (doc: DocumentRecord) => void;
  onAskAboutDocument?: (doc: DocumentRecord) => void;
  onViewPdf?: (doc: DocumentRecord) => void;
  onDropPdfFile?: (file: File) => void;
  onCloseInspector?: () => void;
}

function formatCategoryLabel(docType: DocType): string {
  switch (docType) {
    case "10-K":
      return "Annual (10-K)";
    case "10-Q":
      return "Quarterly (10-Q)";
    case "audit_report":
      return "Audit Report";
    case "other":
      return "PDF Document";
  }
}

export function DocumentsView({
  workspace,
  allWorkspaces,
  documents,
  docOverrides,
  tocNodes,
  initialInspectDocId = null,
  initialPage,
  backendOnline = false,
  apiBaseUrl,
  onOpenUpload,
  onUpdateDocumentOverride,
  onDeleteDocument,
  onInspectCitation,
  onAuditDocument,
  onAskAboutDocument,
  onViewPdf: _onViewPdf,
  onDropPdfFile,
  onCloseInspector,
}: DocumentsViewProps) {
  const [viewMode, setViewMode] = useState<"grid" | "table">("grid");
  const [typeFilter, setTypeFilter] = useState<"all" | DocType>("all");
  const [sortBy, setSortBy] = useState<DocumentSortOption>("newest");
  const [search, setSearch] = useState("");
  const [isDragOver, setIsDragOver] = useState(false);
  const [inspectDocId, setInspectDocId] = useState<string | null>(
    initialInspectDocId,
  );

  useEffect(() => {
    setInspectDocId(initialInspectDocId);
  }, [initialInspectDocId]);

  const inspectedDoc = useMemo(
    () => documents.find((d) => d.doc_id === inspectDocId) ?? null,
    [documents, inspectDocId],
  );

  useEffect(() => {
    if (inspectDocId && !inspectedDoc) setInspectDocId(null);
  }, [inspectDocId, inspectedDoc]);

  const filtered = useMemo(() => {
    const q = search.trim().toLowerCase();
    const matches = documents.filter((doc) => {
      const ov = docOverrides[doc.doc_id];
      const effectiveType = ov?.docType ?? doc.doc_type;
      const effectiveName = ov?.displayName || doc.display_name || doc.filename;
      if (typeFilter !== "all" && effectiveType !== typeFilter) return false;
      if (!q) return true;
      return (
        effectiveName.toLowerCase().includes(q) ||
        doc.filename.toLowerCase().includes(q) ||
        doc.company.toLowerCase().includes(q) ||
        String(ov?.fiscalYear ?? doc.fiscal_year).includes(q)
      );
    });
    return [...matches].sort((a, b) => {
      if (sortBy === "newest") {
        const timeA = a.ingested_at ? Date.parse(a.ingested_at) : 0;
        const timeB = b.ingested_at ? Date.parse(b.ingested_at) : 0;
        return (
          (Number.isFinite(timeB) ? timeB : 0) -
          (Number.isFinite(timeA) ? timeA : 0)
        );
      }
      if (sortBy === "name") {
        const nameA =
          docOverrides[a.doc_id]?.displayName || a.display_name || a.filename;
        const nameB =
          docOverrides[b.doc_id]?.displayName || b.display_name || b.filename;
        return nameA.localeCompare(nameB, undefined, { sensitivity: "base" });
      }
      if (sortBy === "year") {
        const yearA = docOverrides[a.doc_id]?.fiscalYear ?? a.fiscal_year;
        const yearB = docOverrides[b.doc_id]?.fiscalYear ?? b.fiscal_year;
        return (yearB > 0 ? yearB : -1) - (yearA > 0 ? yearA : -1);
      }
      return b.page_count - a.page_count;
    });
  }, [documents, docOverrides, typeFilter, search, sortBy]);

  const emptyFilteredMessage =
    documents.length === 0
      ? "No PDFs uploaded in this workspace yet. Click Upload PDF to add your first document."
      : search.trim()
        ? `No documents match "${search.trim()}".`
        : "No documents in this category.";

  const docToc = useMemo(() => {
    if (!inspectedDoc) return [];
    return tocNodes.filter((n) => n.docId === inspectedDoc.doc_id);
  }, [inspectedDoc, tocNodes]);

  if (inspectedDoc) {
    return (
      <PdfReaderView
        doc={inspectedDoc}
        override={docOverrides[inspectedDoc.doc_id]}
        workspace={workspace}
        allWorkspaces={allWorkspaces}
        tocNodes={docToc}
        initialPage={initialPage}
        backendOnline={backendOnline}
        apiBaseUrl={apiBaseUrl}
        onBack={() => {
          setInspectDocId(null);
          onCloseInspector?.();
        }}
        onUpdateDocumentOverride={onUpdateDocumentOverride}
        onDeleteDocument={(docId) => {
          onDeleteDocument(docId);
        }}
        onInspectCitation={onInspectCitation}
        onAuditDocument={onAuditDocument}
        onAskAboutDocument={onAskAboutDocument}
      />
    );
  }

  return (
    <div className="flex min-h-0 flex-1 flex-col overflow-y-auto px-6 py-6 lg:px-8 lg:py-8">
      <div className="mx-auto flex w-full max-w-[1200px] flex-col gap-6">
        {/* Clean Human-Friendly Dropzone Strip */}
        <div
          onClick={onOpenUpload}
          role="button"
          tabIndex={0}
          onKeyDown={(e) => {
            if (e.key === "Enter" || e.key === " ") {
              e.preventDefault();
              onOpenUpload();
            }
          }}
          onDragOver={(e) => {
            e.preventDefault();
            e.stopPropagation();
            if (e.dataTransfer.types.includes("Files")) {
              e.dataTransfer.dropEffect = "copy";
              setIsDragOver(true);
            }
          }}
          onDragLeave={(e) => {
            e.preventDefault();
            e.stopPropagation();
            if (!e.currentTarget.contains(e.relatedTarget as Node | null)) {
              setIsDragOver(false);
            }
          }}
          onDrop={(e) => {
            e.preventDefault();
            e.stopPropagation();
            setIsDragOver(false);
            const files = Array.from(e.dataTransfer.files ?? []);
            const pdfFile = files.find(
              (file) =>
                file.type === "application/pdf" ||
                file.name.toLowerCase().endsWith(".pdf"),
            );
            if (pdfFile) {
              onDropPdfFile?.(pdfFile);
            } else if (files.length > 0) {
              toast.error("Only PDF (.pdf) files are supported.");
            }
          }}
          className={cn(
            "flex cursor-pointer flex-wrap items-center justify-between gap-4 rounded-xl border border-dashed px-6 py-5 transition-colors",
            isDragOver
              ? "border-emerald-400/70 bg-emerald-500/10 ring-1 ring-emerald-400/30"
              : "border-border bg-card/50 hover:border-foreground/25 hover:bg-card",
          )}
        >
          <div className="flex items-center gap-4">
            <div className="flex size-10 items-center justify-center rounded-xl border border-border bg-background">
              <IconUpload className="size-5 text-foreground" stroke={1.75} />
            </div>
            <div className="flex flex-col gap-1">
              <span className="text-sm font-medium text-foreground">
                {isDragOver
                  ? `Drop PDF to upload into ${workspace ? workspace.name : "this workspace"}`
                  : `Upload PDFs into ${workspace ? workspace.name : "any workspace"}`}
              </span>
              <span className="text-xs text-muted-foreground">
                Drag and drop a PDF here, or click Upload PDF — indexed privately on your device.
              </span>
            </div>
          </div>
          <Button
            onClick={(e) => {
              e.stopPropagation();
              onOpenUpload();
            }}
          >
            <IconPlus className="size-4" stroke={2} />
            Upload PDF
          </Button>
        </div>

        {/* Filter Bar + Grid/Table View Switcher */}
        <div className="flex flex-wrap items-center justify-between gap-4">
          <Tabs
            value={typeFilter}
            onValueChange={(v) => setTypeFilter(v as "all" | DocType)}
          >
            <TabsList className="h-10 bg-muted p-1">
              <TabsTrigger value="all" className="px-3.5 text-sm">
                All ({documents.length})
              </TabsTrigger>
              <TabsTrigger value="10-K" className="px-3.5 text-sm">
                Annual
              </TabsTrigger>
              <TabsTrigger value="10-Q" className="px-3.5 text-sm">
                Quarterly
              </TabsTrigger>
              <TabsTrigger value="audit_report" className="px-3.5 text-sm">
                Audit Reports
              </TabsTrigger>
              <TabsTrigger value="other" className="px-3.5 text-sm">
                General PDFs
              </TabsTrigger>
            </TabsList>
          </Tabs>

          <div className="flex flex-wrap items-center gap-2.5">
            <div className="relative w-64">
              <IconSearch
                className="pointer-events-none absolute top-1/2 left-3 size-4 -translate-y-1/2 text-muted-foreground"
                stroke={1.75}
              />
              <Input
                value={search}
                onChange={(e) => setSearch(e.target.value)}
                placeholder="Find documents..."
                aria-label="Find filings"
                className="h-9 bg-background pl-9 text-sm"
              />
            </div>

            <Select
              value={sortBy}
              onValueChange={(v) => setSortBy(v as DocumentSortOption)}
            >
              <SelectTrigger
                aria-label="Sort documents"
                className="h-9 w-[160px] bg-background text-sm"
              >
                <SelectValue />
              </SelectTrigger>
              <SelectContent>
                <SelectGroup>
                  <SelectItem value="newest">Newest first</SelectItem>
                  <SelectItem value="name">Name A–Z</SelectItem>
                  <SelectItem value="year">Year newest first</SelectItem>
                  <SelectItem value="pages">Most pages</SelectItem>
                </SelectGroup>
              </SelectContent>
            </Select>

            <div
              role="group"
              aria-label="Document layout"
              className="flex h-9 items-center gap-0.5 rounded-lg border border-border bg-card p-0.5"
            >
              <button
                type="button"
                aria-label="Grid view"
                aria-pressed={viewMode === "grid"}
                onClick={() => setViewMode("grid")}
                className={
                  viewMode === "grid"
                    ? "flex h-7 cursor-pointer items-center gap-1.5 rounded-md bg-muted px-2.5 text-xs font-medium text-foreground transition-colors"
                    : "flex h-7 cursor-pointer items-center gap-1.5 rounded-md px-2.5 text-xs font-medium text-muted-foreground transition-colors hover:text-foreground"
                }
              >
                <IconLayoutGrid className="size-3.5" stroke={1.8} />
                <span>Grid</span>
              </button>
              <button
                type="button"
                aria-label="Table view"
                aria-pressed={viewMode === "table"}
                onClick={() => setViewMode("table")}
                className={
                  viewMode === "table"
                    ? "flex h-7 cursor-pointer items-center gap-1.5 rounded-md bg-muted px-2.5 text-xs font-medium text-foreground transition-colors"
                    : "flex h-7 cursor-pointer items-center gap-1.5 rounded-md px-2.5 text-xs font-medium text-muted-foreground transition-colors hover:text-foreground"
                }
              >
                <IconList className="size-3.5" stroke={1.8} />
                <span>Table</span>
              </button>
            </div>
          </div>
        </div>

        {/* Option 2: Tall Portrait Seamless Dark-Fade PDF Card Grid (Default) */}
        {viewMode === "grid" ? (
          filtered.length === 0 ? (
            <div className="flex flex-col items-center justify-center rounded-xl border border-border bg-card/40 px-6 py-16 text-center text-sm text-muted-foreground">
              {emptyFilteredMessage}
            </div>
          ) : (
            <div className="grid grid-cols-1 gap-5 sm:grid-cols-2 lg:grid-cols-3 xl:grid-cols-4">
              {filtered.map((doc) => {
                const ov = docOverrides[doc.doc_id];
                const displayName =
                  ov?.displayName || doc.display_name || doc.filename;
                const year = ov?.fiscalYear ?? doc.fiscal_year;
                const docType = ov?.docType ?? doc.doc_type;

                return (
                  <article
                    key={doc.doc_id}
                    className="group relative flex flex-col overflow-hidden rounded-xl border border-border bg-card text-left transition-colors hover:border-foreground/25"
                  >
                    {/* Floating Top-Right Three-Dots Actions Menu (Sibling — no nested buttons) */}
                    <div className="absolute top-2.5 right-2.5 z-10">
                      <DropdownMenu>
                        <DropdownMenuTrigger asChild>
                          <Button
                            variant="ghost"
                            size="icon-sm"
                            aria-label={`Filing actions for ${displayName}`}
                            className="size-7 rounded-lg border border-white/15 bg-zinc-950/80 text-white backdrop-blur-md hover:bg-zinc-950 hover:text-white"
                          >
                            <IconDotsVertical className="size-4" stroke={1.85} />
                          </Button>
                        </DropdownMenuTrigger>
                        <DropdownMenuContent align="end" className="w-52">
                          <DropdownMenuGroup>
                            <DropdownMenuItem
                              onClick={() => setInspectDocId(doc.doc_id)}
                            >
                              <IconFileText className="size-4" stroke={1.75} />
                              Open PDF reader
                            </DropdownMenuItem>
                            <DropdownMenuItem
                              onClick={() =>
                                onAskAboutDocument
                                  ? onAskAboutDocument(doc)
                                  : onAuditDocument(doc)
                              }
                            >
                              <IconSparkles className="size-4" stroke={1.75} />
                              Open in Audit Chat
                            </DropdownMenuItem>
                          </DropdownMenuGroup>
                          <DropdownMenuSeparator />
                          <DropdownMenuGroup>
                            <DropdownMenuItem
                              variant="destructive"
                              onClick={() => {
                                if (inspectDocId === doc.doc_id) {
                                  setInspectDocId(null);
                                }
                                onDeleteDocument(doc.doc_id);
                              }}
                            >
                              <IconTrash className="size-4" stroke={1.75} />
                              Delete document
                            </DropdownMenuItem>
                          </DropdownMenuGroup>
                        </DropdownMenuContent>
                      </DropdownMenu>
                    </div>

                    <button
                      type="button"
                      onClick={() => setInspectDocId(doc.doc_id)}
                      className="flex w-full flex-1 cursor-pointer flex-col text-left focus-visible:ring-2 focus-visible:ring-ring focus-visible:outline-none"
                    >
                      {/* Tall Portrait First-Page PDF Preview with Seamless Dark Fade */}
                      <div className="relative aspect-[3/3.35] w-full overflow-hidden bg-muted/70">
                        <PdfCoverPreview
                          doc={doc}
                          displayName={displayName}
                          year={year}
                          docType={docType}
                          backendOnline={backendOnline}
                          apiBaseUrl={apiBaseUrl}
                        />

                        {/* Seamless Fade Gradient melting Page 1 into card body */}
                        <div
                          aria-hidden="true"
                          className="pointer-events-none absolute inset-0 bg-[linear-gradient(180deg,rgba(255,255,255,0)_0%,rgba(255,255,255,0.1)_52%,rgba(255,255,255,0.92)_94%,#ffffff_100%)] dark:bg-[linear-gradient(180deg,rgba(20,20,22,0.04)_0%,rgba(20,20,22,0.16)_52%,rgba(20,20,22,0.95)_95%,#141416_100%)]"
                        />

                        {/* Floating Top-Left Category Pill (tucked cleanly to avoid SEC cover title) */}
                        <span className="pointer-events-none absolute top-2 left-2 rounded-full border border-white/15 bg-zinc-950/80 px-2 py-0.5 text-[10px] font-medium tracking-wide text-white/95 backdrop-blur-md">
                          {formatCategoryLabel(docType)}
                        </span>
                      </div>

                      {/* Details Underneath (Everything the Table Offers) */}
                      <div className="flex w-full flex-col gap-3 px-4 pt-1 pb-4">
                        <div className="flex min-w-0 flex-col gap-0.5">
                          <span className="truncate text-sm font-semibold text-foreground">
                            {displayName}
                          </span>
                          <span className="truncate text-xs text-muted-foreground">
                            {doc.company}
                          </span>
                        </div>

                        <div className="flex items-center justify-between gap-2 text-xs text-muted-foreground">
                          <span className="tabular-nums font-mono">
                            {year > 0 ? `${year} · ` : ""}
                            {doc.page_count} pages
                          </span>
                          <span className="inline-flex items-center gap-1.5 font-medium text-foreground">
                            <IconCircleCheckFilled className="size-3.5 text-emerald-600 dark:text-emerald-400" />
                            Indexed
                          </span>
                        </div>
                      </div>
                    </button>
                  </article>
                );
              })}
            </div>
          )
        ) : (
          /* Classic Table View (Gray Header + Pure Black Rows) */
          <div className="overflow-hidden rounded-xl border border-border bg-background">
            <Table>
              <TableHeader>
                <TableRow className="hover:bg-transparent">
                  <TableHead className="pl-5">Document</TableHead>
                  <TableHead>Category</TableHead>
                  <TableHead>Year</TableHead>
                  <TableHead>Status</TableHead>
                  <TableHead className="text-right">Pages</TableHead>
                  <TableHead className="w-12 pr-4 text-right" />
                </TableRow>
              </TableHeader>
              <TableBody>
                {filtered.length === 0 ? (
                  <TableRow>
                    <TableCell
                      colSpan={6}
                      className="py-12 text-center text-sm text-muted-foreground"
                    >
                      {emptyFilteredMessage}
                    </TableCell>
                  </TableRow>
                ) : (
                  filtered.map((doc) => {
                    const ov = docOverrides[doc.doc_id];
                    const displayName =
                      ov?.displayName || doc.display_name || doc.filename;
                    const year = ov?.fiscalYear ?? doc.fiscal_year;
                    const docType = ov?.docType ?? doc.doc_type;

                    return (
                      <TableRow
                        key={doc.doc_id}
                        onClick={() => setInspectDocId(doc.doc_id)}
                        className="cursor-pointer"
                      >
                        <TableCell className="pl-5">
                          <div className="flex items-center gap-3">
                            <IconFileText
                              className="size-4 shrink-0 text-muted-foreground"
                              stroke={1.75}
                            />
                            <div className="flex min-w-0 flex-col">
                              <span className="truncate text-sm font-medium text-foreground">
                                {displayName}
                              </span>
                              <span className="truncate text-xs text-muted-foreground">
                                {doc.company}
                              </span>
                            </div>
                          </div>
                        </TableCell>
                        <TableCell>
                          <Badge
                            variant="outline"
                            className="rounded-md px-2 py-0.5 text-xs font-normal text-muted-foreground"
                          >
                            {formatCategoryLabel(docType)}
                          </Badge>
                        </TableCell>
                        <TableCell className="tabular-nums font-mono text-sm text-muted-foreground">
                          {year > 0 ? year : "—"}
                        </TableCell>
                        <TableCell>
                          <Badge
                            variant="outline"
                            className="gap-1.5 rounded-full px-2.5 py-0.5 text-xs font-normal text-foreground"
                          >
                            <IconCircleCheckFilled className="size-3.5 text-emerald-600 dark:text-emerald-400" />
                            Indexed
                          </Badge>
                        </TableCell>
                        <TableCell className="tabular-nums text-right font-mono text-sm text-muted-foreground">
                          {doc.page_count}
                        </TableCell>
                        <TableCell
                          className="pr-4 text-right"
                          onClick={(e) => e.stopPropagation()}
                        >
                          <DropdownMenu>
                            <DropdownMenuTrigger asChild>
                              <Button
                                variant="ghost"
                                size="icon-sm"
                                aria-label={`Filing actions for ${displayName}`}
                              >
                                <IconDotsVertical
                                  className="size-4 text-muted-foreground"
                                  stroke={1.75}
                                />
                              </Button>
                            </DropdownMenuTrigger>
                            <DropdownMenuContent align="end" className="w-52">
                              <DropdownMenuGroup>
                                <DropdownMenuItem
                                  onClick={() => setInspectDocId(doc.doc_id)}
                                >
                                  <IconFileText className="size-4" stroke={1.75} />
                                  Open PDF reader
                                </DropdownMenuItem>
                                <DropdownMenuItem
                                  onClick={() =>
                                    onAskAboutDocument
                                      ? onAskAboutDocument(doc)
                                      : onAuditDocument(doc)
                                  }
                                >
                                  <IconSparkles className="size-4" stroke={1.75} />
                                  Open in Audit Chat
                                </DropdownMenuItem>
                              </DropdownMenuGroup>
                              <DropdownMenuSeparator />
                              <DropdownMenuGroup>
                                <DropdownMenuItem
                                  variant="destructive"
                                  onClick={() => {
                                    if (inspectDocId === doc.doc_id) {
                                      setInspectDocId(null);
                                    }
                                    onDeleteDocument(doc.doc_id);
                                  }}
                                >
                                  <IconTrash className="size-4" stroke={1.75} />
                                  Delete document
                                </DropdownMenuItem>
                              </DropdownMenuGroup>
                            </DropdownMenuContent>
                          </DropdownMenu>
                        </TableCell>
                      </TableRow>
                    );
                  })
                )}
              </TableBody>
            </Table>
          </div>
        )}
      </div>
    </div>
  );
}
