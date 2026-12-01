import { useEffect, useMemo, useRef, useState } from "react";
import { Link, useNavigate, useParams } from "react-router-dom";
import { v2Api } from "../api";
import {
  canvasToPngBlob,
  POSTER_HEIGHT,
  POSTER_THEMES,
  POSTER_WIDTH,
  renderSharePoster,
} from "../components/sharePosterRenderer";
import type { CommunityPost } from "../types";
import "./SharedStoryPage.css";

const STYLE_LABELS: Record<string, string> = Object.fromEntries(
  POSTER_THEMES.map((item) => [item.id, item.label]),
);

export function SharedStoryPage() {
  const { postId = "" } = useParams();
  const nav = useNavigate();

  const [post, setPost] = useState<CommunityPost | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");
  const [rendering, setRendering] = useState(false);
  const [liking, setLiking] = useState(false);
  const [replaying, setReplaying] = useState(false);
  const [confirmDelete, setConfirmDelete] = useState(false);
  const [deleting, setDeleting] = useState(false);
  const [notice, setNotice] = useState("");
  const canvasRef = useRef<HTMLCanvasElement | null>(null);

  useEffect(() => {
    if (!postId) {
      setError("作品标识缺失");
      setLoading(false);
      return;
    }
    let active = true;
    setLoading(true);
    setError("");
    void v2Api
      .getCommunityPost(postId)
      .then((res) => {
        if (!active) return;
        setPost(res.post);
      })
      .catch((e) => {
        if (!active) return;
        setError(e instanceof Error ? e.message : "这份分享海报可能已被撤回或不存在");
      })
      .finally(() => {
        if (active) setLoading(false);
      });
    return () => {
      active = false;
    };
  }, [postId]);

  const shareUrl = useMemo(() => {
    const origin =
      typeof window !== "undefined" && window.location?.origin
        ? window.location.origin
        : "https://renshengchalukou.example";
    return `${origin}/v2/share/${encodeURIComponent(postId)}`;
  }, [postId]);

  useEffect(() => {
    if (!post || !canvasRef.current) return;
    let cancelled = false;
    setRendering(true);
    void renderSharePoster(canvasRef.current, {
      runId: post.run_id,
      title: post.title,
      genre: post.genre,
      genreLabel: post.genre_label,
      tone: post.tone,
      coverUrl: post.cover_url || `/life-crossroads/covers/${post.genre || "realistic"}.webp`,
      completedAt: post.created_at,
      stageCount: post.stage_count,
      choiceTrail: post.choice_trail,
      quote: post.quote,
      authorName: post.author_nickname,
      shareUrl,
      themeId: post.poster_style,
    })
      .catch(() => {
        // Canvas 异常静默降级
      })
      .finally(() => {
        if (!cancelled) setRendering(false);
      });
    return () => {
      cancelled = true;
    };
  }, [post, shareUrl]);

  const handleToggleLike = async () => {
    if (!post || liking) return;
    setLiking(true);
    try {
      const res = await v2Api.toggleCommunityLike(post.post_id);
      setPost((prev) =>
        prev ? { ...prev, liked_by_me: res.liked, likes_count: res.likes_count } : prev,
      );
    } catch {
      setNotice("点赞状态更新失败，请稍后重试");
    } finally {
      setLiking(false);
    }
  };

  const handleReplaySameTheme = async () => {
    if (!post || replaying) return;
    setReplaying(true);
    setNotice("");
    try {
      const res = await v2Api.replayCommunityPost(post.post_id);
      setPost((prev) => (prev ? { ...prev, replays_count: res.replays_count } : prev));
      const { run } = await v2Api.createRunFromSeed(res.seed);
      nav(`/v2/story/${encodeURIComponent(run.run_id)}`);
    } catch (e) {
      setNotice(e instanceof Error ? e.message : "暂时无法以同主题开启新局，请稍后重试");
      setReplaying(false);
    }
  };

  const handleDownloadPoster = async () => {
    if (!canvasRef.current || !post) return;
    setNotice("");
    try {
      const blob = await canvasToPngBlob(canvasRef.current);
      const url = URL.createObjectURL(blob);
      const a = document.createElement("a");
      const safeTitle = (post.title || "人生岔路口").replace(/[\\/:*?"<>|]/g, "_").slice(0, 24);
      a.href = url;
      a.download = `人生岔路口-${safeTitle}.png`;
      document.body.appendChild(a);
      a.click();
      document.body.removeChild(a);
      window.setTimeout(() => URL.revokeObjectURL(url), 1000);
      setNotice("高清海报已保存到本地");
    } catch {
      setNotice("当前浏览器暂不支持直接保存，请尝试右键海报图片另存");
    }
  };

  const handleCopyLink = async () => {
    setNotice("");
    try {
      if (!navigator.clipboard?.writeText) {
        setNotice(`请复制此分享链接：${shareUrl}`);
        return;
      }
      await navigator.clipboard.writeText(shareUrl);
      setNotice("作品链接已复制到剪贴板");
    } catch {
      setNotice(`请复制此分享链接：${shareUrl}`);
    }
  };

  const handleDelete = async () => {
    if (!post || deleting) return;
    setDeleting(true);
    setNotice("");
    try {
      await v2Api.deleteCommunityPost(post.post_id);
      nav("/v2/community", { replace: true });
    } catch (e) {
      setNotice(e instanceof Error ? e.message : "撤回失败，请稍后重试");
      setDeleting(false);
    }
  };

  return (
    <main className="sh-page">
      <header className="sh-topbar">
        <Link className="sh-brand" to="/v2/community">
          <img src="/brand-logo.svg" alt="人生岔路口 Logo" />
          <div>
            <strong>人生岔路口</strong>
            <span>社区海报详情</span>
          </div>
        </Link>
        <div className="sh-nav">
          <Link className="sh-nav-link" to="/v2/community">← 返回社区广场</Link>
          <Link className="sh-nav-link" to="/v2">首页</Link>
        </div>
      </header>

      {loading ? (
        <div className="sh-state" role="status">正在展开这张人生海报…</div>
      ) : error || !post ? (
        <section className="sh-state" role="alert">
          <h1>没找到这张分享海报</h1>
          <p>{error || "作品可能已被旅人撤回，或链接填写有误。"}</p>
          <Link className="sh-btn-primary" to="/v2/community">回到社区广场看看</Link>
        </section>
      ) : (
        <div className="sh-layout">
          <section className="sh-poster-col" aria-label="高清海报">
            <div className="sh-poster-frame">
              <canvas
                ref={canvasRef}
                width={POSTER_WIDTH}
                height={POSTER_HEIGHT}
                className="sh-poster-canvas"
                aria-label={`《${post.title}》分享海报`}
              />
              {rendering && (
                <div className="sh-poster-mask" role="status">正在绘制海报…</div>
              )}
            </div>
            <button
              type="button"
              className="sh-btn-secondary sh-save-btn"
              onClick={() => void handleDownloadPoster()}
            >
              保存高清海报 PNG
            </button>
          </section>

          <section className="sh-detail-col">
            <div className="sh-badges">
              <span className="sh-badge is-genre">{post.genre_label}</span>
              <span className="sh-badge">{STYLE_LABELS[post.poster_style] || "宣纸书卷"}</span>
              <span className="sh-badge">共 {post.stage_count} 幕</span>
            </div>

            <h1 className="sh-title">《{post.title}》</h1>
            <p className="sh-author-line">
              由旅人 <strong>{post.author_nickname}</strong> 走完并分享
              {post.theme ? ` · 主题「${post.theme}」` : ""}
            </p>

            <blockquote className="sh-quote">“{post.quote}”</blockquote>

            {post.user_note && (
              <div className="sh-note-card">
                <span>旅人感想</span>
                <p>{post.user_note}</p>
              </div>
            )}

            {post.choice_trail.length > 0 && (
              <section className="sh-section">
                <h2>TA 的岔路足迹</h2>
                <ol className="sh-trail">
                  {post.choice_trail.map((step, idx) => (
                    <li key={idx}>{step}</li>
                  ))}
                </ol>
              </section>
            )}

            {post.ending_excerpt && (
              <section className="sh-section">
                <h2>终章回响</h2>
                <p className="sh-excerpt">{post.ending_excerpt}</p>
              </section>
            )}

            {notice && (
              <p className="sh-notice" role="status">{notice}</p>
            )}

            <div className="sh-actions">
              <button
                type="button"
                className="sh-btn-primary"
                disabled={replaying}
                onClick={() => void handleReplaySameTheme()}
              >
                {replaying ? "正在为你铺开同主题岔路…" : `以同主题再走一遍（${post.replays_count}）`}
              </button>
              <button
                type="button"
                className="sh-btn-like"
                aria-pressed={post.liked_by_me}
                disabled={liking}
                onClick={() => void handleToggleLike()}
              >
                {post.liked_by_me ? "已共鸣 ♥" : "共鸣点赞 ♡"} {post.likes_count}
              </button>
              <button
                type="button"
                className="sh-btn-secondary"
                onClick={() => void handleCopyLink()}
              >
                复制分享链接
              </button>
            </div>

            {post.is_mine && (
              <div className="sh-owner-bar">
                {!confirmDelete ? (
                  <button
                    type="button"
                    className="sh-btn-danger-ghost"
                    onClick={() => setConfirmDelete(true)}
                  >
                    从社区广场撤回此作品
                  </button>
                ) : (
                  <div className="sh-confirm-delete">
                    <span>撤回后公开链接将不再展示，个人存档仍会保留。</span>
                    <button
                      type="button"
                      className="sh-btn-danger"
                      disabled={deleting}
                      onClick={() => void handleDelete()}
                    >
                      {deleting ? "撤回中…" : "确认撤回"}
                    </button>
                    <button
                      type="button"
                      className="sh-btn-secondary"
                      disabled={deleting}
                      onClick={() => setConfirmDelete(false)}
                    >
                      取消
                    </button>
                  </div>
                )}
              </div>
            )}
          </section>
        </div>
      )}
    </main>
  );
}
