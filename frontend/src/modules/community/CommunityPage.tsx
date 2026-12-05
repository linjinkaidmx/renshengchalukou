import { useEffect, useState } from "react";
import { Link, useLocation, useNavigate, useSearchParams } from "react-router-dom";
import { v2Api } from "../../shared/api";
import { FALLBACK_GENRES } from "../../shared/genres";
import { POSTER_THEMES } from "./sharePosterRenderer";
import { ZhihuQuickAuthChip } from "../landing/ZhihuQuickAuthChip";
import { ZhihuLoginFeedback } from "../landing/ZhihuLoginFeedback";
import { ENDING_DIRECT_STATE } from "../story/endingRevealState";
import type { CommunityPost } from "../../shared/types";
import "./CommunityPage.css";

const PAGE_SIZE = 18;

const STYLE_LABELS: Record<string, string> = Object.fromEntries(
  POSTER_THEMES.map((item) => [item.id, item.label]),
);

function formatPostDate(iso: string): string {
  const ts = Date.parse(iso);
  if (Number.isNaN(ts)) return "";
  const d = new Date(ts);
  return `${d.getMonth() + 1}月${d.getDate()}日`;
}

export function CommunityPage() {
  const nav = useNavigate();
  const location = useLocation();
  const fromEndingRunId =
    (location.state as { fromEndingRunId?: string } | null)?.fromEndingRunId || "";
  const [searchParams, setSearchParams] = useSearchParams();
  const initialGenre = searchParams.get("genre") || "all";
  const initialSort = searchParams.get("sort") === "popular" ? "popular" : "latest";

  const [genre, setGenre] = useState<string>(initialGenre);
  const [sort, setSort] = useState<"latest" | "popular">(initialSort);
  const [posts, setPosts] = useState<CommunityPost[]>([]);
  const [total, setTotal] = useState(0);
  const [loading, setLoading] = useState(true);
  const [loadingMore, setLoadingMore] = useState(false);
  const [error, setError] = useState("");
  const [likingId, setLikingId] = useState<string | null>(null);
  const [reloadTick, setReloadTick] = useState(0);

  useEffect(() => {
    let active = true;
    void v2Api
      .listCommunityPosts({
        genre: genre === "all" ? undefined : genre,
        sort,
        limit: PAGE_SIZE,
        offset: 0,
      })
      .then((res) => {
        if (!active) return;
        setPosts(res.posts);
        setTotal(res.total);
        setError("");
      })
      .catch((e) => {
        if (!active) return;
        setError(e instanceof Error ? e.message : "暂时无法打开社区广场，请稍后再试");
      })
      .finally(() => {
        if (active) setLoading(false);
      });
    return () => {
      active = false;
    };
  }, [genre, sort, reloadTick]);

  const loadMore = async () => {
    if (loadingMore) return;
    setLoadingMore(true);
    setError("");
    try {
      const res = await v2Api.listCommunityPosts({
        genre: genre === "all" ? undefined : genre,
        sort,
        limit: PAGE_SIZE,
        offset: posts.length,
      });
      setPosts((prev) => [...prev, ...res.posts]);
      setTotal(res.total);
    } catch (e) {
      setError(e instanceof Error ? e.message : "加载更多失败，请稍后重试");
    } finally {
      setLoadingMore(false);
    }
  };

  const selectGenre = (nextGenre: string) => {
    if (nextGenre === genre) return;
    setLoading(true);
    setError("");
    setGenre(nextGenre);
    const next = new URLSearchParams(searchParams);
    if (nextGenre === "all") next.delete("genre");
    else next.set("genre", nextGenre);
    setSearchParams(next, { replace: true });
  };

  const selectSort = (nextSort: "latest" | "popular") => {
    if (nextSort === sort) return;
    setLoading(true);
    setError("");
    setSort(nextSort);
    const next = new URLSearchParams(searchParams);
    if (nextSort === "latest") next.delete("sort");
    else next.set("sort", nextSort);
    setSearchParams(next, { replace: true });
  };

  const handleToggleLike = async (postId: string) => {
    if (likingId === postId) return;
    setLikingId(postId);
    try {
      const res = await v2Api.toggleCommunityLike(postId);
      setPosts((prev) =>
        prev.map((item) =>
          item.post_id === postId
            ? { ...item, liked_by_me: res.liked, likes_count: res.likes_count }
            : item,
        ),
      );
    } catch {
      // 点赞失败静默忽略，避免打断浏览
    } finally {
      setLikingId(null);
    }
  };

  const hasMore = posts.length < total;

  return (
    <main className="cm-page">
      <header className="cm-topbar">
        <Link className="cm-brand" to="/v2">
          <img src="/brand-logo.svg" alt="人生岔路口 Logo" />
          <div className="cm-brand-copy">
            <strong>人生岔路口</strong>
            <span>岔路口社区广场</span>
          </div>
        </Link>
        <nav className="cm-nav" aria-label="社区导航">
          {fromEndingRunId && (
            <Link
              className="cm-nav-link"
              to={`/v2/ending/${encodeURIComponent(fromEndingRunId)}`}
              state={ENDING_DIRECT_STATE}
            >
              ← 返回结局页
            </Link>
          )}
          <Link className="cm-nav-link" to="/v2">首页</Link>
          <Link className="cm-nav-link" to="/v2/archives#story-archives">我的档案</Link>
          <ZhihuQuickAuthChip />
          <Link className="cm-nav-cta" to="/v2/guide">开启新故事</Link>
        </nav>
      </header>
      <ZhihuLoginFeedback />

      <section className="cm-hero">
        <div className="cm-hero-text">
          <p className="cm-eyebrow">CROSSROADS GALLERY · 旅人回响</p>
          <h1>走过不同岔路的人，在这里留下了一句话</h1>
          <p className="cm-subtitle">
            每一张海报都是一段真实走完的人生。你可以点开看他们的关键抉择，也可以以同一个主题，再走一遍属于你的路线。
          </p>
        </div>
        <div className="cm-hero-stats" aria-label="广场统计">
          <div className="cm-stat-box">
            <strong>{total}</strong>
            <span>已公开结局</span>
          </div>
          <Link className="cm-share-tip" to="/v2/archives#story-archives">
            从已通关档案里生成海报并投稿 →
          </Link>
        </div>
      </section>

      <section className="cm-toolbar" aria-label="筛选与排序">
        <div className="cm-genres" role="group" aria-label="题材筛选">
          <button
            type="button"
            className="cm-chip"
            aria-pressed={genre === "all"}
            onClick={() => selectGenre("all")}
          >
            全部题材
          </button>
          {FALLBACK_GENRES.map((item) => (
            <button
              key={item.genre_id}
              type="button"
              className="cm-chip"
              aria-pressed={genre === item.genre_id}
              onClick={() => selectGenre(item.genre_id)}
            >
              {item.label}
            </button>
          ))}
        </div>
        <div className="cm-sorts" role="group" aria-label="排序方式">
          <button
            type="button"
            className="cm-sort-btn"
            aria-pressed={sort === "latest"}
            onClick={() => selectSort("latest")}
          >
            最新发布
          </button>
          <button
            type="button"
            className="cm-sort-btn"
            aria-pressed={sort === "popular"}
            onClick={() => selectSort("popular")}
          >
            最多共鸣
          </button>
        </div>
      </section>

      {error && (
        <div className="cm-error" role="alert">
          <span>{error}</span>
          <button
            type="button"
            onClick={() => {
              setLoading(true);
              setError("");
              setReloadTick((t) => t + 1);
            }}
          >
            重试
          </button>
        </div>
      )}

      {loading ? (
        <div className="cm-loading" role="status">正在推开社区广场的门…</div>
      ) : posts.length === 0 ? (
        <section className="cm-empty">
          <h2>{genre === "all" ? "广场还没有第一张分享海报" : "这个题材下还没有公开作品"}</h2>
          <p>走完任意一段故事后，在结局页或「我的人生档案」点开分享海报，就能把你的通关判词留在广场上。</p>
          <div className="cm-empty-actions">
            <Link className="cm-btn-primary" to="/v2/guide">立即开启一段故事</Link>
            <Link className="cm-btn-secondary" to="/v2/archives#story-archives">去我的档案分享</Link>
          </div>
        </section>
      ) : (
        <>
          <ul className="cm-grid">
            {posts.map((post) => {
              const fallbackCover = `/life-crossroads/covers/${post.genre || "realistic"}.webp`;
              const coverSrc =
                post.cover_url && !post.cover_url.startsWith("/bg-fallback/")
                  ? post.cover_url
                  : fallbackCover;
              const styleLabel = STYLE_LABELS[post.poster_style] || "宣纸书卷";
              return (
                <li key={post.post_id} className={`cm-card is-style-${post.poster_style}`}>
                  <div
                    className="cm-card-hit"
                    role="link"
                    tabIndex={0}
                    aria-label={`查看《${post.title}》的分享海报`}
                    onClick={() => nav(`/v2/share/${encodeURIComponent(post.post_id)}`)}
                    onKeyDown={(e) => {
                      if (e.key === "Enter" || e.key === " ") {
                        e.preventDefault();
                        nav(`/v2/share/${encodeURIComponent(post.post_id)}`);
                      }
                    }}
                  >
                    <div className="cm-card-cover">
                      <img
                        src={coverSrc}
                        alt=""
                        loading="lazy"
                        onError={({ currentTarget }) => {
                          if (currentTarget.getAttribute("src") !== fallbackCover) {
                            currentTarget.src = fallbackCover;
                          }
                        }}
                      />
                      <span className="cm-card-genre">{post.genre_label}</span>
                      <span className="cm-card-style">{styleLabel}</span>
                    </div>

                    <div className="cm-card-body">
                      <h2 className="cm-card-title">《{post.title}》</h2>
                      <blockquote className="cm-card-quote">“{post.quote}”</blockquote>
                      {post.user_note && (
                        <p className="cm-card-note">{post.user_note}</p>
                      )}
                      {post.choice_trail.length > 0 && (
                        <ul className="cm-card-trail" aria-label="关键抉择">
                          {post.choice_trail.slice(0, 2).map((step, idx) => (
                            <li key={idx}>{step}</li>
                          ))}
                        </ul>
                      )}
                    </div>
                  </div>

                  <footer className="cm-card-foot">
                    <div className="cm-card-author">
                      <span className="cm-avatar" aria-hidden="true">
                        {Array.from(post.author_nickname || "旅")[0]}
                      </span>
                      <div>
                        <strong>{post.author_nickname}</strong>
                        <span>
                          {post.stage_count} 幕
                          {formatPostDate(post.created_at) ? ` · ${formatPostDate(post.created_at)}` : ""}
                        </span>
                      </div>
                    </div>
                    <div className="cm-card-metrics">
                      <span className="cm-metric-replay" title="同主题再走一遍人数">
                        ↻ {post.replays_count}
                      </span>
                      <button
                        type="button"
                        className="cm-like-btn"
                        aria-pressed={post.liked_by_me}
                        aria-label={`共鸣点赞，当前 ${post.likes_count} 次`}
                        disabled={likingId === post.post_id}
                        onClick={(e) => {
                          e.stopPropagation();
                          void handleToggleLike(post.post_id);
                        }}
                      >
                        {post.liked_by_me ? "♥" : "♡"} {post.likes_count}
                      </button>
                    </div>
                  </footer>
                </li>
              );
            })}
          </ul>

          {hasMore && (
            <div className="cm-more-wrap">
              <button
                type="button"
                className="cm-btn-secondary"
                disabled={loadingMore}
                onClick={() => void loadMore()}
              >
                {loadingMore ? "加载中…" : `查看更多作品（还有 ${total - posts.length} 篇）`}
              </button>
            </div>
          )}
        </>
      )}
    </main>
  );
}
