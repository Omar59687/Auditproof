"use client";

import React, { useMemo, useState } from "react";
import ReactMarkdown, { defaultUrlTransform, type Components } from "react-markdown";
import remarkGfm from "remark-gfm";
import {
  AlertTriangle,
  BarChart2,
  Check,
  ChevronDown,
  ChevronUp,
  Copy,
  Download,
  FileText,
  ShieldAlert,
  ShieldCheck,
  X,
} from "lucide-react";
import type { AuditLogFormat, Citation, MathStep, QueryResponse } from "@/lib/api-types";
import type { RunOrigin } from "@/lib/workspace-types";
import { parseAnswerSegments } from "@/lib/api-client";
import { detectTextDirection, hasRtlCharacters, type TextDirection } from "@/lib/bidi";
import { AuditProofMark } from "./audit-brand-icon";
import { MermaidDiagram } from "./mermaid-diagram";

interface AuditMessageProps {
  response: QueryResponse;
  origin?: RunOrigin;
  selectedCitationKey: string | null;
  onSelectCitation: (runId: string, citation: Citation, origin: RunOrigin) => void;
  onExportAuditLog: (runId: string, format: AuditLogFormat, origin: RunOrigin) => void;
  isScoped?: boolean;
  onRetryAllPdfs?: () => void;
}

const MAX_TOOLTIP_QUOTES = 3;

const CHECK_LABELS: Record<string, string> = {
  citation_existence: "Citation existence",
  numeric_grounding: "Numeric grounding",
  claim_support: "Claim support",
  evidence_coverage: "Evidence coverage",
  chart_corroboration: "Chart corroboration",
};

function formatCheckLabel(checkName: string): string {
  const mapped = CHECK_LABELS[checkName];
  if (mapped) return mapped;
  const spaced = checkName.replace(/_/g, " ").trim();
  return spaced ? spaced.charAt(0).toUpperCase() + spaced.slice(1) : checkName;
}

function formatLatency(latencyMs: number): string {
  if (!Number.isFinite(latencyMs) || latencyMs < 0) return `${latencyMs} ms`;
  if (latencyMs >= 1000) {
    return `${(latencyMs / 1000).toFixed(1)} s`;
  }
  return `${Math.round(latencyMs)} ms`;
}

function truncateStem(stem: string, maxLen = 24): string {
  if (stem.length <= maxLen) return stem;
  return `${stem.slice(0, maxLen - 1).trimEnd()}…`;
}

function formatShortCompany(company: string): string {
  const cleaned = company.trim();
  if (!cleaned) return "";
  return cleaned.split(/\s+/)[0].replace(/[.,]+$/, "");
}

function formatCitationChipLabel(citation: Citation, includeCompany = false): string {
  const fn = citation.filename;
  const is10K =
    /10[-_ ]?k(?:[^a-z0-9]|$)/i.test(fn) || /10[-_ ]?q4(?:[^a-z0-9]|$)/i.test(fn);
  const is10Q = !is10K && /10[-_ ]?q[1-3]?(?:[^a-z0-9]|$)/i.test(fn);

  let docLabel: string;
  if (is10K && citation.fiscal_year > 0) {
    docLabel = `${citation.fiscal_year} 10-K`;
  } else if (is10Q && citation.fiscal_year > 0) {
    docLabel = `${citation.fiscal_year} 10-Q`;
  } else if (is10K) {
    docLabel = "10-K";
  } else if (is10Q) {
    docLabel = "10-Q";
  } else {
    docLabel = truncateStem(fn.replace(/\.pdf$/i, ""));
  }

  const companyPrefix =
    includeCompany && citation.company.trim()
      ? `${formatShortCompany(citation.company)} · `
      : "";
  return `${companyPrefix}${docLabel} · p. ${citation.page}`;
}

function formatSourceKindLabel(sourceType: Citation["source_type"]): string {
  switch (sourceType) {
    case "table":
      return "Audited table";
    case "text":
      return "Filing text";
    case "ocr":
      return "Local OCR";
    case "chart_vlm":
      return "Chart · Inferred";
  }
}

function formatMathResult(value: number): string {
  if (!Number.isFinite(value)) return String(value);
  const asStr = String(value);
  const dotIdx = asStr.indexOf(".");
  if (dotIdx === -1) return asStr;
  const decimalPart = asStr.slice(dotIdx + 1);
  if (decimalPart.length <= 4 && !/[eE]/.test(asStr)) {
    return asStr;
  }
  const rounded = Number(value.toFixed(4));
  if (value !== 0 && rounded === 0) {
    return asStr;
  }
  return rounded.toString();
}

function formatExactMathSummary(step: MathStep): string {
  const unitSuffix = step.unit ? ` ${step.unit}` : "";
  return `${step.expression} = ${formatMathResult(step.result)}${unitSuffix}`;
}

function normalizeForDedup(value: string): string {
  return value.toLowerCase().replace(/\s+/g, " ").trim();
}

const FIGURE_REGEX_SOURCE =
  "(−?-?\\d+(?:,\\d{3})*(?:\\.\\d+)?%\\s*(?:year over year)?|[−+-]?\\$\\d+(?:,\\d{3})*(?:\\.\\d+)?(?:\\s*(?:million|billion|thousand))?)";

