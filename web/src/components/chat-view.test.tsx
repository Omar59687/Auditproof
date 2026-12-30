import { act, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { ChatView, type ChatViewProps } from "./chat-view";
import { DEMO_ABSTAINED_RESPONSE, DEMO_VERIFIED_RESPONSE } from "@/lib/fixtures";
import type { AuditThread, CompanyWorkspace } from "@/lib/workspace-types";

afterEach(() => {
  vi.useRealTimers();
});

function baseProps(overrides: Partial<ChatViewProps> = {}): ChatViewProps {
  return {
    workspace: WORKSPACE,
    chatSubView: "new",
    threads: [],
    activeThread: null,
    documents: [],
    selectedCitation: null,
    evidenceOpen: false,
    strictMode: true,
    selectedModel: "qwen3:8b",
    backendOnline: true,
    isSubmitting: false,
    onChangeSubView: vi.fn(),
    onSelectThread: vi.fn(),
    onCreateNewChat: vi.fn(),
    onToggleStarThread: vi.fn(),
    onRenameThread: vi.fn(),
    onDeleteThread: vi.fn(),
    onSubmitQuestion: vi.fn(),
    onSelectCitation: vi.fn(),
    onToggleEvidence: vi.fn(),
    onToggleStrictMode: vi.fn(),
    onChangeModel: vi.fn(),
    onOpenUpload: vi.fn(),
    onExportAuditLog: vi.fn(),
    ...overrides,
  };
}

const WORKSPACE: CompanyWorkspace = {
  id: "default",
  name: "Default Workspace",
  ticker: "AAPL",
  description: "Apple filings",
  icon: "building",
  color: "obsidian",
  createdAt: "2026-12-29T00:00:00Z",
  kpis: [],
  chartSeries: [],
  tocNodes: [],
};

function makeThreads(): AuditThread[] {
  const now = new Date().toISOString();
  const baseMeta = {
    workspaceId: "default",
    scopeLabel: "All filings",
    company: "Apple Inc.",
    fiscalYears: [2024],
    updatedAt: now,
  };
  return [
    {
      ...baseMeta,
      id: "thread_running",
      title: "Calculate gross margin percentage",
      starred: false,
      messages: [
        {
          id: "m_u1",
          role: "user",
          text: "Calculate gross margin percentage for FY2024",
          timestamp: "8:20 PM",
        },
      ],
    },
    {
      ...baseMeta,
      id: "thread_verified",
      title: "FY2024 Net Sales check",
      starred: true,
      messages: [
        {
          id: "m_u2",
          role: "user",
          text: "What was total net sales?",
          timestamp: "8:10 PM",
        },
        {
          id: "m_a2",
          role: "assistant",
          text: DEMO_VERIFIED_RESPONSE.answer,
          timestamp: "8:10 PM",
          response: DEMO_VERIFIED_RESPONSE,
        },
      ],
    },
    {
      ...baseMeta,
      id: "thread_abstained",
      title: "iPhone 17 Pro launch price",
      starred: false,
      messages: [
        {
          id: "m_u3",
          role: "user",
          text: "What was the launch price of iPhone 17 Pro?",
          timestamp: "8:00 PM",
        },
        {
          id: "m_a3",
          role: "assistant",
          text: DEMO_ABSTAINED_RESPONSE.answer,
          timestamp: "8:00 PM",
          response: DEMO_ABSTAINED_RESPONSE,
        },
      ],
    },
    {
      ...baseMeta,
      id: "thread_failed",
      title: "Offline timeout check",
      starred: false,
      messages: [
        {
          id: "m_u4",
          role: "user",
          text: "Check R&D spend",
          timestamp: "7:50 PM",
        },
        {
          id: "m_a4",
          role: "assistant",
          text: "",
          timestamp: "7:50 PM",
          error: "Ollama unreachable",
        },
      ],
    },
    {
      ...baseMeta,
      id: "thread_interrupted",
      title: "Unfinished question after reload",
      starred: false,
      messages: [
        {
          id: "m_u5",
          role: "user",
          text: "Summarize footnote 8",
          timestamp: "7:40 PM",
        },
      ],
    },
  ];
}

describe("ChatView History — thread status badges", () => {
  it("shows In progress badge for actively running thread, plus Verified, Abstained, Failed, and Interrupted badges", () => {
    render(
      <ChatView
        workspace={WORKSPACE}
        chatSubView="history"
        threads={makeThreads()}
        activeThread={null}
        documents={[]}
        selectedCitation={null}
        evidenceOpen={false}
        strictMode
        selectedModel="qwen3:8b"
        backendOnline
        isSubmitting
        submittingThreadId="thread_running"
        onChangeSubView={vi.fn()}
        onSelectThread={vi.fn()}
        onCreateNewChat={vi.fn()}
        onToggleStarThread={vi.fn()}
        onRenameThread={vi.fn()}
        onDeleteThread={vi.fn()}
        onSubmitQuestion={vi.fn()}
        onSelectCitation={vi.fn()}
        onToggleEvidence={vi.fn()}
        onToggleStrictMode={vi.fn()}
        onChangeModel={vi.fn()}
        onOpenUpload={vi.fn()}
        onExportAuditLog={vi.fn()}
      />,
    );

    expect(screen.getByText("In progress")).toBeInTheDocument();
    expect(screen.getByText("Verified")).toBeInTheDocument();
    expect(screen.getByText("Abstained")).toBeInTheDocument();
    expect(screen.getByText("Failed")).toBeInTheDocument();
    expect(screen.getByText("Interrupted")).toBeInTheDocument();

    // Only the actively running thread should have disabled mutation buttons
    expect(
      screen.getByRole("button", { name: "Delete thread Calculate gross margin percentage" }),
    ).toBeDisabled();
    expect(
      screen.getByRole("button", { name: "Delete thread FY2024 Net Sales check" }),
    ).not.toBeDisabled();
  });

  it("shows Interrupted instead of Verified when a follow-up user turn has no reply yet", () => {
    const thread: AuditThread = {
      id: "thread_interrupted_after_verified",
      workspaceId: "default",
      title: "Two-turn check",
      scopeLabel: "All filings",
      company: "Apple Inc.",
      fiscalYears: [2024],
      updatedAt: new Date().toISOString(),
      messages: [
        {
          id: "u1",
          role: "user",
          text: "What was net sales?",
          timestamp: "8:00 PM",
        },
        {
          id: "a1",
          role: "assistant",
          text: DEMO_VERIFIED_RESPONSE.answer,
          timestamp: "8:01 PM",
          response: DEMO_VERIFIED_RESPONSE,
        },
        {
          id: "u2",
          role: "user",
          text: "Now compare with FY2022",
          timestamp: "8:02 PM",
        },
      ],
    };

    render(<ChatView {...baseProps({ chatSubView: "history", threads: [thread] })} />);

    expect(screen.getByText("Interrupted")).toBeInTheDocument();
    expect(screen.queryByText("Verified")).not.toBeInTheDocument();
  });

  it("shows empty search state with Clear search button and calls onRequestDeleteThread", () => {
    const onRequestDeleteThread = vi.fn();
    const threads = makeThreads();

    render(
      <ChatView
        {...baseProps({
          chatSubView: "history",
          threads,
          onRequestDeleteThread,
        })}
      />,
    );

    const searchInput = screen.getByRole("textbox", { name: "Search chat threads" });
    fireEvent.change(searchInput, { target: { value: "zzzz-no-match" } });
    expect(screen.getByText(/No conversations match "zzzz-no-match"/i)).toBeInTheDocument();

    const clearButtons = screen.getAllByRole("button", { name: "Clear search" });
    expect(clearButtons.length).toBe(2);
    fireEvent.click(clearButtons[1]);
    expect(screen.getByText("FY2024 Net Sales check")).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: "Delete thread FY2024 Net Sales check" }));
    expect(onRequestDeleteThread).toHaveBeenCalledTimes(1);
    expect(onRequestDeleteThread).toHaveBeenCalledWith(expect.objectContaining({ id: "thread_verified" }));
  });
});

