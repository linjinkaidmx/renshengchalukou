// 第一幕准备与启程门禁：等待期间只展示中性进度，不展示任何未完成的剧情正文。
// 保留宣纸青绿视觉与四步准备进度；故事内容只在第一幕完整就绪后进入。

import { useEffect, useRef, useState, type CSSProperties, type MouseEvent } from "react";
import { ClassicalPlaqueBadge, GoldenBrushSwoosh } from "../landing/GateDecorations";
import { getSafeOpeningStatusMessage } from "./openingStatus";
import "./opening-gate.css";

interface OpeningGateProps {
  ready: boolean;
  exiting: boolean;
  stage?: string | null;
  progressPct?: number | null;
  onStart: () => void;
  onOpenMiniGame?: (mode: "picker" | "random") => void;
}

interface RippleItem {
  id: number;
  x: number;
  y: number;
  size: number;
}

const OPENING_MILESTONES = [
  { key: "search", label: "准备素材" },
  { key: "digest", label: "整理线索" },
  { key: "write", label: "编织故事" },
  { key: "ready", label: "完成检查" },
] as const;

// 等待期间轮换的氛围文案：只描述产品与等待本身，绝不泄露未完成的剧情内容。
const WAITING_AMBIENT_LINES = [
  "每一次选择，都在悄悄改写人生的岔路。",
  "这些故事，都取材于知乎上真实的人生。",
  "人生没有标准答案，只有不同的方向。",
  "慢一点，好的故事值得等待。",
  "你此刻的等待，也是故事的一部分。",
  "每一个结局背后，都藏着千万个真实的选择。",
] as const;

function formatElapsed(seconds: number): string {
  if (seconds < 1) return "刚刚开始";
  if (seconds < 60) return `已等待 ${seconds} 秒`;
  const m = Math.floor(seconds / 60);
  const s = seconds % 60;
  return `已等待 ${m} 分 ${String(s).padStart(2, "0")} 秒`;
}

// 等待态“呼吸感”：轮换氛围文案 + 累计等待时长，让门禁页不再死寂。
function useWaitingPulse(active: boolean) {
  const [ambientIdx, setAmbientIdx] = useState(0);
  const [elapsed, setElapsed] = useState(0);
  useEffect(() => {
    if (!active) return;
    setElapsed(0);
    const start = Date.now();
    const ambientTimer = window.setInterval(() => {
      setAmbientIdx((i) => (i + 1) % WAITING_AMBIENT_LINES.length);
    }, 4600);
    const elapsedTimer = window.setInterval(() => {
      setElapsed(Math.floor((Date.now() - start) / 1000));
    }, 1000);
    return () => {
      window.clearInterval(ambientTimer);
      window.clearInterval(elapsedTimer);
    };
  }, [active]);
  return { ambientLine: WAITING_AMBIENT_LINES[ambientIdx], elapsed };
}

function resolveMilestoneIndex(
  stage: string | null | undefined,
  ready: boolean,
): number {
  if (ready) return 3;
  const s = (stage || "").trim().toLowerCase();
  if (s === "ready" || s === "committing" || s === "ledger" || s === "validating_choices") return 3;
  if (s === "writing" || s === "materials_ready" || s === "rewrite_story" || s === "polish_story" || s === "extract_branches") {
    return 2;
  }
  if (s === "digesting" || s === "extract_protagonist" || s === "completeness_check" || s === "base_post_locked") {
    return 1;
  }
  return 0;
}

function resolveStageProgressPct(
  stage: string | null | undefined,
  explicitPct: number | null | undefined,
  ready: boolean,
): number | null {
  if (ready) return 100;
  if (typeof explicitPct === "number" && Number.isFinite(explicitPct) && explicitPct > 0) {
    return Math.max(10, Math.min(96, explicitPct));
  }
  const s = (stage || "").trim().toLowerCase();
  if (s === "ready" || s === "committing") return 95;
  if (s === "ledger" || s === "validating_choices") return 90;
  if (s === "writing" || s === "rewrite_story" || s === "polish_story" || s === "extract_branches") return 76;
  if (s === "materials_ready") return 66;
  if (s === "digesting") return 42;
  if (s === "searching" || s === "planning" || s === "waiting") return 20;
  return null;
}