function renderFormattedText(content: string): React.ReactNode {
  const figureRegex = new RegExp(FIGURE_REGEX_SOURCE, "gi");
  const testRegex = new RegExp(`^${FIGURE_REGEX_SOURCE}$`, "i");
  const parts = content.split(figureRegex);
  return parts.map((part, idx) => {
    if (!part) return null;
    if (testRegex.test(part)) {
      return (
        <strong
          key={idx}
          dir="ltr"
          style={{ unicodeBidi: "isolate" }}
          className="inline-block tabular-nums font-semibold text-[var(--text-primary)] [unicode-bidi:isolate]"
        >
          {part}
        </strong>
      );
    }
    return <React.Fragment key={idx}>{part}</React.Fragment>;
  });
}

interface MarkdownNodeProps {
  href?: string;
  children?: React.ReactNode;
  node?: { tagName?: string };
}

function extractPlainText(node: React.ReactNode): string {
  if (typeof node === "string" || typeof node === "number") return String(node);
  if (!node || typeof node === "boolean") return "";
  if (Array.isArray(node)) return node.map(extractPlainText).join("");
  if (React.isValidElement<MarkdownNodeProps>(node)) {
    const href = node.props.href;
    if (
      typeof href === "string" &&
      (href.startsWith("#ap-cit-") || href.startsWith("#ap-missing-"))
    ) {
      return "";
    }
    if (node.props.node?.tagName === "code") {
      return "";
    }
    return extractPlainText(node.props.children);
  }
  return "";
}

function resolveNodeDirection(
  children: React.ReactNode,
  fallback: TextDirection,
): TextDirection {
  const plain = extractPlainText(children);
  if (!plain.trim()) return fallback;
  if (!hasRtlCharacters(plain) && !/[A-Za-z]/.test(plain)) {
    return fallback;
  }
  return detectTextDirection(plain);
}

function alignClassForDir(dir: TextDirection): string {
  return dir === "rtl" ? "text-right" : "text-left";
}

function highlightFinancialFigures(children: React.ReactNode): React.ReactNode {
  return React.Children.map(children, (child, idx) => {
    if (typeof child === "string") {
      return (
        <React.Fragment key={`fig-${idx}`}>
          {renderFormattedText(child)}
        </React.Fragment>
      );
    }
    return child;
  });
}

function groupCitationsByDocPage(citations: Citation[]): Citation[][] {
  const groups: Citation[][] = [];
  const byKey = new Map<string, Citation[]>();
  const seenIdsByKey = new Map<string, Set<string>>();
  for (const cit of citations) {
    const groupKey = `${cit.doc_id}::${cit.page}`;
    const existing = byKey.get(groupKey);
    if (existing) {
      const seen = seenIdsByKey.get(groupKey)!;
      if (!seen.has(cit.citation_id)) {
        seen.add(cit.citation_id);
        existing.push(cit);
      }
    } else {
      const list = [cit];
      byKey.set(groupKey, list);
      seenIdsByKey.set(groupKey, new Set([cit.citation_id]));
      groups.push(list);
    }
  }
  return groups;
}

type RenderSegment =
  | { type: "text"; content: string }
  | { type: "citation_group"; group: Citation[] }
  | { type: "missing_citation"; citationId: string };

function collapseAdjacentInlineCitations(
  segments: ReturnType<typeof parseAnswerSegments>,
): RenderSegment[] {
  const result: RenderSegment[] = [];
  let i = 0;
  while (i < segments.length) {
    const seg = segments[i];
    if (seg.type === "citation" && seg.citation) {
      const cluster: Citation[] = [seg.citation];
      let j = i + 1;
      while (j < segments.length) {
        const next = segments[j];
        if (next.type === "citation" && next.citation) {
          cluster.push(next.citation);
          j += 1;
          continue;
        }
        const after = j + 1 < segments.length ? segments[j + 1] : null;
        if (
          next.type === "text" &&
          /^[\s,;/]*$/.test(next.content) &&
          after !== null &&
          after.type === "citation" &&
          after.citation
        ) {
          j += 1;
          continue;
        }
        break;
      }
      for (const group of groupCitationsByDocPage(cluster)) {
        result.push({ type: "citation_group", group });
      }
      i = j;
      continue;
    }
    if (seg.type === "citation") {
      result.push({ type: "missing_citation", citationId: seg.citationId });
    } else {
      result.push({ type: "text", content: seg.content });
    }
    i += 1;
  }
  return result;
}

type AnswerBlock =
  | { type: "prose"; content: string }
  | { type: "code"; language: string; content: string };

function splitAnswerBlocks(answer: string): AnswerBlock[] {
  const blocks: AnswerBlock[] = [];
  const fenceRegex = /```([a-zA-Z0-9_-]*)\n?([\s\S]*?)```/g;
  let lastIndex = 0;
  let match: RegExpExecArray | null;
  while ((match = fenceRegex.exec(answer)) !== null) {
    if (match.index > lastIndex) {
      const prose = answer.slice(lastIndex, match.index).trim();
      if (prose) blocks.push({ type: "prose", content: prose });
    }
    const code = match[2].replace(/^\n+|\n+$/g, "");
    if (code) {
      blocks.push({ type: "code", language: match[1] || "text", content: code });
    }
    lastIndex = fenceRegex.lastIndex;
  }
  if (lastIndex < answer.length) {
    const trailing = answer.slice(lastIndex).trim();
    if (trailing) blocks.push({ type: "prose", content: trailing });
  }
  if (blocks.length === 0 && answer.trim()) {
    blocks.push({ type: "prose", content: answer });
  }
  return blocks;
}

function isMermaidCodeBlock(language: string, content: string): boolean {
  const lang = language.trim().toLowerCase();
  if (lang === "mermaid") return true;
  if (lang === "" || lang === "text" || lang === "diagram") {
    const firstLine = content.trimStart().split(/\r?\n/, 1)[0]?.trim() ?? "";
    return /^(?:flowchart|graph|sequenceDiagram|classDiagram|stateDiagram(?:-v2)?|erDiagram|mindmap|pie)\b/i.test(
      firstLine,
    );
  }
  return false;
}

