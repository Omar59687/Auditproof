"use client";

import React, { useEffect, useMemo, useState } from "react";
import ReactMarkdown from "react-markdown";
import remarkGfm from "remark-gfm";
import {
  IconAlertTriangle,
  IconChartBar,
  IconCheck,
  IconCircleCheckFilled,
  IconDownload,
  IconFileText,
  IconMessageCircleSpark,
  IconSearch,
  IconShieldCheck,
  IconTerminal2,
  IconX,
} from "@tabler/icons-react";
import type { AuditLogFormat, Citation } from "@/lib/api-types";
import type { AuditLogEntry, RunOrigin } from "@/lib/workspace-types";
import { Button } from "@/components/ui/button";
import { Badge } from "@/components/ui/badge";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import {
  ResizableHandle,
  ResizablePanel,
  ResizablePanelGroup,
} from "@/components/ui/resizable";
import { Tabs, TabsList, TabsTrigger } from "@/components/ui/tabs";
import { MermaidDiagram } from "./mermaid-diagram";

function AuditLogRichAnswer({ text }: { text: string }) {
  const blocks = useMemo(() => {
    const out: Array<
      | { type: "markdown"; content: string }
      | { type: "mermaid"; content: string }
    > = [];
    const fenceRe = /```([a-zA-Z0-9_-]*)\n?([\s\S]*?)```/g;
    let last = 0;
    let match: RegExpExecArray | null;
    while ((match = fenceRe.exec(text)) !== null) {
      if (match.index > last) {
        const before = text.slice(last, match.index).trim();
        if (before) out.push({ type: "markdown", content: before });
      }
      const lang = (match[1] || "").trim().toLowerCase();
      const body = match[2].replace(/^\n+|\n+$/g, "");
      if (
        lang === "mermaid" ||
        ((lang === "" || lang === "text") &&
          /^(?:flowchart|graph|sequenceDiagram|classDiagram|stateDiagram|erDiagram|mindmap|pie)\b/i.test(
            body.trimStart(),
          ))
      ) {
        out.push({ type: "mermaid", content: body });
      } else {
        out.push({ type: "markdown", content: match[0] });
      }
      last = fenceRe.lastIndex;
    }
    if (last < text.length) {
      const rest = text.slice(last).trim();
      if (rest) out.push({ type: "markdown", content: rest });
    }
    if (out.length === 0 && text.trim()) {
      out.push({ type: "markdown", content: text });
    }
    return out;
  }, [text]);

  return (
    <div className="flex flex-col gap-3 text-sm leading-relaxed text-foreground">
      {blocks.map((block, idx) =>
        block.type === "mermaid" ? (
          <MermaidDiagram key={idx} code={block.content} />
        ) : (
          <div key={idx} className="flex flex-col gap-2">
            <ReactMarkdown
              remarkPlugins={[remarkGfm]}
              components={{
                h1: ({ children }) => (
                  <h3 dir="auto" className="text-base font-semibold text-foreground">{children}</h3>
                ),
                h2: ({ children }) => (
                  <h4 dir="auto" className="text-sm font-semibold text-foreground">{children}</h4>
                ),
                h3: ({ children }) => (
                  <h5 dir="auto" className="text-sm font-semibold text-foreground">{children}</h5>
                ),
                p: ({ children }) => (
                  <p dir="auto" className="m-0 leading-relaxed text-foreground/95">{children}</p>
                ),
                ul: ({ children }) => (
                  <ul dir="auto" className="m-0 flex list-disc flex-col gap-1 ps-5 text-foreground/95">
                    {children}
                  </ul>
                ),
                ol: ({ children }) => (
                  <ol dir="auto" className="m-0 flex list-decimal flex-col gap-1 ps-5 text-foreground/95">
                    {children}
                  </ol>
                ),
                strong: ({ children }) => (
                  <strong className="font-semibold text-foreground">{children}</strong>
                ),
                table: ({ children }) => (
                  <div className="my-1 overflow-x-auto rounded-lg border border-border">
                    <table className="w-full border-collapse text-start text-xs tabular-nums">
                      {children}
                    </table>
                  </div>
                ),
                thead: ({ children }) => (
                  <thead className="border-b border-border bg-muted/40 text-muted-foreground">
                    {children}
                  </thead>
                ),
                th: ({ children }) => (
                  <th dir="auto" className="px-3 py-2 text-start font-medium">{children}</th>
                ),
                td: ({ children }) => (
                  <td dir="auto" className="border-t border-border/60 px-3 py-2 text-start text-foreground/95">
                    {children}
                  </td>
                ),
                code: ({ children }) => (
                  <code dir="ltr" style={{ unicodeBidi: "isolate" }} className="inline-block rounded bg-muted px-1 py-0.5 font-mono text-xs text-foreground [unicode-bidi:isolate]">
                    {children}
                  </code>
                ),
              }}
            >
              {block.content}
            </ReactMarkdown>
          </div>
        ),
      )}
    </div>
  );
}

