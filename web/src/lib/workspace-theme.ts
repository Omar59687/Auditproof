import type { ComponentType } from "react";
import {
  IconBook2,
  IconBrandApple,
  IconBrandWindows,
  IconBriefcase,
  IconBuildingSkyscraper,
  IconChartBar,
  IconCoins,
  IconCpu,
  IconFlask,
  IconScale,
  IconShieldCheck,
  IconSparkles,
  IconWorld,
} from "@tabler/icons-react";

export type WorkspaceIconKey =
  | "building"
  | "briefcase"
  | "chart"
  | "scale"
  | "cpu"
  | "globe"
  | "shield"
  | "book"
  | "coins"
  | "flask"
  | "apple"
  | "windows"
  | "sparkles";

export type WorkspaceColorKey =
  | "obsidian"
  | "emerald"
  | "cobalt"
  | "violet"
  | "amber"
  | "rose"
  | "cyan"
  | "slate";

export interface WorkspaceIconOption {
  key: WorkspaceIconKey;
  label: string;
}

export interface WorkspaceColorStyle {
  key: WorkspaceColorKey;
  label: string;
  swatchClass: string;
  badgeClass: string;
  subtleBadgeClass: string;
  ringClass: string;
  dotClass: string;
}

export type WorkspaceIconComponent = ComponentType<{
  className?: string;
  size?: number | string;
  stroke?: number | string;
}>;

export const WORKSPACE_ICONS: WorkspaceIconOption[] = [
  { key: "building", label: "Building" },
  { key: "briefcase", label: "Briefcase" },
  { key: "chart", label: "Analytics" },
  { key: "scale", label: "Audit" },
  { key: "cpu", label: "Technology" },
  { key: "globe", label: "Global" },
  { key: "shield", label: "Compliance" },
  { key: "book", label: "Library" },
  { key: "coins", label: "Treasury" },
  { key: "flask", label: "Research" },
  { key: "apple", label: "Apple" },
  { key: "windows", label: "Windows" },
  { key: "sparkles", label: "Sparkles" },
];

export const WORKSPACE_ICON_COMPONENTS: Record<
  WorkspaceIconKey,
  WorkspaceIconComponent
> = {
  building: IconBuildingSkyscraper,
  briefcase: IconBriefcase,
  chart: IconChartBar,
  scale: IconScale,
  cpu: IconCpu,
  globe: IconWorld,
  shield: IconShieldCheck,
  book: IconBook2,
  coins: IconCoins,
  flask: IconFlask,
  apple: IconBrandApple,
  windows: IconBrandWindows,
  sparkles: IconSparkles,
};

