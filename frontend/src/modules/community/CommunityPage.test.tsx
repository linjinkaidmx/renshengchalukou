import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter, Route, Routes, useLocation } from "react-router-dom";
import { afterEach, describe, expect, it, vi } from "vitest";
import { v2Api } from "../../shared/api";
import type { CommunityPost } from "../../shared/types";
import { CommunityPage } from "./CommunityPage";

const samplePosts: CommunityPost[] = [
  {
    post_id: "post-1",
    run_id: "run-1",
    author_nickname: "阿山",
    title: "茶馆旧灯",
    genre: "healing",
    genre_label: "治愈·温情",
    tone: "治愈",
    theme: "老街重逢",
    cover_url: "/life-crossroads/covers/healing.webp",
    quote: "风铃替你接住了晚风。",
    user_note: "非常温柔的一段路",
    choice_trail: ["先听对方说完"],
    ending_excerpt: "灯影落在旧桌上。",
    stage_count: 4,
    poster_style: "xuan",
    likes_count: 3,
    replays_count: 2,
    created_at: "2026-11-30T10:00:00Z",
    updated_at: "2026-11-30T10:00:00Z",
    liked_by_me: false,
    is_mine: false,
  },
  {
    post_id: "post-2",
    run_id: "run-2",
    author_nickname: "夜客",
    title: "四号站台的倒影",
    genre: "horror",
    genre_label: "恐怖·怪谈",
    tone: "惊悚",
    theme: "末班地铁",
    cover_url: "/life-crossroads/covers/horror.webp",
    quote: "站台灯熄灭时，你的影子先上了车。",
    user_note: "",
    choice_trail: ["回头看车窗"],
    ending_excerpt: "玻璃窗里只有你一个人。",
    stage_count: 5,
    poster_style: "hearthstone",
    likes_count: 8,
    replays_count: 4,
    created_at: "2026-11-30T11:00:00Z",
    updated_at: "2026-11-30T11:00:00Z",
    liked_by_me: false,
    is_mine: false,
  },
];

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});

describe("CommunityPage", () => {
  it("取消登录后在原社区筛选下显示提示，可以直接重试", async () => {
    vi.spyOn(v2Api, "listCommunityPosts").mockResolvedValue({ posts: [], total: 0 });
    vi.spyOn(v2Api, "authMe").mockResolvedValue({
      authenticated: false, user: null, auth_mode: "zhihu",
      mock_login_available: false, zhihu_oauth_available: true,
    });
    render(
      <MemoryRouter initialEntries={["/v2/community?genre=healing&sort=popular&auth_error=ZHIHU_OAUTH_DENIED#list"]}>
        <CommunityPage />
      </MemoryRouter>,
    );
    expect(await screen.findByRole("alert")).toHaveTextContent("你已取消知乎授权登录。");
    const retry = await screen.findByRole("link", { name: "知乎登录" });
    expect(retry).toHaveAttribute("href", v2Api.zhihuLoginUrl("/v2/community?genre=healing&sort=popular#list"));
    fireEvent.click(screen.getByRole("button", { name: "关闭登录提示" }));
    expect(screen.queryByRole("alert")).toBeNull();
  });

  it("展示社区海报并支持按题材筛选、按共鸣排序与点赞交互", async () => {
    const spyList = vi.spyOn(v2Api, "listCommunityPosts").mockImplementation(async (params) => {
      let filtered = [...samplePosts];
      if (params?.genre) {
        filtered = filtered.filter((p) => p.genre === params.genre);
      }
      if (params?.sort === "popular") {
        filtered.sort((a, b) => b.likes_count - a.likes_count);
      }
      return { posts: filtered, total: filtered.length };
    });
    const spyLike = vi.spyOn(v2Api, "toggleCommunityLike").mockResolvedValue({
      post_id: "post-1",
      liked: true,
      likes_count: 4,
    });

    render(
      <MemoryRouter initialEntries={["/v2/community"]}>
        <Routes>
          <Route path="/v2/community" element={<CommunityPage />} />
          <Route path="/v2/share/:postId" element={<div>detail-page</div>} />
        </Routes>
      </MemoryRouter>,
    );

    expect(await screen.findByText("《茶馆旧灯》")).toBeTruthy();
    expect(screen.getByText("《四号站台的倒影》")).toBeTruthy();

    // 在卡片内点赞不跳转详情，只更新计数
    const likeButtons = screen.getAllByRole("button", { name: /共鸣点赞/ });
    fireEvent.click(likeButtons[0]);
    await waitFor(() => {
      expect(spyLike).toHaveBeenCalledWith("post-1");
    });
    expect(await screen.findByText("♥ 4")).toBeTruthy();

    // 切换最多共鸣排序
    fireEvent.click(screen.getByRole("button", { name: "最多共鸣" }));
    await waitFor(() => {
      expect(spyList).toHaveBeenCalledWith(expect.objectContaining({ sort: "popular" }));
    });

    // 筛选恐怖·惊悚题材
    fireEvent.click(screen.getByRole("button", { name: "恐怖·惊悚" }));
    await waitFor(() => {
      expect(spyList).toHaveBeenCalledWith(expect.objectContaining({ genre: "horror" }));
    });
    expect(screen.queryByText("《茶馆旧灯》")).toBeNull();
    expect(screen.getByText("《四号站台的倒影》")).toBeTruthy();
  });

  it("从终局页进入社区广场时提供直返当前终局页入口并携带 skipEpilogue", async () => {
    vi.spyOn(v2Api, "listCommunityPosts").mockResolvedValue({ posts: samplePosts, total: samplePosts.length });

    function EndingProbe() {
      const loc = useLocation();
      const skip = Boolean((loc.state as { skipEpilogue?: boolean } | null)?.skipEpilogue);
      return <div>{skip ? "community-back-to-ending-direct" : "community-back-with-epilogue"}</div>;
    }

    render(
      <MemoryRouter initialEntries={[{ pathname: "/v2/community", state: { fromEndingRunId: "run-end-9" } }]}>
        <Routes>
          <Route path="/v2/community" element={<CommunityPage />} />
          <Route path="/v2/ending/:runId" element={<EndingProbe />} />
        </Routes>
      </MemoryRouter>,
    );

    expect(await screen.findByText("《茶馆旧灯》")).toBeTruthy();
    const backLink = screen.getByRole("link", { name: /返回结局页/ });
    expect(backLink).toHaveAttribute("href", "/v2/ending/run-end-9");
    fireEvent.click(backLink);
    expect(await screen.findByText("community-back-to-ending-direct")).toBeTruthy();
  });
});
