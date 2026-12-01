// 结局页：分页因果结局 + 看山结语 + 本局真实原帖清单 + 右侧回看轨与一键回退重选。

import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { useNavigate, useParams } from "react-router-dom";
import { paginateNarrative, formatReadingParagraphs } from "../../shared/paginateNarrative";
import { v2Api } from "../api";
import { BranchHistoryRail } from "../components/BranchHistoryRail";
import { SharePosterModal } from "../components/SharePosterModal";
import { useReviewNode } from "../useReviewNode";
import { StoryRecovery } from "../components/StoryRecovery";
import { VoicePlayer } from "../voice/VoicePlayer";
import { createVoiceProvider } from "../voice/voiceProviderFactory";
import { updateBgmFromNode } from "../music/bgmPlayer";
import type { BgmTrackView, BranchHistoryItem, StoryRun } from "../types";

export function V2EndingPage() {
  const { runId = "" } = useParams();
  const nav = useNavigate();
  const [run, setRun] = useState<StoryRun | null>(null);
  const [history, setHistory] = useState<BranchHistoryItem[]>([]);
  const [reviewNodeId, setReviewNodeId] = useReviewNode();
  const [busy, setBusy] = useState(false);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const loadingRef = useRef(false);
  const [pageState, setPageState] = useState<{ key: string; index: number }>({ key: runId, index: 0 });
  const [autoPlayKey, setAutoPlayKey] = useState<string | null>(null);
  const [shareOpen, setShareOpen] = useState(false);
  const voiceProvider = useMemo(() => createVoiceProvider(), []);

  useEffect(() => {
    return () => {
      voiceProvider.dispose?.();
    };
  }, [voiceProvider]);

  const load = useCallback(async () => {
    if (loadingRef.current) return;
    loadingRef.current = true;
    setLoading(true); setError(null);
    try {
      const { run: fresh } = await v2Api.getRun(runId);
      if (fresh.status !== "completed") {
        nav("/v2/story/" + runId, { replace: true });
        return;
      }
      setRun(fresh);
      void v2Api.getHistory(runId).then((r) => setHistory(r.history || [])).catch(() => {});
    } catch (e) {
      setError(e instanceof Error ? e.message : "结局读取失败");
    } finally {
      loadingRef.current = false; setLoading(false);
    }
  }, [runId, nav]);
  useEffect(() => { void load(); }, [load]);

  const endingNode = run?.tree?.current_node_id ? run.tree.nodes?.[run.tree.current_node_id] : undefined;
  // 结局幕配乐：endingNode 的树视图类型上没有 bgm 字段声明，但后端 JSON 里带，读取时宽松断言
  const endingBgm = (endingNode as (typeof endingNode & { bgm?: BgmTrackView | null }) | undefined)?.bgm;
  useEffect(() => {
    updateBgmFromNode(endingBgm ? { bgm: endingBgm } : null);
  }, [endingBgm]);
  const reviewItem = reviewNodeId
    ? history.find((h) => h.node_id === reviewNodeId && h.node_id !== endingNode?.node_id) ?? null
    : null;
  const pageKey = reviewItem ? `rev:${reviewItem.node_id}` : runId;
  const pageIndex = pageState.key === pageKey ? pageState.index : 0;
  const setPageIndex = (updater: number | ((prev: number) => number)) =>
    setPageState((prev) => {
      const cur = prev.key === pageKey ? prev.index : 0;
      const next = typeof updater === "function" ? updater(cur) : updater;
      return { key: pageKey, index: next };
    });

  const pages = reviewItem
    ? paginateNarrative(reviewItem.narrative, reviewItem.pages)
    : paginateNarrative(run?.ending_text || (endingNode?.is_ending ? endingNode.narrative : ""),
        endingNode?.is_ending ? endingNode.pages : undefined);
  const safePageIndex = Math.min(pageIndex, Math.max(0, pages.length - 1));
  const rawPageText = pages[safePageIndex] ?? "";
  useEffect(() => {
    window.scrollTo?.({ top: 0, behavior: "instant" });
  }, [pageKey, safePageIndex]);
  const currentText = rawPageText || "（结局生成中）";
  const atLastPage = safePageIndex >= Math.max(0, pages.length - 1);
  const displaySpeechSegments = reviewItem ? reviewItem.speech_segments : endingNode?.speech_segments;

  const handleAutoAdvance = () => {
    if (safePageIndex >= pages.length - 1) return;
    const nextIdx = safePageIndex + 1;
    setAutoPlayKey(`${pageKey}:${nextIdx}`);
    setPageIndex(nextIdx);
  };

  const handleRewind = async (targetNodeId?: string) => {
    if (busy) return;
    setBusy(true);
    try {
      await v2Api.rewind(runId, targetNodeId);
      nav(`/v2/story/${runId}`);
    } finally {
      setBusy(false);
    }
  };

  if (loading || error || !run || !pages.length) {
    return <main className="v2-page is-xuan-theme is-loading-stage">
      <StoryRecovery busy={loading} error={error || (!loading ? "结局尚未完整保存，已保留原存档。" : null)}
        busyTitle="正在读取结局"
        errorTitle="暂时无法读取结局"
        errorMessage="结局暂时无法读取，原存档已保留。"
        busyActionLabel="正在读取…"
        retryLabel="重新读取结局"
        onRetry={() => void load()} onBack={() => nav("/v2#story-archives")} />
    </main>;
  }
  return (
    <main className="v2-page is-xuan-theme v2-page-with-rail v2-ending-page">
      <div className="v2-topbar v2-reader-topbar">
        <div className="v2-reader-heading">
        <button className="v2-link" onClick={() => nav("/v2")}>← 首页</button>
        <span className="v2-meta v2-reader-progress" aria-live="polite">
          {reviewItem ? `回看第 ${reviewItem.depth + 1} 幕` : "结局 · 一个周目"}
          {pages.length > 1 ? ` · 第 ${safePageIndex + 1} / ${pages.length} 页` : ""}
        </span>
        </div>
        <div className="v2-reader-links">
        {history.length > 1 && (
          <button
            type="button"
            className="v2-link v2-rewind-link"
            disabled={busy}
            onClick={() => void handleRewind()}
          >
            ↩ 退回上一分支
          </button>
        )}
        <button type="button" className="v2-link" onClick={() => nav(`/v2/replay/${encodeURIComponent(runId)}`)}>重走来时路</button>
        <button className="v2-link" onClick={() => nav(`/v2/tree/${runId}`)}>分支地图</button>
        <button className="v2-link" onClick={() => nav("/v2/community")}>社区广场</button>
        </div>
      </div>
      {!run ? <p>加载结局…</p> : (
        <div className="v2-story-shell">
          <div className="v2-story-main">
          {reviewItem && (
            <div className="v2-review-banner" role="status">
              <div className="v2-review-text">
                <b>📖 正在回看第 {reviewItem.depth + 1} 幕（只读模式）</b>
                <span>{reviewItem.time_marker}</span>
              </div>
              <div className="v2-review-actions">
                <button type="button" className="v2-pager-btn" onClick={() => setReviewNodeId(null)}>
                  回到结局 →
                </button>
                <button
                  type="button"
                  className="v2-pager-btn primary"
                  disabled={busy}
                  onClick={() => void handleRewind(reviewItem.node_id)}
                >
                  ↩ 回退到此分支重选
                </button>
              </div>
            </div>
          )}
          <section className={`v2-card v2-story ${reviewItem ? "is-review-mode" : ""}`}>
            <h2 className="v2-h2">
              {reviewItem ? `第 ${reviewItem.depth + 1} 幕 · ${reviewItem.chosen_from_label || "开局定基文"}` : "后来"}
            </h2>
            <div className="v2-narrative">
              {formatReadingParagraphs(currentText).map((p, i) => <p key={i}>{p}</p>)}
            </div>
            <VoicePlayer
              key={`${pageKey}:${safePageIndex}`}
              segments={displaySpeechSegments}
              pageIndex={safePageIndex}
              pageCount={pages.length}
              fallbackText={rawPageText}
              playbackKey={`${pageKey}:${safePageIndex}`}
              ledger={run.ledger}
              provider={voiceProvider}
              autoPlayOnMount={autoPlayKey === `${pageKey}:${safePageIndex}`}
              onPageComplete={pages.length > 1 ? handleAutoAdvance : undefined}
            />

            {pages.length > 1 && (
              <div className="v2-pager" aria-label="结局分页导航">
                <button
                  type="button"
                  className="v2-pager-btn"
                  disabled={safePageIndex <= 0}
                  onClick={() => {
                    setAutoPlayKey(null);
                    setPageIndex((i) => Math.max(0, i - 1));
                  }}
                >
                  ← 上一页
                </button>
                <div className="v2-page-dots">
                  {pages.map((_, idx) => (
                    <button
                      key={idx}
                      type="button"
                      aria-label={`第 ${idx + 1} 页`}
                      className={`v2-page-dot ${idx === safePageIndex ? "active" : ""}`}
                      onClick={() => {
                        setAutoPlayKey(null);
                        setPageIndex(idx);
                      }}
                    />
                  ))}
                </div>
                {!atLastPage ? (
                  <button
                    type="button"
                    className="v2-pager-btn primary"
                    onClick={() => {
                      setAutoPlayKey(null);
                      setPageIndex((i) => Math.min(pages.length - 1, i + 1));
                    }}
                  >
                    下一页 →
                  </button>
                ) : (
                  <span className="v2-page-status">{reviewItem ? "本幕末页" : "全篇完"}</span>
                )}
              </div>
            )}
          </section>
          <section className="v2-card">
            <h2 className="v2-h2">本局素材出处与 AI 续写（{run.sources.length} 条）</h2>
            <ul className="v2-list">
              {run.sources.map((source, i) => {
                const isOriginal = source.origin_kind === "zhihu_post" && Boolean(source.url);
                const badgeText = source.origin_kind === "ai_prediction"
                  ? "AI 预测续写"
                  : isOriginal ? "知乎原帖链接" : "来源待核实";
                return (
                  <li key={source.source_id || i}>
                    <span className="v2-badge">{badgeText}</span>{" "}
                    {isOriginal ? (
                      <a href={source.url} target="_blank" rel="noopener noreferrer">
                        {source.title || "查看知乎原帖"}
                      </a>
                    ) : (
                      <span>{source.title || source.source_id}</span>
                    )}
                    {source.author_name ? ` · ${source.author_name}` : ""}
                  </li>
                );
              })}
            </ul>
          </section>
          <div className="v2-ending-actions">
            <button
              type="button"
              className="v2-primary"
              onClick={() => setShareOpen(true)}
            >
              生成分享海报
            </button>
            <button
              type="button"
              className="v2-secondary-btn"
              onClick={() => nav(`/v2/replay/${encodeURIComponent(runId)}`)}
            >
              重走一遍来时路
            </button>
            {history.length > 1 && (
              <button
                type="button"
                className="v2-secondary-btn"
                disabled={busy}
                onClick={() => void handleRewind()}
              >
                ↩ 回退到上一分支重选结局
              </button>
            )}
            <button type="button" className="v2-secondary-btn" onClick={() => nav("/v2/community")}>
              逛逛社区广场
            </button>
            <button type="button" className="v2-secondary-btn" onClick={() => nav("/v2")}>
              返回首页
            </button>
            <button className="v2-secondary-btn" onClick={() => nav("/v2")}>再走一条路（新周目）</button>
          </div>
          </div>
          <BranchHistoryRail
            history={history}
            currentNodeId={endingNode?.node_id}
            reviewNodeId={reviewNodeId}
            busy={busy}
            onSelectReview={(nid) => setReviewNodeId(nid)}
            onRewind={handleRewind}
          />
        </div>
      )}
      <SharePosterModal
        open={shareOpen}
        runId={runId}
        initialRun={run}
        history={history}
        onClose={() => setShareOpen(false)}
      />
    </main>
  );
}
