"use client";

import { useState, type ComponentType, type CSSProperties } from "react";
import {
  AlertTriangle,
  CheckCircle2,
  FileCheck,
  Inbox,
  Plug,
} from "lucide-react";
import type {
  NotificationItem,
  NotificationKind,
} from "@/lib/workspace-types";

export interface NotificationsViewProps {
  notifications: NotificationItem[];
  onSelectNotification: (id: string) => void;
  onMarkAllRead: () => void;
  onOpenTarget: (item: NotificationItem) => void;
}

type NotificationFilter = "all" | "unread";

interface KindMeta {
  icon: ComponentType<{
    className?: string;
    strokeWidth?: number;
    style?: CSSProperties;
    "aria-hidden"?: boolean | "true" | "false";
  }>;
  color: string;
  label: string;
}

const KIND_META: Record<NotificationKind, KindMeta> = {
  ingestion: {
    icon: FileCheck,
    color: "var(--icon-accent-sky)",
    label: "Ingestion",
  },
  abstention: {
    icon: AlertTriangle,
    color: "var(--semantic-amber-soft)",
    label: "Abstention",
  },
  verified: {
    icon: CheckCircle2,
    color: "var(--semantic-green-soft)",
    label: "Verified",
  },
  system: {
    icon: Plug,
    color: "var(--icon-accent-indigo)",
    label: "System",
  },
};

function getTargetCtaLabel(item: NotificationItem): string {
  if (item.targetView === "documents") return "Open documents";
  if (item.targetView === "settings") return "Open settings";
  if (item.targetView === "chat") return "Open in chat";
  if (!item.targetView && item.relatedDocId) return "Open documents";
  if (!item.targetView && item.kind === "system") return "Open settings";
  return "Open in chat";
}

