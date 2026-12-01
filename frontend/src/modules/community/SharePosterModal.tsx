import { useEffect, useMemo, useRef, useState } from "react";
import { v2Api } from "../../shared/api";
import { FALLBACK_GENRES, getGenreLabel } from "../../shared/genres";
import type { BranchHistoryItem, ShareCardData, StoryRun } from "../../shared/types";
import {
  canvasToPngBlob,
  POSTER_HEIGHT,
  POSTER_THEMES,
  POSTER_WIDTH,
  type PosterThemeId,
  renderSharePoster,
} from "./sharePosterRenderer";
import "./SharePosterModal.css";

interface SharePosterModalProps {
  open: boolean;
  runId: string;
  initialRun?: StoryRun | null;
  history?: BranchHistoryItem[];
  authorName?: string;
  onClose: () => void;
}

function buildFallbackCard(
  runId: string,
  run?: StoryRun | null,
  history?: BranchHistoryItem[],
): ShareCardData {
  const root = run?.tree?.root_id ? run.tree.nodes?.[run.tree.root_id] : undefined;
  const current = run?.tree?.current_node_id ? run.tree.nodes?.[run.tree.current_node_id] : undefined;
  const genre = root?.genre || current?.genre || run?.intent?.genre || "realistic";
  const genreLabel = run?.story_type || getGenreLabel(FALLBACK_GENRES, genre);
  const bgUrl = current?.visual?.background?.url || root?.visual?.background?.url;
  const coverUrl =
    bgUrl && !bgUrl.startsWith("/bg-fallback/")
      ? bgUrl
      : `/life-crossroads/covers/${genre}.webp`;
  const choiceTrail = (history || [])
    .filter((item) => item.depth >= 1 && item.chosen_from_label)
    .map((item) => item.chosen_from_label)
    .slice(0, 4);
  const rawEnding = (run?.ending_text || current?.narrative || run?.opening_preview || "").replace(/\s+/g, " ").trim();
  const sentences = rawEnding
    .split(/[。！？\n]+/)
    .map((s) => s.trim())
    .filter((s) => s.length >= 12 && s.length <= 48)
    .slice(0, 3)
    .map((s) => `${s}。`);
  const verdict =
    run?.share_verdict?.trim() ||
    sentences[0] ||
    "有些路不是想明白了才走，而是迈出第一步才看见方向。";
  const candidateQuotes = Array.from(new Set([verdict, ...sentences])).slice(0, 4);

  return {
    run_id: runId,
    title: run?.share_title?.trim() || run?.title || `${genreLabel} · 终章`,
    genre,
    genre_label: genreLabel,
    tone: run?.intent?.tone || "",
    theme: run?.intent?.theme || "",
    cover_url: coverUrl,
    completed_at: run?.last_played_at || run?.updated_at || new Date().toISOString(),
    stage_count: Math.max((history || []).length, (run?.current_stage || 0) + 1),
    choice_trail: choiceTrail,
    verdict,
    candidate_quotes: candidateQuotes,
    ending_excerpt: rawEnding.slice(0, 140),
  };
}

