import { act, cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { v2Api } from "../../shared/api";
import * as posterRenderer from "../community/sharePosterRenderer";
import type { BranchHistoryItem, ShareCardData, StoryRun } from "../../shared/types";
import { V2EndingPage } from "./EndingPage";

beforeEach(() => {
  window.sessionStorage.clear();
  vi.spyOn(posterRenderer, "renderSharePoster").mockResolvedValue(true);
});

async function finishPosterReveal() {
  await act(async () => {
    vi.advanceTimersByTime(560);
  });
  await act(async () => {
    vi.advanceTimersByTime(1450);
  });
}

afterEach(() => {
  vi.useRealTimers();
  cleanup();
  window.sessionStorage.clear();
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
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
  title: "监控室门后",
  story_type: "悬疑·烧脑",
  intent: { genre: "suspense", tone: "烧脑", theme: "旧案真相" },
  ending_text: "两人一起推开监控室的门。",
  sources: [
    {
      source_id: "src-1",
      title: "雨夜无人证 - 知乎",
      author_name: "Sr斯蕊",
      url: "https://www.zhihu.com/question/1",
      origin_kind: "zhihu_post",
    },
  ],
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

const multiPageRun = {
  ...completedRun,
  ending_text: "去年九月，你跟许知意领了证。\n\n新家门口的地垫是浅灰的。",
  tree: {
    run_id: "run-end-1",
    root_id: "node-1",
    current_node_id: "node-2",
    nodes: {
      "node-2": {
        node_id: "node-2",
        is_ending: true,
        narrative: "去年九月，你跟许知意领了证。\n\n新家门口的地垫是浅灰的。",
        pages: ["去年九月，你跟许知意领了证。", "新家门口的地垫是浅灰的。"],
      },
    },
  },
} as unknown as StoryRun;

const mockShareCard: ShareCardData = {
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
};

describe("V2EndingPage", () => {
  it.each(["已返回 ID", "未返回 ID", "接口失败"] as const)(
    "结局页和分享弹窗都能保存当前海报（%s）",
    async (result) => {
      vi.spyOn(v2Api, "getRun").mockResolvedValue({ run: completedRun });
      vi.spyOn(v2Api, "getHistory").mockResolvedValue({
        run_id: completedRun.run_id,
        current_node_id: "node-2",
        history: historyItems,
      });
      const shareRequests: Array<{
        resolve: (value: { share_card: ShareCardData }) => void;
        reject: (error: Error) => void;
      }> = [];
      const getShareCard = vi.spyOn(v2Api, "getShareCard").mockImplementation(
        () => new Promise((resolve, reject) => { shareRequests.push({ resolve, reject }); }),
      );

      const finishLinkedFrames: Array<() => void> = [];
      const paintedUrls = new WeakMap<HTMLCanvasElement, string | null>();
      vi.mocked(posterRenderer.renderSharePoster).mockImplementation(async (canvas, input, signal) => {
        if (input.shareUrl) {
          await new Promise<void>((resolve) => { finishLinkedFrames.push(resolve); });
        }
        if (signal?.aborted) return false;
        paintedUrls.set(canvas, input.shareUrl);
        return true;
      });
      const exportedUrls: Array<string | null | undefined> = [];
      vi.spyOn(posterRenderer, "canvasToPngBlob").mockImplementation(async (canvas) => {
        exportedUrls.push(paintedUrls.get(canvas));
        return new Blob(["poster"], { type: "image/png" });
      });
      const download = vi.spyOn(HTMLAnchorElement.prototype, "click").mockImplementation(() => {});
      vi.stubGlobal("URL", class extends URL {
        static createObjectURL = () => "blob:poster";
        static revokeObjectURL = () => {};
      });

      render(
        <MemoryRouter initialEntries={["/v2/ending/run-end-1?review=node-2"]}>
          <Routes>
            <Route path="/v2/ending/:runId" element={<V2EndingPage />} />
          </Routes>
        </MemoryRouter>,
      );
      const quickSave = await screen.findByRole("button", { name: "↓ 保存高清海报" });
      await waitFor(() => expect(quickSave).toBeEnabled());
      fireEvent.click(quickSave);
      fireEvent.click(screen.getByRole("button", { name: "编辑并分享" }));
      const modalSave = await screen.findByRole("button", { name: "保存高清海报" });
      await waitFor(() => expect(modalSave).toBeEnabled());
      expect(screen.getByLabelText("通关分享海报预览图")).toBeVisible();
      fireEvent.click(modalSave);
      expect(shareRequests).toHaveLength(2);
      expect(getShareCard).toHaveBeenLastCalledWith(completedRun.run_id, false, "node-2");
      await waitFor(() => expect(download).toHaveBeenCalledTimes(2));
      expect(exportedUrls).toEqual([null, null]);

      const postId = result === "已返回 ID" ? "current-ending" : undefined;
      await act(async () => {
        for (const request of shareRequests) {
          if (result === "接口失败") {
            request.reject(new Error("HTTP 503"));
          } else {
            request.resolve({ share_card: {
              ...mockShareCard,
              share_post_id: postId,
              community_post: {
                post_id: "earlier-ending",
                user_note: "",
                poster_style: "xuan",
                likes_count: 0,
                replays_count: 0,
              },
            } });
          }
        }
      });

      if (postId) {
        expect(finishLinkedFrames).toHaveLength(2);
        expect(quickSave).toBeDisabled();
        expect(modalSave).toBeDisabled();
        await act(async () => { finishLinkedFrames.forEach((finish) => finish()); });
      }
      expect(quickSave).toBeEnabled();
      expect(modalSave).toBeEnabled();
      fireEvent.click(quickSave);
      fireEvent.click(modalSave);
      await waitFor(() => expect(download).toHaveBeenCalledTimes(4));
      const expectedUrl = postId ? `${window.location.origin}/v2/share/${postId}` : null;
      expect(exportedUrls).toEqual([null, null, expectedUrl, expectedUrl]);
    },
    15000,
  );

  it("慢封面绘制完并完成淡入后，才显示结局操作和回看轨", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    let finishDrawing: (painted: boolean) => void = () => {};
    const renderPoster = vi.mocked(posterRenderer.renderSharePoster).mockImplementationOnce(
      () => new Promise((resolve) => { finishDrawing = resolve; }),
    );
    vi.spyOn(v2Api, "getRun").mockResolvedValue({ run: multiPageRun });
    vi.spyOn(v2Api, "getHistory").mockResolvedValue({
      run_id: "run-end-1",
      current_node_id: "node-2",
      history: historyItems,
    });
    vi.spyOn(v2Api, "getShareCard").mockResolvedValue({ share_card: mockShareCard });

    const { container } = render(
      <MemoryRouter initialEntries={["/v2/ending/run-end-1"]}>
        <Routes>
          <Route path="/v2/ending/:runId" element={<V2EndingPage />} />
        </Routes>
      </MemoryRouter>,
    );

    // 阶段 1：黑屏流式「后来」
    const curtain = await screen.findByLabelText("后来");
    expect(container.querySelector("main")?.getAttribute("data-ending-phase")).toBe("epilogue");
    expect(screen.getByText("后 来")).toBeTruthy();
    expect(screen.queryByRole("button", { name: "编辑并分享" })).toBeNull();
    expect(screen.queryByLabelText("分支回看与回退导航")).toBeNull();

    // 推进流式输出（第 1 页）
    await act(async () => {
      vi.advanceTimersByTime(240);
    });
    // 点击补全第 1 页全文
    fireEvent.click(curtain);
    expect(screen.getByText("去年九月，你跟许知意领了证。")).toBeTruthy();
    expect(screen.getByText("▼ 点击继续")).toBeTruthy();

    // 点击进入第 2 页，再点击补全第 2 页
    fireEvent.click(curtain);
    fireEvent.click(curtain);
    expect(screen.getByText("新家门口的地垫是浅灰的。")).toBeTruthy();
    expect(screen.getByText("✦ 点击展开终局海报")).toBeTruthy();

    await act(async () => {
      vi.advanceTimersByTime(2500);
    });
    expect(container.querySelector("main")?.getAttribute("data-ending-phase")).toBe("epilogue");

    // 在慢封面绘制完成之前保持海报阶段。
    fireEvent.click(curtain);
    expect(container.querySelector("main")?.getAttribute("data-ending-phase")).toBe("epilogue-out");
    await act(async () => {
      vi.advanceTimersByTime(560);
    });

    expect(container.querySelector("main")?.getAttribute("data-ending-phase")).toBe("poster");
    expect(screen.getByLabelText("《监控室门后》终局海报")).toBeTruthy();
    expect(screen.queryByRole("button", { name: "编辑并分享" })).toBeNull();
    expect(screen.queryByRole("button", { name: "返回首页" })).toBeNull();

    await act(async () => {
      vi.advanceTimersByTime(2000);
    });
    expect(container.querySelector("main")?.getAttribute("data-ending-phase")).toBe("poster");
    expect(screen.queryByRole("button", { name: "返回首页" })).toBeNull();

    await act(async () => {
      finishDrawing(true);
    });
    const frame = container.querySelector(".v2-ending-poster-frame")!;
    expect(frame.classList.contains("is-ready")).toBe(true);
    expect(screen.queryByRole("button", { name: "返回首页" })).toBeNull();

    const animationEnd = new Event("animationend", { bubbles: true });
    Object.defineProperty(animationEnd, "animationName", { value: "v2-ending-poster-emerge" });
    fireEvent(frame, animationEnd);

    expect(container.querySelector("main")?.getAttribute("data-ending-phase")).toBe("revealed");
    expect(renderPoster).toHaveBeenCalledTimes(1);
    expect(screen.getByRole("button", { name: "编辑并分享" })).toBeTruthy();
    expect(screen.getByRole("button", { name: "返回首页" })).toBeTruthy();
    expect(screen.getByLabelText("分支回看与回退导航")).toBeTruthy();
  });

  it("展开后将分支圆点历程轨放在主体右侧而非顶栏内，支持切版式、看素材、分享弹窗与返回首页", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    vi.spyOn(v2Api, "getRun").mockResolvedValue({ run: completedRun });
    vi.spyOn(v2Api, "getHistory").mockResolvedValue({
      run_id: "run-end-1",
      current_node_id: "node-2",
      history: historyItems,
    });
    vi.spyOn(v2Api, "getShareCard").mockResolvedValue({ share_card: mockShareCard });

    const { container } = render(
      <MemoryRouter initialEntries={["/v2/ending/run-end-1"]}>
        <Routes>
          <Route path="/v2/ending/:runId" element={<V2EndingPage />} />
          <Route path="/v2" element={<div>已回到首页</div>} />
        </Routes>
      </MemoryRouter>,
    );

    const skipBtn = await screen.findByRole("button", { name: "跳过直达终局 →" });
    fireEvent.click(skipBtn);
    await finishPosterReveal();

    const railAside = await screen.findByLabelText("分支回看与回退导航");
    expect(railAside.closest(".v2-topbar")).toBeNull();
    expect(railAside.closest(".v2-story-shell")).toBeTruthy();
    expect(container.querySelector(".v2-story-shell > .v2-story-main")).toBeTruthy();

    const homeBtn = screen.getByRole("button", { name: "返回首页" });
    expect(homeBtn.closest(".v2-ending-actions")).toBeTruthy();

    // 切换终局海报版式
    const xuanStyleBtn = screen.getByRole("button", { name: "宣纸书卷" });
    fireEvent.click(xuanStyleBtn);
    expect(xuanStyleBtn.getAttribute("aria-pressed")).toBe("true");

    // 切换卷宗查看素材出处
    fireEvent.click(screen.getByRole("tab", { name: /素材出处与续写/ }));
    expect(screen.getByRole("link", { name: "雨夜无人证 - 知乎" })).toBeTruthy();

    // 打开与关闭分享海报编辑弹窗
    const shareBtn = screen.getByRole("button", { name: "编辑并分享" });
    fireEvent.click(shareBtn);
    expect(await screen.findByRole("dialog", { name: "生成你的通关分享海报" })).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "关闭分享海报弹窗" }));

    // 重播黑屏「后来」
    fireEvent.click(screen.getByRole("button", { name: "重看「后来」" }));
    expect(container.querySelector("main")?.getAttribute("data-ending-phase")).toBe("epilogue");

    // 再次跳过并验证返回首页
    fireEvent.click(screen.getByRole("button", { name: "跳过直达终局 →" }));
    await finishPosterReveal();
    fireEvent.click(screen.getByRole("button", { name: "返回首页" }));
    expect(screen.getByText("已回到首页")).toBeTruthy();
  });

  it("提供重走一遍来时路入口并跳转到 /v2/replay/:runId", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    vi.spyOn(v2Api, "getRun").mockResolvedValue({ run: completedRun });
    vi.spyOn(v2Api, "getHistory").mockResolvedValue({
      run_id: "run-end-1",
      current_node_id: "node-2",
      history: historyItems,
    });
    vi.spyOn(v2Api, "getShareCard").mockResolvedValue({ share_card: mockShareCard });

    render(
      <MemoryRouter initialEntries={["/v2/ending/run-end-1"]}>
        <Routes>
          <Route path="/v2/ending/:runId" element={<V2EndingPage />} />
          <Route path="/v2/replay/:runId" element={<div>replay-route-ok</div>} />
        </Routes>
      </MemoryRouter>,
    );

    const skipBtn = await screen.findByRole("button", { name: "跳过直达终局 →" });
    fireEvent.click(skipBtn);
    await finishPosterReveal();

    const replayBtn = await screen.findByRole("button", { name: "重走一遍来时路" });
    fireEvent.click(replayBtn);
    expect(await screen.findByText("replay-route-ok")).toBeTruthy();
  });

  it("携带 review 参数进入历史回看时跳过黑屏序幕，回到结局后直接落到已展开态", async () => {
    vi.spyOn(v2Api, "getRun").mockResolvedValue({ run: completedRun });
    vi.spyOn(v2Api, "getHistory").mockResolvedValue({
      run_id: "run-end-1",
      current_node_id: "node-2",
      history: historyItems,
    });
    vi.spyOn(v2Api, "getShareCard").mockResolvedValue({ share_card: mockShareCard });

    const { container } = render(
      <MemoryRouter initialEntries={["/v2/ending/run-end-1?review=node-1"]}>
        <Routes>
          <Route path="/v2/ending/:runId" element={<V2EndingPage />} />
        </Routes>
      </MemoryRouter>,
    );

    await waitFor(() => {
      expect(screen.getByText(/正在回看第 1 幕/)).toBeTruthy();
    });
    expect(screen.queryByLabelText("后来")).toBeNull();

    fireEvent.click(screen.getByRole("button", { name: "回到结局 →" }));
    expect(container.querySelector("main")?.getAttribute("data-ending-phase")).toBe("revealed");
    expect(screen.getByRole("button", { name: "编辑并分享" })).toBeTruthy();
  });

  it("携带 skipEpilogue 导航状态返回结局页时直接落到终局结算态，跳过黑屏「后来」", async () => {
    vi.spyOn(v2Api, "getRun").mockResolvedValue({ run: completedRun });
    vi.spyOn(v2Api, "getHistory").mockResolvedValue({
      run_id: "run-end-1",
      current_node_id: "node-2",
      history: historyItems,
    });
    vi.spyOn(v2Api, "getShareCard").mockResolvedValue({ share_card: mockShareCard });

    const { container } = render(
      <MemoryRouter initialEntries={[{ pathname: "/v2/ending/run-end-1", state: { skipEpilogue: true } }]}>
        <Routes>
          <Route path="/v2/ending/:runId" element={<V2EndingPage />} />
        </Routes>
      </MemoryRouter>,
    );

    expect(await screen.findByRole("button", { name: "编辑并分享" })).toBeTruthy();
    expect(container.querySelector("main")?.getAttribute("data-ending-phase")).toBe("revealed");
    expect(screen.queryByLabelText("后来")).toBeNull();
  });

  it("已展开过终局后再次回到终局页直接落回当前终局页，手动点重看仍可重播，回退重选会重置标记", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    vi.spyOn(v2Api, "getRun").mockResolvedValue({ run: completedRun });
    vi.spyOn(v2Api, "getHistory").mockResolvedValue({
      run_id: "run-end-1",
      current_node_id: "node-2",
      history: historyItems,
    });
    vi.spyOn(v2Api, "getShareCard").mockResolvedValue({ share_card: mockShareCard });
    vi.spyOn(v2Api, "rewind").mockResolvedValue({
      node: { node_id: "node-1" } as never,
      status: "running",
      rewound_from_node_id: "node-2",
      history: historyItems.slice(0, 1),
    });

    const first = render(
      <MemoryRouter initialEntries={["/v2/ending/run-end-1"]}>
        <Routes>
          <Route path="/v2/ending/:runId" element={<V2EndingPage />} />
        </Routes>
      </MemoryRouter>,
    );

    const skipBtn = await screen.findByRole("button", { name: "跳过直达终局 →" });
    fireEvent.click(skipBtn);
    await finishPosterReveal();
    expect(first.container.querySelector("main")?.getAttribute("data-ending-phase")).toBe("revealed");
    first.unmount();

    // 模拟从浏览器返回或其它页面再次进入同一局终局页（无 state）
    const second = render(
      <MemoryRouter initialEntries={["/v2/ending/run-end-1"]}>
        <Routes>
          <Route path="/v2/ending/:runId" element={<V2EndingPage />} />
          <Route path="/v2/story/:runId" element={<div>rewound-story</div>} />
        </Routes>
      </MemoryRouter>,
    );

    expect(await screen.findByRole("button", { name: "编辑并分享" })).toBeTruthy();
    expect(second.container.querySelector("main")?.getAttribute("data-ending-phase")).toBe("revealed");
    expect(second.container.querySelector("[aria-label='后来']")).toBeNull();

    // 主动点击重看仍可播放「后来」
    fireEvent.click(second.getByRole("button", { name: "重看「后来」" }));
    expect(second.container.querySelector("main")?.getAttribute("data-ending-phase")).toBe("epilogue");

    // 跳过后回退上一分支，会清除已展示标记
    fireEvent.click(second.getByRole("button", { name: "跳过直达终局 →" }));
    await finishPosterReveal();
    fireEvent.click(second.getByRole("button", { name: "↩ 回退到上一分支重选结局" }));
    expect(await second.findByText("rewound-story")).toBeTruthy();
    expect(window.sessionStorage.getItem("sw_ending_revealed:run-end-1")).toBeNull();
  });

  it("素材出处 Tab 按幕展示知乎真实亲历、借鉴细节与 AI 推演统计摘要", async () => {
    const detailedRun = {
      ...completedRun,
      sources: [
        {
          source_id: "z-real-1",
          title: "辞职后接外包扛过三个月",
          author_name: "匿名答主",
          url: "https://www.zhihu.com/question/88/answer/99",
          origin_kind: "zhihu_post",
          material_type: "zhihu_experience",
          borrowed_detail: "约前同事在咖啡馆梳理两周外包单",
          act_index: 1,
          chosen_from_label: "",
        },
        {
          source_id: "ai-act-2-1234",
          title: "第 2 幕 · 围绕「先答应顶班」的 AI 推演续写",
          author_name: "AI 因果推演",
          url: "",
          origin_kind: "ai_prediction",
          material_type: "ai_extrapolation",
          borrowed_detail: "本幕未命中高契合度知乎亲历原帖，由 AI 严格沿前文因果账本推演展开。",
          act_index: 2,
          chosen_from_label: "先答应顶班",
        },
      ],
    } as unknown as StoryRun;

    vi.spyOn(v2Api, "getRun").mockResolvedValue({ run: detailedRun });
    vi.spyOn(v2Api, "getHistory").mockResolvedValue({
      run_id: "run-end-1",
      current_node_id: "node-2",
      history: historyItems,
    });
    vi.spyOn(v2Api, "getShareCard").mockResolvedValue({ share_card: mockShareCard });

    render(
      <MemoryRouter initialEntries={[{ pathname: "/v2/ending/run-end-1", state: { skipEpilogue: true } }]}>
        <Routes>
          <Route path="/v2/ending/:runId" element={<V2EndingPage />} />
        </Routes>
      </MemoryRouter>,
    );

    const sourcesTab = await screen.findByRole("tab", { name: /素材出处与续写/ });
    fireEvent.click(sourcesTab);

    expect(screen.getByText(/本局共关联 1 篇可核验知乎真实亲历 · 1 幕 AI 推演续写/)).toBeInTheDocument();
    expect(screen.getByText("第 1 幕")).toBeInTheDocument();
    expect(screen.getByText("第 2 幕 · 选「先答应顶班」")).toBeInTheDocument();
    expect(screen.getByText("借鉴细节：约前同事在咖啡馆梳理两周外包单")).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "辞职后接外包扛过三个月" })).toHaveAttribute(
      "href",
      "https://www.zhihu.com/question/88/answer/99",
    );
  });

  it("结局页只采用最后一次账号查询的结果", async () => {
    vi.spyOn(v2Api, "getRun").mockResolvedValue({ run: completedRun });
    vi.spyOn(v2Api, "getHistory").mockResolvedValue({
      run_id: "run-end-1", current_node_id: "node-2", history: historyItems,
    });
    vi.spyOn(v2Api, "getShareCard").mockResolvedValue({ share_card: mockShareCard });
    type Auth = Awaited<ReturnType<typeof v2Api.authMe>>;
    let resolveOld!: (value: Auth) => void;
    const oldRequest = new Promise<Auth>((resolve) => { resolveOld = resolve; });
    vi.spyOn(v2Api, "authMe")
      .mockReturnValueOnce(oldRequest)
      .mockResolvedValueOnce({
        authenticated: true, auth_mode: "zhihu", mock_login_available: false,
        zhihu_oauth_available: true, user: { id: "b", nickname: "账号乙", auth_source: "zhihu" },
      });
    const renderPoster = vi.mocked(posterRenderer.renderSharePoster);
    render(
      <MemoryRouter initialEntries={[{ pathname: "/v2/ending/run-end-1", state: { skipEpilogue: true } }]}>
        <Routes><Route path="/v2/ending/:runId" element={<V2EndingPage />} /></Routes>
      </MemoryRouter>,
    );
    fireEvent(document, new Event("visibilitychange"));
    await waitFor(() => expect(renderPoster.mock.calls.at(-1)?.[1].authorName).toBe("账号乙"));
    await act(async () => {
      resolveOld({
        authenticated: true, auth_mode: "zhihu", mock_login_available: false,
        zhihu_oauth_available: true, user: { id: "a", nickname: "账号甲", auth_source: "zhihu" },
      });
    });
    expect(renderPoster.mock.calls.at(-1)?.[1].authorName).toBe("账号乙");
  });

  it("切换账号后结局海报和分享弹窗使用当前昵称，退出后回退游客署名", async () => {
    window.localStorage.setItem("lks-v2-mock-nickname", "本地访客名");
    vi.spyOn(v2Api, "getRun").mockResolvedValue({ run: completedRun });
    vi.spyOn(v2Api, "getHistory").mockResolvedValue({
      run_id: "run-end-1", current_node_id: "node-2", history: historyItems,
    });
    vi.spyOn(v2Api, "getShareCard").mockResolvedValue({ share_card: mockShareCard });
    let nickname: string | null = "账号甲";
    vi.spyOn(v2Api, "authMe").mockImplementation(async () => ({
      authenticated: Boolean(nickname), auth_mode: "zhihu", mock_login_available: false,
      zhihu_oauth_available: true,
      user: nickname ? { id: nickname, nickname, auth_source: "zhihu" } : null,
    }));
    const renderPoster = vi.mocked(posterRenderer.renderSharePoster);

    try {
      render(
        <MemoryRouter initialEntries={[{ pathname: "/v2/ending/run-end-1", state: { skipEpilogue: true } }]}>
          <Routes><Route path="/v2/ending/:runId" element={<V2EndingPage />} /></Routes>
        </MemoryRouter>,
      );
      await waitFor(() => expect(renderPoster.mock.calls.some(([, input]) => input.authorName === "账号甲")).toBe(true));

      nickname = "账号乙";
      fireEvent(document, new Event("visibilitychange"));
      await waitFor(() => expect(renderPoster.mock.calls.at(-1)?.[1].authorName).toBe("账号乙"));
      fireEvent.click(await screen.findByRole("button", { name: "编辑并分享" }));
      const author = await screen.findByLabelText("4. 旅人署名") as HTMLInputElement;
      await waitFor(() => expect(author.value).toBe("账号乙"));

      nickname = null;
      fireEvent(document, new Event("visibilitychange"));
      await waitFor(() => expect(author.value).toBe("本地访客名"));
    } finally {
      window.localStorage.removeItem("lks-v2-mock-nickname");
    }
  });

  it("知乎登录后结局页终局海报与分享弹窗默认署名联动知乎昵称，未登录则回退本地昵称", async () => {
    window.localStorage.setItem("lks-v2-mock-nickname", "本地访客名");
    vi.spyOn(v2Api, "getRun").mockResolvedValue({ run: completedRun });
    vi.spyOn(v2Api, "getHistory").mockResolvedValue({
      run_id: "run-end-1",
      current_node_id: "node-2",
      history: historyItems,
    });
    vi.spyOn(v2Api, "getShareCard").mockResolvedValue({ share_card: mockShareCard });
    const renderPoster = vi.mocked(posterRenderer.renderSharePoster);

    try {
      vi.spyOn(v2Api, "authMe").mockResolvedValue({
        authenticated: true,
        auth_mode: "zhihu",
        mock_login_available: false,
        zhihu_oauth_available: true,
        user: { id: "u-z-end", nickname: "知乎终局旅人", auth_source: "zhihu" },
      });

      const { unmount } = render(
        <MemoryRouter initialEntries={[{ pathname: "/v2/ending/run-end-1", state: { skipEpilogue: true } }]}>
          <Routes>
            <Route path="/v2/ending/:runId" element={<V2EndingPage />} />
          </Routes>
        </MemoryRouter>,
      );

      await waitFor(() => {
        expect(renderPoster.mock.calls.some(([, input]) => input.authorName === "知乎终局旅人")).toBe(true);
      });

      fireEvent.click(await screen.findByRole("button", { name: "编辑并分享" }));
      const authorInput = (await screen.findByLabelText("4. 旅人署名")) as HTMLInputElement;
      expect(authorInput.value).toBe("知乎终局旅人");
      unmount();

      // 未登录时回退 localStorage，再为空时回退「看山旅人」
      vi.spyOn(v2Api, "authMe").mockResolvedValue({
        authenticated: false,
        auth_mode: "zhihu",
        mock_login_available: false,
        zhihu_oauth_available: true,
        user: null,
      });
      const guestView = render(
        <MemoryRouter initialEntries={[{ pathname: "/v2/ending/run-end-1", state: { skipEpilogue: true } }]}>
          <Routes>
            <Route path="/v2/ending/:runId" element={<V2EndingPage />} />
          </Routes>
        </MemoryRouter>,
      );
      fireEvent.click(await screen.findByRole("button", { name: "编辑并分享" }));
      expect(((await screen.findByLabelText("4. 旅人署名")) as HTMLInputElement).value).toBe("本地访客名");
      guestView.unmount();
    } finally {
      window.localStorage.removeItem("lks-v2-mock-nickname");
    }
  });
});
