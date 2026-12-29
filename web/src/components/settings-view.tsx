"use client";

import React, { useMemo, useRef } from "react";
import {
  AlertCircle,
  AlertTriangle,
  BarChart2,
  Bell,
  Check,
  Database,
  FileText,
  Layers,
  Plug,
  ShieldCheck,
  Sparkles,
  X,
} from "lucide-react";
import type { DocumentRecord, HealthResponse } from "@/lib/api-types";
import type { WorkspacePreferences } from "@/lib/workspace-types";
import { LinearToggle } from "./audit-brand-icon";

export interface SettingsViewProps {
  health: HealthResponse;
  backendOnline: boolean;
  documents: DocumentRecord[];
  preferences: WorkspacePreferences;
  onUpdatePreferences: (patch: Partial<WorkspacePreferences>) => void;
  onOpenDocuments: () => void;
  onUploadPdf: (file: File) => void;
  uploadError: string | null;
  onDismissUploadError: () => void;
  onRefreshHealth: () => Promise<void>;
  isRefreshingHealth: boolean;
  isUploading: boolean;
}

function formatDocumentsSummary(documents: DocumentRecord[]): string {
  if (documents.length === 0) {
    return "No indexed filings yet";
  }

  const count = documents.length;
  const companies = Array.from(
    new Set(documents.map((d) => d.company.trim()).filter(Boolean)),
  );
  const docTypes = Array.from(
    new Set(documents.map((d) => d.doc_type.trim()).filter(Boolean)),
  );
  const years = documents
    .map((d) => d.fiscal_year)
    .filter((y) => Number.isFinite(y) && y > 0)
    .sort((a, b) => a - b);

  const descriptorParts: string[] = [];
  if (companies.length === 1) {
    descriptorParts.push(companies[0]);
  }
  if (docTypes.length === 1) {
    descriptorParts.push(docTypes[0]);
  }

  const filingWord = count === 1 ? "filing" : "filings";
  const prefix =
    descriptorParts.length > 0
      ? `${count} indexed ${descriptorParts.join(" ")} ${filingWord}`
      : `${count} indexed ${filingWord}`;

  if (years.length === 0) {
    return prefix;
  }

  const minYear = years[0];
  const maxYear = years[years.length - 1];
  const yearRange =
    minYear === maxYear ? `FY${minYear}` : `FY${minYear}–FY${maxYear}`;

  return `${prefix} · ${yearRange}`;
}

