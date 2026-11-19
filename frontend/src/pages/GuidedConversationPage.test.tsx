import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { GuidedConversationPage, START_SEED } from "./GuidedConversationPage";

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

  it("starts by itself and advances by clicking an option", async () => {
    const tables = {
      user_collection: {
        story_theme: ["创业"],
        collection_meta: { question_count: 1 },
      },
    };
    const question = "你更想了解辞职创业前的关键选择，还是创业后的经营压力？";
    const option = "辞职前的关键选择";
    mocks.runTurn
      .mockResolvedValueOnce({
        ok: true,
        action: "ask_user",
        status: "awaiting_user",
        assistant_message: question,
        question_text: question,
        question_options: [option, "创业后的经营压力", "先攒够两年的钱"],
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

    // 用户什么都没输入，AI 先开口
    expect(await screen.findByText(new RegExp(question.slice(0, 8)))).toBeInTheDocument();
    expect(mocks.runTurn).toHaveBeenCalledTimes(1);
    expect(mocks.runTurn.mock.calls[0][0].messages).toEqual([
      { role: "user", content: START_SEED },
    ]);

    // 点一个选项就往前走，不需要打字
    fireEvent.click(screen.getByRole("button", { name: option }));
    expect(await screen.findByText(/目前有 1 篇候选等待完整正文/)).toBeInTheDocument();
    expect(screen.getByText(/搜索摘要 1 篇，部分正文 0 篇/)).toBeInTheDocument();
    expect(mocks.runTurn.mock.calls[1][0].messages).toEqual([
      { role: "user", content: START_SEED },
      { role: "assistant", content: question },
      { role: "user", content: option },
    ]);
    expect(mocks.runTurn.mock.calls[1][0].three_tables).toEqual(tables);
    expect(screen.getByLabelText("描述想体验的故事")).toBeDisabled();
  });

  it("starts a fresh conversation with only the start seed", async () => {
    mocks.runTurn.mockResolvedValue({
      ok: true,
      action: "ask_user",
      status: "awaiting_user",
      assistant_message: "你想体验哪一种人生选择？",
      question_text: "你想体验哪一种人生选择？",
      question_options: ["裸辞回老家", "转行不换城市", "先在职准备"],
      target_information: ["decision_point"],
    });

    render(<MemoryRouter><GuidedConversationPage /></MemoryRouter>);
    expect(await screen.findByText("你想体验哪一种人生选择？")).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: "新对话" }));
    await waitFor(() => expect(mocks.runTurn).toHaveBeenCalledTimes(2));
    expect(mocks.runTurn.mock.calls[1][0].messages).toEqual([
      { role: "user", content: START_SEED },
    ]);
    expect(screen.getByLabelText("描述想体验的故事")).toHaveValue("");
  });
});
