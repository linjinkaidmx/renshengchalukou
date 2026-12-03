import { StrictMode } from "react";
import { act, cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { v2Api } from "../../shared/api";
import type { StoryNode, StoryRun } from "../../shared/types";
import { V2StoryPage, resolveSceneBgUrls } from "./StoryPage";
import { V2EndingPage } from "./EndingPage";
import { V2OpeningPage } from "./OpeningPage";

vi.mock("../voice/VoicePlayer", () => ({ VoicePlayer: () => null }));
vi.mock("../voice/voiceProviderFactory", () => ({
  createVoiceProvider: () => ({ stop: () => {}, dispose: () => {} }),
}));
const root = {
  node_id: "root", run_id: "saved", parent_id: null, depth: 0, path_id: "root",
  narrative: "这是原来已保存的正文。", pages: ["这是原来已保存的正文。"],
  choices: [{ choice_id: "c1", label: "继续调查" }], source_ids: [],
} as unknown as StoryNode;
const child = { ...root, node_id: "next", parent_id: "root", depth: 1,
  narrative: "这是恢复后的下一幕。", pages: ["这是恢复后的下一幕。"] };
const run = (status: StoryRun["status"], node?: StoryNode): StoryRun => ({
  run_id: "saved", status, title: "测试存档", intent: { genre: "realistic" },
  ledger: null, budget: { target_nodes: 5 }, sources: [], ending_text: "",
  tree: { current_node_id: node?.node_id || "", root_id: node ? "root" : "",
    nodes: node ? { root, [node.node_id]: node } : {} },
  navigation_epoch: 0, pending_choice: null,
} as unknown as StoryRun);
const pending = { request_id: "saved-choice", node_id: "root", navigation_epoch: 0,
  fingerprint: ["root", "c1", "", ""] };
let current: StoryRun;
const openPage = (path = "/v2/story/saved") => render(
  <StrictMode><MemoryRouter initialEntries={[path]}><Routes>
    <Route path="/v2/story/:runId" element={<V2StoryPage />} />
    <Route path="/v2/opening/:runId" element={<V2OpeningPage />} />
    <Route path="/v2/ending/:runId" element={<V2EndingPage />} />
    <Route path="/v2" element={<div>故事存档列表</div>} />
  </Routes></MemoryRouter></StrictMode>,
);
const failed = () => screen.findByRole("heading", { name: "故事生成中断" });
const retry = () => screen.getByRole("button", { name: "继续生成故事" });

async function openChallengeChoices() {
  const normal = { ...root.choices[0], choice_id: "normal", label: "沿河离开" };
  current = run("running", {
    ...child,
    speech_segments: [{ segment_id: "last", page_index: 0, order: 1, speaker_type: "narrator", character_id: null, text: "你站在河边。" }],
    choices: [
      { ...normal, choice_id: "challenge", label: "上桥", minigame: { type: "timing_strike", title: "过桥", config: {}, failure_choice_id: "spare" } },
      { ...normal, choice_id: "spare", label: "等船" },
      normal,
    ],
  });
  openPage();
  const stage = await screen.findByLabelText("剧情舞台");
  fireEvent.click(stage);
  return {
    stage: within(stage),
    challenge: await within(stage).findByRole("button", { name: /上桥/ }),
    ordinary: within(stage).getByRole("button", { name: /沿河离开/ }),
  };
}

beforeEach(() => {
  localStorage.clear();
  window.scrollTo = vi.fn();
  vi.spyOn(v2Api, "getRun").mockImplementation(async () => ({ run: current }));
  vi.spyOn(v2Api, "getNode").mockRejectedValue(new Error("secondary"));
  vi.spyOn(v2Api, "getHistory").mockResolvedValue({ history: [], run_id: "saved", current_node_id: "" });
  vi.spyOn(v2Api, "getTree").mockRejectedValue(new Error("secondary"));
  vi.spyOn(v2Api, "getLedger").mockRejectedValue(new Error("secondary"));
  vi.spyOn(v2Api, "listGenres").mockResolvedValue({ genres: [] });
});
afterEach(() => { cleanup(); vi.restoreAllMocks(); });

describe("P0 archived story recovery", () => {
  it("挑战只启动一次，取消后迟到的旧结果不会打开关卡或解锁新请求", async () => {
    type StartResult = Awaited<ReturnType<typeof v2Api.startMinigame>>;
    let finishOld!: (result: StartResult) => void;
    let failNew!: (reason: Error) => void;
    const start = vi.spyOn(v2Api, "startMinigame")
      .mockImplementationOnce(() => new Promise(resolve => { finishOld = resolve; }))
      .mockImplementationOnce(() => new Promise((_, reject) => { failNew = reject; }));
    const { stage, challenge, ordinary } = await openChallengeChoices();
    fireEvent.click(challenge);
    fireEvent.click(challenge);
    expect(start).toHaveBeenCalledTimes(1);
    expect(stage.getByRole("status")).toHaveTextContent("正在进入挑战关卡");
    expect(ordinary).toBeDisabled();
    fireEvent.click(stage.getByRole("button", { name: "取消进入" }));
    expect(start.mock.calls[0][4]?.aborted).toBe(true);
    expect(ordinary).toBeEnabled();
    expect(localStorage.getItem("lks-v2-minigame:saved")).toBeNull();
    fireEvent.click(challenge);
    const savedRequest = localStorage.getItem("lks-v2-minigame:saved");
    await act(async () => finishOld({ session: {
      session_id: "old", run_id: "saved", node_id: child.node_id, choice_id: "challenge",
      game_type: "timing_strike", title: "过桥", status: "pending", challenge_payload: {},
      failure_choice_id: "spare", result: null, resolved_choice_id: null, next_node_id: null,
      expires_at: "", created_at: "", completed_at: null,
    } }));
    expect(challenge).toBeDisabled();
    expect(localStorage.getItem("lks-v2-minigame:saved")).toBe(savedRequest);
    await act(async () => failNew(new Error("暂时连不上关卡")));
    expect(stage.getByRole("alert")).toHaveTextContent("暂时连不上关卡");
    expect(challenge).toBeEnabled();
    expect(ordinary).toBeEnabled();
    expect(stage.getByRole("button", { name: /等船/ })).toBeDisabled();
  });

  it("进入挑战超时后，仍可在原地选择普通分支", async () => {
    const start = vi.spyOn(v2Api, "startMinigame").mockImplementation(() => new Promise(() => {}));
    const choose = vi.spyOn(v2Api, "chooseStream").mockResolvedValue({ node: root, status: "running", completed: false, ending: null });
    const { stage, challenge, ordinary } = await openChallengeChoices();
    vi.useFakeTimers();
    try {
      fireEvent.click(challenge);
      act(() => vi.advanceTimersByTime(15_000));
      expect(start.mock.calls[0][4]?.aborted).toBe(true);
      expect(stage.getByRole("alert")).toHaveTextContent("进入挑战超时");
      expect(ordinary).toBeEnabled();
      await act(async () => fireEvent.click(ordinary));
      expect(choose).toHaveBeenCalledTimes(1);
      expect(choose.mock.calls[0][2].choice_id).toBe("normal");
    } finally {
      vi.useRealTimers();
    }
  });

  it("reopens a failed quick opening, shows repeated failures, disables double retry and retains the run ID", async () => {
    current = run("opening");
    let failAgain!: (reason: Error) => void;
    const quick = vi.spyOn(v2Api, "quickOpenStream")
      .mockRejectedValueOnce(new Error("upstream failed"))
      .mockImplementationOnce(() => new Promise((_, reject) => { failAgain = reject; }))
      .mockImplementationOnce(async () => {
        current = run("running", root);
        return { run: current, node: root, choices: root.choices };
      });
    const create = vi.spyOn(v2Api, "createRunFromTables");
    openPage();
    await failed();
    fireEvent.click(retry());
    await waitFor(() => expect(quick).toHaveBeenCalledTimes(2));
    // The reader replaces the retry control with an in-progress state.
    expect(screen.queryByRole("button", { name: "继续生成故事" })).not.toBeInTheDocument();
    failAgain(new Error("still failed"));
    await failed();
    expect(quick).toHaveBeenCalledTimes(2);
    fireEvent.click(retry());
    expect(await screen.findByText(root.narrative)).toBeInTheDocument();
    expect(quick.mock.calls.map((c) => c[0])).toEqual(["saved", "saved", "saved"]);
    expect(create).not.toHaveBeenCalled();
  });

  it("resumes first scene using the saved confirmed opening", async () => {
    current = { ...run("selecting_opening"), opening_id: "chosen-opening" };
    const confirm = vi.spyOn(v2Api, "confirmOpeningStream")
      .mockRejectedValueOnce(new Error("first scene failed"))
      .mockImplementationOnce(async () => {
        current = run("running", root);
        return { run: current, root, blueprint: null };
      });
    const quick = vi.spyOn(v2Api, "quickOpenStream");
    openPage();
    await failed();
    fireEvent.click(retry());
    expect(await screen.findByText(root.narrative)).toBeInTheDocument();
    expect(confirm.mock.calls.map((c) => c.slice(0, 2))).toEqual([
      ["saved", "chosen-opening"], ["saved", "chosen-opening"],
    ]);
    expect(quick).not.toHaveBeenCalled();
  });

  it("resumes the original server-side branch request with empty local storage", async () => {
    current = { ...run("running", root), pending_choice: pending };
    const choose = vi.spyOn(v2Api, "chooseStream")
      .mockRejectedValueOnce(new Error("branch failed"))
      .mockImplementationOnce(async () => {
        current = run("running", child);
        return { node: child, status: "running", completed: false, ending: null };
      });
    openPage();
    await failed();
    fireEvent.click(retry());
    expect(await screen.findByText(child.narrative)).toBeInTheDocument();
    expect(choose.mock.calls.map((c) => c.slice(0, 3))).toEqual(
      Array(2).fill(["saved", "root", { request_id: "saved-choice", navigation_epoch: 0, choice_id: "c1", custom_choice: undefined }]),
    );
  });

  it("re-enters an in-progress opening after the original reader unmounts", async () => {
    current = run("opening");
    const quick = vi.spyOn(v2Api, "quickOpenStream")
      .mockImplementationOnce(() => new Promise(() => {}))
      .mockImplementationOnce(async () => {
        current = run("running", root);
        return { run: current, node: root, choices: root.choices };
      });
    const first = openPage();
    await waitFor(() => expect(quick).toHaveBeenCalledTimes(1));
    first.unmount();
    openPage();
    expect(await screen.findByText(root.narrative)).toBeInTheDocument();
    expect(quick.mock.calls.map((c) => c[0])).toEqual(["saved", "saved"]);
  });

  it("reuses generated narrative and completed ending without generation", async () => {
    current = run("running", root);
    const quick = vi.spyOn(v2Api, "quickOpenStream");
    const choose = vi.spyOn(v2Api, "chooseStream");
    const active = openPage();
    expect(await screen.findByText(root.narrative)).toBeInTheDocument();
    active.unmount();
    const ending = { ...child, is_ending: true, narrative: "这是已保存的结局。", pages: ["这是已保存的结局。"] };
    current = { ...run("completed", ending), ending_text: ending.narrative };
    openPage("/v2/ending/saved");
    expect(await screen.findByText(ending.narrative)).toBeInTheDocument();
    expect(quick).not.toHaveBeenCalled();
    expect(choose).not.toHaveBeenCalled();
  });

  it("shows recovery instead of an empty reader for a missing current pointer", async () => {
    current = run("running", root);
    current.tree!.current_node_id = "missing";
    const quick = vi.spyOn(v2Api, "quickOpenStream");
    openPage();
    await failed();
    expect(quick).not.toHaveBeenCalled();
    fireEvent.click(screen.getByRole("button", { name: "返回故事存档" }));
    expect(await screen.findByText("故事存档列表")).toBeInTheDocument();
  });

  it("keeps fallback visual backdrop when reopening a paused non-gal story without visual assets", async () => {
    current = run("running", { ...root, visual: null, speech_segments: [] });
    const { container } = openPage();
    expect(await screen.findByText(root.narrative)).toBeInTheDocument();
    const ambient = container.querySelector(".v2-ambient-backdrop");
    expect(ambient).toHaveAttribute("style", expect.stringContaining("/bg-fallback/realistic.webp"));
    expect(container.querySelector(".v2-visual-stage")?.innerHTML).toContain("/bg-fallback/realistic.webp");
  });

  it("restores the scene background and toolbar progress when reopening, reviewing, and returning to a saved gal story", async () => {
    // jsdom does not fetch the scene files. Exercise the same load event as a browser.
    vi.spyOn(HTMLImageElement.prototype, "src", "set").mockImplementation(function (this: HTMLImageElement, url: string) {
      this.setAttribute("src", url);
      queueMicrotask(() => this.dispatchEvent(new Event("load")));
    });
    const segRoot = {
      ...root,
      genre: "romance",
      speech_segments: [
        { segment_id: "s1", page_index: 0, order: 1, speaker_type: "narrator" as const, character_id: null, text: root.narrative },
      ],
      visual: { background: { url: "/assets/scenes/prev.png" }, portraits: [], status: "ready" as const },
    };
    const segChild = {
      ...child,
      genre: "romance",
      speech_segments: [
        { segment_id: "s2", page_index: 0, order: 1, speaker_type: "narrator" as const, character_id: null, text: child.narrative },
      ],
      visual: { background: { url: "/assets/scenes/cur.png" }, portraits: [], status: "ready" as const },
    };
    current = run("running", segChild);
    vi.spyOn(v2Api, "getHistory").mockResolvedValue({
      run_id: "saved",
      current_node_id: segChild.node_id,
      history: [
        {
          node_id: segRoot.node_id,
          depth: 0,
          stage_kind: "intro",
          chosen_from_label: "",
          is_custom_choice: false,
          is_ending: false,
          is_current: false,
          time_marker: "开局",
          summary: segRoot.narrative,
          narrative: segRoot.narrative,
          pages: segRoot.pages ?? [],
          genre: "romance",
          visual: segRoot.visual,
          visual_plan: null,
          speech_segments: segRoot.speech_segments,
          choices: segRoot.choices,
          next_chosen_label: "继续调查",
          next_choice_id: "c1",
        },
        {
          node_id: segChild.node_id,
          depth: 1,
          stage_kind: "development",
          chosen_from_label: "继续调查",
          is_custom_choice: false,
          is_ending: false,
          is_current: true,
          time_marker: "第2幕",
          summary: segChild.narrative,
          narrative: segChild.narrative,
          pages: segChild.pages ?? [],
          genre: "romance",
          visual: segChild.visual,
          visual_plan: null,
          speech_segments: segChild.speech_segments,
          choices: segChild.choices,
          next_chosen_label: "",
          next_choice_id: "",
        },
      ],
    });
    openPage();
    async function expectScene(background: string) {
      await waitFor(() => {
        const stage = screen.getByRole("region", { name: "剧情舞台" });
        const toolbar = screen.getByRole("toolbar", { name: "阅读控制" });
        expect(stage.querySelector(".gal-bg.is-current")).toHaveAttribute("style", expect.stringContaining(background));
        expect(within(toolbar).getByText("第 1/1 句")).toBeVisible();
        expect(within(stage).queryByText(/第\s*\d+\/\d+\s*句/)).not.toBeInTheDocument();
        expect(screen.queryByText(/回合\s*\d+\/\d+/)).not.toBeInTheDocument();
      });
    }
    await expectScene("/assets/scenes/cur.png");

    // 分支历程从右侧圆点轨收进齿轮设置抽屉：先开齿轮，再回看第一幕。
    fireEvent.click(screen.getByRole("button", { name: "设置与导航" }));
    const reviewBtns = screen.getAllByRole("button", { name: "📖 回看这一幕" });
    fireEvent.click(reviewBtns[0]);
    await expectScene("/assets/scenes/prev.png");

    fireEvent.click(screen.getByRole("button", { name: /回到当前进度/ }));
    await expectScene("/assets/scenes/cur.png");
  });

  it("keeps partial first-act text hidden and automatically enters after the first image loads", async () => {
    // jsdom 不会真的下载图片：让 new Image() 同步触发 onload，模拟「首图加载完成」。
    const OriginalImage = globalThis.Image;
    globalThis.Image = class {
      onload: (() => void) | null = null;
      onerror: (() => void) | null = null;
      set src(_v: string) { queueMicrotask(() => this.onload?.()); }
    } as unknown as typeof Image;

    try {
      current = run("opening");
      let finishOpening!: (val: { run: StoryRun; node: StoryNode; choices: StoryNode["choices"] }) => void;
      let emitOpeningEvent!: (event: { event: string; data: Record<string, unknown> }) => void;
      vi.spyOn(v2Api, "quickOpenStream").mockImplementation(
        (_id, onEvent) =>
          new Promise((resolve) => {
            emitOpeningEvent = (event) => onEvent?.(event);
            emitOpeningEvent({
              event: "progress",
              data: { stage: "materials_ready", progress: 66, message: "素材已就绪，正在准备写作…" },
            });
            finishOpening = resolve;
          }),
      );

      const { container } = openPage();
      expect(await screen.findByText("正在编织第一幕…")).toBeInTheDocument();
      const startButton = screen.getByRole("button", { name: "开始你的故事" });
      expect(startButton).toBeDisabled();
      expect(container.querySelector(".gal")).toBeNull();

      act(() => emitOpeningEvent({ event: "delta", data: { text: "第一幕实时文字片段。" } }));
      expect(screen.queryByText("第一幕实时文字片段。")).not.toBeInTheDocument();
      expect(screen.getByText("正在编织第一幕…")).toBeInTheDocument();

      act(() => emitOpeningEvent({
        event: "pages",
        data: { pages: ["第一幕已完成的第一页。"], stage: "writing" },
      }));
      expect(screen.queryByText("第一幕已完成的第一页。")).not.toBeInTheDocument();
      expect(screen.queryByText(/已完成 1 页/)).not.toBeInTheDocument();
      expect(screen.queryByText("第一幕实时文字片段。")).not.toBeInTheDocument();

      act(() => emitOpeningEvent({ event: "delta", data: { text: "第二页正在生成的文字片段。" } }));
      expect(screen.queryByText("第二页正在生成的文字片段。")).not.toBeInTheDocument();
      expect(screen.queryByRole("button", { name: "下一页" })).not.toBeInTheDocument();
      expect(screen.queryByText("第一幕已完成的第一页。")).not.toBeInTheDocument();

      const firstActGalNode: StoryNode = {
        ...root,
        speech_segments: [
          {
            segment_id: "seg-1",
            page_index: 0,
            order: 1,
            speaker_type: "character",
            character_id: "p_npc",
            speaker_name: "林晚",
            beat_type: "dialogue",
            text: "【抬头看了眼时间】时候不早了，我送你先回去吧。",
          },
        ],
        visual: { background: { url: "/assets/scenes/open.png" }, portraits: [], status: "ready" },
      };
      current = run("running", firstActGalNode);
      finishOpening({ run: current, node: firstActGalNode, choices: firstActGalNode.choices });

      // 生成与首图就绪后自动进入第一幕，无需用户再次点击开始。
      await waitFor(() => expect(container.querySelector(".gal")).not.toBeNull(), { timeout: 2500 });
      expect(container.querySelector(".v2-story.gal-stage-enter")).not.toBeNull();
      expect(screen.getByText("林晚")).toBeInTheDocument();
    } finally {
      globalThis.Image = OriginalImage;
    }
  });

  it("stays on the prepare gate (no narrative text) while first-act images are still pending", async () => {
    current = run("opening");
    let finishOpening!: (val: { run: StoryRun; node: StoryNode; choices: StoryNode["choices"] }) => void;
    vi.spyOn(v2Api, "quickOpenStream").mockImplementation(
      (_id) => new Promise((resolve) => { finishOpening = resolve; }),
    );
    const { container } = openPage();
    await waitFor(() => expect(finishOpening).toBeTypeOf("function"));

    // 正文落定但图仍 pending：不能放行，也不该把正文摊在屏幕上
    const pendingVisualNode: StoryNode = {
      ...root,
      speech_segments: [{
        segment_id: "seg-1", page_index: 0, order: 1, speaker_type: "character",
        character_id: "p_npc", speaker_name: "林晚", beat_type: "dialogue", text: "你好。",
      }],
      visual: { background: null, portraits: [], status: "pending" },
    };
    current = run("running", pendingVisualNode);
    finishOpening({ run: current, node: pendingVisualNode, choices: pendingVisualNode.choices });

    const safeStatus = container.querySelector(".v2-opening-gate-status")?.textContent || "";
    expect(safeStatus).toMatch(/正在为你准备第一幕|正在准备故事素材|正在整理故事线索|正在编织第一幕|正在完成最后检查/);
    expect(safeStatus).not.toContain("正文已就绪");
    expect(screen.getByRole("button", { name: "开始你的故事" })).toBeDisabled();
    // 不展示正文文字、不进 Gal
    expect(screen.queryByText(root.narrative)).not.toBeInTheDocument();
    expect(container.querySelector(".gal")).toBeNull();
  });

  it("shows the prologue immediately once received, even before the first act is ready", async () => {
    const OriginalImage = globalThis.Image;
    globalThis.Image = class {
      onload: (() => void) | null = null;
      onerror: (() => void) | null = null;
      set src(_v: string) { queueMicrotask(() => this.onload?.()); }
    } as unknown as typeof Image;

    try {
      current = run("opening");
      let finishOpening!: (val: { run: StoryRun; node: StoryNode; choices: StoryNode["choices"] }) => void;
      vi.spyOn(v2Api, "quickOpenStream").mockImplementation(
        (_id, onEvent) =>
          new Promise((resolve) => {
            onEvent?.({ event: "prologue", data: { pages: ["第一页的序章文字。", "第二页停在翻转的瞬间。"] } });
            finishOpening = resolve;
          }),
      );

      const { container } = openPage();
      await waitFor(() => expect(finishOpening).toBeTypeOf("function"));
      // 收到 prologue SSE 后立即展示序章，并用阅读时间掩盖第一幕生成。
      await waitFor(() =>
        expect(container.querySelector(".v2-prologue-text")?.textContent).toContain("第一页的序章文字。"),
        { timeout: 3000 },
      );
      expect(container.querySelector(".v2-opening-gate.is-prologue")).not.toBeNull();
      await waitFor(() => expect(container.querySelector(".v2-prologue-next")).not.toBeNull(), { timeout: 3000 });
      fireEvent.click(container.querySelector(".v2-opening-gate.is-prologue")!);
      await waitFor(() =>
        expect(container.querySelector(".v2-prologue-text")?.textContent).toContain("第二页停在翻转的瞬间。"),
        { timeout: 3000 },
      );
      // 在第一幕尚未就绪时读完序章：平滑回到等待门继续等待，不进正文。
      await waitFor(() => expect(container.querySelector(".v2-prologue-next")).not.toBeNull(), { timeout: 3000 });
      fireEvent.click(container.querySelector(".v2-opening-gate.is-prologue")!);
      await waitFor(() => expect(screen.getByText("正在为你准备第一幕…")).toBeInTheDocument());
      expect(container.querySelector(".gal")).toBeNull();

      const firstActGalNode: StoryNode = {
        ...root,
        stage_kind: "intro",
        speech_segments: [{
          segment_id: "seg-1", page_index: 0, order: 1, speaker_type: "character",
          character_id: "p_npc", speaker_name: "林晚", beat_type: "dialogue", text: "你好。",
        }],
        visual: { background: { url: "/assets/scenes/open.png" }, portraits: [], status: "ready" },
      };
      current = run("running", firstActGalNode);
      await act(async () => {
        finishOpening({ run: current, node: firstActGalNode, choices: firstActGalNode.choices });
      });

      await waitFor(() => expect(container.querySelector(".gal")).not.toBeNull(), { timeout: 2500 });
      expect(screen.getByText("林晚")).toBeInTheDocument();
    } finally {
      globalThis.Image = OriginalImage;
    }
  });

  it("resolveSceneBgUrls keeps slot index alignment when middle scenes are pending or failed", () => {
    expect(
      resolveSceneBgUrls(
        {
          background: { url: "/assets/scene-0.png" },
          extra_backgrounds: [
            { url: "placeholder://scene-1" },
            { url: "/assets/scene-2.png" },
          ],
          portraits: [],
          status: "partial",
        },
        "realistic",
      ),
    ).toEqual(["/assets/scene-0.png", "/assets/scene-0.png", "/assets/scene-2.png"]);

    expect(
      resolveSceneBgUrls(
        {
          background: { url: "placeholder://scene-0" },
          extra_backgrounds: [{ url: "placeholder://scene-1" }],
          portraits: [],
          status: "failed",
        },
        "suspense",
      ),
    ).toEqual(["/bg-fallback/suspense.webp"]);
  });

  it("prologue mute toggle switches sound only and never advances the page", async () => {
    const OriginalImage = globalThis.Image;
    globalThis.Image = class {
      onload: (() => void) | null = null;
      onerror: (() => void) | null = null;
      set src(_v: string) { queueMicrotask(() => this.onload?.()); }
    } as unknown as typeof Image;

    try {
      current = run("opening");
      let finishOpening!: (val: { run: StoryRun; node: StoryNode; choices: StoryNode["choices"] }) => void;
      vi.spyOn(v2Api, "quickOpenStream").mockImplementation(
        (_id, onEvent) => new Promise((resolve) => {
          onEvent?.({ event: "prologue", data: { pages: ["第一页的序章文字。", "第二页停在翻转的瞬间。"] } });
          finishOpening = resolve;
        }),
      );

      const { container } = openPage();
      await waitFor(() => expect(finishOpening).toBeTypeOf("function"));
      await waitFor(() => expect(container.querySelector(".v2-prologue-next")).not.toBeNull(), { timeout: 3000 });

      // 点音效开关：只切音效，绝不触发翻页——仍停在第 1 页。
      fireEvent.click(container.querySelector(".v2-prologue-mute")!);
      expect(container.querySelector(".v2-prologue-page")?.textContent).toContain("1 / 2");
      expect(container.querySelector(".v2-prologue-text")?.textContent).toContain("第一页的序章文字。");
    } finally {
      globalThis.Image = OriginalImage;
    }
  });

  it("uses the right prologue theme immediately based on run intent genre", async () => {
    const OriginalImage = globalThis.Image;
    globalThis.Image = class {
      onload: (() => void) | null = null;
      onerror: (() => void) | null = null;
      set src(_v: string) { queueMicrotask(() => this.onload?.()); }
    } as unknown as typeof Image;

    let finishOpening!: (val: { run: StoryRun; node: StoryNode; choices: StoryNode["choices"] }) => void;
    vi.spyOn(v2Api, "quickOpenStream").mockImplementation(
      (_id, onEvent) => new Promise((resolve) => {
        onEvent?.({ event: "prologue", data: { pages: ["雾色漫过窗台。"] } });
        finishOpening = resolve;
      }),
    );

    try {
      current = run("opening");
      const regularView = openPage();
      await waitFor(() => expect(finishOpening).toBeTypeOf("function"));
      await waitFor(() => expect(regularView.container.querySelector(".v2-opening-gate.is-prologue")).not.toBeNull());
      expect(regularView.container.querySelector(".v2-opening-gate.is-prologue")).not.toHaveClass("is-prologue-dark");
      expect(regularView.container.querySelector(".v2-prologue-head")).not.toBeNull();
      expect(regularView.container.querySelector(".v2-prologue-motes")).not.toBeNull();
      cleanup();

      for (const genre of ["horror", "suspense"] as const) {
        current = { ...run("opening"), intent: { genre } } as unknown as StoryRun;
        const darkView = openPage();
        await waitFor(() => expect(finishOpening).toBeTypeOf("function"));
        await waitFor(() => expect(darkView.container.querySelector(".v2-opening-gate.is-prologue.is-prologue-dark")).not.toBeNull());
        expect(darkView.container.querySelector(".v2-prologue-head")).toBeNull();
        expect(darkView.container.querySelector(".v2-prologue-motes")).toBeNull();
        expect(darkView.container.querySelector(".v2-prologue-marker")?.textContent).toBe("序 章");
        cleanup();
      }
    } finally {
      globalThis.Image = OriginalImage;
    }
  });


  it("uses accurate retry labels on opening and ending recovery pages", async () => {
    vi.spyOn(v2Api, "getRun").mockRejectedValue(new Error("offline"));

    openPage("/v2/opening/saved");
    expect(await screen.findByRole("heading", { name: "开局准备中断" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "重新读取开局候选" })).toBeInTheDocument();

    cleanup();
    openPage("/v2/ending/saved");
    expect(await screen.findByRole("heading", { name: "暂时无法读取结局" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "重新读取结局" })).toBeInTheDocument();
  });

  it("clicking prologue during typing reveals full page immediately, and skip button jumps to Gal Act 1 with inline source strip", async () => {
    const OriginalImage = globalThis.Image;
    globalThis.Image = class {
      onload: (() => void) | null = null;
      onerror: (() => void) | null = null;
      set src(_v: string) { queueMicrotask(() => this.onload?.()); }
    } as unknown as typeof Image;

    try {
      current = run("opening");
      let finishOpening!: (val: { run: StoryRun; node: StoryNode; choices: StoryNode["choices"] }) => void;
      vi.spyOn(v2Api, "quickOpenStream").mockImplementation(
        (_id, onEvent) =>
          new Promise((resolve) => {
            onEvent?.({
              event: "prologue",
              data: { pages: ["第一页是很长的开场画面描写，点击后应当立刻出完。", "第二页继续展开剧情。"] },
            });
            finishOpening = resolve;
          }),
      );

      const { container } = openPage();
      await waitFor(() => expect(finishOpening).toBeTypeOf("function"));
      await waitFor(() => expect(container.querySelector(".v2-opening-gate.is-prologue")).not.toBeNull());

      // 流式中第一次点击立刻显示整页（不翻到第 2 页）
      fireEvent.click(container.querySelector(".v2-opening-gate.is-prologue")!);
      expect(container.querySelector(".v2-prologue-page")?.textContent).toContain("1 / 2");
      expect(container.querySelector(".v2-prologue-text")?.textContent).toContain(
        "第一页是很长的开场画面描写，点击后应当立刻出完。",
      );
      expect(container.querySelector(".v2-prologue-next")).not.toBeNull();

      // 让第一幕与视觉资源就绪
      const firstActGalNode: StoryNode = {
        ...root,
        stage_kind: "intro",
        speech_segments: [{
          segment_id: "seg-1",
          page_index: 0,
          order: 1,
          speaker_type: "character",
          character_id: "p_npc",
          speaker_name: "林晚",
          beat_type: "dialogue",
          text: "你好。",
        }],
        visual: { background: { url: "/assets/scenes/open.png" }, portraits: [], status: "ready" },
        source_refs: [
          {
            source_id: "z-1",
            title: "合租深夜写代码经历",
            url: "https://www.zhihu.com/question/10/answer/20",
            origin_kind: "zhihu_post",
            material_type: "zhihu_experience",
            borrowed_detail: "便利店楼下分吃关东煮的坦白",
          },
        ],
      };
      current = run("running", firstActGalNode);
      await act(async () => {
        finishOpening({ run: current, node: firstActGalNode, choices: firstActGalNode.choices });
      });

      // 开局就绪后出现「跳过序章 →」，点它直接进入 Gal 第一幕
      const skipBtn = await waitFor(() => {
        const btn = container.querySelector(".v2-prologue-skip");
        expect(btn).not.toBeNull();
        return btn!;
      });
      fireEvent.click(skipBtn);
      await waitFor(() => expect(container.querySelector(".gal")).not.toBeNull(), { timeout: 2500 });

      // 推进对白直到出现抉择层：即使命中知乎真实亲历，也不在选分支界面显示来源提示条（统一在终局展示）
      fireEvent.click(container.querySelector(".gal-dialog")!);
      await waitFor(() => expect(container.querySelector(".gal-choices-overlay")).not.toBeNull(), { timeout: 2500 });
      expect(container.querySelector(".gal-source-strip")).toBeNull();
      expect(container.textContent).not.toContain("知乎真实亲历");
    } finally {
      globalThis.Image = OriginalImage;
    }
  });
});