function safeUrlTransform(url: string): string {
  if (url.startsWith("#ap-cit-") || url.startsWith("#ap-missing-")) {
    return url;
  }
  return defaultUrlTransform(url);
}

interface PreparedMarkdown {
  markdown: string;
  citationGroups: Map<string, Citation[]>;
  missingCitations: Map<string, string>;
}

function trimSpaceBeforeCitation(buffer: string): string {
  const match = buffer.match(/^(.*?)([ \t]+)$/);
  if (!match) return buffer;
  const before = match[1];
  if (!before) return buffer;
  const lastChar = before[before.length - 1];
  if (/[\n#|>*+\-]/.test(lastChar)) {
    return buffer;
  }
  return before;
}

function prepareMarkdownWithCitations(
  content: string,
  citations: Citation[],
): PreparedMarkdown {
  const citationGroups = new Map<string, Citation[]>();
  const missingCitations = new Map<string, string>();
  let citCounter = 0;
  let missingCounter = 0;

  // Keep inline code spans untouched so literal `[cit_1]` inside backticks stays code
  const inlineCodeParts = content.split(/(`[^`\n]*`)/g);
  let output = "";

  for (let pIdx = 0; pIdx < inlineCodeParts.length; pIdx += 1) {
    const part = inlineCodeParts[pIdx];
    if (!part) continue;
    if (pIdx % 2 === 1) {
      output += part;
      continue;
    }

    const segments = collapseAdjacentInlineCitations(
      parseAnswerSegments(part, citations),
    );
    let prevWasChip = false;

    for (const seg of segments) {
      if (seg.type === "text") {
        let text = seg.content;
        if (prevWasChip) {
          text = text.replace(/^[ \t]+([.,;:!?])/, "$1");
        }
        output += text;
        prevWasChip = false;
      } else if (seg.type === "citation_group") {
        if (!prevWasChip) {
          output = trimSpaceBeforeCitation(output);
        }
        const href = `#ap-cit-${citCounter++}`;
        citationGroups.set(href, seg.group);
        output += `[ap-cit](${href})`;
        prevWasChip = true;
      } else {
        if (!prevWasChip) {
          output = trimSpaceBeforeCitation(output);
        }
        const href = `#ap-missing-${missingCounter++}`;
        missingCitations.set(href, seg.citationId);
        output += `[ap-missing](${href})`;
        prevWasChip = true;
      }
    }
  }

  return { markdown: output, citationGroups, missingCitations };
}

function buildTooltipTitle(group: Citation[]): string {
  const primary = group[0];
  const isChart = group.some((cit) => cit.source_type === "chart_vlm");
  const displaySource = isChart
    ? group.find((cit) => cit.source_type === "chart_vlm") ?? primary
    : primary;
  const baseTitle = `${primary.filename} · p. ${primary.page} · ${formatSourceKindLabel(displaySource.source_type)} (${displaySource.confidence})`;
  const uniqueQuotes = Array.from(
    new Set(group.map((cit) => cit.quote.trim()).filter(Boolean)),
  );
  if (group.length > 1) {
    const visible = uniqueQuotes.slice(0, MAX_TOOLTIP_QUOTES);
    const remaining = uniqueQuotes.length - visible.length;
    if (visible.length > 0) {
      const extraLine = remaining > 0 ? `\n+${remaining} more` : "";
      return `${baseTitle} (${group.length} citations)\n${visible.join("\n—\n")}${extraLine}`;
    }
    return `${baseTitle} (${group.length} citations)`;
  }
  return baseTitle;
}

