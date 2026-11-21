import type { ComponentType } from "react";
import type { MiniGameSession } from "../types";
import { MemorySequenceGame, type MemorySequenceChallenge } from "./MemorySequenceGame";

interface MiniGameHostProps {
  session: MiniGameSession;
  busy?: boolean;
  error?: string | null;
  onSubmit: (answer: { sequence: string[] }) => void;
  onContinue: () => void;
}

type GameComponentProps = {
  sessionId: string;
  challenge: MemorySequenceChallenge;
  busy?: boolean;
  onSubmit: (answer: { sequence: string[] }) => void;
};

const GAME_COMPONENTS: Record<string, ComponentType<GameComponentProps>> = {
  memory_sequence: MemorySequenceGame,
};

export function MiniGameHost({
  session,
  busy = false,
  error,
  onSubmit,
  onContinue,
}: MiniGameHostProps) {
  const Game = GAME_COMPONENTS[session.game_type];
  const challenge = session.challenge_payload as MemorySequenceChallenge;
  const committed = session.status === "committed";

  return (
    <div className="minigame-overlay" role="presentation">
      <section className="minigame-dialog" role="dialog" aria-modal="true" aria-labelledby="minigame-title">
        <div className="minigame-dialog-header">
          <span className="minigame-eyebrow">关键选择 · 过场挑战</span>
          <h2 id="minigame-title">{session.title}</h2>
        </div>

        {committed ? (
          <div className={"minigame-result " + (session.result === "passed" ? "is-passed" : "is-failed")}>
            <strong>{session.result === "passed" ? "挑战成功" : "挑战未通过"}</strong>
            <p>
              {session.result === "passed"
                ? "你守住了这组线索，故事将沿着原本选择的方向继续。"
                : "线索没有记全，故事将进入预先安排的备用分支。"}
            </p>
            <button className="minigame-primary" type="button" onClick={onContinue}>
              继续故事
            </button>
          </div>
        ) : session.status === "passed" || session.status === "failed" ? (
          <div className="minigame-result">
            <strong>挑战结果已保存</strong>
            <p>正在恢复对应剧情分支…</p>
            <button className="minigame-primary" type="button" disabled={busy} onClick={onContinue}>
              {busy ? "正在恢复…" : "继续故事"}
            </button>
          </div>
        ) : Game ? (
          <Game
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
