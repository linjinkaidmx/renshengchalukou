import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { minigameSfx } from "./minigameAudio";

type SlideDir = "U" | "D" | "L" | "R";

interface SlideSnapshot {
  pos: [number, number];
  hasKey: boolean;
  trail: Array<[number, number]>;
  moves: SlideDir[];
}

interface StealthSlideGameProps {
  sessionId: string;
  challenge: Record<string, unknown>;
  busy?: boolean;
  onSubmit: (answer: Record<string, unknown>) => void;
}

const DIR_DELTAS: Record<SlideDir, [number, number]> = {
  U: [-1, 0],
  D: [1, 0],
  L: [0, -1],
  R: [0, 1],
};

function simulateSlide(
  size: number,
  wallSet: Set<string>,
  start: [number, number],
  keyPos: [number, number],
  exitPos: [number, number],
  dir: SlideDir,
  hasKeyBefore: boolean,
): { endPos: [number, number]; path: Array<[number, number]>; hasKey: boolean; reachedExit: boolean } {
  const [dr, dc] = DIR_DELTAS[dir];
  let [r, c] = start;
  let curKey = hasKeyBefore;
  let reachedExit = curKey && r === exitPos[0] && c === exitPos[1];
  const path: Array<[number, number]> = [[r, c]];

  while (true) {
    const nr = r + dr;
    const nc = c + dc;
    if (nr < 0 || nr >= size || nc < 0 || nc >= size || wallSet.has(`${nr},${nc}`)) {
      break;
    }
    r = nr;
    c = nc;
    path.push([r, c]);
    if (r === keyPos[0] && c === keyPos[1]) {
      curKey = true;
    }
    if (curKey && r === exitPos[0] && c === exitPos[1]) {
      reachedExit = true;
    }
  }
  return { endPos: [r, c], path, hasKey: curKey, reachedExit };
}

/**
 * 暗影冰面潜行（借鉴《冰面滑行》×《潜行大师》）：
 * 7×7 暗夜走廊一滑到底，先拿青色门禁卡，再滑进翡翠撤离门。
 */
const DEFAULT_START: [number, number] = [6, 0];
const DEFAULT_KEY_POS: [number, number] = [1, 5];
const DEFAULT_EXIT_POS: [number, number] = [0, 2];