export function AuditMessage({
  response,
  origin = "live",
  selectedCitationKey,
  onSelectCitation,
  onExportAuditLog,
  isScoped = false,
  onRetryAllPdfs,
}: AuditMessageProps) {
  const [detailsOpen, setDetailsOpen] = useState(false);
  const [copiedStepId, setCopiedStepId] = useState<string | null>(null);

  const distinctCompanies = useMemo(
    () =>
      new Set(
        response.citations
          .map((c) => c.company.trim().toLowerCase())
          .filter(Boolean),
      ).size,
    [response.citations],
  );
  const includeCompanyInChip = distinctCompanies > 1;

  const isAbstained = response.verdict === "ABSTAINED";
  const abstentionText = (response.abstention_reason || response.answer || "").trim();

  const answerDir = useMemo(
    () => detectTextDirection(response.answer),
    [response.answer],
  );
  const abstentionDir = useMemo(
    () => detectTextDirection(abstentionText),
    [abstentionText],
  );

  const answerBlocks = useMemo(
    () => splitAnswerBlocks(response.answer),
    [response.answer],
  );

  const abstentionBlocks = useMemo(
    () => (isAbstained ? splitAnswerBlocks(abstentionText) : []),
    [isAbstained, abstentionText],
  );

  // Only count citations from prose blocks so citations inside fenced code/Mermaid
  // blocks are NOT hidden from the clickable unplaced citation bar.
  const inlineCitationIds = useMemo(() => {
    const ids = new Set<string>();
    const sourceBlocks = isAbstained ? abstentionBlocks : answerBlocks;
    for (const block of sourceBlocks) {
      if (block.type !== "prose") continue;
      for (const seg of parseAnswerSegments(block.content, response.citations)) {
        if (seg.type === "citation" && seg.citation) {
          ids.add(seg.citation.citation_id);
        }
      }
    }
    return ids;
  }, [isAbstained, abstentionBlocks, answerBlocks, response.citations]);

  const unplacedCitations = useMemo(
    () => response.citations.filter((c) => !inlineCitationIds.has(c.citation_id)),
    [response.citations, inlineCitationIds],
  );

  const groupedUnplacedCitations = useMemo(
    () => groupCitationsByDocPage(unplacedCitations),
    [unplacedCitations],
  );

  const uniqueFailedChecks = useMemo(() => {
    if (!isAbstained) return [];
    const normalizedAbstention = normalizeForDedup(abstentionText);
    return response.verification.checks.filter((check) => {
      if (check.passed) return false;
      const detail = check.detail.trim();
      if (!detail) return false;
      const normalizedDetail = normalizeForDedup(detail);
      if (!normalizedDetail) return false;
      return !normalizedAbstention.includes(normalizedDetail);
    });
  }, [isAbstained, abstentionText, response.verification.checks]);

  const primaryMath = response.math_trace[0] ?? null;
  const allMathVerified =
    response.math_trace.length > 0 &&
    response.math_trace.every((s) => s.sandbox_verified);

  const hasChartVlmCitation = response.citations.some(
    (c) => c.source_type === "chart_vlm",
  );
  const hasOtherInferredCitation = response.citations.some(
    (c) => c.source_type !== "chart_vlm" && c.confidence !== "EXTRACTED",
  );

  const passedChecksCount = response.verification.checks.filter((c) => c.passed).length;
  const effectiveQuestion = response.metrics?.effective_question?.trim() || "";

  async function handleCopyFormula(step: MathStep) {
    try {
      await navigator.clipboard.writeText(formatExactMathSummary(step));
      setCopiedStepId(step.step_id);
      window.setTimeout(() => {
        setCopiedStepId((prev) => (prev === step.step_id ? null : prev));
      }, 1500);
    } catch {
      // Ignore clipboard failures in restricted environments
    }
  }

  function renderCitationChip(
    group: Citation[],
    inline: boolean,
    keyOverride?: string,
  ) {
    const primary = group[0];
    const isSelected = group.some(
      (cit) => selectedCitationKey === `${response.run_id}:${cit.citation_id}`,
    );
    const isChart = group.some((cit) => cit.source_type === "chart_vlm");
    const displaySource = isChart
      ? group.find((cit) => cit.source_type === "chart_vlm") ?? primary
      : primary;
    const fullTitle = buildTooltipTitle(group);
    const chipLabel = formatCitationChipLabel(primary, includeCompanyInChip);
    const reactKey =
      keyOverride ??
      (inline
        ? `inline-${response.run_id}:${primary.citation_id}`
        : `list-${response.run_id}:${primary.doc_id}::${primary.page}`);

    return (
      <button
        key={reactKey}
        type="button"
        dir="ltr"
        style={{ unicodeBidi: "isolate" }}
        title={fullTitle}
        aria-label={
          group.length > 1
            ? `${chipLabel}, ${group.length} citations, ${primary.filename}, ${displaySource.confidence}`
            : `${chipLabel}, ${primary.filename}, ${displaySource.confidence}`
        }
        aria-pressed={isSelected}
        onClick={() => onSelectCitation(response.run_id, displaySource, origin)}
        className={`linear-transition inline-flex cursor-pointer items-center gap-1 rounded-md font-medium align-baseline [unicode-bidi:isolate] ${
          inline ? "ms-1 me-0.5 px-2 py-0.5 text-xs leading-[1.35]" : "h-7 px-2.5 text-xs"
        } ${
          isChart
            ? isSelected
              ? "bg-[var(--semantic-amber-surface)] text-[var(--text-primary)]"
              : "bg-[var(--semantic-amber-surface)]/75 text-[var(--semantic-amber-soft)] hover:bg-[var(--semantic-amber-surface)]"
            : isSelected
              ? "bg-[var(--accent-surface-hover)] text-[var(--text-primary)]"
              : "bg-[var(--accent-surface)] text-[var(--accent-ink)] hover:bg-[var(--accent-surface-hover)]"
        }`}
      >
        {isChart ? (
          <BarChart2 className="size-3 shrink-0" strokeWidth={1.6} aria-hidden="true" />
        ) : (
          <FileText className="size-3 shrink-0" strokeWidth={1.6} aria-hidden="true" />
        )}
        <span className="tabular-nums">{chipLabel}</span>
        {group.length > 1 && (
          <span
            aria-hidden="true"
            className="ml-0.5 rounded bg-black/[0.08] px-1 py-0.5 text-[10px] leading-none font-normal tabular-nums opacity-80 dark:bg-black/20"
          >
            ×{group.length}
          </span>
        )}
        {isChart && <span className="text-[11px] opacity-90">· Chart · Inferred</span>}
      </button>
    );
  }

  function renderMarkdownProse(
    content: string,
    blockKeyPrefix: string,
    compact = false,
    fallbackDir: TextDirection = answerDir,
  ) {
    const { markdown, citationGroups, missingCitations } = prepareMarkdownWithCitations(
      content,
      response.citations,
    );

    const hasDirectionalLetters =
      hasRtlCharacters(content) ||
      /[A-Za-z]/.test(content.replace(/\[cit_\d+\]/gi, "").replace(/https?:\/\/\S+/gi, "").replace(/`[^`\n]*`/g, ""));
    const blockDir = hasDirectionalLetters ? detectTextDirection(content) : fallbackDir;

    const proseTextClass = compact
      ? "text-sm leading-relaxed text-[var(--text-body)]"
      : "text-[15px] leading-[1.65] text-[var(--text-body)]";

    const figureTestRegex = new RegExp(`^${FIGURE_REGEX_SOURCE}$`, "i");

    const components: Components = {
      p: ({ children }) => {
        const dir = resolveNodeDirection(children, blockDir);
        return (
          <p dir={dir} className={`m-0 max-w-[68ch] ${proseTextClass} ${alignClassForDir(dir)}`}>
            {highlightFinancialFigures(children)}
          </p>
        );
      },
      h1: ({ children }) => {
        const dir = resolveNodeDirection(children, blockDir);
        return (
          <h1
            dir={dir}
            className={`m-0 mt-3 max-w-[68ch] text-lg font-semibold tracking-[-0.015em] text-[var(--text-primary)] first:mt-0 ${alignClassForDir(dir)}`}
          >
            {highlightFinancialFigures(children)}
          </h1>
        );
      },
      h2: ({ children }) => {
        const dir = resolveNodeDirection(children, blockDir);
        return (
          <h2
            dir={dir}
            className={`m-0 mt-2.5 max-w-[68ch] text-base font-semibold tracking-[-0.012em] text-[var(--text-primary)] first:mt-0 ${alignClassForDir(dir)}`}
          >
            {highlightFinancialFigures(children)}
          </h2>
        );
      },
      h3: ({ children }) => {
        const dir = resolveNodeDirection(children, blockDir);
        return (
          <h3
            dir={dir}
            className={`m-0 mt-2 max-w-[68ch] text-[15px] font-semibold tracking-[-0.01em] text-[var(--text-primary)] first:mt-0 ${alignClassForDir(dir)}`}
          >
            {highlightFinancialFigures(children)}
          </h3>
        );
      },
      h4: ({ children }) => {
        const dir = resolveNodeDirection(children, blockDir);
        return (
          <h4
            dir={dir}
            className={`m-0 mt-2 max-w-[68ch] text-sm font-semibold text-[var(--text-primary)] first:mt-0 ${alignClassForDir(dir)}`}
          >
            {highlightFinancialFigures(children)}
          </h4>
        );
      },
      ul: ({ children }) => {
        const dir = resolveNodeDirection(children, blockDir);
        return (
          <ul
            dir={dir}
            className={`m-0 max-w-[68ch] list-disc space-y-1.5 ps-5 marker:text-[var(--text-muted)] ${proseTextClass} ${alignClassForDir(dir)}`}
          >
            {children}
          </ul>
        );
      },
      ol: ({ children }) => {
        const dir = resolveNodeDirection(children, blockDir);
        return (
          <ol
            dir={dir}
            className={`m-0 max-w-[68ch] list-decimal space-y-1.5 ps-5 tabular-nums marker:text-[var(--text-muted)] ${proseTextClass} ${alignClassForDir(dir)}`}
          >
            {children}
          </ol>
        );
      },
      li: ({ children }) => {
        const dir = resolveNodeDirection(children, blockDir);
        return (
          <li dir={dir} className={`ps-0.5 ${alignClassForDir(dir)}`}>
            {highlightFinancialFigures(children)}
          </li>
        );
      },
      strong: ({ children }) => {
        const plain = typeof children === "string" ? children.trim() : "";
        const isFigure = plain !== "" && figureTestRegex.test(plain);
        return (
          <strong
            dir={isFigure ? "ltr" : undefined}
            style={isFigure ? { unicodeBidi: "isolate" } : undefined}
            className={`tabular-nums font-semibold text-[var(--text-primary)]${isFigure ? " inline-block [unicode-bidi:isolate]" : ""}`}
          >
            {children}
          </strong>
        );
      },
      em: ({ children }) => (
        <em className="italic text-[var(--text-secondary)]">{children}</em>
      ),
      blockquote: ({ children }) => {
        const dir = resolveNodeDirection(children, blockDir);
        return (
          <blockquote
            dir={dir}
            className={`m-0 max-w-[68ch] border-s-2 border-border ps-3.5 text-sm leading-relaxed text-[var(--text-secondary)] ${alignClassForDir(dir)}`}
          >
            {highlightFinancialFigures(children)}
          </blockquote>
        );
      },
      hr: () => <hr className="my-2 border-border" />,
      code: ({ children, className }) => {
        if (className) {
          return (
            <code
              dir="ltr"
              className={`font-mono text-xs text-left text-[var(--text-primary)] ${className}`}
            >
              {children}
            </code>
          );
        }
        return (
          <code
            dir="ltr"
            style={{ unicodeBidi: "isolate" }}
            className="inline-block rounded border border-border bg-muted/70 px-1.5 py-0.5 font-mono text-[12.5px] text-[var(--text-primary)] [unicode-bidi:isolate]"
          >
            {children}
          </code>
        );
      },
      table: ({ children }) => {
        const dir = resolveNodeDirection(children, blockDir);
        return (
          <div className="my-1 overflow-x-auto rounded-lg border border-border bg-card">
            <table dir={dir} className="w-full border-collapse text-start text-[13px] tabular-nums">
              {children}
            </table>
          </div>
        );
      },
      thead: ({ children }) => (
        <thead className="bg-muted/50 text-[11px] font-medium uppercase tracking-[0.04em] text-[var(--text-secondary)]">
          {children}
        </thead>
      ),
      tbody: ({ children }) => <tbody>{children}</tbody>,
      tr: ({ children }) => (
        <tr className="border-b border-border/80 last:border-b-0 even:bg-muted/20 hover:bg-muted/40">
          {children}
        </tr>
      ),
      th: ({ children }) => {
        const dir = resolveNodeDirection(children, blockDir);
        return (
          <th
            dir={dir}
            className="border-b border-border px-3 py-2 text-start font-medium whitespace-nowrap text-[var(--text-secondary)]"
          >
            {highlightFinancialFigures(children)}
          </th>
        );
      },
      td: ({ children }) => {
        const dir = resolveNodeDirection(children, blockDir);
        return (
          <td
            dir={dir}
            className="px-3 py-2 text-start align-top text-[var(--text-body)]"
          >
            {highlightFinancialFigures(children)}
          </td>
        );
      },
      a: ({ href, children }) => {
        if (href && href.startsWith("#ap-cit-")) {
          const group = citationGroups.get(href);
          if (group) {
            return renderCitationChip(group, true, `${blockKeyPrefix}-${href}`);
          }
          return null;
        }
        if (href && href.startsWith("#ap-missing-")) {
          const missingId = missingCitations.get(href);
          return (
            <span
              key={`${blockKeyPrefix}-${href}`}
              dir="ltr"
              style={{ unicodeBidi: "isolate" }}
              className="mx-0.5 inline-block font-mono text-xs text-[var(--text-muted)] [unicode-bidi:isolate]"
            >
              [{missingId ?? "cit"}]
            </span>
          );
        }
        return (
          <a
            href={href}
            target="_blank"
            rel="noopener noreferrer"
            className="text-[var(--text-primary)] underline decoration-border underline-offset-2 hover:decoration-foreground/70"
          >
            {children}
          </a>
        );
      },
    };

    return (
      <div
        dir={blockDir}
        className={`flex flex-col ${compact ? "gap-2" : "gap-2.5"} ${alignClassForDir(blockDir)}`}
      >
        <ReactMarkdown
          remarkPlugins={[remarkGfm]}
          urlTransform={safeUrlTransform}
          components={components}
        >
          {markdown}
        </ReactMarkdown>
      </div>
    );
  }

  function renderBlocks(
    blocks: AnswerBlock[],
    keyPrefix: string,
    compact = false,
    fallbackDir: TextDirection = answerDir,
  ) {
    return (
      <div
        dir={fallbackDir}
        className={`flex flex-col gap-3 ${alignClassForDir(fallbackDir)}`}
      >
        {blocks.map((block, bIdx) => {
          if (block.type === "code") {
            if (isMermaidCodeBlock(block.language, block.content)) {
              return (
                <div key={`${keyPrefix}-b${bIdx}`} dir="ltr" className="text-left">
                  <MermaidDiagram code={block.content} />
                </div>
              );
            }
            return (
              <pre
                key={`${keyPrefix}-b${bIdx}`}
                dir="ltr"
                className="m-0 overflow-x-auto rounded-xl border border-border bg-[var(--bg-elevated)] px-4 py-3 text-left font-mono text-xs leading-relaxed whitespace-pre text-[var(--text-primary)]"
              >
                <code dir="ltr">{block.content}</code>
              </pre>
            );
          }
          return (
            <React.Fragment key={`${keyPrefix}-b${bIdx}`}>
              {renderMarkdownProse(
                block.content,
                `${keyPrefix}-b${bIdx}`,
                compact,
                fallbackDir,
              )}
            </React.Fragment>
          );
        })}
      </div>
    );
  }

  return (
    <article
      className="flex flex-col gap-3"
      aria-label={`AuditProof ${response.verdict.toLowerCase()} response`}
    >
      {/* Quiet assistant identity */}
      <div className="flex items-center gap-2 text-xs font-medium text-[var(--text-muted)]">
        <AuditProofMark
          size={14}
          withTile={false}
          className="text-[var(--text-primary)]"
        />
        <span className="text-[var(--text-secondary)]">AuditProof</span>
        {origin === "demo" && <span>· Sample fixture</span>}
      </div>

      {/* Main Answer OR Calm Hard Abstention */}
      {isAbstained ? (
        <div
          className="flex flex-col gap-2.5 rounded-xl border border-[var(--border-solid)] bg-[var(--bg-elevated)] px-4 py-3.5"
          role="status"
          aria-live="polite"
        >
          <div className="flex items-center gap-2 text-xs">
            <span className="inline-flex items-center gap-1.5 font-medium text-[var(--semantic-amber-soft)]">
              <AlertTriangle className="size-3.5 shrink-0" strokeWidth={1.8} aria-hidden="true" />
              Abstained
            </span>
            <span className="text-[var(--text-muted)]">
              Not enough verified proof
            </span>
          </div>

          {renderBlocks(abstentionBlocks, `abs-${response.run_id}`, true, abstentionDir)}

          {groupedUnplacedCitations.length > 0 && (
            <div dir={abstentionDir} className="flex flex-wrap items-center gap-2 pt-0.5">
              {groupedUnplacedCitations.map((group, idx) =>
                renderCitationChip(
                  group,
                  false,
                  `abs-list-${response.run_id}:${group[0].doc_id}::${group[0].page}-${idx}`,
                ),
              )}
            </div>
          )}

          {uniqueFailedChecks.length > 0 && (
            <div className="flex flex-col gap-1 pt-0.5 text-xs text-[var(--text-muted)]">
              {uniqueFailedChecks.map((check) => (
                <p
                  key={`${check.stage}-${check.check_name}`}
                  className="m-0 leading-relaxed"
                >
                  {check.detail}
                </p>
              ))}
            </div>
          )}

          {isScoped && onRetryAllPdfs && (
            <div className="pt-0.5">
              <button
                type="button"
                onClick={onRetryAllPdfs}
                className="linear-transition inline-flex h-7 cursor-pointer items-center gap-1.5 rounded-md border border-[var(--border-solid)] bg-[var(--bg-control)] px-2.5 text-xs font-medium text-[var(--text-secondary)] hover:bg-[var(--bg-control-hover)] hover:text-[var(--text-primary)]"
              >
                Retry across all PDFs
              </button>
            </div>
          )}
        </div>
      ) : (
        <>
          {renderBlocks(answerBlocks, `ans-${response.run_id}`, false, answerDir)}

          {groupedUnplacedCitations.length > 0 && (
            <div dir={answerDir} className="flex flex-wrap items-center gap-2">
              {groupedUnplacedCitations.map((group, idx) =>
                renderCitationChip(
                  group,
                  false,
                  `list-${response.run_id}:${group[0].doc_id}::${group[0].page}-${idx}`,
                ),
              )}
            </div>
          )}

          {hasChartVlmCitation && (
            <div className="inline-flex items-center gap-1.5 text-xs text-[var(--semantic-amber-soft)]">
              <BarChart2 className="size-3.5 shrink-0" strokeWidth={1.7} aria-hidden="true" />
              <span>
                Chart · Inferred — visual estimate; verify against an audited table.
              </span>
            </div>
          )}

          {hasOtherInferredCitation && (
            <div className="inline-flex items-center gap-1.5 text-xs text-[var(--semantic-amber-soft)]">
              <AlertTriangle className="size-3.5 shrink-0" strokeWidth={1.7} aria-hidden="true" />
              <span>
                Contains inferred/ambiguous extraction — verify against primary table.
              </span>
            </div>
          )}
        </>
      )}

      {/* Compact Progressive Proof Bar (1 clean row by default; concise breakdown on expand) */}
      <div className="rounded-xl border border-border bg-[var(--bg-elevated)]">
        <button
          type="button"
          onClick={() => setDetailsOpen((prev) => !prev)}
          aria-expanded={detailsOpen}
          className="linear-transition flex w-full cursor-pointer items-center justify-between gap-3 rounded-xl px-3.5 py-2.5 text-left text-xs hover:bg-[var(--bg-elevated-hover)]"
        >
          <span className="flex min-w-0 items-center gap-2.5">
            {response.verdict === "VERIFIED" ? (
              <span className="inline-flex shrink-0 items-center gap-1.5 font-medium text-[var(--semantic-green-soft)]">
                <Check className="size-3.5" strokeWidth={2} aria-hidden="true" />
                Verified
              </span>
            ) : (
              <span className="inline-flex shrink-0 items-center gap-1.5 font-medium text-[var(--semantic-amber-soft)]">
                <AlertTriangle className="size-3.5" strokeWidth={1.8} aria-hidden="true" />
                Gate halted
              </span>
            )}

            {primaryMath ? (
              <span className="flex min-w-0 items-center gap-2">
                <code className="tabular-nums truncate font-mono text-xs text-[var(--text-muted)]">
                  {formatExactMathSummary(primaryMath)}
                </code>
                {response.math_trace.length > 1 && (
                  <span className="shrink-0 rounded bg-muted/70 px-1.5 py-0.5 font-mono text-[10px] leading-none text-[var(--text-muted)] tabular-nums">
                    +{response.math_trace.length - 1} more
                  </span>
                )}
              </span>
            ) : (
              <span className="truncate text-[var(--text-muted)]">
                {passedChecksCount}/{response.verification.checks.length} checks passed
              </span>
            )}
          </span>

          <span className="inline-flex shrink-0 items-center gap-1 text-xs text-[var(--text-muted)]">
            <span>Audit details</span>
            {detailsOpen ? (
              <ChevronUp className="size-3.5" strokeWidth={1.7} aria-hidden="true" />
            ) : (
              <ChevronDown className="size-3.5" strokeWidth={1.7} aria-hidden="true" />
            )}
          </span>
        </button>

        {detailsOpen && (
          <div className="flex flex-col gap-3.5 border-t border-border/80 px-4 py-3.5 text-xs">
            {/* Interpreted Query (shown only when a follow-up rewrite occurred) */}
            {effectiveQuestion && (
              <div className="rounded-lg border border-border bg-muted/40 px-3 py-2 text-xs text-muted-foreground">
                <span className="font-medium">Interpreted query</span>
                <span className="mx-1.5 text-muted-foreground/70">·</span>
                <span className="text-foreground">{effectiveQuestion}</span>
              </div>
            )}

            {/* Concise Math Proof */}
            {response.math_trace.length > 0 && (
              <section className="flex flex-col gap-2" aria-label="Python math trace">
                <div className="flex items-center justify-between">
                  <span className="font-medium text-[var(--text-secondary)]">
                    Math proof
                  </span>
                  {allMathVerified ? (
                    <span className="inline-flex items-center gap-1 text-[11px] text-[var(--semantic-green-soft)]">
                      <ShieldCheck className="size-3.5" strokeWidth={1.7} aria-hidden="true" />
                      AST verified
                    </span>
                  ) : (
                    <span className="inline-flex items-center gap-1 text-[11px] text-[var(--semantic-amber-soft)]">
                      <ShieldAlert className="size-3.5" strokeWidth={1.7} aria-hidden="true" />
                      Unverified math step
                    </span>
                  )}
                </div>

                <div className="flex flex-col gap-2">
                  {response.math_trace.map((step) => {
                    const inputEntries = Object.entries(step.inputs);
                    const hasInputs = inputEntries.length > 0;
                    const hasDescription = Boolean(step.description?.trim());
                    const isCopied = copiedStepId === step.step_id;

                    return (
                      <div
                        key={step.step_id}
                        className="flex flex-col gap-1.5 rounded-lg border border-border/80 bg-muted/50 px-3 py-2 dark:bg-black/30"
                      >
                        {hasDescription && (
                          <span className="text-[11px] leading-snug text-[var(--text-secondary)]">
                            {step.description}
                          </span>
                        )}
                        <div className="flex items-center justify-between gap-2">
                          <code className="tabular-nums min-w-0 flex-1 overflow-x-auto font-mono text-xs text-[var(--text-body)]">
                            {step.expression}
                          </code>
                          <span className="flex shrink-0 items-center gap-2">
                            <span className="tabular-nums font-mono font-semibold text-[var(--text-primary)]">
                              = {formatMathResult(step.result)}
                              {step.unit ? ` ${step.unit}` : ""}
                            </span>
                            <button
                              type="button"
                              onClick={() => void handleCopyFormula(step)}
                              aria-label={`Copy formula for ${step.step_id}`}
                              title="Copy formula"
                              className="inline-flex size-5 cursor-pointer items-center justify-center rounded border border-border bg-muted/40 text-[var(--text-muted)] hover:bg-muted hover:text-[var(--text-primary)]"
                            >
                              {isCopied ? (
                                <Check className="size-3 text-emerald-600 dark:text-emerald-400" strokeWidth={2} aria-hidden="true" />
                              ) : (
                                <Copy className="size-3" strokeWidth={1.7} aria-hidden="true" />
                              )}
                            </button>
                          </span>
                        </div>
                        {(hasInputs || !step.sandbox_verified) && (
                          <div className="flex flex-wrap items-center justify-between gap-2 text-[11px] text-[var(--text-muted)]">
                            {hasInputs && (
                              <span className="tabular-nums font-mono">
                                {inputEntries
                                  .map(([k, v]) => `${k}=${v.toLocaleString("en-US")}`)
                                  .join(" · ")}
                              </span>
                            )}
                            {!step.sandbox_verified && (
                              <span className="font-medium text-[var(--semantic-amber-soft)]">
                                sandbox_verified: false
                              </span>
                            )}
                          </div>
                        )}
                      </div>
                    );
                  })}
                </div>
              </section>
            )}

            {/* Detailed Verification Checks */}
            <section className="flex flex-col gap-2" aria-label="Verification gate checks">
              <span className="font-medium text-[var(--text-secondary)]">
                Verification checks
              </span>
              <div className="flex flex-col gap-1.5">
                {response.verification.checks.map((check) => (
                  <div
                    key={`${check.stage}-${check.check_name}`}
                    className={`flex flex-col gap-1 rounded-lg border px-3 py-2 ${
                      check.passed
                        ? "border-emerald-500/20 bg-emerald-500/[0.06]"
                        : "border-amber-500/20 bg-amber-500/[0.06]"
                    }`}
                  >
                    <div className="flex flex-wrap items-center gap-2">
                      <span
                        className={`inline-flex items-center gap-1.5 font-medium ${
                          check.passed
                            ? "text-emerald-700 dark:text-emerald-300"
                            : "text-amber-700 dark:text-amber-300"
                        }`}
                      >
                        {check.passed ? (
                          <Check className="size-3 shrink-0" strokeWidth={2} aria-hidden="true" />
                        ) : (
                          <X className="size-3 shrink-0" strokeWidth={2} aria-hidden="true" />
                        )}
                        <span>{formatCheckLabel(check.check_name)}</span>
                      </span>
                      <span className="rounded bg-muted/70 px-1.5 py-0.5 font-mono text-[10px] text-[var(--text-muted)] dark:bg-black/25">
                        {check.check_name}
                      </span>
                    </div>
                    {check.detail.trim() && (
                      <p className="m-0 pl-4.5 text-[11px] leading-relaxed text-[var(--text-muted)]">
                        {check.detail}
                      </p>
                    )}
                  </div>
                ))}
              </div>
            </section>

            {/* Minimal Export Row */}
            <div className="flex flex-wrap items-center justify-between gap-2 border-t border-border/80 pt-2.5">
              <span className="tabular-nums font-mono text-[11px] text-[var(--text-muted)]">
                {response.metrics.model} · {formatLatency(response.metrics.latency_ms)}
              </span>
              <div className="flex items-center gap-1.5">
                <button
                  type="button"
                  onClick={() => onExportAuditLog(response.run_id, "json", origin)}
                  className="linear-transition inline-flex h-7 cursor-pointer items-center gap-1.5 rounded-md border border-[var(--border-solid)] bg-[var(--bg-control)] px-2.5 text-[11px] font-medium text-[var(--text-secondary)] hover:bg-[var(--bg-control-hover)] hover:text-[var(--text-primary)]"
                >
                  <Download className="size-3" strokeWidth={1.6} aria-hidden="true" />
                  Export JSON
                </button>
                <button
                  type="button"
                  onClick={() => onExportAuditLog(response.run_id, "markdown", origin)}
                  className="linear-transition inline-flex h-7 cursor-pointer items-center gap-1.5 rounded-md border border-[var(--border-solid)] bg-[var(--bg-control)] px-2.5 text-[11px] font-medium text-[var(--text-secondary)] hover:bg-[var(--bg-control-hover)] hover:text-[var(--text-primary)]"
                >
                  <Download className="size-3" strokeWidth={1.6} aria-hidden="true" />
                  Export Markdown
                </button>
              </div>
            </div>
          </div>
        )}
      </div>
    </article>
  );
}