export function SharePosterModal({
  open,
  runId,
  initialRun,
  history,
  authorName,
  onClose,
}: SharePosterModalProps) {
  const fallbackCard = useMemo(
    () => buildFallbackCard(runId, initialRun, history),
    [runId, initialRun, history],
  );
  const [card, setCard] = useState<ShareCardData>(fallbackCard);
  const [themeId, setThemeId] = useState<PosterThemeId>("xuan");
  const [posterTitle, setPosterTitle] = useState<string>(fallbackCard.title);
  const [quote, setQuote] = useState<string>(fallbackCard.verdict);
  const [quoteIdx, setQuoteIdx] = useState(0);
  const [traveler, setTraveler] = useState<string>(() => {
    if (authorName?.trim()) return authorName.trim();
    try {
      return localStorage.getItem("lks-v2-mock-nickname") || "看山旅人";
    } catch {
      return "看山旅人";
    }
  });
  const [loadingVerdict, setLoadingVerdict] = useState(false);
  const [rendering, setRendering] = useState(false);
  const [publishing, setPublishing] = useState(false);
  const [userNote, setUserNote] = useState("");
  const [publishedPostId, setPublishedPostId] = useState<string | null>(null);
  const [notice, setNotice] = useState("");
  const canvasRef = useRef<HTMLCanvasElement | null>(null);
  const fallbackRef = useRef(fallbackCard);

  useEffect(() => {
    fallbackRef.current = fallbackCard;
  }, [fallbackCard]);

  useEffect(() => {
    if (!open || !authorName?.trim()) return;
    setTraveler(authorName.trim());
  }, [open, authorName]);

  useEffect(() => {
    if (!open) return;
    const base = fallbackRef.current;
    setCard(base);
    setPosterTitle(base.title);
    setQuote(base.verdict);
    setQuoteIdx(0);
    setUserNote("");
    setPublishedPostId(null);
    setNotice("");
  }, [open, runId]);

  useEffect(() => {
    if (!open || !runId) return;
    let active = true;
    setLoadingVerdict(true);
    void v2Api
      .getShareCard(runId)
      .then(({ share_card }) => {
        if (!active || !share_card) return;
        setCard(share_card);
        setPosterTitle(share_card.title);
        setQuote(share_card.verdict);
        setQuoteIdx(0);
        if (share_card.verdict_source === "fallback") {
          setNotice("暂未连上大模型提炼判词，当前展示结局摘句（可点「重新提炼」或手动编辑）");
        }
        if (share_card.community_post) {
          setPublishedPostId(share_card.community_post.post_id);
          setUserNote(share_card.community_post.user_note || "");
          if (POSTER_THEMES.some((t) => t.id === share_card.community_post?.poster_style)) {
            setThemeId(share_card.community_post.poster_style);
          }
        }
      })
      .catch(() => {
        if (active) {
          setNotice("暂未连上判词服务，当前展示本地摘句");
        }
      })
      .finally(() => {
        if (active) setLoadingVerdict(false);
      });
    return () => {
      active = false;
    };
  }, [open, runId]);

  useEffect(() => {
    if (!open) return;
    const onKeyDown = (e: KeyboardEvent) => {
      if (e.key === "Escape") onClose();
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [open, onClose]);

  const shareUrl = useMemo(() => {
    const origin =
      typeof window !== "undefined" && window.location?.origin
        ? window.location.origin
        : "https://renshengchalukou.example";
    const targetPostId = publishedPostId || card.share_post_id;
    if (targetPostId) {
      return `${origin}/v2/share/${encodeURIComponent(targetPostId)}`;
    }
    return `${origin}/v2/community?from=poster&genre=${encodeURIComponent(card.genre || "realistic")}`;
  }, [card.genre, card.share_post_id, publishedPostId]);

  useEffect(() => {
    if (!open || !canvasRef.current) return;
    let cancelled = false;
    setRendering(true);
    void renderSharePoster(canvasRef.current, {
      runId: card.run_id,
      title: posterTitle.trim() || card.title,
      genre: card.genre,
      genreLabel: card.genre_label,
      tone: card.tone,
      coverUrl: card.cover_url,
      completedAt: card.completed_at,
      stageCount: card.stage_count,
      choiceTrail: card.choice_trail,
      quote,
      authorName: traveler,
      shareUrl,
      themeId,
    })
      .catch(() => {
        // Canvas 异常静默兜底
      })
      .finally(() => {
        if (!cancelled) setRendering(false);
      });
    return () => {
      cancelled = true;
    };
  }, [open, card, posterTitle, quote, traveler, shareUrl, themeId]);

  if (!open) return null;

  const handleCycleQuote = () => {
    const list = card.candidate_quotes?.length ? card.candidate_quotes : [card.verdict];
    const nextIdx = (quoteIdx + 1) % list.length;
    setQuoteIdx(nextIdx);
    setQuote(list[nextIdx]);
    setNotice("");
  };

  const handleRefreshVerdict = async () => {
    if (loadingVerdict) return;
    setLoadingVerdict(true);
    setNotice("");
    try {
      const { share_card } = await v2Api.getShareCard(runId, true);
      setCard(share_card);
      setPosterTitle(share_card.title);
      setQuote(share_card.verdict);
      setQuoteIdx(0);
      if (share_card.verdict_source === "llm") {
        setNotice("已由 DeepSeek 重新提炼诗意故事名与通关判词");
      } else if (share_card.verdict_source === "fallback") {
        setNotice("本次大模型提炼失败，暂以结局原句兜底，可重试或手动编辑");
      } else {
        setNotice("已为你更新海报文案");
      }
    } catch (e) {
      setNotice(e instanceof Error ? e.message : "暂无法刷新判词，可先手动编辑文案");
    } finally {
      setLoadingVerdict(false);
    }
  };

  const activeTitle = posterTitle.trim() || card.title || "人生岔路口";

  const handleDownload = async () => {
    if (!canvasRef.current) return;
    setNotice("");
    try {
      const blob = await canvasToPngBlob(canvasRef.current);
      const url = URL.createObjectURL(blob);
      const a = document.createElement("a");
      const safeTitle = activeTitle.replace(/[\\/:*?"<>|]/g, "_").slice(0, 24);
      a.href = url;
      a.download = `人生岔路口-${safeTitle}.png`;
      document.body.appendChild(a);
      a.click();
      document.body.removeChild(a);
      window.setTimeout(() => URL.revokeObjectURL(url), 1000);
      setNotice("海报已保存为高清 PNG 图片");
    } catch {
      setNotice("浏览器未支持直接导出，请尝试右键图片另存");
    }
  };

  const handleCopyImage = async () => {
    if (!canvasRef.current) return;
    setNotice("");
    try {
      const ClipboardItemCtor = (window as unknown as { ClipboardItem?: typeof ClipboardItem }).ClipboardItem;
      if (!navigator.clipboard?.write || !ClipboardItemCtor) {
        setNotice("当前浏览器不支持直接复制图片，请点击「保存高清海报」");
        return;
      }
      const blob = await canvasToPngBlob(canvasRef.current);
      await navigator.clipboard.write([new ClipboardItemCtor({ "image/png": blob })]);
      setNotice("高清海报已复制到剪贴板，可直接粘贴发送");
    } catch {
      setNotice("复制图片未获权限，请点击「保存高清海报」");
    }
  };

  const canNativeShare = typeof navigator !== "undefined" && typeof navigator.share === "function";

  const handleNativeShare = async () => {
    if (!canvasRef.current || !canNativeShare) return;
    setNotice("");
    try {
      const blob = await canvasToPngBlob(canvasRef.current);
      const file = new File([blob], `人生岔路口-${activeTitle}.png`, { type: "image/png" });
      await navigator.share({
        title: `《${activeTitle}》· 人生岔路口`,
        text: quote,
        files: [file],
      });
    } catch {
      // 用户取消分享时不报错
    }
  };

  const handlePublishCommunity = async () => {
    if (publishing || !runId) return;
    setPublishing(true);
    setNotice("");
    try {
      const { post } = await v2Api.publishCommunityPost({
        run_id: runId,
        title: activeTitle,
        quote: quote.trim() || card.verdict,
        user_note: userNote.trim(),
        poster_style: themeId,
        author_nickname: traveler.trim() || "看山旅人",
      });
      setPublishedPostId(post.post_id);
      setNotice("已发布到岔路口社区广场！海报二维码已切换为专属作品页链接");
    } catch (e) {
      setNotice(e instanceof Error ? e.message : "发布到社区广场失败，请稍后重试");
    } finally {
      setPublishing(false);
    }
  };

  return (
    <div
      className="share-poster-backdrop"
      role="presentation"
      onClick={(e) => {
        if (e.target === e.currentTarget) onClose();
      }}
    >
      <section
        className="share-poster-dialog"
        role="dialog"
        aria-modal="true"
        aria-labelledby="share-poster-heading"
      >
        <header className="share-poster-head">
          <div className="share-poster-brand">
            <img src="/brand-logo.svg" alt="人生岔路口 Logo" />
            <div>
              <h2 id="share-poster-heading">生成你的通关分享海报</h2>
            </div>
          </div>
          <button type="button" className="share-poster-close" aria-label="关闭分享海报弹窗" onClick={onClose}>
            ✕
          </button>
        </header>

        <div className="share-poster-body">
          <div className="share-poster-preview-pane">
            <div className="share-poster-frame">
              <canvas
                ref={canvasRef}
                width={POSTER_WIDTH}
                height={POSTER_HEIGHT}
                className="share-poster-canvas"
                aria-label="通关分享海报预览图"
              />
              {(loadingVerdict || rendering) && (
                <div className="share-poster-mask" role="status">
                  {loadingVerdict ? "正在提炼诗意故事名与通关判词…" : "正在绘制高清海报…"}
                </div>
              )}
            </div>
          </div>

          <div className="share-poster-controls">
            <div className="share-poster-group">
              <span className="share-poster-label">1. 选择海报版式</span>
              <div className="share-poster-themes" role="group" aria-label="海报版式">
                {POSTER_THEMES.map((item) => (
                  <button
                    key={item.id}
                    type="button"
                    className="share-poster-theme-btn"
                    aria-pressed={themeId === item.id}
                    onClick={() => setThemeId(item.id)}
                  >
                    <strong>{item.label}</strong>
                    <span>{item.desc}</span>
                  </button>
                ))}
              </div>
            </div>

            <div className="share-poster-group">
              <div className="share-poster-label-row">
                <label className="share-poster-label" htmlFor="share-poster-title-input">
                  2. 故事名（诗意题名）
                </label>
                <div className="share-poster-mini-actions">
                  <button
                    type="button"
                    className="share-poster-mini-btn"
                    disabled={loadingVerdict}
                    onClick={() => void handleRefreshVerdict()}
                  >
                    {loadingVerdict ? "生成中…" : "重新提炼"}
                  </button>
                </div>
              </div>
              <input
                id="share-poster-title-input"
                className="share-poster-input"
                type="text"
                maxLength={24}
                value={posterTitle}
                onChange={(e) => setPosterTitle(e.target.value)}
                placeholder="为这段人生拟一个诗意名字"
              />
            </div>

            <div className="share-poster-group">
              <div className="share-poster-label-row">
                <label className="share-poster-label" htmlFor="share-poster-quote-input">
                  3. 通关判词 / 海报金句
                </label>
                <div className="share-poster-mini-actions">
                  {card.candidate_quotes.length > 1 && (
                    <button type="button" className="share-poster-mini-btn" onClick={handleCycleQuote}>
                      换一句
                    </button>
                  )}
                </div>
              </div>
              <textarea
                id="share-poster-quote-input"
                className="share-poster-textarea"
                rows={3}
                maxLength={64}
                value={quote}
                onChange={(e) => setQuote(e.target.value)}
                placeholder="输入你最想印在海报上的那句话"
              />
            </div>

            <div className="share-poster-group">
              <label className="share-poster-label" htmlFor="share-poster-author-input">
                4. 旅人署名
              </label>
              <input
                id="share-poster-author-input"
                className="share-poster-input"
                type="text"
                maxLength={16}
                value={traveler}
                onChange={(e) => setTraveler(e.target.value)}
                placeholder="看山旅人"
              />
            </div>

            <div className="share-poster-group">
              <label className="share-poster-label" htmlFor="share-poster-note-input">
                5. 一句话感想（选填，发布到社区时展示）
              </label>
              <input
                id="share-poster-note-input"
                className="share-poster-input"
                type="text"
                maxLength={120}
                value={userNote}
                onChange={(e) => setUserNote(e.target.value)}
                placeholder="写下此刻心情，与走过同一路口的旅人共鸣"
              />
            </div>

            {notice && (
              <p className="share-poster-notice" role="status">
                {notice}
              </p>
            )}

            {publishedPostId && (
              <div className="share-poster-published-bar" role="status">
                <span>已同步至社区广场</span>
                <div className="share-poster-published-links">
                  <a href={`/v2/share/${encodeURIComponent(publishedPostId)}`}>查看公开页 →</a>
                  <a href="/v2/community">逛逛广场</a>
                </div>
              </div>
            )}

            <div className="share-poster-actions">
              <button type="button" className="share-poster-primary" onClick={() => void handleDownload()}>
                保存高清海报
              </button>
              <button
                type="button"
                className="share-poster-community-btn"
                disabled={publishing}
                onClick={() => void handlePublishCommunity()}
              >
                {publishing ? "发布中…" : publishedPostId ? "更新社区海报" : "发布到社区广场"}
              </button>
              <button type="button" className="share-poster-secondary" onClick={() => void handleCopyImage()}>
                复制图片
              </button>
              {canNativeShare && (
                <button type="button" className="share-poster-secondary" onClick={() => void handleNativeShare()}>
                  系统分享
                </button>
              )}
            </div>
          </div>
        </div>
      </section>
    </div>
  );
}
