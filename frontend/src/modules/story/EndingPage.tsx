// 结局页：三幕电影感收束 —— 黑屏流式「后来」→ 终局海报居中渐显 → 判词、操作按键、卷宗与回看轨错峰渐显。

import {
  useCallback,
  useEffect,
  useMemo,
  useRef,
  useState,
  type CSSProperties,
} from "react";
import { useLocation, useNavigate, useParams } from "react-router-dom";
import { formatReadingParagraphs, paginateNarrative } from "../../shared/paginateNarrative";
import { v2Api } from "../../shared/api";
import { BranchHistoryRail } from "./BranchHistoryRail";
import { SharePosterModal } from "../community/SharePosterModal";
import {
  buildFallbackShareCard,
  readTravelerNickname,
  resolveDefaultEndingPosterTheme,
  resolvePosterShareUrl,
} from "../community/shareCardUtils";
import {
  canvasToPngBlob,
  POSTER_HEIGHT,
  POSTER_THEMES,
  POSTER_WIDTH,
  type PosterThemeId,
  type SharePosterRenderInput,
} from "../community/sharePosterRenderer";
import { useSharePosterCanvas } from "../community/useSharePosterCanvas";
import { StoryRecovery } from "./StoryRecovery";
import { XuanAmbientMotes } from "../landing/XuanAmbientMotes";
import { onAccountPageResume } from "../landing/accountPageResume";
import { updateBgmFromNode } from "../music/bgmPlayer";
import {
  isTypingMuted,
  playProloguePageTurn,
  playTypingTick,
  primeTypingAudio,
  setTypingMuted,
} from "../music/typingSound";
import type { BgmTrackView, BranchHistoryItem, ShareCardData, StoryRun } from "../../shared/types";
import { useReviewNode } from "./useReviewNode";
import {
  clearEndingRevealed,
  hasRevealedEnding,
  markEndingRevealed,
} from "./endingRevealState";
import { voiceLedgerForPath } from "../voice/spokenText";
import { VoicePlayer } from "../voice/VoicePlayer";
import { createVoiceProvider } from "../voice/voiceProviderFactory";
import "./EndingPage.css";

type EndingPhase = "epilogue" | "epilogue-out" | "poster" | "revealed";
type DossierTab = "epilogue" | "sources";

const EPILOGUE_CHAR_MS = 48;
const EPILOGUE_AUTO_PAGE_MS = 1600;
const EPILOGUE_FINAL_HOLD_MS = 2200;
const EPILOGUE_EXIT_MS = 520;
const POSTER_FADE_TIMEOUT_MS = 1400;

function sliceParagraphsByChars(
  paragraphs: string[],
  typedChars: number,
): Array<{ text: string; active: boolean }> {
  if (!paragraphs.length) return [{ text: "", active: true }];
  if (typedChars <= 0) return [{ text: "", active: true }];
  const out: Array<{ text: string; active: boolean }> = [];
  let remaining = typedChars;
  for (let i = 0; i < paragraphs.length; i += 1) {
    const para = paragraphs[i];
    if (remaining <= para.length) {
      out.push({ text: para.slice(0, remaining), active: true });
      return out;
    }
    out.push({ text: para, active: false });
    remaining -= para.length;
  }
  if (out.length > 0) {
    out[out.length - 1] = { ...out[out.length - 1], active: true };
  }
  return out;
}