export function SettingsView({
  health,
  backendOnline,
  documents,
  preferences,
  onUpdatePreferences,
  onOpenDocuments,
  onUploadPdf,
  uploadError,
  onDismissUploadError,
  onRefreshHealth,
  isRefreshingHealth,
  isUploading,
}: SettingsViewProps) {
  const fileInputRef = useRef<HTMLInputElement | null>(null);

  const documentsSummary = useMemo(
    () => formatDocumentsSummary(documents),
    [documents],
  );

  const handleFileChange = (event: React.ChangeEvent<HTMLInputElement>) => {
    const file = event.target.files?.[0];
    if (file) {
      onUploadPdf(file);
    }
    event.target.value = "";
  };

  return (
    <div className="linear-panel-reveal h-full overflow-y-auto">
      <div className="mx-auto max-w-[660px] px-6 py-10">
        <header>
          <h1 className="m-0 text-[22px] font-semibold leading-[28px] tracking-[-0.02em] text-[var(--text-primary)]">
            Connections &amp; Settings
          </h1>
          <p className="mt-1 mb-0 text-[12px] leading-[18px] text-[var(--text-muted)]">
            Manage filing sources, local backend configuration, and audit notifications.
          </p>
        </header>

        <section aria-labelledby="settings-data-sources">
          <h2
            id="settings-data-sources"
            className="mt-6 mb-2 text-[13px] font-semibold leading-[18px] text-[var(--text-primary)]"
          >
            Data sources
          </h2>

          {uploadError && (
            <div
              role="alert"
              className="mb-2.5 flex items-center justify-between gap-2 rounded-[8px] border border-[rgba(243,78,82,0.28)] bg-[var(--semantic-red-surface)] px-3 py-2 text-[12px] text-[var(--semantic-red-ink)]"
            >
              <span className="flex items-center gap-2">
                <AlertCircle className="h-3.5 w-3.5 shrink-0" aria-hidden="true" />
                <span>{uploadError}</span>
              </span>
              <button
                type="button"
                aria-label="Dismiss upload error"
                onClick={onDismissUploadError}
                className="inline-flex h-5 w-5 shrink-0 cursor-pointer items-center justify-center rounded hover:bg-white/10"
              >
                <X className="h-3 w-3" aria-hidden="true" />
              </button>
            </div>
          )}

          <div className="linear-settings-group">
            <div className="linear-settings-row">
              <div className="flex min-w-0 items-center gap-3">
                <Database
                  size={16}
                  strokeWidth={1.7}
                  aria-hidden="true"
                  className="shrink-0 text-[var(--icon-accent-indigo)]"
                />
                <div className="min-w-0">
                  <div className="text-[13px] font-medium leading-[18px] text-[var(--text-primary)]">
                    Local PDFs
                  </div>
                  <div className="tabular-nums mt-0.5 text-[12px] leading-[17px] text-[var(--text-muted)]">
                    {documentsSummary}
                  </div>
                </div>
              </div>
              <button
                type="button"
                onClick={onOpenDocuments}
                className="linear-transition inline-flex h-[28px] shrink-0 cursor-pointer items-center justify-center rounded-[7px] border border-[var(--border-solid)] bg-[var(--bg-control)] px-3 text-[12px] font-medium text-[var(--text-primary)] hover:border-[var(--border-solid-hover)] hover:bg-[var(--bg-control-hover)]"
              >
                Open documents
              </button>
            </div>

            <div className="linear-settings-row">
              <div className="flex min-w-0 items-center gap-3">
                <FileText
                  size={16}
                  strokeWidth={1.7}
                  aria-hidden="true"
                  className="shrink-0 text-[var(--icon-accent-indigo)]"
                />
                <div className="min-w-0">
                  <div className="text-[13px] font-medium leading-[18px] text-[var(--text-primary)]">
                    Ingest new filing
                  </div>
                  <div className="mt-0.5 text-[12px] leading-[17px] text-[var(--text-muted)]">
                    Extract text, financial tables, OCR, and chart crops locally
                  </div>
                </div>
              </div>
              <input
                ref={fileInputRef}
                type="file"
                accept="application/pdf,.pdf"
                onChange={handleFileChange}
                className="sr-only"
                tabIndex={-1}
                aria-label="Upload PDF filing"
              />
              <button
                type="button"
                disabled={isUploading}
                onClick={() => fileInputRef.current?.click()}
                className="linear-transition inline-flex h-[28px] shrink-0 cursor-pointer items-center justify-center rounded-full bg-[var(--accent-primary)] px-3 text-[12px] font-medium text-white hover:bg-[var(--accent-hover)] disabled:cursor-not-allowed disabled:opacity-60"
              >
                {isUploading ? "Uploading…" : "Upload PDF"}
              </button>
            </div>
          </div>
        </section>

        <section aria-labelledby="settings-retrieval-models">
          <h2
            id="settings-retrieval-models"
            className="mt-6 mb-2 text-[13px] font-semibold leading-[18px] text-[var(--text-primary)]"
          >
            Retrieval &amp; models
          </h2>
          <div className="linear-settings-group">
            <div className="linear-settings-row">
              <div className="flex min-w-0 items-center gap-3">
                <Plug
                  size={16}
                  strokeWidth={1.7}
                  aria-hidden="true"
                  className="shrink-0 text-[var(--icon-accent-sky)]"
                />
                <div className="min-w-0">
                  <div className="text-[13px] font-medium leading-[18px] text-[var(--text-primary)]">
                    Local API &amp; Ollama
                  </div>
                  <div className="mt-0.5 text-[12px] leading-[17px] text-[var(--text-muted)]">
                    AuditProof API · localhost:8000 · provider{" "}
                    <span className="font-mono text-[var(--text-secondary)]">
                      {health.llm_provider}
                    </span>
                  </div>
                </div>
              </div>
              <div className="flex shrink-0 items-center gap-2.5">
                <span className="inline-flex items-center gap-1.5 text-[12px] font-medium text-[var(--text-secondary)]">
                  <span
                    aria-hidden="true"
                    className={`h-[6px] w-[6px] rounded-full ${
                      backendOnline ? "bg-[#37b24f]" : "bg-[var(--text-quiet)]"
                    }`}
                  />
                  {backendOnline ? "API reachable" : "Offline · Demo"}
                </span>
                <button
                  type="button"
                  disabled={isRefreshingHealth}
                  onClick={() => void onRefreshHealth()}
                  className="linear-transition inline-flex h-[24px] cursor-pointer items-center justify-center rounded-[6px] px-2 text-[11px] font-medium text-[var(--text-muted)] hover:bg-[var(--bg-control-hover)] hover:text-[var(--text-primary)] disabled:cursor-not-allowed disabled:opacity-50"
                >
                  {isRefreshingHealth ? "Checking…" : "Check"}
                </button>
              </div>
            </div>

            <div className="linear-settings-row">
              <div className="flex min-w-0 items-center gap-3">
                <Sparkles
                  size={16}
                  strokeWidth={1.7}
                  aria-hidden="true"
                  className="shrink-0 text-[var(--icon-accent-sky)]"
                />
                <div className="min-w-0">
                  <div className="text-[13px] font-medium leading-[18px] text-[var(--text-primary)]">
                    Answer model
                  </div>
                  <div className="mt-0.5 text-[12px] leading-[17px] text-[var(--text-muted)]">
                    Configured via backend environment for answers and entailment
                  </div>
                </div>
              </div>
              <code className="shrink-0 rounded-[6px] border border-[var(--border-hairline)] bg-[var(--bg-base)] px-2.5 py-1 font-mono text-[12px] text-[var(--text-secondary)]">
                {health.llm_model}
              </code>
            </div>

            <div className="linear-settings-row">
              <div className="flex min-w-0 items-center gap-3">
                <Layers
                  size={16}
                  strokeWidth={1.7}
                  aria-hidden="true"
                  className="shrink-0 text-[var(--icon-accent-indigo)]"
                />
                <div className="min-w-0">
                  <div className="text-[13px] font-medium leading-[18px] text-[var(--text-primary)]">
                    Retrieval pipeline
                  </div>
                  <div className="mt-0.5 text-[12px] leading-[17px] text-[var(--text-muted)]">
                    Metadata pre-filters, BM25, dense vectors, and cross-encoder
                    reranker
                  </div>
                </div>
              </div>
              <span className="shrink-0 text-[12px] font-medium text-[var(--text-secondary)]">
                Hybrid search
              </span>
            </div>

            <div className="linear-settings-row">
              <div className="flex min-w-0 items-center gap-3">
                <ShieldCheck
                  size={16}
                  strokeWidth={1.7}
                  aria-hidden="true"
                  className="shrink-0 text-[var(--icon-accent-sky)]"
                />
                <div className="min-w-0">
                  <div className="text-[13px] font-medium leading-[18px] text-[var(--text-primary)]">
                    Verification gate
                  </div>
                  <div className="mt-0.5 text-[12px] leading-[17px] text-[var(--text-muted)]">
                    Stage 1 deterministic grounding and Stage 2 entailment enforced on
                    every query
                  </div>
                </div>
              </div>
              <span className="inline-flex shrink-0 items-center gap-1.5 text-[12px] font-medium text-[var(--semantic-green-soft)]">
                <Check
                  size={13}
                  strokeWidth={2.2}
                  aria-hidden="true"
                  className="text-[var(--semantic-green-ink)]"
                />
                Strict audit
              </span>
            </div>

            <div className="linear-settings-row">
              <div className="flex min-w-0 items-center gap-3">
                <BarChart2
                  size={16}
                  strokeWidth={1.7}
                  aria-hidden="true"
                  className="shrink-0 text-[var(--icon-accent-amber)]"
                />
                <div className="min-w-0">
                  <div className="text-[13px] font-medium leading-[18px] text-[var(--text-primary)]">
                    Chart extraction
                  </div>
                  <div className="mt-0.5 text-[12px] leading-[17px] text-[var(--text-muted)]">
                    Vision model estimates stay inferred until corroborated by
                    table or text
                  </div>
                </div>
              </div>
              <span className="shrink-0 text-[12px] font-medium text-[var(--semantic-amber-soft)]">
                Inferred only
              </span>
            </div>
          </div>
        </section>

        <section aria-labelledby="settings-notifications">
          <h2
            id="settings-notifications"
            className="mt-6 mb-2 text-[13px] font-semibold leading-[18px] text-[var(--text-primary)]"
          >
            Notifications
          </h2>
          <div className="linear-settings-group">
            <div className="linear-settings-row">
              <div className="flex min-w-0 items-center gap-3">
                <Bell
                  size={16}
                  strokeWidth={1.7}
                  aria-hidden="true"
                  className="shrink-0 text-[var(--icon-accent-violet)]"
                />
                <div className="min-w-0">
                  <div className="text-[13px] font-medium leading-[18px] text-[var(--text-primary)]">
                    Ingestion updates
                  </div>
                  <div className="mt-0.5 text-[12px] leading-[17px] text-[var(--text-muted)]">
                    Notify when a PDF finishes indexing or encounters an error
                  </div>
                </div>
              </div>
              <LinearToggle
                checked={preferences.notifyIngestion}
                onChange={(checked) =>
                  onUpdatePreferences({ notifyIngestion: checked })
                }
                ariaLabel="Ingestion updates"
              />
            </div>

            <div className="linear-settings-row">
              <div className="flex min-w-0 items-center gap-3">
                <AlertTriangle
                  size={16}
                  strokeWidth={1.7}
                  aria-hidden="true"
                  className="shrink-0 text-[var(--icon-accent-violet)]"
                />
                <div className="min-w-0">
                  <div className="text-[13px] font-medium leading-[18px] text-[var(--text-primary)]">
                    Abstained audits
                  </div>
                  <div className="mt-0.5 text-[12px] leading-[17px] text-[var(--text-muted)]">
                    Notify when a query abstains due to missing or conflicting
                    evidence
                  </div>
                </div>
              </div>
              <LinearToggle
                checked={preferences.notifyAbstained}
                onChange={(checked) =>
                  onUpdatePreferences({ notifyAbstained: checked })
                }
                ariaLabel="Abstained audits"
              />
            </div>
          </div>
        </section>
      </div>
    </div>
  );
}
