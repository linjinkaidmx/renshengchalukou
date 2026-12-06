import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { v2Api } from "../../shared/api";
import { onAccountPageResume } from "../landing/accountPageResume";
import type { BranchHistoryItem, ShareCardData, StoryRun } from "../../shared/types";
import { buildFallbackShareCard, readTravelerNickname, resolvePosterShareUrl } from "./shareCardUtils";
import {
  canvasToPngBlob,
  POSTER_HEIGHT,
  POSTER_THEMES,
  POSTER_WIDTH,
  type PosterThemeId,
  type SharePosterRenderInput,
} from "./sharePosterRenderer";
import { useSharePosterCanvas } from "./useSharePosterCanvas";
import "./SharePosterModal.css";

interface SharePosterModalProps {
  open: boolean;
  runId: string;
  initialRun?: StoryRun | null;
  initialCard?: ShareCardData | null;
  initialThemeId?: PosterThemeId;
  history?: BranchHistoryItem[];
  authorName?: string;
  onClose: () => void;
}

export function SharePosterModal({ open, ...props }: SharePosterModalProps) {
  if (!open) return null;
  const endingNodeId = props.initialRun?.tree?.current_node_id;
  return <SharePosterDialog key={JSON.stringify([props.runId, endingNodeId])} {...props} />;
}

