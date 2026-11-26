import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { afterEach, describe, expect, it, vi } from "vitest";
import { v2Api } from "../api";
import type { BranchHistoryItem, StoryRun } from "../types";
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

    fireEvent.click(homeBtn);
    expect(screen.getByText("已回到首页")).toBeTruthy();
  });
});
