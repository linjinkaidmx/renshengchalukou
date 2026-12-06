import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter, Route, Routes, useLocation } from "react-router-dom";
import { afterEach, describe, expect, it, vi } from "vitest";
import { v2Api } from "../../shared/api";
import type { BranchHistoryItem, StoryRun } from "../../shared/types";
import { ReplayJourneyPage } from "./ReplayJourneyPage";

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});

const replayHistory: BranchHistoryItem[] = [
  {
    node_id: "n1",
    depth: 0,
    stage_kind: "intro",
    chosen_from_label: "",
    is_custom_choice: false,
    is_ending: false,
    is_current: false,
    time_marker: "第 1 幕 · 雨夜车站",
    summary: "月台等车",
    narrative: "雨点打在站台雨棚上。",
    pages: ["雨点打在站台雨棚上。"],
    genre: "realistic",
    choices: [
      { choice_id: "c1", label: "先打个电话问清楚", hint: "直接联系", tension: "steady", search_hint: "", source_id: "" },
      { choice_id: "c2", label: "先去便利店买把伞", hint: "缓冲片刻", tension: "steady", search_hint: "", source_id: "" },
      { choice_id: "c3", label: "原地坐着再等等", hint: "按兵不动", tension: "steady", search_hint: "", source_id: "" },
    ],
    next_chosen_label: "先去便利店买把伞",
    next_choice_id: "c2",
    next_is_custom_choice: false,
  },
  {
    node_id: "n2",
    depth: 1,
    stage_kind: "development",
    chosen_from_label: "先去便利店买把伞",
    is_custom_choice: false,
    is_ending: false,
    is_current: false,
    time_marker: "第 2 幕 · 便利店灯下",
    summary: "买了雨伞",
    narrative: "便利店暖光下，你碰见了拎着行李箱的他。",
    pages: ["便利店暖光下，你碰见了拎着行李箱的他。"],
    genre: "realistic",
    choices: [
      { choice_id: "c4", label: "默默站在一旁", hint: "静观其变", tension: "steady", search_hint: "", source_id: "" },
      { choice_id: "c5", label: "装作没看见", hint: "避开交集", tension: "steady", search_hint: "", source_id: "" },
      { choice_id: "c6", label: "挥手打招呼", hint: "正面寒暄", tension: "steady", search_hint: "", source_id: "" },
    ],
    next_chosen_label: "把新买的透明伞递给他然后自己淋雨跑回站台",
    next_choice_id: "custom-9",
    next_is_custom_choice: true,
  },
  {
    node_id: "n3",
    depth: 2,
    stage_kind: "ending",
    chosen_from_label: "把新买的透明伞递给他然后自己淋雨跑回站台",
    is_custom_choice: true,
    is_ending: true,
    is_current: true,
    time_marker: "终章",
    summary: "各奔前程",
    narrative: "你跑进站台的时候浑身湿透，但他第二天寄回了那把干伞。",
    pages: ["你跑进站台的时候浑身湿透，但他第二天寄回了那把干伞。"],
    genre: "realistic",
    choices: [],
    next_chosen_label: "",
    next_choice_id: "",
    next_is_custom_choice: false,
  },
];

const completedRun = {
  run_id: "run-replay-1",
  status: "completed",
  title: "便利店透明伞",
  intent: { theme: "错过的重逢", tone: "克制真实", genre: "realistic" },
  ending_text: "你跑进站台的时候浑身湿透，但他第二天寄回了那把干伞。",
  sources: [],
  ledger: { anchor: { protagonist_name: "林舟", gender: "男", age: "26" }, persons: [], timeline: [], events: [] },
  created_at: "2026-11-30T10:00:00Z",
  updated_at: "2026-11-30T11:00:00Z",
} as unknown as StoryRun;

