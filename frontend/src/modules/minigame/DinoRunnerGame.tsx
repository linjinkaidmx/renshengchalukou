import { useCallback, useEffect, useRef, useState } from "react";
import { minigameSfx } from "./minigameAudio";
import { makePrng } from "./prng";

interface Obstacle {
  x: number;
  y: number;
  w: number;
  h: number;
  kind: "cactus_s" | "cactus_d" | "bird";
  flapPhase: number;
  hit: boolean;
}

interface Star {
  x: number;
  y: number;
  r: number;
  collected: boolean;
}

interface Dust {
  x: number;
  y: number;
  vx: number;
  vy: number;
  life: number;
  color: string;
}

interface DinoRunnerGameProps {
  sessionId: string;
  challenge: Record<string, unknown>;
  busy?: boolean;
  onSubmit: (answer: Record<string, unknown>) => void;
}

/**
 * 极速小恐龙快跑（借鉴 Chrome 经典小恐龙 × 4399 横版酷跑）：
 * Space / ↑ / 点击跳跃越过地面仙人掌路障；按住 ↓ / 下蹲键低姿躲过低空无人机飞鸟。
 */
export function DinoRunnerGame({
  sessionId,
  challenge,
  busy = false,
  onSubmit,
}: DinoRunnerGameProps) {
  const seed = Number(challenge.seed ?? 512003);
  const durationMs = Number(challenge.duration_ms ?? 18000);
  const targetDistance = Number(challenge.target_distance ?? 420);
  const maxHits = Number(challenge.max_hits ?? 1);
  const themeLabel = typeof challenge.theme_label === "string" ? challenge.theme_label : "全力冲刺";

  const canvasRef = useRef<HTMLCanvasElement | null>(null);
  const [phase, setPhase] = useState<"playing" | "done">("playing");
  const [hud, setHud] = useState({
    distance: 0,
    shieldLeft: maxHits + 1,
    speedMul: 1.0,
    stars: 0,
    ducking: false,
  });

  const duckHeldRef = useRef(false);
  const jumpBufferRef = useRef(0);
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
    (payload: {
      distance: number;
      survived_ms: number;
      hits: number;
      jumps: number;
      ducks: number;
      events: Array<[number, string]>;
    }) => {
      if (submittedRef.current) return;
      submittedRef.current = true;
      setPhase("done");
      onSubmitRef.current(payload);
    },
    [],
  );

  const queueJump = useCallback(() => {
    if (busyRef.current || submittedRef.current) return;
    jumpBufferRef.current = performance.now();
  }, []);

  const setDucking = useCallback((active: boolean) => {
    duckHeldRef.current = active;
  }, []);

  useEffect(() => {
    submittedRef.current = false;
    duckHeldRef.current = false;
    jumpBufferRef.current = 0;

    const onKeyDown = (event: KeyboardEvent) => {
      if (busyRef.current || submittedRef.current) return;
      if (event.metaKey || event.ctrlKey || event.altKey) return;
      const key = event.key.toLowerCase();
      if (key === " " || event.code === "Space" || key === "arrowup" || key === "w") {
        const target = event.target;
        if (target instanceof HTMLElement && target.closest("button, input, a")) return;
        event.preventDefault();
        queueJump();
      } else if (key === "arrowdown" || key === "s") {
        event.preventDefault();
        setDucking(true);
      }
    };
    const onKeyUp = (event: KeyboardEvent) => {
      const key = event.key.toLowerCase();
      if (key === "arrowdown" || key === "s") {
        setDucking(false);
      }
    };
    window.addEventListener("keydown", onKeyDown);
    window.addEventListener("keyup", onKeyUp);
    return () => {
      window.removeEventListener("keydown", onKeyDown);
      window.removeEventListener("keyup", onKeyUp);
    };
  }, [queueJump, sessionId, setDucking]);

  useEffect(() => {
    const canvas = canvasRef.current;
    if (!canvas) return;
    const rand = makePrng(seed);
    const W = 620;
    const H = 290;
    const GROUND_Y = 236;
    canvas.width = W;
    canvas.height = H;
    const ctx = canvas.getContext("2d");

    const dinoX = 76;
    const standW = 34;
    const standH = 44;
    const duckW = 46;
    const duckH = 26;

    let dinoY = GROUND_Y - standH;
    let dinoVy = 0;
    let onGround = true;
    let wasDucking = false;
    let invulnMs = 0;
    let distance = 0;
    let nextMilestone = 100;
    let hits = 0;
    let jumps = 0;
    let ducks = 0;
    let starsCount = 0;
    let spawnAccMs = 450;
    let starAccMs = 1500;
    let groundOffset = 0;
    let cityOffset = 0;

    const obstacles: Obstacle[] = [];
    const stars: Star[] = [];
    const dusts: Dust[] = [];
    const events: Array<[number, string]> = [[0, "start"]];
    const bgStars = Array.from({ length: 28 }, () => ({
      x: rand() * W,
      y: 18 + rand() * 110,
      r: 0.9 + rand() * 1.4,
    }));

    const startTime = performance.now();
    let prevTime = startTime;
    let hudAcc = 0;
    let rafId = 0;

    const tick = (now: number) => {
      if (submittedRef.current) return;
      const dtMs = Math.min(44, Math.max(4, now - prevTime));
      const dt = dtMs / 1000;
      prevTime = now;
      const elapsedMs = now - startTime;

      const speedFactor = 1 + Math.min(0.85, elapsedMs / 16000);
      const runSpeedPx = 310 * speedFactor;
      distance += (runSpeedPx * dt) / 11.2;
      groundOffset = (groundOffset + runSpeedPx * dt) % 40;
      cityOffset = (cityOffset + runSpeedPx * 0.25 * dt) % 120;

      if (distance >= nextMilestone) {
        nextMilestone += 100;
        minigameSfx.playDinoMilestone();
      }

      const holdingDuck = duckHeldRef.current;
      if (holdingDuck && onGround && !wasDucking) {
        ducks += 1;
        minigameSfx.playDinoDuck();
        events.push([Math.round(elapsedMs), "duck"]);
      }
      wasDucking = holdingDuck && onGround;

      // 跳跃预输入缓冲（90ms 宽容窗口）
      if (onGround && now - jumpBufferRef.current <= 90) {
        jumpBufferRef.current = 0;
        onGround = false;
        dinoVy = -585;
        jumps += 1;
        minigameSfx.playDinoJump();
        events.push([Math.round(elapsedMs), "jump"]);
        for (let k = 0; k < 6; k += 1) {
          dusts.push({
            x: dinoX + 10 + rand() * 14,
            y: GROUND_Y - 2,
            vx: -40 - rand() * 70,
            vy: -20 - rand() * 50,
            life: 260,
            color: "#94a3b8",
          });
        }
      }

      const curH = !onGround ? standH : holdingDuck ? duckH : standH;
      const curW = !onGround ? standW : holdingDuck ? duckW : standW;

      if (!onGround) {
        const gravity = holdingDuck ? 2850 : 1780;
        dinoVy += gravity * dt;
        dinoY += dinoVy * dt;
        if (dinoY >= GROUND_Y - standH) {
          dinoY = GROUND_Y - standH;
          dinoVy = 0;
          onGround = true;
          for (let k = 0; k < 5; k += 1) {
            dusts.push({
              x: dinoX + 8 + rand() * 18,
              y: GROUND_Y - 2,
              vx: (rand() - 0.5) * 90,
              vy: -15 - rand() * 35,
              life: 220,
              color: "#6ee7b7",
            });
          }
        }
      } else {
        dinoY = GROUND_Y - curH;
      }

      if (invulnMs > 0) invulnMs = Math.max(0, invulnMs - dtMs);

      spawnAccMs += dtMs;
      const spawnInterval = Math.max(720, 1280 - elapsedMs * 0.025);
      if (spawnAccMs >= spawnInterval) {
        spawnAccMs = 0;
        const roll = rand();
        if (elapsedMs > 2500 && roll < 0.34) {
          // 低空飞鸟无人机（站立会撞，下蹲或大跳可过）
          obstacles.push({
            x: W + 24,
            y: GROUND_Y - 56,
            w: 40,
            h: 22,
            kind: "bird",
            flapPhase: rand() * 6,
            hit: false,
          });
        } else if (roll < 0.68) {
          obstacles.push({
            x: W + 24,
            y: GROUND_Y - 40,
            w: 24,
            h: 40,
            kind: "cactus_s",
            flapPhase: 0,
            hit: false,
          });
        } else {
          obstacles.push({
            x: W + 24,
            y: GROUND_Y - 46,
            w: 42,
            h: 46,
            kind: "cactus_d",
            flapPhase: 0,
            hit: false,
          });
        }
      }

      starAccMs += dtMs;
      if (starAccMs >= 2200) {
        starAccMs = 0;
        stars.push({
          x: W + 20,
          y: GROUND_Y - (rand() < 0.5 ? 78 : 42),
          r: 8,
          collected: false,
        });
      }

      // 碰撞判定（适度内缩 hitbox，提升动作公平手感）
      const hbX = dinoX + 6;
      const hbY = dinoY + 5;
      const hbW = curW - 12;
      const hbH = curH - 8;

      for (let i = obstacles.length - 1; i >= 0; i -= 1) {
        const ob = obstacles[i];
        ob.x -= runSpeedPx * dt;
        ob.flapPhase += dt * 12;
        if (ob.x + ob.w < -40) {
          obstacles.splice(i, 1);
          continue;
        }
        if (
          !ob.hit &&
          invulnMs <= 0 &&
          hbX < ob.x + ob.w - 4 &&
          hbX + hbW > ob.x + 4 &&
          hbY < ob.y + ob.h - 3 &&
          hbY + hbH > ob.y + 3
        ) {
          ob.hit = true;
          hits += 1;
          invulnMs = 950;
          minigameSfx.playDamageHit();
          events.push([Math.round(elapsedMs), "hit"]);
          for (let k = 0; k < 10; k += 1) {
            const ang = (Math.PI * 2 * k) / 10;
            dusts.push({
              x: dinoX + curW * 0.5,
              y: dinoY + curH * 0.5,
              vx: Math.cos(ang) * 140,
              vy: Math.sin(ang) * 140,
              life: 320,
              color: "#fb7185",
            });
          }
          if (hits > maxHits) {
            finishGame({
              distance: Math.round(distance),
              survived_ms: Math.round(elapsedMs),
              hits,
              jumps,
              ducks,
              events,
            });
            return;
          }
        }
      }

      for (let i = stars.length - 1; i >= 0; i -= 1) {
        const st = stars[i];
        st.x -= runSpeedPx * dt;
        if (st.x < -30) {
          stars.splice(i, 1);
          continue;
        }
        if (
          !st.collected &&
          Math.hypot(dinoX + curW * 0.5 - st.x, dinoY + curH * 0.5 - st.y) <= st.r + 22
        ) {
          st.collected = true;
          starsCount += 1;
          distance += 12;
          minigameSfx.playCoinBurst();
          dusts.push({ x: st.x, y: st.y, vx: 0, vy: -50, life: 320, color: "#fde047" });
          stars.splice(i, 1);
        }
      }

      for (let i = dusts.length - 1; i >= 0; i -= 1) {
        const d = dusts[i];
        d.x += d.vx * dt;
        d.y += d.vy * dt;
        d.life -= dtMs;
        if (d.life <= 0) dusts.splice(i, 1);
      }

      // 绘制 Canvas
      if (ctx) {
        ctx.clearRect(0, 0, W, H);
        const sky = ctx.createLinearGradient(0, 0, 0, H);
        sky.addColorStop(0, "#09131c");
        sky.addColorStop(0.75, "#0f202c");
        sky.addColorStop(1, "#091018");
        ctx.fillStyle = sky;
        ctx.fillRect(0, 0, W, H);

        // 远景夜空星点
        ctx.fillStyle = "rgba(186, 230, 253, 0.55)";
        for (const bs of bgStars) {
          ctx.beginPath();
          ctx.arc(bs.x, bs.y, bs.r, 0, Math.PI * 2);
          ctx.fill();
        }

        // 中景都市剪影视差
        ctx.fillStyle = "rgba(16, 36, 48, 0.72)";
        for (let bx = -cityOffset; bx < W + 120; bx += 120) {
          ctx.fillRect(bx, GROUND_Y - 58, 34, 58);
          ctx.fillRect(bx + 42, GROUND_Y - 82, 28, 82);
          ctx.fillRect(bx + 76, GROUND_Y - 44, 38, 44);
        }

        // 霓虹地面与滚动刻度线
        ctx.strokeStyle = "#34d399";
        ctx.lineWidth = 2.5;
        ctx.beginPath();
        ctx.moveTo(0, GROUND_Y);
        ctx.lineTo(W, GROUND_Y);
        ctx.stroke();

        ctx.strokeStyle = "rgba(52, 211, 153, 0.25)";
        ctx.lineWidth = 1.5;
        for (let gx = -groundOffset; gx < W; gx += 40) {
          ctx.beginPath();
          ctx.moveTo(gx, GROUND_Y + 8);
          ctx.lineTo(gx + 16, GROUND_Y + 8);
          ctx.stroke();
        }

        // 微光加分星
        for (const st of stars) {
          ctx.save();
          ctx.fillStyle = "#fde047";
          ctx.shadowColor = "#facc15";
          ctx.shadowBlur = 12;
          ctx.beginPath();
          ctx.moveTo(st.x, st.y - st.r);
          ctx.lineTo(st.x + st.r, st.y);
          ctx.lineTo(st.x, st.y + st.r);
          ctx.lineTo(st.x - st.r, st.y);
          ctx.closePath();
          ctx.fill();
          ctx.restore();
        }

        // 障碍物（仙人掌路障 & 低空无人机飞鸟）
        for (const ob of obstacles) {
          ctx.save();
          if (ob.kind === "bird") {
            const wingY = Math.sin(ob.flapPhase) * 7;
            ctx.fillStyle = "#fb7185";
            ctx.shadowColor = "#f43f5e";
            ctx.shadowBlur = 10;
            ctx.beginPath();
            ctx.roundRect(ob.x + 4, ob.y + 6, ob.w - 8, 10, 4);
            ctx.fill();
            ctx.strokeStyle = "#fda4af";
            ctx.lineWidth = 3;
            ctx.beginPath();
            ctx.moveTo(ob.x + 12, ob.y + 8);
            ctx.lineTo(ob.x + 22, ob.y + 8 + wingY);
            ctx.lineTo(ob.x + 32, ob.y + 8);
            ctx.stroke();
          } else {
            ctx.fillStyle = "#f97316";
            ctx.shadowColor = "#fb923c";
            ctx.shadowBlur = 8;
            const pillars = ob.kind === "cactus_d" ? 2 : 1;
            for (let p = 0; p < pillars; p += 1) {
              const px = ob.x + p * 20;
              ctx.beginPath();
              ctx.roundRect(px + 4, ob.y, 12, ob.h, 4);
              ctx.fill();
              ctx.fillRect(px, ob.y + 12, 20, 6);
            }
          }
          ctx.restore();
        }

        // 小恐龙主角精灵（带奔跑摆腿与下蹲低姿形态）
        if (invulnMs <= 0 || Math.floor(invulnMs / 80) % 2 === 0) {
          ctx.save();
          ctx.fillStyle = "#34d399";
          ctx.shadowColor = "#10b981";
          ctx.shadowBlur = 14;

          if (holdingDuck && onGround) {
            // 低姿滑铲恐龙
            ctx.beginPath();
            ctx.roundRect(dinoX, dinoY + 4, duckW - 10, duckH - 6, 6);
            ctx.fill();
            ctx.beginPath();
            ctx.roundRect(dinoX + duckW - 18, dinoY + 2, 18, 14, 4);
            ctx.fill();
            ctx.fillStyle = "#064e3b";
            ctx.fillRect(dinoX + duckW - 9, dinoY + 6, 4, 4);
          } else {
            // 尾巴 + 躯干 + 头部 + 交替双腿
            ctx.fillRect(dinoX, dinoY + 18, 10, 10);
            ctx.beginPath();
            ctx.roundRect(dinoX + 6, dinoY + 12, 20, 22, 5);
            ctx.fill();
            ctx.beginPath();
            ctx.roundRect(dinoX + 14, dinoY, 20, 15, 4);
            ctx.fill();
            ctx.fillStyle = "#064e3b";
            ctx.fillRect(dinoX + 26, dinoY + 4, 4, 4);
            ctx.fillStyle = "#6ee7b7";
            const stride = onGround ? Math.sin(elapsedMs * 0.025) * 4 : 0;
            ctx.fillRect(dinoX + 10, dinoY + 34 + (stride > 0 ? -3 : 0), 5, 10);
            ctx.fillRect(dinoX + 19, dinoY + 34 + (stride <= 0 ? -3 : 0), 5, 10);
          }
          ctx.restore();
        }

        for (const d of dusts) {
          ctx.fillStyle = d.color;
          ctx.globalAlpha = Math.max(0, d.life / 320);
          ctx.fillRect(d.x - 2, d.y - 2, 4, 4);
          ctx.globalAlpha = 1;
        }
      }

      hudAcc += dtMs;
      if (hudAcc >= 75) {
        hudAcc = 0;
        setHud({
          distance: Math.round(distance),
          shieldLeft: Math.max(0, maxHits + 1 - hits),
          speedMul: Number(speedFactor.toFixed(1)),
          stars: starsCount,
          ducking: wasDucking,
        });
      }

      if (distance >= targetDistance || elapsedMs >= durationMs) {
        events.push([Math.round(elapsedMs), "finish"]);
        finishGame({
          distance: Math.round(distance),
          survived_ms: Math.round(elapsedMs),
          hits,
          jumps,
          ducks,
          events,
        });
        return;
      }

      rafId = window.requestAnimationFrame(tick);
    };

    rafId = window.requestAnimationFrame(tick);
    return () => window.cancelAnimationFrame(rafId);
  }, [durationMs, finishGame, maxHits, seed, sessionId, targetDistance]);

  const pct = Math.max(0, Math.min(100, Math.round((hud.distance / Math.max(1, targetDistance)) * 100)));

  return (
    <div className="minigame-body mg-dino-runner">
      <div className="mg-arcade-hud">
        <span className="mg-hud-badge is-passed">
          护盾：{"◆".repeat(hud.shieldLeft) || "破防"} · {themeLabel}
        </span>
        <div className="mg-inline-bar" aria-hidden="true">
          <div className="mg-inline-bar-fill is-emerald" style={{ width: `${pct}%` }} />
        </div>
        <span className="mg-hud-badge is-timer">
          里程 {hud.distance}m / {targetDistance}m · {hud.speedMul}x
        </span>
      </div>

      <div className="mg-canvas-frame is-neon-emerald">
        <canvas
          ref={canvasRef}
          className="mg-arcade-canvas"
          aria-label="极速小恐龙快跑画布，点击或按空格/上键跳跃，按下键低姿躲避飞鸟"
          onPointerDown={() => queueJump()}
        />
      </div>

      <div className="mg-dino-controls">
        <button
          type="button"
          className="mg-keycap mg-dino-btn is-jump"
          disabled={busy || phase !== "playing"}
          onPointerDown={(e) => {
            e.preventDefault();
            queueJump();
          }}
          onClick={() => queueJump()}
        >
          <span>跳跃越障</span>
          <kbd className="mg-kbd" aria-hidden="true">Space / ↑</kbd>
        </button>
        <button
          type="button"
          className={`mg-keycap mg-dino-btn is-duck ${hud.ducking ? "is-pressed" : ""}`}
          disabled={busy || phase !== "playing"}
          onPointerDown={(e) => {
            e.preventDefault();
            setDucking(true);
          }}
          onPointerUp={() => setDucking(false)}
          onPointerLeave={() => setDucking(false)}
          onPointerCancel={() => setDucking(false)}
        >
          <span>低姿下蹲 / 速降</span>
          <kbd className="mg-kbd" aria-hidden="true">↓</kbd>
        </button>
        <button
          type="button"
          className="minigame-secondary"
          disabled={busy || phase !== "playing"}
          onClick={() => {
            minigameSfx.playReset();
            finishGame({ distance: 0, survived_ms: 0, hits: 0, jumps: 0, ducks: 0, events: [] });
          }}
        >
          跳过挑战
        </button>
      </div>
    </div>
  );
}
