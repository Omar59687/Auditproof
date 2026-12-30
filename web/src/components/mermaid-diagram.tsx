"use client";

import React, { useEffect, useId, useState } from "react";
import {
  Check,
  Code2,
  Copy,
  Download,
  GitBranch,
  Maximize2,
  ZoomIn,
  ZoomOut,
} from "lucide-react";
import { useTheme } from "next-themes";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";

interface MermaidDiagramProps {
  code: string;
}

let lastMermaidTheme: "dark" | "light" | null = null;

/**
 * Compute natural intrinsic SVG dimensions from width/height/viewBox attributes
 * so wide diagrams stay crisp and scrollable instead of shrinking into unreadable strips.
 */
function parseSvgDimensions(svgMarkup: string): { width: number; height: number } | null {
  const vbMatch = svgMarkup.match(/viewBox=["']\s*([\d.-]+)\s+([\d.-]+)\s+([\d.-]+)\s+([\d.-]+)\s*["']/i);
  if (vbMatch) {
    const w = Number(vbMatch[3]);
    const h = Number(vbMatch[4]);
    if (Number.isFinite(w) && Number.isFinite(h) && w > 0 && h > 0) {
      return { width: w, height: h };
    }
  }
  const wMatch = svgMarkup.match(/\bwidth=["']([\d.]+)(?:px)?["']/i);
  const hMatch = svgMarkup.match(/\bheight=["']([\d.]+)(?:px)?["']/i);
  if (wMatch && hMatch) {
    const w = Number(wMatch[1]);
    const h = Number(hMatch[1]);
    if (Number.isFinite(w) && Number.isFinite(h) && w > 0 && h > 0) {
      return { width: w, height: h };
    }
  }
  return null;
}

/**
 * Normalize Mermaid SVG root sizing so it renders at crisp readable scale
 * (capped nicely to the container width when compact, or scrollable when wide).
 */
function normalizeSvgForDisplay(svgMarkup: string, zoomPct: number): string {
  const dims = parseSvgDimensions(svgMarkup);
  if (!dims) return svgMarkup;

  const scale = zoomPct / 100;
  // Compact/medium diagrams (<= 960px wide) fit cleanly to the container at 100% zoom so
  // nothing clips on the right edge; very wide diagrams stay scrollable at readable scale.
  const isCompactAtDefault = zoomPct === 100 && dims.width <= 960;
  const targetW = Math.round(dims.width * scale);
  const targetH = Math.round(dims.height * scale);

  return svgMarkup.replace(/<svg\b([^>]*)>/i, (_full, attrs: string) => {
    const existingStyleMatch = attrs.match(/\bstyle=(["'])([\s\S]*?)\1/i);
    const existingStyle = existingStyleMatch ? existingStyleMatch[2].trim().replace(/;$/, "") : "";
    // Preserve Mermaid v13 CSS custom properties (--_ff, --_fs, --_l, --_sw, etc.)
    const preservedVars = existingStyle
      ? existingStyle
          .split(";")
          .map((part) => part.trim())
          .filter((part) => /^--[a-zA-Z0-9_-]+:\s*[^"';<>]+$/.test(part))
          .join(";")
      : "";
    const cleaned = attrs
      .replace(/\bstyle=(["'])[\s\S]*?\1/gi, "")
      .replace(/\bwidth=(["'])[^"']*\1/gi, "")
      .replace(/\bheight=(["'])[^"']*\1/gi, "");

    const sizingStyle = isCompactAtDefault
      ? "width:100%;max-width:100%;height:auto;display:block;margin:0 auto;"
      : `width:${targetW}px;height:${targetH}px;min-width:${targetW}px;display:block;margin:0 auto;`;
    const mergedStyle = preservedVars ? `${preservedVars};${sizingStyle}` : sizingStyle;

    return `<svg${cleaned} style="${mergedStyle}">`;
  });
}

export function MermaidDiagram({ code }: MermaidDiagramProps) {
  const reactId = useId();
  const { resolvedTheme } = useTheme();
  const isDark = resolvedTheme !== "light";
  const [viewMode, setViewMode] = useState<"diagram" | "code">("diagram");
  const [svg, setSvg] = useState<string | null>(null);
  const [renderError, setRenderError] = useState<string | null>(null);
  const [copied, setCopied] = useState(false);
  const [zoomPct, setZoomPct] = useState(100);
  const [expandedOpen, setExpandedOpen] = useState(false);

  const trimmedCode = code.trim();

  useEffect(() => {
    let cancelled = false;

    async function renderDiagram() {
      if (!trimmedCode) return;
      if (
        typeof window === "undefined" ||
        typeof document === "undefined" ||
        typeof SVGElement === "undefined"
      ) {
        setRenderError("Diagram preview requires a browser SVG engine.");
        return;
      }

      try {
        const mermaidMod = await import("mermaid");
        const mermaid = mermaidMod.default;
        const targetTheme: "dark" | "light" = isDark ? "dark" : "light";
        if (lastMermaidTheme !== targetTheme) {
          mermaid.initialize({
            startOnLoad: false,
            theme: isDark ? "dark" : "neutral",
            securityLevel: "strict",
            suppressErrorRendering: true,
            flowchart: {
              curve: "basis",
              padding: 14,
              nodeSpacing: 24,
              rankSpacing: 44,
            },
            themeVariables: isDark
              ? {
                  darkMode: true,
                  background: "#0c0c0e",
                  primaryColor: "#1f1f26",
                  primaryTextColor: "#fafafa",
                  primaryBorderColor: "#71717a",
                  secondaryColor: "#27272a",
                  secondaryTextColor: "#f4f4f5",
                  secondaryBorderColor: "#52525b",
                  tertiaryColor: "#18181b",
                  tertiaryTextColor: "#e4e4e7",
                  lineColor: "#a1a1aa",
                  textColor: "#fafafa",
                  mainBkg: "#1f1f26",
                  nodeBorder: "#71717a",
                  nodeTextColor: "#fafafa",
                  clusterBkg: "#141418",
                  clusterBorder: "#52525b",
                  edgeLabelBackground: "#18181b",
                  fontFamily: "Inter, ui-sans-serif, system-ui, -apple-system, sans-serif",
                  fontSize: "13px",
                }
              : {
                  darkMode: false,
                  background: "#fafafa",
                  primaryColor: "#ffffff",
                  primaryTextColor: "#09090b",
                  primaryBorderColor: "#a1a1aa",
                  secondaryColor: "#f4f4f5",
                  secondaryTextColor: "#18181b",
                  secondaryBorderColor: "#d4d4d8",
                  tertiaryColor: "#f4f4f5",
                  tertiaryTextColor: "#27272a",
                  lineColor: "#52525b",
                  textColor: "#09090b",
                  mainBkg: "#ffffff",
                  nodeBorder: "#a1a1aa",
                  nodeTextColor: "#09090b",
                  clusterBkg: "#f4f4f5",
                  clusterBorder: "#d4d4d8",
                  edgeLabelBackground: "#ffffff",
                  fontFamily: "Inter, ui-sans-serif, system-ui, -apple-system, sans-serif",
                  fontSize: "13px",
                },
          });
          lastMermaidTheme = targetTheme;
        }

        const safeId = `ap-mermaid-${reactId.replace(/[^a-zA-Z0-9_-]/g, "")}-${Math.random()
          .toString(36)
          .slice(2, 8)}`;
        const rendered = await mermaid.render(safeId, trimmedCode);
        if (!cancelled) {
          if (rendered?.svg && rendered.svg.includes("<svg")) {
            setSvg(rendered.svg);
            setRenderError(null);
          } else {
            setSvg(null);
            setRenderError("Diagram rendered empty output.");
          }
        }
      } catch (err) {
        if (!cancelled) {
          setSvg(null);
          setRenderError(
            err instanceof Error ? err.message : "Could not render Mermaid diagram.",
          );
        }
      }
    }

    setSvg(null);
    setRenderError(null);
    void renderDiagram();

    return () => {
      cancelled = true;
    };
  }, [trimmedCode, reactId, isDark]);

  async function handleCopy() {
    try {
      await navigator.clipboard.writeText(trimmedCode);
      setCopied(true);
      window.setTimeout(() => setCopied(false), 1600);
    } catch {
      // Ignore clipboard failures in restricted environments
    }
  }

  function handleDownloadSvg() {
    if (!svg) return;
    const blob = new Blob([svg], { type: "image/svg+xml;charset=utf-8" });
    const url = URL.createObjectURL(blob);
    const link = document.createElement("a");
    link.href = url;
    link.download = "auditproof-diagram.svg";
    document.body.appendChild(link);
    link.click();
    link.remove();
    URL.revokeObjectURL(url);
  }

  const showSvgCanvas = viewMode === "diagram" && svg && !renderError;
  const displaySvg = svg ? normalizeSvgForDisplay(svg, zoomPct) : null;
  const expandedSvg = svg ? normalizeSvgForDisplay(svg, zoomPct) : null;

  function renderZoomControls() {
    return (
      <div
        className="inline-flex items-center rounded-md border border-border bg-background/80 p-0.5 dark:bg-black/30"
        role="group"
        aria-label="Diagram zoom controls"
      >
        <button
          type="button"
          aria-label="Zoom out diagram"
          disabled={zoomPct <= 50}
          onClick={() => setZoomPct((z) => Math.max(50, z - 20))}
          className="inline-flex size-5 cursor-pointer items-center justify-center rounded text-muted-foreground hover:bg-accent hover:text-foreground disabled:cursor-not-allowed disabled:opacity-40 disabled:hover:bg-transparent disabled:hover:text-muted-foreground"
        >
          <ZoomOut className="size-3" strokeWidth={1.7} aria-hidden="true" />
        </button>
        <button
          type="button"
          aria-label="Reset diagram zoom"
          onClick={() => setZoomPct(100)}
          className="cursor-pointer px-1.5 font-mono text-[10px] tabular-nums text-foreground/80 hover:text-foreground"
        >
          {zoomPct}%
        </button>
        <button
          type="button"
          aria-label="Zoom in diagram"
          disabled={zoomPct >= 200}
          onClick={() => setZoomPct((z) => Math.min(200, z + 20))}
          className="inline-flex size-5 cursor-pointer items-center justify-center rounded text-muted-foreground hover:bg-accent hover:text-foreground disabled:cursor-not-allowed disabled:opacity-40 disabled:hover:bg-transparent disabled:hover:text-muted-foreground"
        >
          <ZoomIn className="size-3" strokeWidth={1.7} aria-hidden="true" />
        </button>
      </div>
    );
  }

  return (
    <div
      className="my-1 overflow-hidden rounded-xl border border-border bg-card"
      aria-label="Mermaid visual diagram"
    >
      <div className="flex flex-wrap items-center justify-between gap-2 border-b border-border bg-muted/40 px-3 py-2">
        <div className="flex items-center gap-2 text-xs font-medium text-[var(--text-secondary)]">
          <GitBranch className="size-3.5 text-muted-foreground" strokeWidth={1.75} aria-hidden="true" />
          <span>Diagram</span>
          <span className="rounded border border-border bg-background/70 px-1.5 py-0.5 font-mono text-[10px] text-muted-foreground dark:bg-white/[0.04]">
            Mermaid
          </span>
        </div>

        <div className="flex flex-wrap items-center gap-1.5">
          <div
            className="inline-flex items-center rounded-md border border-border bg-background/80 p-0.5 dark:bg-black/30"
            role="group"
            aria-label="Diagram view mode"
          >
            <button
              type="button"
              onClick={() => setViewMode("diagram")}
              aria-pressed={viewMode === "diagram"}
              className={`cursor-pointer rounded px-2 py-0.5 text-[11px] font-medium transition-colors ${
                viewMode === "diagram"
                  ? "bg-background text-foreground shadow-xs dark:bg-white/[0.12] dark:text-white"
                  : "text-muted-foreground hover:text-foreground"
              }`}
            >
              Diagram
            </button>
            <button
              type="button"
              onClick={() => setViewMode("code")}
              aria-pressed={viewMode === "code"}
              className={`inline-flex cursor-pointer items-center gap-1 rounded px-2 py-0.5 text-[11px] font-medium transition-colors ${
                viewMode === "code"
                  ? "bg-background text-foreground shadow-xs dark:bg-white/[0.12] dark:text-white"
                  : "text-muted-foreground hover:text-foreground"
              }`}
            >
              <Code2 className="size-3" strokeWidth={1.7} aria-hidden="true" />
              Code
            </button>
          </div>

          {showSvgCanvas && renderZoomControls()}

          <button
            type="button"
            onClick={handleCopy}
            aria-label="Copy diagram source"
            className="inline-flex h-6 cursor-pointer items-center gap-1 rounded-md border border-border bg-background/60 px-2 text-[11px] font-medium text-muted-foreground transition-colors hover:bg-accent hover:text-foreground dark:bg-white/[0.03]"
          >
            {copied ? (
              <Check className="size-3 text-emerald-600 dark:text-emerald-400" strokeWidth={2} aria-hidden="true" />
            ) : (
              <Copy className="size-3" strokeWidth={1.7} aria-hidden="true" />
            )}
            <span>{copied ? "Copied" : "Copy"}</span>
          </button>

          {svg && (
            <>
              <button
                type="button"
                onClick={handleDownloadSvg}
                aria-label="Download diagram SVG"
                className="inline-flex h-6 cursor-pointer items-center gap-1 rounded-md border border-border bg-background/60 px-2 text-[11px] font-medium text-muted-foreground transition-colors hover:bg-accent hover:text-foreground dark:bg-white/[0.03]"
              >
                <Download className="size-3" strokeWidth={1.7} aria-hidden="true" />
                <span>SVG</span>
              </button>
              <button
                type="button"
                onClick={() => setExpandedOpen(true)}
                aria-label="Expand diagram full screen"
                className="inline-flex h-6 cursor-pointer items-center gap-1 rounded-md border border-border bg-background/60 px-2 text-[11px] font-medium text-muted-foreground transition-colors hover:bg-accent hover:text-foreground dark:bg-white/[0.03]"
              >
                <Maximize2 className="size-3" strokeWidth={1.7} aria-hidden="true" />
                <span>Expand</span>
              </button>
            </>
          )}
        </div>
      </div>

      {viewMode === "code" ? (
        <pre className="m-0 overflow-x-auto p-4 font-mono text-xs leading-relaxed whitespace-pre text-[var(--text-primary)]">
          <code>{trimmedCode}</code>
        </pre>
      ) : showSvgCanvas && displaySvg ? (
        <div
          data-testid="mermaid-svg-container"
          className="max-h-[460px] overflow-auto bg-[#fafafa] p-5 dark:bg-[#0c0c0e]"
          dangerouslySetInnerHTML={{ __html: displaySvg }}
        />
      ) : renderError ? (
        <div className="flex flex-col gap-2 p-4">
          <span className="text-[11px] text-muted-foreground">
            Showing diagram source (interactive SVG unavailable in this renderer)
          </span>
          <pre className="m-0 overflow-x-auto rounded-lg border border-border bg-muted/50 p-3 font-mono text-xs leading-relaxed whitespace-pre text-[var(--text-primary)] dark:bg-black/30">
            <code>{trimmedCode}</code>
          </pre>
        </div>
      ) : (
        <div className="flex items-center justify-center px-4 py-8 text-xs text-muted-foreground">
          Rendering visual diagram...
        </div>
      )}

      <div className="border-t border-border bg-muted/30 px-3 py-1.5 text-[11px] text-muted-foreground">
        Visual structure derived from cited filing sections
      </div>

      {svg && expandedSvg && (
        <Dialog open={expandedOpen} onOpenChange={setExpandedOpen}>
          <DialogContent
            overlayClassName="bg-black/50 dark:bg-black/75 supports-backdrop-filter:backdrop-blur-md"
            className="gap-0 overflow-hidden border border-border bg-card p-0 text-foreground shadow-2xl sm:max-w-5xl"
          >
            <DialogHeader className="border-b border-border bg-muted/40 px-5 py-4 pr-12">
              <div className="flex flex-wrap items-center justify-between gap-3">
                <div className="flex flex-col gap-1">
                  <DialogTitle className="text-base font-semibold text-foreground">
                    Audit Diagram Preview
                  </DialogTitle>
                  <DialogDescription className="text-xs text-muted-foreground">
                    Scroll horizontally or vertically to inspect every node and connection.
                  </DialogDescription>
                </div>
                {renderZoomControls()}
              </div>
            </DialogHeader>
            <div
              className="max-h-[75vh] overflow-auto bg-[#fafafa] p-6 dark:bg-[#0c0c0e]"
              dangerouslySetInnerHTML={{ __html: expandedSvg }}
            />
          </DialogContent>
        </Dialog>
      )}
    </div>
  );
}
