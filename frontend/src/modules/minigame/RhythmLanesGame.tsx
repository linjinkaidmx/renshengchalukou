import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { minigameSfx } from "./minigameAudio";

interface RhythmNote {
  id: string;
  lane: number;
  time_ms: number;
}

interface HitRecord {
  note_id: string;
  lane: number;
  hit_ms: number;
}

interface HitBurst {
  lane: number;
  grade: "perfect" | "good" | "miss";
  text: string;
  life: number;
}

interface RhythmLanesGameProps {
  sessionId: string;
  challenge: Record<string, unknown>;
  busy?: boolean;
  onSubmit: (answer: Record<string, unknown>) => void;
}

const LANE_KEYS = ["d", "f", "j", "k"] as const;
const LANE_LABELS = ["D", "F", "J", "K"] as const;
const LANE_COLORS = ["#38bdf8", "#a78bfa", "#f472b6", "#fbbf24"] as const;

/**
 * 四轨心跳节拍（借鉴 4399《劲舞团》×《Muse Dash》）：
 * 60fps Canvas 四轨音符下落，按下 D/F/J/K 或点击对应轨道键位精准击打节拍。
 */
export function RhythmLanesGame({
  sessionId,
  challenge,
  busy = false,
  onSubmit,
}: RhythmLanesGameProps) {
  const bpm = Number(challenge.bpm ?? 120);
  const leadInMs = Number(challenge.lead_in_ms ?? 1400);
  const durationMs = Number(challenge.duration_ms ?? 13800);
  const perfectMs = Number(challenge.perfect_ms ?? 105);
  const goodMs = Number(challenge.good_ms ?? 200);
  const requiredScore = Number(challenge.required_score ?? 1380);
  const notes = useMemo(
    () => (Array.isArray(challenge.notes) ? (challenge.notes as RhythmNote[]) : []),
    [challenge.notes],
  );

  const canvasRef = useRef<HTMLCanvasElement | null>(null);
  const [activeLanes, setActiveLanes] = useState<[boolean, boolean, boolean, boolean]>([false, false, false, false]);
  const [hud, setHud] = useState({ score: 0, combo: 0, maxCombo: 0, progress: 0 });
  const [done, setDone] = useState(false);

  const stateRef = useRef<{
    startTime: number;
    hitMap: Map<string, HitRecord>;
    missedIds: Set<string>;
    bursts: HitBurst[];
    score: number;
    combo: number;
    maxCombo: number;
    laneFlash: [number, number, number, number];
  }>({
    startTime: performance.now(),
    hitMap: new Map(),
    missedIds: new Set(),
    bursts: [],
    score: 0,
    combo: 0,
    maxCombo: 0,
    laneFlash: [0, 0, 0, 0],
  });
  const submittedRef = useRef(false);
  const onSubmitRef = useRef(onSubmit);

  useEffect(() => {
    onSubmitRef.current = onSubmit;
  }, [onSubmit]);

  const finishGame = useCallback(
    (hits: HitRecord[]) => {
      if (submittedRef.current) return;
      submittedRef.current = true;
      setDone(true);
      onSubmitRef.current({ hits });
    },
    [],
  );

  useEffect(() => {
    submittedRef.current = false;
    stateRef.current = {
      startTime: performance.now(),
      hitMap: new Map(),
      missedIds: new Set(),
      bursts: [],
      score: 0,
      combo: 0,
      maxCombo: 0,
      laneFlash: [0, 0, 0, 0],
    };
  }, [sessionId]);

  const strikeLane = useCallback(
    (lane: number) => {
      if (busy || submittedRef.current) return;
      const st = stateRef.current;
      const nowMs = Math.round(performance.now() - st.startTime);
      st.laneFlash[lane] = 160;
      setActiveLanes((prev) => {
        const next: [boolean, boolean, boolean, boolean] = [...prev] as [boolean, boolean, boolean, boolean];
        next[lane] = true;
        return next;
      });
      window.setTimeout(() => {
        setActiveLanes((prev) => {
          const next: [boolean, boolean, boolean, boolean] = [...prev] as [boolean, boolean, boolean, boolean];
          next[lane] = false;
          return next;
        });
      }, 110);

      let best: RhythmNote | null = null;
      let bestDelta = Number.POSITIVE_INFINITY;
      for (const n of notes) {
        if (n.lane !== lane || st.hitMap.has(n.id) || st.missedIds.has(n.id)) continue;
        const delta = Math.abs(nowMs - n.time_ms);
        if (delta <= goodMs && delta < bestDelta) {
          best = n;
          bestDelta = delta;
        }
      }

      if (best) {
        const grade: "perfect" | "good" = bestDelta <= perfectMs ? "perfect" : "good";
        st.hitMap.set(best.id, { note_id: best.id, lane, hit_ms: nowMs });
        st.score += grade === "perfect" ? 100 : 65;
        st.combo += 1;
        st.maxCombo = Math.max(st.maxCombo, st.combo);
        minigameSfx.playRhythmNote(lane, grade);
        st.bursts.push({
          lane,
          grade,
          text: grade === "perfect" ? "PERFECT!" : "GOOD",
          life: 520,
        });
      } else {
        st.combo = 0;
        minigameSfx.playRhythmNote(lane, "miss");
      }
      setHud((prev) => ({
        ...prev,
        score: st.score,
        combo: st.combo,
        maxCombo: st.maxCombo,
      }));
    },
    [busy, goodMs, notes, perfectMs],
  );

  useEffect(() => {
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.repeat || busy || submittedRef.current) return;
      if (event.metaKey || event.ctrlKey || event.altKey) return;
      const key = event.key.toLowerCase();
      let lane = LANE_KEYS.indexOf(key as (typeof LANE_KEYS)[number]);
      if (lane === -1 && key >= "1" && key <= "4") {
        lane = Number(key) - 1;
      }
      if (lane >= 0 && lane < 4) {
        event.preventDefault();
        strikeLane(lane);
      }
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [busy, strikeLane]);

  useEffect(() => {
    const canvas = canvasRef.current;
    if (!canvas) return;
    const W = 540;
    const H = 330;
    canvas.width = W;
    canvas.height = H;
    const ctx = canvas.getContext("2d");

    const judgeY = H - 52;
    const travelMs = 1550;
    const beatMs = Math.round(60000 / bpm);
    let lastBeatIdx = -1;
    let prevTime = performance.now();
    let hudAcc = 0;
    let rafId = 0;

    const tick = (now: number) => {
      if (submittedRef.current) return;
      const dtMs = Math.min(48, Math.max(4, now - prevTime));
      prevTime = now;
      const st = stateRef.current;
      const elapsedMs = now - st.startTime;

      // 节拍鼓点律动
      if (elapsedMs >= leadInMs) {
        const beatIdx = Math.floor((elapsedMs - leadInMs) / beatMs);
        if (beatIdx > lastBeatIdx) {
          lastBeatIdx = beatIdx;
          minigameSfx.playBeatTick(beatIdx % 4 === 0);
        }
      }

      for (let i = 0; i < 4; i += 1) {
        if (st.laneFlash[i] > 0) st.laneFlash[i] = Math.max(0, st.laneFlash[i] - dtMs);
      }

      for (const n of notes) {
        if (!st.hitMap.has(n.id) && !st.missedIds.has(n.id) && elapsedMs - n.time_ms > goodMs) {
          st.missedIds.add(n.id);
          st.combo = 0;
          st.bursts.push({ lane: n.lane, grade: "miss", text: "MISS", life: 440 });
        }
      }

      for (let i = st.bursts.length - 1; i >= 0; i -= 1) {
        st.bursts[i].life -= dtMs;
        if (st.bursts[i].life <= 0) st.bursts.splice(i, 1);
      }

      if (ctx) {
        ctx.clearRect(0, 0, W, H);
        ctx.fillStyle = "rgba(10, 12, 24, 0.94)";
        ctx.fillRect(0, 0, W, H);

        const laneW = W / 4;
        // 四轨通道底色与击打光柱
        for (let l = 0; l < 4; l += 1) {
          const lx = l * laneW;
          ctx.fillStyle = l % 2 === 0 ? "rgba(255,255,255,0.025)" : "rgba(255,255,255,0.01)";
          ctx.fillRect(lx, 0, laneW, H);
          if (st.laneFlash[l] > 0) {
            const alpha = (st.laneFlash[l] / 160) * 0.28;
            ctx.fillStyle = LANE_COLORS[l];
            ctx.globalAlpha = alpha;
            ctx.fillRect(lx + 4, 0, laneW - 8, H);
            ctx.globalAlpha = 1;
          }
          ctx.strokeStyle = "rgba(255,255,255,0.08)";
          ctx.beginPath();
          ctx.moveTo(lx, 0);
          ctx.lineTo(lx, H);
          ctx.stroke();
        }

        // 判定线与接收圈
        ctx.strokeStyle = "rgba(244, 114, 182, 0.72)";
        ctx.lineWidth = 3;
        ctx.beginPath();
        ctx.moveTo(0, judgeY);
        ctx.lineTo(W, judgeY);
        ctx.stroke();

        for (let l = 0; l < 4; l += 1) {
          const cx = (l + 0.5) * laneW;
          ctx.strokeStyle = LANE_COLORS[l];
          ctx.lineWidth = 2.5;
          ctx.beginPath();
          ctx.roundRect(cx - 34, judgeY - 12, 68, 24, 8);
          ctx.stroke();
        }

        // 下落音符
        for (const n of notes) {
          if (st.hitMap.has(n.id) || st.missedIds.has(n.id)) continue;
          const timeToHit = n.time_ms - elapsedMs;
          if (timeToHit > travelMs || timeToHit < -goodMs) continue;
          const progress = 1 - timeToHit / travelMs;
          const ny = progress * judgeY;
          const cx = (n.lane + 0.5) * laneW;
          ctx.save();
          ctx.fillStyle = LANE_COLORS[n.lane];
          ctx.shadowColor = LANE_COLORS[n.lane];
          ctx.shadowBlur = 14;
          ctx.beginPath();
          ctx.roundRect(cx - 32, ny - 10, 64, 20, 7);
          ctx.fill();
          ctx.fillStyle = "#ffffff";
          ctx.fillRect(cx - 18, ny - 3, 36, 6);
          ctx.restore();
        }

        // 判定飘字
        for (const br of st.bursts) {
          const cx = (br.lane + 0.5) * laneW;
          ctx.save();
          ctx.globalAlpha = Math.max(0, br.life / 520);
          ctx.font = "bold 15px sans-serif";
          ctx.textAlign = "center";
          ctx.fillStyle =
            br.grade === "perfect" ? "#fde047" : br.grade === "good" ? "#6ee7b7" : "#fb7185";
          ctx.fillText(br.text, cx, judgeY - 34 - (1 - br.life / 520) * 18);
          ctx.restore();
        }
      }

      hudAcc += dtMs;
      if (hudAcc >= 80) {
        hudAcc = 0;
        setHud({
          score: st.score,
          combo: st.combo,
          maxCombo: st.maxCombo,
          progress: Math.min(100, Math.round((elapsedMs / Math.max(1, durationMs)) * 100)),
        });
      }

      if (elapsedMs >= durationMs) {
        finishGame(Array.from(st.hitMap.values()));
        return;
      }

      rafId = window.requestAnimationFrame(tick);
    };

    rafId = window.requestAnimationFrame(tick);
    return () => window.cancelAnimationFrame(rafId);
  }, [bpm, durationMs, finishGame, goodMs, leadInMs, notes, sessionId]);

  const scorePct = Math.max(0, Math.min(100, Math.round((hud.score / Math.max(1, requiredScore)) * 100)));

  return (
    <div className="minigame-body mg-rhythm-lanes">
      <div className="mg-arcade-hud">
        <span className="mg-hud-badge is-score">
          能量 {hud.score} / {requiredScore}
        </span>
        <div className="mg-inline-bar" aria-hidden="true">
          <div className="mg-inline-bar-fill is-pink" style={{ width: `${scorePct}%` }} />
        </div>
        <span className="mg-hud-badge is-combo">连击 {hud.combo}x</span>
      </div>

      <div className="mg-canvas-frame is-neon-pink mg-rhythm-cabinet">
        <canvas ref={canvasRef} className="mg-arcade-canvas" aria-label="四轨心跳音游下落轨道" />

        <div className="mg-rhythm-pads" role="group" aria-label="四轨节奏按键">
          {LANE_LABELS.map((lbl, lane) => (
            <button
              key={lbl}
              type="button"
              disabled={busy || done}
              className={`mg-keycap mg-rhythm-pad lane-${lane} ${activeLanes[lane] ? "is-pressed" : ""}`}
              onPointerDown={(e) => {
                e.preventDefault();
                strikeLane(lane);
              }}
              onClick={() => strikeLane(lane)}
            >
              <span className="mg-keycap-face">{lbl}</span>
            </button>
          ))}
        </div>
      </div>

      <div className="minigame-actions">
        <button
          type="button"
          className="minigame-secondary"
          disabled={busy || done}
          onClick={() => {
            minigameSfx.playReset();
            finishGame([]);
          }}
        >
          跳过挑战
        </button>
      </div>
    </div>
  );
}