export function StealthSlideGame({
  sessionId,
  challenge,
  busy = false,
  onSubmit,
}: StealthSlideGameProps) {
  const size = Number(challenge.size ?? 7);
  const maxSteps = Number(challenge.max_steps ?? 12);
  const parSteps = Number(challenge.par_steps ?? 7);
  const start = useMemo(
    () => (Array.isArray(challenge.start) ? challenge.start : DEFAULT_START) as [number, number],
    [challenge.start],
  );
  const keyPos = useMemo(
    () => (Array.isArray(challenge.key_pos) ? challenge.key_pos : DEFAULT_KEY_POS) as [number, number],
    [challenge.key_pos],
  );
  const exitPos = useMemo(
    () => (Array.isArray(challenge.exit_pos) ? challenge.exit_pos : DEFAULT_EXIT_POS) as [number, number],
    [challenge.exit_pos],
  );
  const walls = useMemo(
    () => (Array.isArray(challenge.walls) ? challenge.walls : []) as Array<[number, number]>,
    [challenge.walls],
  );
  const sensors = useMemo(
    () => (Array.isArray(challenge.sensors) ? challenge.sensors : []) as Array<[number, number]>,
    [challenge.sensors],
  );

  const wallSet = useMemo(() => new Set(walls.map(([r, c]) => `${r},${c}`)), [walls]);
  const initialHasKey = start[0] === keyPos[0] && start[1] === keyPos[1];

  const [history, setHistory] = useState<SlideSnapshot[]>([
    { pos: start, hasKey: initialHasKey, trail: [start], moves: [] },
  ]);
  const [done, setDone] = useState(false);
  const canvasRef = useRef<HTMLCanvasElement | null>(null);
  const touchStartRef = useRef<{ x: number; y: number } | null>(null);

  const current = history[history.length - 1];

  const handleMove = useCallback(
    (dir: SlideDir) => {
      if (busy || done) return;
      if (current.moves.length >= maxSteps) return;
      const step = simulateSlide(size, wallSet, current.pos, keyPos, exitPos, dir, current.hasKey);
      if (step.endPos[0] === current.pos[0] && step.endPos[1] === current.pos[1]) {
        minigameSfx.playBackspace();
        return;
      }
      if (!current.hasKey && step.hasKey) {
        minigameSfx.playKeyPickup();
      } else {
        minigameSfx.playSlideWhoosh();
      }
      const nextMoves = [...current.moves, dir];
      const nextSnap: SlideSnapshot = {
        pos: step.endPos,
        hasKey: step.hasKey,
        trail: step.path,
        moves: nextMoves,
      };
      setHistory((prev) => [...prev, nextSnap]);

      if (step.reachedExit) {
        setDone(true);
        minigameSfx.playCoinBurst();
        window.setTimeout(() => onSubmit({ moves: nextMoves }), 240);
      } else if (nextMoves.length >= maxSteps) {
        setDone(true);
        window.setTimeout(() => onSubmit({ moves: nextMoves }), 320);
      }
    },
    [busy, current, done, exitPos, keyPos, maxSteps, onSubmit, size, wallSet],
  );

  const handleReset = useCallback(() => {
    if (busy || done) return;
    minigameSfx.playReset();
    setHistory([{ pos: start, hasKey: initialHasKey, trail: [start], moves: [] }]);
  }, [busy, done, initialHasKey, start]);

  const handleUndo = useCallback(() => {
    if (busy || done || history.length <= 1) return;
    minigameSfx.playBackspace();
    setHistory((prev) => prev.slice(0, -1));
  }, [busy, done, history.length]);

  useEffect(() => {
    const onKeyDown = (event: KeyboardEvent) => {
      if (busy || done) return;
      if (event.metaKey || event.ctrlKey || event.altKey) return;
      const key = event.key.toLowerCase();
      const map: Record<string, SlideDir> = {
        arrowup: "U",
        w: "U",
        arrowdown: "D",
        s: "D",
        arrowleft: "L",
        a: "L",
        arrowright: "R",
        d: "R",
      };
      if (map[key]) {
        event.preventDefault();
        handleMove(map[key]);
      } else if (key === "z") {
        event.preventDefault();
        handleUndo();
      } else if (key === "r") {
        event.preventDefault();
        handleReset();
      }
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [busy, done, handleMove, handleReset, handleUndo]);

  useEffect(() => {
    const canvas = canvasRef.current;
    if (!canvas) return;
    const W = 364;
    const H = 364;
    canvas.width = W;
    canvas.height = H;
    const ctx = canvas.getContext("2d");
    if (!ctx) return;

    let rafId = 0;
    const draw = (now: number) => {
      const cell = W / size;
      ctx.clearRect(0, 0, W, H);
      ctx.fillStyle = "#09111a";
      ctx.fillRect(0, 0, W, H);

      // 网格地板
      for (let r = 0; r < size; r += 1) {
        for (let c = 0; c < size; c += 1) {
          const x = c * cell;
          const y = r * cell;
          const isWall = wallSet.has(`${r},${c}`);
          ctx.fillStyle = isWall ? "#1e293b" : (r + c) % 2 === 0 ? "#0d1722" : "#0f1c29";
          ctx.fillRect(x + 1, y + 1, cell - 2, cell - 2);
          if (isWall) {
            ctx.strokeStyle = "#475569";
            ctx.lineWidth = 1.5;
            ctx.strokeRect(x + 3, y + 3, cell - 6, cell - 6);
          }
        }
      }

      // 动态巡逻警戒光锥（视觉氛围层）
      const sweep = now * 0.0014;
      for (let idx = 0; idx < sensors.length; idx += 1) {
        const [sr, sc] = sensors[idx];
        const sx = (sc + 0.5) * cell;
        const sy = (sr + 0.5) * cell;
        const baseAng = sweep + idx * 2.1;
        ctx.save();
        ctx.fillStyle = "rgba(244, 63, 94, 0.14)";
        ctx.beginPath();
        ctx.moveTo(sx, sy);
        ctx.arc(sx, sy, cell * 1.8, baseAng - 0.35, baseAng + 0.35);
        ctx.closePath();
        ctx.fill();
        ctx.fillStyle = "#fb7185";
        ctx.beginPath();
        ctx.arc(sx, sy, 4, 0, Math.PI * 2);
        ctx.fill();
        ctx.restore();
      }

      // 滑行残影轨迹
      if (current.trail.length > 1) {
        ctx.save();
        ctx.strokeStyle = "rgba(45, 212, 191, 0.45)";
        ctx.lineWidth = 6;
        ctx.lineCap = "round";
        ctx.beginPath();
        current.trail.forEach(([tr, tc], idx) => {
          const tx = (tc + 0.5) * cell;
          const ty = (tr + 0.5) * cell;
          if (idx === 0) ctx.moveTo(tx, ty);
          else ctx.lineTo(tx, ty);
        });
        ctx.stroke();
        ctx.restore();
      }

      // 门禁卡（未拾取时高亮青色菱形）
      if (!current.hasKey) {
        const kx = (keyPos[1] + 0.5) * cell;
        const ky = (keyPos[0] + 0.5) * cell;
        ctx.save();
        ctx.fillStyle = "#38bdf8";
        ctx.shadowColor = "#38bdf8";
        ctx.shadowBlur = 14;
        ctx.fillRect(kx - 10, ky - 7, 20, 14);
        ctx.fillStyle = "#e0f2fe";
        ctx.fillRect(kx - 6, ky - 2, 12, 4);
        ctx.restore();
      }

      // 撤离出口门
      const ex = (exitPos[1] + 0.5) * cell;
      const ey = (exitPos[0] + 0.5) * cell;
      ctx.save();
      ctx.strokeStyle = current.hasKey ? "#34d399" : "#64748b";
      ctx.fillStyle = current.hasKey ? "rgba(52, 211, 153, 0.25)" : "rgba(100, 116, 139, 0.16)";
      ctx.lineWidth = 2.5;
      ctx.beginPath();
      ctx.arc(ex, ey, cell * 0.34, 0, Math.PI * 2);
      ctx.fill();
      ctx.stroke();
      ctx.font = "bold 11px sans-serif";
      ctx.textAlign = "center";
      ctx.textBaseline = "middle";
      ctx.fillStyle = current.hasKey ? "#a7f3d0" : "#94a3b8";
      ctx.fillText("出口", ex, ey);
      ctx.restore();

      // 玩家潜行棋子
      const px = (current.pos[1] + 0.5) * cell;
      const py = (current.pos[0] + 0.5) * cell;
      ctx.save();
      ctx.fillStyle = "#2dd4bf";
      ctx.shadowColor = "#2dd4bf";
      ctx.shadowBlur = 16;
      ctx.beginPath();
      ctx.arc(px, py, cell * 0.28, 0, Math.PI * 2);
      ctx.fill();
      ctx.fillStyle = "#f0fdfa";
      ctx.beginPath();
      ctx.arc(px, py, cell * 0.12, 0, Math.PI * 2);
      ctx.fill();
      ctx.restore();

      rafId = window.requestAnimationFrame(draw);
    };

    rafId = window.requestAnimationFrame(draw);
    return () => window.cancelAnimationFrame(rafId);
  }, [current, exitPos, keyPos, sensors, sessionId, size, wallSet]);

  return (
    <div className="minigame-body mg-stealth-slide">
      <div className="mg-arcade-hud">
        <span className={`mg-hud-badge ${current.hasKey ? "is-passed" : "is-key"}`}>
          {current.hasKey ? "✓ 门禁卡已获取，快滑向出口" : "目标：先滑过蓝色门禁卡"}
        </span>
        <span className="mg-hud-badge is-timer">
          已用 {current.moves.length} / {maxSteps} 步（参考 {parSteps} 步）
        </span>
      </div>

      <div className="mg-stealth-layout">
        <div
          className="mg-canvas-frame is-neon-teal"
          onTouchStart={(e) => {
            const touch = e.touches[0];
            if (touch) touchStartRef.current = { x: touch.clientX, y: touch.clientY };
          }}
          onTouchEnd={(e) => {
            const startPt = touchStartRef.current;
            const touch = e.changedTouches[0];
            touchStartRef.current = null;
            if (!startPt || !touch) return;
            const dx = touch.clientX - startPt.x;
            const dy = touch.clientY - startPt.y;
            if (Math.max(Math.abs(dx), Math.abs(dy)) < 18) return;
            if (Math.abs(dx) >= Math.abs(dy)) handleMove(dx > 0 ? "R" : "L");
            else handleMove(dy > 0 ? "D" : "U");
          }}
        >
          <canvas
            ref={canvasRef}
            className="mg-stealth-canvas"
            aria-label="暗影冰面潜行地图，使用方向键滑行拿门禁卡并前往撤离出口"
          />
        </div>

        <div className="mg-dpad-panel">
          <div className="mg-dpad" role="group" aria-label="潜行滑行方向键">
            <span />
            <button type="button" className="mg-keycap mg-dpad-btn" disabled={busy || done} aria-label="向上滑行" onClick={() => handleMove("U")}>
              ↑
            </button>
            <span />
            <button type="button" className="mg-keycap mg-dpad-btn" disabled={busy || done} aria-label="向左滑行" onClick={() => handleMove("L")}>
              ←
            </button>
            <button type="button" className="mg-keycap mg-dpad-btn" disabled={busy || done} aria-label="向下滑行" onClick={() => handleMove("D")}>
              ↓
            </button>
            <button type="button" className="mg-keycap mg-dpad-btn" disabled={busy || done} aria-label="向右滑行" onClick={() => handleMove("R")}>
              →
            </button>
          </div>
          <div className="mg-stealth-subactions">
            <button type="button" className="minigame-secondary" disabled={busy || done || history.length <= 1} onClick={handleUndo}>
              撤回一步 (Z)
            </button>
            <button type="button" className="minigame-secondary" disabled={busy || done} onClick={handleReset}>
              重置起点 (R)
            </button>
            <button
              type="button"
              className="minigame-secondary"
              disabled={busy || done}
              onClick={() => {
                minigameSfx.playReset();
                setDone(true);
                onSubmit({ moves: [] });
              }}
            >
              跳过挑战
            </button>
          </div>
        </div>
      </div>
    </div>
  );
}
