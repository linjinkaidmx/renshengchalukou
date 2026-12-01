import { afterEach, describe, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { ClueLockGame } from "./ClueLockGame";
import { CrossroadRouteGame } from "./CrossroadRouteGame";
import { computeConnectedRoute } from "./routeUtils";
import { MinefieldScanGame } from "./MinefieldScanGame";
import { MiniGameHost } from "./MiniGameHost";
import { StroopCalmGame } from "./StroopCalmGame";
import { TimingStrikeGame } from "./TimingStrikeGame";
import type { MiniGameSession } from "../../shared/types";

afterEach(() => {
  cleanup();
  vi.useRealTimers();
});

function makePendingSession(gameType: string, challenge_payload: Record<string, unknown>): MiniGameSession {
  return {
    session_id: `mg-${gameType}`,
    run_id: "preview",
    node_id: "preview",
    choice_id: gameType,
    game_type: gameType,
    title: `测试-${gameType}`,
    status: "pending",
    challenge_payload,
    failure_choice_id: "fallback",
    result: null,
    resolved_choice_id: null,
    next_node_id: null,
    expires_at: "2099-01-01T00:00:00Z",
    created_at: "2026-01-01T00:00:00Z",
    completed_at: null,
  };
}

describe("5 new minigames", () => {
  it("TimingStrikeGame locks across all rounds and submits positions array", () => {
    const onSubmit = vi.fn();
    render(
      <TimingStrikeGame
        sessionId="ts-1"
        challenge={{
          required_hits: 2,
          rounds: [
            { index: 0, window_start: 0.2, window_end: 0.45, half_period_ms: 1400, phase_offset: 0.1 },
            { index: 1, window_start: 0.5, window_end: 0.7, half_period_ms: 1200, phase_offset: 0.2 },
          ],
        }}
        onSubmit={onSubmit}
      />,
    );

    fireEvent.click(screen.getByRole("button", { name: "锁定此刻（第 1/2 轮）" }));
    fireEvent.click(screen.getByRole("button", { name: "锁定最后一拍" }));
    expect(onSubmit).toHaveBeenCalledTimes(1);
    expect(onSubmit.mock.calls[0][0].positions).toHaveLength(2);
  });

  it("MinefieldScanGame toggles flags on unknown cells and submits flagged coords", () => {
    const onSubmit = vi.fn();
    render(
      <MinefieldScanGame
        sessionId="ms-1"
        challenge={{
          rows: 4,
          cols: 4,
          mine_count: 2,
          cells: [
            { r: 0, c: 0, revealed: false, clue: null },
            { r: 0, c: 1, revealed: true, clue: 2 },
            { r: 0, c: 2, revealed: false, clue: null },
            { r: 0, c: 3, revealed: true, clue: 1 },
          ],
        }}
        onSubmit={onSubmit}
      />,
    );

    const submitBtn = screen.getByRole("button", { name: "确认排雷" });
    expect(submitBtn).toBeDisabled();

    fireEvent.click(screen.getByRole("button", { name: "第 1 行第 1 列，未知格，点击标雷" }));
    fireEvent.click(screen.getByRole("button", { name: "第 1 行第 3 列，未知格，点击标雷" }));
    expect(submitBtn).toBeEnabled();
    fireEvent.click(submitBtn);
    expect(onSubmit).toHaveBeenCalledWith({ flagged: ["0,0", "0,2"] });
  });

  it("StroopCalmGame steps through rounds and submits selected color keys", () => {
    const onSubmit = vi.fn();
    render(
      <StroopCalmGame
        sessionId="sc-1"
        challenge={{
          required_correct: 2,
          round_ms: 4000,
          rounds: [
            { index: 0, rule: "ink", word_label: "红", ink_color: "#2563eb" },
            { index: 1, rule: "word", word_label: "绿", ink_color: "#dc2626" },
          ],
          options: [
            { key: "blue", label: "蓝", color: "#2563eb" },
            { key: "red", label: "红", color: "#dc2626" },
            { key: "green", label: "绿", color: "#059669" },
            { key: "amber", label: "黄", color: "#d97706" },
          ],
        }}
        onSubmit={onSubmit}
      />,
    );

    expect(screen.getByText("本轮规则：按【字体颜色】选择")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: /蓝/ }));
    expect(screen.getByText("本轮规则：按【文字含义】选择")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: /绿/ }));
    expect(onSubmit).toHaveBeenCalledWith({ answers: ["blue", "green"] });
  });

  it("ClueLockGame accepts dial/keyboard digits and submits code", () => {
    const onSubmit = vi.fn();
    render(
      <ClueLockGame
        sessionId="cl-1"
        challenge={{
          digits: 3,
          clues: [
            { code: "682", exact: 1, misplaced: 0 },
            { code: "738", exact: 0, misplaced: 0 },
          ],
        }}
        onSubmit={onSubmit}
      />,
    );

    expect(screen.getByText("1 位数字与位置都对")).toBeInTheDocument();
    expect(screen.getByText("全部数字均不出现")).toBeInTheDocument();

    fireEvent.keyDown(window, { key: "0" });
    fireEvent.keyDown(window, { key: "4" });
    fireEvent.keyDown(window, { key: "2" });
    fireEvent.click(screen.getByRole("button", { name: "解锁确认" }));
    expect(onSubmit).toHaveBeenCalledWith({ code: "042" });
  });

  it("CrossroadRouteGame computes connectivity accurately and submits rotated grid", () => {
    const routeKinds = [
      "straight", "straight", "corner",
      "straight", "corner", "straight",
      "corner", "straight", "corner",
    ];
    const solved = computeConnectedRoute(3, routeKinds, [1, 1, 2, 0, 0, 0, 0, 0, 0]);
    expect(solved.connected).toBe(true);
    expect(solved.energized.has(0) && solved.energized.has(8)).toBe(true);

    const broken = computeConnectedRoute(3, routeKinds, [0, 1, 2, 0, 0, 0, 0, 0, 0]);
    expect(broken.connected).toBe(false);

    const onSubmit = vi.fn();
    render(
      <CrossroadRouteGame
        sessionId="cr-1"
        challenge={{
          size: 3,
          tiles: routeKinds.map((kind, idx) => ({
            r: Math.floor(idx / 3),
            c: idx % 3,
            kind,
            rotation: 0,
          })),
        }}
        onSubmit={onSubmit}
      />,
    );

    const tile = screen.getByRole("button", { name: "第 1 行第 1 列路段，当前角度 0 度" });
    fireEvent.click(tile);
    expect(
      screen.getByRole("button", { name: "第 1 行第 1 列路段，当前角度 90 度" }),
    ).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: "提交当前路线" }));
    expect(onSubmit).toHaveBeenCalledWith({ rotations: [1, 0, 0, 0, 0, 0, 0, 0, 0] });
  });

  it("MiniGameHost renders all registered new minigames and optional replay button", () => {
    const onReplay = vi.fn();
    render(
      <MiniGameHost
        session={makePendingSession("clue_lock", {
          digits: 3,
          clues: [{ code: "123", exact: 1, misplaced: 0 }],
        })}
        onSubmit={vi.fn()}
        onContinue={vi.fn()}
      />,
    );
    expect(screen.queryByText("暂不支持此小游戏")).not.toBeInTheDocument();
    expect(screen.getByRole("button", { name: "解锁确认" })).toBeInTheDocument();

    cleanup();
    render(
      <MiniGameHost
        session={{
          ...makePendingSession("crossroad_route", {}),
          status: "committed",
          result: "passed",
        }}
        continueLabel="返回实验室"
        onReplay={onReplay}
        onSubmit={vi.fn()}
        onContinue={vi.fn()}
      />,
    );
    fireEvent.click(screen.getByRole("button", { name: "换一题再试" }));
    expect(onReplay).toHaveBeenCalledOnce();
    expect(screen.getByRole("button", { name: "返回实验室" })).toBeInTheDocument();
  });
});