describe("ReplayJourneyPage", () => {
  it("零 LLM 调用沿当年原路逐幕回放，展示全部 3 个选项但仅锁定当年所选，并支持再走一遍或回退改选", async () => {
    vi.spyOn(v2Api, "getRun").mockResolvedValue({ run: completedRun });
    vi.spyOn(v2Api, "getHistory").mockResolvedValue({
      run_id: "run-replay-1",
      current_node_id: "n3",
      history: replayHistory,
    });
    const spyChoose = vi.spyOn(v2Api, "choose");
    const spyRewind = vi.spyOn(v2Api, "rewind").mockResolvedValue({
      node: { node_id: "n2" } as never,
      status: "running",
      rewound_from_node_id: "n3",
      history: replayHistory.slice(0, 2),
    });

    render(
      <MemoryRouter initialEntries={["/v2/replay/run-replay-1"]}>
        <Routes>
          <Route path="/v2/replay/:runId" element={<ReplayJourneyPage />} />
          <Route path="/v2/story/:runId" element={<div>live-story-route</div>} />
          <Route path="/v2/ending/:runId" element={<div>ending-route</div>} />
        </Routes>
      </MemoryRouter>,
    );

    // 第 1 幕展示正文，不渲染顶部篇章铭牌条（仅保留右侧操作栏），结尾展示全部 3 个选项
    expect(await screen.findByText("雨点打在站台雨棚上。")).toBeTruthy();
    expect(document.querySelector(".v2-ctrl-plaque")).toBeNull();
    expect(screen.queryByText(/来时路 1\/3 幕/)).toBeNull();
    expect(screen.getByRole("button", { name: "设置与导航" })).toBeTruthy();

    const opt1 = screen.getByRole("button", { name: /先打个电话问清楚/ }) as HTMLButtonElement;
    const opt2 = screen.getByRole("button", { name: /先去便利店买把伞/ }) as HTMLButtonElement;
    const opt3 = screen.getByRole("button", { name: /原地坐着再等等/ }) as HTMLButtonElement;
    expect(opt1.disabled).toBe(true);
    expect(opt3.disabled).toBe(true);
    expect(opt2.disabled).toBe(false);

    // 点不可选的旧选项无效，点击当年所选 c2 推进到第 2 幕（零 choose 请求）
    fireEvent.click(opt1);
    expect(screen.getByText("雨点打在站台雨棚上。")).toBeTruthy();

    fireEvent.click(opt2);
    expect(await screen.findByText("便利店暖光下，你碰见了拎着行李箱的他。")).toBeTruthy();
    expect(spyChoose).not.toHaveBeenCalled();

    // 第 2 幕（当年自定义选项）：3 个原选项全部展示且 disabled，额外可点击当年写下的选择推进到终章
    const opt4 = screen.getByRole("button", { name: /默默站在一旁/ }) as HTMLButtonElement;
    const opt5 = screen.getByRole("button", { name: /装作没看见/ }) as HTMLButtonElement;
    const opt6 = screen.getByRole("button", { name: /挥手打招呼/ }) as HTMLButtonElement;
    expect(opt4.disabled).toBe(true);
    expect(opt5.disabled).toBe(true);
    expect(opt6.disabled).toBe(true);

    const customBtn = screen.getByRole("button", { name: /把新买的透明伞递给他然后自己淋雨跑回站台/ }) as HTMLButtonElement;
    expect(customBtn.disabled).toBe(false);
    fireEvent.click(customBtn);

    // 抵达结局幕完成卡片，再重走一遍回到第 1 幕
    expect(await screen.findByText("你跑进站台的时候浑身湿透，但他第二天寄回了那把干伞。")).toBeTruthy();
    expect(screen.getByText("你已重走完这段来时路")).toBeTruthy();

    fireEvent.click(screen.getByRole("button", { name: "再重走一遍" }));
    expect(await screen.findByText("雨点打在站台雨棚上。")).toBeTruthy();

    // 在第 1 幕点击“回退到此幕改选”触发 rewind 并跳往实时故事页
    fireEvent.click(screen.getByRole("button", { name: "↩ 回退到此幕改选" }));
    await waitFor(() => {
      expect(spyRewind).toHaveBeenCalledWith("run-replay-1", "n1");
    });
    expect(await screen.findByText("live-story-route")).toBeTruthy();
    expect(spyChoose).not.toHaveBeenCalled();
  });

  it("点击返回结局页时携带 skipEpilogue 状态直返当前终局页", async () => {
    vi.spyOn(v2Api, "getRun").mockResolvedValue({ run: completedRun });
    vi.spyOn(v2Api, "getHistory").mockResolvedValue({
      run_id: "run-replay-1",
      current_node_id: "n3",
      history: replayHistory,
    });

    function EndingProbe() {
      const loc = useLocation();
      const skip = Boolean((loc.state as { skipEpilogue?: boolean } | null)?.skipEpilogue);
      return <div>{skip ? "ending-direct-ok" : "ending-with-epilogue"}</div>;
    }

    render(
      <MemoryRouter initialEntries={["/v2/replay/run-replay-1"]}>
        <Routes>
          <Route path="/v2/replay/:runId" element={<ReplayJourneyPage />} />
          <Route path="/v2/ending/:runId" element={<EndingProbe />} />
        </Routes>
      </MemoryRouter>,
    );

    expect(await screen.findByText("雨点打在站台雨棚上。")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "返回结局页" }));
    expect(await screen.findByText("ending-direct-ok")).toBeTruthy();
  });

  it("重走期间切换账号后，打开海报使用当前账号昵称", async () => {
    vi.spyOn(v2Api, "getRun").mockResolvedValue({ run: completedRun });
    vi.spyOn(v2Api, "getHistory").mockResolvedValue({
      run_id: "run-replay-1", current_node_id: "n3", history: replayHistory,
    });
    let nickname = "账号甲";
    vi.spyOn(v2Api, "authMe").mockImplementation(async () => ({
      authenticated: true, auth_mode: "zhihu", mock_login_available: false,
      zhihu_oauth_available: true, user: { id: nickname, nickname, auth_source: "zhihu" },
    }));
    vi.spyOn(v2Api, "getShareCard").mockRejectedValue(new Error("offline"));

    render(
      <MemoryRouter initialEntries={["/v2/replay/run-replay-1"]}>
        <Routes><Route path="/v2/replay/:runId" element={<ReplayJourneyPage />} /></Routes>
      </MemoryRouter>,
    );
    fireEvent.click(await screen.findByRole("button", { name: /先去便利店买把伞/ }));
    fireEvent.click(await screen.findByRole("button", { name: /把新买的透明伞递给他然后自己淋雨跑回站台/ }));
    nickname = "账号乙";
    fireEvent(document, new Event("visibilitychange"));
    fireEvent.click(screen.getByRole("button", { name: "生成分享海报" }));
    const author = await screen.findByLabelText("4. 旅人署名") as HTMLInputElement;
    await waitFor(() => expect(author.value).toBe("账号乙"));
  });

  it("知乎登录后重走页抵达终章打开海报弹窗时默认署名使用知乎昵称", async () => {
    vi.spyOn(v2Api, "getRun").mockResolvedValue({ run: completedRun });
    vi.spyOn(v2Api, "getHistory").mockResolvedValue({
      run_id: "run-replay-1",
      current_node_id: "n3",
      history: replayHistory,
    });
    vi.spyOn(v2Api, "authMe").mockResolvedValue({
      authenticated: true,
      auth_mode: "zhihu",
      mock_login_available: false,
      zhihu_oauth_available: true,
      user: { id: "u-z-replay", nickname: "重走知乎旅人", auth_source: "zhihu" },
    });
    vi.spyOn(v2Api, "getShareCard").mockRejectedValue(new Error("offline"));

    render(
      <MemoryRouter initialEntries={["/v2/replay/run-replay-1"]}>
        <Routes>
          <Route path="/v2/replay/:runId" element={<ReplayJourneyPage />} />
        </Routes>
      </MemoryRouter>,
    );

    fireEvent.click(await screen.findByRole("button", { name: /先去便利店买把伞/ }));
    fireEvent.click(await screen.findByRole("button", { name: /把新买的透明伞递给他然后自己淋雨跑回站台/ }));
    fireEvent.click(await screen.findByRole("button", { name: "生成分享海报" }));

    const authorInput = (await screen.findByLabelText("4. 旅人署名")) as HTMLInputElement;
    await waitFor(() => {
      expect(authorInput.value).toBe("重走知乎旅人");
    });
  });
});
