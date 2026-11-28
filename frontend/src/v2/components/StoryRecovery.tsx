/** Shared bounded loading/error state for all archived story entry points. */
export function StoryRecovery({ busy, error, message, onRetry, onBack }: {
  busy: boolean;
  error?: string | null;
  message?: string;
  onRetry: () => void;
  onBack: () => void;
}) {
  return (
    <section className="v2-card v2-recovery" aria-busy={busy}>
      {busy ? (
        <div role="status" aria-live="polite">
          <h2 className="v2-h2">正在恢复你的故事</h2>
          <p className="v2-note">{message || "正在读取存档并继续当前剧情…"}</p>
          <div className="v2-recovery-bar" aria-hidden="true" />
        </div>
      ) : (
        <div role="alert">
          <h2 className="v2-h2">故事生成中断</h2>
          <p className="v2-note">你的故事还没有生成完成，可以继续生成。</p>
          {error && <p className="v2-recovery-detail">{error}</p>}
        </div>
      )}
      <div className="v2-recovery-actions">
        <button type="button" className="v2-primary" disabled={busy} onClick={onRetry}>
          {busy ? "正在恢复…" : "重新生成当前剧情"}
        </button>
        <button type="button" className="v2-secondary-btn" onClick={onBack}>返回故事存档</button>
      </div>
    </section>
  );
}
