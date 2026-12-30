"use client";

import * as React from "react";
import { cn } from "@/lib/utils";

type Orientation = "horizontal" | "vertical";

interface ResizableContextValue {
  orientation: Orientation;
  firstSizePct: number;
  setFirstSizePct: React.Dispatch<React.SetStateAction<number>>;
  containerRef: React.RefObject<HTMLDivElement | null>;
  minFirstPct: number;
  maxFirstPct: number;
}

const ResizableContext = React.createContext<ResizableContextValue | null>(null);

function parsePct(val: string | number | undefined, fallback: number): number {
  if (typeof val === "number" && Number.isFinite(val)) return val;
  if (typeof val === "string") {
    const n = Number.parseFloat(val);
    if (Number.isFinite(n)) return n;
  }
  return fallback;
}

export interface ResizablePanelGroupProps
  extends React.HTMLAttributes<HTMLDivElement> {
  orientation?: Orientation;
  defaultSplitPct?: number;
}

function ResizablePanelGroup({
  orientation = "horizontal",
  defaultSplitPct = 54,
  className,
  children,
  ...props
}: ResizablePanelGroupProps) {
  const containerRef = React.useRef<HTMLDivElement | null>(null);

  // Extract initial defaultSize / minSize from panel children when provided
  const childArray = React.Children.toArray(children);
  const panelChildren = childArray.filter(
    (child): child is React.ReactElement<ResizablePanelProps> =>
      React.isValidElement(child) && child.type === ResizablePanel,
  );
  const initialFirst = parsePct(panelChildren[0]?.props.defaultSize, defaultSplitPct);
  const minFirstPct = parsePct(panelChildren[0]?.props.minSize, 25);
  const minSecondPct = parsePct(panelChildren[1]?.props.minSize, 25);
  const maxFirstPct = Math.max(minFirstPct, 100 - minSecondPct);

  const [firstSizePct, setFirstSizePct] = React.useState(initialFirst);

  let panelIdx = 0;
  const enhancedChildren = React.Children.map(children, (child) => {
    if (React.isValidElement(child) && child.type === ResizablePanel) {
      const idx = panelIdx++;
      return React.cloneElement(
        child as React.ReactElement<ResizablePanelProps & { _panelIndex?: number }>,
        { _panelIndex: idx },
      );
    }
    return child;
  });

  return (
    <ResizableContext.Provider
      value={{
        orientation,
        firstSizePct,
        setFirstSizePct,
        containerRef,
        minFirstPct,
        maxFirstPct,
      }}
    >
      <div
        ref={containerRef}
        data-slot="resizable-panel-group"
        aria-orientation={orientation}
        className={cn(
          "flex h-full w-full min-h-0 min-w-0",
          orientation === "vertical" ? "flex-col" : "flex-row",
          className,
        )}
        {...props}
      >
        {enhancedChildren}
      </div>
    </ResizableContext.Provider>
  );
}

export interface ResizablePanelProps
  extends React.HTMLAttributes<HTMLDivElement> {
  defaultSize?: number | string;
  minSize?: number | string;
  maxSize?: number | string;
  _panelIndex?: number;
}

function ResizablePanel({
  className,
  style,
  defaultSize: _defaultSize,
  minSize: _minSize,
  maxSize: _maxSize,
  _panelIndex = 0,
  children,
  ...props
}: ResizablePanelProps) {
  const ctx = React.useContext(ResizableContext);
  const sizePct = ctx
    ? _panelIndex === 0
      ? ctx.firstSizePct
      : 100 - ctx.firstSizePct
    : 50;

  return (
    <div
      data-slot="resizable-panel"
      className={cn("min-h-0 min-w-0 overflow-hidden", className)}
      style={{
        flexBasis: `${sizePct}%`,
        flexGrow: 0,
        flexShrink: 0,
        ...style,
      }}
      {...props}
    >
      {children}
    </div>
  );
}

export interface ResizableHandleProps
  extends React.HTMLAttributes<HTMLDivElement> {
  withHandle?: boolean;
}

function ResizableHandle({
  withHandle,
  className,
  onDoubleClick,
  ...props
}: ResizableHandleProps) {
  const ctx = React.useContext(ResizableContext);
  const isHorizontal = (ctx?.orientation ?? "horizontal") === "horizontal";

  const handlePointerDown = (e: React.PointerEvent<HTMLDivElement>) => {
    if (!ctx?.containerRef.current) return;
    e.preventDefault();
    const container = ctx.containerRef.current;

    const onMove = (ev: PointerEvent) => {
      const rect = container.getBoundingClientRect();
      const rawPct = isHorizontal
        ? ((ev.clientX - rect.left) / Math.max(1, rect.width)) * 100
        : ((ev.clientY - rect.top) / Math.max(1, rect.height)) * 100;
      const clamped = Math.min(ctx.maxFirstPct, Math.max(ctx.minFirstPct, rawPct));
      ctx.setFirstSizePct(clamped);
    };

    const onUp = () => {
      window.removeEventListener("pointermove", onMove);
      window.removeEventListener("pointerup", onUp);
    };

    window.addEventListener("pointermove", onMove);
    window.addEventListener("pointerup", onUp);
  };

  const handleKeyDown = (e: React.KeyboardEvent<HTMLDivElement>) => {
    if (!ctx) return;
    if (e.key === "ArrowLeft" || e.key === "ArrowUp") {
      e.preventDefault();
      ctx.setFirstSizePct((prev) => Math.max(ctx.minFirstPct, prev - 3));
    } else if (e.key === "ArrowRight" || e.key === "ArrowDown") {
      e.preventDefault();
      ctx.setFirstSizePct((prev) => Math.min(ctx.maxFirstPct, prev + 3));
    }
  };

  return (
    <div
      role="separator"
      tabIndex={0}
      aria-label="Resize split panels"
      aria-orientation={isHorizontal ? "vertical" : "horizontal"}
      aria-valuemin={20}
      aria-valuemax={80}
      aria-valuenow={Math.round(ctx?.firstSizePct ?? 50)}
      data-slot="resizable-handle"
      onPointerDown={handlePointerDown}
      onKeyDown={handleKeyDown}
      onDoubleClick={(e) => {
        ctx?.setFirstSizePct(50);
        onDoubleClick?.(e);
      }}
      className={cn(
        "relative flex shrink-0 select-none items-center justify-center bg-border transition-colors hover:bg-foreground/30 focus-visible:ring-1 focus-visible:ring-ring focus-visible:outline-hidden",
        isHorizontal
          ? "w-px cursor-col-resize after:absolute after:inset-y-0 after:left-1/2 after:w-2 after:-translate-x-1/2"
          : "h-px w-full cursor-row-resize after:absolute after:inset-x-0 after:top-1/2 after:h-2 after:-translate-y-1/2",
        className,
      )}
      {...props}
    >
      {withHandle && (
        <div
          className={cn(
            "z-10 flex shrink-0 rounded-full bg-border/90",
            isHorizontal ? "h-7 w-1" : "h-1 w-7",
          )}
        />
      )}
    </div>
  );
}

export { ResizableHandle, ResizablePanel, ResizablePanelGroup };
