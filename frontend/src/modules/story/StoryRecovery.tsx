import { ClassicalPlaqueBadge, GoldenBrushSwoosh } from "../landing/GateDecorations";
import { XuanAmbientMotes } from "../landing/XuanAmbientMotes";
import "./opening-gate.css";

/** Shared bounded loading/error state for all archived story entry points. */
export function StoryRecovery({
  busy,
  error,
  message,
  busyTitle = "正在恢复你的故事",
  errorTitle = "故事生成中断",
  errorMessage = "你的故事还没有生成完成，可以继续生成。",
  busyActionLabel = "正在处理…",
  retryLabel = "继续尝试",
  onRetry,
  onBack,
}: {
  busy: boolean;
  error?: string | null;
  message?: string;
  busyTitle?: string;
  errorTitle?: string;
  errorMessage?: string;
  busyActionLabel?: string;
  retryLabel?: string;
  onRetry: () => void;
  onBack: () => void;
}) {
  return (
    <>
      <XuanAmbientMotes />
      <section className={`v2-card v2-recovery ${busy ? "is-busy" : "is-error"}`} aria-busy={busy}>
        <div
          className="v2-opening-gate__filament"
          aria-hidden="true"
          style={{ transform: `scaleX(${busy ? 0.56 : 0.24})` }}
        />
        <span className="v2-gate-corner v2-gate-corner--tl" aria-hidden="true" />
        <span className="v2-gate-corner v2-gate-corner--tr" aria-hidden="true" />
        <span className="v2-gate-corner v2-gate-corner--bl" aria-hidden="true" />
        <span className="v2-gate-corner v2-gate-corner--br" aria-hidden="true" />

        {busy ? (
          <div className="v2-recovery-head" role="status" aria-live="polite">
            <ClassicalPlaqueBadge text="旅途 · 续接中" />
            <h2 className="v2-h2">{busyTitle}</h2>
            <GoldenBrushSwoosh gradientId="v2RecoveryBusySwoosh" />
            <p className="v2-note">
              <span className="v2-gate-dots" aria-hidden="true">
                <i />
                <i />
                <i />
              </span>
              <span>{message || "正在读取存档并继续当前剧情…"}</span>
            </p>
            <div className="v2-recovery-bar" aria-hidden="true" />
          </div>
        ) : (
          <div className="v2-recovery-head" role="alert">
            <ClassicalPlaqueBadge text="岔路 · 暂歇" accent />
            <h2 className="v2-h2">{errorTitle}</h2>
            <GoldenBrushSwoosh gradientId="v2RecoveryErrSwoosh" />
            <p className="v2-note">{errorMessage}</p>
            {error && <p className="v2-recovery-detail">{error}</p>}
          </div>
        )}
        <div className="v2-recovery-actions">
          <button
            type="button"
            className={`v2-primary v2-start-story-btn ${busy ? "is-waiting" : "is-ready"}`}
            disabled={busy}
            onClick={onRetry}
          >
            <span className="v2-gate-cta__inner-ring" aria-hidden="true" />
            <span className="v2-gate-cta__sheen" aria-hidden="true" />
            <span className="v2-gate-cta__label">
              {busy ? busyActionLabel : retryLabel}
            </span>
            {!busy && (
              <svg className="v2-gate-cta__chevron" viewBox="0 0 12 20" fill="none" aria-hidden="true">
                <path
                  d="M2.2 2.4L9.8 10L2.2 17.6"
                  stroke="currentColor"
                  strokeWidth="1.55"
                  strokeLinecap="round"
                  strokeLinejoin="round"
                />
              </svg>
            )}
          </button>
          <button type="button" className="v2-secondary-btn" onClick={onBack}>返回故事存档</button>
        </div>
      </section>
    </>
  );
}
