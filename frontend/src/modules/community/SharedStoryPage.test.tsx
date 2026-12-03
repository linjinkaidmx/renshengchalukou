import { act, cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { afterEach, describe, expect, it, vi } from "vitest";
import { v2Api } from "../../shared/api";
import type { BranchHistoryItem, CommunityPost, SharedStoryPayload } from "../../shared/types";
import { SharedStoryPage } from "./SharedStoryPage";
import * as posterRenderer from "./sharePosterRenderer";

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
});

const chapters: BranchHistoryItem[] = [
  {
    node_id: "n1",
    depth: 0,
    stage_kind: "intro",
    chosen_from_label: "",
    is_custom_choice: false,
    is_ending: false,
    is_current: false,
    time_marker: "深夜站台",
    summary: "月台等车",
    narrative: "站台顶棚往下漏着细雨，你把伞柄捏得泛白。",
    pages: ["站台顶棚往下漏着细雨，你把伞柄捏得泛白。"],
    genre: "realistic",
    choices: [
      { choice_id: "c1", label: "先去便利店买伞", hint: "买把透明伞", tension: "steady", search_hint: "", source_id: "" },
      { choice_id: "c2", label: "留在站台原地等", hint: "静观其变", tension: "steady", search_hint: "", source_id: "" },
    ],
    next_chosen_label: "先去便利店买伞",
    next_choice_id: "c1",
    next_is_custom_choice: false,
  },
  {
    node_id: "n2",
    depth: 1,
    stage_kind: "ending",
    chosen_from_label: "先去便利店买伞",
    is_custom_choice: false,
    is_ending: true,
    is_current: true,
    time_marker: "终章 · 雨停之后",
    summary: "晴窗",
    narrative: "第二天清晨，便利店门口的积水已经映出晴天。",
    pages: ["第二天清晨，便利店门口的积水已经映出晴天。"],
    genre: "realistic",
    choices: [],
    next_chosen_label: "",
    next_choice_id: "",
    next_is_custom_choice: false,
  },
];

const mockPost: CommunityPost = {
  post_id: "shareqr123",
  run_id: "run-qr-1",
  author_nickname: "看山旅人",
  title: "雨停前的一把透明伞",
  genre: "realistic",
  genre_label: "都市·现实",
  tone: "克制温柔",
  theme: "车站重逢",
  cover_url: "/life-crossroads/covers/realistic.webp",
  quote: "你把晴天留给了身后还没赶到的人。",
  user_note: "",
  choice_trail: ["先去便利店买伞"],
  ending_excerpt: "第二天清晨，便利店门口的积水已经映出晴天。",
  stage_count: 2,
  poster_style: "xuan",
  likes_count: 3,
  replays_count: 1,
  status: "unlisted",
  created_at: "2026-12-01T12:00:00Z",
  updated_at: "2026-12-01T12:00:00Z",
  liked_by_me: false,
  is_mine: false,
};

const mockStory: SharedStoryPayload = {
  run_id: "run-qr-1",
  title: "雨停前的一把透明伞",
  genre: "realistic",
  genre_label: "都市·现实",
  prologue: ["候车室的灯暗了一瞬，又重新亮起。"],
  chapters,
};

function renderSharedStory() {
  return render(
    <MemoryRouter initialEntries={["/v2/share/shareqr123"]}>
      <Routes>
        <Route path="/v2/share/:postId" element={<SharedStoryPage />} />
      </Routes>
    </MemoryRouter>,
  );
}

