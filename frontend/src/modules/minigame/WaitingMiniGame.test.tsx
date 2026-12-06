import { act, cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { v2Api } from "../../shared/api";
import type { MiniGameCatalogItem, MiniGameSession, StoryNode, StoryRun } from "../../shared/types";
import { V2OpeningPage } from "../story/OpeningPage";
import { V2StoryPage } from "../story/StoryPage";
import { WaitingMiniGameOverlay } from "./WaitingMiniGameOverlay";

vi.mock("../voice/VoicePlayer", () => ({ VoicePlayer: () => null }));
vi.mock("../voice/voiceProviderFactory", () => ({
  createVoiceProvider: () => ({ stop: () => {}, dispose: () => {} }),
}));

const CATALOG: MiniGameCatalogItem[] = [
  {
    type: "clue_lock",
    title: "解开线索密码锁",
    category: "逻辑",
    summary: "综合提示推理 3 位数字密码。",
    estimated_seconds: 22,
    featured: false,
    inspiration: "机械拨盘数字逻辑破译",
  },
  {
    type: "gold_grapple",
    title: "限时机械打捞",
    category: "物理操作",
    summary: "抓准角度发射机械爪打捞密钥。",
    estimated_seconds: 28,
    featured: true,
    inspiration: "经典摆钩机制",
  },
];

function makePreviewSession(overrides: Partial<MiniGameSession> = {}): MiniGameSession {
  return {
    session_id: "mg-preview-1",
    run_id: "preview",
    node_id: "preview",
    choice_id: "clue_lock",
    game_type: "clue_lock",
    title: "解开线索密码锁",
    status: "pending",
    challenge_payload: {
      digits: 3,
      clues: [{ code: "123", exact: 1, misplaced: 0 }],
    },
    failure_choice_id: "preview-fallback",
    result: null,
    resolved_choice_id: null,
    next_node_id: null,
    expires_at: "2099-01-01T00:00:00Z",
    created_at: "2026-11-30T00:00:00Z",
    completed_at: null,
    ...overrides,
  };
}

function makeRun(status: StoryRun["status"], node?: StoryNode): StoryRun {
  return {
    run_id: "saved",
    status,
    title: "雨夜抉择",
    intent: { genre: "suspense", theme: "雨夜真相" },
    ledger: null,
    budget: { target_nodes: 5 },
    sources: [],
    ending_text: "",
    tree: {
      current_node_id: node?.node_id || "",
      root_id: node ? node.node_id : "",
      nodes: node ? { [node.node_id]: node } : {},
    },
    navigation_epoch: 0,
    pending_choice: null,
  } as unknown as StoryRun;
}

const firstActGalNode: StoryNode = {
  node_id: "root",
  run_id: "saved",
  parent_id: null,
  depth: 0,
  path_id: "root",
  genre: "suspense",
  narrative: "雨点敲在档案室玻璃上，林晚推门进来。",
  pages: ["雨点敲在档案室玻璃上，林晚推门进来。"],
  speech_segments: [
    {
      segment_id: "seg-1",
      page_index: 0,
      order: 1,
      speaker_type: "character",
      character_id: "p_npc",
      speaker_name: "林晚",
      beat_type: "dialogue",
      text: "【轻声开口】第一幕已经准备好了，我们出发吧。",
    },
  ],
  visual: {
    background: { url: "/assets/scenes/open.png" },
    portraits: [],
    status: "ready",
  },
  choices: [{ choice_id: "c1", label: "翻开旧档案", hint: "", tension: "steady", search_hint: "", source_id: "" }],
  source_ids: [],
  stage_kind: "intro",
  phase_score: 0.1,
  is_ending: false,
};

let currentRun: StoryRun;
const OriginalImage = globalThis.Image;

const renderStory = () =>
  render(
    <MemoryRouter initialEntries={["/v2/story/saved"]}>
      <Routes>
        <Route path="/v2/story/:runId" element={<V2StoryPage />} />
        <Route path="/v2" element={<div>故事存档列表</div>} />
      </Routes>
    </MemoryRouter>,
  );

beforeEach(() => {
  localStorage.clear();
  window.scrollTo = vi.fn();
  globalThis.Image = class {
    onload: (() => void) | null = null;
    onerror: (() => void) | null = null;
    set src(_v: string) {
      queueMicrotask(() => this.onload?.());
    }
  } as unknown as typeof Image;

  currentRun = makeRun("opening");
  vi.spyOn(v2Api, "getRun").mockImplementation(async () => ({ run: currentRun }));
  vi.spyOn(v2Api, "getNode").mockRejectedValue(new Error("secondary"));
  vi.spyOn(v2Api, "getHistory").mockResolvedValue({ history: [], run_id: "saved", current_node_id: "" });
  vi.spyOn(v2Api, "getTree").mockRejectedValue(new Error("secondary"));
  vi.spyOn(v2Api, "getLedger").mockRejectedValue(new Error("secondary"));
  vi.spyOn(v2Api, "listGenres").mockResolvedValue({ genres: [] });
  vi.spyOn(v2Api, "listMinigameCatalog").mockResolvedValue({ games: CATALOG });
  vi.spyOn(v2Api, "minigameRecords").mockResolvedValue({
    records: [
      {
        game_type: "clue_lock",
        title: "解开线索密码锁",
        play_count: 2,
        pass_count: 1,
        best_score: null,
        last_played_at: "2026-11-30T10:00:00Z",
      },
    ],
  });
});

afterEach(() => {
  cleanup();
  globalThis.Image = OriginalImage;
  vi.restoreAllMocks();
});

describe("等待第一幕生成期间可玩小游戏", () => {
  it("等待小游戏只显示中性状态，不暴露题材、标题、原始进度消息或错误", async () => {
    const onClose = vi.fn();
    vi.spyOn(v2Api, "startMinigamePreview").mockResolvedValue({
      session: makePreviewSession({ title: "台灯证物核查 · 案卷试玩" }),
    });
    const baseProps = { open: true, initialMode: "picker" as const, onClose };
    const { rerender } = render(
      <WaitingMiniGameOverlay {...baseProps} storyStatus={{ ready: false }} />,
    );

    expect(await screen.findByText("正在准备")).toBeInTheDocument();
    expect(screen.getByText("正在为你准备第一幕。小游戏独立运行，不会影响故事进度。")).toBeInTheDocument();
    expect(screen.queryByText(/言情|温情|待生成|正在检索真实素材|24%/)).not.toBeInTheDocument();

    rerender(<WaitingMiniGameOverlay {...baseProps} storyStatus={{ ready: true }} />);
    expect(screen.getByText("✦ 第一幕已准备好")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "开始阅读 →" })).toBeInTheDocument();

    rerender(<WaitingMiniGameOverlay {...baseProps} storyStatus={{ ready: false, failed: true }} />);
    expect(screen.getByText("准备中断")).toBeInTheDocument();
    expect(screen.queryByText(/上游模型连接超时/)).not.toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: /随机来一局/ }));
    expect(await screen.findByRole("dialog", { name: "文件核对" })).toBeInTheDocument();
    expect(screen.queryByText(/案卷试玩|待生成|言情|温情/)).not.toBeInTheDocument();
    expect(screen.getByRole("button", { name: "换游戏" })).toBeInTheDocument();
  });

  it("进入游戏、完成结算并返回等待界面时，SSE 持续运行但半成品正文始终隐藏", async () => {
    let emitOpeningEvent!: (ev: { event: string; data: Record<string, unknown> }) => void;
    const quickSpy = vi.spyOn(v2Api, "quickOpenStream").mockImplementation(
      (_id, onEvent) =>
        new Promise(() => {
          emitOpeningEvent = (ev) => onEvent?.(ev);
          emitOpeningEvent({
            event: "progress",
            data: { stage: "searching", progress: 24, message: "正在准备故事素材…" },
          });
        }),
    );
    const storyStartSpy = vi.spyOn(v2Api, "startMinigame");
    const storyCompleteSpy = vi.spyOn(v2Api, "completeMinigame");
    const previewStartSpy = vi.spyOn(v2Api, "startMinigamePreview").mockResolvedValue({
      session: makePreviewSession(),
    });
    const previewSubmitSpy = vi.spyOn(v2Api, "submitMinigamePreview").mockResolvedValue({
      session: makePreviewSession({ status: "committed", result: "passed" }),
      score: 100,
    });

    renderStory();
    expect(await screen.findByText("正在准备故事素材…")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: /玩一局小游戏/ }));

    expect(await screen.findByText("解开线索密码锁")).toBeInTheDocument();
    expect(screen.getByText(/玩过 2 次 · 通关 1 次/)).toBeInTheDocument();
    fireEvent.click(screen.getAllByRole("button", { name: "开始玩 →" })[1]);
    await waitFor(() => expect(previewStartSpy).toHaveBeenCalledWith("clue_lock", undefined));
    const dialog = await screen.findByRole("dialog", { name: "解开线索密码锁" });

    // 游戏中后台 SSE 仍继续，但正文 delta/pages 不进入小游戏界面。
    act(() => emitOpeningEvent({
      event: "pages",
      data: { pages: ["第一幕后台已经写完的第一页正文。"], stage: "writing" },
    }));
    expect(within(dialog).getByText("正在为你准备第一幕。小游戏独立运行，不会影响故事进度。")).toBeInTheDocument();
    expect(within(dialog).queryByText("第一幕后台已经写完的第一页正文。")).not.toBeInTheDocument();
    expect(within(dialog).queryByText(/已完成 1 页/)).not.toBeInTheDocument();

    fireEvent.keyDown(window, { key: "4" });
    fireEvent.keyDown(window, { key: "7" });
    fireEvent.keyDown(window, { key: "2" });
    fireEvent.click(screen.getByRole("button", { name: "解锁确认" }));
    await waitFor(() => expect(previewSubmitSpy).toHaveBeenCalledWith("mg-preview-1", { code: "472" }));
    expect(await screen.findByText("挑战成功")).toBeInTheDocument();
    expect(screen.getByText(/成绩已记录，故事仍在准备中/)).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: "返回等待界面" }));
    expect(screen.queryByText("第一幕后台已经写完的第一页正文。")).not.toBeInTheDocument();
    expect(screen.queryByText(/已完成 1 页/)).not.toBeInTheDocument();
    expect(screen.getByText("正在编织第一幕…")).toBeInTheDocument();

    expect(quickSpy).toHaveBeenCalledTimes(1);
    expect(storyStartSpy).not.toHaveBeenCalled();
    expect(storyCompleteSpy).not.toHaveBeenCalled();
  });

  it("核心场景：玩小游戏期间后台完成故事生成时，不强行中断游戏，显示就绪提示，退出后直接进入第一幕", async () => {
    let finishOpening!: (val: { run: StoryRun; node: StoryNode; choices: StoryNode["choices"] }) => void;
    const quickSpy = vi.spyOn(v2Api, "quickOpenStream").mockImplementation(
      (_id, onEvent) =>
        new Promise((resolve) => {
          onEvent?.({
            event: "progress",
            data: { stage: "writing", progress: 72, message: "第一幕正文正在生成…" },
          });
          finishOpening = resolve;
        }),
    );
    const previewStartSpy = vi.spyOn(v2Api, "startMinigamePreview").mockResolvedValue({
      session: makePreviewSession(),
    });
    const previewSubmitSpy = vi.spyOn(v2Api, "submitMinigamePreview").mockResolvedValue({
      session: makePreviewSession({ status: "committed", result: "passed" }),
      score: 95,
    });

    const { container } = renderStory();
    expect(await screen.findByText("正在编织第一幕…")).toBeInTheDocument();

    // 通过「🎲 随机开玩」直接进入全屏小游戏
    fireEvent.click(screen.getByRole("button", { name: /随机开玩/ }));
    await waitFor(() => expect(previewStartSpy).toHaveBeenCalledTimes(1));
    expect(await screen.findByRole("dialog", { name: "解开线索密码锁" })).toBeInTheDocument();

    // 模拟后台恰好在用户玩游戏期间完成第一幕生成
    currentRun = makeRun("running", firstActGalNode);
    await act(async () => {
      finishOpening({
        run: currentRun,
        node: firstActGalNode,
        choices: firstActGalNode.choices,
      });
    });

    // 1. 游戏不被强行中断：全屏小游戏舞台仍在，且展示「第一幕已就绪」提示条
    expect(await screen.findByText("✦ 第一幕已准备好")).toBeInTheDocument();
    expect(screen.getByRole("dialog", { name: "解开线索密码锁" })).toBeInTheDocument();
    expect(container.querySelector(".gal")).toBeNull();

    // 2. 用户可以继续玩完并提交成绩
    fireEvent.keyDown(window, { key: "4" });
    fireEvent.keyDown(window, { key: "7" });
    fireEvent.keyDown(window, { key: "2" });
    fireEvent.click(screen.getByRole("button", { name: "解锁确认" }));
    await waitFor(() => expect(previewSubmitSpy).toHaveBeenCalledTimes(1));
    expect(await screen.findByText("挑战成功")).toBeInTheDocument();
    expect(screen.getByText(/你可以开始阅读第一幕/)).toBeInTheDocument();

    // 3. 用户点击退出小游戏 -> 直接自动进入已生成好的第一幕，不再重新生成
    fireEvent.click(screen.getAllByRole("button", { name: "开始阅读 →" })[0]);
    await waitFor(() => expect(container.querySelector(".gal")).not.toBeNull(), { timeout: 2500 });
    expect(screen.getByText("林晚")).toBeInTheDocument();
    expect(quickSpy).toHaveBeenCalledTimes(1);
  });

  it("小游戏会话过期与成绩提交失败时提示清晰，且不影响故事生成；故事出错时游戏内不遮挡错误提示", async () => {
    let rejectOpening!: (err: Error) => void;
    vi.spyOn(v2Api, "quickOpenStream").mockImplementation(
      (_id, onEvent) =>
        new Promise((_resolve, reject) => {
          onEvent?.({
            event: "progress",
            data: { stage: "digesting", progress: 42, message: "正在整理故事线索…" },
          });
          rejectOpening = reject;
        }),
    );
    vi.spyOn(v2Api, "startMinigamePreview").mockResolvedValue({
      session: makePreviewSession(),
    });
    vi.spyOn(v2Api, "submitMinigamePreview").mockRejectedValueOnce(new Error("MINIGAME_SESSION_EXPIRED"));

    renderStory();
    expect(await screen.findByText("正在整理故事线索…")).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: /随机开玩/ }));
    expect(await screen.findByRole("dialog", { name: "解开线索密码锁" })).toBeInTheDocument();

    // 小游戏提交遇到会话过期 -> 给出清晰提示与恢复按钮，游戏不崩溃
    fireEvent.keyDown(window, { key: "4" });
    fireEvent.keyDown(window, { key: "7" });
    fireEvent.keyDown(window, { key: "2" });
    fireEvent.click(screen.getByRole("button", { name: "解锁确认" }));
    expect(await screen.findByText(/本局会话已过期，成绩未能保存/)).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "重开一局" })).toBeInTheDocument();

    // 后台故事 SSE 出错 -> 游戏覆盖层不被意外卸载，且必须展示故事异常告警，不遮挡必要错误提示
    await act(async () => {
      rejectOpening(new Error("上游模型连接超时"));
    });
    const activeDialog = screen.getByRole("dialog", { name: "解开线索密码锁" });
    expect(await within(activeDialog).findByText("准备中断")).toBeInTheDocument();
    expect(within(activeDialog).queryByText("上游模型连接超时")).not.toBeInTheDocument();

    // 点击「返回处理 →」回到恢复页即可一键续接故事
    fireEvent.click(screen.getByRole("button", { name: "返回处理 →" }));
    expect(await screen.findByRole("heading", { name: "故事生成中断" })).toBeInTheDocument();
  });

  it("成绩提交遇到网络失败时支持重试提交，且目录请求失败时不影响后台故事生成", async () => {
    vi.spyOn(v2Api, "quickOpenStream").mockImplementation(
      (_id, onEvent) =>
        new Promise(() => {
          onEvent?.({
            event: "progress",
            data: { stage: "searching", progress: 20, message: "正在准备故事素材…" },
          });
        }),
    );
    vi.spyOn(v2Api, "listMinigameCatalog")
      .mockRejectedValueOnce(new Error("网络波动"))
      .mockResolvedValueOnce({ games: CATALOG });
    vi.spyOn(v2Api, "startMinigamePreview").mockResolvedValue({
      session: makePreviewSession(),
    });
    const submitSpy = vi.spyOn(v2Api, "submitMinigamePreview")
      .mockRejectedValueOnce(new Error("临时超时"))
      .mockResolvedValueOnce({
        session: makePreviewSession({ status: "committed", result: "passed" }),
        score: 88,
      });

    renderStory();
    expect(await screen.findByText("正在准备故事素材…")).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: /玩一局小游戏/ }));
    expect(await screen.findByText(/小游戏列表暂时无法加载/)).toBeInTheDocument();

    // 点击重新加载成功
    fireEvent.click(screen.getByRole("button", { name: "重新加载" }));
    expect(await screen.findByText("解开线索密码锁")).toBeInTheDocument();

    // 开始游玩并触发一次提交失败 -> 重试提交成功
    fireEvent.click(screen.getAllByRole("button", { name: "开始玩 →" })[1]);
    expect(await screen.findByRole("dialog", { name: "解开线索密码锁" })).toBeInTheDocument();
    fireEvent.keyDown(window, { key: "4" });
    fireEvent.keyDown(window, { key: "7" });
    fireEvent.keyDown(window, { key: "2" });
    await waitFor(() => expect(screen.getByRole("button", { name: "解锁确认" })).toBeEnabled());
    fireEvent.click(screen.getByRole("button", { name: "解锁确认" }));

    await waitFor(() => expect(submitSpy).toHaveBeenCalledTimes(1));
    expect(await screen.findByText(/成绩暂时没有保存成功/)).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "重试提交成绩" }));
    expect(await screen.findByText("挑战成功")).toBeInTheDocument();
    expect(screen.getByText(/得分 88/)).toBeInTheDocument();
  });

  it("用户中途退出小游戏仍隐藏半成品正文；开头确认页也支持独立等待小游戏", async () => {
    let emitOpeningEvent!: (ev: { event: string; data: Record<string, unknown> }) => void;
    const quickSpy = vi.spyOn(v2Api, "quickOpenStream").mockImplementation(
      (_id, onEvent) =>
        new Promise(() => {
          emitOpeningEvent = (ev) => onEvent?.(ev);
          emitOpeningEvent({
            event: "progress",
            data: { stage: "digesting", progress: 45, message: "正在整理故事线索…" },
          });
        }),
    );
    vi.spyOn(v2Api, "startMinigamePreview").mockResolvedValue({
      session: makePreviewSession(),
    });

    renderStory();
    expect(await screen.findByText("正在整理故事线索…")).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: /随机开玩/ }));
    expect(await screen.findByRole("dialog", { name: "解开线索密码锁" })).toBeInTheDocument();

    // 中途未提交直接返回等待界面
    act(() => {
      emitOpeningEvent({ event: "delta", data: { text: "实时写出的中途正文片段。" } });
    });
    fireEvent.click(screen.getByRole("button", { name: "← 返回" }));

    expect(screen.queryByRole("dialog", { name: "解开线索密码锁" })).not.toBeInTheDocument();
    expect(screen.queryByText("实时写出的中途正文片段。")).not.toBeInTheDocument();
    expect(screen.getByText("正在编织第一幕…")).toBeInTheDocument();
    expect(quickSpy).toHaveBeenCalledTimes(1);

    // 验证 V2OpeningPage（非 fast_open 确认开局链路）在确认生成期间同样支持玩小游戏且完成后不打断
    cleanup();
    const openingRun = {
      ...makeRun("selecting_opening"),
      blueprint: {
        opening_candidates: [
          {
            opening_id: "op-1",
            source_post_id: "p1",
            title: "雨夜十字路口",
            subtitle: "命运分岔",
            opening_text: "你站在雨幕之中。",
            hook_tension: 0.8,
            source_ref: {},
          },
        ],
        selected_opening_id: null,
      },
    } as unknown as StoryRun;
    vi.spyOn(v2Api, "getRun").mockResolvedValue({ run: openingRun, fast_open: false });
    let finishConfirm!: (val: { run: StoryRun; root: StoryNode; blueprint: null }) => void;
    vi.spyOn(v2Api, "confirmOpeningStream").mockImplementation(
      (_rid, _oid, onProgress) =>
        new Promise((resolve) => {
          onProgress?.({ stage: "rewrite_story", progress: 60, message: "正在编织第一幕…" });
          finishConfirm = resolve;
        }),
    );

    render(
      <MemoryRouter initialEntries={["/v2/opening/saved"]}>
        <Routes>
          <Route path="/v2/opening/:runId" element={<V2OpeningPage />} />
          <Route path="/v2/story/:runId" element={<div>已进入故事第一幕页面</div>} />
        </Routes>
      </MemoryRouter>,
    );

    const confirmBtn = await screen.findByRole("button", { name: /选定此开头作为定基文并进入故事/ });
    fireEvent.click(confirmBtn);
    expect(await screen.findByText("正在编织第一幕…")).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: /随机开玩/ }));
    expect(await screen.findByRole("dialog", { name: "解开线索密码锁" })).toBeInTheDocument();

    await act(async () => {
      finishConfirm({
        run: makeRun("running", firstActGalNode),
        root: firstActGalNode,
        blueprint: null,
      });
    });

    // 不中断正在玩的游戏，只显示已就绪提示；退出后直接跳转故事页
    expect(await screen.findByText("✦ 第一幕已准备好")).toBeInTheDocument();
    expect(screen.queryByText("已进入故事第一幕页面")).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "开始阅读 →" }));
    expect(await screen.findByText("已进入故事第一幕页面")).toBeInTheDocument();
  });

  it("回归测试：实时动画小游戏在序章与第一幕流式生成、加载完成期间不重置主循环，且加载后仍可继续游玩与再玩一局", async () => {
    let rafCounter = 0;
    vi.spyOn(window, "requestAnimationFrame").mockImplementation(() => ++rafCounter);
    const cancelRafSpy = vi.spyOn(window, "cancelAnimationFrame").mockImplementation(() => {});

    let emitOpeningEvent!: (ev: { event: string; data: Record<string, unknown> }) => void;
    let finishOpening!: (val: { run: StoryRun; node: StoryNode; choices: StoryNode["choices"] }) => void;
    vi.spyOn(v2Api, "quickOpenStream").mockImplementation(
      (_id, onEvent) =>
        new Promise((resolve) => {
          emitOpeningEvent = (ev) => onEvent?.(ev);
          emitOpeningEvent({
            event: "progress",
            data: { stage: "searching", progress: 22, message: "正在准备故事素材…" },
          });
          finishOpening = resolve;
        }),
    );

    const dinoSession1 = makePreviewSession({
      session_id: "mg-preview-dino-1",
      choice_id: "dino_runner",
      game_type: "dino_runner",
      title: "极速小恐龙快跑",
      challenge_payload: { seed: 101, duration_ms: 18000, target_distance: 420, max_hits: 1 },
    });
    const dinoSession2 = makePreviewSession({
      session_id: "mg-preview-dino-2",
      choice_id: "dino_runner",
      game_type: "dino_runner",
      title: "极速小恐龙快跑",
      challenge_payload: { seed: 202, duration_ms: 18000, target_distance: 420, max_hits: 1 },
    });
    const startSpy = vi.spyOn(v2Api, "startMinigamePreview")
      .mockResolvedValueOnce({ session: dinoSession1 })
      .mockResolvedValueOnce({ session: dinoSession2 });
    const submitSpy = vi.spyOn(v2Api, "submitMinigamePreview").mockResolvedValue({
      session: { ...dinoSession1, status: "committed", result: "failed" },
      score: 0,
    });

    const { container } = renderStory();
    expect(await screen.findByText("正在准备故事素材…")).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: /随机开玩/ }));
    expect(await screen.findByRole("dialog", { name: "极速小恐龙快跑" })).toBeInTheDocument();
    expect(cancelRafSpy).not.toHaveBeenCalled();

    // 高频流式推送 prologue / delta / pages 后第一幕加载完成
    act(() => {
      emitOpeningEvent({ event: "prologue", data: { pages: ["序章第一页，夜雨将至。"] } });
      emitOpeningEvent({ event: "delta", data: { text: "流式正文片段一。" } });
      emitOpeningEvent({ event: "pages", data: { pages: ["第一页正文。"], stage: "writing" } });
    });
    currentRun = makeRun("running", firstActGalNode);
    await act(async () => {
      finishOpening({
        run: currentRun,
        node: firstActGalNode,
        choices: firstActGalNode.choices,
      });
    });

    expect(await screen.findByText("✦ 第一幕已准备好")).toBeInTheDocument();
    expect(cancelRafSpy).not.toHaveBeenCalled();
    expect(screen.getByRole("button", { name: /跳跃越障/ })).toBeEnabled();

    // 第一幕加载好后仍可继续完成本局并点击「再玩一局」
    fireEvent.click(screen.getByRole("button", { name: "跳过挑战" }));
    await waitFor(() => expect(submitSpy).toHaveBeenCalledTimes(1));
    const replayBtn = await screen.findByRole("button", { name: "再玩一局" });
    fireEvent.click(replayBtn);
    await waitFor(() => expect(startSpy).toHaveBeenCalledTimes(2));
    expect(await screen.findByRole("button", { name: /跳跃越障/ })).toBeEnabled();

    // 退出后顺利进入已加载好的第一幕
    fireEvent.click(screen.getByRole("button", { name: "← 开始阅读" }));
    await waitFor(() => expect(container.querySelector(".gal")).not.toBeNull(), { timeout: 2500 });
  });

  it("回归测试：文件核对游戏在盖章过渡期间遇到第一幕加载完成不会取消定时器锁死按钮", async () => {
    const evidenceSession = makePreviewSession({
      session_id: "mg-preview-ev-1",
      choice_id: "evidence_desk",
      game_type: "evidence_desk",
      title: "文件核对",
      challenge_payload: {
        time_limit_ms: 50000,
        docs: [
          {
            doc_id: "doc-1",
            doc_type: "报销单",
            title: "第一份核对文件",
            stamp_code: "DOC-001",
            fields: [{ key: "amount", label: "金额", value: "500元" }],
            rules: ["金额一致即可通过"],
          },
          {
            doc_id: "doc-2",
            doc_type: "请假条",
            title: "第二份核对文件",
            stamp_code: "DOC-002",
            fields: [{ key: "days", label: "天数", value: "2天" }],
            rules: ["天数一致即可通过"],
          },
        ],
      },
    });
    vi.spyOn(v2Api, "startMinigamePreview").mockResolvedValue({ session: evidenceSession });
    const submitSpy = vi.spyOn(v2Api, "submitMinigamePreview").mockResolvedValue({
      session: { ...evidenceSession, status: "committed", result: "passed" },
      score: 100,
    });

    const baseProps = { open: true, initialMode: "random" as const, onClose: vi.fn() };
    const { rerender } = render(
      <WaitingMiniGameOverlay {...baseProps} storyStatus={{ ready: false }} />,
    );

    expect(await screen.findByText("第一份核对文件")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: /通过文件/ }));
    expect(screen.getByText("文件已通过")).toBeInTheDocument();

    // 在 540ms 盖章动画定时器尚未触发前，故事加载状态变为 ready
    rerender(<WaitingMiniGameOverlay {...baseProps} storyStatus={{ ready: true }} />);
    expect(await screen.findByText("✦ 第一幕已准备好")).toBeInTheDocument();

    // 盖章过渡结束后应自动切换至第二份文件且按钮恢复可点
    expect(await screen.findByText("第二份核对文件", {}, { timeout: 2000 })).toBeInTheDocument();
    const approveBtn = screen.getByRole("button", { name: /通过文件/ });
    await waitFor(() => expect(approveBtn).toBeEnabled());
    fireEvent.click(approveBtn);

    await waitFor(
      () =>
        expect(submitSpy).toHaveBeenCalledWith("mg-preview-ev-1", {
          decisions: [
            { verdict: "approve", flaw_key: null },
            { verdict: "approve", flaw_key: null },
          ],
        }),
      { timeout: 2000 },
    );
    expect(await screen.findByText("挑战成功")).toBeInTheDocument();
  });
});