export function OpeningGate({
  ready,
  exiting,
  stage,
  progressPct,
  onStart,
  onOpenMiniGame,
}: OpeningGateProps) {
  const [ripples, setRipples] = useState<RippleItem[]>([]);
  const rippleTimeoutsRef = useRef<Set<number>>(new Set());
  const activeStepIdx = resolveMilestoneIndex(stage, ready);
  const effectivePct = resolveStageProgressPct(stage, progressPct, ready);
  const filamentScale = ready ? 1 : effectivePct !== null ? Math.max(0.14, effectivePct / 100) : 0.34;
  const milestoneProgress = ready ? 1 : activeStepIdx / (OPENING_MILESTONES.length - 1);
  const displayedStatus = getSafeOpeningStatusMessage(stage, ready);
  const waitingActive = !ready && !exiting;
  const { ambientLine, elapsed } = useWaitingPulse(waitingActive);

  useEffect(() => () => {
    rippleTimeoutsRef.current.forEach((timeoutId) => window.clearTimeout(timeoutId));
    rippleTimeoutsRef.current.clear();
  }, []);

  const handleCtaClick = (e: MouseEvent<HTMLButtonElement>) => {
    if (!ready || exiting) return;
    const rect = e.currentTarget.getBoundingClientRect();
    const size = Math.max(rect.width, rect.height) * 0.55;
    const x = (e.clientX ? e.clientX - rect.left : rect.width / 2) - size / 2;
    const y = (e.clientY ? e.clientY - rect.top : rect.height / 2) - size / 2;
    const id = Date.now() + Math.random();
    setRipples((prev) => [...prev.slice(-2), { id, x, y, size }]);
    const timeoutId = window.setTimeout(() => {
      rippleTimeoutsRef.current.delete(timeoutId);
      setRipples((prev) => prev.filter((item) => item.id !== id));
    }, 660);
    rippleTimeoutsRef.current.add(timeoutId);
    onStart();
  };

  return (
    <section
      className={`v2-card v2-story v2-opening-gate ${ready ? "is-ready" : "is-loading"} ${exiting ? "is-exiting" : ""}`}
      aria-label="第一幕准备"
    >
      {/* 顶缘细金进度丝（呼应舞台对话框 gal-dialog-filament） */}
      <div
        className="v2-opening-gate__filament"
        aria-hidden="true"
        style={{ transform: `scaleX(${filamentScale})` }}
      />
      {/* 四角微金菱点装饰 */}
      <span className="v2-gate-corner v2-gate-corner--tl" aria-hidden="true" />
      <span className="v2-gate-corner v2-gate-corner--tr" aria-hidden="true" />
      <span className="v2-gate-corner v2-gate-corner--bl" aria-hidden="true" />
      <span className="v2-gate-corner v2-gate-corner--br" aria-hidden="true" />

      <header className="v2-opening-gate-head">
        <ClassicalPlaqueBadge
          text={ready ? "第一幕 · 已就绪" : "第一幕 · 序章"}
          accent={ready}
        />
        <h2 className="v2-gate-title">
          {ready ? "山路已开，静候启程" : "正在为你准备第一幕"}
        </h2>
        <GoldenBrushSwoosh gradientId="v2OpeningSwooshGrad" />
        <p className="v2-gate-subtitle">
          {ready ? "第一幕已准备完成" : "未完成的故事内容会先保留，准备好后再开启"}
        </p>
      </header>

      {/* 四段式旅途推进节点轨 */}
      <ol
        className="v2-gate-milestones"
        aria-label="第一幕筹备进度"
        style={{ "--v2-gate-progress": milestoneProgress } as CSSProperties}
      >
        {OPENING_MILESTONES.map((step, idx) => {
          const isDone = ready || idx < activeStepIdx;
          const isActive = !ready && idx === activeStepIdx;
          return (
            <li
              key={step.key}
              className={`v2-gate-step ${isDone ? "is-done" : ""} ${isActive ? "is-active" : ""}`}
              aria-current={isActive ? "step" : undefined}
            >
              <span className="v2-gate-step-diamond" aria-hidden="true" />
              <span className="v2-gate-step-label">{step.label}</span>
            </li>
          );
        })}
      </ol>

      {/* 实时状态文案与青玉鎏金流光进度条 */}
      <div className="v2-gate-status-block">
        <p key={displayedStatus} className="v2-opening-gate-status" role="status" aria-live="polite">
          {ready ? (
            <span className="v2-gate-ready-star" aria-hidden="true">✦</span>
          ) : (
            <span className="v2-gate-dots" aria-hidden="true">
              <i />
              <i />
              <i />
            </span>
          )}
          <span>{displayedStatus}</span>
        </p>

        <div className={`v2-opening-gate-progress ${ready ? "is-complete" : ""}`} aria-hidden="true">
          <div
            className={`v2-opening-gate-progress-fill ${effectivePct === null ? "is-indeterminate" : ""}`}
            style={effectivePct !== null ? { width: `${effectivePct}%` } : undefined}
          />
        </div>

        {waitingActive && (
          <div className="v2-gate-waiting-meta" aria-hidden="true">
            <span className="v2-gate-waiting-line" key={ambientLine}>{ambientLine}</span>
            <span className="v2-gate-waiting-sep">·</span>
            <span className="v2-gate-waiting-elapsed">{formatElapsed(elapsed)}</span>
          </div>
        )}
      </div>

      {/* 墨玉牌匾主按钮 + 等待期小游戏入口（不中断后台 AI 生成） */}
      <div className="v2-opening-gate-actions">
        {onOpenMiniGame && !ready && !exiting ? (
          <div className="v2-gate-minigame-entry">
            <button
              type="button"
              className="v2-gate-minigame-btn"
              onClick={() => onOpenMiniGame("picker")}
            >
              <span className="v2-gate-minigame-btn__ring" aria-hidden="true" />
              <span className="v2-gate-minigame-btn__icon" aria-hidden="true">🎮</span>
              <span className="v2-gate-minigame-btn__label">玩一局小游戏</span>
            </button>
            <button
              type="button"
              className="v2-gate-minigame-random"
              onClick={() => onOpenMiniGame("random")}
            >
              🎲 随机开玩
            </button>
          </div>
        ) : null}

        <button
          type="button"
          className={`v2-primary v2-start-story-btn ${ready ? "is-ready" : "is-waiting"}`}
          disabled={!ready || exiting}
          onClick={handleCtaClick}
        >
          <span className="v2-gate-cta__inner-ring" aria-hidden="true" />
          <span className="v2-gate-cta__sheen" aria-hidden="true" />
          {ripples.map((r) => (
            <span
              key={r.id}
              className="v2-gate-cta__ripple"
              aria-hidden="true"
              style={{ left: r.x, top: r.y, width: r.size, height: r.size }}
            />
          ))}
          <span className="v2-gate-cta__label">开始你的故事</span>
          <svg
            className="v2-gate-cta__chevron"
            viewBox="0 0 12 20"
            fill="none"
            aria-hidden="true"
          >
            <path
              d="M2.2 2.4L9.8 10L2.2 17.6"
              stroke="currentColor"
              strokeWidth="1.55"
              strokeLinecap="round"
              strokeLinejoin="round"
            />
          </svg>
        </button>
        <p className="v2-opening-gate-hint">
          {ready
            ? "点击后步入互动故事舞台"
            : onOpenMiniGame
              ? "等待时可以玩一局小游戏，故事准备好后会提示你"
              : "第一幕准备完成后即可开始"}
        </p>
      </div>
    </section>
  );
}
