import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { act, cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { EvidenceDeskGame } from "./EvidenceDeskGame";
import { DinoRunnerGame } from "./DinoRunnerGame";
import { BulletDodgeGame } from "./BulletDodgeGame";
import { GoldGrappleGame } from "./GoldGrappleGame";
import { StealthSlideGame } from "./StealthSlideGame";
import { RhythmLanesGame } from "./RhythmLanesGame";
import { MiniGamePlayPage } from "./MiniGamePlayPage";
import { v2Api } from "../../shared/api";
import type { MiniGameSession, StoryNode } from "../../shared/types";

const mockApplyCommittedNode = vi.fn().mockResolvedValue(undefined);
let mockRunState: Record<string, unknown> | null = { run_id: "run-1" };

vi.mock("../story/store", () => ({
  useV2Store: () => ({
    run: mockRunState,
    applyCommittedNode: mockApplyCommittedNode,
  }),
}));

beforeEach(() => {
  mockApplyCommittedNode.mockClear();
  mockRunState = { run_id: "run-1" };
  vi.spyOn(HTMLCanvasElement.prototype, "getContext").mockImplementation(() => null);
});

afterEach(() => {
  cleanup();
  vi.useRealTimers();
  vi.restoreAllMocks();
});

describe("6 flagship minigame components", () => {
  it("EvidenceDeskGame explains the file-check task clearly and verifies 3 files", () => {
    vi.useFakeTimers();
    const onSubmit = vi.fn();
    render(
      <EvidenceDeskGame
        sessionId="evd-1"
        challenge={{
          time_limit_ms: 50000,
          context_note: "限时 50 秒核对 3 份文件。发现错误，先点选错误项再驳回；全部一致，就选择通过。",
          docs: [
            {
              doc_id: "d1",
              doc_type: "资料调阅单",
              title: "项目资料与费用核对",
              stamp_code: "DOC-407B",
              reference: [{ label: "登记人", value: "温知许" }],
              fields: [
                { key: "person", label: "经办人", value: "温知徐" },
                { key: "code", label: "工牌编号", value: "B-0381" },
              ],
              rules: ["姓名和编号必须与右侧正确记录完全一致。"],
            },
            {
              doc_id: "d2",
              doc_type: "值班登记单",
              title: "库房出入与器材清点",
              stamp_code: "SEC-119A",
              reference: [{ label: "编号", value: "B-0381" }],
              fields: [{ key: "code", label: "工牌编号", value: "B-0381" }],
              rules: ["姓名和编号必须与右侧正确记录完全一致。"],
            },
            {
              doc_id: "d3",
              doc_type: "差旅报销单",
              title: "差旅费用与行程核对",
              stamp_code: "FIN-8824",
              reference: [{ label: "核准金额", value: "¥5,000" }],
              fields: [{ key: "math", label: "费用计算", value: "¥1,250 × 4项 = 合计 ¥5,400" }],
              rules: ["单价 × 数量必须等于合计金额。"],
            },
          ],
        }}
        onSubmit={onSubmit}
      />,
    );

    expect(screen.getByText("正确记录（对照）")).toBeInTheDocument();
    expect(screen.getByText("温知许")).toBeInTheDocument();

    // 不圈疑点直接驳回会提示错误
    fireEvent.click(screen.getByRole("button", { name: /驳回文件/ }));
    expect(screen.getByRole("alert")).toHaveTextContent("请先点选你认为有问题的内容");

    fireEvent.click(screen.getByRole("button", { name: /经办人/ }));
    fireEvent.click(screen.getByRole("button", { name: /驳回文件/ }));
    act(() => {
      vi.advanceTimersByTime(600);
    });

    fireEvent.click(screen.getByRole("button", { name: /通过文件/ }));
    act(() => {
      vi.advanceTimersByTime(600);
    });

    fireEvent.click(screen.getByRole("button", { name: /费用计算/ }));
    fireEvent.click(screen.getByRole("button", { name: /驳回文件/ }));
    act(() => {
      vi.advanceTimersByTime(600);
    });

    expect(onSubmit).toHaveBeenCalledWith({
      decisions: [
        { verdict: "reject", flaw_key: "person" },
        { verdict: "approve", flaw_key: null },
        { verdict: "reject", flaw_key: "math" },
      ],
    });
  });

  it("DinoRunnerGame renders jump/duck mechanical controls and skips cleanly", () => {
    const onSubmit = vi.fn();
    render(
      <DinoRunnerGame
        sessionId="dino-1"
        challenge={{
          seed: 123456,
          duration_ms: 18000,
          target_distance: 420,
          max_hits: 1,
          theme_label: "街头突围",
        }}
        onSubmit={onSubmit}
      />,
    );

    expect(screen.getByRole("button", { name: /跳跃越障/ })).toBeEnabled();
    expect(screen.getByRole("button", { name: /低姿下蹲/ })).toBeEnabled();
    fireEvent.click(screen.getByRole("button", { name: "跳过挑战" }));
    expect(onSubmit).toHaveBeenCalledWith({
      distance: 0,
      survived_ms: 0,
      hits: 0,
      jumps: 0,
      ducks: 0,
      events: [],
    });
  });

  it("BulletDodgeGame allows skipping cleanly with empty trajectory", () => {
    const onSubmit = vi.fn();
    render(
      <BulletDodgeGame
        sessionId="bd-1"
        challenge={{ duration_ms: 12000, max_hits: 2, seed: 123456 }}
        onSubmit={onSubmit}
      />,
    );
    fireEvent.click(screen.getByRole("button", { name: /放弃突围/ }));
    expect(onSubmit).toHaveBeenCalledWith({
      survived_ms: 0,
      hits: 0,
      grazes: 0,
      shards: 0,
      trajectory: [],
    });
  });

  it("GoldGrappleGame skips cleanly and exposes launch button", () => {
    const onSubmit = vi.fn();
    render(
      <GoldGrappleGame
        sessionId="gg-1"
        challenge={{
          duration_ms: 28000,
          target_score: 720,
          items: [{ id: "itm-0", kind: "gem", label: "密钥微光", x: 0.5, y: 0.6, radius: 0.04, value: 340, weight: 1.1 }],
        }}
        onSubmit={onSubmit}
      />,
    );
    expect(screen.getByRole("button", { name: /发射抓钩/ })).toBeEnabled();
    fireEvent.click(screen.getByRole("button", { name: "跳过挑战" }));
    expect(onSubmit).toHaveBeenCalledWith({ caught_ids: [], elapsed_ms: 0 });
  });

  it("StealthSlideGame slides, grabs key, and exits grid to auto-submit moves", () => {
    vi.useFakeTimers();
    const onSubmit = vi.fn();
    render(
      <StealthSlideGame
        sessionId="ss-1"
        challenge={{
          size: 5,
          max_steps: 5,
          par_steps: 2,
          start: [4, 0],
          key_pos: [0, 0],
          exit_pos: [0, 4],
          walls: [],
          sensors: [],
        }}
        onSubmit={onSubmit}
      />,
    );

    fireEvent.click(screen.getByRole("button", { name: "向上滑行" }));
    expect(screen.getByText(/门禁卡已获取/)).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "向右滑行" }));
    act(() => {
      vi.advanceTimersByTime(300);
    });
    expect(onSubmit).toHaveBeenCalledWith({ moves: ["U", "R"] });
  });

  it("RhythmLanesGame renders 4 arcade pads and supports skip", () => {
    const onSubmit = vi.fn();
    render(
      <RhythmLanesGame
        sessionId="rl-1"
        challenge={{
          bpm: 120,
          duration_ms: 15000,
          notes: [{ id: "n-0", lane: 0, time_ms: 2000 }],
        }}
        onSubmit={onSubmit}
      />,
    );
    for (const lbl of ["D", "F", "J", "K"]) {
      expect(screen.getByRole("button", { name: lbl })).toBeInTheDocument();
    }
    fireEvent.click(screen.getByRole("button", { name: "跳过挑战" }));
    expect(onSubmit).toHaveBeenCalledWith({ hits: [] });
  });
});

