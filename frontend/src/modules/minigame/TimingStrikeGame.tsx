import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { minigameSfx } from "./minigameAudio";

interface TimingRound {
  index: number;
  window_start: number;
  window_end: number;
  half_period_ms: number;
  phase_offset: number;
}

interface TimingStrikeGameProps {
  sessionId: string;
  challenge: Record<string, unknown>;
  busy?: boolean;
  onSubmit: (answer: Record<string, unknown>) => void;
}

function triangleWavePos(elapsedMs: number, halfPeriodMs: number, phaseOffset: number): number {
  const safeHalf = Math.max(300, halfPeriodMs);
  const full = safeHalf * 2;
  const shifted = (elapsedMs + phaseOffset * full) % full;
  const ratio = shifted / safeHalf;
  return ratio <= 1 ? ratio : 2 - ratio;
}

export function TimingStrikeGame({
  sessionId,
  challenge,
  busy = false,
  onSubmit,
}: TimingStrikeGameProps) {
  const rounds = useMemo<TimingRound[]>(() => {
    if (!Array.isArray(challenge.rounds)) return [];
    return challenge.rounds.map((item, idx) => {
      const r = (item ?? {}) as Record<string, unknown>;
      return {
        index: Number(r.index ?? idx),
        window_start: Number(r.window_start ?? 0.35),
        window_end: Number(r.window_end ?? 0.6),
        half_period_ms: Math.max(400, Number(r.half_period_ms ?? 1300)),
        phase_offset: Number(r.phase_offset ?? 0),
      };
    });
  }, [challenge.rounds]);

  const requiredHits = Math.max(1, Number(challenge.required_hits) || 2);
  const totalRounds = rounds.length;

  const [roundIdx, setRoundIdx] = useState(0);
  const [recorded, setRecorded] = useState<Array<{ pos: number; hit: boolean }>>([]);
  const [cursorPos, setCursorPos] = useState<number>(() =>
    rounds[0] ? triangleWavePos(0, rounds[0].half_period_ms, rounds[0].phase_offset) : 0.5,
  );
  const [flashState, setFlashState] = useState<"idle" | "hit" | "miss">("idle");
  const [keyPressed, setKeyPressed] = useState(false);

  const cursorRef = useRef(cursorPos);
  const lockRef = useRef(false);
  const fxTimerRef = useRef<number | null>(null);
  const pressTimerRef = useRef<number | null>(null);
  const onSubmitRef = useRef(onSubmit);
  const currentRound = rounds[roundIdx];

  useEffect(() => {
    onSubmitRef.current = onSubmit;
  }, [onSubmit]);

  useEffect(() => {
    return () => {
      if (fxTimerRef.current !== null) window.clearTimeout(fxTimerRef.current);
      if (pressTimerRef.current !== null) window.clearTimeout(pressTimerRef.current);
    };
  }, []);

  useEffect(() => {
    cursorRef.current = cursorPos;
  }, [cursorPos]);

  useEffect(() => {
    lockRef.current = false;
  }, [sessionId, roundIdx]);

  useEffect(() => {
    if (!currentRound || busy || roundIdx >= totalRounds) return;
    const startTime = performance.now();
    let rafId = 0;

    const tick = (now: number) => {
      const next = triangleWavePos(
        now - startTime,
        currentRound.half_period_ms,
        currentRound.phase_offset,
      );
      cursorRef.current = next;
      setCursorPos(next);
      rafId = window.requestAnimationFrame(tick);
    };

    rafId = window.requestAnimationFrame(tick);
    return () => window.cancelAnimationFrame(rafId);
  }, [busy, currentRound, roundIdx, sessionId, totalRounds]);

  const handleLock = useCallback(() => {
    if (busy || !currentRound || lockRef.current) return;
    lockRef.current = true;
    const pos = Math.min(1, Math.max(0, Number(cursorRef.current.toFixed(4))));
    const hit = pos >= currentRound.window_start && pos <= currentRound.window_end;

    if (hit) {
      minigameSfx.playStrikeHit();
    } else {
      minigameSfx.playStrikeMiss();
    }
    setFlashState(hit ? "hit" : "miss");
    setKeyPressed(true);
    if (fxTimerRef.current !== null) window.clearTimeout(fxTimerRef.current);
    if (pressTimerRef.current !== null) window.clearTimeout(pressTimerRef.current);
    fxTimerRef.current = window.setTimeout(() => setFlashState("idle"), 340);
    pressTimerRef.current = window.setTimeout(() => setKeyPressed(false), 150);

    const nextRecorded = [...recorded, { pos, hit }];
    setRecorded(nextRecorded);

    if (roundIdx + 1 >= totalRounds) {
      onSubmitRef.current({ positions: nextRecorded.map((item) => item.pos) });
      return;
    }
    const nextRound = rounds[roundIdx + 1];
    const nextInit = triangleWavePos(0, nextRound.half_period_ms, nextRound.phase_offset);
    cursorRef.current = nextInit;
    setCursorPos(nextInit);
    setRoundIdx((prev) => prev + 1);
  }, [busy, currentRound, recorded, roundIdx, rounds, totalRounds]);

  useEffect(() => {
    if (busy || !currentRound) return;
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.metaKey || event.ctrlKey || event.altKey) return;
      const target = event.target as HTMLElement | null;
      const isButton = target?.tagName === "BUTTON";
      if (event.code === "Space" || (event.key === "Enter" && !isButton)) {
        event.preventDefault();
        handleLock();
      }
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [busy, currentRound, handleLock]);

  const hitsSoFar = recorded.filter((item) => item.hit).length;
  const lastFeedback = recorded[recorded.length - 1];

  return (
    <div className={`minigame-timing ${flashState !== "idle" ? `is-flash-${flashState}` : ""}`}>
      <p className="minigame-instruction">
        共 {totalRounds} 轮节拍，在指针落入绿色最佳窗口时按空格或点击「锁定此刻」（命中 {requiredHits} 轮即可过关）。
      </p>

      <div className="minigame-round-badges" aria-label="轮次进度">
        {rounds.map((item, idx) => {
          const rec = recorded[idx];
          const cls = rec
            ? rec.hit
              ? "is-hit"
              : "is-miss"
            : idx === roundIdx
              ? "is-active"
              : "";
          return (
            <span className={`minigame-round-badge ${cls}`} key={item.index}>
              第 {idx + 1} 轮 {rec ? (rec.hit ? "· 命中" : "· 偏离") : ""}
            </span>
          );
        })}
        <span className="minigame-round-stat">
          已命中 {hitsSoFar} / {requiredHits}
        </span>
      </div>

      {currentRound ? (
        <div className="minigame-timing-stage">
          <div className="minigame-timing-track" aria-label="时机轨道">
            <div className="mg-timing-ticks" aria-hidden="true" />
            <div
              className="minigame-timing-window"
              style={{
                left: `${currentRound.window_start * 100}%`,
                width: `${(currentRound.window_end - currentRound.window_start) * 100}%`,
              }}
            />
            <div
              className="minigame-timing-cursor"
              style={{ left: `${cursorPos * 100}%` }}
            />
          </div>

          {lastFeedback ? (
            <p className={`minigame-inline-feedback ${lastFeedback.hit ? "is-hit" : "is-miss"}`}>
              {lastFeedback.hit ? "上一轮精准命中！继续保持节奏。" : "上一轮稍早或稍晚，调整节奏锁定下一轮。"}
            </p>
          ) : (
            <p className="minigame-shortcut-hint">支持按 Space 空格键或 Enter 键瞬间拍板</p>
          )}

          <div className="minigame-actions mg-strike-actions">
            <button
              className={`minigame-primary minigame-strike-btn mg-arcade-cta ${keyPressed ? "is-pressed" : ""}`}
              type="button"
              disabled={busy}
              onClick={handleLock}
            >
              {busy
                ? "正在判定…"
                : roundIdx + 1 >= totalRounds
                  ? "锁定最后一拍"
                  : `锁定此刻（第 ${roundIdx + 1}/${totalRounds} 轮）`}
            </button>
          </div>
        </div>
      ) : null}

      <button
        className="minigame-skip"
        type="button"
        disabled={busy}
        onClick={() => {
          minigameSfx.playBackspace();
          onSubmit({ positions: [] });
        }}
      >
        跳过挑战，接受备用分支
      </button>
    </div>
  );
}
