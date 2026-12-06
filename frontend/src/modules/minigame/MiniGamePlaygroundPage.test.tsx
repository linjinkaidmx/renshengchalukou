import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { v2Api } from "../../shared/api";
import { MiniGamePlaygroundPage } from "./MiniGamePlaygroundPage";

beforeEach(() => {
  vi.spyOn(v2Api, "listMinigameCatalog").mockResolvedValue({
    games: [
      {
        type: "dino_runner",
        title: "深夜冲刺",
        category: "动作反应",
        summary: "在霓虹街巷躲避障碍。",
        estimated_seconds: 25,
        featured: true,
      },
    ],
  });
  vi.spyOn(v2Api, "minigameRecords").mockResolvedValue({ records: [] });
});

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});

describe("MiniGamePlaygroundPage account entry", () => {
  it("未登录且已配置知乎 OAuth 时顶栏展示知乎登录快捷入口并回跳当前实验室路径", async () => {
    vi.spyOn(v2Api, "authMe").mockResolvedValue({
      authenticated: false,
      auth_mode: "zhihu",
      mock_login_available: false,
      zhihu_oauth_available: true,
      user: null,
    });

    render(
      <MemoryRouter initialEntries={["/v2/minigames"]}>
        <Routes>
          <Route path="/v2/minigames" element={<MiniGamePlaygroundPage />} />
        </Routes>
      </MemoryRouter>,
    );

    const loginLink = await screen.findByRole("link", { name: "知乎登录" });
    expect(loginLink).toHaveAttribute("href", v2Api.zhihuLoginUrl("/v2/minigames"));
  });

  it("已登录时顶栏展示知乎账号头像昵称，且支持 OAuth 回调反馈提示与关闭", async () => {
    vi.spyOn(v2Api, "authMe").mockResolvedValue({
      authenticated: true,
      auth_mode: "zhihu",
      mock_login_available: false,
      zhihu_oauth_available: true,
      user: {
        id: "u-mg-1",
        nickname: "街机看山客",
        auth_source: "zhihu",
        avatar_url: "https://picx.zhimg.com/mg-avatar.jpg",
      },
    });

    render(
      <MemoryRouter initialEntries={["/v2/minigames?auth_login=zhihu&claimed=1"]}>
        <Routes>
          <Route path="/v2/minigames" element={<MiniGamePlaygroundPage />} />
        </Routes>
      </MemoryRouter>,
    );

    const accountLink = await screen.findByRole("link", { name: "街机看山客" });
    expect(accountLink).toHaveAttribute("href", "/v2/archives#account");
    expect(await screen.findByRole("status")).toHaveTextContent("已将 1 份游客档案收入你的账号");

    fireEvent.click(screen.getByRole("button", { name: "关闭登录提示" }));
    expect(screen.queryByRole("status")).toBeNull();
  });

  it("实验室页面 OAuth 报错回调展示明确错误提示", async () => {
    vi.spyOn(v2Api, "authMe").mockResolvedValue({
      authenticated: false,
      auth_mode: "zhihu",
      mock_login_available: false,
      zhihu_oauth_available: true,
      user: null,
    });

    render(
      <MemoryRouter initialEntries={["/v2/minigames?auth_error=ZHIHU_TOKEN_NETWORK_ERROR"]}>
        <Routes>
          <Route path="/v2/minigames" element={<MiniGamePlaygroundPage />} />
        </Routes>
      </MemoryRouter>,
    );

    expect(await screen.findByRole("alert")).toHaveTextContent("连接知乎授权服务超时或网络异常，请稍后重试。");
  });
});
