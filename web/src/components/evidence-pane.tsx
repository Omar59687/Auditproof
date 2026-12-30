"use client";

import React, { useEffect, useRef, useState } from "react";
import {
  AlertTriangle,
  BarChart2,
  Check,
  ChevronLeft,
  ChevronRight,
  Copy,
  Download,
  ExternalLink,
  FileSearch,
  Minus,
  Plus,
  RotateCcw,
  X,
} from "lucide-react";
import type { Citation, DocumentRecord, PageMetadataResponse } from "@/lib/api-types";
import type { SelectedCitationState } from "@/lib/workspace-types";
import {
  DEFAULT_API_BASE_URL,
  fetchPageMetadata,
  getDocumentFileUrl,
  scaleBboxToPercent,
} from "@/lib/api-client";
import { APPLE_2023_INCOME_EXCERPT } from "@/lib/fixtures";

export interface EvidencePaneProps {
  selected: SelectedCitationState | null;
  document?: DocumentRecord | null;
  backendOnline: boolean;
  apiBaseUrl?: string;
  onClose?: () => void;
  onOpenFullReader?: (docId: string, page: number) => void;
}

const MIN_ZOOM = 70;
const MAX_ZOOM = 250;
const ZOOM_STEP = 15;
const BASE_SHEET_WIDTH_PX = 448;

interface CachedPdfDocument {
  numPages: number;
  getPage: (n: number) => Promise<{
    getViewport: (opts: { scale: number }) => { width: number; height: number };
    render: (opts: {
      canvasContext: CanvasRenderingContext2D;
      viewport: { width: number; height: number };
    }) => { promise: Promise<void>; cancel?: () => void };
  }>;
  destroy?: () => Promise<void> | void;
}

function sourceTypeLabel(sourceType: Citation["source_type"]): string {
  switch (sourceType) {
    case "table":
      return "Extracted table";
    case "text":
      return "Extracted text";
    case "ocr":
      return "Local OCR";
    case "chart_vlm":
      return "Chart · Inferred";
  }
}

function formatUnitScale(unitScale: string | null, quote?: string | null): string {
  const trimmedQuote = quote?.trim() ?? "";
  if (trimmedQuote.includes("%") && !trimmedQuote.includes("$")) {
    return "Percent (%)";
  }
  if (!unitScale) return "Quoted excerpt";
  const normalized = unitScale.trim().toLowerCase();
  if (normalized === "percent" || normalized === "%") return "Percent (%)";
  if (
    normalized === "millions" ||
    normalized === "thousands" ||
    normalized === "billions"
  ) {
    return `USD in ${normalized}`;
  }
  return `Unit: ${unitScale}`;
}

const DEMO_CHART_BARS = [
  { yr: "FY2021", value: 69.7, label: "~69.7%" },
  { yr: "FY2022", value: 71.7, label: "~71.7%" },
  { yr: "FY2023", value: 70.8, label: "~70.8%" },
];

