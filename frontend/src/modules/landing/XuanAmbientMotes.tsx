// 宣纸微尘光斑氛围画布：复刻封面「人生岔路口」app.js 的暖金与青岚飘浮微尘动效。
// 遵循 prefers-reduced-motion，并在无 Canvas 2D 环境（如 jsdom 单测）下静默退化。

import { useEffect, useRef } from "react";

interface DustMote {
  x: number;
  y: number;
  r: number;
  vx: number;
  vy: number;
  phase: number;
  alpha: number;
  warm: boolean;
}

const MOTE_COUNT = 22;

export function XuanAmbientMotes({ className = "v2-xuan-motes" }: { className?: string }) {
  const canvasRef = useRef<HTMLCanvasElement | null>(null);

  useEffect(() => {
    const canvas = canvasRef.current;
    if (!canvas) return;
    if (window.matchMedia?.("(prefers-reduced-motion: reduce)").matches) return;

    let ctx: CanvasRenderingContext2D | null = null;
    try {
      ctx = canvas.getContext("2d");
    } catch {
      return;
    }
    if (!ctx) return;

    let width = 0;
    let height = 0;
    let dpr = 1;
    let rafId = 0;
    const motes: DustMote[] = [];

    const resize = () => {
      dpr = Math.min(window.devicePixelRatio || 1, 2);
      width = canvas.clientWidth || window.innerWidth;
      height = canvas.clientHeight || window.innerHeight;
      canvas.width = Math.max(1, Math.round(width * dpr));
      canvas.height = Math.max(1, Math.round(height * dpr));
      ctx?.setTransform(dpr, 0, 0, dpr, 0, 0);
    };

    const createMote = (randomY: boolean): DustMote => ({
      x: Math.random() * Math.max(width, 320),
      y: randomY ? Math.random() * Math.max(height, 320) : height + 10,
      r: 0.9 + Math.random() * 1.9,
      vx: 0.08 + Math.random() * 0.22,
      vy: -(0.06 + Math.random() * 0.18),
      phase: Math.random() * Math.PI * 2,
      alpha: 0.14 + Math.random() * 0.24,
      warm: Math.random() > 0.34,
    });

    resize();
    for (let i = 0; i < MOTE_COUNT; i += 1) {
      motes.push(createMote(true));
    }

    window.addEventListener("resize", resize, { passive: true });

    let t = 0;
    const tick = () => {
      t += 0.012;
      ctx.clearRect(0, 0, width, height);

      for (const m of motes) {
        m.x += m.vx + Math.sin(t + m.phase) * 0.12;
        m.y += m.vy;

        if (m.y < -12 || m.x > width + 12) {
          m.x = Math.random() * width * 0.85;
          m.y = height + 8;
        }

        const pulse = 0.65 + 0.35 * Math.sin(t * 1.3 + m.phase);
        const a = m.alpha * pulse;
        const radius = m.r * 2.4;
        const grad = ctx.createRadialGradient(m.x, m.y, 0, m.x, m.y, radius);
        if (m.warm) {
          grad.addColorStop(0, `rgba(255, 244, 218, ${a})`);
          grad.addColorStop(1, "rgba(255, 244, 218, 0)");
        } else {
          grad.addColorStop(0, `rgba(218, 238, 232, ${a * 0.88})`);
          grad.addColorStop(1, "rgba(218, 238, 232, 0)");
        }

        ctx.fillStyle = grad;
        ctx.beginPath();
        ctx.arc(m.x, m.y, radius, 0, Math.PI * 2);
        ctx.fill();
      }

      rafId = window.requestAnimationFrame(tick);
    };

    rafId = window.requestAnimationFrame(tick);

    return () => {
      window.cancelAnimationFrame(rafId);
      window.removeEventListener("resize", resize);
    };
  }, []);

  return <canvas ref={canvasRef} className={className} aria-hidden="true" />;
}
