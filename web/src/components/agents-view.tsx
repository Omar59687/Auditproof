"use client";

import type { ComponentType, CSSProperties } from "react";
import {
  AlertTriangle,
  BarChart2,
  Calculator,
  Check,
  GitBranch,
  Layers,
  ShieldCheck,
} from "lucide-react";
import type {
  AuditLogFormat,
  HealthResponse,
  QueryResponse,
} from "@/lib/api-types";
import type { AuditThread, RunOrigin } from "@/lib/workspace-types";

export interface AgentsViewProps {
  health: HealthResponse;
  backendOnline: boolean;
  threads: AuditThread[];
  onOpenThread: (threadId: string) => void;
  onExportAuditLog: (
    runId: string,
    format: AuditLogFormat,
    origin: RunOrigin,
  ) => void;
}

interface PipelineStage {
  id: string;
  title: string;
  description: string;
  icon: ComponentType<{
    className?: string;
    strokeWidth?: number;
    style?: CSSProperties;
    "aria-hidden"?: boolean | "true" | "false";
  }>;
  iconColor: string;
  statusLabel: string;
  statusColor: string;
}

interface AuditRunEntry {
  key: string;
  threadId: string;
  question: string;
  timestamp: string;
  origin: RunOrigin;
  response: QueryResponse;
}

function extractAuditRuns(threads: AuditThread[]): AuditRunEntry[] {
  const runs: AuditRunEntry[] = [];

  for (const thread of threads) {
    let lastUserQuestion: string | null = null;
    const threadRuns: AuditRunEntry[] = [];

    for (const message of thread.messages) {
      if (message.role === "user") {
        lastUserQuestion = message.text;
        continue;
      }

      if (message.response) {
        threadRuns.push({
          key: `${thread.id}-${message.id}-${message.response.run_id}`,
          threadId: thread.id,
          question: lastUserQuestion ?? thread.title,
          timestamp: message.timestamp,
          origin: message.origin ?? "live",
          response: message.response,
        });
      }
    }

    runs.push(...threadRuns.reverse());
  }

  return runs;
}

