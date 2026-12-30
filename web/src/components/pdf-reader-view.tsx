"use client";

import React, { useCallback, useEffect, useMemo, useRef, useState } from "react";
import {
  IconArrowLeft,
  IconChevronLeft,
  IconChevronRight,
  IconCircleCheckFilled,
  IconDownload,
  IconExternalLink,
  IconFileSearch,
  IconLayoutSidebarRightCollapse,
  IconLayoutSidebarRightExpand,
  IconMinus,
  IconPlus,
  IconSparkles,
  IconTrash,
} from "@tabler/icons-react";
import type { Citation, DocType, DocumentRecord } from "@/lib/api-types";
import type {
  CompanyWorkspace,
  DocumentDisplayOverride,
  WorkspaceTocNode,
} from "@/lib/workspace-types";
import { DEFAULT_API_BASE_URL, getDocumentFileUrl } from "@/lib/api-client";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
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
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";
import { cn } from "@/lib/utils";

const BASE_PAGE_WIDTH_PX = 720;
const DEFAULT_ASPECT_RATIO = 1.294; // US Letter portrait (11 / 8.5)
const MIN_ZOOM = 60;
const MAX_ZOOM = 180;
const ZOOM_STEP = 15;
const RENDER_BUFFER_PAGES = 2;
const MAX_OFFLINE_DEMO_PAGES = 12;

interface PdfDocumentLike {
  numPages: number;
  getPage: (pageNumber: number) => Promise<PdfPageLike>;
  destroy?: () => Promise<void> | void;
}

interface PdfPageLike {
  getViewport: (params: { scale: number }) => { width: number; height: number };
  render: (params: {
    canvasContext: CanvasRenderingContext2D;
    viewport: { width: number; height: number };
  }) => { promise: Promise<void>; cancel?: () => void };
}