export function V2EndingPage() {
  const { runId = "" } = useParams();
  const nav = useNavigate();
  const location = useLocation();
  const [run, setRun] = useState<StoryRun | null>(null);
  const [history, setHistory] = useState<BranchHistoryItem[]>([]);
  const [reviewNodeId, setReviewNodeId] = useReviewNode();
  const [busy, setBusy] = useState(false);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const loadingRef = useRef(false);

  const skipEpilogue =
    Boolean((location.state as { skipEpilogue?: boolean } | null)?.skipEpilogue) ||
    hasRevealedEnding(runId);

  // 三幕节奏状态：epilogue（黑屏流式「后来」）→ epilogue-out（淡出）→ poster（终局海报渐显）→ revealed（按键与卷宗渐显）
  const [phase, setPhase] = useState<EndingPhase>(() =>
    reviewNodeId || skipEpilogue ? "revealed" : "epilogue",
  );
  const [epilogueIdx, setEpilogueIdx] = useState(0);
  const [epilogueTyped, setEpilogueTyped] = useState(0);
  const [autoTurn, setAutoTurn] = useState(false);
  const [typingMuted, setTypingMutedState] = useState(() => isTypingMuted());

  // 终局海报状态
  const [loadedShareCard, setLoadedShareCard] = useState<{ run: StoryRun; card: ShareCardData } | null>(null);
  const [traveler, setTraveler] = useState(() => readTravelerNickname());
  const [manualTheme, setManualTheme] = useState<PosterThemeId | null>(null);
  const [posterCanvas, setPosterCanvas] = useState<HTMLCanvasElement | null>(null);
  const [saveToast, setSaveToast] = useState("");
  const [shareOpen, setShareOpen] = useState(false);

  // 终局卷宗切页（后来全文 / 素材出处）与分页朗读
  const [dossierTab, setDossierTab] = useState<DossierTab>("epilogue");
  const [pageState, setPageState] = useState<{ key: string; index: number }>({ key: runId, index: 0 });
  const [autoPlayKey, setAutoPlayKey] = useState<string | null>(null);
  const voiceProvider = useMemo(() => createVoiceProvider(), []);

  const exitTimerRef = useRef<number | null>(null);
  const saveToastTimerRef = useRef<number | null>(null);

  useEffect(() => {
    setTypingMuted(typingMuted);
  }, [typingMuted]);

  useEffect(() => {
    return () => {
      voiceProvider.dispose?.();
      if (exitTimerRef.current !== null) window.clearTimeout(exitTimerRef.current);
      if (saveToastTimerRef.current !== null) window.clearTimeout(saveToastTimerRef.current);
    };
  }, [voiceProvider]);

  const load = useCallback(async () => {
    if (loadingRef.current) return;
    loadingRef.current = true;
    setLoading(true);
    setError(null);
    try {
      const { run: fresh } = await v2Api.getRun(runId);
      if (fresh.status !== "completed") {
        nav("/v2/story/" + runId, { replace: true });
        return;
      }
      setRun(fresh);
      void v2Api
        .getHistory(runId)
        .then((r) => setHistory(r.history || []))
        .catch(() => {});
    } catch (e) {
      setError(e instanceof Error ? e.message : "结局读取失败");
    } finally {
      loadingRef.current = false;
      setLoading(false);
    }
  }, [runId, nav]);

  useEffect(() => {
    void load();
  }, [load]);

  // 回到页面时重新确认账号，避免终局海报继续使用上一个账号的署名。
  useEffect(() => {
    let active = true;
    let revision = 0;
    const refresh = () => {
      const current = ++revision;
      setTraveler(readTravelerNickname());
      void v2Api.authMeFresh().then((who) => {
        if (active && current === revision) {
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
  }, []);

  // 后台静默拉取诗意故事名与通关判词，在黑屏「后来」流式期间就准备好终局海报元数据
  useEffect(() => {
    if (!run || run.run_id !== runId) return;
    let active = true;
    void v2Api
      .getShareCard(runId, false, run.tree?.current_node_id)
      .then(({ share_card }) => {
        if (active && share_card) {
          setLoadedShareCard({ run, card: share_card });
        }
      })
      .catch(() => {
        // 静默使用本地 fallback 卡片
      });
    return () => {
      active = false;
    };
  }, [run, runId]);

  const endingNode = run?.tree?.current_node_id ? run.tree.nodes?.[run.tree.current_node_id] : undefined;
  const endingBgm = (endingNode as (typeof endingNode & { bgm?: BgmTrackView | null }) | undefined)?.bgm;
  useEffect(() => {
    updateBgmFromNode(endingBgm ? { bgm: endingBgm } : null);
  }, [endingBgm]);

  const reviewItem = reviewNodeId
    ? history.find((h) => h.node_id === reviewNodeId && h.node_id !== endingNode?.node_id) ?? null
    : null;

  const voicePath = reviewItem
    ? reviewItem.path_id ?? run?.tree?.nodes[reviewItem.node_id]?.path_id
    : endingNode?.path_id;
  const voiceLedger = useMemo(() => voiceLedgerForPath(run?.ledger, voicePath, run?.voice_assignments),
    [run, voicePath]);

  const handleSelectReview = useCallback(
    (nid: string | null) => {
      if (nid) {
        if (exitTimerRef.current !== null) {
          window.clearTimeout(exitTimerRef.current);
          exitTimerRef.current = null;
        }
        setPhase("revealed");
      }
      setReviewNodeId(nid);
    },
    [setReviewNodeId],
  );

  const endingPages = useMemo(
    () =>
      paginateNarrative(
        run?.ending_text || (endingNode?.is_ending ? endingNode.narrative : ""),
        endingNode?.is_ending ? endingNode.pages : undefined,
      ),
    [run?.ending_text, endingNode?.is_ending, endingNode?.narrative, endingNode?.pages],
  );

  const pages = reviewItem
    ? paginateNarrative(reviewItem.narrative, reviewItem.pages)
    : endingPages;

  const pageKey = reviewItem ? `rev:${reviewItem.node_id}` : runId;
  const pageIndex = pageState.key === pageKey ? pageState.index : 0;
  const setPageIndex = (updater: number | ((prev: number) => number)) =>
    setPageState((prev) => {
      const cur = prev.key === pageKey ? prev.index : 0;
      const next = typeof updater === "function" ? updater(cur) : updater;
      return { key: pageKey, index: next };
    });

  const safePageIndex = Math.min(pageIndex, Math.max(0, pages.length - 1));
  const rawPageText = pages[safePageIndex] ?? "";
  const currentText = rawPageText || "（结局生成中）";
  const atLastPage = safePageIndex >= Math.max(0, pages.length - 1);
  const displaySpeechSegments = reviewItem ? reviewItem.speech_segments : endingNode?.speech_segments;

  useEffect(() => {
    if (reviewItem) {
      window.scrollTo?.({ top: 0, behavior: "instant" });
    }
  }, [pageKey, safePageIndex, reviewItem]);

  // 终局海报元数据与版式
  const fallbackCard = useMemo(
    () => buildFallbackShareCard(runId, run, history),
    [runId, run, history],
  );
  const remoteShareCard = loadedShareCard?.run === run && run?.run_id === runId ? loadedShareCard.card : null;
  const activeCard = remoteShareCard ?? fallbackCard;

  const communityStyle = activeCard.community_post?.poster_style;
  const posterTheme: PosterThemeId =
    manualTheme ??
    (communityStyle && POSTER_THEMES.some((t) => t.id === communityStyle)
      ? communityStyle
      : resolveDefaultEndingPosterTheme(activeCard.genre, run?.story_type));

  const shareUrl = resolvePosterShareUrl(remoteShareCard?.share_post_id);

  // 预加载封面图，确保终局海报渐显时无需等待图片解码
  useEffect(() => {
    if (!activeCard.cover_url || typeof window === "undefined" || typeof window.Image !== "function") return;
    const img = new window.Image();
    img.src = activeCard.cover_url;
  }, [activeCard.cover_url]);

  const effectivePhase: EndingPhase = reviewItem ? "revealed" : phase;

  useEffect(() => {
    if (effectivePhase === "revealed" && !reviewItem && run?.run_id === runId) {
      markEndingRevealed(runId);
    }
  }, [effectivePhase, reviewItem, run?.run_id, runId]);

  // ---------------- 阶段 1：黑屏流式「后来」 ----------------
  const safeEpilogueIdx = Math.min(epilogueIdx, Math.max(0, endingPages.length - 1));
  const epilogueRawText = endingPages[safeEpilogueIdx] ?? "";
  const epilogueParagraphs = useMemo(() => {
    const formatted = formatReadingParagraphs(epilogueRawText);
    return formatted.length ? formatted : [epilogueRawText];
  }, [epilogueRawText]);
  const epilogueTotalChars = useMemo(
    () => epilogueParagraphs.reduce((sum, p) => sum + p.length, 0),
    [epilogueParagraphs],
  );
  const epiloguePageDone = epilogueTotalChars > 0 && epilogueTyped >= epilogueTotalChars;
  const isFinalEpiloguePage = safeEpilogueIdx >= Math.max(0, endingPages.length - 1);

  const epilogueTypedRef = useRef(0);
  useEffect(() => {
    epilogueTypedRef.current = epilogueTyped;
  }, [epilogueTyped]);

  // 解锁打字机 Web Audio
  useEffect(() => {
    if (effectivePhase !== "epilogue") return;
    primeTypingAudio();
    const unlock = () => primeTypingAudio();
    window.addEventListener("pointerdown", unlock, { once: true });
    return () => window.removeEventListener("pointerdown", unlock);
  }, [effectivePhase]);

  // 逐字流式推进
  useEffect(() => {
    if (effectivePhase !== "epilogue" || loading || !run || !endingPages.length || epiloguePageDone) {
      return;
    }
    const timer = window.setInterval(() => {
      if (epilogueTypedRef.current >= epilogueTotalChars) return;
      epilogueTypedRef.current += 1;
      playTypingTick();
      setEpilogueTyped(epilogueTypedRef.current);
    }, EPILOGUE_CHAR_MS);
    return () => window.clearInterval(timer);
  }, [effectivePhase, loading, run, endingPages.length, epiloguePageDone, epilogueTotalChars, safeEpilogueIdx]);

  const beginPosterReveal = useCallback(() => {
    if (phase !== "epilogue" || exitTimerRef.current !== null) return;
    setPhase("epilogue-out");
    exitTimerRef.current = window.setTimeout(() => {
      exitTimerRef.current = null;
      setPhase("poster");
    }, EPILOGUE_EXIT_MS);
  }, [phase]);

  const advanceEpilogue = useCallback(() => {
    if (effectivePhase !== "epilogue") return;
    if (!epiloguePageDone) {
      epilogueTypedRef.current = epilogueTotalChars;
      setEpilogueTyped(epilogueTotalChars);
      return;
    }
    playProloguePageTurn();
    if (!isFinalEpiloguePage) {
      setEpilogueIdx((idx) => Math.min(endingPages.length - 1, idx + 1));
      epilogueTypedRef.current = 0;
      setEpilogueTyped(0);
    } else {
      beginPosterReveal();
    }
  }, [
    effectivePhase,
    epiloguePageDone,
    epilogueTotalChars,
    isFinalEpiloguePage,
    endingPages.length,
    beginPosterReveal,
  ]);

  const stepBackEpilogue = useCallback(() => {
    if (effectivePhase !== "epilogue" || safeEpilogueIdx <= 0) return;
    playProloguePageTurn();
    const prevIdx = safeEpilogueIdx - 1;
    const prevParas = formatReadingParagraphs(endingPages[prevIdx] ?? "");
    const prevLen = prevParas.reduce((sum, p) => sum + p.length, 0);
    setEpilogueIdx(prevIdx);
    epilogueTypedRef.current = prevLen;
    setEpilogueTyped(prevLen);
  }, [effectivePhase, safeEpilogueIdx, endingPages]);

  const replayEpilogue = useCallback(() => {
    if (exitTimerRef.current !== null) {
      window.clearTimeout(exitTimerRef.current);
      exitTimerRef.current = null;
    }
    setReviewNodeId(null);
    setEpilogueIdx(0);
    epilogueTypedRef.current = 0;
    setEpilogueTyped(0);
    setPhase("epilogue");
  }, [setReviewNodeId]);

  // 自动播放关闭时，保留末页供玩家读完后主动继续。
  useEffect(() => {
    if (effectivePhase !== "epilogue" || !autoTurn || !epiloguePageDone || !endingPages.length) return;
    if (isFinalEpiloguePage) {
      const timer = window.setTimeout(() => {
        beginPosterReveal();
      }, EPILOGUE_FINAL_HOLD_MS);
      return () => window.clearTimeout(timer);
    }
    const timer = window.setTimeout(() => {
      playProloguePageTurn();
      setEpilogueIdx((idx) => Math.min(endingPages.length - 1, idx + 1));
      epilogueTypedRef.current = 0;
      setEpilogueTyped(0);
    }, EPILOGUE_AUTO_PAGE_MS);
    return () => window.clearTimeout(timer);
  }, [effectivePhase, epiloguePageDone, isFinalEpiloguePage, autoTurn, endingPages.length, beginPosterReveal]);

  // 键盘控制只在黑幕正文播放期间生效。
  useEffect(() => {
    if (shareOpen || reviewItem || effectivePhase !== "epilogue") return;
    const onKeyDown = (e: KeyboardEvent) => {
      if (e.repeat || e.isComposing || e.metaKey || e.ctrlKey || e.altKey) return;
      const target = e.target;
      if (
        target instanceof HTMLElement &&
        target.closest("input, textarea, select, button, a, [contenteditable='true']")
      ) {
        return;
      }
      if (e.key === "Enter" || e.key === " " || e.code === "Space") {
        e.preventDefault();
        advanceEpilogue();
      } else if (e.key === "ArrowLeft") {
        e.preventDefault();
        stepBackEpilogue();
      } else if (e.key === "Escape") {
        e.preventDefault();
        beginPosterReveal();
      }
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [shareOpen, reviewItem, effectivePhase, advanceEpilogue, stepBackEpilogue, beginPosterReveal]);

  const posterInput = useMemo<SharePosterRenderInput>(() => ({
    runId: activeCard.run_id,
    title: activeCard.title,
    genre: activeCard.genre,
    genreLabel: activeCard.genre_label,
    tone: activeCard.tone,
    coverUrl: activeCard.cover_url,
    completedAt: activeCard.completed_at,
    stageCount: activeCard.stage_count,
    choiceTrail: activeCard.choice_trail,
    quote: activeCard.verdict,
    authorName: traveler,
    shareUrl,
    themeId: posterTheme,
  }), [activeCard, traveler, shareUrl, posterTheme]);
  const {
    presentable: posterPresentable,
    painted: posterPainted,
    ready: posterReady,
  } = useSharePosterCanvas(posterCanvas, posterInput);
  const canSavePoster = posterReady && posterPainted;

  const finishPosterReveal = useCallback(() => {
    if (effectivePhase === "poster" && posterPresentable) setPhase("revealed");
  }, [effectivePhase, posterPresentable]);

  useEffect(() => {
    if (effectivePhase !== "poster" || !posterPresentable) return;
    const reducedMotion = window.matchMedia?.("(prefers-reduced-motion: reduce)").matches;
    // 计时仅在海报可展示后开始，兜住浏览器未派发动画完成事件的情况。
    const timer = window.setTimeout(finishPosterReveal, reducedMotion ? 300 : POSTER_FADE_TIMEOUT_MS);
    return () => window.clearTimeout(timer);
  }, [effectivePhase, posterPresentable, finishPosterReveal]);

  const handleQuickDownload = async () => {
    if (!posterCanvas || !canSavePoster) return;
    try {
      const blob = await canvasToPngBlob(posterCanvas);
      const url = URL.createObjectURL(blob);
      const a = document.createElement("a");
      const safeTitle = (activeCard.title || "人生岔路口").replace(/[\\/:*?"<>|]/g, "_").slice(0, 24);
      a.href = url;
      a.download = `人生岔路口-${safeTitle}.png`;
      document.body.appendChild(a);
      a.click();
      document.body.removeChild(a);
      window.setTimeout(() => URL.revokeObjectURL(url), 1000);
      setSaveToast("高清终局海报已保存");
      if (saveToastTimerRef.current !== null) window.clearTimeout(saveToastTimerRef.current);
      saveToastTimerRef.current = window.setTimeout(() => setSaveToast(""), 2800);
    } catch {
      setShareOpen(true);
    }
  };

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
      clearEndingRevealed(runId);
      nav(`/v2/story/${runId}`);
    } finally {
      setBusy(false);
    }
  };

  if (loading || error || !run || !endingPages.length) {
    return (
      <main className="v2-page is-xuan-theme is-loading-stage">
        <StoryRecovery
          busy={loading}
          error={error || (!loading ? "结局尚未完整保存，已保留原存档。" : null)}
          busyTitle="正在读取结局"
          errorTitle="暂时无法读取结局"
          errorMessage="结局暂时无法读取，原存档已保留。"
          busyActionLabel="正在读取…"
          retryLabel="重新读取结局"
          onRetry={() => void load()}
          onBack={() => nav("/v2#story-archives")}
        />
      </main>
    );
  }

  const showEpilogueCurtain = !reviewItem && (effectivePhase === "epilogue" || effectivePhase === "epilogue-out");
  const showFinaleStage = !reviewItem && (effectivePhase === "poster" || effectivePhase === "revealed");
  const controlsVisible = Boolean(reviewItem) || effectivePhase === "revealed";
  const streamedParagraphs = sliceParagraphsByChars(epilogueParagraphs, epilogueTyped);
  const displayTitle = (activeCard.title || "未命名故事").replace(/^[《「]|[》」]$/g, "");

  return (
    <main
      className={`v2-page is-xuan-theme v2-page-with-rail v2-ending-page ${reviewItem ? "is-reviewing" : ""}`}
      data-ending-phase={effectivePhase}
    >
      <div className="v2-ending-backdrop" aria-hidden="true" />
      <XuanAmbientMotes className="v2-ending-motes" />

      {/* 阶段 1：黑屏流式「后来」（同源暗幕序章视觉） */}
      {showEpilogueCurtain && (
        <section
          className={`v2-epilogue-curtain ${effectivePhase === "epilogue-out" ? "is-exiting" : ""}`}
          aria-label="后来"
          onClick={advanceEpilogue}
        >
          <div className="v2-epilogue-controls">
            <button
              type="button"
              className={`v2-epilogue-ctrl-btn ${autoTurn ? "is-active" : ""}`}
              aria-pressed={autoTurn}
              onClick={(e) => {
                e.stopPropagation();
                setAutoTurn((v) => !v);
              }}
            >
              自动播放：{autoTurn ? "开" : "关"}
            </button>
            <button
              type="button"
              className="v2-epilogue-ctrl-btn"
              aria-label={typingMuted ? "开启打字音效" : "关闭打字音效"}
              onClick={(e) => {
                e.stopPropagation();
                setTypingMutedState((m) => !m);
              }}
            >
              ♪ 音效：{typingMuted ? "关" : "开"}
            </button>
            <button
              type="button"
              className="v2-epilogue-ctrl-btn"
              onClick={(e) => {
                e.stopPropagation();
                beginPosterReveal();
              }}
            >
              跳过直达终局 →
            </button>
          </div>

          <div className="v2-epilogue-column">
            <span className="v2-epilogue-marker">后 来</span>

            <div className="v2-epilogue-body" aria-live="polite">
              {streamedParagraphs.map((item, idx) => (
                <p key={`${safeEpilogueIdx}-${idx}`}>
                  {item.text}
                  {item.active && <span className="v2-epilogue-caret" aria-hidden="true" />}
                </p>
              ))}
            </div>

            <div className="v2-epilogue-footer">
              <div className="v2-epilogue-footer-left">
                <span>
                  {endingPages.length > 1
                    ? `第 ${safeEpilogueIdx + 1} / ${endingPages.length} 页`
                    : epiloguePageDone
                      ? "全篇完"
                      : "终 章"}
                </span>
                {safeEpilogueIdx > 0 && (
                  <button
                    type="button"
                    className="v2-epilogue-prev-btn"
                    onClick={(e) => {
                      e.stopPropagation();
                      stepBackEpilogue();
                    }}
                  >
                    ← 上一页
                  </button>
                )}
              </div>

              {epiloguePageDone ? (
                <button
                  type="button"
                  className="v2-epilogue-cue"
                  onClick={(e) => {
                    e.stopPropagation();
                    advanceEpilogue();
                  }}
                >
                  {isFinalEpiloguePage ? "✦ 点击展开终局海报" : "▼ 点击继续"}
                </button>
              ) : (
                <span className="v2-epilogue-cue is-streaming">轻触显示本页全文</span>
              )}
            </div>

            {autoTurn && epiloguePageDone && isFinalEpiloguePage && effectivePhase === "epilogue" && (
              <div
                className="v2-epilogue-countdown"
                aria-hidden="true"
                style={{ "--epilogue-auto-ms": `${EPILOGUE_FINAL_HOLD_MS}ms` } as CSSProperties}
              >
                <div className="v2-epilogue-countdown-fill" />
              </div>
            )}
          </div>
        </section>
      )}

      {/* 顶部极简导航（海报渐显完成后浮现） */}
      <div
        className="v2-topbar v2-reader-topbar v2-ending-topbar"
        aria-hidden={!controlsVisible}
        style={!controlsVisible ? { visibility: "hidden" } : undefined}
      >
        <div className="v2-reader-heading">
          <button
            type="button"
            className="v2-link"
            tabIndex={controlsVisible ? 0 : -1}
            onClick={() => nav("/v2")}
          >
            ← 首页
          </button>
          <span className="v2-meta v2-reader-progress" aria-live="polite">
            {reviewItem
              ? `回看第 ${reviewItem.depth + 1} 幕${pages.length > 1 ? ` · 第 ${safePageIndex + 1} / ${pages.length} 页` : ""}`
              : `终局 · 《${displayTitle}》 · 共 ${activeCard.stage_count} 幕`}
          </span>
        </div>
        <div className="v2-reader-links">
          {!reviewItem && (
            <button
              type="button"
              className="v2-link"
              tabIndex={controlsVisible ? 0 : -1}
              onClick={replayEpilogue}
            >
              重看「后来」
            </button>
          )}
          {history.length > 1 && (
            <button
              type="button"
              className="v2-link v2-rewind-link"
              disabled={busy}
              tabIndex={controlsVisible ? 0 : -1}
              onClick={() => void handleRewind()}
            >
              ↩ 退回上一分支
            </button>
          )}
          <button
            type="button"
            className="v2-link"
            tabIndex={controlsVisible ? 0 : -1}
            onClick={() => nav(`/v2/tree/${runId}`)}
          >
            分支地图
          </button>
          <button
            type="button"
            className="v2-link"
            tabIndex={controlsVisible ? 0 : -1}
            onClick={() => nav("/v2/community", { state: { fromEndingRunId: runId } })}
          >
            社区广场
          </button>
        </div>
      </div>

      {/* 主体壳层 + 右侧圆点历程轨 */}
      <div className="v2-story-shell">
        <div className="v2-story-main">
          {reviewItem ? (
            <div className="v2-ending-review-wrap">
              <div className="v2-review-banner" role="status">
                <div className="v2-review-text">
                  <b>📖 正在回看第 {reviewItem.depth + 1} 幕（只读模式）</b>
                  <span>{reviewItem.time_marker}</span>
                </div>
                <div className="v2-review-actions">
                  <button
                    type="button"
                    className="v2-pager-btn"
                    onClick={() => setReviewNodeId(null)}
                  >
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

              <section className="v2-card v2-story is-review-mode">
                <h2 className="v2-h2">
                  第 {reviewItem.depth + 1} 幕 · {reviewItem.chosen_from_label || "开局定基文"}
                </h2>
                <div className="v2-narrative">
                  {formatReadingParagraphs(currentText).map((p, i) => (
                    <p key={i}>{p}</p>
                  ))}
                </div>
                <VoicePlayer
                  key={`${pageKey}:${safePageIndex}`}
                  segments={displaySpeechSegments}
                  pageIndex={safePageIndex}
                  pageCount={pages.length}
                  pages={pages}
                  fallbackText={rawPageText}
                  playbackKey={`${pageKey}:${safePageIndex}`}
                  ledger={voiceLedger}
                  provider={voiceProvider}
                  autoPlayOnMount={autoPlayKey === `${pageKey}:${safePageIndex}`}
                  onPageComplete={pages.length > 1 ? handleAutoAdvance : undefined}
                />
                {pages.length > 1 && (
                  <div className="v2-pager" aria-label="回看分页导航">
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
                      <span className="v2-page-status">本幕末页</span>
                    )}
                  </div>
                )}
              </section>
            </div>
          ) : (
            showFinaleStage && (
              <div className="v2-ending-stage">
                {/* 阶段 2：终局海报先于一切在暗幕中央渐显；阶段 3 平滑落位左侧 */}
                <section className="v2-ending-poster-col" aria-label="终局海报">
                  <div
                    className={`v2-ending-poster-frame ${posterPresentable ? "is-ready" : ""}`}
                    role={controlsVisible ? "button" : undefined}
                    tabIndex={controlsVisible ? 0 : undefined}
                    aria-label={controlsVisible ? `《${displayTitle}》终局海报，点击编辑或分享` : undefined}
                    onClick={controlsVisible ? () => setShareOpen(true) : undefined}
                    onKeyDown={(e) => {
                      if (controlsVisible && (e.key === "Enter" || e.key === " ")) {
                        e.preventDefault();
                        setShareOpen(true);
                      }
                    }}
                    onAnimationEnd={(e) => {
                      if (e.target === e.currentTarget && e.animationName === "v2-ending-poster-emerge") {
                        finishPosterReveal();
                      }
                    }}
                  >
                    <div
                      className="v2-ending-poster-fallback"
                      aria-hidden="true"
                      style={
                        activeCard.cover_url
                          ? { backgroundImage: `url(${activeCard.cover_url})` }
                          : undefined
                      }
                    >
                      <div className="v2-ending-poster-fallback-inner">
                        <span className="v2-ending-poster-fallback-genre">
                          {activeCard.genre_label}
                        </span>
                        <h3 className="v2-ending-poster-fallback-title">《{displayTitle}》</h3>
                        <p className="v2-ending-poster-fallback-verdict">“{activeCard.verdict}”</p>
                      </div>
                    </div>

                    <canvas
                      ref={setPosterCanvas}
                      width={POSTER_WIDTH}
                      height={POSTER_HEIGHT}
                      className={`v2-ending-poster-canvas ${posterPainted ? "is-painted" : ""}`}
                      aria-label={`《${displayTitle}》终局海报`}
                    />

                    <span className="v2-ending-poster-hover-badge" aria-hidden="true">
                      点击自定义判词与导出高清海报
                    </span>
                  </div>

                  {effectivePhase === "poster" && (
                    <span className="v2-ending-poster-caption" role="status">
                      {posterPresentable ? "终局海报" : "正在准备终局海报…"}
                    </span>
                  )}

                  <div
                    className="v2-ending-poster-toolbar"
                    aria-hidden={!controlsVisible}
                    style={!controlsVisible ? { visibility: "hidden" } : undefined}
                  >
                    <div className="v2-ending-theme-strip" role="group" aria-label="终局海报版式">
                      {POSTER_THEMES.map((item) => (
                        <button
                          key={item.id}
                          type="button"
                          className={`v2-ending-theme-pill ${posterTheme === item.id ? "is-active" : ""}`}
                          aria-pressed={posterTheme === item.id}
                          tabIndex={controlsVisible ? 0 : -1}
                          onClick={() => setManualTheme(item.id)}
                        >
                          {item.label}
                        </button>
                      ))}
                    </div>

                    <div className="v2-ending-quick-save-row">
                      <button
                        type="button"
                        className="v2-ending-ghost-link"
                        disabled={!canSavePoster}
                        tabIndex={controlsVisible ? 0 : -1}
                        onClick={() => void handleQuickDownload()}
                      >
                        ↓ 保存高清海报
                      </button>
                      {saveToast && (
                        <span className="v2-ending-save-toast" role="status">
                          {saveToast}
                        </span>
                      )}
                    </div>
                  </div>
                </section>

                {/* 阶段 3：海报显示完后，判词、操作键群、卷宗依次渐显 */}
                <div
                  className="v2-ending-panel-col"
                  aria-hidden={!controlsVisible}
                  style={!controlsVisible ? { visibility: "hidden" } : undefined}
                >
                  <header className="v2-ending-hero v2-ending-reveal-block v2-ending-reveal-block--1">
                    <div className="v2-ending-eyebrow">
                      <span className="v2-ending-eyebrow-pill">{activeCard.genre_label}</span>
                      <span>
                        共 {activeCard.stage_count} 幕终
                        {activeCard.tone ? ` · ${activeCard.tone}` : ""}
                      </span>
                    </div>
                    <h1 className="v2-ending-title">《{displayTitle}》</h1>
                    <blockquote className="v2-ending-verdict">“{activeCard.verdict}”</blockquote>
                    {activeCard.choice_trail.length > 0 && (
                      <div className="v2-ending-trail" aria-label="本局抉择足迹">
                        {activeCard.choice_trail.map((step, idx) => (
                          <span key={`${step}-${idx}`} className="v2-ending-trail-item">
                            <span className="v2-ending-trail-chip">{step}</span>
                            <span className="v2-ending-trail-sep" aria-hidden="true">
                              →
                            </span>
                          </span>
                        ))}
                        <span className="v2-ending-trail-chip is-end">终章</span>
                      </div>
                    )}
                  </header>

                  <div className="v2-ending-actions v2-ending-reveal-block v2-ending-reveal-block--2">
                    <div className="v2-ending-actions-primary">
                      <button
                        type="button"
                        className="v2-ending-btn-hero"
                        tabIndex={controlsVisible ? 0 : -1}
                        onClick={() => setShareOpen(true)}
                      >
                        <span aria-hidden="true">✦</span>
                        <span>编辑并分享</span>
                      </button>
                      <button
                        type="button"
                        className="v2-ending-btn-replay"
                        tabIndex={controlsVisible ? 0 : -1}
                        onClick={() => nav(`/v2/replay/${encodeURIComponent(runId)}`)}
                      >
                        重走一遍来时路
                      </button>
                    </div>

                    <div className="v2-ending-actions-grid">
                      {history.length > 1 && (
                        <button
                          type="button"
                          className="v2-ending-btn-sub is-rewind"
                          disabled={busy}
                          tabIndex={controlsVisible ? 0 : -1}
                          onClick={() => void handleRewind()}
                        >
                          ↩ 回退到上一分支重选结局
                        </button>
                      )}
                      <button
                        type="button"
                        className="v2-ending-btn-sub"
                        tabIndex={controlsVisible ? 0 : -1}
                        onClick={() => nav("/v2/community", { state: { fromEndingRunId: runId } })}
                      >
                        逛逛社区广场
                      </button>
                      <button
                        type="button"
                        className="v2-ending-btn-sub"
                        tabIndex={controlsVisible ? 0 : -1}
                        onClick={() => nav("/v2/guide")}
                      >
                        再走一条路（新周目）
                      </button>
                      <button
                        type="button"
                        className="v2-ending-btn-sub"
                        tabIndex={controlsVisible ? 0 : -1}
                        onClick={() => nav("/v2")}
                      >
                        返回首页
                      </button>
                    </div>
                  </div>

                  <section
                    className="v2-ending-dossier v2-ending-reveal-block v2-ending-reveal-block--3"
                    aria-label="终局全文与素材出处"
                  >
                    <div className="v2-ending-dossier-tabs" role="tablist" aria-label="终局档案切换">
                      <div className="v2-ending-tab-group">
                        <button
                          type="button"
                          role="tab"
                          aria-selected={dossierTab === "epilogue"}
                          className={`v2-ending-tab-btn ${dossierTab === "epilogue" ? "is-active" : ""}`}
                          tabIndex={controlsVisible ? 0 : -1}
                          onClick={() => setDossierTab("epilogue")}
                        >
                          后来全文{endingPages.length > 1 ? `（${endingPages.length} 页）` : ""}
                        </button>
                        <button
                          type="button"
                          role="tab"
                          aria-selected={dossierTab === "sources"}
                          className={`v2-ending-tab-btn ${dossierTab === "sources" ? "is-active" : ""}`}
                          tabIndex={controlsVisible ? 0 : -1}
                          onClick={() => setDossierTab("sources")}
                        >
                          素材出处与续写（{run.sources.length}）
                        </button>
                      </div>
                      <button
                        type="button"
                        className="v2-ending-replay-epilogue-btn"
                        tabIndex={controlsVisible ? 0 : -1}
                        onClick={replayEpilogue}
                      >
                        ▶ 重播「后来」
                      </button>
                    </div>

                    <div className="v2-ending-dossier-body">
                      {dossierTab === "epilogue" ? (
                        <>
                          <div className="v2-narrative">
                            {formatReadingParagraphs(currentText).map((p, i) => (
                              <p key={i}>{p}</p>
                            ))}
                          </div>
                          <VoicePlayer
                            key={`${pageKey}:${safePageIndex}`}
                            segments={displaySpeechSegments}
                            pageIndex={safePageIndex}
                            pageCount={pages.length}
                            pages={pages}
                            fallbackText={rawPageText}
                            playbackKey={`${pageKey}:${safePageIndex}`}
                            ledger={voiceLedger}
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
                                tabIndex={controlsVisible ? 0 : -1}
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
                                    tabIndex={controlsVisible ? 0 : -1}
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
                                  tabIndex={controlsVisible ? 0 : -1}
                                  onClick={() => {
                                    setAutoPlayKey(null);
                                    setPageIndex((i) => Math.min(pages.length - 1, i + 1));
                                  }}
                                >
                                  下一页 →
                                </button>
                              ) : (
                                <span className="v2-page-status">全篇完</span>
                              )}
                            </div>
                          )}
                        </>
                      ) : run.sources.length > 0 ? (
                        (() => {
                          const zhihuVerifiedCount = run.sources.filter(
                            (s) =>
                              s.origin_kind === "zhihu_post" &&
                              Boolean(s.url) &&
                              s.material_type !== "background_info",
                          ).length;
                          const bgCount = run.sources.filter((s) => s.material_type === "background_info").length;
                          const aiCount = run.sources.filter(
                            (s) => s.material_type === "ai_extrapolation" || s.origin_kind === "ai_prediction",
                          ).length;
                          return (
                            <>
                              <p className="v2-ending-source-summary">
                                本局共关联 {zhihuVerifiedCount} 篇可核验知乎真实亲历
                                {bgCount > 0 ? ` · ${bgCount} 项背景参考资料` : ""}
                                {aiCount > 0 ? ` · ${aiCount} 幕 AI 推演续写` : ""}
                              </p>
                              <ul className="v2-ending-source-list">
                                {run.sources.map((source, i) => {
                                  const isOriginal = source.origin_kind === "zhihu_post" && Boolean(source.url);
                                  const mtype = source.material_type;
                                  const isAi = mtype === "ai_extrapolation" || source.origin_kind === "ai_prediction";
                                  const isBg = mtype === "background_info";
                                  const badgeText = isAi
                                    ? "AI 推演续写"
                                    : isBg
                                      ? "背景参考资料"
                                      : isOriginal || mtype === "zhihu_experience"
                                        ? "知乎真实亲历"
                                        : "来源待核实";
                                  const badgeVariant = isAi
                                    ? "is-ai"
                                    : isBg
                                      ? "is-bg"
                                      : isOriginal
                                        ? "is-zhihu"
                                        : "";
                                  const actLabel =
                                    typeof source.act_index === "number"
                                      ? `第 ${source.act_index} 幕${source.chosen_from_label ? ` · 选「${source.chosen_from_label}」` : ""}`
                                      : source.role || "";
                                  return (
                                    <li key={source.source_id || i} className="v2-ending-source-item">
                                      <div className="v2-ending-source-top">
                                        <span className={`v2-badge ${badgeVariant}`}>{badgeText}</span>
                                        {actLabel && <span className="v2-ending-source-act">{actLabel}</span>}
                                      </div>
                                      <div className="v2-ending-source-title">
                                        {isOriginal ? (
                                          <a href={source.url} target="_blank" rel="noopener noreferrer">
                                            {source.title || "查看知乎原帖"}
                                          </a>
                                        ) : (
                                          <span>{source.title || source.source_id}</span>
                                        )}
                                        {source.author_name ? ` · ${source.author_name}` : ""}
                                      </div>
                                      {source.borrowed_detail && (
                                        <div className="v2-ending-source-detail">
                                          借鉴细节：{source.borrowed_detail}
                                        </div>
                                      )}
                                    </li>
                                  );
                                })}
                              </ul>
                            </>
                          );
                        })()
                      ) : (
                        <p className="v2-ending-source-empty">本局故事为原创或 AI 推演收束，暂无外部素材记录。</p>
                      )}
                    </div>
                  </section>
                </div>
              </div>
            )
          )}
        </div>

        {controlsVisible && (
          <BranchHistoryRail
            history={history}
            currentNodeId={endingNode?.node_id}
            reviewNodeId={reviewNodeId}
            busy={busy}
            onSelectReview={handleSelectReview}
            onRewind={handleRewind}
          />
        )}
      </div>

      <SharePosterModal
        open={shareOpen}
        runId={runId}
        initialRun={run}
        initialCard={remoteShareCard}
        initialThemeId={posterTheme}
        history={history}
        onClose={() => setShareOpen(false)}
      />
    </main>
  );
}
