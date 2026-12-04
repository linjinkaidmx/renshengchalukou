import { afterEach, describe, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { MiniGameHost } from "./MiniGameHost";
import type { MiniGameSession } from "../../shared/types";

afterEach(cleanup);

function makeSession(overrides: Partial<MiniGameSession> = {}): MiniGameSession {
  return {
    session_id: "mg-1",
    run_id: "run-1",
    node_id: "n1",
    choice_id: "c1",
    game_type: "memory_sequence",
    title: "记住这组线索",
    status: "passed",
    challenge_payload: {},
    failure_choice_id: "c2",
    result: "passed",
    resolved_choice_id: "c1",
    next_node_id: null,
    expires_at: "2099-01-01T00:00:00Z",
    created_at: "2026-01-01T00:00:00Z",
    completed_at: null,
    ...overrides,
  };
}

describe("MiniGameHost", () => {
  it("在结算页调音时，Escape 先合起音量面板，焦点回到音量按钮", () => {
    const onContinue = vi.fn();
    render(<MiniGameHost session={makeSession({ status: "committed", result: "passed" })}
      onSubmit={vi.fn()} onContinue={onContinue} />);
    const trigger = screen.getByRole("button", { name: "调节音量" });
    fireEvent.click(trigger);
    const slider = screen.getByRole("slider", { name: "背景音乐" });
    expect(slider).toHaveFocus();
    fireEvent.keyDown(slider, { key: "Escape" });
    expect(trigger).toHaveAttribute("aria-expanded", "false");
    expect(trigger).toHaveFocus();
    expect(onContinue).not.toHaveBeenCalled();
    fireEvent.keyDown(window, { key: "Escape" });
    expect(onContinue).toHaveBeenCalledOnce();
  });

  it("shows immediate success feedback while generating the next chapter", () => {
    render(
      <MiniGameHost
        session={makeSession({ status: "passed", result: "passed" })}
        busy={true}
        onSubmit={vi.fn()}
        onContinue={vi.fn()}
      />,
    );

    expect(screen.getByText("挑战成功")).toBeInTheDocument();
    const button = screen.getByRole("button", { name: "正在推演后续剧情…" });
    expect(button).toBeDisabled();
  });

  it("allows retrying branch generation when failed or un-committed and not busy", () => {
    const onContinue = vi.fn();
    render(
      <MiniGameHost
        session={makeSession({ status: "failed", result: "failed", resolved_choice_id: "c2" })}
        busy={false}
        onSubmit={vi.fn()}
        onContinue={onContinue}
      />,
    );

    expect(screen.getByText("挑战未通过")).toBeInTheDocument();
    const button = screen.getByRole("button", { name: "重新生成后续剧情" });
    expect(button).toBeEnabled();
    fireEvent.click(button);
    expect(onContinue).toHaveBeenCalledOnce();
  });

  it("renders continue button once session is committed", () => {
    const onContinue = vi.fn();
    render(
      <MiniGameHost
        session={makeSession({ status: "committed", result: "passed", next_node_id: "n2" })}
        busy={false}
        onSubmit={vi.fn()}
        onContinue={onContinue}
      />,
    );

    const button = screen.getByRole("button", { name: "继续故事" });
    fireEvent.click(button);
    expect(onContinue).toHaveBeenCalledOnce();
  });

  it("renders fullscreen stage with story background image or genre fallback and audio controls", () => {
    const { container } = render(
      <MiniGameHost
        session={makeSession({ status: "pending", game_type: "clue_lock", title: "解开档案柜" })}
        backgroundUrl="/assets/bg-custom.png"
        storyContext="潜入档案室查验旧记录"
        onSubmit={vi.fn()}
        onContinue={vi.fn()}
      />,
    );

    expect(container.querySelector(".mg-fullscreen")).toBeInTheDocument();
    const bgEl = container.querySelector(".mg-stage-bg") as HTMLElement | null;
    expect(bgEl?.style.backgroundImage).toContain("/assets/bg-custom.png");
    expect(screen.getByText("当前抉择：潜入档案室查验旧记录")).toBeInTheDocument();

    const sfxBtn = screen.getByRole("button", { name: /音效/ });
    expect(sfxBtn).toHaveAttribute("aria-pressed", "true");
    fireEvent.click(sfxBtn);
    expect(sfxBtn).toHaveAttribute("aria-pressed", "false");

    const bgmBtn = screen.getByRole("button", { name: /配乐/ });
    expect(bgmBtn).toHaveAttribute("aria-pressed", "true");
    fireEvent.click(bgmBtn);
    expect(bgmBtn).toHaveAttribute("aria-pressed", "false");

    cleanup();
    const { container: fallbackContainer } = render(
      <MiniGameHost
        session={makeSession({ status: "pending", game_type: "timing_strike" })}
        genre="suspense"
        onSubmit={vi.fn()}
        onContinue={vi.fn()}
      />,
    );
    const fallbackBg = fallbackContainer.querySelector(".mg-stage-bg") as HTMLElement | null;
    expect(fallbackBg?.style.backgroundImage).toContain("/bg-fallback/suspense.webp");
  });

  it("renders brutalist editorial frame marks and crosshairs on both board and result views", () => {
    const { container } = render(
      <MiniGameHost
        session={makeSession({ status: "pending", game_type: "evidence_desk", title: "档案核查" })}
        onSubmit={vi.fn()}
        onContinue={vi.fn()}
      />,
    );
    expect(container.querySelector(".mg-hud-tags .mg-editorial-mark")).toBeInTheDocument();
    expect(container.querySelector(".mg-board-surface .mg-editorial-cross")).toBeInTheDocument();

    cleanup();
    const { container: resultContainer } = render(
      <MiniGameHost
        session={makeSession({ status: "passed", result: "passed" })}
        onSubmit={vi.fn()}
        onContinue={vi.fn()}
      />,
    );
    expect(resultContainer.querySelector(".mg-result-board .mg-editorial-cross")).toBeInTheDocument();
    expect(resultContainer.querySelector(".mg-result-seal")?.textContent).toBe("CLEAR");
  });
});
