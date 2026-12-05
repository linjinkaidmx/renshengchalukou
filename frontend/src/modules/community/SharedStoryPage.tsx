import { useEffect, useMemo, useState } from "react";
import { Link, useNavigate, useParams } from "react-router-dom";
import { formatReadingParagraphs, paginateNarrative } from "../../shared/paginateNarrative";
import { v2Api } from "../../shared/api";
import { resolveDialogThemeForRun } from "../story/dialogThemes";
import { GalStage } from "../story/GalStage";
import { syncGalFontScale } from "../story/galFontScale";
import { hideBrokenImg } from "../../shared/imgFallback";
import { resolvePosterShareUrl } from "./shareCardUtils";
import {
  canvasToPngBlob,
  POSTER_HEIGHT,
  POSTER_THEMES,
  POSTER_WIDTH,
  type SharePosterRenderInput,
} from "./sharePosterRenderer";
import { useSharePosterCanvas } from "./useSharePosterCanvas";
import { updateBgmFromNode } from "../music/bgmPlayer";
import { ZhihuQuickAuthChip } from "../landing/ZhihuQuickAuthChip";
import { ZhihuLoginFeedback } from "../landing/ZhihuLoginFeedback";
import type { BranchHistoryItem, Choice, CommunityPost, SharedStoryPayload } from "../../shared/types";
import { resolveSceneBgUrls } from "../story/StoryPage";
import "./SharedStoryPage.css";

const STYLE_LABELS: Record<string, string> = Object.fromEntries(
  POSTER_THEMES.map((item) => [item.id, item.label]),
);

function resolvePickedChoiceId(item: BranchHistoryItem | undefined): string | null {
  if (!item || item.next_is_custom_choice) return null;
  const choices = item.choices ?? [];
  if (!choices.length) return null;
  const byId = item.next_choice_id
    ? choices.find((c) => c.choice_id === item.next_choice_id)
    : undefined;
  if (byId) return byId.choice_id;
  const byLabel = item.next_chosen_label
    ? choices.find((c) => c.label === item.next_chosen_label)
    : undefined;
  return byLabel ? byLabel.choice_id : null;
}

