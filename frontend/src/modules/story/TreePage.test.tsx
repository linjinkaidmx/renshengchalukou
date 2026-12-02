import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { afterEach, describe, expect, it, vi } from "vitest";
import { v2Api } from "../../shared/api";
import type { BranchHistoryItem, StoryRun, TreeView } from "../../shared/types";
import { V2TreePage } from "./TreePage";

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});

const mockTree: TreeView = {
  run_id: "run-tree-1",
  root_id: "n0",
  current_node_id: "n2",
  nodes: {
    n0: {
      node_id: "n0",
      parent_id: null,
      depth: 0,
      path_id: "root",
      is_ending: false,
      // 模拟后端 freeze_siblings_of 把主线祖先标成 frozen 的真实场景
      frozen_state: "frozen",
      chosen_from_label: "",
      choices: [
        { choice_id: "c1", label: "先下楼梯找烟灰缸", hint: "去一楼看看动静", tension: "steady", search_hint: "", source_id: "" },
        { choice_id: "c2", label: "先反锁房门静观其变", hint: "留在屋里观察门缝", tension: "bold", search_hint: "", source_id: "" },
        { choice_id: "c3", label: "推开窗朝院子喊一声", hint: "试探院外是否有人", tension: "twist", search_hint: "", source_id: "" },
      ],
    },
    n1: {
      node_id: "n1",
      parent_id: "n0",
      depth: 1,
      path_id: "root/c1",
      is_ending: false,
      frozen_state: "frozen",
      chosen_from_label: "先下楼梯找烟灰缸",
      choice_id_from: "c1",
      choices: [
        { choice_id: "c1a", label: "把烟灰缸底翻过来查印记", hint: "", tension: "steady", search_hint: "", source_id: "" },
        { choice_id: "c1b", label: "假装没看见直接上楼", hint: "", tension: "bold", search_hint: "", source_id: "" },
      ],
    },
    n1_alt: {
      node_id: "n1_alt",
      parent_id: "n0",
      depth: 1,
      path_id: "root/c2",
      is_ending: false,
      frozen_state: "frozen",
      chosen_from_label: "先反锁房门静观其变",
      choice_id_from: "c2",
      choices: [],
    },
    n2: {
      node_id: "n2",
      parent_id: "n1",
      depth: 2,
      path_id: "root/c1/c1a",
      is_ending: true,
      frozen_state: "current",
      chosen_from_label: "把烟灰缸底翻过来查印记",
      choice_id_from: "c1a",
      choices: [],
    },
  },
};

const mockHistory: BranchHistoryItem[] = [
  {
    node_id: "n0",
    depth: 0,
    stage_kind: "intro",
    chosen_from_label: "",
    is_custom_choice: false,
    is_ending: false,
    is_current: false,
    time_marker: "第 1 幕",
    summary: "午夜回老宅，客厅灯忽明忽暗。",
    narrative: "午夜回老宅，客厅灯忽明忽暗。",
    pages: ["午夜回老宅，客厅灯忽明忽暗。"],
    choices: mockTree.nodes.n0.choices,
    next_chosen_label: "先下楼梯找烟灰缸",
    next_choice_id: "c1",
  },
  {
    node_id: "n1",
    depth: 1,
    stage_kind: "turn",
    chosen_from_label: "先下楼梯找烟灰缸",
    is_custom_choice: false,
    is_ending: false,
    is_current: false,
    time_marker: "第 2 幕",
    summary: "茶几上的铜烟灰缸里残留着未冷的香灰。",
    narrative: "茶几上的铜烟灰缸里残留着未冷的香灰。",
    pages: ["茶几上的铜烟灰缸里残留着未冷的香灰。"],
    choices: mockTree.nodes.n1.choices,
    next_chosen_label: "把烟灰缸底翻过来查印记",
    next_choice_id: "c1a",
  },
  {
    node_id: "n2",
    depth: 2,
    stage_kind: "ending",
    chosen_from_label: "把烟灰缸底翻过来查印记",
    is_custom_choice: false,
    is_ending: true,
    is_current: true,
    time_marker: "结局",
    summary: "你认出了底部的旧刻痕，老宅的谜底终于揭开。",
    narrative: "你认出了底部的旧刻痕，老宅的谜底终于揭开。",
    pages: ["你认出了底部的旧刻痕，老宅的谜底终于揭开。"],
    choices: [],
    next_chosen_label: "",
    next_choice_id: "",
  },
];

const mockRun = {
  run_id: "run-tree-1",
  status: "completed",
  title: "老宅门缝后的灰地垫",
  ending_text: "你认出了底部的旧刻痕，老宅的谜底终于揭开。",
  sources: [],
  ledger: { persons: [] },
  tree: {
    root_id: "n0",
    current_node_id: "n2",
    nodes: {
      n0: { node_id: "n0", narrative: "午夜回老宅，客厅灯忽明忽暗。" },
      n1: { node_id: "n1", narrative: "茶几上的铜烟灰缸里残留着未冷的香灰。" },
      n1_alt: { node_id: "n1_alt", narrative: "你反锁房门，门缝外传来极轻的脚步声。" },
      n2: { node_id: "n2", narrative: "你认出了底部的旧刻痕，老宅的谜底终于揭开。" },
    },
  },
} as unknown as StoryRun;

