"use client";

import React, { useEffect, useState } from "react";
import { useTheme } from "next-themes";
import {
  IconCheck,
  IconCircleCheckFilled,
  IconCpu,
  IconDatabase,
  IconDeviceDesktop,
  IconEye,
  IconFileText,
  IconLock,
  IconMoon,
  IconRefresh,
  IconScan,
  IconShieldCheck,
  IconSun,
  IconTable,
  IconTrash,
} from "@tabler/icons-react";
import type { HealthResponse } from "@/lib/api-types";
import {
  WORKSPACE_COLORS,
  WORKSPACE_ICONS,
  getWorkspaceColorStyle,
  getWorkspaceIconComponent,
  resolveWorkspaceIconKey,
  type WorkspaceColorKey,
  type WorkspaceIconKey,
} from "@/lib/workspace-theme";
import type {
  CompanyWorkspace,
  WorkspacePreferences,
} from "@/lib/workspace-types";
import { Button } from "@/components/ui/button";
import { Badge } from "@/components/ui/badge";
import {
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
} from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import {
  Select,
  SelectContent,
  SelectGroup,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select";
import { Separator } from "@/components/ui/separator";
import { Switch } from "@/components/ui/switch";
import { cn } from "@/lib/utils";
import { DEMO_CHAT_MODELS } from "./chat-view";

export interface SettingsViewProps {
  workspace: CompanyWorkspace | null;
  documentCount: number;
  health: HealthResponse | null;
  backendOnline: boolean;
  availableModels?: string[];
  llmReachable?: boolean;
  checkingHealth: boolean;
  preferences: WorkspacePreferences;
  onRefreshHealth: () => void;
  onRenameWorkspace: (
    workspaceId: string,
    updates: {
      name: string;
      ticker: string;
      description: string;
      icon?: WorkspaceIconKey;
      color?: WorkspaceColorKey;
    },
  ) => void;
  onRequestDeleteWorkspace: (workspace: CompanyWorkspace) => void;
  onUpdatePreferences: (patch: Partial<WorkspacePreferences>) => void;
}

const LOCAL_STACK = [
  { name: "PyMuPDF", role: "Lane 1 · Digital text & coordinates", icon: IconFileText, checkable: false },
  { name: "pdfplumber + PyMuPDF", role: "Lane 2 · Audited financial tables", icon: IconTable, checkable: false },
  { name: "RapidOCR", role: "Lane 3 · Scanned page fallback", icon: IconScan, checkable: false },
  { name: "Ollama Vision", role: "Lane 4 · Chart crops (INFERRED)", icon: IconEye, checkable: true },
  { name: "SQLite FTS5", role: "Local audit runs & BM25 index", icon: IconDatabase, checkable: true },
  { name: "AST Python Sandbox", role: "Deterministic zero-mental-math", icon: IconCpu, checkable: true },
];

function normalizeWorkspaceColorKey(color?: string): WorkspaceColorKey {
  if (!color) return "obsidian";
  const normalized = color.trim().toLowerCase();
  const match = WORKSPACE_COLORS.find((entry) => entry.key === normalized);
  return match?.key ?? "obsidian";
}

export function SettingsView({
  workspace,
  documentCount,
  health,
  backendOnline,
  availableModels,
  llmReachable = health?.llm_reachable ?? false,
  checkingHealth,
  preferences,
  onRefreshHealth,
  onRenameWorkspace,
  onRequestDeleteWorkspace,
  onUpdatePreferences,
}: SettingsViewProps) {
  const { theme, setTheme } = useTheme();
  const [themeMounted, setThemeMounted] = useState(false);
  useEffect(() => {
    setThemeMounted(true);
  }, []);
  const activeTheme = themeMounted ? (theme ?? "dark") : "dark";

  const [name, setName] = useState(workspace?.name ?? "");
  const [ticker, setTicker] = useState(workspace?.ticker ?? "");
  const [description, setDescription] = useState(workspace?.description ?? "");
  const [icon, setIcon] = useState<WorkspaceIconKey>(() =>
    resolveWorkspaceIconKey(workspace?.icon, workspace?.ticker),
  );
  const [color, setColor] = useState<WorkspaceColorKey>(() =>
    normalizeWorkspaceColorKey(workspace?.color),
  );
  const models = availableModels ?? DEMO_CHAT_MODELS.map((model) => model.id);
  const engineOnline = backendOnline && llmReachable;
  const connectionLabel = engineOnline
    ? `Local · ${preferences.selectedModel}`
    : backendOnline ? "API online · Ollama offline" : "Offline demo · Local";

  const colorStyle = getWorkspaceColorStyle(color);
  const PreviewIcon = getWorkspaceIconComponent(icon);
  const selectedIconLabel =
    WORKSPACE_ICONS.find((item) => item.key === icon)?.label ?? "Building";

  useEffect(() => {
    if (workspace) {
      setName(workspace.name);
      setTicker(workspace.ticker);
      setDescription(workspace.description);
      setIcon(resolveWorkspaceIconKey(workspace.icon, workspace.ticker));
      setColor(normalizeWorkspaceColorKey(workspace.color));
    } else {
      setName("");
      setTicker("");
      setDescription("");
      setIcon("building");
      setColor("obsidian");
    }
  }, [
    workspace?.id,
    workspace?.name,
    workspace?.ticker,
    workspace?.description,
    workspace?.icon,
    workspace?.color,
  ]);

  const isIdentityDirty = workspace
    ? name.trim() !== workspace.name.trim() ||
      ticker.trim().toUpperCase() !== workspace.ticker.trim().toUpperCase() ||
      description.trim() !== workspace.description.trim() ||
      icon !== resolveWorkspaceIconKey(workspace.icon, workspace.ticker) ||
      color !== normalizeWorkspaceColorKey(workspace.color)
    : false;

  function handleSaveIdentity(e: React.FormEvent) {
    e.preventDefault();
    if (!workspace || !name.trim()) return;
    onRenameWorkspace(workspace.id, {
      name: name.trim(),
      ticker: ticker.trim().toUpperCase().slice(0, 6) || workspace.ticker,
      description: description.trim(),
      icon,
      color,
    });
  }

  return (
    <div className="flex-1 overflow-y-auto px-6 py-8 lg:px-10">
      <div className="mx-auto flex w-full max-w-[820px] flex-col gap-8">
        <div className="flex flex-col gap-1.5">
          <h1 className="text-2xl font-semibold tracking-tight text-foreground">
            Workspace &amp; Engine Settings
          </h1>
          <p className="text-sm text-muted-foreground">
            Manage workspace identity, local Ollama model routing, and AuditProof verification guardrails.
          </p>
        </div>

        {/* Workspace Identity & Rename */}
        {workspace && (
          <Card>
            <CardHeader>
              <CardTitle className="text-base font-semibold">
                Workspace identity
              </CardTitle>
              <CardDescription>
                Customize this workspace&apos;s name, icon, accent color, ticker code, or description.
              </CardDescription>
            </CardHeader>
            <CardContent>
              <form onSubmit={handleSaveIdentity} className="flex flex-col gap-5">
                <div className="flex flex-col gap-4 sm:flex-row sm:items-end">
                  <div
                    title={`${colorStyle.label} · ${selectedIconLabel}`}
                    className={cn(
                      "flex size-12 shrink-0 items-center justify-center rounded-xl transition-colors",
                      colorStyle.badgeClass,
                    )}
                  >
                    <PreviewIcon className="size-6" stroke={1.8} />
                  </div>
                  <div className="grid flex-1 grid-cols-1 gap-4 sm:grid-cols-3">
                    <div className="flex flex-col gap-2 sm:col-span-2">
                      <Label htmlFor="settings-ws-name">Workspace name</Label>
                      <Input
                        id="settings-ws-name"
                        value={name}
                        onChange={(e) => setName(e.target.value)}
                        required
                      />
                    </div>
                    <div className="flex flex-col gap-2">
                      <Label htmlFor="settings-ws-ticker">Ticker / code</Label>
                      <Input
                        id="settings-ws-ticker"
                        value={ticker}
                        onChange={(e) => setTicker(e.target.value)}
                        maxLength={6}
                        className="font-mono uppercase"
                      />
                    </div>
                  </div>
                </div>

                <div className="flex flex-col gap-2">
                  <Label htmlFor="settings-ws-desc">Description</Label>
                  <Input
                    id="settings-ws-desc"
                    value={description}
                    onChange={(e) => setDescription(e.target.value)}
                  />
                </div>

                <div className="flex flex-col gap-4 rounded-xl border border-border/80 bg-muted/25 p-4">
                  <div className="flex flex-col gap-2">
                    <div className="flex items-center justify-between">
                      <span className="text-xs font-medium text-muted-foreground">
                        Icon
                      </span>
                      <span className="text-xs text-muted-foreground">
                        {selectedIconLabel}
                      </span>
                    </div>
                    <div
                      className="flex flex-wrap gap-1.5"
                      role="group"
                      aria-label="Workspace icon"
                    >
                      {WORKSPACE_ICONS.map((item) => {
                        const Icon = getWorkspaceIconComponent(item.key);
                        const selected = icon === item.key;
                        return (
                          <button
                            key={item.key}
                            type="button"
                            aria-label={item.label}
                            aria-pressed={selected}
                            title={item.label}
                            onClick={() => setIcon(item.key)}
                            className={cn(
                              "flex size-9 cursor-pointer items-center justify-center rounded-lg border transition-colors focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring",
                              selected
                                ? "border-foreground/50 bg-accent text-foreground"
                                : "border-border/70 bg-background/60 text-muted-foreground hover:border-foreground/25 hover:bg-muted/70 hover:text-foreground",
                            )}
                          >
                            <Icon className="size-4" stroke={1.8} />
                          </button>
                        );
                      })}
                    </div>
                  </div>

                  <Separator />

                  <div className="flex flex-col gap-2">
                    <div className="flex items-center justify-between">
                      <span className="text-xs font-medium text-muted-foreground">
                        Accent color
                      </span>
                      <span className="text-xs text-muted-foreground">
                        {colorStyle.label}
                      </span>
                    </div>
                    <div
                      className="flex flex-wrap items-center gap-2.5"
                      role="group"
                      aria-label="Workspace accent color"
                    >
                      {WORKSPACE_COLORS.map((c) => {
                        const selected = color === c.key;
                        return (
                          <button
                            key={c.key}
                            type="button"
                            aria-label={c.label}
                            aria-pressed={selected}
                            title={c.label}
                            onClick={() => setColor(c.key)}
                            className={cn(
                              "flex size-6 cursor-pointer items-center justify-center rounded-full transition-transform hover:scale-110 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring focus-visible:ring-offset-2 focus-visible:ring-offset-background",
                              c.swatchClass,
                              selected &&
                                cn("ring-2 ring-offset-2 ring-offset-background", c.ringClass),
                            )}
                          >
                            {selected && (
                              <IconCheck
                                className={cn(
                                  "size-3.5",
                                  c.key === "obsidian"
                                    ? "text-background"
                                    : "text-zinc-950",
                                )}
                                stroke={2.75}
                              />
                            )}
                          </button>
                        );
                      })}
                    </div>
                  </div>
                </div>

                <div className="flex flex-wrap items-center justify-between gap-4 pt-2">
                  <span className="font-mono text-xs text-muted-foreground">
                    {workspace.id} · {documentCount}{" "}
                    {documentCount === 1 ? "PDF" : "PDFs"} · Local storage only
                  </span>
                  <div className="flex items-center gap-2.5">
                    <Button
                      type="button"
                      variant="outline"
                      onClick={() => onRequestDeleteWorkspace(workspace)}
                      className="gap-2 text-red-600 hover:text-red-700 dark:text-red-400 dark:hover:text-red-300"
                    >
                      <IconTrash className="size-4" stroke={1.75} />
                      Delete workspace
                    </Button>
                    <Button
                      type="submit"
                      disabled={!name.trim() || !isIdentityDirty}
                    >
                      Save changes
                    </Button>
                  </div>
                </div>
              </form>
            </CardContent>
          </Card>
        )}

        {/* Appearance & Theme */}
        <Card>
          <CardHeader>
            <CardTitle className="text-base font-semibold">
              Appearance
            </CardTitle>
            <CardDescription>
              Switch between Obsidian dark mode, Editorial light mode, or follow your operating system preference.
            </CardDescription>
          </CardHeader>
          <CardContent>
            <div className="flex flex-wrap items-center justify-between gap-4">
              <div className="flex flex-col gap-1">
                <span className="text-sm font-medium text-foreground">
                  Interface theme
                </span>
                <span className="text-xs text-muted-foreground">
                  Also accessible anytime from the top-right header bar or Ctrl K search.
                </span>
              </div>
              <div
                role="group"
                aria-label="Interface theme"
                className="inline-flex items-center gap-1 rounded-lg border border-border bg-muted/50 p-1"
              >
                {(
                  [
                    { id: "dark", label: "Dark", Icon: IconMoon },
                    { id: "light", label: "Light", Icon: IconSun },
                    { id: "system", label: "System", Icon: IconDeviceDesktop },
                  ] as const
                ).map(({ id, label, Icon }) => {
                  const selected = activeTheme === id;
                  return (
                    <button
                      key={id}
                      type="button"
                      aria-pressed={selected}
                      onClick={() => setTheme(id)}
                      className={cn(
                        "inline-flex h-8 cursor-pointer items-center gap-1.5 rounded-md px-3 text-xs font-medium transition-colors",
                        selected
                          ? "bg-primary text-primary-foreground shadow-xs"
                          : "text-muted-foreground hover:bg-background/70 hover:text-foreground",
                      )}
                    >
                      <Icon className="size-3.5" stroke={1.8} />
                      <span>{label}</span>
                    </button>
                  );
                })}
              </div>
            </div>
          </CardContent>
        </Card>

        {/* Verification & Local LLM Engine */}
        <Card>
          <CardHeader className="flex flex-row items-center justify-between gap-4">
            <div className="flex flex-col gap-1.5">
              <CardTitle className="text-base font-semibold">
                Local API &amp; Verification Guardrails
              </CardTitle>
              <CardDescription>
                100% local-first execution via FastAPI (<code className="font-mono">localhost:8000</code>) and Ollama.
              </CardDescription>
            </div>
            <Button
              type="button"
              variant="outline"
              size="sm"
              onClick={onRefreshHealth}
              disabled={checkingHealth}
              className="gap-2"
            >
              <IconRefresh
                className={`size-4 ${checkingHealth ? "animate-spin" : ""}`}
                stroke={1.75}
              />
              Check health
            </Button>
          </CardHeader>
          <CardContent className="flex flex-col gap-5">
            <div className="flex flex-wrap items-center justify-between gap-3">
              <div className="flex flex-col gap-1">
                <span className="text-sm font-medium text-foreground">
                  Local API &amp; Ollama Connection
                </span>
                <span className="text-xs text-muted-foreground">
                  {backendOnline
                    ? `${health?.documents_indexed ?? documentCount} docs indexed`
                    : "Start the local FastAPI server to load indexed filings."}
                </span>
                {backendOnline && !llmReachable && (
                  <span className="text-xs text-muted-foreground">Start Ollama to run live audits.</span>
                )}
              </div>
              <Badge
                variant="outline"
                className={cn(
                  "gap-1.5",
                  engineOnline
                    ? "border-emerald-500/30 bg-emerald-500/10 text-emerald-700 dark:text-emerald-400"
                    : "border-amber-500/30 bg-amber-500/10 text-amber-700 dark:text-amber-400",
                )}
              >
                <span aria-hidden="true" className={cn("size-2 rounded-full", engineOnline ? "bg-emerald-400" : "bg-amber-400")} />
                {connectionLabel}
              </Badge>
            </div>

            <Separator />

            <div className="flex flex-wrap items-center justify-between gap-4">
              <div className="flex flex-col gap-1">
                <Label htmlFor="ollama-model-select" className="text-sm font-medium">
                  Local Ollama Model
                </Label>
                <span className="text-xs text-muted-foreground">
                  Used for routing, claim generation, and Stage 2 entailment verification.
                </span>
              </div>
              <Select
                value={preferences.selectedModel}
                onValueChange={(v) => onUpdatePreferences({ selectedModel: v })}
              >
                <SelectTrigger id="ollama-model-select" className="w-52 font-mono text-xs">
                  <SelectValue />
                </SelectTrigger>
                <SelectContent>
                  <SelectGroup>
                    {models.map((model) => <SelectItem key={model} value={model}>{model}</SelectItem>)}
                  </SelectGroup>
                </SelectContent>
              </Select>
            </div>

            <Separator />

            <div className="flex items-center justify-between gap-4">
              <div className="flex flex-col gap-1">
                <Label htmlFor="toggle-strict-mode" className="text-sm font-medium">
                  Strict Verification Mode
                </Label>
                <span className="text-xs text-muted-foreground">
                  Enforce Two-Stage Gate and return hard ABSTAINED if any citation or calculation fails.
                </span>
              </div>
              <Switch
                id="toggle-strict-mode"
                aria-label="Strict Verification Mode"
                checked={preferences.strictMode}
                onCheckedChange={(v) => onUpdatePreferences({ strictMode: v })}
              />
            </div>

            <Separator />

            <div className="flex items-center justify-between gap-4">
              <div className="flex flex-col gap-1">
                <span className="text-sm font-medium text-foreground">
                  Chart Honesty (VLM Guard)
                </span>
                <span className="text-xs text-muted-foreground">
                  Tag chart_vlm extractions as INFERRED and block exact-number promotion without table proof.
                </span>
              </div>
              <Badge
                variant="outline"
                className="shrink-0 gap-1.5 border-emerald-500/30 bg-emerald-500/10 px-2.5 py-1 text-xs font-medium text-emerald-700 dark:text-emerald-400"
              >
                <IconLock className="size-3.5" stroke={1.9} />
                Always enforced
              </Badge>
            </div>

            <Separator />

            <div className="flex items-center justify-between gap-4">
              <div className="flex flex-col gap-1">
                <Label htmlFor="toggle-ingest-notify" className="text-sm font-medium">
                  Ingestion toast updates
                </Label>
                <span className="text-xs text-muted-foreground">
                  Show toast confirmations when filings finish 4-lane indexing or metadata edits save.
                </span>
              </div>
              <Switch
                id="toggle-ingest-notify"
                aria-label="Ingestion updates"
                checked={preferences.notifyIngestion}
                onCheckedChange={(v) =>
                  onUpdatePreferences({ notifyIngestion: v })
                }
              />
            </div>
          </CardContent>
        </Card>

        {/* 4-Lane Local Pipeline Stack */}
        <Card>
          <CardHeader>
            <CardTitle className="flex items-center gap-2 text-base font-semibold">
              <IconShieldCheck className="size-5 text-muted-foreground" stroke={1.75} />
              Local Pipeline Architecture
            </CardTitle>
            <CardDescription>
              Zero cloud dependencies — all parsing, math execution, and retrieval stay on this machine.
            </CardDescription>
          </CardHeader>
          <CardContent className="grid grid-cols-1 gap-4 sm:grid-cols-2 lg:grid-cols-3">
            {LOCAL_STACK.map((item) => {
              const Icon = item.icon;
              const isOllamaDependent = item.name === "Ollama Vision";
              const isProbedReady = isOllamaDependent
                ? engineOnline
                : item.checkable && backendOnline;
              const statusTitle = isOllamaDependent
                ? engineOnline
                  ? "Ollama reachable"
                  : backendOnline
                    ? "Ollama offline"
                    : "Local backend offline"
                : !backendOnline
                  ? "Local backend offline"
                  : item.checkable
                    ? "Active via local FastAPI backend"
                    : "Configured locally (not individually health-probed)";
              return (
                <div
                  key={item.name}
                  className="flex flex-col gap-2 rounded-xl border border-border bg-background p-4"
                >
                  <div className="flex items-center justify-between">
                    <Icon className="size-5 text-foreground" stroke={1.75} />
                    {isProbedReady ? (
                      <span title={statusTitle} aria-label={statusTitle} className="inline-flex">
                        <IconCircleCheckFilled className="size-4 text-emerald-600 dark:text-emerald-400" />
                      </span>
                    ) : !backendOnline || isOllamaDependent ? (
                      <span
                        title={statusTitle}
                        className="size-2.5 rounded-full bg-amber-400"
                      />
                    ) : (
                      <span
                        title={statusTitle}
                        className="size-2.5 rounded-full bg-zinc-500"
                      />
                    )}
                  </div>
                  <span className="text-sm font-semibold text-foreground">
                    {item.name}
                  </span>
                  <span className="text-xs text-muted-foreground">
                    {item.role}
                  </span>
                </div>
              );
            })}
          </CardContent>
        </Card>
      </div>
    </div>
  );
}
