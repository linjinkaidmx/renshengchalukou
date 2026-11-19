import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import type { StoryNode, StoryRun } from "../features/story/story.types";
import { StoryPage } from "./StoryPage";

const mockNode: StoryNode = {
  node_id: "node-1",
  parent_node_id: null,
  parent_node_ids: [],
  fragment_id: "frag-1",
  event_summary: "雨夜书店重逢",
  narrative_text: "第一页内容\n\n第二页内容\n\n第三页内容\n\n第四页内容\n\n第五页内容",
  pages: [
    "第1页：雨刚停时你走进路口那家旧书店。",
    "第2页：他在最高一排书架旁替你拿下了那本绝版小说。",
    "第3页：两杯热拿铁摆在窗边，聊到上个月的工作变动。",
    "第4页：他欲言又止地把话题转开，手机恰巧响了一声。",
    "第5页：门外天黑了下来，他站在台阶上问你要不要顺路搭一段。",
  ],
  genre: "romance",
  decision_prompt: "站在书店门口，你打算怎么做？",
  kan_shan_comment: "越是绕弯子问出口的邀请，往往越在意你的答案。",
  choices: [
    {
      id: "c1",
      label: "点头答应顺路一起走",
      hint: "趁雨水没落下来再靠近一步",
      next_node_ids: [],
      next_node_ids_by_tier: { quick: "", standard: "", deep: "" },
    },
    {
      id: "c2",
      label: "客气摆手说自己坐地铁回去",
      hint: "把分寸继续握在自己手里",
      next_node_ids: [],
      next_node_ids_by_tier: { quick: "", standard: "", deep: "" },
    },
  ],
  source_ref: { source_id: "zhihu:123", source_type: "zhihu", title: "旧书店经历" },
  source_facts: [],
  protagonist_facts: [],
  state_before: {},
  state_delta: {},
  state_after: {},
  consistency: { blocking: false },
  requires: [],
  forbids: [],
  topic_tags: ["relationship"],
  genre_tags: ["healing"],
  character_tags: [],
  event_tags: [],
  gender_dependency: false,
  required_gender: null,
  status: "ready",
  ending_id: null,
  test_only: false,
};

const mockRun: StoryRun = {
  run_id: "run-paginated",
  title: "测试分页故事",
  created_at: "2026-01-01T00:00:00Z",
  updated_at: "2026-01-01T00:00:00Z",
  saved_at: "2026-01-01T00:00:00Z",
  status: "running",
  mode: "api",
  intent: {
    schema_version: "story-weaver.intent.v1",
    entry_mode: "guided",
    topic_tags: ["relationship"],
    genre_tags: ["healing"],
    duration_tier: "standard",
    target_minutes: [10, 15],
    target_decisions: [4, 5],
    protagonist_gender_preference: "female",
    required_character_tags: [],
    excluded_character_tags: [],
    required_event_tags: [],
    excluded_event_tags: [],
  },
  current_node_id: "node-1",
  active_playthrough_id: "pt-1",
  opening_candidates: [],
  preview_opening_id: null,
  selected_opening_id: null,
  branch_tree: {
    schema_version: "story-weaver.branch-tree.v1",
    root_node_id: "node-1",
    current_node_id: "node-1",
    nodes: { "node-1": mockNode },
    edges: [],
    playthroughs: [
      {
        playthrough_id: "pt-1",
        path: ["node-1"],
        choices: {},
        status: "active",
        completed_at: null,
      },
    ],
    active_playthrough_id: "pt-1",
    target_decisions: [10, 10],
  },
};

const getNodeMock = vi.fn(async () => mockNode);

vi.mock("../features/story/useStoryStore", () => ({
  useStoryStore: () => ({
    state: { runs: [mockRun] },
    adapter: { mode: "api" },
    getNode: getNodeMock,
    choose: vi.fn(),
  }),
}));

vi.mock("../features/ask/useAskUser", () => ({
  useAskUser: () => ({
    ask: vi.fn(),
  }),
}));

describe("StoryPage 分页阅读交互", () => {
  afterEach(() => cleanup());

  beforeEach(() => {
    getNodeMock.mockClear();
    vi.spyOn(window, "scrollTo").mockImplementation(() => {});
  });

  it("初始显示第 1 / 5 页并隐藏抉择选项，翻到第 5 页后解锁看山点评与选项", async () => {
    render(
      <MemoryRouter initialEntries={["/story/run-paginated"]}>
        <Routes>
          <Route path="/story/:runId" element={<StoryPage />} />
        </Routes>
      </MemoryRouter>,
    );

    expect(await screen.findByText(/第1页：雨刚停时/)).toBeInTheDocument();
    expect(screen.getByText("第 1 / 5 页")).toBeInTheDocument();
    expect(screen.getByText("言情·温情")).toBeInTheDocument();
    expect(screen.getByText("第 1 / 10 次关键选择")).toBeInTheDocument();
    expect(screen.queryByTestId("choice-1")).toBeNull();
    expect(screen.getByText(/读完本回合全部 5 页后将出现新的岔路口选择/)).toBeInTheDocument();

    for (let step = 0; step < 4; step += 1) {
      fireEvent.click(screen.getByRole("button", { name: "下一页 →" }));
    }

    expect(await screen.findByText(/第5页：门外天黑了下来/)).toBeInTheDocument();
    expect(screen.getByText("第 5 / 5 页")).toBeInTheDocument();
    expect(screen.getByTestId("choice-1")).toBeInTheDocument();
    expect(screen.getByText(/越是绕弯子问出口的邀请/)).toBeInTheDocument();
  });
});
