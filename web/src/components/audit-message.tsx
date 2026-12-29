"use client";

import React, { useMemo, useState } from "react";
import {
  AlertTriangle,
  BarChart2,
  Check,
  ChevronDown,
  ChevronUp,
  Download,
  FileText,
  ShieldAlert,
  ShieldCheck,
  X,
} from "lucide-react";
import type { AuditLogFormat, Citation, MathStep, QueryResponse } from "@/lib/api-types";
import type { RunOrigin } from "@/lib/workspace-types";
import { parseAnswerSegments } from "@/lib/api-client";
import { AuditProofMark } from "./audit-brand-icon";

interface AuditMessageProps {
  response: QueryResponse;
  origin?: RunOrigin;
  selectedCitationKey: string | null;
  onSelectCitation: (runId: string, citation: Citation, origin: RunOrigin) => void;
  onExportAuditLog: (runId: string, format: AuditLogFormat, origin: RunOrigin) => void;
}

function formatCitationChipLabel(citation: Citation): string {
  const shortDoc =
    citation.fiscal_year > 0
      ? `${citation.fiscal_year} 10-K`
      : citation.filename.replace(/\.pdf$/i, "");
  return `${shortDoc} · p. ${citation.page}`;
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

function formatExactMathSummary(step: MathStep): string {
  const unitSuffix = step.unit ? ` ${step.unit}` : "";
  return `${step.expression} = ${step.result}${unitSuffix}`;
}

function renderFormattedText(content: string): React.ReactNode {
  const figureRegex =
    /(−?-?\d+(?:,\d{3})*(?:\.\d+)?%\s*(?:year over year)?|\$\d+(?:,\d{3})*(?:\.\d+)?(?:\s*(?:million|billion|thousand))?)/gi;
  const parts = content.split(figureRegex);
  return parts.map((part, idx) => {
    if (!part) return null;
    if (figureRegex.test(part)) {
      figureRegex.lastIndex = 0;
      return (
        <strong
          key={idx}
          className="tabular-nums font-semibold text-[var(--text-primary)]"
        >
          {part}
        </strong>
      );
    }
    return <React.Fragment key={idx}>{part}</React.Fragment>;
  });
}

export function AuditMessage({
  response,
  origin = "live",
  selectedCitationKey,
  onSelectCitation,
  onExportAuditLog,
}: AuditMessageProps) {
  const [detailsOpen, setDetailsOpen] = useState(false);

  const segments = useMemo(
    () => parseAnswerSegments(response.answer, response.citations),
    [response.answer, response.citations],
  );

  // Track which citations were rendered inline at their claim position
  const inlineCitationIds = useMemo(() => {
    const ids = new Set<string>();
    for (const seg of segments) {
      if (seg.type === "citation" && seg.citation) {
        ids.add(seg.citation.citation_id);
      }
    }
    return ids;
  }, [segments]);

  const unplacedCitations = useMemo(
    () => response.citations.filter((c) => !inlineCitationIds.has(c.citation_id)),
    [response.citations, inlineCitationIds],
  );

  const primaryMath = response.math_trace[0] ?? null;
  const allMathVerified =
    response.math_trace.length > 0 &&
    response.math_trace.every((s) => s.sandbox_verified);
  const hasChartVlmCitation = response.citations.some(
    (c) => c.source_type === "chart_vlm" || c.confidence !== "EXTRACTED",
  );

  function renderCitationChip(cit: Citation, inline: boolean) {
    const key = `${response.run_id}:${cit.citation_id}`;
    const isSelected = selectedCitationKey === key;
    const isChart = cit.source_type === "chart_vlm";
    const fullTitle = `${cit.filename} · p. ${cit.page} · ${formatSourceKindLabel(cit.source_type)} (${cit.confidence})`;

    return (
      <button
        key={inline ? `inline-${key}` : `list-${key}`}
        type="button"
        title={fullTitle}
        aria-label={`${formatCitationChipLabel(cit)}, ${cit.filename}, ${cit.confidence}`}
        aria-pressed={isSelected}
        onClick={() => onSelectCitation(response.run_id, cit, origin)}
        className={`linear-transition inline-flex items-center gap-1 rounded-[6px] font-medium align-baseline ${
          inline ? "ml-1 mr-0.5 px-2 py-0.5 text-[12px] leading-[1.35]" : "h-[26px] px-2.5 text-[12px]"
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
          <BarChart2 className="h-3 w-3 shrink-0" strokeWidth={1.6} aria-hidden="true" />
        ) : (
          <FileText className="h-3 w-3 shrink-0" strokeWidth={1.6} aria-hidden="true" />
        )}
        <span className="tabular-nums">{formatCitationChipLabel(cit)}</span>
        {isChart && (
          <span className="text-[11px] opacity-90">· Chart · Inferred</span>
        )}
      </button>
    );
  }

  return (
    <article
      className="flex flex-col gap-3"
      aria-label={`AuditProof ${response.verdict.toLowerCase()} response`}
    >
      {/* Quiet assistant identity row */}
      <div className="flex items-center gap-2 text-[13px] font-medium text-[var(--text-secondary)]">
        <AuditProofMark
          size={15}
          withTile={false}
          className="text-[var(--icon-accent-indigo)]"
        />
        <span>AuditProof</span>
        {origin === "demo" && (
          <span className="text-[11px] font-normal text-[var(--text-muted)]">
            · Sample fixture
          </span>
        )}
      </div>

      {/* Main content: Clean Verified Prose (with exact inline citations) OR Calm Hard Abstention */}
      {response.verdict === "ABSTAINED" ? (
        <div
          className="flex flex-col gap-2.5 rounded-[10px] border border-[var(--border-solid)] bg-[var(--bg-elevated)] px-4 py-3.5"
          role="status"
          aria-live="polite"
        >
          <div className="flex flex-wrap items-center gap-2 text-[12px]">
            <span className="inline-flex items-center gap-1.5 font-medium text-[var(--semantic-amber-soft)]">
              <AlertTriangle className="h-3.5 w-3.5 shrink-0" strokeWidth={1.6} aria-hidden="true" />
              Abstained
            </span>
            <span className="text-[var(--text-muted)]">
              Insufficient verified evidence
            </span>
          </div>

          <p className="m-0 max-w-[68ch] text-[14px] leading-[1.58] text-[var(--text-body)]">
            {response.abstention_reason || response.answer}
          </p>

          {response.citations.length > 0 && (
            <div className="flex flex-wrap items-center gap-2 pt-0.5">
              {response.citations.map((cit) => renderCitationChip(cit, false))}
            </div>
          )}

          {response.verification.checks.length > 0 && (
            <div className="flex flex-col gap-1 pt-0.5 text-[12px] text-[var(--text-muted)]">
              {response.verification.checks.map((check) => (
                <p key={`${check.stage}-${check.check_name}`} className="m-0 leading-[1.45]">
                  {check.detail}
                </p>
              ))}
            </div>
          )}
        </div>
      ) : (
        <>
          {/* Readable 15px/1.6 prose keeping each [cit_N] chip at its exact claim position */}
          <p className="m-0 max-w-[68ch] text-[15px] leading-[1.62] text-[var(--text-body)]">
            {segments.map((seg, idx) => {
              if (seg.type === "text") {
                return (
                  <React.Fragment key={idx}>
                    {renderFormattedText(seg.content)}
                  </React.Fragment>
                );
              }
              if (seg.citation) {
                return (
                  <React.Fragment key={idx}>
                    {renderCitationChip(seg.citation, true)}
                  </React.Fragment>
                );
              }
              return (
                <span
                  key={idx}
                  className="mx-0.5 font-mono text-[12px] text-[var(--text-muted)]"
                >
                  [{seg.citationId}]
                </span>
              );
            })}
          </p>

          {/* Any citations not referenced via inline [cit_N] markers */}
          {unplacedCitations.length > 0 && (
            <div className="flex flex-wrap items-center gap-2">
              {unplacedCitations.map((cit) => renderCitationChip(cit, false))}
            </div>
          )}

          {/* Quiet source summary line under single-source verified answers */}
          {response.citations.length === 1 && (
            <div className="text-[12px] text-[var(--text-muted)]">
              {response.citations[0].filename} ·{" "}
              {response.citations[0].section.replace(
                /^Item\s+\d+[A-Z]?\s*[—-]\s*/i,
                "",
              )}{" "}
              · {formatSourceKindLabel(response.citations[0].source_type)} (
              {response.citations[0].confidence})
            </div>
          )}

          {/* Chart Honesty warning when any chart_vlm / INFERRED citation is present */}
          {hasChartVlmCitation && (
            <div className="inline-flex items-center gap-1.5 text-[12px] text-[var(--semantic-amber-soft)]">
              <BarChart2 className="h-3.5 w-3.5 shrink-0" strokeWidth={1.6} aria-hidden="true" />
              <span>
                Chart · Inferred — visual VLM estimate; verify against an audited table
                before citing as exact.
              </span>
            </div>
          )}
        </>
      )}

      {/* Slim, borderless progressive disclosure row matching App Shell V2 */}
      <div className="rounded-[8px] bg-[var(--bg-elevated)]">
        <button
          type="button"
          onClick={() => setDetailsOpen((prev) => !prev)}
          aria-expanded={detailsOpen}
          className="linear-transition flex w-full cursor-pointer items-center justify-between gap-3 rounded-[8px] px-3 py-2 text-left text-[12px] hover:bg-[var(--bg-elevated-hover)]"
        >
          <span className="flex min-w-0 items-center gap-2">
            {response.verdict === "VERIFIED" ? (
              <span className="inline-flex shrink-0 items-center gap-1.5 font-medium text-[var(--semantic-green-soft)]">
                <Check className="h-3.5 w-3.5" strokeWidth={1.8} aria-hidden="true" />
                Verified
                {origin === "demo" ? " (Sample)" : ""}
              </span>
            ) : (
              <span className="inline-flex shrink-0 items-center gap-1.5 font-medium text-[var(--semantic-amber-soft)]">
                <AlertTriangle className="h-3.5 w-3.5" strokeWidth={1.7} aria-hidden="true" />
                Gate halted
              </span>
            )}

            {primaryMath ? (
              <code className="tabular-nums truncate font-mono text-[12px] text-[var(--text-muted)]">
                {formatExactMathSummary(primaryMath)}
              </code>
            ) : (
              <span className="truncate text-[var(--text-muted)]">
                {response.metrics.query_route} · {response.metrics.retrieval_hops}{" "}
                retrieval {response.metrics.retrieval_hops === 1 ? "hop" : "hops"} ·{" "}
                {response.metrics.model}
              </span>
            )}
          </span>

          <span className="inline-flex shrink-0 items-center gap-1 text-[12px] text-[var(--text-muted)]">
            <span>Audit details</span>
            {detailsOpen ? (
              <ChevronUp className="h-3.5 w-3.5" strokeWidth={1.6} aria-hidden="true" />
            ) : (
              <ChevronDown className="h-3.5 w-3.5" strokeWidth={1.6} aria-hidden="true" />
            )}
          </span>
        </button>

        {detailsOpen && (
          <div className="flex flex-col gap-4 border-t border-[var(--border-hairline)] px-3.5 py-3.5 text-[12px]">
            {/* Python Math Sandbox Trace — flat hairline-divided rows (no nested cards) */}
            {response.math_trace.length > 0 && (
              <section className="flex flex-col gap-2" aria-label="Python math trace">
                <div className="flex items-center justify-between">
                  <span className="font-medium text-[var(--text-secondary)]">
                    Python math sandbox
                  </span>
                  {allMathVerified ? (
                    <span className="inline-flex items-center gap-1 text-[11px] text-[var(--semantic-green-soft)]">
                      <ShieldCheck className="h-3 w-3" strokeWidth={1.6} aria-hidden="true" />
                      AST verified
                    </span>
                  ) : (
                    <span className="inline-flex items-center gap-1 text-[11px] text-[var(--semantic-amber-soft)]">
                      <ShieldAlert className="h-3 w-3" strokeWidth={1.6} aria-hidden="true" />
                      Unverified math step
                    </span>
                  )}
                </div>

                <div className="divide-y divide-[var(--border-hairline)] border-t border-[var(--border-hairline)]">
                  {response.math_trace.map((step) => (
                    <div
                      key={step.step_id}
                      className="flex flex-col gap-1 py-2.5 first:pt-2 last:pb-0"
                    >
                      <div className="flex items-baseline justify-between gap-3">
                        <span className="text-[var(--text-secondary)]">
                          {step.description}
                        </span>
                        <span className="tabular-nums shrink-0 font-mono font-medium text-[var(--text-primary)]">
                          {step.result}
                          {step.unit ? ` ${step.unit}` : ""}
                        </span>
                      </div>
                      <div className="flex flex-wrap items-center justify-between gap-2">
                        <code className="tabular-nums font-mono text-[11px] text-[var(--text-muted)]">
                          {step.expression}
                        </code>
                        {!step.sandbox_verified && (
                          <span className="text-[11px] font-medium text-[var(--semantic-amber-soft)]">
                            sandbox_verified: false
                          </span>
                        )}
                      </div>
                      <div className="tabular-nums font-mono text-[11px] text-[var(--text-muted)]">
                        inputs:{" "}
                        {Object.entries(step.inputs)
                          .map(([k, v]) => `${k}=${v.toLocaleString("en-US")}`)
                          .join(", ")}
                      </div>
                    </div>
                  ))}
                </div>
              </section>
            )}

            {/* Two-Stage Verification Gate */}
            <section className="flex flex-col gap-1.5" aria-label="Verification gate checks">
              <span className="font-medium text-[var(--text-secondary)]">
                Verification gate
              </span>
              <ul className="m-0 flex list-none flex-col gap-1.5 p-0">
                {response.verification.checks.map((check) => (
                  <li
                    key={`${check.stage}-${check.check_name}`}
                    className="flex items-start gap-2 text-[12px]"
                  >
                    {check.passed ? (
                      <Check
                        className="mt-0.5 h-3.5 w-3.5 shrink-0 text-[var(--semantic-green-soft)]"
                        strokeWidth={1.8}
                        aria-hidden="true"
                      />
                    ) : (
                      <X
                        className="mt-0.5 h-3.5 w-3.5 shrink-0 text-[var(--semantic-amber-soft)]"
                        strokeWidth={1.8}
                        aria-hidden="true"
                      />
                    )}
                    <div className="flex min-w-0 flex-col gap-0.5">
                      <span className="font-mono text-[11px] text-[var(--text-secondary)]">
                        {check.stage} · {check.check_name}
                      </span>
                      <span className="text-[var(--text-muted)]">{check.detail}</span>
                    </div>
                  </li>
                ))}
              </ul>
            </section>

            {/* Run Metrics & Audit Log Export */}
            <div className="flex flex-wrap items-center justify-between gap-2 border-t border-[var(--border-hairline)] pt-2.5">
              <span className="tabular-nums font-mono text-[11px] text-[var(--text-muted)]">
                {response.run_id} · {response.metrics.query_route} ·{" "}
                {response.metrics.latency_ms} ms · {response.metrics.model}
              </span>
              <div className="flex items-center gap-1.5">
                <button
                  type="button"
                  onClick={() => onExportAuditLog(response.run_id, "json", origin)}
                  className="linear-transition inline-flex h-[26px] cursor-pointer items-center gap-1.5 rounded-[6px] border border-[var(--border-solid)] bg-[var(--bg-control)] px-2.5 text-[11px] font-medium text-[var(--text-secondary)] hover:bg-[var(--bg-control-hover)] hover:text-[var(--text-primary)]"
                >
                  <Download className="h-3 w-3" strokeWidth={1.6} aria-hidden="true" />
                  Export JSON
                </button>
                <button
                  type="button"
                  onClick={() => onExportAuditLog(response.run_id, "markdown", origin)}
                  className="linear-transition inline-flex h-[26px] cursor-pointer items-center gap-1.5 rounded-[6px] border border-[var(--border-solid)] bg-[var(--bg-control)] px-2.5 text-[11px] font-medium text-[var(--text-secondary)] hover:bg-[var(--bg-control-hover)] hover:text-[var(--text-primary)]"
                >
                  <Download className="h-3 w-3" strokeWidth={1.6} aria-hidden="true" />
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
