import type { StorySourceRef } from "../features/story/story.types";

export function SourceCard({ source, compact = false }: { source: StorySourceRef; compact?: boolean }) {
  const isSynthetic = source.source_type === "synthetic_test" || source.test_only;
  return (
    <article className={`source-card ${compact ? "source-card-compact" : ""}`}>
      <div className="source-card-icon">{isSynthetic ? "S" : "知"}</div>
      <div className="source-card-body">
        <div className="source-card-title">{source.title ?? "故事素材"}</div>
        <div className="source-card-meta">
          {isSynthetic ? "合成测试素材 · 非知乎真实帖子" : source.author_name ?? "知乎来源"}
          {source.source_id ? <span> · {source.source_id}</span> : null}
        </div>
        {!compact && source.excerpt ? <p>{source.excerpt}</p> : null}
      </div>
      {isSynthetic ? <span className="source-type-tag">DEMO</span> : source.url ? <a className="source-open" href={source.url} target="_blank" rel="noreferrer">原帖 ↗</a> : null}
    </article>
  );
}
