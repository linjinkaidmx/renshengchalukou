import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { OpeningGate } from "./OpeningGate";

afterEach(() => {
  cleanup();
  vi.useRealTimers();
});

describe("OpeningGate", () => {
  it("加载态展示古典海棠牌匾、四步里程碑与等待态按钮", () => {
    const onStart = vi.fn();
    const { container } = render(
      <OpeningGate
        ready={false}
        exiting={false}
        stage="materials_ready"
        statusMessage="素材就位，正在判断怎么用、然后落笔…"
        genreLabel="言情·温情"
        onStart={onStart}
      />,
    );

    expect(screen.getByText("第一幕 · 序章")).toBeInTheDocument();
    expect(screen.getByText("正在为你梳理第一幕正文")).toBeInTheDocument();
    expect(screen.getByText("素材就位，正在判断怎么用、然后落笔…")).toBeInTheDocument();
    expect(screen.getByText("言情·温情")).toBeInTheDocument();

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
        genreLabel="现实·克制"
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

  it("支持流式预览翻页与退场过渡状态类", () => {
    const onDraftIndexChange = vi.fn();
    const { container } = render(
      <OpeningGate
        ready
        exiting
        previewPages={["第一页正文内容。", "第二页正文内容。"]}
        draftIndex={0}
        onDraftIndexChange={onDraftIndexChange}
        onStart={vi.fn()}
      />,
    );

    expect(container.querySelector(".v2-opening-gate")).toHaveClass("is-exiting", "has-preview");
    expect(screen.getByText("第一页正文内容。")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "下一页" }));
    expect(onDraftIndexChange).toHaveBeenCalledWith(1);
    expect(screen.getByRole("button", { name: "开始你的故事" })).toBeDisabled();
  });

  it("将尚未完成的 delta 正文作为临时页展示，并标记正在生成", () => {
    render(
      <OpeningGate
        ready={false}
        exiting={false}
        stage="writing"
        previewPages={["已经完成的第一页。"]}
        liveText="正在逐字生成的第二页。"
        draftIndex={1}
        onStart={vi.fn()}
      />,
    );

    expect(screen.getByText("正在逐字生成的第二页。")).toBeInTheDocument();
    expect(screen.getByText("第 2 页 · 正在生成")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "上一页" })).toBeEnabled();
  });

  it("等待态传入 onOpenMiniGame 时展示玩一局小游戏与随机开玩入口，就绪态自动收起", () => {
    const onOpenMiniGame = vi.fn();
    const { rerender } = render(
      <OpeningGate
        ready={false}
        exiting={false}
        stage="writing"
        statusMessage="第一幕正文正在生成…"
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