export interface PdfReaderViewProps {
  doc: DocumentRecord;
  override?: DocumentDisplayOverride;
  workspace: CompanyWorkspace | null;
  allWorkspaces: CompanyWorkspace[];
  tocNodes: WorkspaceTocNode[];
  initialPage?: number;
  backendOnline?: boolean;
  apiBaseUrl?: string;
  onBack: () => void;
  onUpdateDocumentOverride: (docId: string, patch: DocumentDisplayOverride) => void;
  onDeleteDocument: (docId: string) => void;
  onInspectCitation: (citation: Citation, runId?: string) => void;
  onAuditDocument: (doc: DocumentRecord) => void;
  onAskAboutDocument?: (doc: DocumentRecord) => void;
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

interface PdfPageCanvasProps {
  pdfDoc: PdfDocumentLike;
  pageNumber: number;
  widthPx: number;
  defaultAspectRatio: number;
  shouldRender: boolean;
  onAspectRatio?: (pageNumber: number, ratio: number) => void;
}

function PdfPageCanvas({
  pdfDoc,
  pageNumber,
  widthPx,
  defaultAspectRatio,
  shouldRender,
  onAspectRatio,
}: PdfPageCanvasProps) {
  const canvasRef = useRef<HTMLCanvasElement | null>(null);
  const [rendered, setRendered] = useState(false);
  const [aspectRatio, setAspectRatio] = useState(defaultAspectRatio);
  const [pageError, setPageError] = useState<string | null>(null);

  useEffect(() => {
    setAspectRatio(defaultAspectRatio);
  }, [defaultAspectRatio]);

  useEffect(() => {
    if (!shouldRender) {
      setRendered(false);
      // Release off-screen canvas backing store memory
      const canvas = canvasRef.current;
      if (canvas && (canvas.width !== 0 || canvas.height !== 0)) {
        canvas.width = 0;
        canvas.height = 0;
      }
      return;
    }

    let cancelled = false;
    let renderTask: { promise: Promise<void>; cancel?: () => void } | null = null;

    async function drawPage() {
      try {
        setPageError(null);
        const page = await pdfDoc.getPage(pageNumber);
        if (cancelled) return;

        const baseViewport = page.getViewport({ scale: 1 });
        const ratio =
          baseViewport.width > 0
            ? baseViewport.height / baseViewport.width
            : DEFAULT_ASPECT_RATIO;
        setAspectRatio(ratio);
        onAspectRatio?.(pageNumber, ratio);

        const canvas = canvasRef.current;
        if (!canvas) return;
        const ctx = canvas.getContext("2d");
        if (!ctx) return;

        const dpr =
          typeof window !== "undefined"
            ? Math.min(window.devicePixelRatio || 1, 2)
            : 1;
        const scale = (widthPx / baseViewport.width) * dpr;
        const viewport = page.getViewport({ scale });

        canvas.width = Math.round(viewport.width);
        canvas.height = Math.round(viewport.height);

        renderTask = page.render({
          canvasContext: ctx,
          viewport,
        });
        await renderTask.promise;

        if (!cancelled) {
          setRendered(true);
        }
      } catch (err) {
        if (cancelled) return;
        // Ignore pdf.js cancellation errors thrown during rapid zoom/scroll
        if (
          err instanceof Error &&
          /cancel/i.test(err.name + " " + err.message)
        ) {
          return;
        }
        setPageError(
          err instanceof Error ? err.message : `Failed to render page ${pageNumber}.`,
        );
        setRendered(false);
      }
    }

    void drawPage();

    return () => {
      cancelled = true;
      try {
        renderTask?.cancel?.();
      } catch {
        // Ignore cancellation cleanup errors
      }
    };
  }, [pdfDoc, pageNumber, widthPx, shouldRender, onAspectRatio]);

  const heightPx = Math.round(widthPx * aspectRatio);

  return (
    <div
      className="relative overflow-hidden rounded-sm border border-border bg-white shadow-[0_8px_28px_rgba(0,0,0,0.12)] dark:border-white/10 dark:shadow-[0_12px_40px_rgba(0,0,0,0.45)]"
      style={{ width: `${widthPx}px`, height: `${heightPx}px` }}
    >
      <canvas
        ref={canvasRef}
        aria-label={`PDF page ${pageNumber}`}
        className={cn("block h-full w-full", rendered ? "opacity-100" : "opacity-0")}
      />

      {!rendered && !pageError && (
        <div
          aria-hidden="true"
          className="absolute inset-0 flex flex-col justify-between bg-[#fafafa] p-10 text-zinc-400"
        >
          <div className="flex flex-col gap-3">
            <div className="h-3 w-1/3 rounded bg-zinc-200" />
            <div className="h-2.5 w-full rounded bg-zinc-100" />
            <div className="h-2.5 w-5/6 rounded bg-zinc-100" />
            <div className="h-2.5 w-4/5 rounded bg-zinc-100" />
          </div>
          <div className="text-center font-mono text-[11px] text-zinc-400">
            {shouldRender ? `Rendering page ${pageNumber}...` : `Page ${pageNumber}`}
          </div>
        </div>
      )}

      {pageError && (
        <div className="absolute inset-0 flex items-center justify-center bg-zinc-50 p-6 text-center text-xs text-zinc-600">
          Could not render page {pageNumber}: {pageError}
        </div>
      )}
    </div>
  );
}

interface OfflineFacsimileSheetProps {
  doc: DocumentRecord;
  displayName: string;
  year: number;
  docType: DocType;
  pageNumber: number;
  totalPages: number;
  widthPx: number;
  sectionsOnPage: WorkspaceTocNode[];
}

function OfflineFacsimileSheet({
  doc,
  displayName,
  year,
  docType,
  pageNumber,
  totalPages,
  widthPx,
  sectionsOnPage,
}: OfflineFacsimileSheetProps) {
  const heightPx = Math.round(widthPx * DEFAULT_ASPECT_RATIO);
  const cleanTitle = displayName.replace(/\.pdf$/i, "").replace(/[_-]+/g, " ");

  return (
    <div
      data-testid={`offline-sheet-${pageNumber}`}
      className="flex flex-col justify-between overflow-hidden rounded-sm border border-border bg-white px-12 py-11 text-zinc-900 shadow-[0_8px_28px_rgba(0,0,0,0.12)] dark:border-white/10 dark:shadow-[0_12px_40px_rgba(0,0,0,0.45)]"
      style={{ width: `${widthPx}px`, minHeight: `${heightPx}px` }}
    >
      <div className="flex flex-col gap-6">
        {/* Subtle Running Header */}
        <div className="flex items-center justify-between border-b border-zinc-200 pb-3 text-[11px] text-zinc-500">
          <span className="truncate font-medium">{doc.company || cleanTitle}</span>
          <span className="shrink-0 font-mono uppercase">
            {formatCategoryLabel(docType)}
            {year > 0 ? ` · ${year}` : ""}
          </span>
        </div>

        {pageNumber === 1 ? (
          <div className="flex flex-col items-center gap-4 pt-16 pb-10 text-center">
            <span className="rounded-full border border-zinc-200 bg-zinc-50 px-3 py-1 font-mono text-[11px] font-medium tracking-wider text-zinc-600 uppercase">
              {formatCategoryLabel(docType)}
            </span>
            <div className="max-w-[26ch] text-2xl font-bold tracking-tight text-zinc-950">
              {displayName}
            </div>
            <p className="text-sm text-zinc-600">
              {doc.company}
              {year > 0 ? ` · Fiscal Year ${year}` : ""}
            </p>
            <div className="my-4 h-px w-24 bg-zinc-300" />
            <p className="max-w-[42ch] text-xs leading-relaxed text-zinc-500">
              Offline demo preview sheet. Start the local FastAPI backend to stream and
              render the original PDF pages at full fidelity.
            </p>
          </div>
        ) : (
          <div className="flex flex-col gap-5 pt-2">
            {sectionsOnPage.length > 0 ? (
              sectionsOnPage.map((node) => (
                <div key={node.id} className="flex flex-col gap-2">
                  <div className="flex items-center justify-between gap-3">
                    <span className="text-base font-semibold text-zinc-900">
                      {node.title}
                    </span>
                    <span className="rounded bg-zinc-100 px-2 py-0.5 font-mono text-[10px] font-medium text-zinc-600">
                      {node.sectionType}
                    </span>
                  </div>
                  {node.citation.quote && (
                    <p className="border-l-2 border-zinc-300 pl-3 text-xs leading-relaxed text-zinc-600">
                      {node.citation.quote}
                    </p>
                  )}
                </div>
              ))
            ) : (
              <div className="text-sm font-medium text-zinc-800">
                {cleanTitle} — Page {pageNumber}
              </div>
            )}

            {/* Quiet structural facsimile text lines */}
            <div aria-hidden="true" className="flex flex-col gap-3 pt-2">
              <div className="h-2.5 w-full rounded bg-zinc-100" />
              <div className="h-2.5 w-11/12 rounded bg-zinc-100" />
              <div className="h-2.5 w-full rounded bg-zinc-100" />
              <div className="h-2.5 w-4/5 rounded bg-zinc-100" />
              <div className="mt-4 h-px w-full bg-zinc-200" />
              <div className="grid grid-cols-4 gap-3 pt-1">
                <div className="h-2.5 rounded bg-zinc-200/80" />
                <div className="h-2.5 rounded bg-zinc-100" />
                <div className="h-2.5 rounded bg-zinc-100" />
                <div className="h-2.5 rounded bg-zinc-100" />
              </div>
              <div className="grid grid-cols-4 gap-3">
                <div className="h-2.5 rounded bg-zinc-100" />
                <div className="h-2.5 rounded bg-zinc-100" />
                <div className="h-2.5 rounded bg-zinc-100" />
                <div className="h-2.5 rounded bg-zinc-100" />
              </div>
              <div className="grid grid-cols-4 gap-3">
                <div className="h-2.5 rounded bg-zinc-100" />
                <div className="h-2.5 rounded bg-zinc-100" />
                <div className="h-2.5 rounded bg-zinc-100" />
                <div className="h-2.5 rounded bg-zinc-100" />
              </div>
              <div className="mt-4 h-2.5 w-5/6 rounded bg-zinc-100" />
              <div className="h-2.5 w-full rounded bg-zinc-100" />
              <div className="h-2.5 w-2/3 rounded bg-zinc-100" />
            </div>
          </div>
        )}
      </div>

      {/* Sheet Footer */}
      <div className="flex items-center justify-between border-t border-zinc-200 pt-3 text-[11px] text-zinc-500">
        <span className="truncate font-mono">{doc.filename}</span>
        <span className="tabular-nums shrink-0 font-mono">
          {pageNumber} / {totalPages}
        </span>
      </div>
    </div>
  );
}

export function PdfReaderView({
  doc,
  override,
  workspace,
  allWorkspaces,
  tocNodes,
  initialPage,
  backendOnline = false,
  apiBaseUrl = DEFAULT_API_BASE_URL,
  onBack,
  onUpdateDocumentOverride,
  onDeleteDocument,
  onInspectCitation,
  onAuditDocument,
  onAskAboutDocument,
}: PdfReaderViewProps) {
  const displayName = override?.displayName || doc.display_name || doc.filename;
  const effectiveYear = override?.fiscalYear ?? doc.fiscal_year;
  const effectiveType = override?.docType ?? doc.doc_type;
  const initialWorkspaceId =
    doc.workspace_id ??
    override?.workspaceId ??
    workspace?.id ??
    allWorkspaces.find((w) => w.name.toLowerCase() === doc.company.toLowerCase())?.id ??
    allWorkspaces[0]?.id ??
    "";
  const safeInitialPage =
    typeof initialPage === "number" && Number.isFinite(initialPage) && initialPage >= 1
      ? Math.floor(initialPage)
      : 1;

  const [settingsOpen, setSettingsOpen] = useState(true);
  const [inspectorTab, setInspectorTab] = useState<"toc" | "settings">(
    tocNodes.length > 0 ? "toc" : "settings",
  );
  const [zoom, setZoom] = useState(100);
  const [currentPage, setCurrentPage] = useState(safeInitialPage);
  const [pageJumpDraft, setPageJumpDraft] = useState(String(safeInitialPage));

  // Live pdf.js document state
  const [pdfDoc, setPdfDoc] = useState<PdfDocumentLike | null>(null);
  const [pdfNumPages, setPdfNumPages] = useState<number | null>(null);
  const [pdfLoadError, setPdfLoadError] = useState<string | null>(null);
  const [pdfLoading, setPdfLoading] = useState(false);
  const [defaultAspectRatio, setDefaultAspectRatio] = useState(DEFAULT_ASPECT_RATIO);
  const [visiblePageSet, setVisiblePageSet] = useState<Set<number>>(
    () =>
      new Set(
        Array.from(
          { length: RENDER_BUFFER_PAGES * 2 + 1 },
          (_, i) => safeInitialPage - RENDER_BUFFER_PAGES + i,
        ).filter((p) => p >= 1),
      ),
  );

  // Metadata settings form state
  const [editName, setEditName] = useState(displayName);
  const [editYear, setEditYear] = useState(effectiveYear > 0 ? String(effectiveYear) : "");
  const [editYearError, setEditYearError] = useState<string | null>(null);
  const [editType, setEditType] = useState<DocType>(effectiveType);
  const [editWorkspaceId, setEditWorkspaceId] = useState(initialWorkspaceId);

  const initialJumpDoneRef = useRef(false);
  const suppressTrackUntilRef = useRef(0);

  useEffect(() => {
    setPageJumpDraft(String(currentPage));
  }, [currentPage]);

  useEffect(() => {
    const yr = override?.fiscalYear ?? doc.fiscal_year;
    const startPage =
      typeof initialPage === "number" && Number.isFinite(initialPage) && initialPage >= 1
        ? Math.floor(initialPage)
        : 1;
    setEditName(override?.displayName ?? doc.display_name ?? doc.filename);
    setEditYear(yr > 0 ? String(yr) : "");
    setEditYearError(null);
    setEditType(override?.docType ?? doc.doc_type);
    setEditWorkspaceId(
      doc.workspace_id ??
        override?.workspaceId ??
        workspace?.id ??
        allWorkspaces.find((w) => w.name.toLowerCase() === doc.company.toLowerCase())?.id ??
        allWorkspaces[0]?.id ??
        "",
    );
    setInspectorTab(tocNodes.length > 0 ? "toc" : "settings");
    setCurrentPage(startPage);
    setPageJumpDraft(String(startPage));
    setVisiblePageSet(
      new Set(
        Array.from(
          { length: RENDER_BUFFER_PAGES * 2 + 1 },
          (_, i) => startPage - RENDER_BUFFER_PAGES + i,
        ).filter((p) => p >= 1),
      ),
    );
    initialJumpDoneRef.current = false;
    pageRefs.current.clear();
    ratiosRef.current.clear();
    // Reset only when switching to a different document
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [doc.doc_id]);

  const scrollContainerRef = useRef<HTMLDivElement | null>(null);
  const pageRefs = useRef<Map<number, HTMLDivElement | null>>(new Map());
  const ratiosRef = useRef<Map<number, number>>(new Map());

  const handleAspectRatio = useCallback((pageNum: number, ratio: number) => {
    if (pageNum === 1 && Math.abs(ratio - DEFAULT_ASPECT_RATIO) > 0.01) {
      setDefaultAspectRatio(ratio);
    }
    ratiosRef.current.set(pageNum, ratio);
  }, []);

  // Load PDF once in live backend mode
  useEffect(() => {
    setPdfDoc(null);
    setPdfNumPages(null);
    setPdfLoadError(null);

    if (!backendOnline) {
      setPdfLoading(false);
      return;
    }

    let cancelled = false;
    let loadingTask: { promise: Promise<PdfDocumentLike>; destroy?: () => Promise<void> | void } | null =
      null;
    let loadedDoc: PdfDocumentLike | null = null;

    setPdfLoading(true);

    async function loadPdf() {
      try {
        const pdfjs = await import("pdfjs-dist");
        pdfjs.GlobalWorkerOptions.workerSrc = new URL(
          "pdfjs-dist/build/pdf.worker.min.mjs",
          import.meta.url,
        ).toString();

        const url = getDocumentFileUrl(doc.doc_id, apiBaseUrl);
        loadingTask = pdfjs.getDocument({ url }) as unknown as {
          promise: Promise<PdfDocumentLike>;
          destroy?: () => Promise<void> | void;
        };
        loadedDoc = await loadingTask.promise;
        if (cancelled) {
          try {
            void loadedDoc.destroy?.();
          } catch {
            // ignore
          }
          return;
        }
        setPdfDoc(loadedDoc);
        setPdfNumPages(loadedDoc.numPages);
        setPdfLoading(false);
      } catch (err) {
        if (cancelled) return;
        setPdfLoadError(
          err instanceof Error ? err.message : "Could not load PDF file from backend.",
        );
        setPdfLoading(false);
      }
    }

    void loadPdf();

    return () => {
      cancelled = true;
      try {
        void loadingTask?.destroy?.();
      } catch {
        // ignore
      }
      try {
        void loadedDoc?.destroy?.();
      } catch {
        // ignore
      }
    };
  }, [doc.doc_id, backendOnline, apiBaseUrl]);

  const useLiveCanvas = backendOnline && pdfDoc !== null && !pdfLoadError;
  const isLiveLoading = backendOnline && pdfLoading && !pdfDoc && !pdfLoadError;
  const offlinePageCount = Math.min(
    Math.max(doc.page_count || 3, 1),
    MAX_OFFLINE_DEMO_PAGES,
  );
  const totalPages =
    useLiveCanvas || isLiveLoading
      ? (pdfNumPages ?? Math.max(doc.page_count || 1, 1))
      : offlinePageCount;
  const isOfflineTruncated =
    !useLiveCanvas && !isLiveLoading && (doc.page_count || 0) > offlinePageCount;

  const pageNumbers = useMemo(
    () => Array.from({ length: totalPages }, (_, i) => i + 1),
    [totalPages],
  );

  const tocByPage = useMemo(() => {
    const map = new Map<number, WorkspaceTocNode[]>();
    for (const node of tocNodes) {
      const list = map.get(node.page) ?? [];
      list.push(node);
      map.set(node.page, list);
    }
    return map;
  }, [tocNodes]);

  // IntersectionObserver for lazy canvas rendering (visible ± buffer) & scroll page tracking
  useEffect(() => {
    const root = scrollContainerRef.current;
    if (!root || typeof IntersectionObserver === "undefined") return;

    const intersectingPages = new Set<number>();
    const renderObserver = new IntersectionObserver(
      (entries) => {
        for (const entry of entries) {
          const raw = entry.target.getAttribute("data-page-number");
          const pageNum = raw ? Number.parseInt(raw, 10) : NaN;
          if (!Number.isFinite(pageNum)) continue;
          if (entry.isIntersecting) {
            intersectingPages.add(pageNum);
          } else {
            intersectingPages.delete(pageNum);
          }
        }
        if (intersectingPages.size === 0) return;
        const next = new Set<number>();
        for (const pageNum of intersectingPages) {
          const start = Math.max(1, pageNum - RENDER_BUFFER_PAGES);
          const end = Math.min(totalPages, pageNum + RENDER_BUFFER_PAGES);
          for (let p = start; p <= end; p++) {
            next.add(p);
          }
        }
        setVisiblePageSet((prev) => {
          if (prev.size === next.size && [...next].every((p) => prev.has(p))) {
            return prev;
          }
          return next;
        });
      },
      { root, rootMargin: "600px 0px", threshold: 0.01 },
    );

    const activeRatios = new Map<number, number>();
    const trackObserver = new IntersectionObserver(
      (entries) => {
        for (const entry of entries) {
          const raw = entry.target.getAttribute("data-page-number");
          const pageNum = raw ? Number.parseInt(raw, 10) : NaN;
          if (!Number.isFinite(pageNum)) continue;
          if (entry.isIntersecting) {
            activeRatios.set(pageNum, entry.intersectionRatio);
          } else {
            activeRatios.delete(pageNum);
          }
        }
        // Suppress track updates during programmatic smooth scroll jumps
        if (Date.now() < suppressTrackUntilRef.current) return;
        if (activeRatios.size === 0) return;
        let bestPage = -1;
        let bestRatio = -1;
        activeRatios.forEach((ratio, p) => {
          if (ratio > bestRatio || (ratio === bestRatio && p < bestPage)) {
            bestRatio = ratio;
            bestPage = p;
          }
        });
        if (bestPage > 0) {
          setCurrentPage(bestPage);
        }
      },
      { root, threshold: [0, 0.25, 0.5, 0.75, 1] },
    );

    pageRefs.current.forEach((el) => {
      if (el) {
        renderObserver.observe(el);
        trackObserver.observe(el);
      }
    });

    return () => {
      renderObserver.disconnect();
      trackObserver.disconnect();
    };
  }, [totalPages, doc.doc_id, useLiveCanvas]);

  const scrollToPage = useCallback(
    (targetPage: number, behavior: ScrollBehavior = "smooth") => {
      const clamped = Math.min(Math.max(1, targetPage), totalPages);
      suppressTrackUntilRef.current = Date.now() + 450;
      setCurrentPage(clamped);
      setPageJumpDraft(String(clamped));

      // Eagerly mark target page ± buffer for rendering
      setVisiblePageSet((prev) => {
        const next = new Set(prev);
        const start = Math.max(1, clamped - RENDER_BUFFER_PAGES);
        const end = Math.min(totalPages, clamped + RENDER_BUFFER_PAGES);
        for (let p = start; p <= end; p++) {
          next.add(p);
        }
        return next;
      });

      const el = pageRefs.current.get(clamped);
      if (el && typeof el.scrollIntoView === "function") {
        el.scrollIntoView({ behavior, block: "start" });
      }
    },
    [totalPages],
  );

  // Scroll cleanly to initialPage once pages are mounted
  useEffect(() => {
    if (initialJumpDoneRef.current) return;
    if (typeof initialPage !== "number" || !Number.isFinite(initialPage) || initialPage <= 1) {
      initialJumpDoneRef.current = true;
      return;
    }
    const clamped = Math.min(Math.max(1, Math.floor(initialPage)), totalPages);
    const el = pageRefs.current.get(clamped);
    if (el) {
      initialJumpDoneRef.current = true;
      scrollToPage(clamped, "auto");
    }
  }, [initialPage, totalPages, scrollToPage, useLiveCanvas]);

  // Reader keyboard shortcuts (ignored when focused inside inputs/textareas/selects)
  useEffect(() => {
    function handleKeyDown(e: KeyboardEvent) {
      const target = e.target as HTMLElement | null;
      if (
        target &&
        (target.tagName === "INPUT" ||
          target.tagName === "TEXTAREA" ||
          target.tagName === "SELECT" ||
          target.isContentEditable)
      ) {
        return;
      }
      if (e.metaKey || e.ctrlKey || e.altKey) return;
      if (e.key === "Escape") {
        e.preventDefault();
        onBack();
      } else if (e.key === "ArrowLeft") {
        if (currentPage > 1) {
          e.preventDefault();
          scrollToPage(currentPage - 1);
        }
      } else if (e.key === "ArrowRight") {
        if (currentPage < totalPages) {
          e.preventDefault();
          scrollToPage(currentPage + 1);
        }
      } else if (e.key === "+" || e.key === "=") {
        e.preventDefault();
        setZoom((z) => Math.min(MAX_ZOOM, z + ZOOM_STEP));
      } else if (e.key === "-") {
        e.preventDefault();
        setZoom((z) => Math.max(MIN_ZOOM, z - ZOOM_STEP));
      } else if (e.key === "0") {
        e.preventDefault();
        setZoom(100);
      }
    }
    window.addEventListener("keydown", handleKeyDown);
    return () => window.removeEventListener("keydown", handleKeyDown);
  }, [currentPage, totalPages, scrollToPage, onBack]);

  function commitPageJump() {
    const parsed = Number.parseInt(pageJumpDraft.trim(), 10);
    if (!Number.isFinite(parsed)) {
      setPageJumpDraft(String(currentPage));
      return;
    }
    scrollToPage(parsed);
  }

  const isMetadataDirty =
    editName.trim() !== displayName.trim() ||
    editYear.trim() !== (effectiveYear > 0 ? String(effectiveYear) : "") ||
    editType !== effectiveType ||
    editWorkspaceId !== initialWorkspaceId;

  function handleSaveMetadata(e: React.FormEvent) {
    e.preventDefault();
    const rawYear = editYear.trim();
    let validatedYear = 0;
    if (rawYear) {
      const parsed = Number.parseInt(rawYear, 10);
      if (!/^\d{4}$/.test(rawYear) || !Number.isFinite(parsed) || parsed < 1990 || parsed > 2100) {
        setEditYearError("Enter a valid year between 1990 and 2100, or leave blank.");
        return;
      }
      validatedYear = parsed;
    }
    setEditYearError(null);
    onUpdateDocumentOverride(doc.doc_id, {
      displayName: editName.trim() || doc.filename,
      fiscalYear: validatedYear,
      docType: editType,
      workspaceId: editWorkspaceId,
    });
  }

  const sheetWidthPx = Math.round(BASE_PAGE_WIDTH_PX * (zoom / 100));
  const downloadUrl = getDocumentFileUrl(doc.doc_id, apiBaseUrl);

  return (
    <div className="flex h-full min-h-0 flex-1 flex-col bg-background">
      {/* Top Reader Header Bar — single line, zero Mac symbols */}
      <header className="flex h-13 shrink-0 items-center justify-between gap-3 border-b border-border bg-background px-4">
        {/* Left: Back + Title + Category/Year badge */}
        <div className="flex min-w-0 items-center gap-2.5">
          <Button
            type="button"
            variant="ghost"
            size="sm"
            aria-label="Back to Filings"
            onClick={onBack}
            className="h-8 shrink-0 gap-1.5 px-2 text-xs text-muted-foreground hover:text-foreground"
          >
            <IconArrowLeft className="size-4" stroke={1.75} />
            <span className="hidden sm:inline">Back to Filings</span>
          </Button>
          <span className="h-4 w-px shrink-0 bg-border" aria-hidden="true" />
          <h1 className="truncate text-sm font-semibold text-foreground">
            {displayName}
          </h1>
          <Badge
            variant="outline"
            className="hidden shrink-0 rounded-md px-2 py-0.5 text-[11px] font-normal text-muted-foreground md:inline-flex"
          >
            {formatCategoryLabel(effectiveType)}
            {effectiveYear > 0 ? ` · ${effectiveYear}` : ""}
          </Badge>
        </div>

        {/* Center: Page Navigation */}
        <div
          role="group"
          aria-label="Page navigation"
          className="flex shrink-0 items-center gap-0.5 rounded-lg border border-border bg-card px-1 py-0.5"
        >
          <button
            type="button"
            aria-label="Previous page"
            disabled={currentPage <= 1}
            onClick={() => scrollToPage(currentPage - 1)}
            className="inline-flex size-7 cursor-pointer items-center justify-center rounded-md text-muted-foreground transition-colors hover:bg-muted hover:text-foreground disabled:cursor-not-allowed disabled:opacity-35"
          >
            <IconChevronLeft className="size-4" stroke={1.75} />
          </button>
          <div
            data-testid="reader-page-indicator"
            className="flex items-center gap-1.5 px-1.5 font-mono text-xs whitespace-nowrap text-foreground"
          >
            <span className="sr-only" aria-live="polite">
              Page {currentPage} / {totalPages}
            </span>
            <span className="text-muted-foreground" aria-hidden="true">
              Page
            </span>
            <input
              type="text"
              inputMode="numeric"
              aria-label="Jump to page"
              value={pageJumpDraft}
              onChange={(e) => setPageJumpDraft(e.target.value)}
              onBlur={commitPageJump}
              onKeyDown={(e) => {
                if (e.key === "Enter") {
                  e.preventDefault();
                  commitPageJump();
                  (e.target as HTMLInputElement).blur();
                } else if (e.key === "Escape") {
                  e.preventDefault();
                  setPageJumpDraft(String(currentPage));
                  (e.target as HTMLInputElement).blur();
                }
              }}
              className="tabular-nums h-6 w-11 rounded border border-border bg-background px-1 text-center font-mono text-xs text-foreground focus:border-foreground/50 focus:outline-none"
            />
            <span className="tabular-nums text-muted-foreground" aria-hidden="true">
              / {totalPages}
            </span>
          </div>
          <button
            type="button"
            aria-label="Next page"
            disabled={currentPage >= totalPages}
            onClick={() => scrollToPage(currentPage + 1)}
            className="inline-flex size-7 cursor-pointer items-center justify-center rounded-md text-muted-foreground transition-colors hover:bg-muted hover:text-foreground disabled:cursor-not-allowed disabled:opacity-35"
          >
            <IconChevronRight className="size-4" stroke={1.75} />
          </button>
        </div>

        {/* Right: Zoom + Download + Ask AI + Settings Toggle */}
        <div className="flex shrink-0 items-center gap-1.5">
          <div
            role="group"
            aria-label="Zoom controls"
            className="hidden items-center gap-0.5 rounded-lg border border-border bg-card px-1 py-0.5 sm:flex"
          >
            <button
              type="button"
              aria-label="Zoom out"
              disabled={zoom <= MIN_ZOOM}
              onClick={() => setZoom((z) => Math.max(MIN_ZOOM, z - ZOOM_STEP))}
              className="inline-flex size-7 cursor-pointer items-center justify-center rounded-md text-muted-foreground transition-colors hover:bg-muted hover:text-foreground disabled:cursor-not-allowed disabled:opacity-35"
            >
              <IconMinus className="size-3.5" stroke={1.75} />
            </button>
            <button
              type="button"
              aria-label="Reset zoom to 100%"
              title="Reset zoom to 100%"
              onClick={() => setZoom(100)}
              className="tabular-nums min-w-[44px] cursor-pointer rounded-md px-1.5 py-1 text-center font-mono text-xs text-foreground transition-colors hover:bg-muted"
            >
              {zoom}%
            </button>
            <button
              type="button"
              aria-label="Zoom in"
              disabled={zoom >= MAX_ZOOM}
              onClick={() => setZoom((z) => Math.min(MAX_ZOOM, z + ZOOM_STEP))}
              className="inline-flex size-7 cursor-pointer items-center justify-center rounded-md text-muted-foreground transition-colors hover:bg-muted hover:text-foreground disabled:cursor-not-allowed disabled:opacity-35"
            >
              <IconPlus className="size-3.5" stroke={1.75} />
            </button>
          </div>

          {backendOnline && (
            <a
              href={downloadUrl}
              download={doc.filename}
              aria-label="Download PDF"
              title="Download PDF"
              className="inline-flex h-8 shrink-0 items-center gap-1.5 rounded-lg border border-border bg-card px-2.5 text-xs font-medium whitespace-nowrap text-foreground transition-colors hover:bg-muted"
            >
              <IconDownload className="size-3.5" stroke={1.75} />
              <span className="hidden xl:inline">Download PDF</span>
            </a>
          )}

          <Button
            type="button"
            variant="outline"
            size="sm"
            onClick={() =>
              onAskAboutDocument ? onAskAboutDocument(doc) : onAuditDocument(doc)
            }
            className="h-8 shrink-0 gap-1.5 px-2.5 text-xs"
          >
            <IconSparkles className="size-3.5" stroke={1.75} />
            <span>Ask AI</span>
          </Button>

          <Button
            type="button"
            variant={settingsOpen ? "secondary" : "ghost"}
            size="sm"
            aria-label="Toggle document settings"
            aria-pressed={settingsOpen}
            onClick={() => setSettingsOpen((prev) => !prev)}
            className="h-8 shrink-0 gap-1.5 px-2.5 text-xs"
          >
            {settingsOpen ? (
              <IconLayoutSidebarRightCollapse className="size-4" stroke={1.75} />
            ) : (
              <IconLayoutSidebarRightExpand className="size-4" stroke={1.75} />
            )}
            <span className="hidden sm:inline">Settings</span>
          </Button>
        </div>
      </header>

      {/* Main Split: Scrollable Continuous PDF Viewport + Collapsible Right Settings & TOC Inspector */}
      <div className="flex min-h-0 flex-1 overflow-hidden">
        {/* Continuous Vertically Stacked PDF Pages */}
        <div
          ref={scrollContainerRef}
          data-testid="pdf-reader-viewport"
          className="min-w-0 flex-1 overflow-x-auto overflow-y-auto bg-muted/65 dark:bg-[#0b0b0c] px-6 py-6"
        >
          {pdfLoading && (
            <div
              role="status"
              aria-label="Loading PDF document"
              className="mx-auto mb-5 flex max-w-[720px] items-center justify-center rounded-lg border border-border bg-card/60 px-4 py-3 text-xs text-muted-foreground"
            >
              Loading PDF pages...
            </div>
          )}

          {pdfLoadError && (
            <div
              role="alert"
              className="mx-auto mb-5 flex max-w-[720px] items-center justify-between gap-3 rounded-lg border border-amber-500/30 bg-amber-500/10 px-4 py-2.5 text-xs text-amber-800 dark:text-amber-200"
            >
              <span>Live PDF unavailable ({pdfLoadError}). Showing offline preview sheets.</span>
            </div>
          )}

          {isLiveLoading ? (
            <div className="flex flex-col items-center gap-5">
              <div
                className="flex items-center justify-center rounded-lg border border-border bg-card text-xs text-muted-foreground shadow-lg dark:border-white/10 dark:bg-[#141418]"
                style={{
                  width: `${sheetWidthPx}px`,
                  minHeight: `${Math.round(sheetWidthPx * defaultAspectRatio)}px`,
                }}
              >
                <span className="animate-pulse font-mono">
                  Streaming PDF page {currentPage} of {totalPages}…
                </span>
              </div>
            </div>
          ) : (
            <div className="flex flex-col items-center gap-5">
              {pageNumbers.map((pageNum) => {
                const sectionsOnPage = tocByPage.get(pageNum) ?? [];
                const shouldRenderCanvas = visiblePageSet.has(pageNum);

                return (
                  <section
                    key={pageNum}
                    data-page-number={pageNum}
                    aria-label={`Page ${pageNum}`}
                    ref={(el: HTMLDivElement | null) => {
                      pageRefs.current.set(pageNum, el);
                    }}
                    className="flex scroll-mt-5 flex-col items-center gap-2"
                  >
                    <div
                      className="flex items-center justify-between gap-2 px-1 text-[11px] text-muted-foreground"
                      style={{ width: `${sheetWidthPx}px` }}
                    >
                      <span className="tabular-nums font-mono font-medium">
                        Page {pageNum}
                      </span>
                      {sectionsOnPage.length > 0 && (
                        <span className="truncate text-muted-foreground/80">
                          {sectionsOnPage[0].title}
                        </span>
                      )}
                    </div>

                    {useLiveCanvas && pdfDoc ? (
                      <PdfPageCanvas
                        pdfDoc={pdfDoc}
                        pageNumber={pageNum}
                        widthPx={sheetWidthPx}
                        defaultAspectRatio={
                          ratiosRef.current.get(pageNum) ?? defaultAspectRatio
                        }
                        shouldRender={shouldRenderCanvas}
                        onAspectRatio={handleAspectRatio}
                      />
                    ) : (
                      <OfflineFacsimileSheet
                        doc={doc}
                        displayName={displayName}
                        year={effectiveYear}
                        docType={effectiveType}
                        pageNumber={pageNum}
                        totalPages={totalPages}
                        widthPx={sheetWidthPx}
                        sectionsOnPage={sectionsOnPage}
                      />
                    )}
                  </section>
                );
              })}

              {isOfflineTruncated && (
                <div className="mt-2 rounded-lg border border-border bg-card/50 px-4 py-2.5 text-center text-xs text-muted-foreground">
                  Showing {offlinePageCount} preview sheets of {doc.page_count} pages in
                  offline demo mode — start the local backend to stream the full PDF.
                </div>
              )}
            </div>
          )}
        </div>

        {/* Collapsible Right Settings & TOC Inspector */}
        {settingsOpen && (
          <aside
            aria-label="Document settings and table of contents"
            className="flex w-[340px] shrink-0 flex-col gap-4 overflow-hidden border-l border-border bg-card/50 p-5"
          >
            {/* Compact Status Header */}
            <div className="flex shrink-0 flex-col gap-1.5 border-b border-border pb-4">
              <div className="flex items-center justify-between gap-2">
                <span className="text-xs font-semibold tracking-wider text-muted-foreground uppercase">
                  Document Inspector
                </span>
                <span className="inline-flex items-center gap-1.5 text-[11px] font-medium text-foreground">
                  <IconCircleCheckFilled className="size-3.5 text-emerald-600 dark:text-emerald-400" />
                  Indexed
                </span>
              </div>
              <p className="truncate font-mono text-xs text-muted-foreground">
                {doc.filename}
              </p>
              <span className="tabular-nums font-mono text-[11px] text-muted-foreground">
                {doc.company} · {doc.page_count} pages
              </span>
            </div>

            <Tabs
              value={inspectorTab}
              onValueChange={(v) => setInspectorTab(v as "toc" | "settings")}
              className="flex min-h-0 flex-1 flex-col gap-4"
            >
              <TabsList className="grid h-9 w-full shrink-0 grid-cols-2 bg-muted p-1">
                <TabsTrigger value="toc" className="text-xs">
                  TOC ({tocNodes.length})
                </TabsTrigger>
                <TabsTrigger value="settings" className="text-xs">
                  Settings
                </TabsTrigger>
              </TabsList>

              <TabsContent
                value="toc"
                className="m-0 flex min-h-0 flex-1 flex-col gap-3 overflow-y-auto pr-0.5"
              >
                {tocNodes.length === 0 ? (
                  <div className="rounded-lg border border-border bg-background/60 p-3.5 text-xs leading-relaxed text-muted-foreground">
                    No section headings were detected in this PDF — you can still ask
                    questions across every page in Audit Chat.
                  </div>
                ) : (
                  <div className="flex flex-col gap-1.5">
                    {tocNodes.map((node) => {
                      const isActive = currentPage === node.page;
                      return (
                        <div
                          key={node.id}
                          className={cn(
                            "flex items-center gap-1 rounded-lg border transition-colors",
                            isActive
                              ? "border-foreground/25 bg-muted/70"
                              : "border-border bg-background/60 hover:border-foreground/20 hover:bg-card",
                          )}
                        >
                          <button
                            type="button"
                            onClick={() => scrollToPage(node.page)}
                            className="flex min-w-0 flex-1 cursor-pointer items-center justify-between gap-2 px-3 py-2.5 text-left"
                          >
                            <div className="flex min-w-0 items-center gap-2">
                              <IconFileSearch
                                className="size-3.5 shrink-0 text-muted-foreground"
                                stroke={1.75}
                              />
                              <span className="truncate text-xs font-medium text-foreground">
                                {node.title}
                              </span>
                            </div>
                            <span className="tabular-nums shrink-0 font-mono text-[11px] text-muted-foreground">
                              p. {node.page}
                            </span>
                          </button>
                          <button
                            type="button"
                            aria-label="Open section in Audit Chat"
                            title={`Inspect ${node.title} in Audit Chat`}
                            onClick={() => onInspectCitation(node.citation, `toc-${node.id}`)}
                            className="mr-1.5 inline-flex size-6 shrink-0 cursor-pointer items-center justify-center rounded-md text-muted-foreground transition-colors hover:bg-muted hover:text-foreground"
                          >
                            <IconExternalLink className="size-3.5" stroke={1.75} />
                          </button>
                        </div>
                      );
                    })}
                  </div>
                )}
              </TabsContent>

              <TabsContent
                value="settings"
                className="m-0 flex min-h-0 flex-1 flex-col gap-4 overflow-y-auto pr-0.5"
              >
                {/* Metadata Form */}
                <form onSubmit={handleSaveMetadata} className="flex flex-col gap-4">
                  <div className="flex flex-col gap-2">
                    <Label htmlFor="reader-doc-name">Display name</Label>
                    <Input
                      id="reader-doc-name"
                      value={editName}
                      onChange={(e) => setEditName(e.target.value)}
                      required
                      className="bg-background"
                    />
                  </div>

                  <div className="flex flex-col gap-2">
                    <Label htmlFor="reader-doc-ws">Workspace</Label>
                    <Select
                      value={editWorkspaceId}
                      onValueChange={setEditWorkspaceId}
                    >
                      <SelectTrigger
                        id="reader-doc-ws"
                        aria-label="Workspace"
                        className="w-full bg-background"
                      >
                        <SelectValue />
                      </SelectTrigger>
                      <SelectContent>
                        <SelectGroup>
                          {allWorkspaces.map((ws) => (
                            <SelectItem key={ws.id} value={ws.id}>
                              {ws.name}
                            </SelectItem>
                          ))}
                        </SelectGroup>
                      </SelectContent>
                    </Select>
                  </div>

                  <div className="grid grid-cols-2 gap-3">
                    <div className="flex flex-col gap-2">
                      <Label htmlFor="reader-doc-year">Fiscal year</Label>
                      <Input
                        id="reader-doc-year"
                        type="text"
                        inputMode="numeric"
                        value={editYear}
                        onChange={(e) => {
                          setEditYear(e.target.value);
                          if (editYearError) setEditYearError(null);
                        }}
                        placeholder="None"
                        aria-invalid={Boolean(editYearError)}
                        className={cn(
                          "tabular-nums bg-background font-mono",
                          editYearError && "border-destructive focus-visible:ring-destructive/40",
                        )}
                      />
                    </div>
                    <div className="flex flex-col gap-2">
                      <Label htmlFor="reader-doc-type">Document type</Label>
                      <Select
                        value={editType}
                        onValueChange={(v) => setEditType(v as DocType)}
                      >
                        <SelectTrigger
                          id="reader-doc-type"
                          aria-label="Document type"
                          className="w-full bg-background"
                        >
                          <SelectValue />
                        </SelectTrigger>
                        <SelectContent>
                          <SelectGroup>
                            <SelectItem value="other">PDF Document</SelectItem>
                            <SelectItem value="10-K">Annual (10-K)</SelectItem>
                            <SelectItem value="10-Q">Quarterly (10-Q)</SelectItem>
                            <SelectItem value="audit_report">Audit Report</SelectItem>
                          </SelectGroup>
                        </SelectContent>
                      </Select>
                    </div>
                  </div>

                  {editYearError && (
                    <p
                      role="alert"
                      className="rounded-md border border-destructive/40 bg-destructive/10 px-3 py-2 text-xs text-red-700 dark:text-red-300"
                    >
                      {editYearError}
                    </p>
                  )}

                  <div className="flex items-center justify-between gap-3 pt-1">
                    <Button
                      type="button"
                      variant="outline"
                      size="sm"
                      onClick={() => onDeleteDocument(doc.doc_id)}
                      className="gap-1.5 text-red-600 hover:text-red-700 dark:text-red-400 dark:hover:text-red-300"
                    >
                      <IconTrash className="size-4" stroke={1.75} />
                      Delete
                    </Button>
                    <Button
                      type="submit"
                      size="sm"
                      disabled={!isMetadataDirty || !editName.trim()}
                    >
                      Save metadata
                    </Button>
                  </div>
                </form>
              </TabsContent>
            </Tabs>
          </aside>
        )}
      </div>
    </div>
  );
}
