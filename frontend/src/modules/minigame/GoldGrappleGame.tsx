import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { minigameSfx } from "./minigameAudio";

interface GrappleItem {
  id: string;
  kind: "gem" | "relic" | "clue" | "stone";
  label: string;
  x: number;
  y: number;
  radius: number;
  value: number;
  weight: number;
}

interface FloatingScore {
  x: number;
  y: number;
  text: string;
  life: number;
  color: string;
}

interface GoldGrappleGameProps {
  sessionId: string;
  challenge: Record<string, unknown>;
  busy?: boolean;
  onSubmit: (answer: Record<string, unknown>) => void;
}

/**
 * 限时机械打捞（借鉴 4399《黄金矿工》）：
 * 顶部齿轮绞盘带动摆钩来回摆动，按 Space / ↓ 或点击画面发射抓钩，把高价值证物拉上来。
 */
export function GoldGrappleGame({
  sessionId,
  challenge,
  busy = false,
  onSubmit,
}: GoldGrappleGameProps) {
  const durationMs = Number(challenge.duration_ms ?? 28000);
  const targetScore = Number(challenge.target_score ?? 720);
  const rawItems = useMemo(
    () => (Array.isArray(challenge.items) ? (challenge.items as GrappleItem[]) : []),
    [challenge.items],
  );

  const canvasRef = useRef<HTMLCanvasElement | null>(null);
  const [phase, setPhase] = useState<"playing" | "done">("playing");
  const [hud, setHud] = useState({
    remainingMs: durationMs,
    score: 0,
    hookState: "swing" as "swing" | "extend" | "retract",
  });

  const actionRef = useRef<{ triggerLaunch: () => void } | null>(null);
  const submittedRef = useRef(false);
  const onSubmitRef = useRef(onSubmit);
  const busyRef = useRef(busy);

  useEffect(() => {
    onSubmitRef.current = onSubmit;
  }, [onSubmit]);

  useEffect(() => {
    busyRef.current = busy;
  }, [busy]);

  const finishGame = useCallback(
    (caughtIds: string[], elapsedMs: number) => {
      if (submittedRef.current) return;
      submittedRef.current = true;
      setPhase("done");
      onSubmitRef.current({ caught_ids: caughtIds, elapsed_ms: elapsedMs });
    },
    [],
  );

  useEffect(() => {
    submittedRef.current = false;
  }, [sessionId]);

  useEffect(() => {
    const canvas = canvasRef.current;
    if (!canvas) return;
    const W = 580;
    const H = 360;
    canvas.width = W;
    canvas.height = H;
    const ctx = canvas.getContext("2d");

    const originX = W * 0.5;
    const originY = 42;
    const baseLen = 36;
    const maxLen = 385;

    const items = rawItems.map((it) => ({
      ...it,
      px: it.x * W,
      py: it.y * H,
      pr: Math.max(12, it.radius * W),
      caught: false,
    }));

    let angle = 0; // -1.18 ~ +1.18 rad relative to straight down
    let angleDir = 1;
    let hookState: "swing" | "extend" | "retract" = "swing";
    let hookLen = baseLen;
    let grabbedItem: (typeof items)[number] | null = null;
    let score = 0;
    const caughtIds: string[] = [];
    const floats: FloatingScore[] = [];

    const startTime = performance.now();
    let prevTime = startTime;
    let hudAcc = 0;
    let rafId = 0;

    const triggerLaunch = () => {
      if (submittedRef.current || busyRef.current || hookState !== "swing") return;
      hookState = "extend";
      minigameSfx.playGrappleLaunch();
    };
    actionRef.current = { triggerLaunch };

    const tick = (now: number) => {
      if (submittedRef.current) return;
      const dtMs = Math.min(48, Math.max(4, now - prevTime));
      const dt = dtMs / 1000;
      prevTime = now;
      const elapsedMs = now - startTime;

      if (hookState === "swing") {
        angle += angleDir * 1.45 * dt;
        if (angle > 1.15) {
          angle = 1.15;
          angleDir = -1;
        } else if (angle < -1.15) {
          angle = -1.15;
          angleDir = 1;
        }
      } else if (hookState === "extend") {
        hookLen += 360 * dt;
        const tipX = originX + Math.sin(angle) * hookLen;
        const tipY = originY + Math.cos(angle) * hookLen;

        for (const it of items) {
          if (it.caught) continue;
          if (Math.hypot(tipX - it.px, tipY - it.py) <= it.pr + 8) {
            it.caught = true;
            grabbedItem = it;
            hookState = "retract";
            minigameSfx.playGrappleCatch(it.kind === "stone");
            break;
          }
        }
        if (tipX < 14 || tipX > W - 14 || tipY > H - 10 || hookLen >= maxLen) {
          hookState = "retract";
        }
      } else {
        const retractSpeed = grabbedItem ? 250 / Math.max(1, grabbedItem.weight) : 410;
        hookLen -= retractSpeed * dt;
        if (hookLen <= baseLen) {
          hookLen = baseLen;
          hookState = "swing";
          if (grabbedItem) {
            score += grabbedItem.value;
            caughtIds.push(grabbedItem.id);
            minigameSfx.playCoinBurst();
            floats.push({
              x: originX,
              y: originY + 26,
              text: `+${grabbedItem.value} ${grabbedItem.label}`,
              life: 1100,
              color: grabbedItem.kind === "stone" ? "#94a3b8" : "#fde047",
            });
            grabbedItem = null;
            if (score >= targetScore) {
              finishGame(caughtIds, Math.round(elapsedMs));
              return;
            }
          }
        }
      }

      for (let i = floats.length - 1; i >= 0; i -= 1) {
        floats[i].y -= 28 * dt;
        floats[i].life -= dtMs;
        if (floats[i].life <= 0) floats.splice(i, 1);
      }

      if (ctx) {
        ctx.clearRect(0, 0, W, H);
        const bgGrad = ctx.createLinearGradient(0, 0, 0, H);
        bgGrad.addColorStop(0, "#101624");
        bgGrad.addColorStop(0.22, "#191c28");
        bgGrad.addColorStop(1, "#0d111a");
        ctx.fillStyle = bgGrad;
        ctx.fillRect(0, 0, W, H);

        // 地面分层线
        ctx.strokeStyle = "rgba(251, 191, 36, 0.25)";
        ctx.lineWidth = 1.5;
        ctx.beginPath();
        ctx.moveTo(0, 74);
        ctx.lineTo(W, 74);
        ctx.stroke();

        // 绘制道具
        for (const it of items) {
          if (it.caught && it !== grabbedItem) continue;
          const drawX =
            it === grabbedItem ? originX + Math.sin(angle) * (hookLen + 14) : it.px;
          const drawY =
            it === grabbedItem ? originY + Math.cos(angle) * (hookLen + 14) : it.py;

          ctx.save();
          if (it.kind === "gem") {
            ctx.fillStyle = "#38bdf8";
            ctx.shadowColor = "#38bdf8";
            ctx.shadowBlur = 14;
            ctx.beginPath();
            ctx.moveTo(drawX, drawY - it.pr);
            ctx.lineTo(drawX + it.pr, drawY);
            ctx.lineTo(drawX, drawY + it.pr);
            ctx.lineTo(drawX - it.pr, drawY);
            ctx.closePath();
            ctx.fill();
          } else if (it.kind === "relic") {
            ctx.fillStyle = "#f59e0b";
            ctx.shadowColor = "#fbbf24";
            ctx.shadowBlur = 12;
            ctx.fillRect(drawX - it.pr * 0.85, drawY - it.pr * 0.72, it.pr * 1.7, it.pr * 1.44);
            ctx.strokeStyle = "#fef3c7";
            ctx.lineWidth = 1.5;
            ctx.strokeRect(drawX - it.pr * 0.85, drawY - it.pr * 0.72, it.pr * 1.7, it.pr * 1.44);
          } else if (it.kind === "clue") {
            ctx.fillStyle = "#e2e8f0";
            ctx.fillRect(drawX - it.pr * 0.8, drawY - it.pr * 0.65, it.pr * 1.6, it.pr * 1.3);
            ctx.fillStyle = "#475569";
            ctx.fillRect(drawX - it.pr * 0.45, drawY - 2, it.pr * 0.9, 3);
          } else {
            ctx.fillStyle = "#475569";
            ctx.beginPath();
            ctx.arc(drawX, drawY, it.pr * 0.9, 0, Math.PI * 2);
            ctx.fill();
            ctx.strokeStyle = "#64748b";
            ctx.lineWidth = 2;
            ctx.stroke();
          }
          ctx.restore();

          ctx.font = "600 11px sans-serif";
          ctx.textAlign = "center";
          ctx.fillStyle = it.kind === "stone" ? "#94a3b8" : "#fef3c7";
          ctx.fillText(`${it.label} (${it.value})`, drawX, drawY + it.pr + 12);
        }

        // 顶部绞盘与摆钩钢索
        const tipX = originX + Math.sin(angle) * hookLen;
        const tipY = originY + Math.cos(angle) * hookLen;

        ctx.strokeStyle = "#cbd5e1";
        ctx.lineWidth = 2.4;
        ctx.beginPath();
        ctx.moveTo(originX, originY);
        ctx.lineTo(tipX, tipY);
        ctx.stroke();

        // 抓钩头
        ctx.save();
        ctx.translate(tipX, tipY);
        ctx.rotate(-angle);
        ctx.strokeStyle = "#fbbf24";
        ctx.lineWidth = 3;
        ctx.beginPath();
        ctx.moveTo(-10, -4);
        ctx.lineTo(0, 8);
        ctx.lineTo(10, -4);
        ctx.stroke();
        ctx.restore();

        // 绞盘基座
        ctx.fillStyle = "#b45309";
        ctx.beginPath();
        ctx.arc(originX, originY - 4, 16, 0, Math.PI * 2);
        ctx.fill();
        ctx.fillStyle = "#fde68a";
        ctx.beginPath();
        ctx.arc(originX, originY - 4, 6, 0, Math.PI * 2);
        ctx.fill();

        // 飘字
        for (const fl of floats) {
          ctx.save();
          ctx.globalAlpha = Math.max(0, Math.min(1, fl.life / 900));
          ctx.font = "bold 14px sans-serif";
          ctx.textAlign = "center";
          ctx.fillStyle = fl.color;
          ctx.fillText(fl.text, fl.x, fl.y);
          ctx.restore();
        }
      }

      hudAcc += dtMs;
      if (hudAcc >= 90) {
        hudAcc = 0;
        setHud({
          remainingMs: Math.max(0, durationMs - elapsedMs),
          score,
          hookState,
        });
      }

      if (elapsedMs >= durationMs) {
        finishGame(caughtIds, durationMs);
        return;
      }

      rafId = window.requestAnimationFrame(tick);
    };

    rafId = window.requestAnimationFrame(tick);
    return () => {
      actionRef.current = null;
      window.cancelAnimationFrame(rafId);
    };
  }, [durationMs, finishGame, rawItems, sessionId, targetScore]);

  useEffect(() => {
    const onKeyDown = (event: KeyboardEvent) => {
      if (busy || phase !== "playing") return;
      if (event.metaKey || event.ctrlKey || event.altKey) return;
      if (event.key === " " || event.code === "Space" || event.key === "ArrowDown" || event.key === "Enter") {
        const target = event.target;
        if (target instanceof HTMLElement && target.closest("button, input, a")) return;
        event.preventDefault();
        actionRef.current?.triggerLaunch();
      }
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [busy, phase]);

  const pct = Math.max(0, Math.min(100, Math.round((hud.score / Math.max(1, targetScore)) * 100)));

  return (
    <div className="minigame-body mg-gold-grapple">
      <div className="mg-arcade-hud">
        <span className="mg-hud-badge is-score">
          打捞估值 {hud.score} / {targetScore}
        </span>
        <div className="mg-inline-bar" aria-hidden="true">
          <div className="mg-inline-bar-fill" style={{ width: `${pct}%` }} />
        </div>
        <span className="mg-hud-badge is-timer">{(hud.remainingMs / 1000).toFixed(1)}s</span>
      </div>

      <div className="mg-canvas-frame is-neon-amber">
        <canvas
          ref={canvasRef}
          className="mg-arcade-canvas"
          aria-label="限时机械打捞画布，点击画面或按空格发射抓钩"
          onClick={() => actionRef.current?.triggerLaunch()}
        />
      </div>

      <div className="minigame-actions">
        <button
          type="button"
          className="minigame-primary"
          disabled={busy || phase !== "playing" || hud.hookState !== "swing"}
          onClick={() => actionRef.current?.triggerLaunch()}
        >
          发射抓钩 <kbd className="mg-kbd" aria-hidden="true">Space</kbd>
        </button>
        <button
          type="button"
          className="minigame-secondary"
          disabled={busy || phase !== "playing"}
          onClick={() => {
            minigameSfx.playReset();
            finishGame([], 0);
          }}
        >
          跳过挑战
        </button>
      </div>
    </div>
  );
}
