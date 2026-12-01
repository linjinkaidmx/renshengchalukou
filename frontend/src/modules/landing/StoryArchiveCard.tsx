import type { StoryRun } from "../../shared/types";
import { Link } from "react-router-dom";
import { v2Api } from "../../shared/api";
import { FALLBACK_GENRES, getGenreLabel } from "../../shared/genres";
import "./StoryArchiveCard.css";

const statusLabels: Record<StoryRun["status"], string> = {
  intent: "待生成", opening: "开局准备中", selecting_opening: "待选择开局",
  running: "进行中", completed: "已完结", archived: "已归档",
};

function formatTime(value?: string): string {
  if (!value) return "—";
  const d = new Date(value);
  if (!Number.isFinite(d.getTime())) return "—";
  const pad = (n: number) => String(n).padStart(2, "0");
  return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())} ${pad(d.getHours())}:${pad(d.getMinutes())}`;
}

export function ArchiveTime({ value }: { value: string }) {
  return <time dateTime={value}>{formatTime(value)}</time>;
}

export function StoryArchiveCard({ run, href }: { run: StoryRun; href: string }) {
  const root = run.tree?.nodes[run.tree.root_id];
  const opening = (root?.narrative || root?.pages?.join(" ") || "").replace(/\s+/g, " ").trim();
  const genre = run.story_type || getGenreLabel(FALLBACK_GENRES, run.intent?.genre);
  const title = run.title || `${genre} · 待生成`;
  const preview = run.opening_preview ?? (opening ? (opening.length > 60 ? opening.slice(0, 59) + "…" : opening) : null);
  const current = run.tree?.nodes[run.tree.current_node_id];
  const total = Math.max(0, run.total_stages ?? run.budget?.target_nodes ?? 0);
  const stage = Math.min(total, Math.max(0, run.current_stage ?? current?.depth ?? 0));
  const completed = run.status === "completed";
  const percent = completed ? 100 : total > 0 ? Math.min(99, Math.round(stage / total * 100)) : 0;
  const started = Boolean(root?.narrative?.trim() || root?.pages?.some((page) => page.trim()) || preview);
  const markPlayed = () => { void v2Api.markPlayed(run.run_id).catch(() => {}); };
  return (
    <article className="story-archive-card">
      <div className="story-archive-heading">
        <span className="story-archive-genre">{genre}</span>
        <span className={`story-archive-status${completed ? " is-complete" : ""}`}>
          {statusLabels[run.status] || "未完成"}
        </span>
      </div>
      <h3><Link to={href} onClick={markPlayed}>{title}</Link></h3>
      <p className="story-archive-preview">{preview || "故事开局尚未生成，继续游玩即可接着准备。"}</p>
      <div className="story-archive-progress">
        <div className="story-archive-progress-label">
          <span>{completed ? "已完成故事" : started ? "已完成抉择 " + stage + " / " + total : "尚未开始剧情"}</span>
          <span>{percent}%</span>
        </div>
        <div className="story-archive-track" role="progressbar" aria-label="故事进度" aria-valuemin={0} aria-valuemax={100} aria-valuenow={percent}>
          <span style={{ width: percent + "%" }} />
        </div>
      </div>
      <dl className="story-archive-times">
        <div><dt>创建于</dt><dd><ArchiveTime value={run.created_at} /></dd></div>
        <div><dt>最后游玩</dt><dd><ArchiveTime value={run.last_played_at || run.updated_at} /></dd></div>
      </dl>
      <Link className="story-archive-action" to={href} onClick={markPlayed}>{completed ? "回顾故事" : "继续游玩"} <span aria-hidden="true">›</span></Link>
    </article>
  );
}