function SharePosterDialog({
  runId,
  initialRun,
  initialCard,
  initialThemeId,
  history,
  authorName,
  onClose,
}: Omit<SharePosterModalProps, "open">) {
  const endingNodeId = initialRun?.tree?.current_node_id;
  const [card, setCard] = useState<ShareCardData>(
    () => initialCard ?? buildFallbackShareCard(runId, initialRun, history),
  );
  const [themeId, setThemeId] = useState<PosterThemeId>(initialThemeId ?? "xuan");
  const [posterTitle, setPosterTitle] = useState(card.title);
  const [quote, setQuote] = useState(card.verdict);
  const [quoteIdx, setQuoteIdx] = useState(0);
  const [traveler, setTraveler] = useState<string>(() => readTravelerNickname(authorName));
  const [loadingVerdict, setLoadingVerdict] = useState(Boolean(runId));
  const [canvas, setCanvas] = useState<HTMLCanvasElement | null>(null);
  const [publishing, setPublishing] = useState(false);
  const [userNote, setUserNote] = useState("");
  const [shareLink, setShareLink] = useState<{ url: string; published: boolean } | null>(null);
  const [notice, setNotice] = useState("");
  const fieldEdits = useRef({ title: 0, quote: 0, userNote: false, theme: false, author: false });
  const publicationRevision = useRef(0);

  const applyShareCard = useCallback((next: ShareCardData, editsAtStart = { title: 0, quote: 0 }) => {
    setCard(next);
    if (fieldEdits.current.title === editsAtStart.title) setPosterTitle(next.title);
    if (fieldEdits.current.quote === editsAtStart.quote) {
      setQuote(next.verdict);
      setQuoteIdx(0);
    }

    const url = resolvePosterShareUrl(next.share_post_id);
    const published = next.community_post;
    const matchingPost = url && published?.post_id === next.share_post_id ? published : null;
    setShareLink(url ? { url, published: Boolean(matchingPost) } : null);
    if (!matchingPost) return;

    if (!fieldEdits.current.userNote) setUserNote(matchingPost.user_note || "");
    if (!fieldEdits.current.theme && POSTER_THEMES.some((theme) => theme.id === matchingPost.poster_style)) {
      setThemeId(matchingPost.poster_style);
    }
  }, []);

  useEffect(() => {
    if (!fieldEdits.current.author && authorName?.trim()) {
      setTraveler(authorName.trim());
    }
  }, [authorName]);

  useEffect(() => {
    if (authorName?.trim()) return;
    let active = true;
    let revision = 0;
    const refresh = () => {
      const current = ++revision;
      if (!fieldEdits.current.author) setTraveler(readTravelerNickname());
      void v2Api.authMeFresh().then((who) => {
        if (active && current === revision && !fieldEdits.current.author) {
          setTraveler(readTravelerNickname(who.authenticated ? who.user?.nickname : undefined));
        }
      }).catch(() => {
        // 接口不可用时沿用本地署名兜底。
      });
    };
    refresh();
    const unsubscribe = onAccountPageResume(refresh);
    return () => {
      active = false;
      unsubscribe();
    };
  }, [authorName]);

  useEffect(() => {
    if (!runId) return;
    let active = true;
    const revisionAtStart = publicationRevision.current;
    const isCurrent = () => active && revisionAtStart === publicationRevision.current;
    void v2Api
      .getShareCard(runId, false, endingNodeId)
      .then(({ share_card }) => {
        if (!isCurrent() || !share_card) return;
        applyShareCard(share_card);
        if (share_card.verdict_source === "fallback") {
          setNotice("暂未连上大模型提炼判词，当前展示结局摘句（可点「重新提炼」或手动编辑）");
        }
      })
      .catch(() => {
        if (isCurrent()) {
          setNotice("暂未连上判词服务，当前展示本地摘句");
        }
      })
      .finally(() => {
        if (active) setLoadingVerdict(false);
      });
    return () => {
      active = false;
    };
  }, [runId, endingNodeId, applyShareCard]);

  useEffect(() => {
    const onKeyDown = (e: KeyboardEvent) => {
      if (e.key === "Escape") onClose();
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [onClose]);

  const shareUrl = shareLink?.url ?? null;
  const publishedShareUrl = shareLink?.published ? shareUrl : null;

  const posterInput = useMemo<SharePosterRenderInput>(() => ({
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
  }), [card, posterTitle, quote, traveler, shareUrl, themeId]);
  const { ready: posterReady, painted: posterPainted } = useSharePosterCanvas(canvas, posterInput);
  const canExport = posterReady && posterPainted;

  const handleCycleQuote = () => {
    const list = card.candidate_quotes?.length ? card.candidate_quotes : [card.verdict];
    const nextIdx = (quoteIdx + 1) % list.length;
    fieldEdits.current.quote += 1;
    setQuoteIdx(nextIdx);
    setQuote(list[nextIdx]);
    setNotice("");
  };

  const handleRefreshVerdict = async () => {
    if (loadingVerdict) return;
    const editsAtStart = { ...fieldEdits.current };
    const revisionAtStart = publicationRevision.current;
    setLoadingVerdict(true);
    setNotice("");
    try {
      const { share_card } = await v2Api.getShareCard(runId, true, endingNodeId);
      if (revisionAtStart !== publicationRevision.current) return;
      applyShareCard(share_card, editsAtStart);
      if (share_card.verdict_source === "llm") {
        setNotice("已由 DeepSeek 重新提炼诗意故事名与通关判词");
      } else if (share_card.verdict_source === "fallback") {
        setNotice("本次大模型提炼失败，暂以结局原句兜底，可重试或手动编辑");
      } else {
        setNotice("已为你更新海报文案");
      }
    } catch (e) {
      if (revisionAtStart === publicationRevision.current) {
        setNotice(e instanceof Error ? e.message : "暂无法刷新判词，可先手动编辑文案");
      }
    } finally {
      setLoadingVerdict(false);
    }
  };

  const activeTitle = posterTitle.trim() || card.title || "人生岔路口";

  const handleDownload = async () => {
    if (!canvas || !canExport) return;
    setNotice("");
    try {
      const blob = await canvasToPngBlob(canvas);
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
    if (!canvas || !canExport) return;
    setNotice("");
    try {
      const ClipboardItemCtor = (window as unknown as { ClipboardItem?: typeof ClipboardItem }).ClipboardItem;
      if (!navigator.clipboard?.write || !ClipboardItemCtor) {
        setNotice("当前浏览器不支持直接复制图片，请点击「保存高清海报」");
        return;
      }
      const blob = await canvasToPngBlob(canvas);
      await navigator.clipboard.write([new ClipboardItemCtor({ "image/png": blob })]);
      setNotice("高清海报已复制到剪贴板，可直接粘贴发送");
    } catch {
      setNotice("复制图片未获权限，请点击「保存高清海报」");
    }
  };

  const canNativeShare = typeof navigator !== "undefined" && typeof navigator.share === "function";

  const handleNativeShare = async () => {
    if (!canvas || !canExport || !canNativeShare) return;
    setNotice("");
    try {
      const blob = await canvasToPngBlob(canvas);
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
        ending_node_id: endingNodeId,
        title: activeTitle,
        quote: quote.trim() || card.verdict,
        ...(fieldEdits.current.userNote ? { user_note: userNote.trim() } : {}),
        poster_style: themeId,
        author_nickname: traveler.trim() || "看山旅人",
      });
      publicationRevision.current += 1;
      const url = resolvePosterShareUrl(post.post_id);
      setShareLink(url ? { url, published: true } : null);
      if (!fieldEdits.current.userNote) setUserNote(post.user_note ?? "");
      setNotice("已发布到岔路口社区广场");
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
                ref={setCanvas}
                width={POSTER_WIDTH}
                height={POSTER_HEIGHT}
                className="share-poster-canvas"
                style={{ visibility: posterPainted ? undefined : "hidden" }}
                aria-label="通关分享海报预览图"
              />
              {!posterReady && !posterPainted && (
                <div className="share-poster-mask" role="status">正在绘制高清海报…</div>
              )}
              {posterReady && !posterPainted && (
                <div className="share-poster-mask" role="status">海报暂时无法导出，可尝试切换版式。</div>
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
                    onClick={() => {
                      fieldEdits.current.theme = true;
                      setThemeId(item.id);
                    }}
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
                onChange={(e) => {
                  fieldEdits.current.title += 1;
                  setPosterTitle(e.target.value);
                }}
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
                onChange={(e) => {
                  fieldEdits.current.quote += 1;
                  setQuote(e.target.value);
                }}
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
                onChange={(e) => {
                  fieldEdits.current.author = true;
                  setTraveler(e.target.value);
                }}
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
                onChange={(e) => {
                  fieldEdits.current.userNote = true;
                  setUserNote(e.target.value);
                }}
                placeholder="写下此刻心情，与走过同一路口的旅人共鸣"
              />
            </div>

            {notice && (
              <p className="share-poster-notice" role="status">
                {notice}
              </p>
            )}

            {publishedShareUrl && (
              <div className="share-poster-published-bar" role="status">
                <span>已同步至社区广场</span>
                <div className="share-poster-published-links">
                  <a href={publishedShareUrl}>查看公开页 →</a>
                  <a href="/v2/community">逛逛广场</a>
                </div>
              </div>
            )}

            <div className="share-poster-actions">
              <button type="button" className="share-poster-primary" disabled={!canExport} onClick={() => void handleDownload()}>
                保存高清海报
              </button>
              <button
                type="button"
                className="share-poster-community-btn"
                disabled={publishing}
                onClick={() => void handlePublishCommunity()}
              >
                {publishing ? "发布中…" : publishedShareUrl ? "更新社区海报" : "发布到社区广场"}
              </button>
              <button type="button" className="share-poster-secondary" disabled={!canExport} onClick={() => void handleCopyImage()}>
                复制图片
              </button>
              {canNativeShare && (
                <button type="button" className="share-poster-secondary" disabled={!canExport} onClick={() => void handleNativeShare()}>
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
