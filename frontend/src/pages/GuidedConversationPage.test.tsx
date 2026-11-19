import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { GuidedConversationPage } from "./GuidedConversationPage";

const mocks = vi.hoisted(() => ({
  runTurn: vi.fn(),
}));

vi.mock("../features/story/useStoryStore", () => ({
  useStoryStore: () => ({
    adapter: {
      mode: "api",
      runGuidedConversationTurnStream: mocks.runTurn,
    },
  }),
}));

describe("GuidedConversationPage", () => {
  afterEach(() => cleanup());

  beforeEach(() => {
    mocks.runTurn.mockReset();
  });

  it("asks one dynamic question and accepts the user's next answer", async () => {
    const tables = {
      user_collection: {
        story_theme: ["创业"],
        collection_meta: { question_count: 1 },
      },
    };
    mocks.runTurn
      .mockResolvedValueOnce({
        ok: true,
        action: "ask_user",
        status: "awaiting_user",
        assistant_message: "你更想了解辞职创业前的关键选择，还是创业后的经营压力？",
        question_text: "你更想了解辞职创业前的关键选择，还是创业后的经营压力？",
        target_information: ["decision_point"],
        three_tables: tables,
        question_count: 1,
      })
      .mockResolvedValueOnce({
        ok: true,
        action: "awaiting_fulltext",
        status: "awaiting_fulltext",
        assistant_message: "已检索到候选，但目前只有摘要。",
        candidate_count: 2,
        pending_fulltext: [{ content_id: "answer-1" }],
        search_feedback: { candidate_count: 2, fulltext_count: 0 },
        candidate_posts: [{ content_id: "answer-1", full_text_status: "summary_only" }],
        material_library: {
          counts: { pending_fulltext: 1, summary_only_sources: 1, partial_sources: 0 },
        },
        three_tables: tables,
      });

    render(<MemoryRouter><GuidedConversationPage /></MemoryRouter>);
    fireEvent.change(screen.getByLabelText("描述想体验的故事"), {
      target: { value: "我想体验创业。" },
    });
    fireEvent.click(screen.getByRole("button", { name: "开始体验" }));

    expect(await screen.findByText(/你更想了解辞职创业前的关键选择/)).toBeInTheDocument();
    expect(screen.getByLabelText("描述想体验的故事")).toBeEnabled();
    fireEvent.change(screen.getByLabelText("描述想体验的故事"), {
      target: { value: "我更想了解辞职前的犹豫和风险。" },
    });
    fireEvent.click(screen.getByRole("button", { name: "提交回答" }));

    expect(await screen.findByText(/目前有 1 篇候选等待完整正文/)).toBeInTheDocument();
    expect(screen.getByText(/搜索摘要 1 篇，部分正文 0 篇/)).toBeInTheDocument();
    expect(mocks.runTurn).toHaveBeenCalledTimes(2);
    expect(mocks.runTurn.mock.calls[1][0].messages).toEqual([
      { role: "user", content: "我想体验创业。" },
      { role: "assistant", content: "你更想了解辞职创业前的关键选择，还是创业后的经营压力？" },
      { role: "user", content: "我更想了解辞职前的犹豫和风险。" },
    ]);
    expect(mocks.runTurn.mock.calls[1][0].three_tables).toEqual(tables);
    expect(screen.getByLabelText("描述想体验的故事")).toBeDisabled();
    expect(screen.getByRole("button", { name: "新对话" })).toBeInTheDocument();
  });

  it("starts a new conversation with clean tables and search context", async () => {
    mocks.runTurn.mockResolvedValue({
      ok: true,
      action: "ask_user",
      status: "awaiting_user",
      assistant_message: "你想体验哪一种人生选择？",
      question_text: "你想体验哪一种人生选择？",
      target_information: ["decision_point"],
    });

    render(<MemoryRouter><GuidedConversationPage /></MemoryRouter>);
    fireEvent.change(screen.getByLabelText("描述想体验的故事"), {
      target: { value: "我想体验转行。" },
    });
    fireEvent.click(screen.getByRole("button", { name: "开始体验" }));
    expect(await screen.findByText("你想体验哪一种人生选择？")).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: "新对话" }));
    expect(screen.getByLabelText("描述想体验的故事")).toBeEnabled();
    expect(screen.getByLabelText("描述想体验的故事")).toHaveValue("");
  });
});