export function SharedStoryPage() {
  const { postId = "" } = useParams();
  const nav = useNavigate();

  const [post, setPost] = useState<CommunityPost | null>(null);
  const [story, setStory] = useState<SharedStoryPayload | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");

  const [viewMode, setViewMode] = useState<"read" | "immerse">("read");
  const [posterOpen, setPosterOpen] = useState(false);
  const [liking, setLiking] = useState(false);
  const [replaying, setReplaying] = useState(false);
  const [confirmDelete, setConfirmDelete] = useState(false);
  const [deleting, setDeleting] = useState(false);
  const [notice, setNotice] = useState("");
  const [posterCanvas, setPosterCanvas] = useState<HTMLCanvasElement | null>(null);

  // 沉浸逐幕重走状态
  const [stepIdx, setStepIdx] = useState(0);
  const [immerseGen, setImmerseGen] = useState(0);
  const [pageState, setPageState] = useState<{ key: string; index: number }>({ key: "", index: 0 });
  const [galDoneKey, setGalDoneKey] = useState<string | null>(null);

  useEffect(() => {
    if (!postId) {
      setError("作品标识缺失");
      setLoading(false);
      return;
    }
    let active = true;
    setLoading(true);
    setError("");
    setViewMode("read");
    setPosterOpen(false);
    setStepIdx(0);
    setGalDoneKey(null);
    setPageState({ key: "", index: 0 });
    void v2Api
      .getCommunityPost(postId)
      .then((res) => {
        if (!active) return;
        setPost(res.post);
        setStory(res.story ?? null);
      })
      .catch((e) => {
        if (!active) return;
        setError(e instanceof Error ? e.message : "这份分享作品可能已被撤回或不存在");
      })
      .finally(() => {
        if (active) setLoading(false);
      });
    return () => {
      active = false;
    };
  }, [postId]);

  const chapters = story?.chapters ?? [];
  const hasFullStory = chapters.length > 0;
  const shareUrl = post?.post_id === postId ? resolvePosterShareUrl(postId) : null;
  const posterShareUrl = hasFullStory ? shareUrl : null;

  const posterInput = useMemo<SharePosterRenderInput | null>(() => {
    if (!post || post.post_id !== postId) return null;
    return {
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
      shareUrl: posterShareUrl,
      themeId: post.poster_style,
    };
  }, [post, postId, posterShareUrl]);
  const { ready: posterReady, painted: posterPainted } = useSharePosterCanvas(posterCanvas, posterInput);
  const canExportPoster = posterOpen && posterReady && posterPainted;

  const safeStepIdx = Math.min(stepIdx, Math.max(0, chapters.length - 1));
  const currentChapter = chapters[safeStepIdx];
  const currentSegs = currentChapter?.speech_segments ?? [];
  const currentGalMode = currentSegs.some((s) => Boolean(s?.text?.trim()));
  const immerseGalMode = Boolean(viewMode === "immerse" && hasFullStory && currentChapter && currentGalMode);
  const stageKey = currentChapter
    ? `${postId}:immerse:${immerseGen}:${currentChapter.node_id}`
    : `${postId}:immerse:empty`;

  useEffect(() => {
    syncGalFontScale();
  }, []);

  useEffect(() => {
    if (viewMode === "immerse" && currentChapter?.bgm) {
      updateBgmFromNode({ bgm: currentChapter.bgm });
      return;
    }
    updateBgmFromNode(null);
  }, [viewMode, currentChapter]);

  useEffect(() => {
    return () => {
      updateBgmFromNode(null);
    };
  }, []);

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
    if (!posterCanvas || !post || !canExportPoster) return;
    setNotice("");
    try {
      const blob = await canvasToPngBlob(posterCanvas);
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
    if (!shareUrl) return;
    setNotice("");
    try {
      if (!navigator.clipboard?.writeText) {
        setNotice(`请复制此分享链接：${shareUrl}`);
        return;
      }
      await navigator.clipboard.writeText(shareUrl);
      setNotice("分享链接已复制到剪贴板");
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

  const startImmersiveReplay = () => {
    if (!hasFullStory) return;
    setStepIdx(0);
    setImmerseGen((g) => g + 1);
    setGalDoneKey(null);
    setPageState({ key: "", index: 0 });
    setViewMode("immerse");
    window.scrollTo?.({ top: 0, behavior: "instant" });
  };

  const jumpToImmerseStep = (nextIdx: number) => {
    const clamped = Math.max(0, Math.min(nextIdx, Math.max(0, chapters.length - 1)));
    setStepIdx(clamped);
    setGalDoneKey(null);
    setPageState({ key: "", index: 0 });
    window.scrollTo?.({ top: 0, behavior: "instant" });
  };

  const renderChapterChoices = (ch: BranchHistoryItem) => {
    if (ch.is_ending) return null;
    const pickedId = resolvePickedChoiceId(ch);
    const hasCustomPick = ch.next_is_custom_choice || (!pickedId && Boolean(ch.next_chosen_label));
    if (!ch.choices.length && !ch.next_chosen_label) return null;
    return (
      <div className="sh-chapter-choices" aria-label="本幕岔路抉择">
        <span className="sh-chapter-choices-label">此处岔路</span>
        <ul className="sh-chapter-choice-list">
          {ch.choices.map((c) => {
            const isPicked = pickedId === c.choice_id;
            return (
              <li key={c.choice_id} className={`sh-choice-pill ${isPicked ? "is-picked" : ""}`}>
                <span>{c.label}</span>
                {isPicked && <em>✓ 旅人选择</em>}
              </li>
            );
          })}
        </ul>
        {hasCustomPick && ch.next_chosen_label && (
          <div className="sh-custom-choice-note">
            ✎ 旅人自定义抉择：<strong>{ch.next_chosen_label}</strong>
          </div>
        )}
      </div>
    );
  };

  const renderImmersiveStage = () => {
    if (!post || !currentChapter) return null;
    const genreId = currentChapter.genre || post.genre || "realistic";
    const segs = currentSegs;
    const galMode = currentGalMode;
    const pages = paginateNarrative(currentChapter.narrative, currentChapter.pages);
    const pageIndex = pageState.key === stageKey ? pageState.index : 0;
    const safePageIndex = Math.min(pageIndex, Math.max(0, pages.length - 1));
    const currentPageText = pages[safePageIndex] ?? "";
    const atLastPage = safePageIndex >= Math.max(0, pages.length - 1);
    const galDone = galDoneKey === stageKey;
    const isLastStep = safeStepIdx >= chapters.length - 1;
    const pickedChoiceId = resolvePickedChoiceId(currentChapter);
    const choices: Choice[] = currentChapter.choices ?? [];

    const bgUrls = resolveSceneBgUrls(currentChapter.visual ?? null, genreId);
    const portraits = (currentChapter.visual?.portraits ?? [])
      .filter((p) => p.url && !p.url.startsWith("placeholder://") && (p.status ?? "ready") !== "failed")
      .map((p) => ({ character_id: p.character_id, url: p.url }));

    const renderImmerseChoiceOverlay = (inGal: boolean) => {
      if (isLastStep) {
        return (
          <div className={inGal ? "rj-complete-gal" : "sh-immerse-done"} role="region" aria-label="故事重走完成">
            <h3>这段人生岔路已重走至终章</h3>
            <p>如果由你来选，也许会在某一幕走向截然不同的命运。</p>
            <div className="sh-actions">
              <button
                type="button"
                className="sh-btn-primary"
                disabled={replaying}
                onClick={() => void handleReplaySameTheme()}
              >
                {replaying ? "正在为你铺开同主题岔路…" : "以同主题开启我的岔路"}
              </button>
              <button
                type="button"
                className="sh-btn-secondary"
                onClick={() => setViewMode("read")}
              >
                返回全文连读
              </button>
              <button
                type="button"
                className="sh-btn-secondary"
                onClick={startImmersiveReplay}
              >
                从第 1 幕再看一遍
              </button>
            </div>
          </div>
        );
      }

      const hasPickedPreset = Boolean(pickedChoiceId);
      return (
        <div className={inGal ? "rj-gal-choices" : "sh-immerse-choices"} role="group" aria-label="旅人在此处的抉择">
          <div className={inGal ? "gal-choices-head rj-choices-head" : "sh-immerse-choices-head"}>
            <span>旅人当年在此分岔（点击TA的选择继续下一幕）：</span>
          </div>
          {choices.map((c) => {
            const isPicked = pickedChoiceId === c.choice_id;
            return (
              <button
                key={c.choice_id}
                type="button"
                className={
                  inGal
                    ? `gal-choice-strip ${isPicked ? "is-replay-picked" : "is-replay-locked"}`
                    : `sh-immerse-choice-btn ${isPicked ? "is-picked" : "is-locked"}`
                }
                disabled={!isPicked}
                aria-disabled={!isPicked}
                onClick={() => {
                  if (isPicked) jumpToImmerseStep(safeStepIdx + 1);
                }}
              >
                <span className={inGal ? "gal-choice-icon" : undefined} aria-hidden="true">
                  {isPicked ? "✓ " : "• "}
                </span>
                <span className={inGal ? "gal-choice-body" : undefined}>
                  <span className={inGal ? "gal-choice-title" : undefined}>
                    {c.label}
                    <em className={inGal ? "gal-choice-tag" : undefined}>
                      {isPicked ? " · ✓ 旅人当年选择（继续）" : " · 未走此路"}
                    </em>
                  </span>
                  {c.hint && <span className={inGal ? "gal-choice-hint" : "sh-immerse-choice-hint"}>{c.hint}</span>}
                </span>
              </button>
            );
          })}
          {!hasPickedPreset && (
            <button
              type="button"
              className={inGal ? "gal-choice-strip is-replay-picked" : "sh-immerse-choice-btn is-picked"}
              onClick={() => jumpToImmerseStep(safeStepIdx + 1)}
            >
              {inGal && (
                <span className="gal-choice-icon" aria-hidden="true">
                  ✓
                </span>
              )}
              <span className={inGal ? "gal-choice-body" : undefined}>
                <span className={inGal ? "gal-choice-title" : undefined}>
                  {currentChapter.next_chosen_label || "沿旅人轨迹继续下一幕"}
                  <em className={inGal ? "gal-choice-tag" : undefined}>
                    {inGal ? " · ✓ 旅人自定义抉择（继续）" : " · ✓ 旅人自定义抉择（继续）"}
                  </em>
                </span>
              </span>
            </button>
          )}
        </div>
      );
    };

    const topBanner = (
      <div className="sh-immerse-banner">
        <div className="sh-immerse-banner-info">
          <span className="sh-immerse-step">
            第 {safeStepIdx + 1}/{chapters.length} 幕{currentChapter.is_ending ? " · 终章" : ""}
          </span>
          <strong className="sh-immerse-title">《{post.title}》</strong>
          {currentChapter.time_marker && (
            <span className="sh-immerse-time"> · {currentChapter.time_marker}</span>
          )}
        </div>
        <div className="sh-immerse-banner-actions">
          {safeStepIdx > 0 && (
            <button type="button" className="sh-mini-btn" onClick={() => jumpToImmerseStep(safeStepIdx - 1)}>
              ← 上一幕
            </button>
          )}
          <button type="button" className="sh-mini-btn is-primary" onClick={() => setViewMode("read")}>
            退出沉浸 · 返回全文
          </button>
        </div>
      </div>
    );

    if (galMode) {
      return (
        <section className="sh-immerse-shell" aria-label="沉浸重走舞台">
          <GalStage
            stageKey={stageKey}
            segments={segs}
            scenes={currentChapter.visual_plan?.scenes ?? []}
            bgUrls={bgUrls}
            portraits={portraits}
            ledger={null}
            dialogTheme={resolveDialogThemeForRun(post.run_id)}
            topBanner={topBanner}
            choicesOverlay={galDone ? renderImmerseChoiceOverlay(true) : undefined}
            onDone={() => setGalDoneKey(stageKey)}
          />
        </section>
      );
    }

    return (
      <section className="sh-immerse-card" aria-label="逐幕重走阅读">
        {topBanner}
        <div className="sh-prose">
          {formatReadingParagraphs(currentPageText).map((para, idx) => (
            <p key={idx}>{para}</p>
          ))}
        </div>
        {pages.length > 1 && (
          <div className="sh-immerse-pager">
            <button
              type="button"
              className="sh-btn-secondary"
              disabled={safePageIndex <= 0}
              onClick={() => setPageState({ key: stageKey, index: Math.max(0, safePageIndex - 1) })}
            >
              ← 上一页
            </button>
            <span>第 {safePageIndex + 1} / {pages.length} 页</span>
            <button
              type="button"
              className="sh-btn-secondary"
              disabled={atLastPage}
              onClick={() => setPageState({ key: stageKey, index: Math.min(pages.length - 1, safePageIndex + 1) })}
            >
              下一页 →
            </button>
          </div>
        )}
        {atLastPage && renderImmerseChoiceOverlay(false)}
      </section>
    );
  };

  return (
    <main className={immerseGalMode ? "sh-page is-immerse-gal" : "sh-page"}>
      {!immerseGalMode && (
        <header className="sh-topbar">
          <Link className="sh-brand" to="/v2/community">
            <img src="/brand-logo.svg" alt="人生岔路口 Logo" />
            <div>
              <strong>人生岔路口</strong>
              <span>完整故事分享</span>
            </div>
          </Link>
          <div className="sh-nav">
            <Link className="sh-nav-link" to="/v2/community">社区广场</Link>
            <ZhihuQuickAuthChip />
            <Link className="sh-nav-link" to="/v2">开启我的岔路</Link>
          </div>
        </header>
      )}

      <ZhihuLoginFeedback key={postId} />
      {loading ? (
        <div className="sh-state" role="status">正在展开这段完整故事…</div>
      ) : error || !post ? (
        <section className="sh-state" role="alert">
          <h1>没找到这份分享故事</h1>
          <p>{error || "作品可能已被旅人撤回，或链接填写有误。"}</p>
          <Link className="sh-btn-primary" to="/v2/community">回到社区广场看看</Link>
        </section>
      ) : viewMode === "immerse" && hasFullStory ? (
        renderImmersiveStage()
      ) : (
        <div className="sh-article-wrap">
          <section className="sh-hero">
            <div className="sh-badges">
              <span className="sh-badge is-genre">{post.genre_label}</span>
              <span className="sh-badge">共 {hasFullStory ? chapters.length : post.stage_count} 幕</span>
              <span className="sh-badge">{STYLE_LABELS[post.poster_style] || "宣纸书卷"}</span>
              {post.status === "unlisted" && (
                <span className="sh-badge is-private">扫码专属分享</span>
              )}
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

            <div className="sh-mode-bar">
              {hasFullStory && (
                <>
                  <button
                    type="button"
                    className="sh-mode-btn"
                    aria-pressed={viewMode === "read"}
                    onClick={() => setViewMode("read")}
                  >
                    📖 全文连读（{chapters.length} 幕）
                  </button>
                  <button
                    type="button"
                    className="sh-mode-btn"
                    aria-pressed={false}
                    onClick={startImmersiveReplay}
                  >
                    ▶ 沉浸重走（逐幕演绎）
                  </button>
                </>
              )}
              <button
                type="button"
                className="sh-mode-btn"
                aria-expanded={posterOpen}
                onClick={() => setPosterOpen((v) => !v)}
              >
                {posterOpen ? "收起分享海报" : "🖼️ 查看/保存分享海报"}
              </button>
            </div>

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
                {replaying ? "正在为你铺开同主题岔路…" : `以同主题开启我的岔路（${post.replays_count}）`}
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

            {post.is_mine && post.status !== "unlisted" && (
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

          {posterOpen && (
            <section className="sh-poster-drawer" aria-label="分享海报预览">
              <div className="sh-poster-frame">
                <canvas
                  ref={setPosterCanvas}
                  width={POSTER_WIDTH}
                  height={POSTER_HEIGHT}
                  className="sh-poster-canvas"
                  style={{ visibility: canExportPoster ? undefined : "hidden" }}
                  aria-label={`《${post.title}》分享海报`}
                />
                {!posterReady && (
                  <div className="sh-poster-mask" role="status">正在绘制海报…</div>
                )}
                {posterReady && !posterPainted && (
                  <div className="sh-poster-mask" role="status">海报绘制失败，请收起后重新打开重试。</div>
                )}
              </div>
              <button
                type="button"
                className="sh-btn-secondary sh-save-btn"
                disabled={!canExportPoster}
                onClick={() => void handleDownloadPoster()}
              >
                保存高清海报 PNG
              </button>
            </section>
          )}

          {hasFullStory ? (
            <article className="sh-reader" aria-label="完整故事全文">
              {story?.prologue && story.prologue.length > 0 && (
                <section className="sh-chapter-card is-prologue">
                  <header className="sh-chapter-head">
                    <div>
                      <span className="sh-chapter-kicker">序 章</span>
                      <h2>故事开场之前</h2>
                    </div>
                  </header>
                  <div className="sh-prose">
                    {story.prologue.map((line, idx) => (
                      <p key={idx}>{line}</p>
                    ))}
                  </div>
                </section>
              )}

              {chapters.map((ch, idx) => {
                const bgUrl =
                  ch.visual?.background?.url && !ch.visual.background.url.startsWith("placeholder://")
                    ? ch.visual.background.url
                    : null;
                const proseText = paginateNarrative(ch.narrative, ch.pages).join("\n\n");
                const paragraphs = formatReadingParagraphs(proseText);
                return (
                  <section key={ch.node_id} className={`sh-chapter-card ${ch.is_ending ? "is-ending" : ""}`}>
                    <header className="sh-chapter-head">
                      <div>
                        <span className="sh-chapter-kicker">
                          {ch.is_ending ? `第 ${idx + 1} 幕 · 终章` : `第 ${idx + 1} 幕`}
                        </span>
                        {ch.time_marker && <h2>{ch.time_marker}</h2>}
                      </div>
                      {ch.chosen_from_label && (
                        <span className="sh-entered-from">因「{ch.chosen_from_label}」而来</span>
                      )}
                    </header>

                    {bgUrl && (
                      <div className="sh-chapter-scene">
                        <img src={bgUrl} alt="" loading="lazy" onError={hideBrokenImg} />
                      </div>
                    )}

                    <div className="sh-prose">
                      {paragraphs.map((para, pIdx) => (
                        <p key={pIdx}>{para}</p>
                      ))}
                    </div>

                    {renderChapterChoices(ch)}
                  </section>
                );
              })}

              <footer className="sh-reader-foot">
                <p>——《{post.title}》全 {chapters.length} 幕完 ——</p>
                <div className="sh-actions">
                  <button
                    type="button"
                    className="sh-btn-primary"
                    disabled={replaying}
                    onClick={() => void handleReplaySameTheme()}
                  >
                    {replaying ? "正在为你铺开同主题岔路…" : "以同主题开启我的人生岔路"}
                  </button>
                  <button
                    type="button"
                    className="sh-btn-secondary"
                    onClick={startImmersiveReplay}
                  >
                    ▶ 切换沉浸重走模式
                  </button>
                  <Link className="sh-btn-secondary" to="/v2/community">
                    浏览更多社区故事
                  </Link>
                </div>
              </footer>
            </article>
          ) : (
            <section className="sh-detail-col">
              <p className="sh-section">这份分享的故事全文暂不可用。你仍可以查看原来的海报摘要。</p>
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
            </section>
          )}
        </div>
      )}
    </main>
  );
}