describe("ChatView — Interactive UX & Stop / Edit / Regenerate", () => {
  it("renders an enabled Stop button and live elapsed timer while submitting", () => {
    vi.useFakeTimers();
    const onCancelQuery = vi.fn();
    const activeThread: AuditThread = {
      id: "thread_live",
      workspaceId: "default",
      title: "Live run",
      scopeLabel: "All filings",
      company: "Apple Inc.",
      fiscalYears: [2024],
      updatedAt: new Date().toISOString(),
      messages: [
        {
          id: "u1",
          role: "user",
          text: "Compute gross margin",
          timestamp: "8:20 PM",
        },
      ],
    };

    render(
      <ChatView
        {...baseProps({
          activeThread,
          isSubmitting: true,
          submittingThreadId: "thread_live",
          selectedModel: "qwen2.5:14b",
          onCancelQuery,
        })}
      />,
    );

    const stopBtn = screen.getByRole("button", { name: "Stop audit query" });
    expect(stopBtn).not.toBeDisabled();
    fireEvent.click(stopBtn);
    expect(onCancelQuery).toHaveBeenCalledTimes(1);

    const status = screen.getByRole("status");
    expect(status).toHaveTextContent("0s");
    expect(status).toHaveTextContent("qwen2.5:14b");
    expect(status).toHaveTextContent(/Running locally via Ollama/i);

    act(() => {
      vi.advanceTimersByTime(3000);
    });
    expect(status).toHaveTextContent("3s");
  });

  it("supports inline user prompt editing, Escape cancel, and assistant Regenerate", async () => {
    const onEditAndResubmit = vi.fn();
    const onRegenerateMessage = vi.fn();
    const writeText = vi.fn().mockResolvedValue(undefined);
    Object.defineProperty(navigator, "clipboard", {
      value: { writeText },
      configurable: true,
    });

    const activeThread: AuditThread = {
      id: "thread_edit",
      workspaceId: "default",
      title: "Edit test",
      scopeLabel: "All filings",
      company: "Apple Inc.",
      fiscalYears: [2024],
      updatedAt: new Date().toISOString(),
      messages: [
        {
          id: "m_u1",
          role: "user",
          text: "What was the launch price of iPhone 17 Pro?",
          timestamp: "8:00 PM",
        },
        {
          id: "m_a1",
          role: "assistant",
          text: DEMO_ABSTAINED_RESPONSE.answer,
          timestamp: "8:01 PM",
          response: DEMO_ABSTAINED_RESPONSE,
        },
      ],
    };

    render(
      <ChatView
        {...baseProps({
          activeThread,
          onEditAndResubmit,
          onRegenerateMessage,
        })}
      />,
    );

    // Edit -> Escape cancels
    fireEvent.click(screen.getByRole("button", { name: "Edit prompt" }));
    const editBox = screen.getByRole("textbox", { name: "Edit prompt text" });
    fireEvent.change(editBox, { target: { value: "Temporary edit" } });
    fireEvent.keyDown(editBox, { key: "Escape" });
    expect(screen.queryByRole("textbox", { name: "Edit prompt text" })).not.toBeInTheDocument();

    // Edit -> Save & resend
    fireEvent.click(screen.getByRole("button", { name: "Edit prompt" }));
    const editBox2 = screen.getByRole("textbox", { name: "Edit prompt text" });
    fireEvent.change(editBox2, { target: { value: "Updated FY2024 revenue question" } });
    fireEvent.click(screen.getByRole("button", { name: "Save & resend" }));
    expect(onEditAndResubmit).toHaveBeenCalledWith("m_u1", "Updated FY2024 revenue question");

    // Regenerate
    fireEvent.click(screen.getByRole("button", { name: "Regenerate answer" }));
    expect(onRegenerateMessage).toHaveBeenCalledWith("m_a1");

    // Honest copy on ABSTAINED copies abstention_reason when present
    fireEvent.click(screen.getByRole("button", { name: "Copy answer" }));
    await waitFor(() => {
      expect(writeText).toHaveBeenCalledWith(
        DEMO_ABSTAINED_RESPONSE.abstention_reason || DEMO_ABSTAINED_RESPONSE.answer,
      );
    });
  });

  it("shows Upload CTA when workspace has no documents and Ollama offline bar when unreachable", () => {
    const onOpenUpload = vi.fn();
    const onOpenSettings = vi.fn();

    render(
      <ChatView
        {...baseProps({
          documents: [],
          backendOnline: true,
          llmReachable: false,
          onOpenUpload,
          onOpenSettings,
        })}
      />,
    );

    expect(
      screen.getByText(/Upload your first PDF to start verified auditing/i),
    ).toBeInTheDocument();
    expect(screen.getByText(/Local Ollama is unreachable/i)).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: "Upload PDF" }));
    expect(onOpenUpload).toHaveBeenCalledTimes(1);

    fireEvent.click(screen.getByRole("button", { name: "Open Settings" }));
    expect(onOpenSettings).toHaveBeenCalledTimes(1);
  });

  it("renders Retry and Copy error actions on error bubbles", () => {
    const onRetryError = vi.fn();
    const activeThread: AuditThread = {
      id: "thread_err",
      workspaceId: "default",
      title: "Error test",
      scopeLabel: "All filings",
      company: "Apple Inc.",
      fiscalYears: [2024],
      updatedAt: new Date().toISOString(),
      messages: [
        { id: "u1", role: "user", text: "Check R&D spend", timestamp: "7:50 PM" },
        { id: "a1", role: "assistant", text: "", timestamp: "7:50 PM", error: "Ollama timed out" },
      ],
    };

    render(
      <ChatView
        {...baseProps({
          activeThread,
          llmReachable: false,
          onRetryError,
          onOpenSettings: vi.fn(),
        })}
      />,
    );

    fireEvent.click(screen.getByRole("button", { name: "Retry" }));
    expect(onRetryError).toHaveBeenCalledWith("Check R&D spend");
    expect(screen.getByRole("button", { name: "Copy error" })).toBeInTheDocument();
  });
});

