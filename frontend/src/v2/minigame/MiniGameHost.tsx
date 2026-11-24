import { useEffect, type ComponentType } from "react";
import type { MiniGameSession } from "../types";
import { ClueLockGame } from "./ClueLockGame";
import { CrossroadRouteGame } from "./CrossroadRouteGame";
import { MemorySequenceGame } from "./MemorySequenceGame";
import { MinefieldScanGame } from "./MinefieldScanGame";
import { StroopCalmGame } from "./StroopCalmGame";
import { TimingStrikeGame } from "./TimingStrikeGame";

interface MiniGameHostProps {
  session: MiniGameSession;
  busy?: boolean;
  error?: string | null;
  eyebrow?: string;
  continueLabel?: string;
  onReplay?: () => void;
  onSubmit: (answer: Record<string, unknown>) => void;
  onContinue: () => void;
}

type GameComponentProps = {
  sessionId: string;
  challenge: Record<string, unknown>;
  busy?: boolean;
  onSubmit: (answer: Record<string, unknown>) => void;
};

const GAME_COMPONENTS: Record<string, ComponentType<GameComponentProps>> = {
  memory_sequence: MemorySequenceGame,
  timing_strike: TimingStrikeGame,
  minefield_scan: MinefieldScanGame,
  stroop_calm: StroopCalmGame,
  clue_lock: ClueLockGame,
  crossroad_route: CrossroadRouteGame,
};

const DEFAULT_RESULT_COPY = {
  passed: "你守住了这次关键节点，故事将沿着原本选择的方向继续。",
  failed: "这一次没能过关，故事将进入预先安排的备用分支。",
};

const RESULT_COPY: Record<string, { passed: string; failed: string }> = {
  memory_sequence: {
    passed: "你守住了这组线索，故事将沿着原本选择的方向继续。",
    failed: "线索没有记全，故事将进入预先安排的备用分支。",
  },
  timing_strike: {
    passed: "你精准抓住了最佳时机，顺利按原计划切入后续选择。",
    failed: "节拍稍有偏差，局面迫使你转入备用分支。",
  },
  minefield_scan: {
    passed: "你识破了所有暗雷隐患，避开陷阱继续推进当前路线。",
    failed: "暗雷位置未能完全排查，故事将转入备用分支。",
  },
  stroop_calm: {
    passed: "你在干扰下稳住了心态，得以沿原定选择坚定前行。",
    failed: "节奏被干扰打乱，故事将切入较为稳妥的备用分支。",
  },
  clue_lock: {
    passed: "密码锁应声解开，隐藏的道路为你敞开。",
    failed: "密码未能解开，故事将沿着备用分支继续发展。",
  },
  crossroad_route: {
    passed: "眼前的岔路已彻底打通，你顺利走向既定破局方向。",
    failed: "通路尚未接通，故事将切入预先安排的备用分支。",
  },
};

export function MiniGameHost({
  session,
  busy = false,
  error,
  eyebrow = "关键选择 · 过场挑战",
  continueLabel = "继续故事",
  onReplay,
  onSubmit,
  onContinue,
}: MiniGameHostProps) {
  const Game = GAME_COMPONENTS[session.game_type];
  const challenge = (session.challenge_payload ?? {}) as Record<string, unknown>;
  const committed = session.status === "committed";
  const hasResult = committed || session.status === "passed" || session.status === "failed";
  const isPassed =
    session.result === "passed" || (session.result == null && session.status === "passed");
  const resultCopy = RESULT_COPY[session.game_type] ?? DEFAULT_RESULT_COPY;

  useEffect(() => {
    if (!committed || busy) return;
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key === "Escape") {
        event.preventDefault();
        onContinue();
      }
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [committed, busy, onContinue]);

  return (
    <div className="minigame-overlay" role="presentation">
      <section className="minigame-dialog" role="dialog" aria-modal="true" aria-labelledby="minigame-title">
        <div className="minigame-dialog-header">
          <span className="minigame-eyebrow">{eyebrow}</span>
          <h2 id="minigame-title">{session.title}</h2>
        </div>

        {hasResult ? (
          <div className={"minigame-result " + (isPassed ? "is-passed" : "is-failed")}>
            <strong>{isPassed ? "挑战成功" : "挑战未通过"}</strong>
            <p>{isPassed ? resultCopy.passed : resultCopy.failed}</p>
            <div className="minigame-actions">
              {committed && onReplay ? (
                <button
                  className="minigame-secondary"
                  type="button"
                  disabled={busy}
                  onClick={onReplay}
                >
                  换一题再试
                </button>
              ) : null}
              <button
                className="minigame-primary"
                type="button"
                disabled={busy}
                onClick={onContinue}
              >
                {committed
                  ? continueLabel
                  : busy
                    ? "正在推演后续剧情…"
                    : "重新生成后续剧情"}
              </button>
            </div>
          </div>
        ) : Game ? (
          <Game
            key={session.session_id}
            sessionId={session.session_id}
            challenge={challenge}
            busy={busy}
            onSubmit={onSubmit}
          />
        ) : (
          <div className="minigame-result is-failed">
            <strong>暂不支持此小游戏</strong>
            <p>这个挑战类型尚未加载，故事不会被卡住。</p>
            <button className="minigame-primary" type="button" onClick={onContinue}>
              返回故事
            </button>
          </div>
        )}

        {error ? <p className="minigame-error" role="alert">{error}</p> : null}
      </section>
    </div>
  );
}
