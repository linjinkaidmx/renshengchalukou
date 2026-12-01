import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { OpeningGate } from "./OpeningGate";

afterEach(() => {
  cleanup();
  vi.useRealTimers();
});

describe("OpeningGate", () => {
  it("加载态展示清楚的准备进度，不暴露题材或后端原始消息", () => {
    const onStart = vi.fn();
    const { container } = render(
      <OpeningGate
        ready={false}
        exiting={false}
        stage="materials_ready"
        onStart={onStart}
      />,
    );

    expect(screen.getByText("第一幕 · 序章")).toBeInTheDocument();
    expect(screen.getByText("正在为你准备第一幕")).toBeInTheDocument();
    expect(screen.getByText("正在编织第一幕…")).toBeInTheDocument();
    expect(screen.queryByText(/言情|温情|素材就位/)).not.toBeInTheDocument();

    const steps = container.querySelectorAll(".v2-gate-step");
    expect(steps).toHaveLength(4);
    expect(Array.from(container.querySelector(".v2-gate-milestones")?.children ?? [])
      .every((child) => child.tagName === "LI")).toBe(true);
    expect(steps[0]).toHaveClass("is-done");
    expect(steps[1]).toHaveClass("is-done");
    expect(steps[2]).toHaveClass("is-active");
    expect(steps[3]).not.toHaveClass("is-done");

    const cta = screen.getByRole("button", { name: "开始你的故事" });
    expect(cta).toBeDisabled();
    expect(cta).toHaveClass("is-waiting");
    fireEvent.click(cta);
    expect(onStart).not.toHaveBeenCalled();
  });

  it("就绪态点亮全部里程碑并解锁墨玉主按钮，点击触发启程与涟漪", () => {
    const onStart = vi.fn();
    const { container } = render(
      <OpeningGate
        ready
        exiting={false}
        stage="ready"
        onStart={onStart}
      />,
    );

    expect(screen.getByText("第一幕 · 已就绪")).toBeInTheDocument();
    expect(screen.getByText("山路已开，静候启程")).toBeInTheDocument();
    expect(container.querySelectorAll(".v2-gate-step.is-done")).toHaveLength(4);

    const cta = screen.getByRole("button", { name: "开始你的故事" });
    expect(cta).toBeEnabled();
    expect(cta).toHaveClass("is-ready");

    fireEvent.click(cta, { clientX: 120, clientY: 24 });
    expect(onStart).toHaveBeenCalledTimes(1);
    expect(container.querySelector(".v2-gate-cta__ripple")).not.toBeNull();
  });

  it("退场时不渲染任何未完成的故事正文", () => {
    const { container } = render(
      <OpeningGate
        ready
        exiting
        onStart={vi.fn()}
      />,
    );

    expect(container.querySelector(".v2-opening-gate")).toHaveClass("is-exiting");
    expect(container.querySelector(".v2-opening-gate")).not.toHaveClass("has-preview");
    expect(screen.queryByText(/第一页正文|第二页正文/)).not.toBeInTheDocument();
    expect(screen.getByRole("button", { name: "开始你的故事" })).toBeDisabled();
  });

  it("写作阶段只显示固定的中性状态，不显示 delta 或已生成页数", () => {
    render(
      <OpeningGate
        ready={false}
        exiting={false}
        stage="writing"
        onStart={vi.fn()}
      />,
    );

    expect(screen.getByText("正在编织第一幕…")).toBeInTheDocument();
    expect(screen.queryByText(/已经完成的第一页|正在逐字生成|已生成 \d+ 页/)).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "上一页" })).not.toBeInTheDocument();
  });

  it("等待态传入 onOpenMiniGame 时展示玩一局小游戏与随机开玩入口，就绪态自动收起", () => {
    const onOpenMiniGame = vi.fn();
    const { rerender } = render(
      <OpeningGate
        ready={false}
        exiting={false}
        stage="writing"
        onStart={vi.fn()}
        onOpenMiniGame={onOpenMiniGame}
      />,
    );

    fireEvent.click(screen.getByRole("button", { name: /玩一局小游戏/ }));
    expect(onOpenMiniGame).toHaveBeenCalledWith("picker");

    fireEvent.click(screen.getByRole("button", { name: /随机开玩/ }));
    expect(onOpenMiniGame).toHaveBeenCalledWith("random");

    rerender(
      <OpeningGate
        ready
        exiting={false}
        stage="ready"
        onStart={vi.fn()}
        onOpenMiniGame={onOpenMiniGame}
      />,
    );
    expect(screen.queryByRole("button", { name: /玩一局小游戏/ })).not.toBeInTheDocument();
  });

  it("卸载时清理尚未结束的启程涟漪定时器", () => {
    vi.useFakeTimers();
    const { unmount } = render(
      <OpeningGate ready exiting={false} onStart={vi.fn()} />,
    );

    fireEvent.click(screen.getByRole("button", { name: "开始你的故事" }));
    expect(vi.getTimerCount()).toBe(1);
    unmount();
    expect(vi.getTimerCount()).toBe(0);
  });
});
