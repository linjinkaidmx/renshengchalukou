import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import type { BranchHistoryItem } from "../../shared/types";
import { StorySettings } from "./StorySettings";
import { effectsVolume, musicVolume, voiceVolume } from "../music/audioLevels";
import * as typingSound from "../music/typingSound";

afterEach(cleanup);

function historyItem(nodeId: string, depth: number, isCurrent = false): BranchHistoryItem {
  return {
    node_id: nodeId,
    depth,
    stage_kind: "development",
    chosen_from_label: depth > 0 ? "继续调查" : "",
    is_custom_choice: false,
    is_ending: false,
    is_current: isCurrent,
    time_marker: "",
    summary: `第${depth + 1}幕概括`,
    narrative: "",
    pages: [],
    choices: [],
    next_chosen_label: "选了A",
    next_choice_id: "c1",
  };
}

const baseProps = {
  open: true,
  onClose: vi.fn(),
  canRewindPrev: true,
  busy: false,
  history: [historyItem("n1", 0), historyItem("n2", 1, true)],
  currentNodeId: "n2",
  reviewNodeId: null,
  minigamesEnabled: true,
  onToggleMinigames: vi.fn(),
  onHome: vi.fn(),
  onTree: vi.fn(),
  onLedger: vi.fn(),
  onRewind: vi.fn(),
  onSelectReview: vi.fn(),
};