describe("V2TreePage", () => {
  it("准确区分主线祖先、曾探旁支与未走岔路，支持节点详情联动与未走岔路开关", async () => {
    vi.spyOn(v2Api, "getTree").mockResolvedValue({ tree: mockTree });
    vi.spyOn(v2Api, "getHistory").mockResolvedValue({
      run_id: "run-tree-1",
      current_node_id: "n2",
      history: mockHistory,
    });
    vi.spyOn(v2Api, "getRun").mockResolvedValue({ run: mockRun });

    const { container } = render(
      <MemoryRouter initialEntries={["/v2/tree/run-tree-1"]}>
        <Routes>
          <Route path="/v2/tree/:runId" element={<V2TreePage />} />
        </Routes>
      </MemoryRouter>,
    );

    // 主线节点即使后端 frozen_state="frozen"，前端也必须识别为 is-main，只有真正离主线的 n1_alt 是 is-abandoned
    const mainNodeBtn = await screen.findByRole("button", { name: /第 2 幕：先下楼梯找烟灰缸/ });
    expect(mainNodeBtn.className).toContain("is-main");
    expect(mainNodeBtn.className).not.toContain("is-abandoned");

    const altNodeBtn = screen.getByRole("button", { name: /第 2 幕：先反锁房门静观其变/ });
    expect(altNodeBtn.className).toContain("is-abandoned");

    // 不再显示原始十六进制短 ID，而是展示完整中文故事名与 SVG 连线
    expect(container.querySelectorAll("svg.v2-tree-edges-svg path.v2-tree-edge").length).toBeGreaterThanOrEqual(4);
    expect(screen.getByText("《老宅门缝后的灰地垫》")).toBeTruthy();

    // 点击未走岔路胶囊：定位到父节点并给出回退引导
    const ghostBtn = screen.getByRole("button", { name: "未走岔路：推开窗朝院子喊一声" });
    fireEvent.click(ghostBtn);
    expect(screen.getByText(/想探访未走岔路/)).toBeTruthy();
    expect(screen.getByText("「推开窗朝院子喊一声」")).toBeTruthy();

    // 切换隐藏未走岔路
    const toggleBtn = screen.getByRole("button", { name: /隐藏未走岔路/ });
    fireEvent.click(toggleBtn);
    expect(screen.queryByRole("button", { name: "未走岔路：推开窗朝院子喊一声" })).toBeNull();

    // 点击曾探旁支节点，右侧卷宗展示其剧情片段
    fireEvent.click(altNodeBtn);
    const inspector = screen.getByLabelText("节点详情与回退操作");
    expect(within(inspector).getByText("你反锁房门，门缝外传来极轻的脚步声。")).toBeTruthy();
  });

  it("支持从卷宗面板回退重选与只读回看指定主线节点", async () => {
    vi.spyOn(v2Api, "getTree").mockResolvedValue({ tree: mockTree });
    vi.spyOn(v2Api, "getHistory").mockResolvedValue({
      run_id: "run-tree-1",
      current_node_id: "n2",
      history: mockHistory,
    });
    vi.spyOn(v2Api, "getRun").mockResolvedValue({ run: mockRun });
    const spyRewind = vi.spyOn(v2Api, "rewind").mockResolvedValue({
      node: { node_id: "n1" } as never,
      status: "running",
      rewound_from_node_id: "n2",
      history: [],
    });

    render(
      <MemoryRouter initialEntries={["/v2/tree/run-tree-1"]}>
        <Routes>
          <Route path="/v2/tree/:runId" element={<V2TreePage />} />
          <Route path="/v2/story/:runId" element={<div>rewound-to-story</div>} />
          <Route path="/v2/ending/:runId" element={<div>review-on-ending</div>} />
        </Routes>
      </MemoryRouter>,
    );

    const n1Btn = await screen.findByRole("button", { name: /第 2 幕：先下楼梯找烟灰缸/ });
    fireEvent.click(n1Btn);

    // 验证只读回看入口存在
    expect(screen.getByRole("button", { name: "📖 只读回看这一幕" })).toBeTruthy();

    // 点击回退至此节点重选
    fireEvent.click(screen.getByRole("button", { name: "↩ 回退至此节点重选" }));
    await waitFor(() => {
      expect(spyRewind).toHaveBeenCalledWith("run-tree-1", "n1");
    });
    expect(await screen.findByText("rewound-to-story")).toBeTruthy();
  });

  it("加载失败时展示友好恢复页并支持点击重试", async () => {
    const spyTree = vi
      .spyOn(v2Api, "getTree")
      .mockRejectedValueOnce(new Error("网络波动"))
      .mockResolvedValueOnce({ tree: mockTree });
    vi.spyOn(v2Api, "getHistory").mockResolvedValue({
      run_id: "run-tree-1",
      current_node_id: "n2",
      history: mockHistory,
    });
    vi.spyOn(v2Api, "getRun").mockResolvedValue({ run: mockRun });

    render(
      <MemoryRouter initialEntries={["/v2/tree/run-tree-1"]}>
        <Routes>
          <Route path="/v2/tree/:runId" element={<V2TreePage />} />
        </Routes>
      </MemoryRouter>,
    );

    expect(await screen.findByText("暂时无法读取分支地图")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "重新加载分支地图" }));

    await waitFor(() => {
      expect(spyTree).toHaveBeenCalledTimes(2);
    });
    expect(await screen.findByRole("button", { name: /第 2 幕：先下楼梯找烟灰缸/ })).toBeTruthy();
  });
});
