import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { afterEach, describe, expect, it, vi } from "vitest";
import { v2Api } from "../../shared/api";
import type { BranchHistoryItem, StoryRun } from "../../shared/types";
import { V2EndingPage } from "./EndingPage";

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});

const historyItems: BranchHistoryItem[] = [
  {
    node_id: "node-1",
    depth: 0,
    stage_kind: "intro",
    chosen_from_label: "",
    is_custom_choice: false,
    is_ending: false,
    is_current: false,
    time_marker: "第 1 幕",
    summary: "开篇第一幕",
    narrative: "开篇第一幕。",
    pages: ["开篇第一幕。"],
    choices: [],
    next_chosen_label: "走向那扇门",
    next_choice_id: "c1",
  },
  {
    node_id: "node-2",
    depth: 1,
    stage_kind: "ending",
    chosen_from_label: "走向那扇门",
    is_custom_choice: false,
    is_ending: true,
    is_current: true,
    time_marker: "结局",
    summary: "一起推开监控室的门",
    narrative: "两人一起推开监控室的门。",
    pages: ["两人一起推开监控室的门。"],
    choices: [],
    next_chosen_label: "",
    next_choice_id: "",
  },
];

const completedRun = {
  run_id: "run-end-1",
  status: "completed",
  ending_text: "两人一起推开监控室的门。",
  sources: [],
  ledger: { persons: [] },
  tree: {
    run_id: "run-end-1",
    root_id: "node-1",
    current_node_id: "node-2",
    nodes: {
      "node-2": {
        node_id: "node-2",
        is_ending: true,
        narrative: "两人一起推开监控室的门。",
        pages: ["两人一起推开监控室的门。"],
      },
    },
  },
} as unknown as StoryRun;

describe("V2EndingPage", () => {
  it("将分支圆点历程轨放在中间主体右侧而非顶栏内，并在底部提供返回首页选项", async () => {
    vi.spyOn(v2Api, "getRun").mockResolvedValue({ run: completedRun });
    vi.spyOn(v2Api, "getHistory").mockResolvedValue({
      run_id: "run-end-1",
      current_node_id: "node-2",
      history: historyItems,
    });

    const { container } = render(
      <MemoryRouter initialEntries={["/v2/ending/run-end-1"]}>
        <Routes>
          <Route path="/v2/ending/:runId" element={<V2EndingPage />} />
          <Route path="/v2" element={<div>已回到首页</div>} />
        </Routes>
      </MemoryRouter>,
    );

    await waitFor(() => {
      expect(screen.getByText("两人一起推开监控室的门。")).toBeTruthy();
    });

    const railAside = await screen.findByLabelText("分支回看与回退导航");
    expect(railAside.closest(".v2-topbar")).toBeNull();
    expect(railAside.closest(".v2-story-shell")).toBeTruthy();
    expect(container.querySelector(".v2-story-shell > .v2-story-main")).toBeTruthy();

    const homeBtn = screen.getByRole("button", { name: "返回首页" });
    expect(homeBtn.closest(".v2-ending-actions")).toBeTruthy();

    vi.spyOn(v2Api, "getShareCard").mockResolvedValue({
      share_card: {
        run_id: "run-end-1",
        title: "监控室门后",
        genre: "suspense",
        genre_label: "悬疑·烧脑",
        tone: "烧脑",
        theme: "旧案真相",
        cover_url: "/life-crossroads/covers/suspense.webp",
        completed_at: "2026-11-30T12:00:00Z",
        stage_count: 2,
        choice_trail: ["走向那扇门"],
        verdict: "有些门一旦推开，余生都会站在光影分界线上。",
        candidate_quotes: ["有些门一旦推开，余生都会站在光影分界线上。"],
        ending_excerpt: "两人一起推开监控室的门。",
      },
    });
    const shareBtn = screen.getByRole("button", { name: "生成分享海报" });
    fireEvent.click(shareBtn);
    expect(await screen.findByRole("dialog", { name: "生成你的通关分享海报" })).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "关闭分享海报弹窗" }));

    fireEvent.click(homeBtn);
    expect(screen.getByText("已回到首页")).toBeTruthy();
  });

  it("提供重走一遍来时路入口并跳转到 /v2/replay/:runId", async () => {
    vi.spyOn(v2Api, "getRun").mockResolvedValue({ run: completedRun });
    vi.spyOn(v2Api, "getHistory").mockResolvedValue({
      run_id: "run-end-1",
      current_node_id: "node-2",
      history: historyItems,
    });

    render(
      <MemoryRouter initialEntries={["/v2/ending/run-end-1"]}>
        <Routes>
          <Route path="/v2/ending/:runId" element={<V2EndingPage />} />
          <Route path="/v2/replay/:runId" element={<div>replay-route-ok</div>} />
        </Routes>
      </MemoryRouter>,
    );

    const replayBtn = await screen.findByRole("button", { name: "重走一遍来时路" });
    fireEvent.click(replayBtn);
    expect(await screen.findByText("replay-route-ok")).toBeTruthy();
  });
});
