import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { afterEach, describe, expect, it, vi } from "vitest";
import { v2Api } from "../api";
import type { CommunityPost, StoryRun } from "../types";
import { SharedStoryPage } from "./SharedStoryPage";

const samplePost: CommunityPost = {
  post_id: "post-share-1",
  run_id: "run-share-1",
  author_nickname: "阿山",
  title: "志愿表摊在饭桌上",
  genre: "realistic",
  genre_label: "都市·现实",
  tone: "克制真实",
  theme: "家庭与选择",
  cover_url: "/life-crossroads/covers/realistic.webp",
  quote: "腊月里你回来得早，妈在电话里说柜子要腾地方。",
  user_note: "把话挑明之后心里反而轻了",
  choice_trail: ["给爸妈倒了杯水", "坐回桌边把志愿表摊平"],
  ending_excerpt: "那晚谁也没有立刻签字，但饭桌上的茶一直温着。",
  stage_count: 5,
  poster_style: "brutalist",
  likes_count: 6,
  replays_count: 2,
  created_at: "2026-11-30T10:00:00Z",
  updated_at: "2026-11-30T10:00:00Z",
  liked_by_me: false,
  is_mine: true,
};

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});

describe("SharedStoryPage", () => {
  it("渲染公开海报详情，支持点赞、同主题再走一遍与作者撤回", async () => {
    vi.spyOn(v2Api, "getCommunityPost").mockResolvedValue({ post: samplePost });
    const spyLike = vi.spyOn(v2Api, "toggleCommunityLike").mockResolvedValue({
      post_id: "post-share-1",
      liked: true,
      likes_count: 7,
    });
    const spyReplay = vi.spyOn(v2Api, "replayCommunityPost").mockResolvedValue({
      post_id: "post-share-1",
      replays_count: 3,
      seed: { theme: "家庭与选择", genre: "realistic", tone: "克制真实" },
    });
    const spyCreate = vi.spyOn(v2Api, "createRunFromSeed").mockResolvedValue({
      run: { run_id: "run-new-77" } as StoryRun,
    });
    const spyDelete = vi.spyOn(v2Api, "deleteCommunityPost").mockResolvedValue({
      deleted: true,
      post_id: "post-share-1",
    });

    render(
      <MemoryRouter initialEntries={["/v2/share/post-share-1"]}>
        <Routes>
          <Route path="/v2/share/:postId" element={<SharedStoryPage />} />
          <Route path="/v2/story/:runId" element={<div>new-story-route</div>} />
          <Route path="/v2/community" element={<div>community-list-route</div>} />
        </Routes>
      </MemoryRouter>,
    );

    expect(await screen.findByText("《志愿表摊在饭桌上》")).toBeTruthy();
    expect(screen.getByText("把话挑明之后心里反而轻了")).toBeTruthy();
    expect(screen.getByText("给爸妈倒了杯水")).toBeTruthy();

    // 共鸣点赞
    fireEvent.click(screen.getByRole("button", { name: /共鸣点赞/ }));
    await waitFor(() => {
      expect(spyLike).toHaveBeenCalledWith("post-share-1");
    });
    expect(await screen.findByText(/已共鸣 ♥ 7/)).toBeTruthy();

    // 撤回流程测试（确认两次后跳转回社区）
    fireEvent.click(screen.getByRole("button", { name: "从社区广场撤回此作品" }));
    fireEvent.click(screen.getByRole("button", { name: "确认撤回" }));
    await waitFor(() => {
      expect(spyDelete).toHaveBeenCalledWith("post-share-1");
    });
    expect(await screen.findByText("community-list-route")).toBeTruthy();

    // 重新挂载测试“以同主题再走一遍”跳转新局
    cleanup();
    render(
      <MemoryRouter initialEntries={["/v2/share/post-share-1"]}>
        <Routes>
          <Route path="/v2/share/:postId" element={<SharedStoryPage />} />
          <Route path="/v2/story/:runId" element={<div>new-story-route</div>} />
        </Routes>
      </MemoryRouter>,
    );
    const replayBtn = await screen.findByRole("button", { name: /以同主题再走一遍/ });
    fireEvent.click(replayBtn);
    await waitFor(() => {
      expect(spyReplay).toHaveBeenCalledWith("post-share-1");
      expect(spyCreate).toHaveBeenCalledWith({
        theme: "家庭与选择",
        genre: "realistic",
        tone: "克制真实",
      });
    });
    expect(await screen.findByText("new-story-route")).toBeTruthy();
  });
});
