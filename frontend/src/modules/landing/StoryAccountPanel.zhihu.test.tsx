import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { StoryAccountPanel } from "./StoryAccountPanel";
import { v2Api } from "../../shared/api";

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});

beforeEach(() => {
  vi.spyOn(v2Api, "listRuns").mockResolvedValue({ runs: [] });
  vi.spyOn(v2Api, "minigameRecords").mockResolvedValue({ records: [] });
});

describe("StoryAccountPanel Zhihu OAuth", () => {
  it("当服务端已配置知乎 OAuth 且未登录时展示知乎账号登录入口", async () => {
    vi.spyOn(v2Api, "authMe").mockResolvedValue({
      authenticated: false,
      auth_mode: "zhihu",
      mock_login_available: false,
      zhihu_oauth_available: true,
      user: null,
    });

    render(
      <MemoryRouter initialEntries={["/v2/archives"]}>
        <Routes>
          <Route path="/v2/archives" element={<StoryAccountPanel />} />
        </Routes>
      </MemoryRouter>,
    );

    const loginLink = await screen.findByRole("link", { name: "知乎账号登录" });
    expect(loginLink).toHaveAttribute(
      "href",
      "/api/v2/auth/zhihu/login?next=%2Fv2%2Farchives",
    );
    expect(screen.queryByText("正式知乎登录尚未接入。")).toBeNull();
  });

  it("已通过知乎登录时展示昵称、签名、头像与游客档案认领提示", async () => {
    vi.spyOn(v2Api, "authMe").mockResolvedValue({
      authenticated: true,
      auth_mode: "zhihu",
      mock_login_available: false,
      zhihu_oauth_available: true,
      user: {
        id: "u-zhihu-1",
        nickname: "刘看山测试号",
        auth_source: "zhihu",
        avatar_url: "https://picx.zhimg.com/test-avatar.jpg",
        headline: "问题总有答案",
      },
    });

    render(
      <MemoryRouter initialEntries={["/v2/archives?auth_login=zhihu&claimed=2"]}>
        <Routes>
          <Route path="/v2/archives" element={<StoryAccountPanel />} />
        </Routes>
      </MemoryRouter>,
    );

    expect(await screen.findByRole("heading", { name: "刘看山测试号" })).toBeVisible();
    expect(screen.getByText("知乎账号 · 问题总有答案")).toBeVisible();
    expect(screen.getByRole("status")).toHaveTextContent("已将 2 份游客档案收入你的账号");
    const avatarContainer = screen.getByRole("img", { name: "昵称头像" });
    const img = avatarContainer.querySelector("img");
    expect(img).not.toBeNull();
    expect(img?.getAttribute("src")).toBe("https://picx.zhimg.com/test-avatar.jpg");
  });

  it("OAuth 回调携带 auth_error 时显示明确中文提示", async () => {
    vi.spyOn(v2Api, "authMe").mockResolvedValue({
      authenticated: false,
      auth_mode: "zhihu",
      mock_login_available: false,
      zhihu_oauth_available: true,
      user: null,
    });

    render(
      <MemoryRouter initialEntries={["/v2/archives?auth_error=ZHIHU_OAUTH_DENIED"]}>
        <Routes>
          <Route path="/v2/archives" element={<StoryAccountPanel />} />
        </Routes>
      </MemoryRouter>,
    );

    await waitFor(() => {
      expect(screen.getByRole("alert")).toHaveTextContent("你已取消知乎授权登录。");
    });
    expect(await screen.findByText("还没有故事档案。开启旅程，留下你的第一段人生。")).toBeVisible();
    expect(screen.queryByText("档案暂时无法显示。")).toBeNull();
  });

  it("授权返回后浏览器仍是游客时，提示重试并保留账号入口", async () => {
    vi.spyOn(v2Api, "authMe").mockResolvedValue({
      authenticated: false, user: null, auth_mode: "zhihu",
      mock_login_available: false, zhihu_oauth_available: true,
    });
    render(
      <MemoryRouter initialEntries={["/v2/archives?auth_login=zhihu#account"]}>
        <StoryAccountPanel />
      </MemoryRouter>,
    );
    expect(await screen.findByRole("alert")).toHaveTextContent("登录状态未保存，请重新登录。");
    expect(screen.getByRole("link", { name: "知乎账号登录" })).toHaveAttribute(
      "href", "/api/v2/auth/zhihu/login?next=%2Fv2%2Farchives%23account",
    );
  });

  it("在其他标签页退出后，恢复的个人中心切换为游客", async () => {
    const guest = {
      authenticated: false, user: null, auth_mode: "zhihu",
      mock_login_available: false, zhihu_oauth_available: true,
    };
    vi.spyOn(v2Api, "authMe").mockResolvedValueOnce({
      ...guest, authenticated: true, user: { id: "u1", nickname: "山海旅人", auth_source: "zhihu" },
    }).mockResolvedValue(guest);
    render(<MemoryRouter><StoryAccountPanel /></MemoryRouter>);
    expect(await screen.findByRole("heading", { name: "山海旅人" })).toBeVisible();
    fireEvent(window, Object.assign(new Event("pageshow"), { persisted: true }));
    expect(await screen.findByRole("heading", { name: "游客" })).toBeVisible();
    expect(screen.queryByRole("button", { name: "退出账号" })).toBeNull();
  });
});
