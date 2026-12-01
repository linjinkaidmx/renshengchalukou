// 第一幕序章加载与启程门禁：与封面「人生岔路口」及全站宣纸青绿 · 墨玉鎏金设计语言同源。
// 包含古典海棠牌匾徽标、鎏金毛笔波纹、四步实时节点轨、墨玉鎏金主按钮（内框线 + 斜光扫过 + 点击涟漪）及流式草稿预览。

import { useEffect, useRef, useState, type CSSProperties, type MouseEvent } from "react";
import { formatReadingParagraphs } from "../../shared/paginateNarrative";
import { ClassicalPlaqueBadge, GoldenBrushSwoosh } from "./GateDecorations";
import "./opening-gate.css";

interface OpeningGateProps {
  ready: boolean;
  exiting: boolean;
  stage?: string | null;
  progressPct?: number | null;
  statusMessage?: string | null;
  genreLabel?: string | null;
  previewPages?: string[];
  liveText?: string | null;
  draftIndex?: number;
  onDraftIndexChange?: (nextIndex: number) => void;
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
  { key: "search", label: "寻迹" },
  { key: "digest", label: "拆解" },
  { key: "write", label: "落笔" },
  { key: "ready", label: "成卷" },
] as const;

function resolveMilestoneIndex(
  stage: string | null | undefined,
  ready: boolean,
  hasDraftPages: boolean,
): number {
  if (ready) return 3;
  const s = (stage || "").trim().toLowerCase();
  if (s === "ready" || s === "committing" || s === "ledger" || s === "validating_choices") return 3;
  if (hasDraftPages || s === "writing" || s === "materials_ready" || s === "rewrite_story" || s === "polish_story") {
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
  draftPageCount: number,
): number | null {
  if (ready) return 100;
  if (typeof explicitPct === "number" && Number.isFinite(explicitPct) && explicitPct > 0) {
    return Math.max(10, Math.min(96, explicitPct));
  }
  const s = (stage || "").trim().toLowerCase();
  if (s === "ready" || s === "committing") return 95;
  if (s === "ledger" || s === "validating_choices") return 90;
  if (draftPageCount > 0 || s === "writing") {
    return Math.min(92, 72 + draftPageCount * 4);
  }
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
  statusMessage,
  genreLabel,
  previewPages = [],
  liveText,
  draftIndex = 0,
  onDraftIndexChange,
  onStart,
  onOpenMiniGame,
}: OpeningGateProps) {
  const [ripples, setRipples] = useState<RippleItem[]>([]);
  const rippleTimeoutsRef = useRef<Set<number>>(new Set());
  const livePreviewText = liveText?.trim() ? liveText : "";
  const hasLivePreview = Boolean(livePreviewText);
  const visiblePreviewPages = hasLivePreview ? [...previewPages, livePreviewText] : previewPages;
  const safeDraftIndex = Math.min(draftIndex, Math.max(0, visiblePreviewPages.length - 1));
  const hasPreview = visiblePreviewPages.length > 0;
  const activeStepIdx = resolveMilestoneIndex(stage, ready, hasPreview);
  const effectivePct = resolveStageProgressPct(stage, progressPct, ready, previewPages.length);
  const filamentScale = ready ? 1 : effectivePct !== null ? Math.max(0.14, effectivePct / 100) : 0.34;
  const milestoneProgress = ready ? 1 : activeStepIdx / (OPENING_MILESTONES.length - 1);
  const displayedStatus = ready
    ? "场景、人物与对白已备妥，随时可以步入故事舞台。"
    : statusMessage || "正在准备第一幕正文…";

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
      className={`v2-card v2-story v2-opening-gate ${ready ? "is-ready" : "is-loading"} ${hasPreview ? "has-preview" : ""} ${exiting ? "is-exiting" : ""}`}
      aria-label="第一幕正文准备"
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
          {ready ? "山路已开，静候启程" : "正在为你梳理第一幕正文"}
        </h2>
        <GoldenBrushSwoosh gradientId="v2OpeningSwooshGrad" />
        {genreLabel && (
          <p className="v2-gate-subtitle">
            <span>{genreLabel}</span>
            <span className="v2-gate-subtitle-dot" aria-hidden="true" />
            <span>{ready ? "第一幕正文已生成完成" : "真实经历编织中"}</span>
          </p>
        )}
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
      </div>

      {/* 若后端流式推来草稿页，呈现柔和内嵌宣纸阅览框 */}
      {hasPreview && (
        <div className="v2-gate-preview">
          <div className="v2-narrative">
            {formatReadingParagraphs(visiblePreviewPages[safeDraftIndex] ?? "").map((p, i) => (
              <p key={i}>{p}</p>
            ))}
          </div>
          <div className="v2-pager">
            <button
              type="button"
              className="v2-pager-btn"
              disabled={safeDraftIndex === 0}
              onClick={() => onDraftIndexChange?.(Math.max(0, safeDraftIndex - 1))}
            >
              上一页
            </button>
            <span aria-live="polite">
              {hasLivePreview && safeDraftIndex === visiblePreviewPages.length - 1
                ? `第 ${safeDraftIndex + 1} 页 · 正在生成`
                : `第 ${safeDraftIndex + 1} 页 / 已生成 ${previewPages.length} 页${hasLivePreview ? " · 下一页生成中" : ""}`}
            </span>
            <button
              type="button"
              className="v2-pager-btn primary"
              disabled={safeDraftIndex >= visiblePreviewPages.length - 1}
              onClick={() => onDraftIndexChange?.(Math.min(visiblePreviewPages.length - 1, safeDraftIndex + 1))}
            >
              下一页
            </button>
          </div>
        </div>
      )}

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
            ? "点击后将渐出序章并步入互动故事舞台"
            : onOpenMiniGame
              ? "等待期间可随时玩一局小游戏，AI 后台持续生成，完成后自动进入第一幕"
              : "等待第一幕正文准备完成后即可点击开启"}
        </p>
      </div>
    </section>
  );
}
