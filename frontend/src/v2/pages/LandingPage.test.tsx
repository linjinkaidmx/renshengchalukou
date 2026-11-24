import type { ReactNode } from "react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { V2LandingPage } from "./LandingPage";

const quickStartFromTablesMock = vi.fn();

vi.mock("../components/StoryAccountPanel", () => ({
  StoryAccountPanel: ({ children }: { children?: ReactNode }) => <>{children}</>,
}));

vi.mock("../store", () => ({
  useV2Store: () => ({
    quickStartFromTables: quickStartFromTablesMock,
    busy: false,
    error: null,
    progress: null,
  }),
}));

describe("V2LandingPage minigame switch", () => {
  beforeEach(() => {
    window.localStorage.clear();
    quickStartFromTablesMock.mockReset();
  });

  afterEach(() => {
    cleanup();
    vi.unstubAllGlobals();
    window.localStorage.clear();
  });

  it("defaults minigames to enabled, toggles off cleanly, and persists preference", () => {
    const firstRender = render(
      <MemoryRouter>
        <V2LandingPage />
      </MemoryRouter>,
    );

    const toggle = screen.getByRole("switch", { name: "开启或关闭过场小游戏" });
    expect(toggle).toHaveAttribute("aria-checked", "true");
    expect(toggle).toHaveTextContent("已开启 · 关键抉择触发挑战");

    fireEvent.click(toggle);
    expect(toggle).toHaveAttribute("aria-checked", "false");
    expect(toggle).toHaveTextContent("已关闭 · 纯文字沉浸阅读");
    expect(window.localStorage.getItem("lks-v2-enable-minigames")).toBe("false");

    firstRender.unmount();

    render(
      <MemoryRouter>
        <V2LandingPage />
      </MemoryRouter>,
    );
    const reloadedToggle = screen.getByRole("switch", { name: "开启或关闭过场小游戏" });
    expect(reloadedToggle).toHaveAttribute("aria-checked", "false");
    expect(reloadedToggle).toHaveTextContent("已关闭 · 纯文字沉浸阅读");

    fireEvent.click(reloadedToggle);
    expect(reloadedToggle).toHaveAttribute("aria-checked", "true");
    expect(window.localStorage.getItem("lks-v2-enable-minigames")).toBe("true");
  });

  it("forwards enableMinigames=false to quickStartFromTables when starting story", async () => {
    quickStartFromTablesMock.mockResolvedValueOnce("run-disabled");
    const fetchMock = vi.fn().mockResolvedValue({
      ok: true,
      status: 200,
      json: async () => ({
        reply: "准备好了",
        ready: true,
        need_confirm: false,
        missing_fields: [],
        tables: {
          schema_version: "story-weaver.intent.v2",
          user_facts: { story_wish: "转行", tone: "真实", time_budget: { tier: "short", minutes: 5, decisions: 3 }, vibe: "", avoid: [], mentioned: {} },
          derived: { genre: "career", story_engine: "realistic", element_blacklist: [], retrieval_queries: [], tone_directives: "", branch_budget: 3 },
          locks: { immutable: {}, anchored: {}, evolvable: [] },
          causality_ledger: [],
        },
        ask_user: null,
        meta: { sources: {}, evidence: {} },
        narrative_gap: null,
      }),
    });
    vi.stubGlobal("fetch", fetchMock);

    render(
      <MemoryRouter>
        <V2LandingPage />
      </MemoryRouter>,
    );

    fireEvent.click(screen.getByRole("switch", { name: "开启或关闭过场小游戏" }));
    fireEvent.click(screen.getByRole("button", { name: /开启另一段人生/ }));

    await waitFor(() => {
      expect(quickStartFromTablesMock).toHaveBeenCalledOnce();
    });
    expect(quickStartFromTablesMock.mock.calls[0][2]).toBe(false);
  });
});