describe("SharedStoryPage", () => {
  it("旧分享缺少可确认的全文时保留原海报摘要并提示访客", async () => {
    vi.spyOn(v2Api, "getCommunityPost").mockResolvedValue({ post: mockPost, story: null });
    renderSharedStory();

    expect(await screen.findByText(/故事全文暂不可用/)).toBeInTheDocument();
    expect(screen.getByText(mockPost.ending_excerpt)).toBeInTheDocument();
    expect(screen.getByText(mockPost.choice_trail[0])).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /沉浸重走/ })).not.toBeInTheDocument();
  });

  it("renders the full story (prologue, all chapters, and choices) by default and supports poster toggle + immersive replay", async () => {
    vi.spyOn(v2Api, "getCommunityPost").mockResolvedValue({
      post: mockPost,
      story: mockStory,
    });

    const { container } = renderSharedStory();

    // 默认直接展示完整故事而非只展示一张海报图片
    expect(await screen.findByText("《雨停前的一把透明伞》")).toBeInTheDocument();
    expect(screen.getByText("扫码专属分享")).toBeInTheDocument();
    expect(screen.getByText("候车室的灯暗了一瞬，又重新亮起。")).toBeInTheDocument();
    expect(screen.getByText("站台顶棚往下漏着细雨，你把伞柄捏得泛白。")).toBeInTheDocument();
    expect(screen.getByText("第二天清晨，便利店门口的积水已经映出晴天。")).toBeInTheDocument();
    expect(screen.getByText("✓ 旅人选择")).toBeInTheDocument();
    expect(container.querySelector("canvas.sh-poster-canvas")).toBeNull();

    // 按需展开分享海报
    fireEvent.click(screen.getByRole("button", { name: /查看\/保存分享海报/ }));
    expect(container.querySelector("canvas.sh-poster-canvas")).not.toBeNull();

    // 切换到沉浸重走模式，锁定只能按旅人当年的选择走到终章
    fireEvent.click(screen.getByRole("button", { name: /沉浸重走（逐幕演绎）/ }));
    expect(await screen.findByText(/第 1 \/ 2 幕/)).toBeInTheDocument();
    const unpickedBtn = screen.getByRole("button", { name: /留在站台原地等/ });
    expect(unpickedBtn).toBeDisabled();
    const pickedBtn = screen.getByRole("button", { name: /先去便利店买伞/ });
    expect(pickedBtn).not.toBeDisabled();
    fireEvent.click(pickedBtn);

    await waitFor(() => {
      expect(screen.getByText("这段人生岔路已重走至终章")).toBeInTheDocument();
    });
  });

  it.each(["绘制失败", "绘制报错"] as const)("等当前海报画完才可保存，%s后重新打开可以重试", async (failure) => {
    vi.spyOn(v2Api, "getCommunityPost").mockResolvedValue({ post: mockPost, story: mockStory });
    vi.spyOn(v2Api, "toggleCommunityLike")
      .mockResolvedValueOnce({ post_id: mockPost.post_id, liked: true, likes_count: 4 })
      .mockResolvedValueOnce({ post_id: mockPost.post_id, liked: false, likes_count: 3 });
    const draws: Array<{ resolve: (painted: boolean) => void; reject: (error: Error) => void }> = [];
    const paint = vi.spyOn(posterRenderer, "renderSharePoster").mockImplementation(
      () => new Promise((resolve, reject) => { draws.push({ resolve, reject }); }),
    );
    const encodePng = vi.spyOn(posterRenderer, "canvasToPngBlob")
      .mockResolvedValue(new Blob(["poster"], { type: "image/png" }));
    const download = vi.spyOn(HTMLAnchorElement.prototype, "click").mockImplementation(() => {});
    vi.stubGlobal("URL", class extends URL {
      static createObjectURL = () => "blob:shared-story-poster";
      static revokeObjectURL = () => {};
    });

    renderSharedStory();
    fireEvent.click(await screen.findByRole("button", { name: /查看\/保存分享海报/ }));
    const saveButton = () => screen.getByRole("button", { name: "保存高清海报 PNG" });
    expect(screen.getByText("正在绘制海报…")).toBeInTheDocument();
    expect(saveButton()).toBeDisabled();
    fireEvent.click(saveButton());
    expect(encodePng).not.toHaveBeenCalled();

    await act(async () => {
      if (failure === "绘制报错") draws[0].reject(new Error("绘制中断"));
      else draws[0].resolve(false);
    });
    expect(screen.getByText("海报绘制失败，请收起后重新打开重试。")).toBeInTheDocument();
    expect(saveButton()).toBeDisabled();
    fireEvent.click(saveButton());
    expect(encodePng).not.toHaveBeenCalled();

    fireEvent.click(screen.getByRole("button", { name: "收起分享海报" }));
    fireEvent.click(screen.getByRole("button", { name: /查看\/保存分享海报/ }));
    expect(saveButton()).toBeDisabled();
    await act(async () => { draws[1].resolve(true); });
    expect(saveButton()).toBeEnabled();
    fireEvent.click(saveButton());
    await waitFor(() => expect(download).toHaveBeenCalledTimes(1));
    expect(encodePng).toHaveBeenCalledExactlyOnceWith(paint.mock.calls[1][0]);

    await act(async () => { fireEvent.click(screen.getByRole("button", { name: /共鸣点赞/ })); });
    expect(paint).toHaveBeenCalledTimes(3);
    expect(saveButton()).toBeDisabled();
    fireEvent.click(saveButton());
    expect(encodePng).toHaveBeenCalledTimes(1);

    await act(async () => { fireEvent.click(screen.getByRole("button", { name: /已共鸣/ })); });
    expect(paint).toHaveBeenCalledTimes(4);
    await act(async () => { draws[2].resolve(true); });
    expect(saveButton()).toBeDisabled();
    await act(async () => { draws[3].resolve(true); });
    expect(saveButton()).toBeEnabled();
    fireEvent.click(saveButton());
    await waitFor(() => expect(download).toHaveBeenCalledTimes(2));
    expect(encodePng).toHaveBeenLastCalledWith(paint.mock.calls[3][0]);
  });

  it("带逐句字幕的分享进入 Gal 沉浸重走时全屏隐藏顶栏、推进展示抉择，并可退出回全文连读", async () => {
    const galChapters: BranchHistoryItem[] = [
      {
        ...chapters[0],
        visual: {
          status: "ready",
          background: { url: "/bg-fallback/realistic.webp" },
          extra_backgrounds: [],
          portraits: [
            { character_id: "char-1", url: "/assets/portrait.webp", slot: "left", state: "idle", status: "ready" },
          ],
        },
        speech_segments: [
          {
            segment_id: "seg-1",
            order: 0,
            page_index: 0,
            speaker_type: "character",
            character_id: "char-1",
            speaker_name: "林晚",
            beat_type: "dialogue",
            text: "雨要下大了，别站在檐外。",
          },
        ],
      },
      {
        ...chapters[1],
        visual: {
          status: "ready",
          background: { url: "/bg-fallback/realistic.webp" },
          extra_backgrounds: [],
          portraits: [],
        },
        speech_segments: [
          {
            segment_id: "seg-2",
            order: 0,
            page_index: 0,
            speaker_type: "narrator",
            character_id: null,
            beat_type: "narration",
            text: "第二天清晨，积水映出晴天。",
          },
        ],
      },
    ];

    vi.spyOn(v2Api, "getCommunityPost").mockResolvedValue({
      post: mockPost,
      story: { ...mockStory, chapters: galChapters },
    });

    const { container } = renderSharedStory();

    const enterBtn = await screen.findByRole("button", { name: /沉浸重走（逐幕演绎）/ });
    expect(container.querySelector("header.sh-topbar")).not.toBeNull();
    fireEvent.click(enterBtn);

    // 进入 Gal 沉浸重走：挂载全屏类并隐藏外层文章顶栏，渲染剧情舞台与顶部横幅
    const mainEl = container.querySelector("main");
    expect(mainEl?.className).toContain("is-immerse-gal");
    expect(container.querySelector("header.sh-topbar")).toBeNull();
    const stage = screen.getByRole("region", { name: "剧情舞台" });
    expect(stage).toBeInTheDocument();
    expect(screen.getByText(/第 1 \/ 2 幕/)).toBeInTheDocument();

    // 推进第 1 幕台词：第一次跳过打字机，第二次触发 onDone 展示旅人当年抉择
    fireEvent.click(stage);
    fireEvent.click(stage);

    const lockedChoice = await screen.findByRole("button", { name: /留在站台原地等/ });
    const pickedChoice = screen.getByRole("button", { name: /先去便利店买伞/ });
    expect(lockedChoice).toBeDisabled();
    expect(pickedChoice).not.toBeDisabled();

    // 点击当年所选进入第 2 幕终章并推完终章句子
    fireEvent.click(pickedChoice);
    expect(await screen.findByText(/第 2 \/ 2 幕（终章）/)).toBeInTheDocument();
    const stage2 = screen.getByRole("region", { name: "剧情舞台" });
    fireEvent.click(stage2);
    fireEvent.click(stage2);
    expect(await screen.findByText("这段人生岔路已重走至终章")).toBeInTheDocument();

    // 退出沉浸回到全文连读，恢复顶栏并移除全屏类
    fireEvent.click(screen.getByRole("button", { name: /退出沉浸 · 返回全文/ }));
    expect(mainEl?.className).not.toContain("is-immerse-gal");
    expect(container.querySelector("header.sh-topbar")).not.toBeNull();
    expect(screen.getByRole("article", { name: "完整故事全文" })).toBeInTheDocument();
  });
});