export function NotificationsView({
  notifications,
  onSelectNotification,
  onMarkAllRead,
  onOpenTarget,
}: NotificationsViewProps) {
  const [filter, setFilter] = useState<NotificationFilter>("all");
  const [selectedId, setSelectedId] = useState<string | null>(null);

  const unreadCount = notifications.filter((item) => !item.read).length;
  const visibleNotifications =
    filter === "unread"
      ? notifications.filter((item) => !item.read)
      : notifications;

  const selected =
    selectedId !== null
      ? notifications.find((item) => item.id === selectedId) ?? null
      : null;

  function handleSelect(item: NotificationItem) {
    setSelectedId(item.id);
    onSelectNotification(item.id);
  }

  return (
    <div className="linear-panel-reveal flex h-full min-h-0 flex-col">
      <header className="flex h-[var(--header-height)] shrink-0 items-center justify-between border-b border-[var(--border-subtle)] px-6">
        <div className="flex items-center gap-3">
          <h1 className="m-0 text-[13px] font-medium text-[var(--text-primary)]">
            Notifications
          </h1>
          <div
            role="tablist"
            aria-label="Notification filter"
            className="flex items-center gap-1"
          >
            <button
              type="button"
              role="tab"
              aria-selected={filter === "all"}
              onClick={() => setFilter("all")}
              className={`linear-transition cursor-pointer rounded-[var(--radius-block)] px-2 py-1 text-[12px] font-medium ${
                filter === "all"
                  ? "bg-[var(--bg-active-row)] text-[var(--text-primary)]"
                  : "text-[var(--text-muted)] hover:bg-[var(--bg-elevated-hover)] hover:text-[var(--text-body)]"
              }`}
            >
              All
            </button>
            <button
              type="button"
              role="tab"
              aria-selected={filter === "unread"}
              onClick={() => setFilter("unread")}
              className={`linear-transition cursor-pointer rounded-[var(--radius-block)] px-2 py-1 text-[12px] font-medium ${
                filter === "unread"
                  ? "bg-[var(--bg-active-row)] text-[var(--text-primary)]"
                  : "text-[var(--text-muted)] hover:bg-[var(--bg-elevated-hover)] hover:text-[var(--text-body)]"
              }`}
            >
              Unread
              {unreadCount > 0 ? (
                <span className="ml-1.5 tabular-nums text-[var(--text-muted)]">
                  {unreadCount}
                </span>
              ) : null}
            </button>
          </div>
        </div>

        <button
          type="button"
          disabled={unreadCount === 0}
          onClick={onMarkAllRead}
          className="linear-transition cursor-pointer rounded-[var(--radius-block)] px-2 py-1 text-[12px] text-[var(--text-muted)] hover:bg-[var(--bg-elevated-hover)] hover:text-[var(--text-primary)] disabled:cursor-not-allowed disabled:text-[var(--text-disabled)] disabled:hover:bg-transparent disabled:hover:text-[var(--text-disabled)]"
        >
          Mark all read
        </button>
      </header>

      <div className="grid min-h-0 flex-1 grid-cols-1 md:grid-cols-[320px_minmax(0,1fr)]">
        <div className="min-h-0 overflow-y-auto border-b border-[var(--border-subtle)] md:border-r md:border-b-0">
          {visibleNotifications.length === 0 ? (
            <div className="px-4 py-10 text-center text-[12px] text-[var(--text-muted)]">
              {filter === "unread"
                ? "No unread notifications"
                : "No notifications"}
            </div>
          ) : (
            visibleNotifications.map((item) => {
              const meta = KIND_META[item.kind];
              const Icon = meta.icon;
              const isSelected = selected?.id === item.id;

              return (
                <button
                  key={item.id}
                  type="button"
                  onClick={() => handleSelect(item)}
                  aria-current={isSelected ? "true" : undefined}
                  className={`linear-transition flex w-full cursor-pointer items-start gap-2.5 border-b border-[var(--border-hairline)] px-4 py-3 text-left ${
                    isSelected
                      ? "bg-[var(--bg-active-row)]"
                      : "bg-transparent hover:bg-[var(--bg-elevated-hover)]"
                  }`}
                >
                  <Icon
                    className="mt-0.5 h-3.5 w-3.5 shrink-0"
                    strokeWidth={1.75}
                    style={{ color: meta.color }}
                    aria-hidden="true"
                  />
                  <div className="min-w-0 flex-1">
                    <div className="flex items-center justify-between gap-2">
                      <span
                        className={`truncate text-[13px] font-medium ${
                          !item.read || isSelected
                            ? "text-[var(--text-primary)]"
                            : "text-[var(--text-secondary)]"
                        }`}
                      >
                        {item.title}
                      </span>
                      {!item.read ? (
                        <span
                          aria-label="Unread"
                          className="h-[6px] w-[6px] shrink-0 rounded-full bg-[var(--accent-primary)]"
                        />
                      ) : null}
                    </div>
                    <p className="m-0 mt-0.5 truncate text-[12px] text-[var(--text-muted)]">
                      {item.summary}
                    </p>
                    <div className="mt-1 text-[11px] tabular-nums text-[var(--text-muted)]">
                      {item.timestamp}
                    </div>
                  </div>
                </button>
              );
            })
          )}
        </div>

        <div className="flex min-h-0 flex-col">
          {selected === null ? (
            <div className="flex flex-1 flex-col items-center justify-center p-8 text-center">
              <Inbox
                className="mb-3 h-8 w-8 text-[var(--text-muted)]"
                strokeWidth={1.4}
                aria-hidden="true"
              />
              <p className="m-0 text-[13px] text-[var(--text-muted)]">
                No notification selected
              </p>
            </div>
          ) : (
            (() => {
              const meta = KIND_META[selected.kind];
              const Icon = meta.icon;
              const refs: string[] = [];
              if (selected.relatedRunId) refs.push(selected.relatedRunId);
              if (selected.relatedDocId) refs.push(selected.relatedDocId);

              return (
                <div className="flex flex-1 overflow-y-auto">
                  <div className="flex w-full max-w-[540px] flex-col gap-4 p-8">
                    <div className="flex items-center gap-2 text-[12px] text-[var(--text-muted)]">
                      <Icon
                        className="h-3.5 w-3.5 shrink-0"
                        strokeWidth={1.75}
                        style={{ color: meta.color }}
                        aria-hidden="true"
                      />
                      <span>{meta.label}</span>
                      <span aria-hidden="true">·</span>
                      <span className="tabular-nums">{selected.timestamp}</span>
                    </div>

                    <h2 className="m-0 text-[18px] font-semibold leading-[1.3] tracking-[-0.015em] text-[var(--text-primary)]">
                      {selected.title}
                    </h2>

                    <p className="m-0 text-[14px] leading-[1.6] text-[var(--text-body)]">
                      {selected.detail}
                    </p>

                    {refs.length > 0 ? (
                      <div className="text-[12px] text-[var(--text-muted)]">
                        Reference:{" "}
                        <code className="font-mono text-[var(--text-secondary)]">
                          {refs.join(" · ")}
                        </code>
                      </div>
                    ) : null}

                    <div className="pt-1">
                      <button
                        type="button"
                        onClick={() => onOpenTarget(selected)}
                        className="linear-transition inline-flex h-[28px] cursor-pointer items-center justify-center rounded-[var(--radius-pill)] bg-[var(--accent-primary)] px-3.5 text-[12px] font-medium text-white hover:bg-[var(--accent-hover)]"
                      >
                        {getTargetCtaLabel(selected)}
                      </button>
                    </div>
                  </div>
                </div>
              );
            })()
          )}
        </div>
      </div>
    </div>
  );
}
