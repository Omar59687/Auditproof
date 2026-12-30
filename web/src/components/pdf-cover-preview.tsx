"use client";

import React, { useEffect, useRef, useState } from "react";
import type { DocType, DocumentRecord } from "@/lib/api-types";
import { DEFAULT_API_BASE_URL, getDocumentFileUrl } from "@/lib/api-client";

export interface PdfCoverPreviewProps {
  doc: DocumentRecord;
  displayName: string;
  year: number;
  docType: DocType;
  backendOnline?: boolean;
  apiBaseUrl?: string;
}

interface CoverSummary {
  kicker: string;
  heading: string;
  subtitle: string;
  rows: Array<{ label: string; value: string; bold?: boolean }>;
}

function getCoverSummary(
  doc: DocumentRecord,
  displayName: string,
  year: number,
  docType: DocType,
  useDemoContent: boolean,
): CoverSummary {
  const id = useDemoContent ? doc.doc_id.toLowerCase() : "";
  if (id === "aapl_2023_10k") {
    return {
      kicker: "Form 10-K · Annual Report",
      heading: "Apple Inc.",
      subtitle: "Fiscal Year Ended Sept 30, 2023",
      rows: [
        { label: "Total net sales", value: "$383,285", bold: true },
        { label: "Products", value: "298,085" },
        { label: "Services", value: "85,200" },
        { label: "Gross margin", value: "169,148" },
        { label: "Operating income", value: "114,301" },
        { label: "Net income", value: "96,995" },
      ],
    };
  }
  if (id === "aapl_2022_10k") {
    return {
      kicker: "Form 10-K · Annual Report",
      heading: "Apple Inc.",
      subtitle: "Fiscal Year Ended Sept 24, 2022",
      rows: [
        { label: "Total net sales", value: "$394,328", bold: true },
        { label: "Products", value: "316,199" },
        { label: "Services", value: "78,129" },
        { label: "Gross margin", value: "170,782" },
        { label: "Operating income", value: "119,437" },
        { label: "Net income", value: "99,803" },
      ],
    };
  }
  if (id === "aapl_2021_10k") {
    return {
      kicker: "Form 10-K · Annual Report",
      heading: "Apple Inc.",
      subtitle: "Fiscal Year Ended Sept 25, 2021",
      rows: [
        { label: "Total net sales", value: "$365,817", bold: true },
        { label: "Products", value: "297,392" },
        { label: "Services", value: "68,425" },
        { label: "Gross margin", value: "152,836" },
        { label: "Operating income", value: "108,949" },
        { label: "Net income", value: "94,680" },
      ],
    };
  }
  if (id === "msft_2024_10k") {
    return {
      kicker: "Form 10-K · Annual Report",
      heading: "Microsoft Corporation",
      subtitle: "Fiscal Year Ended June 30, 2024",
      rows: [
        { label: "Total revenue", value: "$245,122", bold: true },
        { label: "Intelligent Cloud", value: "105,362" },
        { label: "Productivity", value: "77,728" },
        { label: "Gross margin", value: "171,008" },
        { label: "Operating income", value: "109,433" },
        { label: "Net income", value: "88,136" },
      ],
    };
  }
  if (id === "msft_2023_10k") {
    return {
      kicker: "Form 10-K · Annual Report",
      heading: "Microsoft Corporation",
      subtitle: "Fiscal Year Ended June 30, 2023",
      rows: [
        { label: "Total revenue", value: "$211,915", bold: true },
        { label: "Intelligent Cloud", value: "87,907" },
        { label: "Productivity", value: "69,274" },
        { label: "Gross margin", value: "146,052" },
        { label: "Operating income", value: "88,523" },
        { label: "Net income", value: "72,361" },
      ],
    };
  }

  const cleanTitle = displayName.replace(/\.pdf$/i, "").replace(/[_-]+/g, " ");
  const kicker =
    docType === "10-K"
      ? "Form 10-K · Annual Report"
      : docType === "10-Q"
        ? "Form 10-Q · Quarterly Report"
        : docType === "audit_report"
          ? "Independent Audit Report"
          : "PDF Document";

  return {
    kicker,
    heading: doc.company || cleanTitle,
    subtitle: year > 0 ? `Reporting Period ${year}` : cleanTitle,
    rows: [],
  };
}

