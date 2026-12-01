import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import type { BranchHistoryItem } from "../../shared/types";
import { StorySettings } from "./StorySettings";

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
