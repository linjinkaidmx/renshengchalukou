import { act, cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import QRCode from "qrcode";
import { afterEach, describe, expect, it, vi } from "vitest";
import { v2Api } from "../../shared/api";
import { SharePosterModal } from "./SharePosterModal";
import { resolvePosterShareUrl } from "./shareCardUtils";
import * as posterRenderer from "./sharePosterRenderer";
import type { CommunityPost, ShareCardData, StoryRun } from "../../shared/types";

const mockCard: ShareCardData = {
  run_id: "run-poster-1",
  title: "雨停之前把钥匙还你",
  genre: "romance",
  genre_label: "言情·温情",
  tone: "甜蜜",
  theme: "暗恋成真",
  cover_url: "/life-crossroads/covers/romance.webp",
  completed_at: "2026-11-30T12:00:00Z",
  stage_count: 5,
  choice_trail: ["递出那把干伞", "在地铁口叫住她"],
  verdict: "你把迟到半拍的心意递了出去，雨声替你收下了答案。",
  candidate_quotes: [
    "你把迟到半拍的心意递了出去，雨声替你收下了答案。",
    "便利店的暖光落在肩上，你们终于不用再找顺路的借口。",
  ],
  ending_excerpt: "便利店的暖光落在肩上。",
};

const mockTree = { root_id: "opening-poster", current_node_id: "ending-poster", nodes: {} };

const mockRun = {
  run_id: "run-poster-1",
  status: "completed",
  title: "雨停之前把钥匙还你",
  ending_text: "便利店的暖光落在肩上，你们终于不用再找顺路的借口。",
  sources: [],
  ledger: { persons: [] },
  tree: mockTree,
  created_at: "2026-11-30T11:00:00Z",
  updated_at: "2026-11-30T12:00:00Z",
} as unknown as StoryRun;

const mockPublishedPost: CommunityPost = {
  post_id: "post-demo-99",
  run_id: mockRun.run_id,
  author_nickname: "旅人阿泽",
  title: mockCard.title,
  genre: mockCard.genre,
  genre_label: mockCard.genre_label,
  tone: mockCard.tone,
  theme: mockCard.theme,
  cover_url: mockCard.cover_url,
  quote: mockCard.verdict,
  user_note: "雨夜递伞这步选对了",
  choice_trail: mockCard.choice_trail,
  ending_excerpt: mockCard.ending_excerpt,
  stage_count: mockCard.stage_count,
  poster_style: "brutalist",
  likes_count: 0,
  replays_count: 0,
  created_at: mockCard.completed_at,
  updated_at: mockCard.completed_at,
  liked_by_me: false,
  is_mine: true,
};

const savedCard: ShareCardData = {
  ...mockCard,
  title: "后台存过的故事名",
  verdict: "后台存过的判词。",
  share_post_id: "earlier-post",
  community_post: {
    post_id: "earlier-post",
    user_note: "后台存过的感想",
    poster_style: "cinema",
    likes_count: 0,
    replays_count: 0,
  },
};

function deferred<T>() {
  let resolve!: (value: T) => void;
  let reject!: (error: Error) => void;
  const promise = new Promise<T>((onResolve, onReject) => {
    resolve = onResolve;
    reject = onReject;
  });
  return { promise, resolve, reject };
}

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
});