export function EvidencePane({
  selected,
  document: activeDoc,
  backendOnline,
  apiBaseUrl = DEFAULT_API_BASE_URL,
  onClose,
  onOpenFullReader,
}: EvidencePaneProps) {
  const citation = selected?.citation ?? null;
  const isDemoSample = selected?.origin === "demo";

  const [zoom, setZoom] = useState(100);
  const [navState, setNavState] = useState<{ key: string; page: number } | null>(
    null,
  );
  const [pageInput, setPageInput] = useState("");
  const [pdfDoc, setPdfDoc] = useState<CachedPdfDocument | null>(null);
  const [pdfNumPages, setPdfNumPages] = useState<number | null>(null);
  const [retryNonce, setRetryNonce] = useState(0);
  const [copiedQuote, setCopiedQuote] = useState(false);
  const [pageMeta, setPageMeta] = useState<PageMetadataResponse | null>(null);
  const [pageMetaFailed, setPageMetaFailed] = useState(false);
  const [pdfState, setPdfState] = useState<
    "idle" | "loading" | "rendered" | "error"
  >("idle");
  const [pdfError, setPdfError] = useState<string | null>(null);
  const [canvasCssSize, setCanvasCssSize] = useState<{
    width: number;
    height: number;
  } | null>(null);

  // Continuously mounted canvas ref so pdf.js never renders into an unmounted element
  const canvasRef = useRef<HTMLCanvasElement | null>(null);
  const highlightRef = useRef<HTMLDivElement | null>(null);
  const copyTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null);

  const citationKey = citation
    ? `${selected?.runId ?? ""}:${citation.citation_id}:${citation.doc_id}:${citation.page}`
    : null;
  const totalPages = pdfNumPages ?? activeDoc?.page_count ?? null;
  const activePage =
    citation === null
      ? null
      : backendOnline && navState?.key === citationKey
        ? navState.page
        : citation.page;
  const isOnCitedPage = citation !== null && activePage === citation.page;

  const goToPage = (nextPage: number) => {
    if (!citation || !citationKey) return;
    const clamped =
      totalPages !== null
        ? Math.min(Math.max(1, nextPage), totalPages)
        : Math.max(1, nextPage);
    setNavState({ key: citationKey, page: clamped });
    setPageInput(String(clamped));
  };

  const commitPageInput = () => {
    if (activePage === null) return;
    const parsed = Number.parseInt(pageInput.trim(), 10);
    if (Number.isFinite(parsed) && parsed >= 1) {
      goToPage(parsed);
    } else {
      setPageInput(String(activePage));
    }
  };

  useEffect(() => {
    setPageInput(activePage !== null ? String(activePage) : "");
  }, [activePage]);

  useEffect(() => {
    setPdfNumPages(null);
  }, [citation?.doc_id, backendOnline]);

  useEffect(() => {
    setCopiedQuote(false);
    if (copyTimerRef.current) {
      clearTimeout(copyTimerRef.current);
      copyTimerRef.current = null;
    }
  }, [citation?.citation_id, citation?.doc_id, citation?.page]);

  useEffect(() => {
    return () => {
      if (copyTimerRef.current) {
        clearTimeout(copyTimerRef.current);
      }
    };
  }, []);

  const handleCopyQuote = async () => {
    if (!citation?.quote) return;
    try {
      await navigator.clipboard?.writeText(citation.quote);
      setCopiedQuote(true);
      if (copyTimerRef.current) {
        clearTimeout(copyTimerRef.current);
      }
      copyTimerRef.current = setTimeout(() => {
        setCopiedQuote(false);
        copyTimerRef.current = null;
      }, 1800);
    } catch {
      setCopiedQuote(false);
    }
  };

  const isExactDemoAppleTable =
    Boolean(citation) &&
    isDemoSample &&
    citation!.doc_id === "aapl_2023_10k" &&
    citation!.page === 31 &&
    citation!.source_type === "table";

  const isExactDemoAppleChart =
    Boolean(citation) &&
    isDemoSample &&
    citation!.doc_id === "aapl_2023_10k" &&
    citation!.page === 24 &&
    citation!.source_type === "chart_vlm";

  const hasValidBbox =
    citation !== null &&
    citation.bbox[2] > citation.bbox[0] &&
    citation.bbox[3] > citation.bbox[1];

  // Fetch live page dimensions strictly when backend is online, bbox is non-empty, and viewing cited page
  const citationDocId = citation?.doc_id ?? null;
  const citationPage = citation?.page ?? null;

  useEffect(() => {
    setPageMeta(null);
    setPageMetaFailed(false);
    if (!citationDocId || citationPage === null || !backendOnline || !hasValidBbox || !isOnCitedPage) {
      return;
    }

    let cancelled = false;
    fetchPageMetadata(citationDocId, citationPage, apiBaseUrl).then((res) => {
      if (cancelled) return;
      if (res.ok && res.data) {
        setPageMeta(res.data);
        setPageMetaFailed(false);
      } else {
        setPageMeta(null);
        setPageMetaFailed(true);
      }
    });
    return () => {
      cancelled = true;
    };
  }, [citationDocId, citationPage, hasValidBbox, isOnCitedPage, backendOnline, apiBaseUrl]);

  // Effect 1: Load PDF binary once per doc_id/retry and cache in state; destroy only on doc change or unmount
  useEffect(() => {
    if (!citationDocId || !backendOnline) {
      setPdfDoc(null);
      setPdfNumPages(null);
      setPdfState("idle");
      setPdfError(null);
      setCanvasCssSize(null);
      return;
    }

    const docIdToLoad = citationDocId;
    let cancelled = false;
    let loadingTask: { promise: Promise<unknown>; destroy?: () => Promise<void> | void } | null = null;
    let loadedDoc: CachedPdfDocument | null = null;

    setPdfDoc(null);
    setPdfState("loading");
    setPdfError(null);

    async function loadPdfDocument() {
      try {
        const pdfjs = await import("pdfjs-dist");
        pdfjs.GlobalWorkerOptions.workerSrc = new URL(
          "pdfjs-dist/build/pdf.worker.min.mjs",
          import.meta.url,
        ).toString();

        const url = getDocumentFileUrl(docIdToLoad, apiBaseUrl);
        loadingTask = pdfjs.getDocument({ url }) as {
          promise: Promise<unknown>;
          destroy?: () => Promise<void> | void;
        };
        const resolved = (await loadingTask.promise) as CachedPdfDocument | null;
        if (cancelled || !resolved) {
          if (resolved) {
            try {
              void resolved.destroy?.();
            } catch {}
          }
          return;
        }

        loadedDoc = resolved;
        setPdfNumPages(resolved.numPages);
        setPdfDoc(resolved);
      } catch (err) {
        if (!cancelled) {
          setPdfError(
            err instanceof Error
              ? err.message
              : "Could not load live PDF document.",
          );
          setPdfState("error");
        }
      }
    }

    void loadPdfDocument();
    return () => {
      cancelled = true;
      try {
        void loadingTask?.destroy?.();
      } catch {}
      try {
        void loadedDoc?.destroy?.();
      } catch {}
    };
  }, [citationDocId, backendOnline, apiBaseUrl, retryNonce]);

  // Effect 2: Render requested page from cached pdfDoc (never re-downloads on page turn or zoom)
  useEffect(() => {
    if (!pdfDoc || activePage === null) return;

    const currentDoc = pdfDoc;
    const pageToRender = activePage;
    let cancelled = false;
    let renderTask: { promise: Promise<void>; cancel?: () => void } | null = null;

    setPdfError(null);

    async function renderPage() {
      try {
        if (pageToRender < 1 || pageToRender > currentDoc.numPages) {
          setPdfError(
            `Page ${pageToRender} is out of range for this ${currentDoc.numPages}-page PDF.`,
          );
          setPdfState("error");
          return;
        }

        const page = await currentDoc.getPage(pageToRender);
        if (cancelled) return;

        const canvas = canvasRef.current;
        if (!canvas) {
          setPdfError("PDF canvas unavailable.");
          setPdfState("error");
          return;
        }
        const context = canvas.getContext("2d");
        if (!context) {
          setPdfError("2D canvas context unavailable.");
          setPdfState("error");
          return;
        }

        const dpr = typeof window !== "undefined" ? window.devicePixelRatio || 1 : 1;
        const baseViewport = page.getViewport({ scale: 1 });
        const cssWidth = Math.round(BASE_SHEET_WIDTH_PX * (zoom / 100));
        const cssScale = cssWidth / baseViewport.width;
        const renderViewport = page.getViewport({ scale: cssScale * dpr });
        const cssHeight = Math.round(baseViewport.height * cssScale);

        canvas.width = Math.round(renderViewport.width);
        canvas.height = Math.round(renderViewport.height);
        setCanvasCssSize({ width: cssWidth, height: cssHeight });

        renderTask = page.render({ canvasContext: context, viewport: renderViewport });
        await renderTask.promise;
        if (!cancelled) {
          setPdfState("rendered");
        }
      } catch (err) {
        if (!cancelled) {
          setPdfError(
            err instanceof Error
              ? err.message
              : "Could not render live PDF page.",
          );
          setPdfState("error");
        }
      }
    }

    void renderPage();
    return () => {
      cancelled = true;
      try {
        renderTask?.cancel?.();
      } catch {}
    };
  }, [pdfDoc, activePage, zoom]);

  // Only render a bbox highlight overlay when viewing the exact cited page & live metadata matches
  const canShowLiveOverlay =
    pdfState === "rendered" &&
    hasValidBbox &&
    isOnCitedPage &&
    citation !== null &&
    pageMeta !== null &&
    pageMeta.doc_id === citation.doc_id &&
    pageMeta.page === citation.page;

  const highlightBox = canShowLiveOverlay
    ? scaleBboxToPercent(
        citation!.bbox,
        pageMeta!.page_width,
        pageMeta!.page_height,
      )
    : null;

  // Gently scroll the amber citation highlight box into view once rendered
  useEffect(() => {
    if (!highlightBox) return;
    const el = highlightRef.current;
    if (el && typeof el.scrollIntoView === "function") {
      el.scrollIntoView({ block: "center", behavior: "smooth" });
    }
  }, [highlightBox?.topPct, highlightBox?.leftPct, pdfState, activePage, citationKey]);

  const scaledSheetWidth = Math.round(BASE_SHEET_WIDTH_PX * (zoom / 100));
  const pdfDownloadUrl = citation
    ? getDocumentFileUrl(citation.doc_id, apiBaseUrl)
    : undefined;

  return (
    <aside
      aria-label="Filing evidence preview"
      className="flex h-full min-h-0 flex-col bg-[var(--bg-evidence)]"
    >
      {/* Ultra-minimal 43px Header matching App Shell V2 */}
      <header className="flex h-[var(--header-height)] shrink-0 items-center justify-between gap-2 border-b border-[var(--border-subtle)] px-3.5">
        <div className="flex min-w-0 items-center gap-2 text-[13px]">
          <span className="truncate whitespace-nowrap font-medium text-[var(--text-primary)]">
            Filing evidence
          </span>
          {activePage !== null && (
            <div className="flex shrink-0 items-center gap-0.5">
              {backendOnline && (
                <button
                  type="button"
                  aria-label="Previous PDF page"
                  disabled={activePage <= 1}
                  onClick={() => goToPage(activePage - 1)}
                  className="linear-transition inline-flex h-[22px] w-[22px] cursor-pointer items-center justify-center rounded-[5px] text-[var(--text-muted)] hover:bg-[var(--bg-control)] hover:text-[var(--text-primary)] disabled:cursor-not-allowed disabled:opacity-40"
                >
                  <ChevronLeft className="h-3.5 w-3.5" strokeWidth={1.7} aria-hidden="true" />
                </button>
              )}
              {backendOnline ? (
                <form
                  onSubmit={(e) => {
                    e.preventDefault();
                    commitPageInput();
                  }}
                  className="flex items-center gap-1 text-[12px] text-[var(--text-muted)]"
                >
                  <span className="whitespace-nowrap">p.</span>
                  <input
                    type="text"
                    inputMode="numeric"
                    aria-label="Jump to PDF page"
                    value={pageInput}
                    onChange={(e) => setPageInput(e.target.value)}
                    onBlur={commitPageInput}
                    onKeyDown={(e) => {
                      if (e.key === "Escape") {
                        setPageInput(String(activePage));
                        e.currentTarget.blur();
                      }
                    }}
                    className="h-[22px] w-[42px] rounded-[5px] border border-[var(--border-hairline)] bg-[var(--bg-control)]/70 px-1 text-center font-mono text-[12px] tabular-nums text-[var(--text-primary)] outline-none focus:border-[var(--border-solid)]"
                  />
                  {totalPages && (
                    <span className="whitespace-nowrap tabular-nums">
                      / {totalPages}
                    </span>
                  )}
                </form>
              ) : (
                <span className="whitespace-nowrap tabular-nums text-[12px] text-[var(--text-muted)]">
                  PDF p. {activePage}
                  {totalPages ? ` / ${totalPages}` : ""}
                </span>
              )}
              {backendOnline && (
                <button
                  type="button"
                  aria-label="Next PDF page"
                  disabled={totalPages !== null && activePage >= totalPages}
                  onClick={() => goToPage(activePage + 1)}
                  className="linear-transition inline-flex h-[22px] w-[22px] cursor-pointer items-center justify-center rounded-[5px] text-[var(--text-muted)] hover:bg-[var(--bg-control)] hover:text-[var(--text-primary)] disabled:cursor-not-allowed disabled:opacity-40"
                >
                  <ChevronRight className="h-3.5 w-3.5" strokeWidth={1.7} aria-hidden="true" />
                </button>
              )}
            </div>
          )}
        </div>

        <div className="flex shrink-0 items-center gap-1.5">
          {/* Quiet grouped zoom controls */}
          <div
            className="flex shrink-0 items-center gap-0.5 text-[12px] text-[var(--text-secondary)]"
            role="group"
            aria-label="Evidence zoom controls"
          >
            <button
              type="button"
              aria-label="Zoom out"
              disabled={!citation || zoom <= MIN_ZOOM}
              onClick={() => setZoom((z) => Math.max(MIN_ZOOM, z - ZOOM_STEP))}
              className="linear-transition inline-flex h-[24px] w-[24px] cursor-pointer items-center justify-center rounded-[6px] text-[var(--text-muted)] hover:bg-[var(--bg-control)] hover:text-[var(--text-primary)] disabled:cursor-not-allowed disabled:opacity-40"
            >
              <Minus className="h-3 w-3" strokeWidth={1.7} aria-hidden="true" />
            </button>
            <button
              type="button"
              aria-label="Reset zoom to 100%"
              title="Reset zoom to 100%"
              disabled={!citation}
              onClick={() => setZoom(100)}
              className="linear-transition whitespace-nowrap tabular-nums min-w-[36px] cursor-pointer rounded-[5px] px-1 py-0.5 text-center text-[12px] text-[var(--text-secondary)] hover:bg-[var(--bg-control)] hover:text-[var(--text-primary)] disabled:cursor-not-allowed disabled:opacity-40"
            >
              {zoom}%
            </button>
            <button
              type="button"
              aria-label="Zoom in"
              disabled={!citation || zoom >= MAX_ZOOM}
              onClick={() => setZoom((z) => Math.min(MAX_ZOOM, z + ZOOM_STEP))}
              className="linear-transition inline-flex h-[24px] w-[24px] cursor-pointer items-center justify-center rounded-[6px] text-[var(--text-muted)] hover:bg-[var(--bg-control)] hover:text-[var(--text-primary)] disabled:cursor-not-allowed disabled:opacity-40"
            >
              <Plus className="h-3 w-3" strokeWidth={1.7} aria-hidden="true" />
            </button>
          </div>

          {citation && activePage !== null && onOpenFullReader && (
            <button
              type="button"
              aria-label="Open in full PDF reader"
              title="Open in full PDF reader"
              onClick={() => onOpenFullReader(citation.doc_id, activePage)}
              className="linear-transition inline-flex h-[26px] shrink-0 cursor-pointer items-center gap-1 whitespace-nowrap rounded-[6px] px-2 text-[12px] font-medium text-[var(--text-secondary)] hover:bg-[var(--bg-control)] hover:text-[var(--text-primary)]"
            >
              <ExternalLink className="h-3 w-3 shrink-0" strokeWidth={1.7} aria-hidden="true" />
              <span className="hidden sm:inline">Reader</span>
            </button>
          )}

          {citation && backendOnline ? (
            <a
              href={pdfDownloadUrl}
              download={citation.filename}
              aria-label="Download PDF"
              title="Download PDF"
              className="linear-transition inline-flex h-[26px] shrink-0 items-center gap-1 whitespace-nowrap rounded-[6px] px-2 text-[12px] font-medium text-[var(--accent-ink)] hover:bg-[var(--accent-surface)] hover:text-[var(--text-primary)]"
            >
              <Download className="h-3 w-3 shrink-0" strokeWidth={1.6} aria-hidden="true" />
              <span>PDF</span>
            </a>
          ) : (
            <button
              type="button"
              disabled
              aria-label="Download PDF"
              title="Start the local FastAPI backend on port 8000 to download raw PDFs"
              className="inline-flex h-[26px] shrink-0 cursor-not-allowed items-center gap-1 whitespace-nowrap rounded-[6px] px-2 text-[12px] text-[var(--text-disabled)]"
            >
              <Download className="h-3 w-3 shrink-0" strokeWidth={1.6} aria-hidden="true" />
              <span>PDF</span>
            </button>
          )}

          {onClose && (
            <button
              type="button"
              aria-label="Close filing evidence"
              onClick={onClose}
              className="linear-transition inline-flex h-[26px] w-[26px] shrink-0 cursor-pointer items-center justify-center rounded-[6px] text-[var(--text-muted)] hover:bg-[var(--bg-control)] hover:text-[var(--text-primary)]"
            >
              <X className="h-3.5 w-3.5" strokeWidth={1.7} aria-hidden="true" />
            </button>
          )}
        </div>
      </header>

      {backendOnline && citation && !isOnCitedPage && (
        <div className="flex shrink-0 items-center justify-between gap-2 border-b border-[var(--border-subtle)] bg-[var(--bg-control)]/40 px-3.5 py-1.5 text-[11px] text-[var(--text-muted)]">
          <span className="truncate">
            Browsing p. {activePage} — citation is on p. {citation.page}
          </span>
          <button
            type="button"
            onClick={() => setNavState(null)}
            className="linear-transition shrink-0 cursor-pointer whitespace-nowrap rounded-full border border-[var(--border-hairline)] bg-[var(--bg-control)] px-2.5 py-0.5 text-[11px] font-medium text-[var(--accent-ink)] hover:border-[var(--border-solid)] hover:text-[var(--text-primary)]"
          >
            Back to cited p. {citation.page}
          </button>
        </div>
      )}

      {backendOnline &&
        pdfState === "rendered" &&
        hasValidBbox &&
        isOnCitedPage &&
        pageMetaFailed && (
          <div
            role="status"
            className="flex shrink-0 items-center gap-2 border-b border-[var(--border-subtle)] bg-[var(--bg-control)]/30 px-3.5 py-1.5 text-[11px] text-[var(--text-muted)]"
          >
            <AlertTriangle className="h-3 w-3 shrink-0 text-[var(--semantic-amber-soft)]" aria-hidden="true" />
            <span>Page coordinates unavailable — citation highlight box could not be drawn.</span>
          </div>
        )}

      {/* Scrollable Scaled Evidence Viewport — strictly separate from provenance footer so 250% zoom NEVER overlaps */}
      <div className="min-h-0 flex-1 overflow-auto p-5">
        {!citation ? (
          <div className="flex h-full min-h-[260px] flex-col items-center justify-center gap-2.5 text-center">
            <FileSearch
              className="h-7 w-7 text-[var(--text-muted)]"
              strokeWidth={1.3}
              aria-hidden="true"
            />
            <div className="flex flex-col gap-1">
              <p className="m-0 text-[13px] font-medium text-[var(--text-secondary)]">
                No filing region selected
              </p>
              <p className="m-0 max-w-[30ch] text-[12px] text-[var(--text-muted)]">
                Select any inline citation chip in an audited answer to inspect its
                exact page and bounding box.
              </p>
            </div>
          </div>
        ) : (
          <div className="mx-auto w-fit">
            {/* Single continuously mounted live PDF canvas wrapper */}
            <div
              className={
                backendOnline && pdfState === "rendered"
                  ? "relative shrink-0 overflow-hidden rounded-[8px] border border-[var(--border-hairline)] bg-[var(--paper-surface)]"
                  : "hidden"
              }
              style={
                canvasCssSize
                  ? {
                      width: `${canvasCssSize.width}px`,
                      height: `${canvasCssSize.height}px`,
                    }
                  : undefined
              }
            >
              <canvas
                ref={canvasRef}
                className="block"
                style={
                  canvasCssSize
                    ? {
                        width: `${canvasCssSize.width}px`,
                        height: `${canvasCssSize.height}px`,
                      }
                    : undefined
                }
              />
              {highlightBox && (
                <div
                  ref={highlightRef}
                  data-testid="pdf-bbox-highlight"
                  aria-label="Highlighted PDF citation region"
                  className="pointer-events-none absolute rounded-[3px] border-2 border-amber-500/90 bg-amber-300/25 shadow-[0_0_0_1px_rgba(245,158,11,0.3)]"
                  style={{
                    left: `${highlightBox.leftPct}%`,
                    top: `${highlightBox.topPct}%`,
                    width: `${highlightBox.widthPct}%`,
                    height: `${highlightBox.heightPct}%`,
                  }}
                />
              )}
            </div>

            {/* Live PDF Loading Skeleton */}
            {backendOnline && pdfState === "loading" && (
              <div
                role="status"
                aria-label="Loading PDF page"
                className="flex shrink-0 flex-col gap-3 rounded-[8px] border border-[var(--border-hairline)] bg-[var(--bg-elevated)] p-6"
                style={{ width: `${scaledSheetWidth}px` }}
              >
                <div className="h-3.5 w-1/3 animate-pulse rounded bg-[var(--bg-control)]" />
                <div className="h-3 w-2/3 animate-pulse rounded bg-[var(--bg-control)]" />
                <div className="mt-2 h-[220px] w-full animate-pulse rounded bg-[var(--bg-control)]" />
              </div>
            )}

            {/* Demo Sample 1: Exact Apple FY2023 Form 10-K Consolidated Statements of Operations (p. 31) */}
            {(!backendOnline || pdfState === "error") && isExactDemoAppleTable && (
              <div
                className="shrink-0 overflow-hidden rounded-[8px] border border-[var(--border-hairline)] bg-[var(--paper-surface)] px-6 py-5 text-[var(--paper-ink)]"
                style={{ width: `${scaledSheetWidth}px` }}
              >
                <div className="flex flex-col gap-0.5 pb-4">
                  <span className="text-[12px] font-semibold text-[var(--paper-ink)]">
                    {APPLE_2023_INCOME_EXCERPT.company}
                  </span>
                  <span className="text-[11px] font-semibold tracking-[0.02em] text-[var(--paper-ink)]">
                    {APPLE_2023_INCOME_EXCERPT.statementTitle}
                  </span>
                  <span className="text-[11px] text-[var(--paper-secondary)]">
                    {APPLE_2023_INCOME_EXCERPT.unitSubtitle}
                  </span>
                </div>

                <table className="w-full border-collapse text-[12px]">
                  <thead>
                    <tr className="border-b border-[var(--paper-rule)] text-right text-[11px] font-semibold text-[var(--paper-ink)]">
                      <th className="py-1.5 text-left font-semibold">Net sales</th>
                      {APPLE_2023_INCOME_EXCERPT.columns.map((col) => (
                        <th key={col} className="tabular-nums py-1.5 pl-3 font-semibold">
                          {col}
                        </th>
                      ))}
                    </tr>
                  </thead>
                  <tbody>
                    {APPLE_2023_INCOME_EXCERPT.rows.map((row) => (
                      <tr
                        key={row.label}
                        className={
                          row.highlighted
                            ? "bg-[var(--paper-highlight)]"
                            : "border-b border-[var(--paper-rule)]/70"
                        }
                      >
                        <td
                          className={`py-2 pr-2 ${
                            row.highlighted
                              ? "rounded-l-[4px] border-l-2 border-[var(--paper-marker)] pl-2.5 font-semibold text-[var(--paper-ink)]"
                              : row.emphasized
                                ? "font-semibold text-[var(--paper-ink)]"
                                : "text-[var(--paper-secondary)]"
                          }`}
                        >
                          {row.label}
                        </td>
                        {row.values.map((val, i) => (
                          <td
                            key={i}
                            className={`tabular-nums py-2 pl-3 text-right ${
                              row.highlighted
                                ? `font-semibold text-[var(--paper-ink)] ${
                                    i === row.values.length - 1
                                      ? "rounded-r-[4px] pr-2"
                                      : ""
                                  }`
                                : row.emphasized
                                  ? "font-semibold text-[var(--paper-ink)]"
                                  : "text-[var(--paper-secondary)]"
                            }`}
                          >
                            {val}
                          </td>
                        ))}
                      </tr>
                    ))}
                  </tbody>
                </table>

                <div className="mt-4 flex items-center justify-between border-t border-[var(--paper-rule)] pt-3 text-[11px] text-[var(--paper-secondary)]">
                  <span>Apple Inc. | 2023 Form 10-K · Sample excerpt</span>
                  <span className="tabular-nums">
                    Printed p. {APPLE_2023_INCOME_EXCERPT.printedPage}
                  </span>
                </div>
              </div>
            )}

            {/* Demo Sample 2: Exact Apple FY2023 Item 7 Services Gross Margin Chart VLM Crop (p. 24) */}
            {(!backendOnline || pdfState === "error") && isExactDemoAppleChart && (
              <div
                className="shrink-0 overflow-hidden rounded-[8px] border border-[var(--border-solid)] bg-[var(--paper-surface)] p-5 text-[var(--paper-ink)]"
                style={{ width: `${scaledSheetWidth}px` }}
              >
                <div className="flex items-start justify-between gap-2 pb-3">
                  <div>
                    <div className="text-[11px] font-semibold text-[var(--paper-ink)]">
                      {citation.company}
                    </div>
                    <div className="text-[11px] font-medium text-[var(--paper-secondary)]">
                      {citation.section}
                    </div>
                  </div>
                  <span className="inline-flex shrink-0 items-center gap-1 rounded-[5px] bg-[#f8efe3] px-2 py-0.5 text-[11px] font-medium text-[#8a5718]">
                    <BarChart2 className="h-3 w-3" strokeWidth={1.6} aria-hidden="true" />
                    VLM Crop · INFERRED
                  </span>
                </div>

                {/* Fixed plotting scale (65% to 75%) so bar heights reflect actual relative values */}
                <div className="rounded-[6px] border border-[#e3b982] bg-[#fffaf3] p-4">
                  <div className="mb-3 flex items-center justify-between text-[11px] text-[var(--paper-secondary)]">
                    <span>Services Gross Margin (Sample Chart Crop)</span>
                    <span className="tabular-nums font-mono">Scale 65%–75%</span>
                  </div>
                  <div className="grid grid-cols-3 items-end gap-5 border-b border-[#ebd6b8] px-4 pt-2 pb-0">
                    {DEMO_CHART_BARS.map((bar) => {
                      const minScale = 65;
                      const maxScale = 75;
                      const plotPx = 104;
                      const barHeightPx = Math.round(
                        ((bar.value - minScale) / (maxScale - minScale)) * plotPx,
                      );
                      return (
                        <div
                          key={bar.yr}
                          className="flex flex-col items-center justify-end gap-1.5"
                        >
                          <span className="tabular-nums text-[10px] font-medium text-[var(--paper-secondary)]">
                            {bar.label}
                          </span>
                          <div
                            data-testid={`chart-bar-${bar.yr}`}
                            className="w-[46px] shrink-0 rounded-t-[4px] bg-[#5e6ad2]/85"
                            style={{ height: `${barHeightPx}px` }}
                          />
                        </div>
                      );
                    })}
                  </div>
                  <div className="mt-1.5 grid grid-cols-3 gap-5 px-4 text-center text-[10px] font-medium text-[var(--paper-ink)]">
                    {DEMO_CHART_BARS.map((bar) => (
                      <span key={bar.yr}>{bar.yr}</span>
                    ))}
                  </div>
                </div>

                <div className="mt-3 flex items-center gap-1.5 text-[11px] text-[#8a5718]">
                  <AlertTriangle
                    className="h-3.5 w-3.5 shrink-0"
                    strokeWidth={1.6}
                    aria-hidden="true"
                  />
                  <span>
                    Chart VLM extraction is tagged INFERRED and never promoted to an
                    audited table value without corroboration.
                  </span>
                </div>
              </div>
            )}

            {/* Honest Fallback Excerpt for ANY non-sample citation or failed live PDF render */}
            {(!backendOnline || pdfState === "error") &&
              !isExactDemoAppleTable &&
              !isExactDemoAppleChart && (
                <div
                  className="flex shrink-0 flex-col gap-3 rounded-[8px] border border-[var(--border-solid)] bg-[var(--bg-elevated)] p-5 text-[12px]"
                  style={{ width: `${scaledSheetWidth}px` }}
                >
                  <div className="flex items-start justify-between gap-2">
                    <div>
                      <div className="font-semibold text-[var(--text-primary)]">
                        {citation.company} · {citation.filename}
                      </div>
                      <div className="mt-0.5 text-[var(--text-muted)]">
                        {citation.section} · PDF p. {citation.page}
                      </div>
                    </div>
                    <span
                      className={
                        citation.source_type === "chart_vlm" ||
                        citation.confidence !== "EXTRACTED"
                          ? "shrink-0 font-medium text-[var(--semantic-amber-soft)]"
                          : "shrink-0 font-medium text-[var(--accent-ink)]"
                      }
                    >
                      {sourceTypeLabel(citation.source_type)} · {citation.confidence}
                    </span>
                  </div>

                  {pdfError && (
                    <div className="flex flex-wrap items-center justify-between gap-2 rounded-[6px] border border-[var(--border-solid)] bg-[var(--bg-base)] px-3 py-2 text-[12px] text-[var(--semantic-amber-soft)]">
                      <div className="flex min-w-0 items-center gap-2">
                        <AlertTriangle className="h-3.5 w-3.5 shrink-0" aria-hidden="true" />
                        <span>PDF preview unavailable: {pdfError}</span>
                      </div>
                      <button
                        type="button"
                        onClick={() => setRetryNonce((n) => n + 1)}
                        className="linear-transition inline-flex shrink-0 cursor-pointer items-center gap-1 rounded-[5px] border border-[var(--border-hairline)] bg-[var(--bg-control)] px-2 py-0.5 text-[11px] font-medium text-[var(--text-primary)] hover:border-[var(--border-solid)]"
                      >
                        <RotateCcw className="h-3 w-3" strokeWidth={1.8} aria-hidden="true" />
                        <span>Retry</span>
                      </button>
                    </div>
                  )}

                  {!backendOnline && (
                    <p className="m-0 text-[12px] text-[var(--text-muted)]">
                      Raw PDF binary is unavailable while the local backend is offline.
                      Showing the exact cited quote and coordinates below.
                    </p>
                  )}

                  <blockquote className="m-0 rounded-[6px] border border-[var(--border-hairline)] bg-[var(--bg-base)] px-3.5 py-3 font-mono text-[12px] leading-[1.55] text-[var(--text-body)]">
                    {citation.quote}
                  </blockquote>
                </div>
              )}
          </div>
        )}
      </div>

      {/* Pinned Borderless Provenance Footer — outside the scroll/zoom viewport so zoomed sheets never overlap it */}
      {citation && (
        <footer className="shrink-0 border-t border-[var(--border-subtle)] bg-[var(--bg-evidence)] px-5 py-3.5 text-[12px]">
          <div className="flex flex-col gap-1.5">
            <div className="flex items-center justify-between gap-2">
              <span className="truncate font-semibold text-[var(--text-primary)]">
                {citation.filename}
              </span>
              <span
                className={
                  citation.source_type === "chart_vlm"
                    ? "shrink-0 font-medium text-[var(--semantic-amber-soft)]"
                    : "shrink-0 font-medium text-[var(--accent-ink)]"
                }
              >
                {sourceTypeLabel(citation.source_type)}
              </span>
            </div>
            <div className="flex items-center justify-between gap-2">
              <p className="m-0 text-[var(--text-muted)]">
                {citation.section} ·{" "}
                {isExactDemoAppleTable
                  ? `Printed p. ${APPLE_2023_INCOME_EXCERPT.printedPage} (PDF p. ${citation.page})`
                  : `PDF p. ${citation.page}`}
                {citation.confidence !== "EXTRACTED"
                  ? ` · ${citation.confidence}`
                  : ""}
              </p>
              {citation.quote && (
                <button
                  type="button"
                  onClick={() => {
                    void handleCopyQuote();
                  }}
                  className="linear-transition inline-flex shrink-0 cursor-pointer items-center gap-1 rounded-[5px] px-1.5 py-0.5 text-[11px] font-medium text-[var(--text-secondary)] hover:bg-[var(--bg-control)] hover:text-[var(--text-primary)]"
                >
                  {copiedQuote ? (
                    <>
                      <Check className="h-3 w-3 text-emerald-500" strokeWidth={1.8} aria-hidden="true" />
                      <span>Copied</span>
                    </>
                  ) : (
                    <>
                      <Copy className="h-3 w-3" strokeWidth={1.6} aria-hidden="true" />
                      <span>Copy quote</span>
                    </>
                  )}
                </button>
              )}
            </div>
            <div className="flex flex-wrap items-center justify-between gap-2 text-[var(--text-muted)]">
              <span>
                {hasValidBbox
                  ? `${formatUnitScale(citation.unit_scale, citation.quote)} · Highlighted region bounds`
                  : "Table of contents section jump"}
              </span>
              {hasValidBbox && (
                <code className="tabular-nums font-mono text-[11px] text-[var(--text-secondary)]">
                  [{citation.bbox.map((n) => n.toFixed(1)).join(", ")}]
                </code>
              )}
            </div>
          </div>
        </footer>
      )}
    </aside>
  );
}