describe("StorySettings", () => {
  it("手指从滑轨上下滑时只滚动抽屉，点按并松手才改变音量", () => {
    render(<StorySettings {...baseProps} />);
    const slider = screen.getByRole("slider", { name: "背景音乐" });
    const start = { pointerType: "touch", isPrimary: true, pointerId: 1, button: 0, clientX: 50, clientY: 100 };
    try {
      fireEvent.pointerDown(slider, start);
      fireEvent.input(slider, { target: { value: "20" } });
      fireEvent.pointerMove(slider, { ...start, clientY: 80 });
      fireEvent.pointerCancel(slider, start);
      expect(musicVolume.get()).toBe(65);
      fireEvent.pointerDown(slider, start);
      fireEvent.input(slider, { target: { value: "20" } });
      expect(musicVolume.get()).toBe(65);
      fireEvent.pointerUp(slider, start);
      expect(musicVolume.get()).toBe(20);
      expect(localStorage.getItem("lks-bgm-volume")).toBe("20");
    } finally {
      cleanup();
      musicVolume.set(65);
    }
  });

  it("拖动和长按期间实时更新，松手或中断时保存，只有主动松手试听一次", () => {
    const preview = vi.spyOn(typingSound, "playProloguePageTurn").mockImplementation(() => {});
    const { getByRole } = render(<StorySettings {...baseProps} />);
    const slider = getByRole("slider", { name: "交互音效" });
    try {
      fireEvent.keyDown(slider, { key: "ArrowLeft" });
      fireEvent.input(slider, { target: { value: "51" } });
      expect(effectsVolume.get()).toBe(51);
      expect(localStorage.getItem("lks-effects-volume")).not.toBe("51");
      fireEvent.keyDown(slider, { key: "ArrowLeft", repeat: true });
      fireEvent.input(slider, { target: { value: "49" } });
      expect(preview).not.toHaveBeenCalled();
      fireEvent.keyUp(slider, { key: "ArrowLeft" });
      expect(localStorage.getItem("lks-effects-volume")).toBe("49");
      expect(preview).toHaveBeenCalledOnce();

      fireEvent.keyDown(slider, { key: "ArrowRight" });
      fireEvent.input(slider, { target: { value: "57" } });
      fireEvent(window, new Event("pagehide"));
      expect(localStorage.getItem("lks-effects-volume")).toBe("57");
      expect(preview).toHaveBeenCalledOnce();
    } finally {
      cleanup();
      effectsVolume.set(60);
      preview.mockRestore();
    }
  });

  it("拖动时独立更新音乐、配音和交互音效，关闭并重开后保留数值", () => {
    const { rerender } = render(<StorySettings {...baseProps} />);
    const slider = (name: string) => screen.getByRole("slider", { name }) as HTMLInputElement;
    try {
      fireEvent.input(slider("背景音乐"), { target: { value: "32" } });
      fireEvent.input(slider("人物配音"), { target: { value: "81" } });
      fireEvent.input(slider("交互音效"), { target: { value: "0" } });
      expect([musicVolume.get(), voiceVolume.get(), effectsVolume.get()]).toEqual([32, 81, 0]);
      rerender(<StorySettings {...baseProps} open={false} />);
      rerender(<StorySettings {...baseProps} />);
      expect(slider("背景音乐").value).toBe("32");
      expect(slider("人物配音").value).toBe("81");
      expect(slider("交互音效")).toHaveAttribute("aria-valuetext", "静音");
    } finally {
      cleanup();
      musicVolume.set(65);
      voiceVolume.set(100);
      effectsVolume.set(60);
    }
  });

  it("关闭时不渲染任何内容", () => {
    const { container } = render(<StorySettings {...baseProps} open={false} />);
    expect(container.firstChild).toBeNull();
  });

  it("含导航入口、小游戏开关与分支历程列表", () => {
    render(<StorySettings {...baseProps} />);
    expect(screen.getByRole("heading", { name: "设置与导航" })).toBeTruthy();
    expect(screen.getByRole("button", { name: "← 首页" })).toBeTruthy();
    expect(screen.getByRole("button", { name: "分支地图" })).toBeTruthy();
    expect(screen.getByRole("button", { name: "故事账本" })).toBeTruthy();
    expect(screen.getByRole("button", { name: "↩ 回退上一分支" })).toBeTruthy();
    expect(screen.getByRole("switch").getAttribute("aria-checked")).toBe("true");
    expect(screen.getByText("分支历程（2 幕）")).toBeTruthy();
    expect(screen.getByText("📖 回看这一幕")).toBeTruthy();
  });

  it("点击导航与回看回调正确，切换小游戏开关传出相反值", () => {
    const onClose = vi.fn();
    const onToggleMinigames = vi.fn();
    const onSelectReview = vi.fn();
    const onRewind = vi.fn();
    render(
      <StorySettings
        {...baseProps}
        onClose={onClose}
        onToggleMinigames={onToggleMinigames}
        onSelectReview={onSelectReview}
        onRewind={onRewind}
      />,
    );
    fireEvent.click(screen.getByRole("button", { name: "分支地图" }));
    expect(baseProps.onTree).toHaveBeenCalledTimes(1);
    fireEvent.click(screen.getByRole("switch"));
    expect(onToggleMinigames).toHaveBeenCalledWith(false);
    fireEvent.click(screen.getByText("📖 回看这一幕"));
    expect(onSelectReview).toHaveBeenCalledWith("n1");
    expect(onClose).toHaveBeenCalled();
    fireEvent.click(screen.getByRole("button", { name: "↩ 回退上一分支" }));
    expect(onRewind).toHaveBeenCalledTimes(1);
  });

  it("Escape 关闭抽屉", () => {
    const onClose = vi.fn();
    render(<StorySettings {...baseProps} onClose={onClose} />);
    fireEvent.keyDown(window, { key: "Escape" });
    expect(onClose).toHaveBeenCalledTimes(1);
  });

  it("切换字幕字号会立即更新 --gal-font-scale 并持久化偏好", () => {
    window.localStorage.clear();
    render(<StorySettings {...baseProps} />);
    const largeBtn = screen.getByRole("button", { name: "舒朗" });
    fireEvent.click(largeBtn);
    expect(largeBtn.getAttribute("aria-pressed")).toBe("true");
    expect(document.documentElement.style.getPropertyValue("--gal-font-scale")).toBe("1.14");
    expect(window.localStorage.getItem("lks-v2-gal-font-scale")).toBe("lg");
    window.localStorage.clear();
  });
});
