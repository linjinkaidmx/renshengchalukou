import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { bgmPlayer } from "../music/bgmPlayer";
import { GAL_SPEED_LABELS, StoryControls } from "./StoryControls";

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});

describe("StoryControls", () => {
  it("Gal 模式渲染自动/速度/朗读/音乐/收字与齿轮，普通模式只留朗读/音乐/齿轮", () => {
    const { rerender } = render(
      <StoryControls
        genreLabel="校园甜文"
        progressText="第 2/8 句"
        galMode
        settingsOpen={false}
        onToggleSettings={() => {}}
      />,
    );
    expect(screen.getByRole("button", { name: "自动播放" })).toBeTruthy();
    expect(screen.getByRole("button", { name: "打字机速度" })).toBeTruthy();
    expect(screen.getByRole("button", { name: "朗读" })).toBeTruthy();
    expect(screen.getByRole("button", { name: "收起或展开文字" })).toBeTruthy();
    expect(screen.getByRole("button", { name: "设置与导航" })).toBeTruthy();
    expect(screen.getByText("第 2/8 句")).toBeTruthy();

    rerender(
      <StoryControls
        genreLabel="校园甜文"
        progressText="第 1/5 页"
        galMode={false}
        settingsOpen={false}
        onToggleSettings={() => {}}
      />,
    );
    expect(screen.queryByRole("button", { name: "自动播放" })).toBeNull();
    expect(screen.queryByRole("button", { name: "打字机速度" })).toBeNull();
    expect(screen.queryByRole("button", { name: "收起或展开文字" })).toBeNull();
    expect(screen.getByRole("button", { name: "朗读" })).toBeTruthy();
  });

  it("各按钮回调传出相反状态，速度在三档间循环", () => {
    const onAutoChange = vi.fn();
    const onSpeedChange = vi.fn();
    const onVoiceChange = vi.fn();
    const onCollapsedChange = vi.fn();
    const onToggleSettings = vi.fn();
    render(
      <StoryControls
        genreLabel="题材"
        galMode
        auto={false}
        speedIdx={0}
        voiceOn
        collapsed={false}
        onAutoChange={onAutoChange}
        onSpeedChange={onSpeedChange}
        onVoiceChange={onVoiceChange}
        onCollapsedChange={onCollapsedChange}
        settingsOpen={false}
        onToggleSettings={onToggleSettings}
      />,
    );
    fireEvent.click(screen.getByRole("button", { name: "自动播放" }));
    expect(onAutoChange).toHaveBeenCalledWith(true);
    fireEvent.click(screen.getByRole("button", { name: "打字机速度" }));
    expect(onSpeedChange).toHaveBeenCalledWith(1);
    expect(GAL_SPEED_LABELS[1]).toBe("快速");
    fireEvent.click(screen.getByRole("button", { name: "朗读" }));
    expect(onVoiceChange).toHaveBeenCalledWith(false);
    fireEvent.click(screen.getByRole("button", { name: "收起或展开文字" }));
    expect(onCollapsedChange).toHaveBeenCalledWith(true);
    fireEvent.click(screen.getByRole("button", { name: "设置与导航" }));
    expect(onToggleSettings).toHaveBeenCalledTimes(1);
  });

  it("音乐按钮复用全局 bgmPlayer 静音偏好", () => {
    const toggleSpy = vi.spyOn(bgmPlayer, "toggleMute").mockImplementation(() => true);
    render(
      <StoryControls genreLabel="题材" galMode={false} settingsOpen={false} onToggleSettings={() => {}} />,
    );
    const musicBtn = screen.getByRole("button", { name: /背景音乐/ });
    fireEvent.click(musicBtn);
    expect(toggleSpy).toHaveBeenCalledTimes(1);
  });

  it("信息铭牌与操作坞分区清晰，收起文字态挂载 is-collapsed 柔和隐退类", () => {
    const { container } = render(
      <StoryControls
        genreLabel="恐怖·惊悚"
        progressText="第 49/52 句"
        galMode
        collapsed
        settingsOpen={false}
        onToggleSettings={() => {}}
      />,
    );
    expect(container.querySelector(".v2-ctrl-plaque")?.textContent).toContain("恐怖·惊悚");
    expect(container.querySelector(".v2-ctrl-plaque")?.textContent).toContain("第 49/52 句");
    expect(container.querySelector(".v2-ctrl-dock")).toBeTruthy();
    expect(container.querySelector(".v2-story-controls")?.className).toContain("is-collapsed");
  });

  it("hidePlaque 为 true 时隐藏左侧篇章铭牌，仅保留右侧操作坞", () => {
    const { container } = render(
      <StoryControls
        hidePlaque
        genreLabel="奇幻·科幻 · 来时路"
        progressText="来时路 1/12 幕 · 第 1/157 句"
        galMode
        settingsOpen={false}
        onToggleSettings={() => {}}
      />,
    );
    expect(container.querySelector(".v2-ctrl-plaque")).toBeNull();
    expect(screen.queryByText(/来时路/)).toBeNull();
    expect(container.querySelector(".v2-ctrl-dock")).toBeTruthy();
    expect(screen.getByRole("button", { name: "自动播放" })).toBeTruthy();
    expect(screen.getByRole("button", { name: "设置与导航" })).toBeTruthy();
  });
});
