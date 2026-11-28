import type { ReactNode } from "react";
import { Link } from "react-router-dom";
import { v2Api } from "../api";
import { FALLBACK_GENRES, getGenreLabel } from "../genres";
import type { StoryRun } from "../types";
import travelerCover from "../../assets/landing-original-traveler.webp";
import "./StoryArchiveCard.css";

const statusLabels: Record<StoryRun["status"], string> = {
  intent: "待生成", opening: "开局准备中", selecting_opening: "待选择开局",
  running: "进行中", completed: "已完结", archived: "已归档",
};

function formatTime(value?: string | null): string {
  if (!value) return "—";
  const d = new Date(value);
  if (!Number.isFinite(d.getTime())) return "—";
  const pad = (n: number) => String(n).padStart(2, "0");
  return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())} ${pad(d.getHours())}:${pad(d.getMinutes())}`;
}

function StoryCover({ run }: { run: StoryRun }) {
  const root = run.tree?.nodes[run.tree.root_id];
  const current = run.tree?.nodes[run.tree.current_node_id];
  const genreId = root?.genre || current?.genre || run.intent?.genre || run.story_type;
  const genre = FALLBACK_GENRES.find(({ genre_id, label }) =>
    genre_id === genreId || label === run.story_type);
  const fallback = genre ? `/journey/covers/${genre.genre_id}.webp` : travelerCover;
  const scene = root?.visual?.background?.url || current?.visual?.background?.url;
  // Use the book's opening scene. Genre plates already have a thumbnail edition.
  const src = scene && scene !== `/bg-fallback/${genre?.genre_id}.png` ? scene : fallback;
  return (
    <div className="story-archive-cover">
      <img src={src} alt="" loading="lazy" decoding="async"
        onError={(event) => {
          if (event.currentTarget.getAttribute("src") !== fallback) event.currentTarget.src = fallback;
        }} />
    </div>
  );
}

export function StoryArchiveCard({ run, href, expanded, children }: {
  run: StoryRun; href: string; expanded: boolean; children: ReactNode;
}) {
  const root = run.tree?.nodes[run.tree.root_id];
  const current = run.tree?.nodes[run.tree.current_node_id];
  const genre = run.story_type || (run.intent?.genre ? getGenreLabel(FALLBACK_GENRES, run.intent.genre) : "题材待定");
  const title = run.title || `${genre} · 待生成`;
  const opening = run.opening_preview || root?.narrative?.trim() || root?.pages?.join(" ").trim();
  const total = run.total_stages ?? run.budget?.target_nodes;
  const stage = run.current_stage ?? current?.depth;
  const completed = run.status === "completed";
  const known = typeof stage === "number" && stage >= 0 && typeof total === "number" && total > 0;
  const percent = completed ? 100 : known ? Math.min(99, Math.round(100 * stage / total)) : undefined;
  let progress = opening ? "已进入故事" : "开局尚未生成";
  if (known && (opening || stage > 0)) progress = `已走过 ${Math.min(stage, total)} / ${total} 次抉择`;
  if (completed) progress = "已抵达结局";
  const lastPlayed = run.last_played_at || run.updated_at;
  const markPlayed = () => { void v2Api.markPlayed(run.run_id).catch(() => {}); };
  return (
    <article className="story-archive-card">
      <StoryCover run={run} />
      <div className="story-archive-body">
        <div className="story-archive-heading">
          <span>{genre}</span>
          <span className={`story-archive-status${completed ? " is-complete" : ""}`}>{statusLabels[run.status] || "已保存"}</span>
        </div>
        <h3><Link to={href} onClick={markPlayed}>{title}</Link></h3>
        {expanded && opening && <p className="story-archive-preview">{opening}</p>}
        <div className="story-archive-progress">
          <div className="story-archive-progress-label"><span>{progress}</span><span>{percent === undefined ? "—" : `${percent}%`}</span></div>
          {percent !== undefined && (
            <div className="story-archive-track" role="progressbar" aria-label="故事进度"
              aria-valuemin={0} aria-valuemax={100} aria-valuenow={percent}>
              <span style={{ width: `${percent}%` }} />
            </div>
          )}
        </div>
      </div>
      <div className="story-archive-foot">
        <dl className="story-archive-times">
          <div><dt>{run.last_played_at ? "最后游玩" : "最后更新"}</dt>
            <dd><time dateTime={lastPlayed}>{formatTime(lastPlayed)}</time></dd></div>
          {expanded && <div><dt>创建于</dt><dd><time dateTime={run.created_at}>{formatTime(run.created_at)}</time></dd></div>}
        </dl>
        <div className="story-archive-actions">
          <Link className="story-archive-action" to={href} onClick={markPlayed}>
            {completed ? "查看结局" : "继续故事"} <span aria-hidden="true">→</span>
          </Link>
          {children}
        </div>
      </div>
    </article>
  );
}