export function PdfCoverPreview({
  doc,
  displayName,
  year,
  docType,
  backendOnline = false,
  apiBaseUrl = DEFAULT_API_BASE_URL,
}: PdfCoverPreviewProps) {
  const containerRef = useRef<HTMLDivElement | null>(null);
  const canvasRef = useRef<HTMLCanvasElement | null>(null);
  const [renderedLive, setRenderedLive] = useState(false);
  const [isInView, setIsInView] = useState(false);

  // Lazy-load cover rendering when card approaches the viewport
  useEffect(() => {
    if (!backendOnline) {
      setIsInView(false);
      return;
    }
    const el = containerRef.current;
    if (!el || typeof IntersectionObserver === "undefined") {
      setIsInView(true);
      return;
    }
    const observer = new IntersectionObserver(
      (entries) => {
        if (entries.some((entry) => entry.isIntersecting)) {
          setIsInView(true);
          observer.disconnect();
        }
      },
      { rootMargin: "200px 0px", threshold: 0.01 },
    );
    observer.observe(el);
    return () => observer.disconnect();
  }, [backendOnline, doc.doc_id]);

  useEffect(() => {
    setRenderedLive(false);
    if (!backendOnline || !isInView) return;

    let cancelled = false;
    type PdfLoadingTask = ReturnType<typeof import("pdfjs-dist")["getDocument"]>;
    type PdfDocument = Awaited<PdfLoadingTask["promise"]>;
    let loadingTask: PdfLoadingTask | null = null;
    let pdfDoc: PdfDocument | null = null;
    let renderTask: { promise: Promise<void>; cancel?: () => void } | null = null;

    async function renderFirstPage() {
      try {
        const pdfjs = await import("pdfjs-dist");
        pdfjs.GlobalWorkerOptions.workerSrc = new URL(
          "pdfjs-dist/build/pdf.worker.min.mjs",
          import.meta.url,
        ).toString();

        const url = getDocumentFileUrl(doc.doc_id, apiBaseUrl);
        loadingTask = pdfjs.getDocument({ url });
        pdfDoc = await loadingTask.promise;
        if (cancelled || !pdfDoc) return;

        const page = await pdfDoc.getPage(1);
        if (cancelled) return;

        const canvas = canvasRef.current;
        if (!canvas) return;
        const ctx = canvas.getContext("2d");
        if (!ctx) return;

        const baseViewport = page.getViewport({ scale: 1 });
        const targetCssWidth = 340;
        const dpr = Math.min(window.devicePixelRatio || 1, 2);
        const scale = (targetCssWidth / baseViewport.width) * dpr;
        const viewport = page.getViewport({ scale });

        canvas.width = Math.floor(viewport.width);
        canvas.height = Math.floor(viewport.height);

        renderTask = page.render({
          canvasContext: ctx,
          viewport,
        });
        await renderTask!.promise;

        if (!cancelled) {
          setRenderedLive(true);
        }
      } catch {
        if (!cancelled) {
          setRenderedLive(false);
        }
      } finally {
        // Release pdf.js document & network connection immediately after rendering cover
        try {
          await pdfDoc?.destroy?.();
        } catch {}
        try {
          await loadingTask?.destroy?.();
        } catch {}
        pdfDoc = null;
        loadingTask = null;
      }
    }

    void renderFirstPage();
    return () => {
      cancelled = true;
      try {
        renderTask?.cancel?.();
      } catch {}
      try {
        void loadingTask?.destroy?.();
      } catch {}
      try {
        void pdfDoc?.destroy?.();
      } catch {}
    };
  }, [doc.doc_id, backendOnline, isInView, apiBaseUrl]);

  const cover = getCoverSummary(doc, displayName, year, docType, !backendOnline);

  return (
    <div ref={containerRef} className="relative size-full overflow-hidden bg-muted/70 dark:bg-[#18181b]">
      {/* Live Page 1 PDF canvas when FastAPI streams the actual PDF */}
      <canvas
        ref={canvasRef}
        aria-hidden={!renderedLive}
        className={
          renderedLive
            ? "block h-full w-full object-cover object-top transition-transform duration-300 group-hover:scale-[1.02]"
            : "hidden"
        }
      />

      {/* Crisp realistic Page 1 miniature cover fallback (offline demo or loading) */}
      {!renderedLive && (
        <div
          aria-hidden="true"
          className="flex size-full flex-col gap-2 bg-[#e8e8e6] px-4 pt-12 pb-4 text-[#18181b] transition-transform duration-300 group-hover:scale-[1.02]"
        >
          <div className="text-center text-[9px] font-bold tracking-[0.09em] text-[#52525b] uppercase">
            {cover.kicker}
          </div>
          <div className="text-center text-[13px] font-bold tracking-tight text-[#09090b] leading-tight">
            {cover.heading}
          </div>
          <div className="text-center text-[10px] text-[#52525b]">
            {cover.subtitle}
          </div>
          <div className="my-1 h-px w-full bg-[#d4d4d8]" />

          {cover.rows.length > 0 ? (
            <div className="flex flex-col gap-1.5 pt-0.5">
              {cover.rows.map((row) => (
                <div
                  key={row.label}
                  className={
                    row.bold
                      ? "flex items-center justify-between rounded-[3px] bg-[#dcdce0] px-1.5 py-1 font-mono text-[9.5px] font-bold text-[#09090b]"
                      : "flex items-center justify-between border-b border-[#dcdce0] px-1 py-0.5 font-mono text-[9px] text-[#27272a]"
                  }
                >
                  <span className="truncate">{row.label}</span>
                  <span className="tabular-nums">{row.value}</span>
                </div>
              ))}
            </div>
          ) : (
            <div className="flex flex-col gap-2 pt-2">
              <div className="h-1.5 w-3/5 rounded-full bg-[#a1a1aa]" />
              <div className="h-1.5 w-full rounded-full bg-[#d4d4d8]" />
              <div className="h-1.5 w-11/12 rounded-full bg-[#d4d4d8]" />
              <div className="h-1.5 w-4/5 rounded-full bg-[#d4d4d8]" />
              <div className="mt-2 h-1.5 w-1/2 rounded-full bg-[#a1a1aa]" />
              <div className="h-1.5 w-full rounded-full bg-[#d4d4d8]" />
              <div className="h-1.5 w-5/6 rounded-full bg-[#d4d4d8]" />
              <div className="h-1.5 w-2/3 rounded-full bg-[#d4d4d8]" />
            </div>
          )}
        </div>
      )}
    </div>
  );
}