export function AgentsView({
  health,
  backendOnline,
  threads,
  onOpenThread,
  onExportAuditLog,
}: AgentsViewProps) {
  const stages: PipelineStage[] = [
    {
      id: "query-router",
      title: "Query Router",
      description:
        "Routes QUANT, NARRATIVE, and MIXED queries to financial tables or filing prose",
      icon: GitBranch,
      iconColor: "var(--icon-accent-indigo)",
      statusLabel: "Automatic",
      statusColor: "var(--text-muted)",
    },
    {
      id: "hybrid-retriever",
      title: "Hybrid Retriever & Footnote Hopper",
      description:
        "Fuses TOC tree, SQLite FTS5 BM25, dense vectors, reranker, and 1–2 footnote hops",
      icon: Layers,
      iconColor: "var(--icon-accent-sky)",
      statusLabel: "Top-8 fused",
      statusColor: "var(--text-muted)",
    },
    {
      id: "math-sandbox",
      title: "AST Python Math Sandbox",
      description:
        "Evaluates all financial ratios, sums, and percentages deterministically",
      icon: Calculator,
      iconColor: "var(--icon-accent-indigo)",
      statusLabel: "Verified · 2s cap",
      statusColor: "var(--semantic-green-soft)",
    },
    {
      id: "verification-gate",
      title: "Two-Stage Verification Gate",
      description:
        "Stage 1 deterministic grounding followed by Stage 2 entailment and hard abstention",
      icon: ShieldCheck,
      iconColor: "var(--icon-accent-sky)",
      statusLabel: "Strict audit",
      statusColor: "var(--semantic-green-soft)",
    },
    {
      id: "chart-vlm",
      title: "Chart VLM Lane",
      description:
        "Tags visual chart crops INFERRED until corroborated by an audited table or text",
      icon: BarChart2,
      iconColor: "var(--icon-accent-amber)",
      statusLabel: "Inferred only",
      statusColor: "var(--semantic-amber-soft)",
    },
  ];

  const runs = extractAuditRuns(threads);

  return (
    <div className="linear-panel-reveal flex h-full min-h-0 flex-col">
      <header className="flex h-[var(--header-height)] shrink-0 items-center justify-between border-b border-[var(--border-subtle)] px-6">
        <h1 className="m-0 text-[13px] font-medium text-[var(--text-primary)]">
          Agents
        </h1>
        <div className="flex items-center gap-2 text-[12px] text-[var(--text-muted)]">
          <span
            aria-hidden="true"
            className="h-[6px] w-[6px] shrink-0 rounded-full"
            style={{
              backgroundColor: backendOnline
                ? "var(--semantic-green-soft)"
                : "var(--text-quiet)",
            }}
          />
          <span className="truncate">
            Strict verification ·{" "}
            <span className="font-mono text-[11px] text-[var(--text-secondary)]">
              {health.llm_model}
            </span>
            {!backendOnline ? " · Demo mode" : ""}
          </span>
        </div>
      </header>

      <div className="flex-1 overflow-y-auto px-6 py-8">
        <div className="mx-auto max-w-[760px]">
          <section aria-labelledby="agents-pipeline-heading">
            <h2
              id="agents-pipeline-heading"
              className="mt-0 mb-2 text-[13px] font-semibold text-[var(--text-primary)]"
            >
              Audit pipeline stages
            </h2>
            <div className="linear-settings-group">
              {stages.map((stage) => {
                const Icon = stage.icon;
                return (
                  <div key={stage.id} className="linear-settings-row">
                    <div className="flex min-w-0 flex-1 items-start gap-3">
                      <Icon
                        className="mt-0.5 h-4 w-4 shrink-0"
                        strokeWidth={1.75}
                        style={{ color: stage.iconColor }}
                        aria-hidden="true"
                      />
                      <div className="min-w-0 flex-1">
                        <div className="text-[13px] font-medium text-[var(--text-primary)]">
                          {stage.title}
                        </div>
                        <p className="m-0 mt-0.5 text-[12px] leading-[1.45] text-[var(--text-muted)]">
                          {stage.description}
                        </p>
                      </div>
                    </div>
                    <span
                      className="min-w-[108px] shrink-0 text-right text-[12px] font-medium whitespace-nowrap"
                      style={{ color: stage.statusColor }}
                    >
                      {stage.statusLabel}
                    </span>
                  </div>
                );
              })}
            </div>
          </section>

          <section aria-labelledby="agents-runs-heading">
            <h2
              id="agents-runs-heading"
              className="mt-7 mb-2 text-[13px] font-semibold text-[var(--text-primary)]"
            >
              Recent audit runs
            </h2>
            <div className="linear-settings-group">
              {runs.length === 0 ? (
                <div className="linear-settings-row justify-center py-6">
                  <span className="text-[13px] text-[var(--text-muted)]">
                    No audit runs yet. Ask a question in Chat to record a trace.
                  </span>
                </div>
              ) : (
                runs.map((run) => {
                  const isVerified = run.response.verdict === "VERIFIED";
                  const { metrics } = run.response;
                  const hopLabel =
                    metrics.retrieval_hops === 1 ? "hop" : "hops";

                  return (
                    <div key={run.key} className="linear-settings-row">
                      <div className="min-w-0 flex-1">
                        <div className="flex min-w-0 items-center gap-2">
                          <span
                            className="inline-flex shrink-0 items-center gap-1 text-[12px] font-medium"
                            style={{
                              color: isVerified
                                ? "var(--semantic-green-soft)"
                                : "var(--semantic-amber-soft)",
                            }}
                          >
                            {isVerified ? (
                              <Check
                                className="h-3.5 w-3.5"
                                strokeWidth={2}
                                aria-hidden="true"
                              />
                            ) : (
                              <AlertTriangle
                                className="h-3.5 w-3.5"
                                strokeWidth={1.75}
                                aria-hidden="true"
                              />
                            )}
                            {isVerified ? "Verified" : "Abstained"}
                          </span>
                          <span className="text-[var(--text-muted)]" aria-hidden="true">
                            ·
                          </span>
                          <span className="truncate text-[13px] font-medium text-[var(--text-primary)]">
                            {run.question}
                          </span>
                        </div>
                        <div className="mt-1 truncate font-mono text-[11px] tabular-nums text-[var(--text-muted)]">
                          {run.response.run_id} · {metrics.query_route} ·{" "}
                          {metrics.retrieval_hops} {hopLabel} ·{" "}
                          {metrics.latency_ms} ms
                          {run.origin === "demo" ? " · sample" : ""}
                        </div>
                      </div>

                      <div className="flex shrink-0 items-center gap-1.5">
                        <button
                          type="button"
                          onClick={() => onOpenThread(run.threadId)}
                          className="linear-transition cursor-pointer rounded-[var(--radius-block)] border border-[var(--border-solid)] bg-[var(--bg-control)] px-2.5 py-1 text-[12px] font-medium text-[var(--text-secondary)] hover:border-[var(--border-solid-hover)] hover:bg-[var(--bg-control-hover)] hover:text-[var(--text-primary)]"
                        >
                          Open in chat
                        </button>
                        <button
                          type="button"
                          onClick={() =>
                            onExportAuditLog(
                              run.response.run_id,
                              "json",
                              run.origin,
                            )
                          }
                          className="linear-transition cursor-pointer rounded-[var(--radius-block)] px-2 py-1 font-mono text-[11px] font-medium text-[var(--text-muted)] hover:bg-[var(--bg-control-hover)] hover:text-[var(--text-primary)]"
                        >
                          JSON
                        </button>
                      </div>
                    </div>
                  );
                })
              )}
            </div>
          </section>
        </div>
      </div>
    </div>
  );
}