export const WORKSPACE_COLORS: WorkspaceColorStyle[] = [
  {
    key: "obsidian",
    label: "Obsidian",
    swatchClass: "bg-foreground",
    badgeClass: "bg-foreground text-background",
    subtleBadgeClass: "border border-border bg-background text-foreground",
    ringClass: "ring-foreground/50",
    dotClass: "bg-foreground",
  },
  {
    key: "emerald",
    label: "Emerald",
    swatchClass: "bg-emerald-500 dark:bg-emerald-400",
    badgeClass:
      "bg-emerald-500/15 text-emerald-700 border border-emerald-500/30 dark:bg-emerald-500/20 dark:text-emerald-300 dark:border-emerald-500/35",
    subtleBadgeClass:
      "border border-emerald-500/25 bg-emerald-500/10 text-emerald-700 dark:text-emerald-300",
    ringClass: "ring-emerald-500/60 dark:ring-emerald-400/60",
    dotClass: "bg-emerald-500 dark:bg-emerald-400",
  },
  {
    key: "cobalt",
    label: "Cobalt",
    swatchClass: "bg-blue-500 dark:bg-blue-400",
    badgeClass:
      "bg-blue-500/15 text-blue-700 border border-blue-500/30 dark:bg-blue-500/20 dark:text-blue-300 dark:border-blue-500/35",
    subtleBadgeClass:
      "border border-blue-500/25 bg-blue-500/10 text-blue-700 dark:text-blue-300",
    ringClass: "ring-blue-500/60 dark:ring-blue-400/60",
    dotClass: "bg-blue-500 dark:bg-blue-400",
  },
  {
    key: "violet",
    label: "Violet",
    swatchClass: "bg-violet-500 dark:bg-violet-400",
    badgeClass:
      "bg-violet-500/15 text-violet-700 border border-violet-500/30 dark:bg-violet-500/20 dark:text-violet-300 dark:border-violet-500/35",
    subtleBadgeClass:
      "border border-violet-500/25 bg-violet-500/10 text-violet-700 dark:text-violet-300",
    ringClass: "ring-violet-500/60 dark:ring-violet-400/60",
    dotClass: "bg-violet-500 dark:bg-violet-400",
  },
  {
    key: "amber",
    label: "Amber",
    swatchClass: "bg-amber-500 dark:bg-amber-400",
    badgeClass:
      "bg-amber-500/15 text-amber-800 border border-amber-500/35 dark:bg-amber-500/20 dark:text-amber-300 dark:border-amber-500/35",
    subtleBadgeClass:
      "border border-amber-500/30 bg-amber-500/10 text-amber-800 dark:text-amber-300",
    ringClass: "ring-amber-500/60 dark:ring-amber-400/60",
    dotClass: "bg-amber-500 dark:bg-amber-400",
  },
  {
    key: "rose",
    label: "Rose",
    swatchClass: "bg-rose-500 dark:bg-rose-400",
    badgeClass:
      "bg-rose-500/15 text-rose-700 border border-rose-500/30 dark:bg-rose-500/20 dark:text-rose-300 dark:border-rose-500/35",
    subtleBadgeClass:
      "border border-rose-500/25 bg-rose-500/10 text-rose-700 dark:text-rose-300",
    ringClass: "ring-rose-500/60 dark:ring-rose-400/60",
    dotClass: "bg-rose-500 dark:bg-rose-400",
  },
  {
    key: "cyan",
    label: "Cyan",
    swatchClass: "bg-cyan-500 dark:bg-cyan-400",
    badgeClass:
      "bg-cyan-500/15 text-cyan-800 border border-cyan-500/30 dark:bg-cyan-500/20 dark:text-cyan-300 dark:border-cyan-500/35",
    subtleBadgeClass:
      "border border-cyan-500/25 bg-cyan-500/10 text-cyan-800 dark:text-cyan-300",
    ringClass: "ring-cyan-500/60 dark:ring-cyan-400/60",
    dotClass: "bg-cyan-500 dark:bg-cyan-400",
  },
  {
    key: "slate",
    label: "Slate",
    swatchClass: "bg-zinc-500 dark:bg-zinc-400",
    badgeClass:
      "bg-zinc-200/80 text-zinc-900 border border-zinc-300 dark:bg-zinc-700/60 dark:text-zinc-100 dark:border-zinc-500/40",
    subtleBadgeClass:
      "border border-zinc-300 bg-zinc-200/60 text-zinc-800 dark:border-zinc-500/30 dark:bg-zinc-700/30 dark:text-zinc-200",
    ringClass: "ring-zinc-500/60 dark:ring-zinc-400/60",
    dotClass: "bg-zinc-500 dark:bg-zinc-400",
  },
];

const WORKSPACE_COLOR_MAP = new Map<WorkspaceColorKey, WorkspaceColorStyle>(
  WORKSPACE_COLORS.map((entry) => [entry.key, entry]),
);

const DEFAULT_COLOR_STYLE = WORKSPACE_COLORS[0];

const LEGACY_TICKER_ICON_MAP: Record<string, WorkspaceIconKey> = {
  AAPL: "apple",
  MSFT: "windows",
  NVDA: "cpu",
};

function isWorkspaceIconKey(value: string): value is WorkspaceIconKey {
  return Object.prototype.hasOwnProperty.call(WORKSPACE_ICON_COMPONENTS, value);
}

export function getWorkspaceColorStyle(color?: string): WorkspaceColorStyle {
  if (!color) return DEFAULT_COLOR_STYLE;
  const normalized = color.trim().toLowerCase() as WorkspaceColorKey;
  return WORKSPACE_COLOR_MAP.get(normalized) ?? DEFAULT_COLOR_STYLE;
}

export function resolveWorkspaceIconKey(
  icon?: string,
  ticker?: string,
): WorkspaceIconKey {
  const normalizedIcon = icon?.trim().toLowerCase();
  if (
    normalizedIcon &&
    normalizedIcon !== "building" &&
    isWorkspaceIconKey(normalizedIcon)
  ) {
    return normalizedIcon;
  }

  const normalizedTicker = ticker?.trim().toUpperCase();
  if (normalizedTicker && normalizedTicker in LEGACY_TICKER_ICON_MAP) {
    return LEGACY_TICKER_ICON_MAP[normalizedTicker];
  }

  if (normalizedIcon && isWorkspaceIconKey(normalizedIcon)) {
    return normalizedIcon;
  }

  return "building";
}

export function getWorkspaceIconComponent(
  icon?: string,
  ticker?: string,
): WorkspaceIconComponent {
  return WORKSPACE_ICON_COMPONENTS[resolveWorkspaceIconKey(icon, ticker)];
}
