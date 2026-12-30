import { render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import {
  DeleteDocumentDialog,
  DeleteThreadDialog,
  DeleteWorkspaceDialog,
  inferPdfUploadMetadata,
} from "./workspace-modals";
import type { CompanyWorkspace } from "@/lib/workspace-types";

describe("Delete confirmation dialogs — destructive contrast", () => {
  it("renders DeleteDocumentDialog confirm action with solid red styling and without conflicting bg-primary", () => {
    render(
      <DeleteDocumentDialog
        documentTitle="Apple inc."
        backendOnline
        open
        onOpenChange={vi.fn()}
        onConfirmDelete={vi.fn()}
      />,
    );

    const confirmBtn = screen.getByRole("button", { name: /delete document/i });
    expect(confirmBtn.className).not.toMatch(/\bbg-primary\b/);
    expect(confirmBtn.className).toMatch(/\bbg-red-600\b/);
    expect(confirmBtn.className).toMatch(/\btext-white\b/);
  });

  it("renders DeleteWorkspaceDialog confirm action with solid red styling and without conflicting bg-primary", () => {
    const workspace: CompanyWorkspace = {
      id: "ws_1",
      name: "Apple Inc.",
      ticker: "AAPL",
      description: "SEC filings",
      icon: "building",
      color: "obsidian",
      createdAt: "2026-12-29T00:00:00Z",
      kpis: [],
      chartSeries: [],
      tocNodes: [],
    };

    render(
      <DeleteWorkspaceDialog
        workspace={workspace}
        backendOnline
        open
        onOpenChange={vi.fn()}
        onConfirmDelete={vi.fn()}
      />,
    );

    const confirmBtn = screen.getByRole("button", { name: /delete workspace/i });
    expect(confirmBtn.className).not.toMatch(/\bbg-primary\b/);
    expect(confirmBtn.className).toMatch(/\bbg-red-600\b/);
    expect(confirmBtn.className).toMatch(/\btext-white\b/);
  });

  it("renders DeleteThreadDialog with title, message count, and solid red destructive confirm button", () => {
    render(
      <DeleteThreadDialog
        threadTitle="FY2024 Margin Review"
        messageCount={6}
        open
        onOpenChange={vi.fn()}
        onConfirmDelete={vi.fn()}
      />,
    );

    expect(screen.getByText(/FY2024 Margin Review/)).toBeInTheDocument();
    expect(screen.getByText(/6 messages/i)).toBeInTheDocument();

    const confirmBtn = screen.getByRole("button", { name: /delete thread/i });
    expect(confirmBtn.className).not.toMatch(/\bbg-primary\b/);
    expect(confirmBtn.className).toMatch(/\bbg-red-600\b/);
    expect(confirmBtn.className).toMatch(/\btext-white\b/);
  });

  it("tightens inferPdfUploadMetadata year detection to 1990-2035", () => {
    expect(inferPdfUploadMetadata("banner_2048px.pdf").fiscalYear).toBe("");
    expect(inferPdfUploadMetadata("annual_report_2024.pdf")).toEqual({
      docType: "10-K",
      fiscalYear: "2024",
    });
    expect(inferPdfUploadMetadata("audit_report_1999.pdf")).toEqual({
      docType: "audit_report",
      fiscalYear: "1999",
    });
  });
});