describe("SharePosterModal", () => {
  it("拉取通关判词后渲染海报预览，支持切换版式、换一句与下载 PNG", async () => {
    const spyGet = vi.spyOn(v2Api, "getShareCard").mockResolvedValue({ share_card: mockCard });
    const drawPoster = vi.spyOn(posterRenderer, "renderSharePoster").mockResolvedValue(true);

    const origCreateElement = document.createElement.bind(document);
    const clickSpy = vi.fn();
    vi.spyOn(document, "createElement").mockImplementation((tagName: string) => {
      const el = origCreateElement(tagName);
      if (tagName.toLowerCase() === "a") {
        el.click = clickSpy;
      }
      return el;
    });
    const origToBlob = HTMLCanvasElement.prototype.toBlob;
    HTMLCanvasElement.prototype.toBlob = function (cb) {
      cb(new Blob(["png-bytes"], { type: "image/png" }));
    };
    const origCreateUrl = URL.createObjectURL;
    const origRevokeUrl = URL.revokeObjectURL;
    URL.createObjectURL = vi.fn(() => "blob:mock-poster");
    URL.revokeObjectURL = vi.fn();

    try {
      render(
        <SharePosterModal
          open
          runId="run-poster-1"
          initialRun={mockRun}
          authorName="旅人阿泽"
          onClose={() => {}}
        />,
      );

      const titleBox = screen.getByLabelText("2. 故事名（诗意题名）") as HTMLInputElement;
      const quoteBox = screen.getByLabelText("3. 通关判词 / 海报金句") as HTMLTextAreaElement;
      await waitFor(() => {
        expect(spyGet).toHaveBeenCalledWith("run-poster-1", false, "ending-poster");
        expect(titleBox.value).toBe(mockCard.title);
        expect(quoteBox.value).toBe(mockCard.verdict);
      });
      expect(screen.queryByText(/1080 × 1440/)).toBeNull();
      expect(screen.queryByText(/适合朋友圈与小红书分享/)).toBeNull();

      // 切换文案金句
      fireEvent.click(screen.getByRole("button", { name: "换一句" }));
      expect(quoteBox.value).toBe(mockCard.candidate_quotes[1]);

      // 依次切换到粗野画报与暗黑传说卡版式
      const brutalistBtn = screen.getByRole("button", { name: /粗野画报/ });
      fireEvent.click(brutalistBtn);
      expect(brutalistBtn.getAttribute("aria-pressed")).toBe("true");

      const hsBtn = screen.getByRole("button", { name: /暗黑传说/ });
      const drawing = deferred<boolean>();
      drawPoster.mockReturnValueOnce(drawing.promise);
      fireEvent.click(hsBtn);
      expect(hsBtn.getAttribute("aria-pressed")).toBe("true");

      const saveBtn = screen.getByRole("button", { name: "保存高清海报" });
      expect(saveBtn).toBeDisabled();
      await act(async () => {
        drawing.resolve(true);
      });
      await waitFor(() => expect(saveBtn).toBeEnabled());
      fireEvent.click(saveBtn);
      await waitFor(() => {
        expect(clickSpy).toHaveBeenCalledTimes(1);
      });
      expect(await screen.findByText("海报已保存为高清 PNG 图片")).toBeInTheDocument();
    } finally {
      HTMLCanvasElement.prototype.toBlob = origToBlob;
      URL.createObjectURL = origCreateUrl;
      URL.revokeObjectURL = origRevokeUrl;
    }
  });

  it("支持填写一句话感想并一键发布到社区广场", async () => {
    vi.spyOn(v2Api, "getShareCard").mockResolvedValue({ share_card: mockCard });
    const spyPublish = vi.spyOn(v2Api, "publishCommunityPost").mockResolvedValue({
      post: mockPublishedPost,
    });

    render(
      <SharePosterModal
        open
        runId="run-poster-1"
        initialRun={mockRun}
        authorName="旅人阿泽"
        onClose={() => {}}
      />,
    );

    await waitFor(() => {
      expect(screen.getByRole("button", { name: "发布到社区广场" })).toBeTruthy();
    });

    fireEvent.click(screen.getByRole("button", { name: /粗野画报/ }));
    const titleInput = screen.getByLabelText("2. 故事名（诗意题名）") as HTMLInputElement;
    fireEvent.change(titleInput, { target: { value: "雨落站台前" } });
    const noteInput = screen.getByLabelText("5. 一句话感想（选填，发布到社区时展示）") as HTMLInputElement;
    fireEvent.change(noteInput, { target: { value: "雨夜递伞这步选对了" } });
    fireEvent.click(screen.getByRole("button", { name: "发布到社区广场" }));

    await waitFor(() => {
      expect(spyPublish).toHaveBeenCalledWith({
        run_id: "run-poster-1",
        ending_node_id: "ending-poster",
        title: "雨落站台前",
        quote: mockCard.verdict,
        user_note: "雨夜递伞这步选对了",
        poster_style: "brutalist",
        author_nickname: "旅人阿泽",
      });
    });

    const viewLink = await screen.findByRole("link", { name: "查看公开页 →" });
    expect(viewLink).toHaveProperty("href", resolvePosterShareUrl(mockPublishedPost.post_id));
    expect(screen.getByRole("button", { name: "更新社区海报" })).toBeTruthy();
  });

  it.each([
    { action: "未编辑", clear: false },
    { action: "主动清空", clear: true },
  ])("旧资料加载中发布时按用户意图处理感想（$action）", async ({ clear }) => {
    const initial = deferred<{ share_card: ShareCardData }>();
    const previous = savedCard.community_post!;
    const persistedNote = clear ? "" : previous.user_note;
    vi.spyOn(v2Api, "getShareCard").mockReturnValue(initial.promise);
    const publish = vi.spyOn(v2Api, "publishCommunityPost").mockResolvedValue({
      post: { ...mockPublishedPost, post_id: previous.post_id, user_note: persistedNote },
    });
    vi.spyOn(posterRenderer, "renderSharePoster").mockResolvedValue(true);
    render(<SharePosterModal open runId={mockRun.run_id} initialRun={mockRun}
      initialCard={savedCard} initialThemeId={previous.poster_style} onClose={() => {}} />);

    const noteInput = screen.getByLabelText(/一句话感想/);
    if (clear) {
      fireEvent.change(noteInput, { target: { value: "准备清空的文字" } });
      fireEvent.change(noteInput, { target: { value: "" } });
    }
    fireEvent.click(screen.getByRole("button", { name: "发布到社区广场" }));
    await screen.findByText("已发布到岔路口社区广场");

    const payload = publish.mock.lastCall?.[0];
    expect(payload).toBeDefined();
    if (clear) expect(payload).toHaveProperty("user_note", "");
    else expect(payload).not.toHaveProperty("user_note");
    expect(noteInput).toHaveValue(persistedNote);

    await act(async () => initial.resolve({ share_card: savedCard }));
    expect(noteInput).toHaveValue(persistedNote);
  });

  it.each(["空 ID", "旧 ID", "报错"] as const)("先发布成功，初始查询晚返回%s时二维码和公开页仍使用发布结果", async (outcome) => {
    const initial = deferred<{ share_card: ShareCardData }>();
    vi.spyOn(v2Api, "getShareCard").mockReturnValue(initial.promise);
    vi.spyOn(v2Api, "publishCommunityPost").mockResolvedValue({ post: mockPublishedPost });
    const drawPoster = vi.spyOn(posterRenderer, "renderSharePoster").mockResolvedValue(true);
    render(<SharePosterModal open runId={mockRun.run_id} initialRun={mockRun} onClose={() => {}} />);

    fireEvent.click(screen.getByRole("button", { name: "发布到社区广场" }));
    await screen.findByText("已发布到岔路口社区广场");
    const expectedUrl = resolvePosterShareUrl(mockPublishedPost.post_id);
    await waitFor(() => expect(drawPoster.mock.lastCall?.[1].shareUrl).toBe(expectedUrl));

    await act(async () => {
      if (outcome === "报错") initial.reject(new Error("HTTP 503"));
      else initial.resolve({ share_card: outcome === "旧 ID" ? savedCard : { ...mockCard, share_post_id: null } });
    });

    expect(screen.getByRole("link", { name: "查看公开页 →" })).toHaveProperty("href", expectedUrl);
    expect(drawPoster.mock.lastCall?.[1].shareUrl).toBe(expectedUrl);
    expect(screen.getByText("已发布到岔路口社区广场")).toBeInTheDocument();
  });

  it.each([
    { name: "手填感想和新选版式", note: "我自己写的感想", theme: /粗野画报/ },
    { name: "手动清空的感想和确认保留的默认版式", note: "", theme: /宣纸书卷/ },
    { name: "未编辑时回填感想和版式", note: null, theme: null },
  ])("初次查询迟到时正确处理$name", async ({ note, theme }) => {
    const initial = deferred<{ share_card: ShareCardData }>();
    vi.spyOn(v2Api, "getShareCard").mockReturnValue(initial.promise);
    vi.spyOn(posterRenderer, "renderSharePoster").mockResolvedValue(true);
    render(<SharePosterModal open runId={mockRun.run_id} initialRun={mockRun} onClose={() => {}} />);

    const noteInput = screen.getByLabelText(/一句话感想/);
    if (note !== null) {
      fireEvent.change(noteInput, { target: { value: "准备提交的感想" } });
      fireEvent.change(noteInput, { target: { value: note } });
    }
    if (theme) fireEvent.click(screen.getByRole("button", { name: theme }));
    await act(async () => { initial.resolve({ share_card: savedCard }); });

    expect(noteInput).toHaveValue(note ?? savedCard.community_post?.user_note);
    expect(screen.getByRole("button", { name: theme ?? /暗夜电影/ })).toHaveAttribute("aria-pressed", "true");
    expect(screen.getByLabelText(/故事名/)).toHaveValue(savedCard.title);
    expect(screen.getByLabelText(/通关判词/)).toHaveValue(savedCard.verdict);
  });

  it.each(["对局", "结局"] as const)("切换%s后丢弃上一份查卡和发布结果", async (changed) => {
    const previousCard = deferred<{ share_card: ShareCardData }>();
    const previousPublish = deferred<{ post: CommunityPost }>();
    const endingNodeId = changed === "结局" ? "next-ending" : mockTree.current_node_id;
    const run: StoryRun = {
      ...mockRun,
      run_id: changed === "对局" ? "next-run" : mockRun.run_id,
      tree: { ...mockTree, current_node_id: endingNodeId },
    };
    const getCard = vi.spyOn(v2Api, "getShareCard")
      .mockReturnValueOnce(previousCard.promise)
      .mockResolvedValueOnce({ share_card: { ...mockCard, run_id: run.run_id, share_post_id: "current-share" } });
    vi.spyOn(v2Api, "publishCommunityPost").mockReturnValue(previousPublish.promise);
    const drawPoster = vi.spyOn(posterRenderer, "renderSharePoster").mockResolvedValue(true);

    const { rerender } = render(<SharePosterModal open runId={mockRun.run_id} initialRun={mockRun} onClose={() => {}} />);
    fireEvent.click(screen.getByRole("button", { name: "发布到社区广场" }));
    rerender(<SharePosterModal open runId={run.run_id} initialRun={run} onClose={() => {}} />);
    await screen.findByRole("button", { name: "重新提炼" });

    await act(async () => {
      previousPublish.resolve({ post: mockPublishedPost });
      previousCard.resolve({ share_card: savedCard });
    });

    expect(getCard).toHaveBeenLastCalledWith(run.run_id, false, endingNodeId);
    expect(drawPoster.mock.lastCall?.[1].shareUrl).toBe(resolvePosterShareUrl("current-share"));
    expect(screen.queryByRole("link", { name: "查看公开页 →" })).not.toBeInTheDocument();
  });

  it("撤回后重新打开海报时丢弃缓存里的分享链接，仍能保存", async () => {
    vi.spyOn(v2Api, "getShareCard")
      .mockResolvedValueOnce({ share_card: savedCard })
      .mockResolvedValueOnce({ share_card: { ...mockCard, share_post_id: null, community_post: null } });
    const drawPoster = vi.spyOn(posterRenderer, "renderSharePoster").mockResolvedValue(true);
    const dialog = (open: boolean) => (
      <SharePosterModal open={open} runId={mockRun.run_id} initialRun={mockRun} initialCard={savedCard} onClose={() => {}} />
    );
    const { rerender } = render(dialog(true));
    expect(await screen.findByRole("link", { name: "查看公开页 →" })).toHaveProperty(
      "href", resolvePosterShareUrl(savedCard.share_post_id),
    );

    drawPoster.mockClear();
    rerender(dialog(false));
    rerender(dialog(true));
    await screen.findByRole("button", { name: "重新提炼" });
    expect(screen.queryByRole("link", { name: "查看公开页 →" })).not.toBeInTheDocument();
    await waitFor(() => expect(screen.getByRole("button", { name: "保存高清海报" })).toBeEnabled());
    expect(drawPoster).toHaveBeenCalled();
    expect(drawPoster.mock.calls.every(([, input]) => input.shareUrl === null)).toBe(true);
  });

  it("重新提炼期间发布成功后忽略旧结果，新发出的查询仍能确认链接失效", async () => {
    const refresh = deferred<{ share_card: ShareCardData }>();
    const unlinkedCard = { ...mockCard, share_post_id: null, community_post: null };
    vi.spyOn(v2Api, "getShareCard")
      .mockResolvedValueOnce({ share_card: mockCard })
      .mockReturnValueOnce(refresh.promise)
      .mockResolvedValueOnce({ share_card: unlinkedCard });
    vi.spyOn(v2Api, "publishCommunityPost").mockResolvedValue({ post: mockPublishedPost });
    const drawPoster = vi.spyOn(posterRenderer, "renderSharePoster").mockResolvedValue(true);
    render(<SharePosterModal open runId={mockRun.run_id} initialRun={mockRun} onClose={() => {}} />);

    fireEvent.click(await screen.findByRole("button", { name: "重新提炼" }));
    fireEvent.click(screen.getByRole("button", { name: "发布到社区广场" }));
    await screen.findByRole("link", { name: "查看公开页 →" });
    await act(async () => { refresh.resolve({ share_card: unlinkedCard }); });
    expect(drawPoster.mock.lastCall?.[1].shareUrl).toBe(resolvePosterShareUrl(mockPublishedPost.post_id));
    expect(screen.getByRole("link", { name: "查看公开页 →" })).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: "重新提炼" }));
    await screen.findByText("已为你更新海报文案");
    await waitFor(() => expect(drawPoster.mock.lastCall?.[1].shareUrl).toBeNull());
    expect(screen.queryByRole("link", { name: "查看公开页 →" })).not.toBeInTheDocument();
  });

  it("保留分享卡加载中及重新提炼期间手动编辑的标题和判词", async () => {
    let resolveInitial!: (value: { share_card: ShareCardData }) => void;
    let resolveRefresh!: (value: { share_card: ShareCardData }) => void;
    vi.spyOn(v2Api, "getShareCard")
      .mockReturnValueOnce(new Promise((resolve) => { resolveInitial = resolve; }))
      .mockReturnValueOnce(new Promise((resolve) => { resolveRefresh = resolve; }));
    vi.spyOn(posterRenderer, "renderSharePoster").mockResolvedValue(true);
    render(<SharePosterModal open runId={mockRun.run_id} initialRun={mockRun} onClose={() => {}} />);

    const title = screen.getByLabelText("2. 故事名（诗意题名）") as HTMLInputElement;
    const quote = screen.getByLabelText("3. 通关判词 / 海报金句") as HTMLTextAreaElement;
    fireEvent.change(title, { target: { value: "自己写的故事名" } });
    fireEvent.change(quote, { target: { value: "自己写的判词" } });
    await act(async () => resolveInitial({ share_card: mockCard }));
    expect(title.value).toBe("自己写的故事名");
    expect(quote.value).toBe("自己写的判词");

    fireEvent.click(screen.getByRole("button", { name: "重新提炼" }));
    fireEvent.change(title, { target: { value: "提炼期间改的题名" } });
    fireEvent.change(quote, { target: { value: "提炼期间改的判词" } });
    await act(async () => resolveRefresh({
      share_card: { ...mockCard, title: "后台新题名", verdict: "后台新判词", verdict_source: "llm" },
    }));
    expect(title.value).toBe("提炼期间改的题名");
    expect(quote.value).toBe("提炼期间改的判词");
  });

  it("重新提炼时按 verdict_source 给出准确提示，且 history 刷新不会覆盖服务端判词", async () => {
    const spyGet = vi
      .spyOn(v2Api, "getShareCard")
      .mockResolvedValueOnce({
        share_card: { ...mockCard, title: "伞下十七岁", verdict: "一把雨伞借了三年晴雨，终于等来并肩回家的黄昏。", verdict_source: "llm" },
      })
      .mockResolvedValueOnce({
        share_card: { ...mockCard, title: "屋檐与黄昏", verdict: "檐下避雨的十五分钟，成了后来整段青春的注脚。", verdict_source: "llm" },
      })
      .mockResolvedValueOnce({
        share_card: { ...mockCard, verdict: "便利店的暖光落在肩上。", verdict_source: "fallback", verdict_error: "HTTP 503" },
      });

    const { rerender } = render(
      <SharePosterModal
        open
        runId="run-poster-1"
        initialRun={mockRun}
        history={[]}
        authorName="旅人阿泽"
        onClose={() => {}}
      />,
    );

    const titleBox = screen.getByLabelText("2. 故事名（诗意题名）") as HTMLInputElement;
    const quoteBox = screen.getByLabelText("3. 通关判词 / 海报金句") as HTMLTextAreaElement;
    await waitFor(() => {
      expect(titleBox.value).toBe("伞下十七岁");
      expect(quoteBox.value).toBe("一把雨伞借了三年晴雨，终于等来并肩回家的黄昏。");
    });

    // 父组件异步补充 history，不应该把后端返回的 DeepSeek 判词覆写回 fallbackCard
    rerender(
      <SharePosterModal
        open
        runId="run-poster-1"
        initialRun={mockRun}
        history={[
          {
            node_id: "n1",
            depth: 1,
            time_marker: "第 2 幕",
            narrative: "后来雨慢慢停了。",
            chosen_from_label: "递出那把干伞",
            is_ending: true,
          } as never,
        ]}
        authorName="旅人阿泽"
        onClose={() => {}}
      />,
    );
    expect(quoteBox.value).toBe("一把雨伞借了三年晴雨，终于等来并肩回家的黄昏。");

    // 第一次点击“重新提炼”：verdict_source === "llm"
    fireEvent.click(screen.getByRole("button", { name: "重新提炼" }));
    await waitFor(() => {
      expect(spyGet).toHaveBeenCalledWith("run-poster-1", true, "ending-poster");
      expect(titleBox.value).toBe("屋檐与黄昏");
      expect(quoteBox.value).toBe("檐下避雨的十五分钟，成了后来整段青春的注脚。");
    });
    expect(screen.getByText("已由 DeepSeek 重新提炼诗意故事名与通关判词")).toBeTruthy();

    // 第二次点击“重新提炼”：verdict_source === "fallback"
    fireEvent.click(screen.getByRole("button", { name: "重新提炼" }));
    await waitFor(() => {
      expect(screen.getByText("本次大模型提炼失败，暂以结局原句兜底，可重试或手动编辑")).toBeTruthy();
    });
  });

  it.each(posterRenderer.POSTER_THEMES)("$label 只在有故事链接时绘制二维码和扫码文案", async ({ id }) => {
    const fillText = vi.fn<CanvasRenderingContext2D["fillText"]>();
    const noOp = () => {};
    const gradient = () => ({ addColorStop: noOp });
    const context = {
      fillText,
      measureText: (text: string) => ({ width: text.length * 20 }),
      createLinearGradient: gradient,
      createRadialGradient: gradient,
      save: noOp, restore: noOp, translate: noOp, rotate: noOp, scale: noOp,
      beginPath: noOp, closePath: noOp, moveTo: noOp, lineTo: noOp, rect: noOp,
      quadraticCurveTo: noOp, bezierCurveTo: noOp, arc: noOp, ellipse: noOp,
      fill: noOp, fillRect: noOp, stroke: noOp, strokeRect: noOp, clip: noOp, drawImage: noOp,
    } as unknown as CanvasRenderingContext2D;
    vi.spyOn(HTMLCanvasElement.prototype, "getContext").mockReturnValue(context);
    vi.stubGlobal("Image", class UnavailableImage {
      onerror?: () => void;
      set src(_url: string) { queueMicrotask(() => this.onerror?.()); }
    });
    const createQr = vi.spyOn(QRCode, "create");
    const canvas = document.createElement("canvas");
    const input: posterRenderer.SharePosterRenderInput = {
      runId: mockCard.run_id,
      title: mockCard.title,
      genre: mockCard.genre,
      genreLabel: mockCard.genre_label,
      tone: mockCard.tone,
      coverUrl: mockCard.cover_url,
      completedAt: mockCard.completed_at,
      stageCount: mockCard.stage_count,
      choiceTrail: mockCard.choice_trail,
      quote: mockCard.verdict,
      authorName: "看山旅人",
      themeId: id,
      shareUrl: resolvePosterShareUrl("  "),
    };

    await expect(posterRenderer.renderSharePoster(canvas, input)).resolves.toBe(true);
    expect(createQr).not.toHaveBeenCalled();
    expect(fillText.mock.calls.some(([text]) => text.includes("扫码"))).toBe(false);

    const shareUrl = resolvePosterShareUrl("this-ending");
    await expect(posterRenderer.renderSharePoster(canvas, { ...input, shareUrl })).resolves.toBe(true);
    expect(createQr).toHaveBeenCalledExactlyOnceWith(
      `${window.location.origin}/v2/share/this-ending`,
      { errorCorrectionLevel: "M" },
    );
  });

  it("返回页面后只采用最新账号响应，并保留手动清空的署名", async () => {
    type Auth = Awaited<ReturnType<typeof v2Api.authMe>>;
    const first = deferred<Auth>();
    const second = deferred<Auth>();
    const third = deferred<Auth>();
    vi.spyOn(v2Api, "authMe")
      .mockReturnValueOnce(first.promise)
      .mockReturnValueOnce(second.promise)
      .mockReturnValueOnce(third.promise);
    vi.spyOn(v2Api, "getShareCard").mockResolvedValue({ share_card: mockCard });
    vi.spyOn(posterRenderer, "renderSharePoster").mockResolvedValue(true);
    const account = (nickname: string): Auth => ({
      authenticated: true, auth_mode: "zhihu", mock_login_available: false,
      zhihu_oauth_available: true, user: { id: nickname, nickname, auth_source: "zhihu" },
    });

    render(<SharePosterModal open runId={mockRun.run_id} initialRun={mockRun} onClose={() => {}} />);
    const author = screen.getByLabelText("4. 旅人署名") as HTMLInputElement;
    fireEvent(document, new Event("visibilitychange"));
    await act(async () => { second.resolve(account("账号乙")); });
    expect(author.value).toBe("账号乙");
    await act(async () => { first.resolve(account("账号甲")); });
    expect(author.value).toBe("账号乙");

    fireEvent(document, new Event("visibilitychange"));
    fireEvent.change(author, { target: { value: "" } });
    await act(async () => { third.resolve(account("账号丙")); });
    expect(author.value).toBe("");
  });

  it("未传 authorName 时通过 authMe 自动填充知乎昵称，且绝不覆盖用户手动编辑过的署名", async () => {
    window.localStorage.setItem("lks-v2-mock-nickname", "旧本地昵称");
    const pendingAuth = deferred<Awaited<ReturnType<typeof v2Api.authMe>>>();
    vi.spyOn(v2Api, "authMe").mockReturnValueOnce(pendingAuth.promise);
    vi.spyOn(v2Api, "getShareCard").mockResolvedValue({ share_card: mockCard });
    vi.spyOn(posterRenderer, "renderSharePoster").mockResolvedValue(true);

    try {
      // 场景 1：未手动编辑时，authMe 返回后自动切换为知乎昵称
      const { unmount } = render(
        <SharePosterModal open runId={mockRun.run_id} initialRun={mockRun} onClose={() => {}} />,
      );
      const authorInput1 = screen.getByLabelText("4. 旅人署名") as HTMLInputElement;
      expect(authorInput1.value).toBe("旧本地昵称");

      await act(async () => {
        pendingAuth.resolve({
          authenticated: true,
          auth_mode: "zhihu",
          mock_login_available: false,
          zhihu_oauth_available: true,
          user: { id: "u-z1", nickname: "知乎看山人", auth_source: "zhihu" },
        });
      });
      await waitFor(() => {
        expect(authorInput1.value).toBe("知乎看山人");
      });
      unmount();

      // 场景 2：用户在 authMe 返回前已手动修改署名，接口晚返回后不应覆盖
      const pendingAuth2 = deferred<Awaited<ReturnType<typeof v2Api.authMe>>>();
      vi.spyOn(v2Api, "authMe").mockReturnValueOnce(pendingAuth2.promise);
      const { rerender } = render(
        <SharePosterModal open runId={mockRun.run_id} initialRun={mockRun} onClose={() => {}} />,
      );
      const authorInput2 = screen.getByLabelText("4. 旅人署名") as HTMLInputElement;
      fireEvent.change(authorInput2, { target: { value: "我的专属笔名" } });

      await act(async () => {
        pendingAuth2.resolve({
          authenticated: true,
          auth_mode: "zhihu",
          mock_login_available: false,
          zhihu_oauth_available: true,
          user: { id: "u-z1", nickname: "知乎看山人", auth_source: "zhihu" },
        });
      });
      rerender(
        <SharePosterModal
          open
          runId={mockRun.run_id}
          initialRun={mockRun}
          authorName="后传入的知乎昵称"
          onClose={() => {}}
        />,
      );
      expect(authorInput2.value).toBe("我的专属笔名");
    } finally {
      window.localStorage.removeItem("lks-v2-mock-nickname");
    }
  });
});