describe("MiniGamePlayPage standalone routing loop", () => {
  it("completes a story minigame on its standalone page and jumps back to /v2/story/:runId", async () => {
    const pendingSession: MiniGameSession = {
      session_id: "mg-sess-1",
      run_id: "run-1",
      node_id: "node-1",
      choice_id: "c1",
      game_type: "clue_lock",
      title: "解开线索密码锁",
      status: "pending",
      challenge_payload: {
        digits: 3,
        clues: [{ code: "123", exact: 1, misplaced: 0 }],
      },
      failure_choice_id: "c2",
      result: null,
      resolved_choice_id: null,
      next_node_id: null,
      expires_at: "2099-01-01T00:00:00Z",
      created_at: "2026-01-01T00:00:00Z",
      completed_at: null,
    };
    const nextNode = { node_id: "node-2", narrative: "密码解开了。" } as unknown as StoryNode;

    vi.spyOn(v2Api, "getMinigameSession").mockResolvedValue({ session: pendingSession });
    vi.spyOn(v2Api, "completeMinigame")
      .mockResolvedValueOnce({
        session: { ...pendingSession, status: "passed", result: "passed" },
        result: "passed",
        resolved_choice_id: "c1",
        node: null,
        status: "running",
        completed: false,
        ending: null,
      })
      .mockResolvedValueOnce({
        session: { ...pendingSession, status: "committed", result: "passed", next_node_id: "node-2" },
        result: "passed",
        resolved_choice_id: "c1",
        node: nextNode,
        status: "running",
        completed: false,
        ending: null,
      });

    window.localStorage.setItem(
      "lks-v2-minigame:run-1",
      JSON.stringify({ sessionId: "mg-sess-1", storyContext: "打开档案柜" }),
    );

    render(
      <MemoryRouter initialEntries={["/v2/story/run-1/minigame/clue_lock/mg-sess-1"]}>
        <Routes>
          <Route path="/v2/story/:runId/minigame/:gameType/:sessionId" element={<MiniGamePlayPage />} />
          <Route path="/v2/story/:runId" element={<div>原对话页面-run-1</div>} />
        </Routes>
      </MemoryRouter>,
    );

    expect(await screen.findByText("解开线索密码锁")).toBeInTheDocument();
    expect(screen.getByText(/打开档案柜/)).toBeInTheDocument();

    fireEvent.keyDown(window, { key: "0" });
    fireEvent.keyDown(window, { key: "4" });
    fireEvent.keyDown(window, { key: "2" });
    fireEvent.click(screen.getByRole("button", { name: "解锁确认" }));
    const backBtn = await screen.findByRole("button", { name: "回到原对话继续剧情" });
    await waitFor(() => expect(backBtn).toBeEnabled());

    fireEvent.click(backBtn);
    await waitFor(() => expect(screen.getByText("原对话页面-run-1")).toBeInTheDocument());
    expect(mockApplyCommittedNode).toHaveBeenCalledWith("run-1", nextNode);
    expect(window.localStorage.getItem("lks-v2-minigame:run-1")).toBeNull();
  });

  it("runs dino_runner playground preview on standalone route and navigates back to /v2/minigames", async () => {
    const previewSession: MiniGameSession = {
      session_id: "mg-prev-1",
      run_id: "preview",
      node_id: "preview",
      choice_id: "dino_runner",
      game_type: "dino_runner",
      title: "极速小恐龙快跑 · 横版试玩",
      status: "pending",
      challenge_payload: {
        seed: 999111,
        duration_ms: 18000,
        target_distance: 420,
        max_hits: 1,
        theme_label: "街头突围",
      },
      failure_choice_id: "preview-fallback",
      result: null,
      resolved_choice_id: null,
      next_node_id: null,
      expires_at: "2099-01-01T00:00:00Z",
      created_at: "2026-01-01T00:00:00Z",
      completed_at: null,
    };

    vi.spyOn(v2Api, "startMinigamePreview").mockResolvedValue({ session: previewSession });
    vi.spyOn(v2Api, "submitMinigamePreview").mockResolvedValue({
      session: { ...previewSession, status: "committed", result: "failed" },
    });

    render(
      <MemoryRouter initialEntries={["/v2/minigames/dino_runner"]}>
        <Routes>
          <Route path="/v2/minigames/:gameType" element={<MiniGamePlayPage />} />
          <Route path="/v2/minigames" element={<div>小游戏实验室列表页</div>} />
        </Routes>
      </MemoryRouter>,
    );

    expect(await screen.findByText("极速小恐龙快跑 · 横版试玩")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "← 返回实验室" }));
    expect(await screen.findByText("小游戏实验室列表页")).toBeInTheDocument();
  });
});
