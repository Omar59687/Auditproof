"use client";

import React, { useEffect, useRef, useState } from "react";
import {
  AlertTriangle,
  BarChart2,
  Download,
  FileSearch,
  Minus,
  Plus,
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

interface EvidencePaneProps {
  selected: SelectedCitationState | null;
  document?: DocumentRecord | null;
  backendOnline: boolean;
  apiBaseUrl?: string;
  onClose?: () => void;
}

const MIN_ZOOM = 75;
const MAX_ZOOM = 150;
const ZOOM_STEP = 15;
const BASE_SHEET_WIDTH_PX = 448;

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

function formatUnitScale(unitScale: string | null): string {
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
}: EvidencePaneProps) {
  const citation = selected?.citation ?? null;
  const isDemoSample = selected?.origin === "demo";

  const [zoom, setZoom] = useState(100);
  const [pageMeta, setPageMeta] = useState<PageMetadataResponse | null>(null);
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

  const totalPages = activeDoc?.page_count ?? null;
  const activePage = citation?.page ?? null;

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

  // Fetch live page dimensions strictly when backend is online (never fabricate dimensions)
  useEffect(() => {
    setPageMeta(null);
    if (!citation || !backendOnline) return;

    let cancelled = false;
    fetchPageMetadata(citation.doc_id, citation.page, apiBaseUrl).then((res) => {
      if (cancelled) return;
      if (res.ok && res.data) {
        setPageMeta(res.data);
      } else {
        setPageMeta(null);
      }
    });
    return () => {
      cancelled = true;
    };
  }, [citation, backendOnline, apiBaseUrl]);

  // Render live PDF binary via local bundled pdfjs-dist worker when backend is online
  useEffect(() => {
    if (!citation || !backendOnline) {
      setPdfState("idle");
      setPdfError(null);
      setCanvasCssSize(null);
      return;
    }

    let cancelled = false;
    setPdfState("loading");
    setPdfError(null);

    async function renderLivePdf() {
      try {
        const pdfjs = await import("pdfjs-dist");
        pdfjs.GlobalWorkerOptions.workerSrc = new URL(
          "pdfjs-dist/build/pdf.worker.min.mjs",
          import.meta.url,
        ).toString();

        const url = getDocumentFileUrl(citation!.doc_id, apiBaseUrl);
        const loadingTask = pdfjs.getDocument({ url });
        const pdf = await loadingTask.promise;
        if (cancelled) return;

        if (citation!.page < 1 || citation!.page > pdf.numPages) {
          setPdfError(
            `Cited page ${citation!.page} is out of range for this ${pdf.numPages}-page PDF.`,
          );
          setPdfState("error");
          return;
        }

        const page = await pdf.getPage(citation!.page);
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

        await page.render({ canvasContext: context, viewport: renderViewport }).promise;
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

    void renderLivePdf();
    return () => {
      cancelled = true;
    };
  }, [citation, backendOnline, zoom, apiBaseUrl]);

  // Only render a bbox highlight overlay when exact page & live metadata match
  const canShowLiveOverlay =
    pdfState === "rendered" &&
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
      <header className="flex h-[var(--header-height)] shrink-0 items-center justify-between border-b border-[var(--border-subtle)] px-4">
        <div className="flex items-center gap-2 text-[13px]">
          <span className="font-medium text-[var(--text-primary)]">
            Filing evidence
          </span>
          {activePage !== null && (
            <span className="tabular-nums text-[12px] text-[var(--text-muted)]">
              PDF p. {activePage}
              {totalPages ? ` / ${totalPages}` : ""}
            </span>
          )}
        </div>

        <div className="flex items-center gap-2.5">
          {/* Quiet grouped zoom controls */}
          <div
            className="flex items-center gap-1 text-[12px] text-[var(--text-secondary)]"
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
            <span className="tabular-nums min-w-[38px] text-center text-[12px] text-[var(--text-secondary)]">
              {zoom}%
            </span>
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

          {citation && backendOnline ? (
            <a
              href={pdfDownloadUrl}
              download={citation.filename}
              className="linear-transition inline-flex h-[26px] items-center gap-1 rounded-[6px] px-2 text-[12px] font-medium text-[var(--accent-ink)] hover:bg-[var(--accent-surface)] hover:text-[var(--text-primary)]"
            >
              <Download className="h-3 w-3" strokeWidth={1.6} aria-hidden="true" />
              <span>Download PDF</span>
            </a>
          ) : (
            <button
              type="button"
              disabled
              title="Start the local FastAPI backend on port 8000 to download raw PDFs"
              className="inline-flex h-[26px] cursor-not-allowed items-center gap-1 rounded-[6px] px-2 text-[12px] text-[var(--text-disabled)]"
            >
              <Download className="h-3 w-3" strokeWidth={1.6} aria-hidden="true" />
              <span>Download PDF</span>
            </button>
          )}

          {onClose && (
            <button
              type="button"
              aria-label="Close filing evidence"
              onClick={onClose}
              className="linear-transition inline-flex h-[26px] w-[26px] cursor-pointer items-center justify-center rounded-[6px] text-[var(--text-muted)] hover:bg-[var(--bg-control)] hover:text-[var(--text-primary)]"
            >
              <X className="h-3.5 w-3.5" strokeWidth={1.7} aria-hidden="true" />
            </button>
          )}
        </div>
      </header>

      {/* Scrollable Scaled Evidence Viewport — strictly separate from provenance footer so 150% zoom NEVER overlaps */}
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
                  data-testid="pdf-bbox-highlight"
                  aria-label="Highlighted PDF citation region"
                  className="pointer-events-none absolute rounded-[3px] border border-[var(--paper-marker)] bg-[var(--accent-primary)]/18"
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
                    <div className="flex items-center gap-2 rounded-[6px] border border-[var(--border-solid)] bg-[var(--bg-base)] px-3 py-2 text-[12px] text-[var(--semantic-amber-soft)]">
                      <AlertTriangle className="h-3.5 w-3.5 shrink-0" aria-hidden="true" />
                      <span>PDF preview unavailable: {pdfError}</span>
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
            <p className="m-0 text-[var(--text-muted)]">
              {citation.section} ·{" "}
              {isExactDemoAppleTable
                ? `Printed p. ${APPLE_2023_INCOME_EXCERPT.printedPage} (PDF p. ${citation.page})`
                : `PDF p. ${citation.page}`}
              {citation.confidence !== "EXTRACTED"
                ? ` · ${citation.confidence}`
                : ""}
            </p>
            <div className="flex flex-wrap items-center justify-between gap-2 text-[var(--text-muted)]">
              <span>
                {formatUnitScale(citation.unit_scale)} · Highlighted region bounds
              </span>
              <code className="tabular-nums font-mono text-[11px] text-[var(--text-secondary)]">
                [{citation.bbox.map((n) => n.toFixed(1)).join(", ")}]
              </code>
            </div>
          </div>
        </footer>
      )}
    </aside>
  );
}
