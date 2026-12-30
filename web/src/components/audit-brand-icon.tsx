"use client";

import React from "react";

interface BrandShieldProps {
  size?: number;
  withTile?: boolean;
  className?: string;
}

export function AuditProofMark({
  size = 18,
  withTile = true,
  className = "",
}: BrandShieldProps) {
  if (!withTile) {
    return (
      <svg
        width={size}
        height={size}
        viewBox="0 0 16 16"
        fill="none"
        aria-hidden="true"
        className={className}
      >
        <path
          d="M8 1.75L13 3.75V7.75C13 10.95 10.85 13.5 8 14.35C5.15 13.5 3 10.95 3 7.75V3.75L8 1.75Z"
          stroke="currentColor"
          strokeWidth="1.4"
          strokeLinejoin="round"
        />
        <path
          d="M5.75 8.1L7.35 9.65L10.45 6.45"
          stroke="currentColor"
          strokeWidth="1.4"
          strokeLinecap="round"
          strokeLinejoin="round"
        />
      </svg>
    );
  }

  return (
    <span
      className={`inline-flex shrink-0 items-center justify-center rounded-[5px] bg-[var(--accent-primary)] text-primary-foreground ${className}`}
      style={{ width: size, height: size }}
      aria-hidden="true"
    >
      <svg
        width={Math.round(size * 0.68)}
        height={Math.round(size * 0.68)}
        viewBox="0 0 16 16"
        fill="none"
      >
        <path
          d="M8 1.75L13 3.75V7.75C13 10.95 10.85 13.5 8 14.35C5.15 13.5 3 10.95 3 7.75V3.75L8 1.75Z"
          stroke="currentColor"
          strokeWidth="1.6"
          strokeLinejoin="round"
        />
        <path
          d="M5.75 8.1L7.35 9.65L10.45 6.45"
          stroke="currentColor"
          strokeWidth="1.6"
          strokeLinecap="round"
          strokeLinejoin="round"
        />
      </svg>
    </span>
  );
}

interface LinearToggleProps {
  checked: boolean;
  onChange: (checked: boolean) => void;
  ariaLabel: string;
  disabled?: boolean;
}

export function LinearToggle({
  checked,
  onChange,
  ariaLabel,
  disabled = false,
}: LinearToggleProps) {
  return (
    <button
      type="button"
      role="switch"
      aria-checked={checked}
      aria-label={ariaLabel}
      disabled={disabled}
      onClick={() => onChange(!checked)}
      className={`linear-transition relative inline-flex h-[20px] w-[34px] shrink-0 items-center rounded-full border p-[2px] ${
        checked
          ? "border-[var(--accent-primary)] bg-[var(--accent-primary)]"
          : "border-[var(--border-solid)] bg-[var(--bg-control)]"
      } ${disabled ? "cursor-not-allowed opacity-50" : "cursor-pointer"}`}
    >
      <span
        className={`linear-transition block h-[14px] w-[14px] rounded-full bg-white shadow-xs ${
          checked ? "translate-x-[14px]" : "translate-x-0"
        }`}
      />
    </button>
  );
}
