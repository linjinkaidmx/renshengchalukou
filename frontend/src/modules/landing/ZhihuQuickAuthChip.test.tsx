import { act, cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { MemoryRouter } from "react-router-dom";
import { ZhihuQuickAuthChip } from "./ZhihuQuickAuthChip";
import { v2Api } from "../../shared/api";

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});

describe("ZhihuQuickAuthChip", () => {
  it("从社区登录时保留所选题材、排序和锚点", async () => {
    vi.spyOn(v2Api, "authMe").mockResolvedValue({
      authenticated: false,
      auth_mode: "zhihu",
      mock_login_available: false,
      zhihu_oauth_available: true,
      user: null,
    });

    render(
      <MemoryRouter initialEntries={["/v2/community?genre=healing&sort=popular#stories"]}>
        <ZhihuQuickAuthChip />
      </MemoryRouter>,
    );

    const link = await screen.findByRole("link", { name: "知乎登录" });
    expect(link).toHaveAttribute(
      "href",
      "/api/v2/auth/zhihu/login?next=%2Fv2%2Fcommunity%3Fgenre%3Dhealing%26sort%3Dpopular%23stories",
    );
  });

  it("已登录时展示用户头像与昵称并链接到个人中心", async () => {
    vi.spyOn(v2Api, "authMe").mockResolvedValue({
      authenticated: true,
      auth_mode: "zhihu",
      mock_login_available: false,
      zhihu_oauth_available: true,
      user: {
        id: "u1",
        nickname: "知乎旅人",
        auth_source: "zhihu",
        avatar_url: "https://picx.zhimg.com/u1.jpg",
      },
    });

    render(
      <MemoryRouter>
        <ZhihuQuickAuthChip />
      </MemoryRouter>,
    );

    const profileLink = await screen.findByRole("link", { name: "知乎旅人" });
    expect(profileLink).toHaveAttribute("href", "/v2/archives#account");
    const img = profileLink.querySelector("img");
    expect(img).not.toBeNull();
    expect(img?.getAttribute("src")).toBe("https://picx.zhimg.com/u1.jpg");
  });

  it("请求中展示占位减少布局跳动，请求失败或未配置知乎 OAuth 时静默不渲染", async () => {
    let rejectPending!: (error: Error) => void;
    vi.spyOn(v2Api, "authMe").mockReturnValueOnce(
      new Promise((_, reject) => {
        rejectPending = reject;
      }),
    );

    const { container } = render(
      <MemoryRouter>
        <ZhihuQuickAuthChip />
      </MemoryRouter>,
    );

    expect(container.querySelector(".zh-quick-chip.is-placeholder")).not.toBeNull();

    await act(async () => {
      rejectPending(new Error("network down"));
    });
    await waitFor(() => {
      expect(container.firstChild).toBeNull();
    });
  });

  it("点击知乎登录时给出跳转反馈并阻止重复连点，pageshow 后恢复", async () => {
    vi.spyOn(v2Api, "authMe").mockResolvedValue({
      authenticated: false,
      auth_mode: "zhihu",
      mock_login_available: false,
      zhihu_oauth_available: true,
      user: null,
    });

    render(
      <MemoryRouter initialEntries={["/v2/community"]}>
        <ZhihuQuickAuthChip />
      </MemoryRouter>,
    );

    const link = await screen.findByRole("link", { name: "知乎登录" });
    // 阻止 jsdom 实际导航，仅测试点击态变化
    const firstClick = new MouseEvent("click", { bubbles: true, cancelable: true });
    link.addEventListener("click", (ev) => ev.preventDefault(), { once: true });
    fireEvent(link, firstClick);

    expect(link).toHaveTextContent("正在跳转…");
    expect(link).toHaveAttribute("aria-disabled", "true");
    expect(link).toHaveAttribute("aria-busy", "true");
    expect(link.className).toContain("is-loading");

    const secondClick = new MouseEvent("click", { bubbles: true, cancelable: true });
    fireEvent(link, secondClick);
    expect(secondClick.defaultPrevented).toBe(true);

    fireEvent(window, new Event("pageshow"));
    expect(link).toHaveTextContent("知乎登录");
    expect(link).not.toHaveAttribute("aria-disabled");
  });
});
