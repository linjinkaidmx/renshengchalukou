import { act, cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { StoryAccountPanel } from "./StoryAccountPanel";
import { v2Api } from "../../shared/api";

afterEach(() => {
  vi.useRealTimers();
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

  it.each([
    ["ZHIHU_MISSING_CODE", "未获取到知乎授权码，请重新登录。"],
    ["ZHIHU_TOKEN_NETWORK_ERROR", "连接知乎授权服务超时或网络异常，请稍后重试。"],
    ["ZHIHU_PROFILE_NETWORK_ERROR", "连接知乎授权服务超时或网络异常，请稍后重试。"],
    ["ZHIHU_TOKEN_EXCHANGE_FAILED", "知乎授权信息获取失败，请稍后重试。"],
    ["ZHIHU_TOKEN_MISSING", "知乎授权信息获取失败，请稍后重试。"],
    ["ZHIHU_PROFILE_FAILED", "知乎授权信息获取失败，请稍后重试。"],
    ["ZHIHU_USER_ID_MISSING", "知乎授权信息获取失败，请稍后重试。"],
    ["ZHIHU_INVALID_RESPONSE", "知乎授权信息获取失败，请稍后重试。"],
    ["ZHIHU_API_ERROR", "知乎授权信息获取失败，请稍后重试。"],
  ])("OAuth 回调错误码 %s 显示对应中文提示、错误语义样式且不自动消失", async (code, expectedText) => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    vi.spyOn(v2Api, "authMe").mockResolvedValue({
      authenticated: false,
      auth_mode: "zhihu",
      mock_login_available: false,
      zhihu_oauth_available: true,
      user: null,
    });

    const { container } = render(
      <MemoryRouter initialEntries={[`/v2/archives?auth_error=${code}`]}>
        <StoryAccountPanel />
      </MemoryRouter>,
    );

    const alertEl = await screen.findByRole("alert");
    expect(alertEl).toHaveTextContent(expectedText);
    expect(container.querySelector(".zh-login-feedback.is-error")).not.toBeNull();

    // 报错态不会自动淡出，须手动关闭
    await act(async () => {
      vi.advanceTimersByTime(6000);
    });
    expect(screen.getByRole("alert")).toHaveTextContent(expectedText);

    fireEvent.click(screen.getByRole("button", { name: "关闭登录提示" }));
    expect(screen.queryByRole("alert")).toBeNull();
  });

  it("登录成功提示条带成功语义样式并在 4~5 秒后自动淡出", async () => {
    vi.useFakeTimers();
    vi.spyOn(v2Api, "authMe").mockResolvedValue({
      authenticated: true,
      auth_mode: "zhihu",
      mock_login_available: false,
      zhihu_oauth_available: true,
      user: { id: "u-ok", nickname: "青岚旅人", auth_source: "zhihu" },
    });

    const { container } = render(
      <MemoryRouter initialEntries={["/v2/archives?auth_login=zhihu"]}>
        <StoryAccountPanel />
      </MemoryRouter>,
    );

    await act(async () => {
      await Promise.resolve();
      await Promise.resolve();
    });

    const status = screen.getByRole("status");
    expect(status).toHaveTextContent("知乎账号登录成功。");
    expect(container.querySelector(".zh-login-feedback.is-success")).not.toBeNull();
    expect(container.querySelector(".zh-login-feedback.is-leaving")).toBeNull();

    await act(async () => {
      vi.advanceTimersByTime(4500);
    });
    expect(container.querySelector(".zh-login-feedback.is-leaving")).not.toBeNull();

    await act(async () => {
      vi.advanceTimersByTime(300);
    });
    expect(screen.queryByText("知乎账号登录成功。")).toBeNull();
  });

  it("退出账号期间显示「退出中…」并在退出成功后提示已切换为游客模式", async () => {
    const guest = {
      authenticated: false,
      user: null,
      auth_mode: "zhihu",
      mock_login_available: false,
      zhihu_oauth_available: true,
    };
    vi.spyOn(v2Api, "authMe")
      .mockResolvedValueOnce({
        ...guest,
        authenticated: true,
        user: { id: "u-out", nickname: "知乎旅人", auth_source: "zhihu" },
      })
      .mockResolvedValue(guest);

    let resolveLogout!: (value: { logged_out: boolean }) => void;
    vi.spyOn(v2Api, "logout").mockReturnValueOnce(
      new Promise((resolve) => {
        resolveLogout = resolve;
      }),
    );

    render(
      <MemoryRouter initialEntries={["/v2/archives"]}>
        <StoryAccountPanel />
      </MemoryRouter>,
    );

    const logoutBtn = await screen.findByRole("button", { name: "退出账号" });
    fireEvent.click(logoutBtn);

    expect(logoutBtn).toHaveTextContent("退出中…");
    expect(logoutBtn).toBeDisabled();

    await act(async () => {
      resolveLogout({ logged_out: true });
    });

    expect(await screen.findByRole("heading", { name: "游客" })).toBeVisible();
    expect(screen.getByRole("status")).toHaveTextContent("已退出账号，当前为游客模式。");
  });

  it("点击知乎账号登录给出跳转提示并防重复连点，且顶栏品牌可点击回首页", async () => {
    vi.spyOn(v2Api, "authMe").mockResolvedValue({
      authenticated: false,
      auth_mode: "zhihu",
      mock_login_available: false,
      zhihu_oauth_available: true,
      user: null,
    });

    const { container } = render(
      <MemoryRouter initialEntries={["/v2/archives"]}>
        <StoryAccountPanel />
      </MemoryRouter>,
    );

    const brandLink = container.querySelector("a.sw-brand");
    expect(brandLink).not.toBeNull();
    expect(brandLink).toHaveAttribute("href", "/v2");

    const loginLink = await screen.findByRole("link", { name: "知乎账号登录" });
    loginLink.addEventListener("click", (ev) => ev.preventDefault(), { once: true });
    fireEvent.click(loginLink);

    expect(loginLink).toHaveTextContent("正在跳转知乎…");
    expect(loginLink).toHaveAttribute("aria-disabled", "true");
    expect(screen.getByRole("status")).toHaveTextContent("正在前往知乎授权…");

    const repeatClick = new MouseEvent("click", { bubbles: true, cancelable: true });
    fireEvent(loginLink, repeatClick);
    expect(repeatClick.defaultPrevented).toBe(true);
  });
});