export interface AuditLogViewProps {
  entries: AuditLogEntry[];
  initialSelectedRunId?: string | null;
  onExportAuditLog: (runId: string, format: AuditLogFormat, origin: RunOrigin) => void;
  onInspectCitation: (citation: Citation, runId: string, origin: RunOrigin) => void;
  onOpenInChat: (threadId: string) => void;
}

function formatLatency(ms: number): string {
  if (!Number.isFinite(ms)) return "—";
  return ms >= 1000 ? `${(ms / 1000).toFixed(1)} s` : `${Math.round(ms)} ms`;
}

export function AuditLogView({
  entries,
  initialSelectedRunId = null,
  onExportAuditLog,
  onInspectCitation,
  onOpenInChat,
}: AuditLogViewProps) {
  const [filter, setFilter] = useState<"all" | "verified" | "abstained">("all");
  const [query, setQuery] = useState("");
  const [selectedRunId, setSelectedRunId] = useState<string | null>(
    initialSelectedRunId ?? entries[0]?.runId ?? null,
  );

  useEffect(() => {
    if (initialSelectedRunId !== null) {
      setSelectedRunId(initialSelectedRunId);
    }
  }, [initialSelectedRunId]);

  const filtered = useMemo(() => {
    const q = query.trim().toLowerCase();
    return entries.filter((e) => {
      if (filter === "verified" && e.response.verdict !== "VERIFIED") return false;
      if (filter === "abstained" && e.response.verdict !== "ABSTAINED") return false;
      if (!q) return true;
      return (
        e.question.toLowerCase().includes(q) ||
        e.runId.toLowerCase().includes(q) ||
        e.response.answer.toLowerCase().includes(q)
      );
    });
  }, [entries, filter, query]);

  const activeEntry = useMemo(
    () =>
      filtered.find((e) => e.runId === selectedRunId) ??
      filtered[0] ??
      null,
    [filtered, selectedRunId],
  );

  const verifiedCount = entries.filter((e) => e.response.verdict === "VERIFIED").length;
  const abstainedCount = entries.filter((e) => e.response.verdict === "ABSTAINED").length;

  return (
    <div className="flex min-h-0 flex-1 flex-col bg-background">
      {/* Top filter bar */}
      <div className="flex flex-wrap items-center justify-between gap-4 border-b border-border px-6 py-4 lg:px-8">
        <div className="flex flex-wrap items-center gap-4">
          <Tabs
            value={filter}
            onValueChange={(v) => setFilter(v as "all" | "verified" | "abstained")}
          >
            <TabsList className="h-10 bg-muted p-1">
              <TabsTrigger value="all" className="px-3.5 text-sm">
                All ({entries.length})
              </TabsTrigger>
              <TabsTrigger value="verified" className="px-3.5 text-sm">
                Verified ({verifiedCount})
              </TabsTrigger>
              <TabsTrigger value="abstained" className="px-3.5 text-sm">
                Abstained ({abstainedCount})
              </TabsTrigger>
            </TabsList>
          </Tabs>
        </div>

        <div className="relative w-64">
          <IconSearch
            className="pointer-events-none absolute top-1/2 left-3 size-4 -translate-y-1/2 text-muted-foreground"
            stroke={1.75}
          />
          <Input
            value={query}
            onChange={(e) => setQuery(e.target.value)}
            placeholder="Filter audit runs..."
            aria-label="Filter audit runs"
            dir="auto"
            className="h-9 bg-background pl-9 text-sm"
          />
        </div>
      </div>

      {/* Draggable Resizable Split Pane: Left Runs List <-> Right Replay Details */}
      <ResizablePanelGroup orientation="horizontal" className="min-h-0 flex-1">
        {/* Left: Resizable Runs List */}
        <ResizablePanel defaultSize="33%" minSize="22%">
          <div className="flex h-full min-h-0 flex-col">
            <div className="flex-1 divide-y divide-border/70 overflow-y-auto">
              {filtered.length === 0 ? (
                <div className="flex flex-col items-center justify-center px-6 py-16 text-center text-sm text-muted-foreground">
                  {entries.length === 0
                    ? "No audit runs yet. Ask a question in Audit Chat to record your first verification run."
                    : "No audit runs match this filter."}
                </div>
              ) : (
                filtered.map((entry) => {
                  const isActive = activeEntry?.runId === entry.runId;
                  const isVerified = entry.response.verdict === "VERIFIED";
                  return (
                    <button
                      key={entry.runId}
                      type="button"
                      onClick={() => setSelectedRunId(entry.runId)}
                      className={`flex w-full cursor-pointer flex-col gap-2 px-5 py-4 text-left transition-colors ${
                        isActive ? "bg-card" : "hover:bg-card/50"
                      }`}
                    >
                      <div className="flex items-center justify-between gap-2">
                        {isVerified ? (
                          <span className="inline-flex items-center gap-1.5 text-xs font-medium text-emerald-700 dark:text-emerald-400">
                            <IconCircleCheckFilled className="size-3.5" />
                            Verified
                          </span>
                        ) : (
                          <span className="inline-flex items-center gap-1.5 text-xs font-medium text-amber-700 dark:text-amber-400">
                            <IconAlertTriangle className="size-3.5" stroke={2} />
                            Abstained
                          </span>
                        )}
                        <span className="tabular-nums font-mono text-xs text-muted-foreground">
                          {entry.timestamp}
                        </span>
                      </div>
                      <p dir="auto" className="line-clamp-2 w-full text-start text-sm font-medium text-foreground">
                        {entry.question}
                      </p>
                      <div className="flex items-center gap-2 text-xs text-muted-foreground">
                        <span className="tabular-nums">
                          {entry.response.citations.length}{" "}
                          {entry.response.citations.length === 1 ? "source" : "sources"}
                        </span>
                        <span>·</span>
                        <span>
                          {entry.response.math_trace.length > 0
                            ? `${entry.response.math_trace.length} math ${
                                entry.response.math_trace.length === 1 ? "step" : "steps"
                              }`
                            : "No calculation"}
                        </span>
                      </div>
                    </button>
                  );
                })
              )}
            </div>
          </div>
        </ResizablePanel>

        <ResizableHandle withHandle />

        {/* Right: Resizable Replay Inspector */}
        <ResizablePanel defaultSize="67%" minSize="40%">
          <div className="flex h-full min-h-0 flex-col overflow-y-auto px-6 py-6 lg:px-10 lg:py-8">
            {!activeEntry ? (
              <div className="flex flex-1 flex-col items-center justify-center text-center text-sm text-muted-foreground">
                {entries.length === 0
                  ? "No verification runs have been recorded in this workspace yet."
                  : "Select a question on the left to inspect its answer, PDF sources, and math proof."}
              </div>
            ) : (
              <div className="mx-auto flex w-full max-w-[820px] flex-col gap-6">
                {/* Replay header */}
                <div className="flex flex-wrap items-start justify-between gap-4">
                  <div className="flex flex-col gap-2">
                    <div className="flex flex-wrap items-center gap-2">
                      <Badge
                        variant="outline"
                        className={
                          activeEntry.response.verdict === "VERIFIED"
                            ? "border-emerald-500/30 bg-emerald-500/10 text-emerald-700 dark:text-emerald-400"
                            : "border-amber-500/30 bg-amber-500/10 text-amber-700 dark:text-amber-400"
                        }
                      >
                        {activeEntry.response.verdict}
                      </Badge>
                      <span className="font-mono text-xs text-muted-foreground tabular-nums">
                        {activeEntry.response.metrics.model} ·{" "}
                        {formatLatency(activeEntry.response.metrics.latency_ms)}
                      </span>
                    </div>
                    <h2 dir="auto" className="text-lg font-semibold text-foreground">
                      {activeEntry.question}
                    </h2>
                  </div>

                  <div className="flex flex-wrap items-center gap-2">
                    <Button
                      variant="outline"
                      size="sm"
                      className="h-9 gap-1.5 text-xs"
                      onClick={() =>
                        onExportAuditLog(activeEntry.runId, "json", activeEntry.origin)
                      }
                    >
                      <IconDownload className="size-4" stroke={1.75} />
                      Export JSON
                    </Button>
                    <Button
                      variant="outline"
                      size="sm"
                      className="h-9 gap-1.5 text-xs"
                      onClick={() =>
                        onExportAuditLog(
                          activeEntry.runId,
                          "markdown",
                          activeEntry.origin,
                        )
                      }
                    >
                      <IconDownload className="size-4" stroke={1.75} />
                      Export MD
                    </Button>
                    <Button
                      size="sm"
                      className="h-9 gap-1.5 text-xs"
                      disabled={!activeEntry.threadId}
                      onClick={() => onOpenInChat(activeEntry.threadId)}
                    >
                      <IconMessageCircleSpark className="size-4" stroke={1.8} />
                      Open in Chat
                    </Button>
                  </div>
                </div>

                {/* Answer & Citations Card */}
                <Card>
                  <CardHeader>
                    <CardTitle className="text-sm font-medium text-muted-foreground">
                      {activeEntry.response.verdict === "VERIFIED"
                        ? "Verified Answer & Sources"
                        : "Why AuditProof Abstained"}
                    </CardTitle>
                  </CardHeader>
                  <CardContent className="flex flex-col gap-4">
                    {activeEntry.response.abstention_reason ? (
                      <div className="flex flex-col gap-2.5">
                        <p dir="auto" className="text-sm leading-relaxed text-amber-800 dark:text-amber-200">
                          {activeEntry.response.abstention_reason}
                        </p>
                        {activeEntry.response.answer &&
                          activeEntry.response.answer.trim() !==
                            activeEntry.response.abstention_reason.trim() && (
                            <p dir="auto" className="rounded-lg border border-border/70 bg-background/60 px-3.5 py-2.5 text-sm leading-relaxed text-muted-foreground">
                              {activeEntry.response.answer}
                            </p>
                          )}
                      </div>
                    ) : (
                      <AuditLogRichAnswer text={activeEntry.response.answer} />
                    )}

                    {activeEntry.response.citations.length > 0 && (
                      <div className="flex flex-wrap gap-2">
                        {activeEntry.response.citations.map((cit) => {
                          const isChartVlm = cit.source_type === "chart_vlm";
                          const isNonExtracted = cit.confidence !== "EXTRACTED";
                          const isCaution = isChartVlm || isNonExtracted;
                          const honestyLabel = isChartVlm
                            ? cit.confidence === "AMBIGUOUS"
                              ? "Chart · Ambiguous"
                              : "Chart · Inferred"
                            : isNonExtracted
                              ? `${cit.source_type} · ${cit.confidence}`
                              : cit.source_type;
                          return (
                            <Button
                              key={cit.citation_id}
                              type="button"
                              variant="outline"
                              size="sm"
                              title={`${cit.filename} · p. ${cit.page} · ${cit.source_type} (${cit.confidence})`}
                              onClick={() =>
                                onInspectCitation(
                                  cit,
                                  activeEntry.runId,
                                  activeEntry.origin,
                                )
                              }
                              className={
                                isCaution
                                  ? "h-8 gap-2 border-amber-500/40 bg-amber-500/10 font-mono text-xs text-amber-800 hover:bg-amber-500/20 hover:text-amber-900 dark:text-amber-300 dark:hover:text-amber-200"
                                  : "h-8 gap-2 font-mono text-xs"
                              }
                            >
                              {isChartVlm ? (
                                <IconChartBar className="size-3.5 shrink-0 text-amber-600 dark:text-amber-400" stroke={1.75} />
                              ) : (
                                <IconFileText className="size-3.5 shrink-0" stroke={1.75} />
                              )}
                              <span>
                                {cit.filename} · p. {cit.page}
                              </span>
                              <Badge
                                variant="outline"
                                className={
                                  isCaution
                                    ? "rounded-full border-amber-500/40 bg-amber-500/15 px-1.5 py-0 font-sans text-[10px] font-medium text-amber-800 dark:text-amber-300"
                                    : "rounded-full border-border bg-muted/60 px-1.5 py-0 font-sans text-[10px] font-normal text-muted-foreground"
                                }
                              >
                                {honestyLabel}
                              </Badge>
                            </Button>
                          );
                        })}
                      </div>
                    )}
                  </CardContent>
                </Card>

                {/* Python AST Math Trace */}
                {activeEntry.response.math_trace.length > 0 && (() => {
                  const allMathVerified = activeEntry.response.math_trace.every(
                    (s) => s.sandbox_verified,
                  );
                  return (
                    <Card>
                      <CardHeader className="flex flex-row items-center justify-between gap-3">
                        <CardTitle className="flex items-center gap-2 text-sm font-medium text-muted-foreground">
                          <IconTerminal2 className="size-4" stroke={1.75} />
                          Python AST Math Sandbox Trace
                        </CardTitle>
                        {allMathVerified ? (
                          <span className="inline-flex items-center gap-1.5 text-xs font-medium text-emerald-700 dark:text-emerald-400">
                            <IconShieldCheck className="size-4" stroke={1.8} />
                            AST verified
                          </span>
                        ) : (
                          <span className="inline-flex items-center gap-1.5 text-xs font-medium text-amber-700 dark:text-amber-400">
                            <IconAlertTriangle className="size-4" stroke={1.8} />
                            Unverified math step
                          </span>
                        )}
                      </CardHeader>
                      <CardContent className="flex flex-col gap-3">
                        {activeEntry.response.math_trace.map((step) => {
                          const inputEntries = Object.entries(step.inputs ?? {});
                          return (
                            <div
                              key={step.step_id}
                              className={`flex flex-col gap-1.5 rounded-xl border bg-background px-4 py-3 font-mono text-xs ${
                                step.sandbox_verified
                                  ? "border-border"
                                  : "border-amber-500/40 bg-amber-500/5"
                              }`}
                            >
                              {step.description && (
                                <span className="font-sans text-xs font-medium text-muted-foreground">
                                  {step.description}
                                </span>
                              )}
                              <div className="flex items-baseline justify-between gap-3">
                                <code className="text-foreground">{step.expression}</code>
                                <span className="tabular-nums shrink-0 text-sm font-semibold text-foreground">
                                  = {step.result} {step.unit}
                                </span>
                              </div>
                              {inputEntries.length > 0 && (
                                <div className="text-xs text-muted-foreground">
                                  {inputEntries
                                    .map(([k, v]) => `${k} = ${v.toLocaleString("en-US")}`)
                                    .join("  ·  ")}
                                </div>
                              )}
                            </div>
                          );
                        })}
                      </CardContent>
                    </Card>
                  );
                })()}

                {/* Verification Gate Summary */}
                <Card>
                  <CardHeader>
                    <CardTitle className="text-sm font-medium text-muted-foreground">
                      Verification Checks
                    </CardTitle>
                  </CardHeader>
                  <CardContent className="flex flex-col gap-2.5">
                    {activeEntry.response.verification.checks.map((check) => (
                      <div
                        key={`${check.stage}-${check.check_name}`}
                        className="flex items-start gap-3 rounded-xl border border-border bg-background px-4 py-3 text-sm"
                      >
                        {check.passed ? (
                          <IconCheck
                            className="mt-0.5 size-4 shrink-0 text-emerald-600 dark:text-emerald-400"
                            stroke={2}
                          />
                        ) : (
                          <IconX
                            className="mt-0.5 size-4 shrink-0 text-amber-600 dark:text-amber-400"
                            stroke={2}
                          />
                        )}
                        <div className="flex min-w-0 flex-1 flex-col gap-1">
                          <div className="flex flex-wrap items-center gap-2">
                            <span className="font-mono text-xs font-medium text-foreground">
                              {check.check_name}
                            </span>
                            <Badge
                              variant="outline"
                              className={
                                check.stage === "deterministic"
                                  ? "rounded-full border-zinc-500/30 bg-zinc-500/10 px-1.5 py-0 font-mono text-[10px] font-medium text-muted-foreground dark:border-zinc-600/50 dark:text-zinc-300"
                                  : "rounded-full border-sky-500/30 bg-sky-500/10 px-1.5 py-0 font-mono text-[10px] font-medium text-sky-700 dark:text-sky-300"
                              }
                            >
                              {check.stage}
                            </Badge>
                          </div>
                          <span className="text-xs text-muted-foreground">
                            {check.detail}
                          </span>
                        </div>
                      </div>
                    ))}
                  </CardContent>
                </Card>
              </div>
            )}
          </div>
        </ResizablePanel>
      </ResizablePanelGroup>
    </div>
  );
}
