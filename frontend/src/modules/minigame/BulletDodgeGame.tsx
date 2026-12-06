import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { minigameSfx } from "./minigameAudio";
import { makePrng } from "./prng";

interface BulletDodgeGameProps {
  sessionId: string;
  challenge: Record<string, unknown>;
  busy?: boolean;
  onSubmit: (answer: Record<string, unknown>) => void;
}

interface Bullet {
  x: number;
  y: number;
  vx: number;
  vy: number;
  r: number;
  color: string;
  label?: string;
  grazed: boolean;
}

interface Shard {
  x: number;
  y: number;
  r: number;
  life: number;
}

interface Spark {
  x: number;
  y: number;
  vx: number;
  vy: number;
  life: number;
  color: string;
}

/**
 * 狭路弹幕突围（借鉴《Undertale》战斗框 + 4399《坚持 20 秒》）：
 * 60fps Canvas 发光战术框，方向键 / WASD 或鼠标/触屏拖拽控制光核闪避来袭弹幕与红光。
 */
const DEFAULT_HAZARD_LABELS = ["最后期限", "流言暗箭", "追光锁定", "高压质询"];

export function BulletDodgeGame({
  sessionId,
  challenge,
  busy = false,
  onSubmit,
}: BulletDodgeGameProps) {
  const durationMs = Number(challenge.duration_ms ?? 15000);
  const maxHits = Number(challenge.max_hits ?? 2);
  const seed = Number(challenge.seed ?? 421001);
  const hazardLabels = useMemo(
    () => (Array.isArray(challenge.hazard_labels) ? (challenge.hazard_labels as string[]) : DEFAULT_HAZARD_LABELS),
    [challenge.hazard_labels],
  );

  const canvasRef = useRef<HTMLCanvasElement | null>(null);
  const [phase, setPhase] = useState<"playing" | "done">("playing");
  const [hud, setHud] = useState({
    remainingMs: durationMs,
    shieldLeft: maxHits + 1,
    grazes: 0,
    shards: 0,
  });

  const keysRef = useRef<Set<string>>(new Set());
  const pointerTargetRef = useRef<{ x: number; y: number } | null>(null);
  const submittedRef = useRef(false);
  const onSubmitRef = useRef(onSubmit);

  useEffect(() => {
    onSubmitRef.current = onSubmit;
  }, [onSubmit]);

  const finishGame = useCallback(
    (payload: { survived_ms: number; hits: number; grazes: number; shards: number; trajectory: number[][] }) => {
      if (submittedRef.current) return;
      submittedRef.current = true;
      setPhase("done");
      onSubmitRef.current(payload);
    },
    [],
  );

  useEffect(() => {
    submittedRef.current = false;
    const onKeyDown = (e: KeyboardEvent) => {
      keysRef.current.add(e.key.toLowerCase());
    };
    const onKeyUp = (e: KeyboardEvent) => {
      keysRef.current.delete(e.key.toLowerCase());
    };
    window.addEventListener("keydown", onKeyDown);
    window.addEventListener("keyup", onKeyUp);
    return () => {
      window.removeEventListener("keydown", onKeyDown);
      window.removeEventListener("keyup", onKeyUp);
    };
  }, [sessionId]);

  useEffect(() => {
    const canvas = canvasRef.current;
    if (!canvas) return;
    const rand = makePrng(seed);
    const W = 560;
    const H = 340;
    canvas.width = W;
    canvas.height = H;
    const ctx = canvas.getContext("2d");

    let playerX = W * 0.5;
    let playerY = H * 0.65;
    const trail: Array<{ x: number; y: number }> = [];
    const bullets: Bullet[] = [];
    const shards: Shard[] = [];
    const sparks: Spark[] = [];

    let hits = 0;
    let grazes = 0;
    let shardCount = 0;
    let invulnMs = 0;
    let spawnAccMs = 0;
    let shardAccMs = 1200;
    let sampleAccMs = 0;
    const trajectory: number[][] = [[0, Number((playerX / W).toFixed(3)), Number((playerY / H).toFixed(3))]];

    const startTime = performance.now();
    let prevTime = startTime;
    let hudTimer = 0;
    let rafId = 0;

    const spawnWave = (elapsedMs: number) => {
      const side = Math.floor(rand() * 4);
      let x = W * 0.5;
      let y = 0;
      if (side === 0) {
        x = rand() * W;
        y = -12;
      } else if (side === 1) {
        x = W + 12;
        y = rand() * H;
      } else if (side === 2) {
        x = rand() * W;
        y = H + 12;
      } else {
        x = -12;
        y = rand() * H;
      }
      const angle = Math.atan2(playerY - y, playerX - x) + (rand() - 0.5) * 0.45;
      const speed = 135 + Math.min(130, elapsedMs * 0.008) + rand() * 55;
      const useLabel = rand() < 0.24 && hazardLabels.length > 0;
      bullets.push({
        x,
        y,
        vx: Math.cos(angle) * speed,
        vy: Math.sin(angle) * speed,
        r: useLabel ? 11 : 7.5,
        color: useLabel ? "#fb7185" : rand() < 0.5 ? "#f59e0b" : "#f43f5e",
        label: useLabel ? hazardLabels[Math.floor(rand() * hazardLabels.length)] : undefined,
        grazed: false,
      });
    };

    const tick = (now: number) => {
      if (submittedRef.current) return;
      const dtMs = Math.min(48, Math.max(4, now - prevTime));
      const dt = dtMs / 1000;
      prevTime = now;
      const elapsedMs = now - startTime;

      // 移动逻辑
      const keys = keysRef.current;
      let dx = 0;
      let dy = 0;
      if (keys.has("arrowleft") || keys.has("a")) dx -= 1;
      if (keys.has("arrowright") || keys.has("d")) dx += 1;
      if (keys.has("arrowup") || keys.has("w")) dy -= 1;
      if (keys.has("arrowdown") || keys.has("s")) dy += 1;
      const moveSpeed = 250;
      if (dx !== 0 || dy !== 0) {
        const norm = Math.hypot(dx, dy);
        playerX += (dx / norm) * moveSpeed * dt;
        playerY += (dy / norm) * moveSpeed * dt;
      } else if (pointerTargetRef.current) {
        const tx = pointerTargetRef.current.x * W;
        const ty = pointerTargetRef.current.y * H;
        playerX += (tx - playerX) * Math.min(1, dt * 13);
        playerY += (ty - playerY) * Math.min(1, dt * 13);
      }
      playerX = Math.max(18, Math.min(W - 18, playerX));
      playerY = Math.max(18, Math.min(H - 18, playerY));

      trail.push({ x: playerX, y: playerY });
      if (trail.length > 14) trail.shift();

      if (invulnMs > 0) invulnMs = Math.max(0, invulnMs - dtMs);

      spawnAccMs += dtMs;
      const spawnInterval = Math.max(210, 440 - elapsedMs * 0.014);
      while (spawnAccMs >= spawnInterval) {
        spawnAccMs -= spawnInterval;
        spawnWave(elapsedMs);
      }

      shardAccMs += dtMs;
      if (shardAccMs >= 3200 && shards.length < 3) {
        shardAccMs = 0;
        shards.push({
          x: 44 + rand() * (W - 88),
          y: 44 + rand() * (H - 88),
          r: 10,
          life: 6000,
        });
      }

      sampleAccMs += dtMs;
      if (sampleAccMs >= 250) {
        sampleAccMs = 0;
        trajectory.push([
          Math.round(elapsedMs),
          Number((playerX / W).toFixed(3)),
          Number((playerY / H).toFixed(3)),
        ]);
      }

      // 更新弹幕与碰撞检测
      for (let i = bullets.length - 1; i >= 0; i -= 1) {
        const b = bullets[i];
        b.x += b.vx * dt;
        b.y += b.vy * dt;
        if (b.x < -60 || b.x > W + 60 || b.y < -60 || b.y > H + 60) {
          bullets.splice(i, 1);
          continue;
        }
        const dist = Math.hypot(b.x - playerX, b.y - playerY);
        if (dist <= b.r + 7) {
          if (invulnMs <= 0) {
            hits += 1;
            invulnMs = 900;
            minigameSfx.playDamageHit();
            for (let k = 0; k < 10; k += 1) {
              const ang = (Math.PI * 2 * k) / 10;
              sparks.push({ x: playerX, y: playerY, vx: Math.cos(ang) * 140, vy: Math.sin(ang) * 140, life: 360, color: "#fb7185" });
            }
          }
          bullets.splice(i, 1);
          if (hits > maxHits) {
            trajectory.push([Math.round(elapsedMs), Number((playerX / W).toFixed(3)), Number((playerY / H).toFixed(3))]);
            finishGame({
              survived_ms: Math.round(elapsedMs),
              hits,
              grazes,
              shards: shardCount,
              trajectory,
            });
            return;
          }
        } else if (!b.grazed && dist <= b.r + 24) {
          b.grazed = true;
          grazes += 1;
          minigameSfx.playGrazeSpark();
          sparks.push({ x: (playerX + b.x) * 0.5, y: (playerY + b.y) * 0.5, vx: 0, vy: -30, life: 260, color: "#38bdf8" });
        }
      }

      for (let i = shards.length - 1; i >= 0; i -= 1) {
        const s = shards[i];
        s.life -= dtMs;
        if (Math.hypot(s.x - playerX, s.y - playerY) <= s.r + 12) {
          shardCount += 1;
          minigameSfx.playCoinBurst();
          for (let k = 0; k < 8; k += 1) {
            const ang = (Math.PI * 2 * k) / 8;
            sparks.push({ x: s.x, y: s.y, vx: Math.cos(ang) * 110, vy: Math.sin(ang) * 110, life: 300, color: "#fde047" });
          }
          shards.splice(i, 1);
        } else if (s.life <= 0) {
          shards.splice(i, 1);
        }
      }

      for (let i = sparks.length - 1; i >= 0; i -= 1) {
        const sp = sparks[i];
        sp.x += sp.vx * dt;
        sp.y += sp.vy * dt;
        sp.life -= dtMs;
        if (sp.life <= 0) sparks.splice(i, 1);
      }

      // 绘制 Canvas
      if (ctx) {
        ctx.clearRect(0, 0, W, H);
        ctx.fillStyle = "rgba(8, 13, 24, 0.92)";
        ctx.fillRect(0, 0, W, H);

        // 网格底纹
        ctx.strokeStyle = "rgba(56, 189, 248, 0.08)";
        ctx.lineWidth = 1;
        for (let gx = 40; gx < W; gx += 40) {
          ctx.beginPath();
          ctx.moveTo(gx, 0);
          ctx.lineTo(gx, H);
          ctx.stroke();
        }
        for (let gy = 40; gy < H; gy += 40) {
          ctx.beginPath();
          ctx.moveTo(0, gy);
          ctx.lineTo(W, gy);
          ctx.stroke();
        }

        // 微光碎片
        for (const s of shards) {
          ctx.save();
          ctx.translate(s.x, s.y);
          ctx.rotate(elapsedMs * 0.003);
          ctx.fillStyle = "#fde047";
          ctx.shadowColor = "#facc15";
          ctx.shadowBlur = 12;
          ctx.beginPath();
          ctx.moveTo(0, -10);
          ctx.lineTo(8, 0);
          ctx.lineTo(0, 10);
          ctx.lineTo(-8, 0);
          ctx.closePath();
          ctx.fill();
          ctx.restore();
        }

        // 弹幕
        for (const b of bullets) {
          ctx.save();
          ctx.fillStyle = b.color;
          ctx.shadowColor = b.color;
          ctx.shadowBlur = 10;
          ctx.beginPath();
          ctx.arc(b.x, b.y, b.r, 0, Math.PI * 2);
          ctx.fill();
          if (b.label) {
            ctx.font = "bold 11px sans-serif";
            ctx.fillStyle = "#ffe4e6";
            ctx.textAlign = "center";
            ctx.fillText(b.label, b.x, b.y - b.r - 4);
          }
          ctx.restore();
        }

        // 拖尾与核心光核
        for (let i = 0; i < trail.length; i += 1) {
          const t = trail[i];
          const alpha = ((i + 1) / trail.length) * 0.35;
          ctx.fillStyle = `rgba(56, 189, 248, ${alpha.toFixed(2)})`;
          ctx.beginPath();
          ctx.arc(t.x, t.y, 4 + (i / trail.length) * 4, 0, Math.PI * 2);
          ctx.fill();
        }
        if (invulnMs <= 0 || Math.floor(invulnMs / 80) % 2 === 0) {
          ctx.save();
          ctx.fillStyle = "#7dd3fc";
          ctx.shadowColor = "#38bdf8";
          ctx.shadowBlur = 16;
          ctx.beginPath();
          ctx.arc(playerX, playerY, 8.5, 0, Math.PI * 2);
          ctx.fill();
          ctx.fillStyle = "#ffffff";
          ctx.beginPath();
          ctx.arc(playerX, playerY, 4, 0, Math.PI * 2);
          ctx.fill();
          ctx.restore();
        }

        for (const sp of sparks) {
          ctx.fillStyle = sp.color;
          ctx.globalAlpha = Math.max(0, sp.life / 360);
          ctx.fillRect(sp.x - 2, sp.y - 2, 4, 4);
          ctx.globalAlpha = 1;
        }
      }

      hudTimer += dtMs;
      if (hudTimer >= 80) {
        hudTimer = 0;
        setHud({
          remainingMs: Math.max(0, durationMs - elapsedMs),
          shieldLeft: Math.max(0, maxHits + 1 - hits),
          grazes,
          shards: shardCount,
        });
      }

      if (elapsedMs >= durationMs) {
        trajectory.push([
          durationMs,
          Number((playerX / W).toFixed(3)),
          Number((playerY / H).toFixed(3)),
        ]);
        finishGame({
          survived_ms: durationMs,
          hits,
          grazes,
          shards: shardCount,
          trajectory,
        });
        return;
      }

      rafId = window.requestAnimationFrame(tick);
    };

    rafId = window.requestAnimationFrame(tick);
    return () => window.cancelAnimationFrame(rafId);
  }, [durationMs, finishGame, hazardLabels, maxHits, seed, sessionId]);

  const secLeft = (hud.remainingMs / 1000).toFixed(1);

  return (
    <div className="minigame-body mg-bullet-dodge">
      <div className="mg-arcade-hud">
        <span className="mg-hud-badge is-shield">
          护盾：{"◆".repeat(hud.shieldLeft) || "破防"}
        </span>
        <span className="mg-hud-badge is-timer">坚持倒计时 {secLeft}s</span>
        <span className="mg-hud-badge">擦弹 {hud.grazes} · 微光 {hud.shards}</span>
      </div>

      <div className="mg-canvas-frame is-neon-sky">
        <canvas
          ref={canvasRef}
          className="mg-arcade-canvas"
          aria-label="狭路弹幕闪避战术框，支持 WASD、方向键或鼠标触屏移动光核"
          onPointerMove={(e) => {
            if (busy || phase !== "playing") return;
            const rect = e.currentTarget.getBoundingClientRect();
            pointerTargetRef.current = {
              x: (e.clientX - rect.left) / Math.max(1, rect.width),
              y: (e.clientY - rect.top) / Math.max(1, rect.height),
            };
          }}
          onPointerDown={(e) => {
            if (busy || phase !== "playing") return;
            const rect = e.currentTarget.getBoundingClientRect();
            pointerTargetRef.current = {
              x: (e.clientX - rect.left) / Math.max(1, rect.width),
              y: (e.clientY - rect.top) / Math.max(1, rect.height),
            };
          }}
        />
      </div>

      <p className="minigame-hint">
        使用 <kbd className="mg-kbd">WASD</kbd> / 方向键 或 鼠标/手指拖拽控制蓝白光核躲避弹幕，撑满 {(durationMs / 1000).toFixed(0)} 秒即可突围。
      </p>

      <div className="minigame-actions">
        <button
          type="button"
          className="minigame-secondary"
          disabled={busy || phase !== "playing"}
          onClick={() => {
            minigameSfx.playReset();
            finishGame({ survived_ms: 0, hits: 0, grazes: 0, shards: 0, trajectory: [] });
          }}
        >
          放弃突围（走备用分支）
        </button>
      </div>
    </div>
  );
}
