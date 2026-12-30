"use client";

import React, { useEffect, useMemo, useState } from "react";
import {
  IconAlertTriangle,
  IconArrowRight,
  IconBook2,
  IconChevronLeft,
  IconChevronRight,
  IconCircleCheckFilled,
  IconDotsVertical,
  IconEye,
  IconFileSearch,
  IconFiles,
  IconFileText,
  IconLayoutColumns,
  IconMessageCircleSpark,
  IconPencil,
  IconPlus,
  IconSearch,
  IconShieldCheck,
  IconSparkles,
  IconTrash,
  IconTrendingDown,
  IconTrendingUp,
  IconUpload,
  IconX,
} from "@tabler/icons-react";
import {
  Area,
  AreaChart,
  Bar,
  BarChart,
  CartesianGrid,
  XAxis,
  YAxis,
} from "recharts";
import type {
  Citation,
  DocType,
  DocumentRecord,
  OverviewDocumentSummary,
  WorkspaceOverviewResponse,
} from "@/lib/api-types";
import { buildDemoWorkspaceOverview } from "@/lib/fixtures";
import type {
  AuditLogEntry,
  CompanyWorkspace,
  DocumentDisplayOverride,
} from "@/lib/workspace-types";
import { Button } from "@/components/ui/button";
import { Badge } from "@/components/ui/badge";
import {
  Card,
  CardAction,
  CardContent,
  CardDescription,
  CardFooter,
  CardHeader,
  CardTitle,
} from "@/components/ui/card";
import {
  ChartContainer,
  ChartTooltip,
  ChartTooltipContent,
  type ChartConfig,
} from "@/components/ui/chart";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import {
  DropdownMenu,
  DropdownMenuCheckboxItem,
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
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";

export interface QuickOverviewProps {
  backendOnline?: boolean;
  workspace: CompanyWorkspace | null;
  allWorkspaces: CompanyWorkspace[];
  documents: DocumentRecord[];
  docOverrides: Record<string, DocumentDisplayOverride>;
  auditLogs: AuditLogEntry[];
  overview?: WorkspaceOverviewResponse | null;
  selectedOverviewDocId?: string | null;
  onSelectOverviewDocId?: (docId: string | null) => void;
  onInspectCitation: (citation: Citation, runId?: string) => void;
  onOpenUpload: () => void;
  onDropPdfFile?: (file: File) => void;
  onAskWorkspace: (prompt?: string, explicitDocIds?: string[]) => void;
  onOpenFiling: (doc: DocumentRecord) => void;
  onViewPdf?: (doc: DocumentRecord) => void;
  onRenameFiling: (doc: DocumentRecord) => void;
  onDeleteFiling: (docId: string) => void;
  onOpenAuditRun: (entry: AuditLogEntry) => void;
}

const REVENUE_CHART_CONFIG = {
  revenue: {
    label: "Total Revenue ($M)",
    color: "var(--chart-1)",
  },
  netIncome: {
    label: "Net Income ($M)",
    color: "var(--chart-3)",
  },
} satisfies ChartConfig;

const MARGIN_CHART_CONFIG = {
  grossMarginPct: {
    label: "Gross Margin (%)",
    color: "var(--chart-1)",
  },
} satisfies ChartConfig;

const OP_NET_MARGIN_CHART_CONFIG = {
  operatingMarginPct: {
    label: "Operating Margin (%)",
    color: "var(--chart-1)",
  },
  netMarginPct: {
    label: "Net Margin (%)",
    color: "var(--chart-3)",
  },
} satisfies ChartConfig;

const TABLE_INSIGHT_SERIES_COLORS = [
  "var(--chart-1)",
  "var(--chart-3)",
  "var(--chart-4)",
] as const;

type ChartMode = "revenue" | "gross_margin" | "operating_margin";

function isFiniteNumber(value: number | null | undefined): value is number {
  return value !== null && value !== undefined && Number.isFinite(value);
}

function truncateLabel(text: string, maxLength: number): string {
  const cleaned = text.trim();
  if (cleaned.length <= maxLength) return cleaned;
  return `${cleaned.slice(0, Math.max(1, maxLength - 1)).trimEnd()}…`;
}

function formatInsightValue(
  value: number | null | undefined,
  unitLabel: string,
): string {
  if (!isFiniteNumber(value)) return "—";
  const unit = unitLabel.trim();
  if (unit === "%") {
    const decimals = Math.abs(value % 1) < 0.01 ? 0 : 1;
    return `${value.toFixed(decimals)}%`;
  }
  const absFormatted = Math.abs(value).toLocaleString("en-US", {
    maximumFractionDigits: Math.abs(value) >= 100 ? 0 : 2,
  });
  const sign = value < 0 ? "-" : "";
  if (unit.startsWith("$")) {
    const suffix = unit.slice(1);
    return `${sign}$${absFormatted}${suffix}`;
  }
  return unit ? `${sign}${absFormatted} ${unit}` : `${sign}${absFormatted}`;
}

function formatPageRange(startPage: number, endPage: number): string {
  if (endPage <= startPage) return `p. ${startPage}`;
  return `p. ${startPage}–${endPage}`;
}

function formatDocCategory(docType: DocType): string {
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

function isPdfFile(file: File): boolean {
  return (
    file.type === "application/pdf" ||
    file.name.toLowerCase().endsWith(".pdf")
  );
}

function formatFiscalPeriodLabel(period: string): string {
  return /^FY/i.test(period.trim()) ? period.trim() : `FY${period.trim()}`;
}

function formatMillionsValue(value: number | null | undefined): string {
  if (value === null || value === undefined || !Number.isFinite(value)) {
    return "—";
  }
  const rounded = Math.round(value);
  const abs = Math.abs(rounded).toLocaleString("en-US");
  return rounded < 0 ? `-$${abs}M` : `$${abs}M`;
}

function formatPctDelta(
  current: number | null | undefined,
  previous: number | null | undefined,
  prevLabel: string,
): string {
  if (current === null || current === undefined || !Number.isFinite(current)) {
    return "Not disclosed in filing";
  }
  if (previous === null || previous === undefined || !Number.isFinite(previous) || previous === 0) {
    return "Base period in filing";
  }
  const pct = ((current - previous) / Math.abs(previous)) * 100;
  const rounded = Math.abs(pct) < 0.05 ? 0 : pct;
  const sign = rounded > 0 ? "+" : "";
  return `${sign}${rounded.toFixed(1)}% vs ${formatFiscalPeriodLabel(prevLabel)}`;
}

function formatMarginDelta(
  current: number | null | undefined,
  previous: number | null | undefined,
  prevLabel: string,
): string {
  if (current === null || current === undefined || !Number.isFinite(current)) {
    return "Not disclosed in filing";
  }
  if (previous === null || previous === undefined || !Number.isFinite(previous)) {
    return "Base period in filing";
  }
  const diff = current - previous;
  const rounded = Math.abs(diff) < 0.05 ? 0 : diff;
  const sign = rounded > 0 ? "+" : "";
  return `${sign}${rounded.toFixed(1)} pp vs ${formatFiscalPeriodLabel(prevLabel)}`;
}

function formatLatency(ms: number): string {
  if (!Number.isFinite(ms)) return "—";
  return ms >= 1000 ? `${(ms / 1000).toFixed(1)} s` : `${Math.round(ms)} ms`;
}

export function QuickOverview({
  backendOnline,
  workspace,
  allWorkspaces,
  documents,
  docOverrides,
  auditLogs,
  overview,
  selectedOverviewDocId,
  onSelectOverviewDocId,
  onInspectCitation,
  onOpenUpload,
  onDropPdfFile,
  onAskWorkspace,
  onOpenFiling,
  onViewPdf,
  onRenameFiling,
  onDeleteFiling,
  onOpenAuditRun,
}: QuickOverviewProps) {
  const [overviewViewMode, setOverviewViewMode] = useState<"financial" | "summary">("financial");
  const [chartMode, setChartMode] = useState<ChartMode>("revenue");
  const [selectedPeriod, setSelectedPeriod] = useState<string | null>(null);
  const [tableTab, setTableTab] = useState<"filings" | "toc" | "runs">("filings");
  const [tableSearch, setTableSearch] = useState("");
  const [showYearCol, setShowYearCol] = useState(true);
  const [showPagesCol, setShowPagesCol] = useState(true);
  const [isDraggingPdf, setIsDraggingPdf] = useState(false);

  const isAllMode = workspace === null;

  // Reset snapshot modal cleanly when switching workspaces or PDF filter
  useEffect(() => {
    setSelectedPeriod(null);
  }, [workspace?.id, selectedOverviewDocId]);

  const resolvedOverview = useMemo<WorkspaceOverviewResponse>(() => {
    if (overview) return overview;
    if (!backendOnline) {
      return buildDemoWorkspaceOverview(
        workspace,
        allWorkspaces,
        documents,
        selectedOverviewDocId,
      );
    }
    return {
      workspace_id: workspace?.id ?? null,
      selected_doc_id: selectedOverviewDocId ?? null,
      total_documents: documents.length,
      financial_document_count: 0,
      general_document_count: documents.length,
      mode: documents.length === 0 ? "empty" : "general",
      documents_summary: documents.map((d) => ({
        doc_id: d.doc_id,
        display_name:
          docOverrides[d.doc_id]?.displayName || d.display_name || d.filename,
        fiscal_year: docOverrides[d.doc_id]?.fiscalYear ?? d.fiscal_year,
        has_financial_data: false,
        metrics_found: 0,
      })),
      kpis: [],
      chart_series: [],
    };
  }, [
    overview,
    backendOnline,
    workspace,
    allWorkspaces,
    documents,
    docOverrides,
    selectedOverviewDocId,
  ]);

  const financialDocs = useMemo<OverviewDocumentSummary[]>(
    () => resolvedOverview.documents_summary.filter((d) => d.has_financial_data),
    [resolvedOverview.documents_summary],
  );

  const effectiveSelectedDocId =
    selectedOverviewDocId !== undefined
      ? selectedOverviewDocId
      : resolvedOverview.selected_doc_id;

  const selectedDocDisplayName = useMemo(() => {
    if (!effectiveSelectedDocId) return null;
    const summary = resolvedOverview.documents_summary.find(
      (d) => d.doc_id === effectiveSelectedDocId,
    );
    if (summary) {
      return docOverrides[summary.doc_id]?.displayName || summary.display_name;
    }
    const doc = documents.find((d) => d.doc_id === effectiveSelectedDocId);
    if (doc) {
      return docOverrides[doc.doc_id]?.displayName || doc.display_name || doc.filename;
    }
    return null;
  }, [effectiveSelectedDocId, resolvedOverview.documents_summary, documents, docOverrides]);

  const selectControlValue =
    effectiveSelectedDocId &&
    financialDocs.some((d) => d.doc_id === effectiveSelectedDocId)
      ? effectiveSelectedDocId
      : "__combined__";

  const activeChartSeries = useMemo(
    () =>
      resolvedOverview.chart_series.map((pt) => ({
        period: pt.period,
        revenue: pt.revenue,
        netIncome: pt.net_income,
        operatingIncome: pt.operating_income ?? null,
        grossMarginPct: pt.gross_margin_pct,
        operatingMarginPct: pt.operating_margin_pct ?? null,
        netMarginPct: pt.net_margin_pct ?? null,
        sourceLabel: pt.source_label,
        citation: pt.citation,
      })),
    [resolvedOverview.chart_series],
  );

  const hasRevenueSeries = useMemo(
    () => activeChartSeries.some((p) => isFiniteNumber(p.revenue)),
    [activeChartSeries],
  );
  const hasNetIncomeSeries = useMemo(
    () => activeChartSeries.some((p) => isFiniteNumber(p.netIncome)),
    [activeChartSeries],
  );
  const hasRevenueOrNetIncome = hasRevenueSeries || hasNetIncomeSeries;

  const hasGrossMargin = useMemo(
    () => activeChartSeries.some((p) => isFiniteNumber(p.grossMarginPct)),
    [activeChartSeries],
  );

  const hasOperatingMarginSeries = useMemo(
    () => activeChartSeries.some((p) => isFiniteNumber(p.operatingMarginPct)),
    [activeChartSeries],
  );
  const hasNetMarginSeries = useMemo(
    () => activeChartSeries.some((p) => isFiniteNumber(p.netMarginPct)),
    [activeChartSeries],
  );
  const hasOpOrNetMargin = hasOperatingMarginSeries || hasNetMarginSeries;

  const availableChartModes = useMemo<ChartMode[]>(() => {
    const modes: ChartMode[] = [];
    if (hasRevenueOrNetIncome) modes.push("revenue");
    if (hasGrossMargin) modes.push("gross_margin");
    if (hasOpOrNetMargin) modes.push("operating_margin");
    return modes;
  }, [hasRevenueOrNetIncome, hasGrossMargin, hasOpOrNetMargin]);

  const effectiveChartMode: ChartMode = availableChartModes.includes(chartMode)
    ? chartMode
    : availableChartModes[0] ?? "revenue";

  const tableInsights = resolvedOverview.table_insights ?? null;
  const documentProfile = resolvedOverview.document_profile ?? null;

  const tableInsightSeries = useMemo(
    () => (tableInsights ? tableInsights.series_labels.slice(0, 3) : []),
    [tableInsights],
  );

  const tableInsightConfig = useMemo<ChartConfig>(() => {
    const config: ChartConfig = {};
    tableInsightSeries.forEach((label, idx) => {
      config[`s${idx}`] = {
        label,
        color: TABLE_INSIGHT_SERIES_COLORS[idx] ?? "var(--chart-4)",
      };
    });
    return config;
  }, [tableInsightSeries]);

  const tableInsightData = useMemo(() => {
    if (!tableInsights) return [];
    return tableInsights.rows.slice(0, 10).map((row) => ({
      label: row.label,
      shortLabel: truncateLabel(row.label, 18),
      s0: row.values[0] ?? null,
      s1: row.values[1] ?? null,
      s2: row.values[2] ?? null,
    }));
  }, [tableInsights]);

  const hasValidTableInsights =
    tableInsights !== null &&
    tableInsightData.length > 0 &&
    tableInsightSeries.length > 0;

  const hasValidDocumentProfile =
    documentProfile !== null &&
    (documentProfile.sections.length > 0 ||
      documentProfile.total_chunks > 0 ||
      documentProfile.total_pages > 0);

  const activeTocNodes = useMemo(() => {
    if (workspace) return workspace.tocNodes ?? [];
    return allWorkspaces.flatMap((w) => w.tocNodes ?? []);
  }, [workspace, allWorkspaces]);

  const distinctCompanyCount = useMemo(() => {
    const companies = new Set(
      documents.map((d) => d.company.trim().toLowerCase()).filter(Boolean),
    );
    return companies.size;
  }, [documents]);

  const selectedPeriodIndex = useMemo(() => {
    if (!selectedPeriod) return -1;
    return activeChartSeries.findIndex((pt) => pt.period === selectedPeriod);
  }, [activeChartSeries, selectedPeriod]);

  // ArrowLeft / ArrowRight keyboard navigation while the Year Snapshot modal is open
  useEffect(() => {
    if (!selectedPeriod || activeChartSeries.length < 2) return;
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
      const idx = activeChartSeries.findIndex((pt) => pt.period === selectedPeriod);
      if (idx < 0) return;
      if (e.key === "ArrowLeft" && idx > 0) {
        e.preventDefault();
        setSelectedPeriod(activeChartSeries[idx - 1].period);
      } else if (e.key === "ArrowRight" && idx < activeChartSeries.length - 1) {
        e.preventDefault();
        setSelectedPeriod(activeChartSeries[idx + 1].period);
      }
    }
    window.addEventListener("keydown", handleKeyDown);
    return () => window.removeEventListener("keydown", handleKeyDown);
  }, [selectedPeriod, activeChartSeries]);

  const selectedChartPoint =
    selectedPeriodIndex >= 0 ? activeChartSeries[selectedPeriodIndex] : null;
  const priorChartPoint =
    selectedPeriodIndex > 0 ? activeChartSeries[selectedPeriodIndex - 1] : null;

  function toggleChartPeriod(period: string) {
    setSelectedPeriod((prev) => (prev === period ? null : period));
  }

  const totalPages = useMemo(
    () => documents.reduce((acc, d) => acc + d.page_count, 0),
    [documents],
  );
  const verifiedRunsCount = useMemo(
    () => auditLogs.filter((r) => r.response.verdict === "VERIFIED").length,
    [auditLogs],
  );

  const filteredDocs = useMemo(() => {
    const q = tableSearch.trim().toLowerCase();
    if (!q) return documents;
    return documents.filter((d) => {
      const display = docOverrides[d.doc_id]?.displayName ?? d.display_name ?? d.filename;
      return (
        display.toLowerCase().includes(q) ||
        d.company.toLowerCase().includes(q) ||
        String(d.fiscal_year).includes(q) ||
        d.doc_type.toLowerCase().includes(q)
      );
    });
  }, [documents, docOverrides, tableSearch]);

  const filteredToc = useMemo(() => {
    const q = tableSearch.trim().toLowerCase();
    if (!q) return activeTocNodes;
    return activeTocNodes.filter(
      (n) =>
        n.title.toLowerCase().includes(q) ||
        n.sectionType.toLowerCase().includes(q),
    );
  }, [activeTocNodes, tableSearch]);

  const filteredRuns = useMemo(() => {
    const q = tableSearch.trim().toLowerCase();
    if (!q) return auditLogs;
    return auditLogs.filter(
      (r) =>
        r.question.toLowerCase().includes(q) ||
        r.response.verdict.toLowerCase().includes(q) ||
        r.runId.toLowerCase().includes(q),
    );
  }, [auditLogs, tableSearch]);

  // Case 1: Empty workspace — honest dashed dropzone with real drag-and-drop (zero fake numbers)
  if (documents.length === 0) {
    return (
      <div className="flex flex-1 flex-col items-center justify-center p-8">
        <div
          onDragOver={(e) => {
            e.preventDefault();
            e.stopPropagation();
            if (!isDraggingPdf) setIsDraggingPdf(true);
          }}
          onDragLeave={(e) => {
            e.preventDefault();
            e.stopPropagation();
            if (!e.currentTarget.contains(e.relatedTarget as Node | null)) {
              setIsDraggingPdf(false);
            }
          }}
          onDrop={(e) => {
            e.preventDefault();
            e.stopPropagation();
            setIsDraggingPdf(false);
            const dropped = Array.from(e.dataTransfer?.files ?? []).find(isPdfFile);
            if (!dropped) return;
            if (onDropPdfFile) {
              onDropPdfFile(dropped);
            } else {
              onOpenUpload();
            }
          }}
          className={`flex w-full max-w-[540px] flex-col items-center gap-6 rounded-2xl border border-dashed px-10 py-14 text-center transition-colors ${
            isDraggingPdf
              ? "border-foreground/60 bg-muted/60"
              : "border-border bg-card/50"
          }`}
        >
          <div className="flex size-12 items-center justify-center rounded-xl border border-border bg-background">
            <IconUpload className="size-5 text-foreground" stroke={1.75} />
          </div>
          <div className="flex flex-col gap-2">
            <h2 className="text-xl font-semibold tracking-tight text-foreground">
              {workspace
                ? `No documents in ${workspace.name} yet`
                : "No documents uploaded yet"}
            </h2>
            <p className="text-sm leading-relaxed text-muted-foreground">
              {isDraggingPdf
                ? "Drop your PDF here to start indexing and verification."
                : "Drop a PDF here or click Upload PDF. Financial metrics and charts appear automatically when financial tables are found — otherwise you get a clean document summary."}
            </p>
          </div>
          <div className="flex flex-wrap items-center justify-center gap-3">
            <Button size="default" onClick={onOpenUpload}>
              <IconPlus className="size-4" stroke={2} />
              Upload PDF
            </Button>
            <Button variant="outline" onClick={() => onAskWorkspace()}>
              Open Audit Chat
            </Button>
          </div>
        </div>
      </div>
    );
  }

  const isFinancialMode = resolvedOverview.mode === "financial";
  const showFinancialView =
    isFinancialMode &&
    overviewViewMode === "financial" &&
    resolvedOverview.kpis.length > 0;
  const showAdaptiveInsights =
    (hasValidTableInsights || hasValidDocumentProfile) &&
    (!showFinancialView || activeChartSeries.length < 2);

  const scopeSummaryText = selectedDocDisplayName
    ? `Showing financial metrics from ${selectedDocDisplayName}`
    : resolvedOverview.general_document_count > 0
      ? `${resolvedOverview.financial_document_count} of ${resolvedOverview.total_documents} PDFs have financial tables · ${resolvedOverview.general_document_count} general ${resolvedOverview.general_document_count === 1 ? "PDF" : "PDFs"} in Documents below`
      : resolvedOverview.financial_document_count > 1
        ? `Combined across ${resolvedOverview.financial_document_count} financial PDFs · Latest audited figures shown`
        : "Extracted from audited financial tables · Click any KPI to inspect PDF proof";

  return (
    <div className="@container/main flex flex-1 flex-col overflow-y-auto">
      <div className="flex flex-col gap-6 px-6 py-6 lg:gap-8 lg:px-8 lg:py-8">
        {/* ── Overview Scope Bar (shown whenever financial data exists) ─────── */}
        {isFinancialMode && (
          <div className="flex flex-wrap items-center justify-between gap-3">
            <div className="flex flex-col gap-1">
              <p className="text-sm text-muted-foreground">{scopeSummaryText}</p>
              {!effectiveSelectedDocId && distinctCompanyCount > 1 && (
                <p className="text-xs text-amber-700 dark:text-amber-300">
                  Combined view spans {distinctCompanyCount} companies — filter by a single PDF or separate companies into workspaces for cleaner comparisons.
                </p>
              )}
            </div>
            <div className="flex flex-wrap items-center gap-2.5">
              {financialDocs.length >= 1 && onSelectOverviewDocId && (
                <Select
                  value={selectControlValue}
                  onValueChange={(value) =>
                    onSelectOverviewDocId(value === "__combined__" ? null : value)
                  }
                >
                  <SelectTrigger
                    size="sm"
                    aria-label="Filter overview by PDF"
                    className="h-8 min-w-[200px] max-w-[280px] bg-background text-xs font-medium"
                  >
                    <SelectValue />
                  </SelectTrigger>
                  <SelectContent align="end" position="popper">
                    <SelectItem value="__combined__">
                      All financial PDFs ({financialDocs.length})
                    </SelectItem>
                    {financialDocs.map((doc) => {
                      const label =
                        docOverrides[doc.doc_id]?.displayName || doc.display_name;
                      const year =
                        docOverrides[doc.doc_id]?.fiscalYear ?? doc.fiscal_year;
                      return (
                        <SelectItem key={doc.doc_id} value={doc.doc_id}>
                          {year > 0 ? `${label} (${year})` : label}
                        </SelectItem>
                      );
                    })}
                  </SelectContent>
                </Select>
              )}

              <div
                role="group"
                aria-label="Overview display mode"
                className="flex items-center gap-0.5 rounded-lg border border-border bg-background p-0.5"
              >
                <Button
                  type="button"
                  size="sm"
                  variant={overviewViewMode === "financial" ? "secondary" : "ghost"}
                  aria-pressed={overviewViewMode === "financial"}
                  className="h-7 px-3 text-xs font-medium"
                  onClick={() => setOverviewViewMode("financial")}
                >
                  Financials
                </Button>
                <Button
                  type="button"
                  size="sm"
                  variant={overviewViewMode === "summary" ? "secondary" : "ghost"}
                  aria-pressed={overviewViewMode === "summary"}
                  className="h-7 px-3 text-xs font-medium"
                  onClick={() => setOverviewViewMode("summary")}
                >
                  Summary
                </Button>
              </div>
            </div>
          </div>
        )}

        {/* ── Row 1: Adaptive KPI Cards (Financial KPIs OR General Document KPIs) ── */}
        {showFinancialView ? (
          <section
            aria-label="Cited financial KPIs"
            className="grid grid-cols-1 gap-5 @xl/main:grid-cols-2 @5xl/main:grid-cols-4"
          >
            {resolvedOverview.kpis.map((kpi) => {
              const rawDelta = kpi.delta?.trim() ?? "";
              const hasDeltaText = rawDelta.length > 0;
              const isUp = hasDeltaText && kpi.delta_direction === "up";
              const isDown = hasDeltaText && kpi.delta_direction === "down";
              const isFlatWithValue =
                hasDeltaText && kpi.delta_direction === "flat";
              return (
                <Card
                  key={kpi.id}
                  onClick={() => onInspectCitation(kpi.citation, `kpi-${kpi.id}`)}
                  role="button"
                  tabIndex={0}
                  onKeyDown={(e) => {
                    if (e.key === "Enter" || e.key === " ") {
                      e.preventDefault();
                      onInspectCitation(kpi.citation, `kpi-${kpi.id}`);
                    }
                  }}
                  className="@container/card cursor-pointer bg-gradient-to-t from-muted/40 to-card transition-colors hover:border-foreground/20"
                >
                  <CardHeader className="flex flex-col gap-2">
                    <div className="flex w-full min-w-0 items-center justify-between gap-2">
                      <CardDescription className="truncate">{kpi.label}</CardDescription>
                      {isUp || isDown ? (
                        <Badge
                          variant="outline"
                          className={
                            isUp
                              ? "shrink-0 whitespace-nowrap tabular-nums gap-1 rounded-lg border-emerald-500/25 bg-emerald-500/10 px-1.5 py-0.5 text-[11px] font-medium text-emerald-700 dark:text-emerald-400"
                              : "shrink-0 whitespace-nowrap tabular-nums gap-1 rounded-lg border-red-500/25 bg-red-500/10 px-1.5 py-0.5 text-[11px] font-medium text-red-600 dark:text-red-400"
                          }
                        >
                          {isUp ? (
                            <IconTrendingUp className="size-3 text-emerald-600 dark:text-emerald-400" stroke={2} />
                          ) : (
                            <IconTrendingDown className="size-3 text-red-600 dark:text-red-400" stroke={2} />
                          )}
                          {kpi.delta}
                        </Badge>
                      ) : isFlatWithValue ? (
                        <Badge
                          variant="outline"
                          className="shrink-0 whitespace-nowrap tabular-nums rounded-lg border-border bg-muted/60 px-1.5 py-0.5 text-[11px] font-medium text-muted-foreground"
                        >
                          {kpi.delta}
                        </Badge>
                      ) : (
                        <Badge
                          variant="outline"
                          className="shrink-0 whitespace-nowrap rounded-lg border-border bg-muted/60 px-1.5 py-0.5 text-[11px] font-medium text-muted-foreground"
                        >
                          Single period
                        </Badge>
                      )}
                    </div>
                    <CardTitle className="truncate tabular-nums text-2xl font-semibold tracking-tight @[260px]/card:text-3xl">
                      {kpi.value}
                    </CardTitle>
                  </CardHeader>
                  <CardFooter className="flex-col items-start gap-1.5 text-sm">
                    <div className="line-clamp-1 flex items-center gap-2 font-medium text-foreground">
                      <span>{kpi.trend_note}</span>
                      {(isUp || isDown) &&
                        (isUp ? (
                          <IconTrendingUp className="size-4 shrink-0 text-emerald-600 dark:text-emerald-400" stroke={1.9} />
                        ) : (
                          <IconTrendingDown className="size-4 shrink-0 text-red-600 dark:text-red-400" stroke={1.9} />
                        ))}
                    </div>
                    <div className="text-xs text-muted-foreground">
                      {kpi.source_note}
                    </div>
                  </CardFooter>
                </Card>
              );
            })}
          </section>
        ) : (
          /* Case 2: Non-Financial / General PDFs OR User toggled Summary — Honest Document & Audit Summary */
          <section
            aria-label="Workspace document summary"
            className="grid grid-cols-1 gap-5 @xl/main:grid-cols-2 @5xl/main:grid-cols-4"
          >
            <Card className="bg-gradient-to-t from-muted/40 to-card">
              <CardHeader>
                <CardDescription>Indexed Documents</CardDescription>
                <CardTitle className="tabular-nums text-3xl font-semibold">
                  {documents.length}
                </CardTitle>
                <CardAction>
                  <IconFiles className="size-5 text-muted-foreground" stroke={1.75} />
                </CardAction>
              </CardHeader>
              <CardFooter className="text-xs text-muted-foreground">
                Ready for cited Q&amp;A in this workspace
              </CardFooter>
            </Card>

            <Card className="bg-gradient-to-t from-muted/40 to-card">
              <CardHeader>
                <CardDescription>Total Pages</CardDescription>
                <CardTitle className="tabular-nums text-3xl font-semibold">
                  {totalPages}
                </CardTitle>
                <CardAction>
                  <IconBook2 className="size-5 text-muted-foreground" stroke={1.75} />
                </CardAction>
              </CardHeader>
              <CardFooter className="text-xs text-muted-foreground">
                Searchable text, tables, and visual crops
              </CardFooter>
            </Card>

            <Card className="bg-gradient-to-t from-muted/40 to-card">
              <CardHeader>
                <CardDescription>Verified Answers</CardDescription>
                <CardTitle className="tabular-nums text-3xl font-semibold">
                  {verifiedRunsCount}
                </CardTitle>
                <CardAction>
                  <IconShieldCheck className="size-5 text-emerald-600 dark:text-emerald-400" stroke={1.75} />
                </CardAction>
              </CardHeader>
              <CardFooter className="text-xs text-muted-foreground">
                Out of {auditLogs.length} audit runs logged
              </CardFooter>
            </Card>

            <Card className="bg-gradient-to-t from-muted/40 to-card">
              <CardHeader>
                <CardDescription>Document Sections</CardDescription>
                <CardTitle className="tabular-nums text-3xl font-semibold">
                  {activeTocNodes.length}
                </CardTitle>
                <CardAction>
                  <IconFileSearch className="size-5 text-muted-foreground" stroke={1.75} />
                </CardAction>
              </CardHeader>
              <CardFooter className="text-xs text-muted-foreground">
                Table of contents entries detected
              </CardFooter>
            </Card>
          </section>
        )}

        {/* ── Row 2: Area Chart (multi-period), Single-period note, or General mode bar ── */}
        {showFinancialView &&
        activeChartSeries.length >= 2 &&
        availableChartModes.length > 0 ? (
          <Card className="@container/card">
            <CardHeader className="flex flex-col gap-3 sm:flex-row sm:items-center sm:justify-between">
              <div className="flex flex-col gap-1.5">
                <CardTitle className="text-lg font-semibold">
                  {effectiveChartMode === "revenue"
                    ? "Audited Revenue & Net Income"
                    : effectiveChartMode === "gross_margin"
                      ? "Audited Gross Margin Trend"
                      : "Audited Operating & Net Margin Trend"}
                </CardTitle>
                <CardDescription>
                  {selectedDocDisplayName
                    ? `${selectedDocDisplayName} · Click any year to inspect audited figures & PDF proof`
                    : isAllMode
                      ? "Cited multi-year figures across indexed financial reports · Click any year to drill down"
                      : `${workspace.name} · Click any year to inspect audited figures & PDF proof`}
                </CardDescription>
              </div>
              <div className="flex flex-wrap items-center gap-2">
                <div
                  className="flex items-center gap-1 rounded-lg border border-border bg-background/70 p-1"
                  role="group"
                  aria-label="Inspect fiscal year"
                >
                  {activeChartSeries.map((pt) => {
                    const isSelected = selectedChartPoint?.period === pt.period;
                    const fyLabel = formatFiscalPeriodLabel(pt.period);
                    return (
                      <button
                        key={pt.period}
                        type="button"
                        aria-label={`Inspect ${fyLabel}`}
                        aria-pressed={isSelected}
                        onClick={() => toggleChartPeriod(pt.period)}
                        className={`h-7 cursor-pointer rounded-md px-2.5 font-mono text-xs tabular-nums transition-colors ${
                          isSelected
                            ? "bg-primary font-semibold text-primary-foreground shadow-xs"
                            : "font-medium text-muted-foreground hover:bg-muted/70 hover:text-foreground"
                        }`}
                      >
                        {pt.period}
                      </button>
                    );
                  })}
                </div>
                <div
                  role="group"
                  aria-label="Select chart metric"
                  className="flex flex-wrap items-center gap-1 rounded-lg border border-border bg-background p-1"
                >
                  {hasRevenueOrNetIncome && (
                    <Button
                      type="button"
                      size="sm"
                      variant={effectiveChartMode === "revenue" ? "secondary" : "ghost"}
                      aria-pressed={effectiveChartMode === "revenue"}
                      className="h-8 px-3 text-xs font-medium"
                      onClick={() => setChartMode("revenue")}
                    >
                      Revenue &amp; Net Income
                    </Button>
                  )}
                  {hasGrossMargin && (
                    <Button
                      type="button"
                      size="sm"
                      variant={effectiveChartMode === "gross_margin" ? "secondary" : "ghost"}
                      aria-pressed={effectiveChartMode === "gross_margin"}
                      className="h-8 px-3 text-xs font-medium"
                      onClick={() => setChartMode("gross_margin")}
                    >
                      Gross Margin %
                    </Button>
                  )}
                  {hasOpOrNetMargin && (
                    <Button
                      type="button"
                      size="sm"
                      variant={effectiveChartMode === "operating_margin" ? "secondary" : "ghost"}
                      aria-pressed={effectiveChartMode === "operating_margin"}
                      className="h-8 px-3 text-xs font-medium"
                      onClick={() => setChartMode("operating_margin")}
                    >
                      Op &amp; Net Margin %
                    </Button>
                  )}
                </div>
              </div>
            </CardHeader>
            <CardContent className="px-2 pt-2 sm:px-6 sm:pt-4">
              <ChartContainer
                config={
                  effectiveChartMode === "revenue"
                    ? REVENUE_CHART_CONFIG
                    : effectiveChartMode === "gross_margin"
                      ? MARGIN_CHART_CONFIG
                      : OP_NET_MARGIN_CHART_CONFIG
                }
                initialDimension={{ width: 840, height: 300 }}
                className="aspect-auto h-[300px] w-full cursor-pointer"
              >
                <AreaChart
                  data={activeChartSeries}
                  margin={{ top: 12, right: 16, left: 4, bottom: 4 }}
                  onClick={(state) => {
                    const idx =
                      typeof state?.activeTooltipIndex === "number"
                        ? state.activeTooltipIndex
                        : -1;
                    const pt =
                      idx >= 0
                        ? activeChartSeries[idx]
                        : state?.activeLabel
                          ? activeChartSeries.find(
                              (item) => item.period === String(state.activeLabel),
                            )
                          : undefined;
                    if (pt) {
                      toggleChartPeriod(pt.period);
                    }
                  }}
                >
                  <defs>
                    <linearGradient id="fillMonoPrimary" x1="0" y1="0" x2="0" y2="1">
                      <stop offset="5%" stopColor="var(--chart-1)" stopOpacity={0.35} />
                      <stop offset="95%" stopColor="var(--chart-1)" stopOpacity={0.02} />
                    </linearGradient>
                    <linearGradient id="fillMonoSecondary" x1="0" y1="0" x2="0" y2="1">
                      <stop offset="5%" stopColor="var(--chart-2)" stopOpacity={0.28} />
                      <stop offset="95%" stopColor="var(--chart-2)" stopOpacity={0.02} />
                    </linearGradient>
                  </defs>
                  <CartesianGrid
                    vertical={false}
                    stroke="var(--border)"
                  />
                  <XAxis
                    dataKey="period"
                    tickLine={false}
                    axisLine={false}
                    tickMargin={12}
                    stroke="var(--muted-foreground)"
                    fontSize={12}
                  />
                  <YAxis
                    tickLine={false}
                    axisLine={false}
                    tickMargin={10}
                    stroke="var(--muted-foreground)"
                    fontSize={12}
                    width={68}
                    tickFormatter={(v: number) => {
                      if (effectiveChartMode !== "revenue") return `${v}%`;
                      if (Math.abs(v) < 1000) {
                        const rounded = Math.round(v);
                        return rounded < 0
                          ? `-$${Math.abs(rounded)}M`
                          : `$${rounded}M`;
                      }
                      const billions = Math.round(v / 1000);
                      return billions < 0
                        ? `-$${Math.abs(billions)}B`
                        : `$${billions}B`;
                    }}
                  />
                  <ChartTooltip
                    cursor={{ stroke: "var(--muted-foreground)", strokeWidth: 1 }}
                    content={
                      <ChartTooltipContent
                        indicator="dot"
                        formatter={(value, name, item) => {
                          const num =
                            typeof value === "number" ? value : Number(value);
                          const label =
                            effectiveChartMode === "revenue"
                              ? (REVENUE_CHART_CONFIG[
                                  name as keyof typeof REVENUE_CHART_CONFIG
                                ]?.label ?? String(name))
                              : effectiveChartMode === "gross_margin"
                                ? (MARGIN_CHART_CONFIG[
                                    name as keyof typeof MARGIN_CHART_CONFIG
                                  ]?.label ?? String(name))
                                : (OP_NET_MARGIN_CHART_CONFIG[
                                    name as keyof typeof OP_NET_MARGIN_CHART_CONFIG
                                  ]?.label ?? String(name));
                          const formatted = Number.isFinite(num)
                            ? effectiveChartMode === "revenue"
                              ? formatMillionsValue(num)
                              : `${num.toFixed(1)}%`
                            : String(value);
                          return (
                            <div className="flex w-full items-center justify-between gap-4">
                              <span className="flex items-center gap-2 text-muted-foreground">
                                <span
                                  aria-hidden="true"
                                  className="size-2 shrink-0 rounded-[2px]"
                                  style={{ backgroundColor: item.color }}
                                />
                                {label}
                              </span>
                              <span className="font-mono font-medium tabular-nums text-foreground">
                                {formatted}
                              </span>
                            </div>
                          );
                        }}
                      />
                    }
                  />
                  {effectiveChartMode === "revenue" ? (
                    <>
                      {hasRevenueSeries && (
                        <Area
                          dataKey="revenue"
                          type="natural"
                          connectNulls
                          fill="url(#fillMonoPrimary)"
                          stroke="var(--chart-1)"
                          strokeWidth={2}
                          dot={{
                            r: 4,
                            fill: "var(--chart-1)",
                            stroke: "var(--background)",
                            strokeWidth: 1.5,
                            cursor: "pointer",
                          }}
                          activeDot={{
                            r: 6.5,
                            fill: "var(--foreground)",
                            stroke: "var(--background)",
                            strokeWidth: 2,
                            cursor: "pointer",
                            onClick: (_e: unknown, payload: unknown) => {
                              const period = (
                                payload as { payload?: { period?: string } }
                              )?.payload?.period;
                              if (period) setSelectedPeriod(period);
                            },
                          }}
                          animationDuration={450}
                        />
                      )}
                      {hasNetIncomeSeries && (
                        <Area
                          dataKey="netIncome"
                          type="natural"
                          connectNulls
                          fill="url(#fillMonoSecondary)"
                          stroke="var(--chart-3)"
                          strokeWidth={1.75}
                          dot={{
                            r: 3.5,
                            fill: "var(--chart-3)",
                            stroke: "var(--background)",
                            strokeWidth: 1.5,
                            cursor: "pointer",
                          }}
                          activeDot={{
                            r: 6,
                            fill: "var(--chart-1)",
                            stroke: "var(--background)",
                            strokeWidth: 2,
                            cursor: "pointer",
                            onClick: (_e: unknown, payload: unknown) => {
                              const period = (
                                payload as { payload?: { period?: string } }
                              )?.payload?.period;
                              if (period) setSelectedPeriod(period);
                            },
                          }}
                          animationDuration={450}
                        />
                      )}
                    </>
                  ) : effectiveChartMode === "gross_margin" ? (
                    <Area
                      dataKey="grossMarginPct"
                      type="natural"
                      connectNulls
                      fill="url(#fillMonoPrimary)"
                      stroke="var(--chart-1)"
                      strokeWidth={2}
                      dot={{
                        r: 4,
                        fill: "var(--chart-1)",
                        stroke: "var(--background)",
                        strokeWidth: 1.5,
                        cursor: "pointer",
                      }}
                      activeDot={{
                        r: 6.5,
                        fill: "var(--foreground)",
                        stroke: "var(--background)",
                        strokeWidth: 2,
                        cursor: "pointer",
                        onClick: (_e: unknown, payload: unknown) => {
                          const period = (
                            payload as { payload?: { period?: string } }
                          )?.payload?.period;
                          if (period) setSelectedPeriod(period);
                        },
                      }}
                      animationDuration={450}
                    />
                  ) : (
                    <>
                      {hasOperatingMarginSeries && (
                        <Area
                          dataKey="operatingMarginPct"
                          type="natural"
                          connectNulls
                          fill="url(#fillMonoPrimary)"
                          stroke="var(--chart-1)"
                          strokeWidth={2}
                          dot={{
                            r: 4,
                            fill: "var(--chart-1)",
                            stroke: "var(--background)",
                            strokeWidth: 1.5,
                            cursor: "pointer",
                          }}
                          activeDot={{
                            r: 6.5,
                            fill: "var(--foreground)",
                            stroke: "var(--background)",
                            strokeWidth: 2,
                            cursor: "pointer",
                            onClick: (_e: unknown, payload: unknown) => {
                              const period = (
                                payload as { payload?: { period?: string } }
                              )?.payload?.period;
                              if (period) setSelectedPeriod(period);
                            },
                          }}
                          animationDuration={450}
                        />
                      )}
                      {hasNetMarginSeries && (
                        <Area
                          dataKey="netMarginPct"
                          type="natural"
                          connectNulls
                          fill="url(#fillMonoSecondary)"
                          stroke="var(--chart-3)"
                          strokeWidth={1.75}
                          dot={{
                            r: 3.5,
                            fill: "var(--chart-3)",
                            stroke: "var(--background)",
                            strokeWidth: 1.5,
                            cursor: "pointer",
                          }}
                          activeDot={{
                            r: 6,
                            fill: "var(--chart-1)",
                            stroke: "var(--background)",
                            strokeWidth: 2,
                            cursor: "pointer",
                            onClick: (_e: unknown, payload: unknown) => {
                              const period = (
                                payload as { payload?: { period?: string } }
                              )?.payload?.period;
                              if (period) setSelectedPeriod(period);
                            },
                          }}
                          animationDuration={450}
                        />
                      )}
                    </>
                  )}
                </AreaChart>
              </ChartContainer>
            </CardContent>
          </Card>
        ) : showFinancialView && activeChartSeries.length === 1 ? (
          <div className="flex flex-wrap items-center justify-between gap-4 rounded-xl border border-border bg-card/60 px-6 py-5">
            <div className="flex flex-col gap-1">
              <span className="text-sm font-medium text-foreground">
                Single-period snapshot — upload a second period PDF for trend charts
              </span>
              <span className="text-xs text-muted-foreground">
                Multi-year revenue, net income, and margin charts unlock automatically once at least two periods are available.
              </span>
            </div>
            <Button variant="outline" size="sm" onClick={onOpenUpload} className="gap-2">
              <IconPlus className="size-4" stroke={2} />
              Upload another PDF
            </Button>
          </div>
        ) : !isFinancialMode && !showAdaptiveInsights ? (
          <div className="flex flex-wrap items-center justify-between gap-4 rounded-xl border border-border bg-card/60 px-6 py-5">
            <div className="flex flex-col gap-1">
              <span className="text-sm font-medium text-foreground">
                General document mode — no financial tables detected
              </span>
              <span className="text-xs text-muted-foreground">
                Charts appear automatically when uploaded PDFs contain multi-year financial tables. Meanwhile, you can chat and verify citations across every uploaded page.
              </span>
            </div>
            <Button variant="outline" onClick={() => onAskWorkspace()} className="gap-2">
              <IconMessageCircleSpark className="size-4" stroke={1.75} />
              Ask Audit Chat
            </Button>
          </div>
        ) : null}

        {/* ── Row 2b: Deterministic Adaptive Visuals (General / Summary / Single-Period) ── */}
        {showAdaptiveInsights && (
          <div className="flex flex-col gap-5">
            {/* Card A: Extracted Key Table Visual */}
            {hasValidTableInsights && tableInsights && (
              <Card className="@container/card border-border bg-card">
                <CardHeader className="flex flex-col gap-3 sm:flex-row sm:items-start sm:justify-between">
                  <div className="flex min-w-0 flex-col gap-1.5">
                    <div className="flex flex-wrap items-center gap-2">
                      <CardTitle className="text-lg font-semibold text-foreground">
                        {tableInsights.title}
                      </CardTitle>
                      {tableInsights.unit_label.trim() && (
                        <Badge
                          variant="outline"
                          className="rounded-md border-border bg-muted/60 font-mono text-[11px] font-medium text-muted-foreground"
                        >
                          {tableInsights.unit_label}
                        </Badge>
                      )}
                    </div>
                    <CardDescription className="text-xs text-muted-foreground">
                      {tableInsights.filename} · p. {tableInsights.page}
                      {tableInsights.section ? ` · ${tableInsights.section}` : ""}
                    </CardDescription>
                  </div>
                  <div className="flex shrink-0 flex-wrap items-center gap-2">
                    <Button
                      type="button"
                      variant="outline"
                      size="sm"
                      className="h-8 gap-1.5 text-xs font-medium"
                      onClick={() =>
                        onInspectCitation(
                          tableInsights.citation,
                          `table-insight-${tableInsights.doc_id}`,
                        )
                      }
                    >
                      <IconFileSearch className="size-3.5" stroke={1.75} />
                      Inspect PDF proof
                    </Button>
                    <Button
                      type="button"
                      size="sm"
                      className="h-8 gap-1.5 text-xs font-medium"
                      onClick={() =>
                        onAskWorkspace(
                          `Explain the key numbers and takeaways from the table "${tableInsights.title}" on page ${tableInsights.page}.`,
                          [tableInsights.doc_id],
                        )
                      }
                    >
                      <IconMessageCircleSpark className="size-3.5" stroke={1.75} />
                      Ask AI
                    </Button>
                  </div>
                </CardHeader>
                <CardContent className="px-2 pt-2 sm:px-6 sm:pt-4">
                  <ChartContainer
                    config={tableInsightConfig}
                    initialDimension={{ width: 840, height: 280 }}
                    className="aspect-auto h-[280px] w-full"
                  >
                    <BarChart
                      data={tableInsightData}
                      margin={{ top: 12, right: 16, left: 4, bottom: 8 }}
                    >
                      <CartesianGrid vertical={false} stroke="var(--border)" />
                      <XAxis
                        dataKey="shortLabel"
                        tickLine={false}
                        axisLine={false}
                        tickMargin={10}
                        interval={0}
                        stroke="var(--muted-foreground)"
                        fontSize={11}
                      />
                      <YAxis
                        tickLine={false}
                        axisLine={false}
                        tickMargin={10}
                        stroke="var(--muted-foreground)"
                        fontSize={11}
                        width={68}
                        tickFormatter={(v: number) =>
                          formatInsightValue(v, tableInsights.unit_label)
                        }
                      />
                      <ChartTooltip
                        cursor={{ fill: "var(--muted)", opacity: 0.45 }}
                        content={
                          <ChartTooltipContent
                            indicator="dot"
                            labelFormatter={(label, payload) => {
                              const fullLabel = (
                                payload?.[0]?.payload as { label?: string } | undefined
                              )?.label;
                              return fullLabel || String(label);
                            }}
                            formatter={(value, name, item) => {
                              const numeric =
                                typeof value === "number" ? value : Number(value);
                              const key = String(name) as keyof typeof tableInsightConfig;
                              const seriesLabel =
                                tableInsightConfig[key]?.label ?? String(name);
                              return (
                                <div className="flex w-full items-center justify-between gap-4">
                                  <span className="flex items-center gap-2 text-muted-foreground">
                                    <span
                                      aria-hidden="true"
                                      className="size-2 shrink-0 rounded-[2px]"
                                      style={{ backgroundColor: item.color }}
                                    />
                                    {seriesLabel}
                                  </span>
                                  <span className="font-mono font-medium tabular-nums text-foreground">
                                    {formatInsightValue(numeric, tableInsights.unit_label)}
                                  </span>
                                </div>
                              );
                            }}
                          />
                        }
                      />
                      {tableInsightSeries.map((seriesLabel, idx) => (
                        <Bar
                          key={`${seriesLabel}-${idx}`}
                          dataKey={`s${idx}`}
                          fill={TABLE_INSIGHT_SERIES_COLORS[idx] ?? "var(--chart-4)"}
                          radius={[4, 4, 0, 0]}
                          maxBarSize={38}
                          animationDuration={400}
                        />
                      ))}
                    </BarChart>
                  </ChartContainer>
                </CardContent>
                {tableInsightSeries.length > 1 && (
                  <CardFooter className="flex flex-wrap items-center gap-4 border-t border-border pt-3.5 text-xs text-muted-foreground">
                    {tableInsightSeries.map((seriesLabel, idx) => (
                      <div key={`${seriesLabel}-${idx}`} className="flex items-center gap-2">
                        <span
                          aria-hidden="true"
                          className="size-2.5 shrink-0 rounded-[2px]"
                          style={{
                            backgroundColor:
                              TABLE_INSIGHT_SERIES_COLORS[idx] ?? "var(--chart-4)",
                          }}
                        />
                        <span>{seriesLabel}</span>
                      </div>
                    ))}
                  </CardFooter>
                )}
              </Card>
            )}

            {/* Card B: Document Structure & 4-Lane Extraction Coverage */}
            {hasValidDocumentProfile && documentProfile && (() => {
              const visibleSections = documentProfile.sections.slice(0, 10);
              const maxPageSpan = Math.max(
                ...visibleSections.map((s) => s.page_span),
                1,
              );
              const lanes = [
                {
                  key: "text",
                  label: "Text",
                  value: documentProfile.lane_counts.text,
                  color: "var(--chart-1)",
                },
                {
                  key: "table",
                  label: "Tables",
                  value: documentProfile.lane_counts.table,
                  color: "var(--chart-3)",
                },
                {
                  key: "ocr",
                  label: "OCR",
                  value: documentProfile.lane_counts.ocr,
                  color: "var(--chart-4)",
                },
                {
                  key: "chart_vlm",
                  label: "Charts (VLM)",
                  value: documentProfile.lane_counts.chart_vlm,
                  color: "#d97706",
                },
              ];
              const laneTotal = lanes.reduce((acc, lane) => acc + lane.value, 0);

              return (
                <div className="grid grid-cols-1 gap-5 @4xl/main:grid-cols-12">
                  {/* Left: Document Section Depth */}
                  {visibleSections.length > 0 && (
                    <Card className="border-border bg-card @4xl/main:col-span-7">
                      <CardHeader className="flex flex-col gap-1">
                        <CardTitle className="text-base font-semibold text-foreground">
                          Document Section Depth
                        </CardTitle>
                        <CardDescription className="text-xs text-muted-foreground">
                          Proportional page span and extracted tables · Click any section to inspect PDF proof
                        </CardDescription>
                      </CardHeader>
                      <CardContent className="flex flex-col gap-2">
                        {visibleSections.map((section) => {
                          const barPct = Math.max(
                            4,
                            Math.round((section.page_span / maxPageSpan) * 100),
                          );
                          return (
                            <button
                              key={section.id}
                              type="button"
                              onClick={() =>
                                onInspectCitation(
                                  section.citation,
                                  `profile-sec-${section.id}`,
                                )
                              }
                              className="group flex w-full cursor-pointer flex-col gap-1.5 rounded-lg border border-transparent px-3 py-2 text-left transition-colors hover:border-border hover:bg-muted/50"
                            >
                              <div className="flex items-center justify-between gap-3">
                                <span
                                  className="min-w-0 flex-1 truncate text-xs font-medium text-foreground"
                                  title={section.title}
                                >
                                  {section.title}
                                </span>
                                <span className="shrink-0 font-mono text-[11px] tabular-nums text-muted-foreground">
                                  {formatPageRange(section.start_page, section.end_page)}
                                </span>
                              </div>
                              <div className="flex items-center gap-3">
                                <div className="h-2 flex-1 overflow-hidden rounded-full bg-muted">
                                  <div
                                    className="h-full rounded-full transition-all duration-300"
                                    style={{
                                      width: `${barPct}%`,
                                      backgroundColor: "var(--chart-1)",
                                    }}
                                  />
                                </div>
                                <span className="w-36 shrink-0 text-right font-mono text-[11px] tabular-nums text-muted-foreground group-hover:text-foreground">
                                  {section.page_span}{" "}
                                  {section.page_span === 1 ? "page" : "pages"} ·{" "}
                                  {section.table_count}{" "}
                                  {section.table_count === 1 ? "table" : "tables"}
                                </span>
                              </div>
                            </button>
                          );
                        })}
                        {documentProfile.sections.length > visibleSections.length && (
                          <p className="px-3 pt-1 text-[11px] text-muted-foreground">
                            Showing top {visibleSections.length} of{" "}
                            {documentProfile.sections.length} detected sections — see Document Sections tab below for all entries.
                          </p>
                        )}
                      </CardContent>
                    </Card>
                  )}

                  {/* Right: 4-Lane Extraction Coverage */}
                  <Card
                    className={`border-border bg-card flex flex-col justify-between ${
                      visibleSections.length > 0
                        ? "@4xl/main:col-span-5"
                        : "@4xl/main:col-span-12"
                    }`}
                  >
                    <CardHeader className="flex flex-col gap-1">
                      <CardTitle className="text-base font-semibold text-foreground">
                        4-Lane Extraction Coverage
                      </CardTitle>
                      <CardDescription className="text-xs text-muted-foreground">
                        Exact indexed chunks across text, tables, OCR, and visual charts
                      </CardDescription>
                    </CardHeader>
                    <CardContent className="flex flex-col gap-5">
                      <div
                        className="flex h-3 w-full overflow-hidden rounded-full bg-muted"
                        role="img"
                        aria-label="4-lane extraction distribution bar"
                      >
                        {lanes.map((lane) => {
                          if (laneTotal <= 0 || lane.value <= 0) return null;
                          const pct = (lane.value / laneTotal) * 100;
                          return (
                            <div
                              key={lane.key}
                              title={`${lane.label}: ${lane.value.toLocaleString("en-US")} (${pct.toFixed(1)}%)`}
                              style={{
                                width: `${pct}%`,
                                backgroundColor: lane.color,
                              }}
                              className="h-full transition-all duration-300"
                            />
                          );
                        })}
                      </div>

                      <div className="grid grid-cols-1 gap-2.5 sm:grid-cols-2">
                        {lanes.map((lane) => {
                          const pct =
                            laneTotal > 0 ? Math.round((lane.value / laneTotal) * 100) : 0;
                          return (
                            <div
                              key={lane.key}
                              className="flex items-center justify-between gap-2 rounded-lg border border-border bg-muted/30 px-3 py-2"
                            >
                              <span className="flex min-w-0 items-center gap-2 text-xs text-muted-foreground">
                                <span
                                  aria-hidden="true"
                                  className="size-2.5 shrink-0 rounded-[2px]"
                                  style={{ backgroundColor: lane.color }}
                                />
                                <span className="truncate">{lane.label}</span>
                              </span>
                              <span className="shrink-0 font-mono text-xs font-medium tabular-nums text-foreground">
                                {lane.value.toLocaleString("en-US")}{" "}
                                <span className="text-[11px] font-normal text-muted-foreground">
                                  ({pct}%)
                                </span>
                              </span>
                            </div>
                          );
                        })}
                      </div>

                      {documentProfile.lane_counts.chart_vlm > 0 && (
                        <div className="flex items-start gap-2.5 rounded-lg border border-amber-500/30 bg-amber-500/10 px-3 py-2.5 text-xs text-amber-800 dark:text-amber-300">
                          <IconAlertTriangle className="mt-0.5 size-4 shrink-0" stroke={1.8} />
                          <span>
                            {documentProfile.lane_counts.chart_vlm}{" "}
                            {documentProfile.lane_counts.chart_vlm === 1
                              ? "chart crop"
                              : "chart crops"}{" "}
                            tagged <span className="font-mono font-semibold">INFERRED</span> — never treated as exact audited figures without table or text corroboration.
                          </span>
                        </div>
                      )}

                      <div className="grid grid-cols-3 gap-3 border-t border-border pt-4">
                        <div className="flex flex-col gap-0.5">
                          <span className="text-[11px] uppercase tracking-wider text-muted-foreground">
                            Pages
                          </span>
                          <span className="font-mono text-lg font-semibold tabular-nums text-foreground">
                            {documentProfile.total_pages.toLocaleString("en-US")}
                          </span>
                        </div>
                        <div className="flex flex-col gap-0.5">
                          <span className="text-[11px] uppercase tracking-wider text-muted-foreground">
                            Passages
                          </span>
                          <span className="font-mono text-lg font-semibold tabular-nums text-foreground">
                            {documentProfile.total_chunks.toLocaleString("en-US")}
                          </span>
                        </div>
                        <div className="flex flex-col gap-0.5">
                          <span className="text-[11px] uppercase tracking-wider text-muted-foreground">
                            Tables
                          </span>
                          <span className="font-mono text-lg font-semibold tabular-nums text-foreground">
                            {documentProfile.total_tables.toLocaleString("en-US")}
                          </span>
                        </div>
                      </div>
                    </CardContent>
                  </Card>
                </div>
              );
            })()}
          </div>
        )}

        {/* ── Row 3: Tabbed Data Table (Gray Header + Pure Black Rows) ──────── */}
        <Tabs
          value={tableTab}
          onValueChange={(v) => setTableTab(v as "filings" | "toc" | "runs")}
          className="flex flex-col gap-5"
        >
          <div className="flex flex-wrap items-center justify-between gap-3">
            <TabsList className="h-10 shrink-0 bg-muted p-1">
              <TabsTrigger value="filings" className="gap-2 px-3.5 text-sm">
                Documents
                <Badge
                  variant="secondary"
                  className="tabular-nums h-5 rounded-full px-1.5 font-mono text-[11px]"
                >
                  {documents.length}
                </Badge>
              </TabsTrigger>
              <TabsTrigger value="toc" className="gap-2 px-3.5 text-sm">
                Document Sections
                <Badge
                  variant="secondary"
                  className="tabular-nums h-5 rounded-full px-1.5 font-mono text-[11px]"
                >
                  {activeTocNodes.length}
                </Badge>
              </TabsTrigger>
              <TabsTrigger value="runs" className="gap-2 px-3.5 text-sm">
                Recent Audit Runs
                <Badge
                  variant="secondary"
                  className="tabular-nums h-5 rounded-full px-1.5 font-mono text-[11px]"
                >
                  {auditLogs.length}
                </Badge>
              </TabsTrigger>
            </TabsList>

            <div className="flex flex-wrap items-center gap-2 sm:flex-nowrap">
              <div className="relative w-56">
                <IconSearch
                  className="pointer-events-none absolute top-1/2 left-3 size-4 -translate-y-1/2 text-muted-foreground"
                  stroke={1.75}
                />
                <Input
                  value={tableSearch}
                  onChange={(e) => setTableSearch(e.target.value)}
                  placeholder="Filter table..."
                  aria-label="Filter overview table"
                  className={`h-9 bg-background pl-9 text-sm ${tableSearch ? "pr-8" : ""}`}
                />
                {tableSearch && (
                  <button
                    type="button"
                    aria-label="Clear search"
                    onClick={() => setTableSearch("")}
                    className="absolute top-1/2 right-2 -translate-y-1/2 cursor-pointer rounded p-0.5 text-muted-foreground transition-colors hover:bg-muted hover:text-foreground"
                  >
                    <IconX className="size-3.5" stroke={2} />
                  </button>
                )}
              </div>

              {tableTab === "filings" && (
                <DropdownMenu>
                  <DropdownMenuTrigger asChild>
                    <Button variant="outline" size="sm" className="h-9 gap-2 px-3 text-sm">
                      <IconLayoutColumns className="size-4" stroke={1.75} />
                      Customize Columns
                    </Button>
                  </DropdownMenuTrigger>
                  <DropdownMenuContent align="end" className="w-48">
                    <DropdownMenuCheckboxItem
                      checked={showYearCol}
                      onCheckedChange={(v) => setShowYearCol(Boolean(v))}
                    >
                      Year
                    </DropdownMenuCheckboxItem>
                    <DropdownMenuCheckboxItem
                      checked={showPagesCol}
                      onCheckedChange={(v) => setShowPagesCol(Boolean(v))}
                    >
                      Page Count
                    </DropdownMenuCheckboxItem>
                  </DropdownMenuContent>
                </DropdownMenu>
              )}

              <Button
                variant="outline"
                size="sm"
                className="h-9 gap-2 px-3.5 text-sm"
                onClick={onOpenUpload}
              >
                <IconPlus className="size-4" stroke={2} />
                Upload PDF
              </Button>
            </div>
          </div>

          {/* Tab 1: Documents */}
          <TabsContent value="filings" className="m-0">
            <div className="overflow-hidden rounded-xl border border-border bg-background">
              <Table>
                <TableHeader>
                  <TableRow className="hover:bg-transparent">
                    <TableHead className="pl-5">Document</TableHead>
                    <TableHead>Category</TableHead>
                    <TableHead>Status</TableHead>
                    {showYearCol && <TableHead>Year</TableHead>}
                    {showPagesCol && <TableHead className="text-right">Pages</TableHead>}
                    <TableHead className="w-12 pr-4 text-right" />
                  </TableRow>
                </TableHeader>
                <TableBody>
                  {filteredDocs.length === 0 ? (
                    <TableRow>
                      <TableCell
                        colSpan={4 + (showYearCol ? 1 : 0) + (showPagesCol ? 1 : 0)}
                        className="py-10 text-center text-sm text-muted-foreground"
                      >
                        No documents match &ldquo;{tableSearch}&rdquo;.
                      </TableCell>
                    </TableRow>
                  ) : (
                    filteredDocs.map((doc) => {
                      const ov = docOverrides[doc.doc_id];
                      const title = ov?.displayName || doc.display_name || doc.filename;
                      const year = ov?.fiscalYear ?? doc.fiscal_year;
                      const type = ov?.docType ?? doc.doc_type;
                      return (
                        <TableRow
                          key={doc.doc_id}
                          className="cursor-pointer"
                          onClick={() => onOpenFiling(doc)}
                        >
                          <TableCell className="pl-5 font-medium text-foreground">
                            <div className="flex items-center gap-3">
                              <IconFileText
                                className="size-4 shrink-0 text-muted-foreground"
                                stroke={1.75}
                              />
                              <div className="flex min-w-0 flex-col">
                                <span className="truncate text-sm">{title}</span>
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
                              {formatDocCategory(type)}
                            </Badge>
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
                          {showYearCol && (
                            <TableCell className="tabular-nums font-mono text-sm text-muted-foreground">
                              {year > 0 ? year : "—"}
                            </TableCell>
                          )}
                          {showPagesCol && (
                            <TableCell className="tabular-nums text-right font-mono text-sm text-muted-foreground">
                              {doc.page_count}
                            </TableCell>
                          )}
                          <TableCell
                            className="pr-4 text-right"
                            onClick={(e) => e.stopPropagation()}
                          >
                            <DropdownMenu>
                              <DropdownMenuTrigger asChild>
                                <Button
                                  variant="ghost"
                                  size="icon-sm"
                                  aria-label={`Actions for ${title}`}
                                >
                                  <IconDotsVertical
                                    className="size-4 text-muted-foreground"
                                    stroke={1.75}
                                  />
                                </Button>
                              </DropdownMenuTrigger>
                              <DropdownMenuContent align="end" className="w-52">
                                <DropdownMenuGroup>
                                  {onViewPdf && (
                                    <DropdownMenuItem onClick={() => onViewPdf(doc)}>
                                      <IconEye className="size-4" stroke={1.75} />
                                      View PDF
                                    </DropdownMenuItem>
                                  )}
                                  <DropdownMenuItem onClick={() => onOpenFiling(doc)}>
                                    <IconFileSearch className="size-4" stroke={1.75} />
                                    Inspect in Filings
                                  </DropdownMenuItem>
                                  <DropdownMenuItem onClick={() => onRenameFiling(doc)}>
                                    <IconPencil className="size-4" stroke={1.75} />
                                    Rename / edit details
                                  </DropdownMenuItem>
                                  <DropdownMenuItem
                                    onClick={() =>
                                      onAskWorkspace(
                                        `Summarize key verified facts in ${title}`,
                                        [doc.doc_id],
                                      )
                                    }
                                  >
                                    <IconSparkles className="size-4" stroke={1.75} />
                                    Ask about this PDF
                                  </DropdownMenuItem>
                                </DropdownMenuGroup>
                                <DropdownMenuSeparator />
                                <DropdownMenuGroup>
                                  <DropdownMenuItem
                                    variant="destructive"
                                    onClick={() => onDeleteFiling(doc.doc_id)}
                                  >
                                    <IconTrash className="size-4" stroke={1.75} />
                                    {backendOnline ? "Delete document" : "Remove from workspace"}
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
          </TabsContent>

          {/* Tab 2: Document Sections */}
          <TabsContent value="toc" className="m-0">
            <div className="overflow-hidden rounded-xl border border-border bg-background">
              <Table>
                <TableHeader>
                  <TableRow className="hover:bg-transparent">
                    <TableHead className="pl-5">Section</TableHead>
                    <TableHead>Group</TableHead>
                    <TableHead>Source Type</TableHead>
                    <TableHead className="text-right">Page</TableHead>
                    <TableHead className="pr-5 text-right">Passages</TableHead>
                  </TableRow>
                </TableHeader>
                <TableBody>
                  {filteredToc.length === 0 ? (
                    <TableRow>
                      <TableCell
                        colSpan={5}
                        className="py-10 text-center text-sm text-muted-foreground"
                      >
                        No document sections detected yet.
                      </TableCell>
                    </TableRow>
                  ) : (
                    filteredToc.map((node) => (
                      <TableRow
                        key={node.id}
                        onClick={() => onInspectCitation(node.citation, `toc-${node.id}`)}
                        className="cursor-pointer"
                      >
                        <TableCell className="pl-5 text-sm font-medium text-foreground">
                          {node.title}
                        </TableCell>
                        <TableCell>
                          <Badge
                            variant="outline"
                            className="rounded-md px-2 py-0.5 text-xs font-normal text-muted-foreground"
                          >
                            {node.sectionType}
                          </Badge>
                        </TableCell>
                        <TableCell>
                          <Badge
                            variant="outline"
                            className="gap-1.5 rounded-full px-2.5 py-0.5 text-xs font-normal text-foreground"
                          >
                            <span
                              className={`size-2 rounded-full ${
                                node.status === "Chart VLM"
                                  ? "bg-amber-400"
                                  : "bg-emerald-400"
                              }`}
                            />
                            {node.status}
                          </Badge>
                        </TableCell>
                        <TableCell className="tabular-nums text-right font-mono text-sm text-muted-foreground">
                          p. {node.page}
                        </TableCell>
                        <TableCell className="tabular-nums pr-5 text-right font-mono text-sm text-muted-foreground">
                          {node.chunks}
                        </TableCell>
                      </TableRow>
                    ))
                  )}
                </TableBody>
              </Table>
            </div>
          </TabsContent>

          {/* Tab 3: Recent Audit Runs */}
          <TabsContent value="runs" className="m-0">
            <div className="overflow-hidden rounded-xl border border-border bg-background">
              <Table>
                <TableHeader>
                  <TableRow className="hover:bg-transparent">
                    <TableHead className="pl-5">Question Asked</TableHead>
                    <TableHead>Result</TableHead>
                    <TableHead>Mode</TableHead>
                    <TableHead className="text-right">Citations</TableHead>
                    <TableHead className="pr-5 text-right">Time</TableHead>
                  </TableRow>
                </TableHeader>
                <TableBody>
                  {filteredRuns.length === 0 ? (
                    <TableRow>
                      <TableCell
                        colSpan={5}
                        className="py-10 text-center text-sm text-muted-foreground"
                      >
                        No questions logged in this workspace yet.
                      </TableCell>
                    </TableRow>
                  ) : (
                    filteredRuns.map((entry) => (
                      <TableRow
                        key={entry.runId}
                        onClick={() => onOpenAuditRun(entry)}
                        className="cursor-pointer"
                      >
                        <TableCell className="max-w-[400px] pl-5">
                          <div className="truncate text-sm font-medium text-foreground">
                            {entry.question}
                          </div>
                          <div className="font-mono text-xs text-muted-foreground">
                            {entry.timestamp}
                          </div>
                        </TableCell>
                        <TableCell>
                          {entry.response.verdict === "VERIFIED" ? (
                            <Badge
                              variant="outline"
                              className="gap-1.5 rounded-full border-emerald-500/25 bg-emerald-500/10 px-2.5 py-0.5 text-xs font-medium text-emerald-700 dark:text-emerald-400"
                            >
                              <IconCircleCheckFilled className="size-3.5" />
                              Verified
                            </Badge>
                          ) : (
                            <Badge
                              variant="outline"
                              className="gap-1.5 rounded-full border-amber-500/25 bg-amber-500/10 px-2.5 py-0.5 text-xs font-medium text-amber-700 dark:text-amber-400"
                            >
                              <IconAlertTriangle className="size-3.5" stroke={2} />
                              Abstained
                            </Badge>
                          )}
                        </TableCell>
                        <TableCell>
                          <Badge
                            variant="outline"
                            className="font-mono text-xs font-normal text-muted-foreground"
                          >
                            {entry.response.metrics.query_route}
                          </Badge>
                        </TableCell>
                        <TableCell className="tabular-nums text-right font-mono text-sm text-muted-foreground">
                          {entry.response.citations.length}
                        </TableCell>
                        <TableCell className="tabular-nums pr-5 text-right font-mono text-sm text-muted-foreground">
                          {formatLatency(entry.response.metrics.latency_ms)}
                        </TableCell>
                      </TableRow>
                    ))
                  )}
                </TableBody>
              </Table>
            </div>
          </TabsContent>
        </Tabs>
      </div>

      {/* ── Centered Blurred-Backdrop Fiscal Year Snapshot Modal ── */}
      <Dialog
        open={Boolean(selectedChartPoint)}
        onOpenChange={(open) => {
          if (!open) setSelectedPeriod(null);
        }}
      >
        <DialogContent
          overlayClassName="bg-black/50 dark:bg-black/75 supports-backdrop-filter:backdrop-blur-md"
          className="gap-0 overflow-hidden border border-border bg-background p-0 text-foreground shadow-2xl sm:max-w-2xl"
        >
          {selectedChartPoint && (() => {
            const fyLabel = formatFiscalPeriodLabel(selectedChartPoint.period);
            const selectedIdx = activeChartSeries.findIndex(
              (pt) => pt.period === selectedChartPoint.period,
            );
            const prevPeriodPoint =
              selectedIdx > 0 ? activeChartSeries[selectedIdx - 1] : null;
            const nextPeriodPoint =
              selectedIdx >= 0 && selectedIdx < activeChartSeries.length - 1
                ? activeChartSeries[selectedIdx + 1]
                : null;
            const maxRevenue = Math.max(
              ...activeChartSeries.map((pt) =>
                pt.revenue !== null && Number.isFinite(pt.revenue) ? Math.abs(pt.revenue) : 0,
              ),
              1,
            );
            const revDelta = formatPctDelta(
              selectedChartPoint.revenue,
              priorChartPoint ? priorChartPoint.revenue : null,
              priorChartPoint?.period ?? "",
            );
            const netDelta = formatPctDelta(
              selectedChartPoint.netIncome,
              priorChartPoint ? priorChartPoint.netIncome : null,
              priorChartPoint?.period ?? "",
            );
            const marginLabel = isFiniteNumber(selectedChartPoint.grossMarginPct)
              ? "Gross Margin"
              : isFiniteNumber(selectedChartPoint.operatingMarginPct)
                ? "Operating Margin"
                : isFiniteNumber(selectedChartPoint.netMarginPct)
                  ? "Net Margin"
                  : "Gross Margin";
            const marginValue = isFiniteNumber(selectedChartPoint.grossMarginPct)
              ? selectedChartPoint.grossMarginPct
              : isFiniteNumber(selectedChartPoint.operatingMarginPct)
                ? selectedChartPoint.operatingMarginPct
                : isFiniteNumber(selectedChartPoint.netMarginPct)
                  ? selectedChartPoint.netMarginPct
                  : null;
            const priorMarginValue = isFiniteNumber(selectedChartPoint.grossMarginPct)
              ? priorChartPoint?.grossMarginPct ?? null
              : isFiniteNumber(selectedChartPoint.operatingMarginPct)
                ? priorChartPoint?.operatingMarginPct ?? null
                : isFiniteNumber(selectedChartPoint.netMarginPct)
                  ? priorChartPoint?.netMarginPct ?? null
                  : null;
            const marginDelta = formatMarginDelta(
              marginValue,
              priorMarginValue,
              priorChartPoint?.period ?? "",
            );
            const subjectLabel =
              selectedChartPoint.citation?.company &&
              selectedChartPoint.citation.company !== "Default Workspace"
                ? selectedChartPoint.citation.company
                : selectedDocDisplayName || workspace?.name || "this filing";
            const metricSummaryParts: string[] = [];
            if (isFiniteNumber(selectedChartPoint.revenue)) {
              metricSummaryParts.push(`Total Revenue (${formatMillionsValue(selectedChartPoint.revenue)})`);
            }
            if (isFiniteNumber(selectedChartPoint.netIncome)) {
              metricSummaryParts.push(`Net Income (${formatMillionsValue(selectedChartPoint.netIncome)})`);
            }
            if (marginValue !== null) {
              metricSummaryParts.push(`${marginLabel} (${marginValue.toFixed(1)}%)`);
            }
            const metricClause =
              metricSummaryParts.length > 0
                ? ` — covering ${metricSummaryParts.join(", ")},`
                : "";
            const chatContextPrompt = `Walk me through ${subjectLabel}'s ${fyLabel} financial performance in detail${metricClause} plus the key drivers and risks cited in the filing.`;
            const scopedDocId = selectedChartPoint.citation?.doc_id;

            return (
              <>
                <DialogHeader className="gap-3 border-b border-border bg-muted/40 dark:bg-[#151519] px-6 py-5 pr-12">
                  <div className="flex flex-wrap items-center gap-2">
                    <Badge
                      variant="outline"
                      className="border-emerald-500/30 bg-emerald-500/10 px-2 py-0.5 text-[11px] font-medium text-emerald-700 dark:text-emerald-300"
                    >
                      Audited snapshot
                    </Badge>
                    <Badge
                      variant="outline"
                      className="border-border bg-muted/60 font-mono text-[11px] text-muted-foreground"
                    >
                      {selectedChartPoint.sourceLabel}
                    </Badge>
                  </div>

                  <div className="flex flex-col gap-1">
                    <DialogTitle className="text-xl font-semibold tracking-tight text-foreground">
                      {fyLabel} Audited Breakdown
                    </DialogTitle>
                    <DialogDescription className="text-xs text-muted-foreground">
                      Exact audited figures extracted from{" "}
                      {selectedChartPoint.citation?.filename ??
                        selectedChartPoint.sourceLabel}
                      . Switch periods below or transfer this snapshot straight into Audit Chat.
                    </DialogDescription>
                  </div>

                  {activeChartSeries.length > 1 && (
                    <div
                      className="flex flex-wrap items-center gap-1.5 pt-1"
                      role="group"
                      aria-label="Switch fiscal year in snapshot"
                    >
                      <Button
                        type="button"
                        size="icon-sm"
                        variant="ghost"
                        aria-label="Previous fiscal year"
                        disabled={!prevPeriodPoint}
                        onClick={() => {
                          if (prevPeriodPoint) setSelectedPeriod(prevPeriodPoint.period);
                        }}
                        className="size-7 text-muted-foreground hover:text-foreground disabled:opacity-35"
                      >
                        <IconChevronLeft className="size-4" stroke={1.8} />
                      </Button>

                      {activeChartSeries.map((pt) => {
                        const active = pt.period === selectedChartPoint.period;
                        return (
                          <button
                            key={pt.period}
                            type="button"
                            onClick={() => setSelectedPeriod(pt.period)}
                            aria-pressed={active}
                            className={`h-7 cursor-pointer rounded-md px-2.5 font-mono text-xs tabular-nums transition-colors ${
                              active
                                ? "bg-primary font-semibold text-primary-foreground"
                                : "border border-border bg-background font-medium text-muted-foreground hover:bg-accent hover:text-foreground"
                            }`}
                          >
                            {formatFiscalPeriodLabel(pt.period)}
                          </button>
                        );
                      })}

                      <Button
                        type="button"
                        size="icon-sm"
                        variant="ghost"
                        aria-label="Next fiscal year"
                        disabled={!nextPeriodPoint}
                        onClick={() => {
                          if (nextPeriodPoint) setSelectedPeriod(nextPeriodPoint.period);
                        }}
                        className="size-7 text-muted-foreground hover:text-foreground disabled:opacity-35"
                      >
                        <IconChevronRight className="size-4" stroke={1.8} />
                      </Button>
                    </div>
                  )}
                </DialogHeader>

                <div className="flex flex-col gap-5 px-6 py-5">
                  {/* 3 Audited Metric Cards */}
                  <div className="grid grid-cols-1 gap-3 sm:grid-cols-3">
                    <div className="flex flex-col gap-1.5 rounded-xl border border-border bg-card p-4">
                      <span className="text-[11px] font-medium uppercase tracking-wider text-muted-foreground">
                        Total Revenue
                      </span>
                      <span className="font-mono text-xl font-semibold tabular-nums text-foreground">
                        {formatMillionsValue(selectedChartPoint.revenue)}
                      </span>
                      <span
                        className={`text-xs font-medium ${
                          revDelta.startsWith("+")
                            ? "text-emerald-700 dark:text-emerald-400"
                            : revDelta.startsWith("-")
                              ? "text-rose-600 dark:text-rose-400"
                              : "text-muted-foreground"
                        }`}
                      >
                        {revDelta}
                      </span>
                    </div>

                    <div className="flex flex-col gap-1.5 rounded-xl border border-border bg-card p-4">
                      <span className="text-[11px] font-medium uppercase tracking-wider text-muted-foreground">
                        Net Income
                      </span>
                      <span className="font-mono text-xl font-semibold tabular-nums text-foreground">
                        {formatMillionsValue(selectedChartPoint.netIncome)}
                      </span>
                      <span
                        className={`text-xs font-medium ${
                          netDelta.startsWith("+")
                            ? "text-emerald-700 dark:text-emerald-400"
                            : netDelta.startsWith("-")
                              ? "text-rose-600 dark:text-rose-400"
                              : "text-muted-foreground"
                        }`}
                      >
                        {netDelta}
                      </span>
                    </div>

                    <div className="flex flex-col gap-1.5 rounded-xl border border-border bg-card p-4">
                      <span className="text-[11px] font-medium uppercase tracking-wider text-muted-foreground">
                        {marginLabel}
                      </span>
                      <span className="font-mono text-xl font-semibold tabular-nums text-foreground">
                        {marginValue !== null ? `${marginValue.toFixed(1)}%` : "—"}
                      </span>
                      <span
                        className={`text-xs font-medium ${
                          marginDelta.startsWith("+")
                            ? "text-emerald-700 dark:text-emerald-400"
                            : marginDelta.startsWith("-")
                              ? "text-rose-600 dark:text-rose-400"
                              : "text-muted-foreground"
                        }`}
                      >
                        {marginDelta}
                      </span>
                    </div>
                  </div>

                  {/* Multi-year Revenue Comparison Strip */}
                  {activeChartSeries.length > 1 && (
                    <div className="flex flex-col gap-2.5 rounded-xl border border-border bg-muted/30 dark:bg-[#131317] p-4">
                      <div className="flex items-center justify-between text-xs">
                        <span className="font-medium text-foreground">
                          Indexed timeline comparison
                        </span>
                        <span className="font-mono text-[11px] text-muted-foreground">
                          Total Revenue ($M)
                        </span>
                      </div>
                      <div className="flex flex-col gap-2">
                        {activeChartSeries.map((pt) => {
                          const active = pt.period === selectedChartPoint.period;
                          const pctWidth =
                            pt.revenue !== null && Number.isFinite(pt.revenue)
                              ? Math.max(6, Math.round((Math.abs(pt.revenue) / maxRevenue) * 100))
                              : 0;
                          return (
                            <button
                              key={pt.period}
                              type="button"
                              onClick={() => setSelectedPeriod(pt.period)}
                              className={`group flex w-full cursor-pointer items-center gap-3 rounded-lg px-2 py-1 text-left transition-colors ${
                                active ? "bg-muted/70" : "hover:bg-muted/40"
                              }`}
                            >
                              <span
                                className={`w-14 shrink-0 font-mono text-xs tabular-nums ${
                                  active
                                    ? "font-semibold text-foreground"
                                    : "text-muted-foreground group-hover:text-foreground"
                                }`}
                              >
                                {formatFiscalPeriodLabel(pt.period)}
                              </span>
                              <div className="h-2 flex-1 overflow-hidden rounded-full bg-muted">
                                <div
                                  className={`h-full rounded-full transition-all duration-300 ${
                                    active ? "bg-foreground" : "bg-muted-foreground/40"
                                  }`}
                                  style={{ width: `${pctWidth}%` }}
                                />
                              </div>
                              <span
                                className={`w-24 shrink-0 text-right font-mono text-xs tabular-nums ${
                                  active ? "font-semibold text-foreground" : "text-muted-foreground"
                                }`}
                              >
                                {formatMillionsValue(pt.revenue)}
                              </span>
                            </button>
                          );
                        })}
                      </div>
                    </div>
                  )}

                  {/* Audited Filing Source Context */}
                  {selectedChartPoint.citation && (
                    <div className="flex flex-col gap-1.5 rounded-xl border border-border bg-muted/30 dark:bg-[#131317] px-4 py-3">
                      <div className="flex flex-wrap items-center justify-between gap-2 text-xs">
                        <span className="font-medium text-foreground">
                          {selectedChartPoint.citation.section || "Audited Financial Table"}
                        </span>
                        <span className="font-mono text-[11px] text-muted-foreground">
                          PDF p. {selectedChartPoint.citation.page} ·{" "}
                          {selectedChartPoint.citation.source_type === "table"
                            ? "Audited table"
                            : "Filing text"}
                        </span>
                      </div>
                      {selectedChartPoint.citation.quote && (
                        <p className="m-0 line-clamp-2 font-mono text-[11px] leading-relaxed text-muted-foreground">
                          &ldquo;{selectedChartPoint.citation.quote}&rdquo;
                        </p>
                      )}
                    </div>
                  )}
                </div>

                <div className="flex flex-wrap items-center justify-between gap-3 border-t border-border bg-muted/40 dark:bg-[#151519] px-6 py-4">
                  {selectedChartPoint.citation ? (
                    <Button
                      type="button"
                      variant="outline"
                      className="h-9 gap-2 border-border bg-background text-xs font-medium text-foreground hover:bg-accent"
                      onClick={() => {
                        const cit = selectedChartPoint.citation!;
                        const period = selectedChartPoint.period;
                        setSelectedPeriod(null);
                        onInspectCitation(cit, `chart-${period}`);
                      }}
                    >
                      <IconFileSearch className="size-4" stroke={1.75} />
                      Inspect PDF proof
                    </Button>
                  ) : (
                    <span className="text-xs text-muted-foreground">
                      Audited overview snapshot
                    </span>
                  )}

                  <Button
                    type="button"
                    className="h-9 gap-2 bg-primary px-4 text-xs font-semibold text-primary-foreground hover:bg-primary/90"
                    onClick={() => {
                      setSelectedPeriod(null);
                      if (scopedDocId) {
                        onAskWorkspace(chatContextPrompt, [scopedDocId]);
                      } else {
                        onAskWorkspace(chatContextPrompt);
                      }
                    }}
                  >
                    <IconMessageCircleSpark className="size-4" stroke={1.8} />
                    Continue in Audit Chat
                    <IconArrowRight className="size-3.5" stroke={2} />
                  </Button>
                </div>
              </>
            );
          })()}
        </DialogContent>
      </Dialog>
    </div>
  );
}