describe("ChatView — Arabic / RTL & BiDi Support", () => {
  it("applies RTL direction and right alignment to Arabic user bubbles, composer, inline edit box, and auto dir to titles", () => {
    const arabicPrompt =
      "طيب بدي ياك تحكي لي بالعربي عن شو بحكي هذا الـ PDF اشرح لي بشكل سريع";
    const activeThread: AuditThread = {
      id: "thread_arabic",
      workspaceId: "default",
      title: "ملخص تقرير Alphabet Inc.",
      scopeLabel: "All filings",
      company: "Alphabet Inc.",
      fiscalYears: [2024],
      updatedAt: new Date().toISOString(),
      messages: [
        {
          id: "m_ar_1",
          role: "user",
          text: arabicPrompt,
          timestamp: "8:30 PM",
        },
      ],
    };

    render(<ChatView {...baseProps({ activeThread })} />);

    // Active thread header title uses dir="auto"
    const headerTitle = screen.getByText("ملخص تقرير Alphabet Inc.");
    expect(headerTitle).toHaveAttribute("dir", "auto");

    // User bubble uses detected RTL direction and right alignment
    const userBubble = screen.getByText(arabicPrompt);
    expect(userBubble).toHaveAttribute("dir", "rtl");
    expect(userBubble.className).toContain("text-right");

    // Composer textarea uses dir="auto" and switches to text-right when typing Arabic
    const composer = screen.getByRole("textbox", { name: "Ask about indexed SEC filings" });
    expect(composer).toHaveAttribute("dir", "auto");
    expect(composer.className).not.toContain("text-right");

    fireEvent.change(composer, { target: { value: arabicPrompt } });
    expect(composer.className).toContain("text-right");

    // Inline edit textarea uses dir="auto" and text-right for Arabic drafts
    const onEditAndResubmit = vi.fn();
    render(<ChatView {...baseProps({ activeThread, onEditAndResubmit })} />);
    const editButtons = screen.getAllByRole("button", { name: "Edit prompt" });
    fireEvent.click(editButtons[editButtons.length - 1]);
    const editBox = screen.getByRole("textbox", { name: "Edit prompt text" });
    expect(editBox).toHaveAttribute("dir", "auto");
    expect(editBox.className).toContain("text-right");

    fireEvent.change(editBox, { target: { value: "English follow-up question" } });
    expect(editBox.className).not.toContain("text-right");
  });

  it("keeps English user bubbles LTR and sets dir='auto' on History titles", () => {
    const englishThread: AuditThread = {
      id: "thread_en",
      workspaceId: "default",
      title: "FY2024 Alphabet revenue",
      scopeLabel: "All filings",
      company: "Alphabet Inc.",
      fiscalYears: [2024],
      updatedAt: new Date().toISOString(),
      messages: [
        {
          id: "m_en_1",
          role: "user",
          text: "What were Alphabet's 2024 revenues?",
          timestamp: "8:31 PM",
        },
      ],
    };

    const { unmount } = render(<ChatView {...baseProps({ activeThread: englishThread })} />);
    const userBubble = screen.getByText("What were Alphabet's 2024 revenues?");
    expect(userBubble).toHaveAttribute("dir", "ltr");
    expect(userBubble.className).not.toContain("text-right");
    unmount();

    render(
      <ChatView
        {...baseProps({
          chatSubView: "history",
          threads: [
            {
              ...englishThread,
              id: "thread_ar_hist",
              title: "ملخص تقرير Alphabet",
            },
          ],
        })}
      />,
    );
    expect(screen.getByText("ملخص تقرير Alphabet")).toHaveAttribute("dir", "auto");
  });
});
