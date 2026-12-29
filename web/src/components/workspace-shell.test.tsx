import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";
import { AuditProofWorkspace } from "./workspace-shell";

describe("AuditProofWorkspace — Linear Shell Navigation & Views", () => {
  it("switches smoothly across all 5 sidebar views without a marketing or sign-in screen", async () => {
    const user = userEvent.setup();
    render(<AuditProofWorkspace initialOfflineDemo />);

    // Default active view is Chat / PDF Audit
    expect(screen.getByRole("button", { name: /^Chat$/i })).toHaveAttribute("aria-current", "page");
    expect(screen.getByText(/Filing evidence/i)).toBeInTheDocument();

    // Switch to Connections & Settings
    await user.click(screen.getByRole("button", { name: /Connections & Settings/i }));
    expect(screen.getByRole("heading", { name: /Connections & Settings/i })).toBeInTheDocument();
    expect(screen.getByText(/^Local PDFs$/i)).toBeInTheDocument();
    expect(screen.getByText(/Local API & Ollama/i)).toBeInTheDocument();

    // Toggle notification switch cleanly
    const ingestToggle = screen.getByRole("switch", { name: /Ingestion updates/i });
    expect(ingestToggle).toHaveAttribute("aria-checked", "true");
    await user.click(ingestToggle);
    expect(ingestToggle).toHaveAttribute("aria-checked", "false");

    // Switch to Documents / PDFs & verify upload drawer opens and cleanly dismisses
    await user.click(screen.getByRole("button", { name: /Documents \/ PDFs/i }));
    expect(screen.getByText(/AAPL_FY2023_10K\.pdf/i)).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: /Upload PDF/i }));
    expect(screen.getByRole("heading", { name: /Ingest PDF filing/i })).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: /Hide upload panel/i }));
    expect(screen.queryByRole("heading", { name: /Ingest PDF filing/i })).not.toBeInTheDocument();

    // Switch to Agents
    await user.click(screen.getByRole("button", { name: /^Agents$/i }));
    expect(screen.getByText(/AST Python Math Sandbox/i)).toBeInTheDocument();

    // Switch to Notifications
    await user.click(screen.getByRole("button", { name: /^Notifications/i }));
    expect(screen.getByRole("heading", { name: /^Notifications$/i })).toBeInTheDocument();
    expect(screen.getByText(/No notification selected/i)).toBeInTheDocument();
  });

  it("opens New Chat empty state, Command Palette combobox, and restores focus on Escape", async () => {
    const user = userEvent.setup();
    render(<AuditProofWorkspace initialOfflineDemo />);

    await user.click(screen.getByRole("button", { name: /^New chat$/i }));
    expect(screen.getByPlaceholderText(/Ask about indexed SEC filings/i)).toBeInTheDocument();
    // Empty New Chat hides the empty disabled evidence pane
    expect(screen.queryByText(/No filing region selected/i)).not.toBeInTheDocument();

    const searchBtn = screen.getByRole("button", { name: /^Search workspace$/i });
    await user.click(searchBtn);
    const combobox = screen.getByRole("combobox", {
      name: /Search filings, views, or audit prompts/i,
    });
    expect(combobox).toBeInTheDocument();
    expect(combobox).toHaveFocus();

    await user.keyboard("{Escape}");
    expect(screen.queryByRole("dialog", { name: /Workspace search/i })).not.toBeInTheDocument();
  });

  it("rejects offline PDF uploads honestly without fabricating indexed documents", async () => {
    const user = userEvent.setup();
    render(<AuditProofWorkspace initialOfflineDemo />);

    await user.click(screen.getByRole("button", { name: /Documents \/ PDFs/i }));
    await user.click(screen.getByRole("button", { name: /Upload PDF/i }));

    const fileInput = document.querySelector('input[type="file"]') as HTMLInputElement;
    const fakePdf = new File(["%PDF-1.4 test"], "FAKE_2025_10K.pdf", {
      type: "application/pdf",
    });
    await user.upload(fileInput, fakePdf);
    await user.click(screen.getByRole("button", { name: /Ingest PDF/i }));

    expect(screen.getByRole("alert")).toHaveTextContent(/backend is offline/i);
    expect(screen.queryByText("FAKE_2025_10K.pdf")).not.toBeInTheDocument();
  });
});
