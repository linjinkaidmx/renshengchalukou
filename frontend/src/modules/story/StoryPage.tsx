// 故事主流程：每回合 5~6 页沉浸阅读 -> 读完最后一页后做选择 -> 引擎实时搜帖、拼接、子树补层 -> 结局。

import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { useNavigate, useParams } from "react-router-dom";
import { paginateNarrative, formatReadingParagraphs } from "../../shared/paginateNarrative";
import { GalStage, type GalStageControls } from "./GalStage";
import { resolveDialogThemeForRun } from "./dialogThemes";
import { hideBrokenImg } from "../../shared/imgFallback";
import { StoryControls } from "./StoryControls";
import { useReviewNode } from "./useReviewNode";
import { StorySettings } from "./StorySettings";
import { syncGalFontScale } from "./galFontScale";
import { StoryRecovery } from "./StoryRecovery";
import { OpeningGate } from "./OpeningGate";
import { getSafeOpeningStatusMessage } from "./openingStatus";
import { ClassicalPlaqueBadge, GoldenBrushSwoosh } from "../landing/GateDecorations";
import { XuanAmbientMotes } from "../landing/XuanAmbientMotes";
import { WaitingMiniGameOverlay } from "../minigame/WaitingMiniGameOverlay";
import { useV2Genres } from "../../shared/genres";
import { v2Api } from "../../shared/api";
import { bgmPlayer, updateBgmFromNode } from "../music/bgmPlayer";
import {
  isTypingMuted,
  playProloguePageTurn,
  playTypingTick,
  primeTypingAudio,
  setTypingMuted,
} from "../music/typingSound";
import { VoicePlayer } from "../voice/VoicePlayer";
import { createVoiceProvider } from "../voice/voiceProviderFactory";
import {
  buildDialogueSpeakTask,
  voiceLedgerForPath,
  extractSpokenDialogueText,
  isDialogueSegment,
} from "../voice/spokenText";
import type { StoryNode } from "../../shared/types";
import { useV2Store } from "./store";

/** 8 个题材包 ID：题材默认背景图按此命名（public/bg-fallback/<id>.webp）。 */
const GENRE_BG_IDS = new Set([
  "realistic", "romance", "healing", "angst", "uplift", "suspense", "horror", "fantasy",
]);

const DARK_PROLOGUE_GENRE_RE = /恐怖|惊悚|悬疑|推理|灵异/;
const MINIGAME_START_TIMEOUT_MS = 15_000;

function isDarkPrologueGenre(genreId: string, storyType?: string | null): boolean {
  const key = genreId.trim().toLowerCase();
  if (key === "horror" || key === "suspense") return true;
  if (DARK_PROLOGUE_GENRE_RE.test(genreId)) return true;
  return Boolean(storyType && DARK_PROLOGUE_GENRE_RE.test(storyType));
}

function isValidBgUrl(url?: string | null): url is string {
  return Boolean(url && !url.startsWith("placeholder://"));
}

/** 按场景槽位对齐背景 URL：中间某个场景失败或仍在 pending 时，用最近有效图占位而不删槽位，避免后续场景下标错位。 */
export function resolveSceneBgUrls(visual: StoryNode["visual"] | null | undefined, genre: string): string[] {
  const rawSlots = [visual?.background, ...(visual?.extra_backgrounds ?? [])];
  const validUrls = rawSlots.map((bg) => (isValidBgUrl(bg?.url) ? bg!.url : null));
  const firstValid = validUrls.find((u): u is string => Boolean(u));
  if (firstValid) {
    let lastValid = firstValid;
    return validUrls.map((u) => {
      if (u) {
        lastValid = u;
        return u;
      }
      return lastValid;
    });
  }
  const bgGenre = GENRE_BG_IDS.has(genre) ? genre : "realistic";
  return [`/bg-fallback/${bgGenre}.webp`];
}

function ParagraphText({ text }: { text: string }) {
  return <div className="v2-narrative">{formatReadingParagraphs(text).map((p, i) => <p key={i}>{p}</p>)}</div>;
}

/** 背景 + 立绘层：图还没生成好就显示占位框，正文照常可读；缺图或回看时展示题材默认氛围图。 */
function VisualStage({
  visual,
  beats = [],
  fallbackBgUrl = null,
}: {
  visual: StoryNode["visual"];
  beats?: Array<{ page_index: number; mode: string; speaker_id?: string | null }>;
  fallbackBgUrl?: string | null;
}) {
  if (visual?.status === "pending") {
    return (
      <div className="v2-visual-stage" aria-hidden="true" style={{ position: "relative", margin: "0 0 12px" }}>
        <div className="v2-visual-placeholder">
          <span>🖼 配图生成中，稍等片刻…</span>
        </div>
      </div>
    );
  }

  const rawBg = visual?.background?.url && !visual.background.url.startsWith("placeholder://")
    ? visual.background.url : null;
  const bg = rawBg || fallbackBgUrl || null;
  const speakerId = beats.find((b) => b.mode === "dialogue")?.speaker_id ?? null;
  const portraits = (visual?.portraits ?? []).filter(
    (p) => p.url && !p.url.startsWith("placeholder://"),
  );
  // 说话的人优先显示开口脸，其余人显示平静脸；同屏最多 2 个。
  const speaking = speakerId ? portraits.filter((p) => p.character_id === speakerId && p.state === "speaking") : [];
  const idles = portraits.filter((p) => p.state === "idle" && p.character_id !== speakerId);
  const visible = [...speaking, ...idles].slice(0, 2);
  if (!bg && visible.length === 0) return null;

  return (
    <div className="v2-visual-stage" aria-hidden="true" style={{ position: "relative", margin: "0 0 12px" }}>
      {bg && (
        <div style={{
          borderRadius: 12, overflow: "hidden", backgroundImage: `url(${bg})`,
          backgroundSize: "cover", backgroundPosition: "center", width: "100%", paddingTop: "56.25%",
        }} />
      )}
      {visible.length > 0 && (
        <div style={{ display: "flex", justifyContent: "space-around", alignItems: "flex-end", marginTop: -8 }}>
          {visible.map((p, i) => (
            <img key={`${p.character_id}-${p.state}-${i}`} src={p.url} alt=""
              style={{ maxHeight: 220, maxWidth: "42%", objectFit: "contain" }}
              onError={hideBrokenImg} />
          ))}
        </div>
      )}
    </div>
  );
}

interface StoredMiniGameResume {
  nodeId: string;
  choiceId: string;
  clientRequestId: string;
  sessionId?: string;
  gameType?: string;
  backgroundUrl?: string | null;
  genre?: string | null;
  storyContext?: string | null;
}

function readPageProgress(key?: string): number {
  if (!key) return 0;
  try {
    const raw = window.sessionStorage.getItem(key);
    const parsed = raw ? Number(raw) : 0;
    return Number.isInteger(parsed) && parsed >= 0 ? parsed : 0;
  } catch {
    return 0;
  }
}

function writePageProgress(key: string | undefined, index: number): void {
  if (!key) return;
  try {
    window.sessionStorage.setItem(key, String(index));
  } catch {
    // ignore storage access errors
  }
}

export function V2StoryPage() {
  const { runId = "" } = useParams();
  const nav = useNavigate();
  const {
    run,
    node,
    ledger,
    history,
    busy,
    error,
    progress,
    preview,
    openingGateRunId,
    openingPrologue,
    clearOpeningGate,
    choose,
    chooseCustom,
    rewind,
    resume,
    openingSelectionRequired,
  } = useV2Store();
  const [introState, setIntroState] = useState<{ runId: string; phase: "idle" | "exiting" | "entered" }>({
    runId: "",
    phase: "idle",
  });
  const introPhase = introState.runId === runId ? introState.phase : "idle";
  // 开场资源是否已就绪（按 runId 存，换局自动失效）：第一张背景图 + 立绘加载完即自动进游戏。
  const [openingAssetsReadyForRun, setOpeningAssetsReadyForRun] = useState<string | null>(null);
  const openingAssetsReady = openingAssetsReadyForRun === runId;
  // 开局序章属于剧情内容：只有第一幕正文与首屏视觉都准备完成后才展示。
  // 一页流完出现「▼ 点击继续」，点击进下一页；流式中点击无效——不可加速不可跳过。
  const [prologuePageIdx, setProloguePageIdx] = useState(0);
  const [prologueTyped, setPrologueTyped] = useState(0);
  const [prologueFinished, setPrologueFinished] = useState(false);
  // 打字音效开关（记 localStorage，右上角可随时关）；音效合成见 music/typingSound.ts
  const [prologueMuted, setPrologueMuted] = useState(() => isTypingMuted());
  useEffect(() => {
    setTypingMuted(prologueMuted);
  }, [prologueMuted]);
  const fadeTimerRef = useRef<number | null>(null);
  useEffect(() => {
    return () => {
      if (fadeTimerRef.current !== null) {
        window.clearTimeout(fadeTimerRef.current);
        fadeTimerRef.current = null;
      }
    };
  }, [runId]);
  const { labelOf } = useV2Genres();
  const dialogTheme = useMemo(() => resolveDialogThemeForRun(runId), [runId]);
  // 图片是后台异步生成的：节点落定时 visual=pending/partial，这里阶梯轮询到 ready 就补显示，
  // 期间正文照常可读；拿不到也无所谓，纯文字始终可用。
  const [liveVisual, setLiveVisual] = useState<StoryNode["visual"]>(null);
  const preloadedBgRef = useRef<Set<string>>(new Set());
  useEffect(() => {
    const initialVisual = node?.visual ?? null;
    setLiveVisual(initialVisual);
    const preloadUrls = (vis: StoryNode["visual"] | null | undefined) => {
      if (typeof window === "undefined" || typeof window.Image !== "function") return;
      for (const bg of [vis?.background, ...(vis?.extra_backgrounds ?? [])]) {
        const url = bg?.url;
        if (isValidBgUrl(url) && !preloadedBgRef.current.has(url)) {
          preloadedBgRef.current.add(url);
          const img = new window.Image();
          img.src = url;
        }
      }
    };
    preloadUrls(initialVisual);
    // pending（还没出）和 partial（首图+立绘已好、其余场景还在生成）都要继续轮询补全；
    // 只有 ready / failed 才是终态。
    const needPoll = initialVisual?.status === "pending" || initialVisual?.status === "partial";
    if (!node || !needPoll || !runId) return;
    let cancelled = false;
    let ticks = 0;
    let timerId: number | null = null;
    const scheduleNext = () => {
      if (cancelled || ticks >= 57) return;
      // 前 30s 每 2s 轮询快速捕获首图+立绘 partial 落库；之后降至每 5s，总窗口约 4 分钟。
      const delay = ticks < 15 ? 2000 : 5000;
      timerId = window.setTimeout(async () => {
        ticks += 1;
        if (cancelled) return;
        try {
          const { node: fresh } = await v2Api.getNode(runId, node.node_id);
          if (cancelled) return;
          setLiveVisual(fresh.visual ?? null);
          preloadUrls(fresh.visual);
          if (fresh.visual && (fresh.visual.status === "ready" || fresh.visual.status === "failed")) {
            return;
          }
        } catch { /* 轮询失败静默退回纯文字 */ }
        scheduleNext();
      }, delay);
    };
    scheduleNext();
    return () => {
      cancelled = true;
      if (timerId !== null) window.clearTimeout(timerId);
    };
  }, [node?.node_id, node?.visual, runId]);
  const [reviewNodeId, setReviewNodeId] = useReviewNode();
  const reviewItem = reviewNodeId
    ? history.find((item) => item.node_id === reviewNodeId && item.node_id !== node?.node_id) ?? null
    : null;
  const activeKey = reviewItem ? `rev:${reviewItem.node_id}` : (node?.node_id ?? runId);
  const galPersistKey = runId && activeKey ? `lks-v2-gal:${runId}:${activeKey}` : undefined;
  const pagePersistKey = runId && activeKey ? `lks-v2-page:${runId}:${activeKey}` : undefined;
  const [pageState, setPageState] = useState<{ key: string; index: number }>({ key: "", index: 0 });
  // 右上角统一控件：Gal 的自动/速度/朗读/收字状态提升到此处，与音乐/齿轮共用一条角标条。
  const [auto, setAuto] = useState(false);
  const [speedIdx, setSpeedIdx] = useState(0);
  const [voiceOn, setVoiceOn] = useState(true);
  // 普通阅读模式没有打字机，角标条朗读键映射到 VoicePlayer 的逐页自动朗读。
  const [normalVoiceOn, setNormalVoiceOn] = useState(false);
  const [collapsed, setCollapsed] = useState(false);
  const [settingsOpen, setSettingsOpen] = useState(false);
  const [minigamesEnabled, setMinigamesEnabled] = useState<boolean>(() => {
    try {
      return window.localStorage.getItem("lks-v2-enable-minigames") !== "false";
    } catch {
      return true;
    }
  });
  const toggleMinigames = (value: boolean) => {
    setMinigamesEnabled(value);
    try {
      window.localStorage.setItem("lks-v2-enable-minigames", value ? "true" : "false");
    } catch {
      // 隐私模式下忽略持久化失败
    }
  };
  const [customInput, setCustomInput] = useState("");
  const [minigameBusy, setMinigameBusy] = useState(false);
  const minigameStartRef = useRef<AbortController | null>(null);
  const [minigameRecovering, setMinigameRecovering] = useState(false);
  const [minigameError, setMinigameError] = useState<string | null>(null);
  // 等待第一幕生成期间的休闲小游戏覆盖层（不卸载等待页、不中断后台 SSE）
  const [waitingGame, setWaitingGame] = useState<{ open: boolean; mode: "picker" | "random" }>({
    open: false,
    mode: "picker",
  });
  const waitingGameOpen = waitingGame.open;
  const openWaitingMiniGame = useCallback((mode: "picker" | "random" = "picker") => {
    setWaitingGame({ open: true, mode });
  }, []);
  const [voiceStopSignal, setVoiceStopSignal] = useState(0);
  const [autoPlayKey, setAutoPlayKey] = useState<string | null>(null);
  const voiceProvider = useMemo(() => createVoiceProvider(), []);
  const recoveryKeyRef = useRef<string | null>(null);
  const minigameStorageKey = `lks-v2-minigame:${runId}`;
  const currentNodeId = node?.node_id;
  // 本幕配乐：bgm 变化（含 track_id 变化/静默）交给全局单例播放器处理
  useEffect(() => {
    updateBgmFromNode(node);
  }, [node]);
  const pageIndex = pageState.key === activeKey ? pageState.index : readPageProgress(pagePersistKey);
  const setPageIndex = (updater: number | ((prev: number) => number)) =>
    setPageState((prev) => {
      const cur = prev.key === activeKey ? prev.index : readPageProgress(pagePersistKey);
      const next = typeof updater === "function" ? updater(cur) : updater;
      return { key: activeKey, index: next };
    });
  useEffect(() => {
    if (pageIndex > 0) {
      writePageProgress(pagePersistKey, pageIndex);
    }
  }, [pagePersistKey, pageIndex]);

  useEffect(() => {
    return () => {
      voiceProvider.dispose?.();
    };
  }, [voiceProvider]);

  useEffect(() => () => {
    minigameStartRef.current?.abort();
    minigameStartRef.current = null;
  }, [runId]);

  useEffect(() => {
    if (runId) void resume(runId).catch(() => {});
  }, [runId, resume]);

  useEffect(() => {
    if (!currentNodeId || !runId || minigameBusy) return;
    const recoveryKey = `${runId}:${currentNodeId}`;
    if (recoveryKeyRef.current === recoveryKey) return;

    const pending = run?.pending_choice;
    const serverSession = pending?.node_id === currentNodeId ? pending.fingerprint[3] : undefined;
    const raw = serverSession ? JSON.stringify({
      nodeId: currentNodeId, choiceId: pending?.fingerprint[1] ?? "",
      clientRequestId: pending?.request_id ?? "", sessionId: serverSession,
    }) : window.localStorage.getItem(minigameStorageKey);
    if (!raw) {
      recoveryKeyRef.current = recoveryKey;
      return;
    }

    let stored: StoredMiniGameResume;
    try {
      stored = JSON.parse(raw) as StoredMiniGameResume;
    } catch {
      window.localStorage.removeItem(minigameStorageKey);
      recoveryKeyRef.current = recoveryKey;
      return;
    }

    if (!stored.sessionId && stored.nodeId !== currentNodeId) {
      window.localStorage.removeItem(minigameStorageKey);
      recoveryKeyRef.current = recoveryKey;
      return;
    }

    recoveryKeyRef.current = recoveryKey;
    let alive = true;
    let finished = false;
    void (async () => {
      setMinigameRecovering(true);
      try {
        const response = stored.sessionId
          ? await v2Api.getMinigameSession(runId, stored.sessionId)
          : await v2Api.startMinigame(runId, stored.nodeId, stored.choiceId, stored.clientRequestId);
        const session = response.session;
        if (!alive) return;
        stored.sessionId = session.session_id;
        stored.gameType = session.game_type;
        window.localStorage.setItem(minigameStorageKey, JSON.stringify(stored));

        if (
          (session.status === "pending" || session.status === "passed" || session.status === "failed") &&
          session.node_id === currentNodeId
        ) {
          setVoiceStopSignal((count) => count + 1);
          nav(
            `/v2/story/${encodeURIComponent(runId)}/minigame/${encodeURIComponent(session.game_type)}/${encodeURIComponent(session.session_id)}`,
            {
              replace: true,
              state: {
                session,
                backgroundUrl: stored.backgroundUrl ?? null,
                genre: stored.genre ?? null,
                storyContext: stored.storyContext ?? null,
              },
            },
          );
        } else {
          window.localStorage.removeItem(minigameStorageKey);
          if (
            session.node_id === currentNodeId &&
            (session.status === "expired" || session.status === "invalidated")
          ) {
            setMinigameError("这次小游戏会话已失效，请从当前剧情重新选择。");
          }
        }
        finished = true;
      } catch (recoveryError) {
        if (!alive) return;
        setMinigameError(recoveryError instanceof Error ? recoveryError.message : "小游戏恢复失败");
        finished = true;
      } finally {
        if (alive) setMinigameRecovering(false);
      }
    })();
    return () => {
      alive = false;
      if (!finished && recoveryKeyRef.current === recoveryKey) {
        recoveryKeyRef.current = null;
        setMinigameRecovering(false);
      }
    };
  }, [currentNodeId, runId, minigameBusy, minigameStorageKey, run?.pending_choice, nav]);

  useEffect(() => {
    if (busy || error || waitingGameOpen) return;
    if (run?.status === "completed") nav("/v2/ending/" + runId, { replace: true });
    else if (openingSelectionRequired) nav("/v2/opening/" + runId, { replace: true });
  }, [run?.status, runId, nav, busy, error, openingSelectionRequired, waitingGameOpen]);

  const displayNarrative = reviewItem ? reviewItem.narrative : node?.narrative;
  const displayPages = reviewItem ? reviewItem.pages : node?.pages;
  const pages = paginateNarrative(displayNarrative, displayPages);
  const safePageIndex = Math.min(pageIndex, Math.max(0, pages.length - 1));
  const currentPageText = pages[safePageIndex] ?? "";
  useEffect(() => {
    window.scrollTo?.({ top: 0, behavior: "instant" });
  }, [activeKey, safePageIndex]);
  const atLastPage = safePageIndex >= Math.max(0, pages.length - 1);
  const genreId = node?.genre || run?.intent?.genre || "realistic";
  const genreLabel = labelOf(genreId);
  const isDarkPrologue = isDarkPrologueGenre(genreId, run?.story_type);
  const displayChoices = reviewItem ? reviewItem.choices : (node?.choices ?? []);
  const displaySpeechSegments = reviewItem ? reviewItem.speech_segments : node?.speech_segments;
  const hasSpeechSegments = Boolean(displaySpeechSegments?.length);
  const [immersive, setImmersive] = useState(true);
  const galMode = hasSpeechSegments && immersive;
  const voicePath = reviewItem
    ? reviewItem.path_id ?? run?.tree?.nodes[reviewItem.node_id]?.path_id
    : node?.path_id;
  const bindings = node?.voice_assignments ?? run?.voice_assignments;
  const voiceLedger = useMemo(() => voiceLedgerForPath(ledger ?? run?.ledger, voicePath, bindings),
    [ledger, run?.ledger, voicePath, bindings]);
  const [galDoneKey, setGalDoneKey] = useState<string | null>(null);
  const galDone = galDoneKey === activeKey;
  const [galPosState, setGalPosState] = useState<{ key: string; index: number; total: number }>({ key: "", index: 0, total: 0 });
  const galPos = galPosState.key === activeKey ? galPosState : { index: 0, total: 0 };
  const [customOpenKey, setCustomOpenKey] = useState<string | null>(null);
  const customOpen = customOpenKey === activeKey;
  const setCustomOpen = (open: boolean) => setCustomOpenKey(open ? activeKey : null);
  const [ambientBgState, setAmbientBgState] = useState<{ key: string; url: string | null }>({ key: "", url: null });
  // 题材默认背景：出图服务全部失败（placeholder）时的兜底静态图，按题材自适应氛围。
  const reviewBgUrls = reviewItem?.visual;
  const galBgUrls = useMemo(() => {
    const visual = reviewItem ? (reviewBgUrls ?? null) : (liveVisual ?? node?.visual ?? null);
    const rawGenre = (reviewItem ? reviewItem.genre : undefined) || genreId;
    return resolveSceneBgUrls(visual, rawGenre);
  }, [reviewItem, reviewBgUrls, liveVisual, node?.visual, genreId]);
  const galPortraits = useMemo(() => {
    const visual = reviewItem ? (reviewBgUrls ?? null) : (liveVisual ?? node?.visual ?? null);
    return (visual?.portraits ?? [])
      .filter((p) => p.url && !p.url.startsWith("placeholder://") && (p.status ?? "ready") !== "failed")
      .map((p) => ({ character_id: p.character_id, url: p.url }));
  }, [reviewItem, reviewBgUrls, liveVisual, node?.visual]);

  // 开场「第一张背景图 + 立绘」加载判定。用户要「真图加载完再进」，所以：
  // - visual 仍是 pending（图还在后台生成）时不放行，避免拿题材兜底图冒充加载完成；
  // - 落定到 ready、主图有效的 partial、或 failed，或压根没启用生图（visual=null）后，才用 new Image()
  //   真正下载首图 + 立绘，全部完成即进游戏。
  // 任一失败/弱网超时都放行，绝不把玩家卡在加载页。
  const openingVisual = liveVisual ?? node?.visual ?? null;
  const openingVisualSettled = !openingVisual ||
    openingVisual.status === "ready" ||
    (openingVisual.status === "partial" && isValidBgUrl(openingVisual.background?.url)) ||
    openingVisual.status === "failed";
  const openingAssetsKey = `${galBgUrls[0] ?? ""}|${galPortraits.map((p) => p.url).join(",")}`;
  const openingAssetsSettledKey = `${openingVisualSettled}|${openingVisual?.status ?? "none"}`;
  useEffect(() => {
    if (openingAssetsReady || !openingVisualSettled || !galBgUrls[0]) return;
    let alive = true;
    const urls = [galBgUrls[0], ...galPortraits.map((p) => p.url)].filter(Boolean);
    let left = urls.length;
    const settle = () => { if (alive && --left <= 0) setOpeningAssetsReadyForRun(runId); };
    const images = urls.map((url) => {
      const img = new Image();
      img.onload = settle;
      img.onerror = settle;  // 下载失败也算完成，用兜底图不卡死
      img.src = url;
      return img;
    });
    // 兜底：8 秒还没回调（弱网/缓存异常）就放行。
    const timer = window.setTimeout(() => { if (alive) setOpeningAssetsReadyForRun(runId); }, 8000);
    return () => {
      alive = false;
      window.clearTimeout(timer);
      images.forEach((img) => { img.onload = null; img.onerror = null; });
    };
  }, [openingAssetsKey, openingAssetsSettledKey, openingAssetsReady, runId]);

  const reservedFailureChoiceIds = new Set(
    (node?.choices ?? [])
      .map((item) => item.minigame?.failure_choice_id)
      .filter((id): id is string => Boolean(id)),
  );
  const hasMinigameGate = !reviewItem && Boolean(node?.choices.some((item) => item.minigame));
  const canRewindPrev = (node?.depth ?? 0) > 0 || history.length > 1;

  const handleAutoAdvance = () => {
    if (safePageIndex >= pages.length - 1) return;
    const nextIdx = safePageIndex + 1;
    setAutoPlayKey(`${activeKey}:${nextIdx}`);
    setPageIndex(nextIdx);
  };

  const cancelMinigameStart = () => {
    minigameStartRef.current?.abort();
    minigameStartRef.current = null;
    window.localStorage.removeItem(minigameStorageKey);
    setMinigameBusy(false);
  };

  const onChoose = async (choiceId: string) => {
    if (!node || preview || reviewItem || busy || minigameStartRef.current || minigameRecovering || reservedFailureChoiceIds.has(choiceId)) return;
    const choice = node.choices.find((item) => item.choice_id === choiceId);
    if (choice?.minigame) {
      const clientRequestId = window.crypto?.randomUUID?.() ?? `mg-${Date.now()}-${Math.random().toString(16).slice(2)}`;
      const bgUrl = ambientBgUrl || fallbackGenreBg;
      const ctxHint = node?.branch_point?.decision_trigger || run?.intent?.theme || null;
      const stored: StoredMiniGameResume = {
        nodeId: node.node_id,
        choiceId,
        clientRequestId,
        backgroundUrl: bgUrl,
        genre: activeGenreForBg,
        storyContext: ctxHint,
      };
      const controller = new AbortController();
      minigameStartRef.current = controller;
      const timeout = window.setTimeout(() => {
        if (minigameStartRef.current !== controller) return;
        cancelMinigameStart();
        setMinigameError("进入挑战超时，请再点一次挑战或选择其他分支。");
      }, MINIGAME_START_TIMEOUT_MS);
      setMinigameBusy(true);
      setMinigameError(null);
      try {
        window.localStorage.setItem(minigameStorageKey, JSON.stringify(stored));
        const response = await v2Api.startMinigame(runId, node.node_id, choiceId, clientRequestId, controller.signal);
        if (minigameStartRef.current !== controller) return;
        const session = response.session;
        stored.sessionId = session.session_id;
        stored.gameType = session.game_type;
        window.localStorage.setItem(minigameStorageKey, JSON.stringify(stored));
        setVoiceStopSignal((count) => count + 1);
        nav(
          `/v2/story/${encodeURIComponent(runId)}/minigame/${encodeURIComponent(session.game_type)}/${encodeURIComponent(session.session_id)}`,
          {
            state: {
              session,
              backgroundUrl: bgUrl,
              genre: activeGenreForBg,
              storyContext: ctxHint,
            },
          },
        );
      } catch (startError) {
        if (minigameStartRef.current !== controller) return;
        window.localStorage.removeItem(minigameStorageKey);
        setMinigameError(startError instanceof Error ? startError.message : "挑战未能开始，请重新选择。");
      } finally {
        window.clearTimeout(timeout);
        if (minigameStartRef.current === controller) {
          minigameStartRef.current = null;
          setMinigameBusy(false);
        }
      }
      return;
    }
    setMinigameError(null);
    setAutoPlayKey(null);
    setReviewNodeId(null);
    await choose(runId, node.node_id, choiceId);
  };

  const onChooseCustom = async () => {
    const txt = customInput.trim();
    if (!node || preview || reviewItem || txt.length < 2 || busy || minigameBusy || minigameRecovering || node.choices.some((item) => item.minigame)) return;
    setMinigameError(null);
    setAutoPlayKey(null);
    setReviewNodeId(null);
    await chooseCustom(runId, node.node_id, txt);
    setCustomInput("");
    setCustomOpen(false);
  };

  const onRewind = async (targetNodeId?: string) => {
    if (busy || minigameBusy || minigameRecovering) return;
    window.localStorage.removeItem(minigameStorageKey);
    setMinigameError(null);
    setAutoPlayKey(null);
    const res = await rewind(runId, targetNodeId);
    setReviewNodeId(null);
    const rewoundPages = paginateNarrative(res.node.narrative, res.node.pages);
    setPageState({
      key: res.node.node_id,
      index: Math.max(0, rewoundPages.length - 1),
    });
  };

  const readyChoiceSet = new Set(node?.prefetch_ready_choice_ids ?? []);
  const openingStreaming = Boolean(preview?.key === `opening:${runId}`);
  const openingActReady = Boolean(node && hasSpeechSegments && !openingStreaming);
  const showOpeningGate =
    openingStreaming ||
    (Boolean(node) && hasSpeechSegments && openingGateRunId === runId && introPhase !== "entered");

  // ---------------- 开局序章：逐页大字流式 ----------------
  const gateProloguePages = showOpeningGate ? openingPrologue : [];
  // 序章在收到 SSE prologue 事件后即刻开演，用玩家阅读时间并行掩盖第一幕正文、归属与视觉准备。
  const showPrologueStage = gateProloguePages.length > 0 && !prologueFinished;
  const prologuePageText = gateProloguePages[prologuePageIdx] ?? "";
  const prologuePageDone = prologuePageText.length > 0 && prologueTyped >= prologuePageText.length;
  // 换局 / 序章页数变化（新开局推送或重连重放）时重置阅读进度
  const prologueKey = `${runId}:${gateProloguePages.length}`;
  useEffect(() => {
    setProloguePageIdx(0);
    setPrologueTyped(0);
    setPrologueFinished(false);
  }, [prologueKey]);
  // 逐字流式：65ms/字，一页 2~4 秒流完；翻页节奏由玩家点击控制。每字一声打字滴答。
  const prologueTypedRef = useRef(0);
  useEffect(() => {
    prologueTypedRef.current = prologueTyped;
  }, [prologueTyped]);
  useEffect(() => {
    if (!showOpeningGate || waitingGameOpen || prologueFinished || prologuePageDone || !prologuePageText) return;
    const timer = window.setInterval(() => {
      if (prologueTypedRef.current >= prologuePageText.length) return;
      prologueTypedRef.current += 1;
      playTypingTick();
      setPrologueTyped(prologueTypedRef.current);
    }, 65);
    return () => window.clearInterval(timer);
  }, [showOpeningGate, waitingGameOpen, prologueFinished, prologuePageDone, prologueKey, prologuePageText]);
  // 浏览器自动播放限制：AudioContext 要等一次用户手势才能出声。
  // 序章开演即尝试唤醒；再挂一次性全局点击兜底（第一次点击翻页后必然解锁）。
  useEffect(() => {
    if (!showOpeningGate) return;
    primeTypingAudio();
    const unlock = () => primeTypingAudio();
    window.addEventListener("pointerdown", unlock, { once: true });
    return () => window.removeEventListener("pointerdown", unlock);
  }, [showOpeningGate]);
  const handlePrologueNext = useCallback(() => {
    if (prologueFinished) return;
    if (!prologuePageDone) {
      // 第一次点击立刻补全当前页，第二次点击再翻页，不再卡死阅读节奏
      prologueTypedRef.current = prologuePageText.length;
      setPrologueTyped(prologuePageText.length);
      return;
    }
    playProloguePageTurn();
    if (prologuePageIdx < gateProloguePages.length - 1) {
      setProloguePageIdx((i) => i + 1);
      setPrologueTyped(0);
    } else {
      setPrologueFinished(true);
    }
  }, [prologueFinished, prologuePageDone, prologuePageText.length, prologuePageIdx, gateProloguePages.length]);

  // 总超时兜底：后台出图偶发长时间不落定（>liveVisual 的 4 分钟轮询上限），
  // 正文就绪 4.5 分钟后强制放行，用题材默认图进游戏，绝不卡死。
  useEffect(() => {
    if (openingAssetsReady || !openingActReady) return;
    const timer = window.setTimeout(() => setOpeningAssetsReadyForRun(runId), 4.5 * 60 * 1000);
    return () => window.clearTimeout(timer);
  }, [openingAssetsReady, openingActReady, runId]);

  // 玩家停留在开场准备页时，提前串行预热开场前 4 句对白语音，步入舞台即刻发声
  useEffect(() => {
    if (
      !showOpeningGate ||
      !voiceOn ||
      !galMode ||
      !displaySpeechSegments?.length ||
      typeof voiceProvider?.prewarm !== "function"
    ) {
      return;
    }
    const items = displaySpeechSegments
      .filter((item) => isDialogueSegment(item) && Boolean(extractSpokenDialogueText(item.text)))
      .slice(0, 4)
      .map((item) => buildDialogueSpeakTask(item, voiceLedger))
      .filter((t): t is NonNullable<ReturnType<typeof buildDialogueSpeakTask>> => Boolean(t))
      .map((t) => ({
        segment: t.spokenSegment,
        voiceId: t.chosenVoice,
        ...(t.speakOptions ? { options: t.speakOptions } : {}),
      }));
    if (items.length > 0) {
      voiceProvider.prewarm(items);
    }
  }, [showOpeningGate, voiceOn, galMode, displaySpeechSegments, voiceLedger, voiceProvider]);

  // 同步玩家上次选择的字幕字号，并绑定视觉小说高频快捷键（A 自动 / H 收字 / V 朗读 / M 音乐）
  useEffect(() => {
    syncGalFontScale();
  }, []);
  useEffect(() => {
    if (showOpeningGate || settingsOpen || waitingGameOpen) return;
    const onKeyDown = (e: KeyboardEvent) => {
      if (e.isComposing || e.metaKey || e.ctrlKey || e.altKey) return;
      const target = e.target;
      if (
        target instanceof HTMLElement &&
        target.closest("input, textarea, select, [contenteditable='true']")
      ) {
        return;
      }
      const key = e.key.toLowerCase();
      if (key === "a" && galMode) {
        e.preventDefault();
        setAuto((v) => !v);
      } else if (key === "h" && galMode) {
        e.preventDefault();
        setCollapsed((v) => !v);
      } else if (key === "v" && voiceProvider) {
        e.preventDefault();
        if (galMode) setVoiceOn((v) => !v);
        else setNormalVoiceOn((v) => !v);
      } else if (key === "m") {
        e.preventDefault();
        bgmPlayer.toggleMute();
      }
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [showOpeningGate, settingsOpen, waitingGameOpen, galMode, voiceProvider]);

  const prologueBlocking = gateProloguePages.length > 0 && !prologueFinished;
  const openingReadyToEnter = openingActReady && openingAssetsReady;

  const handleStartStory = useCallback(() => {
    if (!openingActReady || !openingAssetsReady || introPhase !== "idle") return;
    setIntroState({ runId, phase: "exiting" });
    if (fadeTimerRef.current !== null) window.clearTimeout(fadeTimerRef.current);
    fadeTimerRef.current = window.setTimeout(() => {
      fadeTimerRef.current = null;
      setIntroState({ runId, phase: "entered" });
      clearOpeningGate();
    }, 420);
  }, [openingActReady, openingAssetsReady, introPhase, runId, clearOpeningGate]);

  // AI 生成完成且首屏视觉加载完成后，自动进入第一幕（无需用户再点开始）；
  // 若用户正在玩等待小游戏（waitingGameOpen）或仍在逐页读序章（prologueBlocking），
  // 绝不强行打断，待退出小游戏或读完序章后立即自动步入第一幕。
  useEffect(() => {
    if (
      !showOpeningGate ||
      !openingReadyToEnter ||
      prologueBlocking ||
      waitingGameOpen ||
      introPhase !== "idle"
    ) {
      return;
    }
    handleStartStory();
  }, [
    showOpeningGate,
    openingReadyToEnter,
    prologueBlocking,
    waitingGameOpen,
    introPhase,
    handleStartStory,
  ]);

  const waitingStoryReady = Boolean(node) && !openingStreaming && (!galMode || openingAssetsReady);
  const waitingStoryReadyRef = useRef(waitingStoryReady);
  useEffect(() => {
    waitingStoryReadyRef.current = waitingStoryReady;
  }, [waitingStoryReady]);
  const closeWaitingMiniGame = useCallback(() => {
    if (waitingStoryReadyRef.current) {
      setPrologueFinished(true);
    }
    setWaitingGame((prev) => (prev.open ? { ...prev, open: false } : prev));
  }, []);
  const activeGenreForBg = (reviewItem ? reviewItem.genre : undefined) || genreId;
  const fallbackGenreBg = `/bg-fallback/${GENRE_BG_IDS.has(activeGenreForBg) ? activeGenreForBg : "realistic"}.webp`;
  const activeVisual = reviewItem ? (reviewItem.visual ?? null) : (liveVisual ?? node?.visual ?? null);
  const fallbackVisualBg = activeVisual?.background?.url;
  const nonGalBgUrl =
    (fallbackVisualBg && !fallbackVisualBg.startsWith("placeholder://") ? fallbackVisualBg : null) ?? fallbackGenreBg;
  const ambientBgUrl =
    (showOpeningGate
      ? null
      : galMode
        ? (ambientBgState.key === activeKey ? ambientBgState.url : null) ?? galBgUrls[0]
        : nonGalBgUrl) ?? null;

  const controls: GalStageControls = {
    auto,
    speedIdx,
    voiceOn,
    collapsed,
    onAutoChange: setAuto,
    onSpeedChange: setSpeedIdx,
    onVoiceChange: setVoiceOn,
    onCollapsedChange: setCollapsed,
  };
  const progressText = showOpeningGate
    ? openingActReady
      ? "第一幕 · 已就绪"
      : "第一幕 · 准备中"
    : galMode
      ? galPos.total > 0
        ? `第 ${Math.min(galPos.index + 1, galPos.total)}/${galPos.total} 句`
        : "逐句阅读"
      : `第 ${safePageIndex + 1}/${Math.max(1, pages.length)} 页`;

  const minigameStatus = minigameBusy ? "正在进入挑战关卡…" : minigameRecovering ? "正在恢复挑战关卡…" : null;
  const branchLoadingMessage = busy || preview ? progress?.message || "正在推演下一幕剧情…" : null;
  const branchButtonClass = galMode ? "gal-choices-rewind" : "v2-rewind-btn";
  const choiceHeading = minigameStatus ? (
    <span className="v2-choices-head-right">
      <span role="status">{minigameStatus}</span>
      {minigameBusy && <button type="button" className={branchButtonClass} onClick={cancelMinigameStart}>取消进入</button>}
    </span>
  ) : "接下来，你走哪条路？";
  const choiceNavigation = canRewindPrev && !minigameBusy && (
    <button
      type="button"
      className={branchButtonClass}
      disabled={busy || minigameRecovering}
      onClick={() => void onRewind()}
    >
      {galMode ? "↩ 退回上一分支" : "↩ 不满意，退回上一分支"}
    </button>
  );
  const galChoicesOverlay =
    galMode && galDone && !reviewItem && !busy && !preview && node && !node.is_ending && node.choices.length > 0 ? (
      <>
        <div className="gal-choices-head">
          <span>{choiceHeading}</span>
          {choiceNavigation}
        </div>
        {minigameError && <p className="v2-error" role="alert">{minigameError}</p>}
        {node.choices.map((c) => {
          const isReservedFallback = reservedFailureChoiceIds.has(c.choice_id);
          return (
            <button
              key={c.choice_id}
              type="button"
              className={`gal-choice-strip ${c.minigame ? "has-minigame" : ""} ${isReservedFallback ? "is-minigame-fallback" : ""}`}
              disabled={busy || minigameBusy || minigameRecovering || isReservedFallback}
              onClick={() => onChoose(c.choice_id)}
            >
              <span className="gal-choice-icon" aria-hidden="true">✦</span>
              <span className="gal-choice-body">
                <span className="gal-choice-title">
                  {c.label}
                  {c.minigame && <em className="gal-choice-tag">✦ 挑战关卡</em>}
                  {isReservedFallback && <em className="gal-choice-tag">备用分支</em>}
                </span>
                {c.hint && <span className="gal-choice-hint">{c.hint}</span>}
              </span>
            </button>
          );
        })}
        {!hasMinigameGate && (
          <div className="gal-choice-custom">
            {!customOpen ? (
              <button
                type="button"
                className="gal-choice-custom-trigger"
                disabled={busy || minigameBusy || minigameRecovering}
                onClick={() => setCustomOpen(true)}
              >
                <span aria-hidden="true">✎</span>
                <span>写下你自己的选择…</span>
              </button>
            ) : (
              <div className="gal-choice-custom-box">
                <input
                  id="v2-custom-choice-input"
                  type="text"
                  className="gal-choice-custom-input"
                  maxLength={120}
                  autoFocus
                  disabled={busy || minigameBusy || minigameRecovering}
                  placeholder="输入你自己的选择…"
                  value={customInput}
                  onChange={(e) => setCustomInput(e.target.value)}
                  onKeyDown={(e) => {
                    if (e.key === "Enter") {
                      e.preventDefault();
                      void onChooseCustom();
                    } else if (e.key === "Escape") {
                      setCustomOpen(false);
                    }
                  }}
                />
                <button
                  type="button"
                  className="gal-choice-custom-submit"
                  disabled={busy || minigameBusy || minigameRecovering || customInput.trim().length < 2}
                  onClick={() => void onChooseCustom()}
                >
                  走这条路 →
                </button>
              </div>
            )}
          </div>
        )}
      </>
    ) : null;

  // Never render an empty reader or allow another choice while recovery is required.
  // Keeping WaitingMiniGameOverlay in a stable Fragment slot guarantees transitions between
  // recovery / opening gate / first-act stage never unmount or interrupt an active waiting minigame.
  const needsRecovery = Boolean(error || (!node && !preview) || (!preview && !pages.length));

  const openingProgressPct =
    typeof progress?.progress === "number" && Number.isFinite(progress.progress) && progress.progress > 0
      ? Math.max(8, Math.min(96, progress.progress))
      : null;

  const hasStoryError = Boolean(error);
  const waitingStoryStatus = useMemo(
    () => ({
      ready: waitingStoryReady,
      failed: hasStoryError,
    }),
    [waitingStoryReady, hasStoryError],
  );

  return (
    <>
      {needsRecovery ? (
        <main className="v2-page is-xuan-theme is-loading-stage">
          <StoryRecovery
            busy={!error && (busy || !run || openingSelectionRequired || run.status === "completed")}
            error={error || (!busy && run && !openingSelectionRequired && run.status !== "completed" ? "当前剧情尚未生成完成。" : null)}
            message={error
              ? "准备过程暂时中断，请重试或返回故事列表。"
              : openingActReady && !openingAssetsReady
                ? "正在完成最后检查…"
                : getSafeOpeningStatusMessage(progress?.stage, false)}
            busyActionLabel="正在恢复…"
            retryLabel="继续生成故事"
            onRetry={() => void resume(runId).catch(() => {})}
            onBack={() => nav("/v2#story-archives")}
          />
        </main>
      ) : (
        <main className={`v2-page v2-page-with-rail ${showOpeningGate ? "is-xuan-theme is-loading-stage" : ""} ${ambientBgUrl ? "has-ambient" : ""}`}>
      {showOpeningGate && !showPrologueStage && !waitingGameOpen && <XuanAmbientMotes />}
      {ambientBgUrl && (
        <div
          className={`v2-ambient-backdrop ${introPhase === "entered" ? "is-entering" : ""}`}
          aria-hidden="true"
          style={{ backgroundImage: `url(${ambientBgUrl})` }}
        />
      )}
      <StoryControls
        genreLabel={showOpeningGate ? "故事准备中" : genreLabel}
        progressText={progressText}
        galMode={galMode && !showOpeningGate}
        auto={auto}
        speedIdx={speedIdx}
        voiceOn={galMode ? voiceOn : normalVoiceOn}
        collapsed={collapsed}
        hasVoice={Boolean(voiceProvider)}
        onAutoChange={setAuto}
        onSpeedChange={setSpeedIdx}
        onVoiceChange={galMode ? setVoiceOn : setNormalVoiceOn}
        onCollapsedChange={setCollapsed}
        settingsOpen={settingsOpen}
        onToggleSettings={() => setSettingsOpen((v) => !v)}
      />
      <StorySettings
        open={settingsOpen}
        onClose={() => setSettingsOpen(false)}
        immersive={immersive}
        onChangeImmersive={hasSpeechSegments && !showOpeningGate ? setImmersive : undefined}
        canRewindPrev={canRewindPrev}
        busy={busy || minigameBusy || minigameRecovering}
        history={history}
        currentNodeId={node?.node_id}
        reviewNodeId={reviewNodeId}
        minigamesEnabled={minigamesEnabled}
        onToggleMinigames={toggleMinigames}
        onHome={() => nav("/v2")}
        onTree={() => nav(`/v2/tree/${runId}`)}
        onLedger={() => nav(`/v2/ledger/${runId}`)}
        onRewind={(target) => { void onRewind(target); }}
        onSelectReview={(nid) => setReviewNodeId(nid)}
      />

      <div className="v2-story-shell">
        <div className="v2-story-main">

      {minigameError && !galChoicesOverlay && <p className="v2-error" role="alert">{minigameError}</p>}
      {!showOpeningGate && busy && (!galMode || !node) && <p className="v2-busy" role="status">正在准备下一段剧情…</p>}
      {showOpeningGate && (
        showPrologueStage ? (
          <section
            className={`v2-card v2-story v2-opening-gate ${introPhase === "exiting" ? "is-exiting" : ""} is-prologue ${isDarkPrologue ? "is-prologue-dark" : ""} ${prologuePageDone ? "is-page-done" : ""}`}
            aria-label="第一幕序章"
            onClick={handlePrologueNext}
          >
            <>
              {!isDarkPrologue && !waitingGameOpen && <XuanAmbientMotes className="v2-xuan-motes v2-prologue-motes" />}
              <div className="v2-prologue-column">
                {isDarkPrologue ? (
                  <span className="v2-prologue-marker">序 章</span>
                ) : (
                  <>
                    <div
                      className="v2-opening-gate__filament"
                      aria-hidden="true"
                      style={{ transform: `scaleX(${Math.max(0.14, (prologuePageIdx + 1) / Math.max(1, gateProloguePages.length))})` }}
                    />
                    <span className="v2-gate-corner v2-gate-corner--tl" aria-hidden="true" />
                    <span className="v2-gate-corner v2-gate-corner--tr" aria-hidden="true" />
                    <span className="v2-gate-corner v2-gate-corner--bl" aria-hidden="true" />
                    <span className="v2-gate-corner v2-gate-corner--br" aria-hidden="true" />
                    <header className="v2-prologue-head">
                      <ClassicalPlaqueBadge text="序 章" className="v2-prologue-marker" />
                      <GoldenBrushSwoosh gradientId="v2PrologueSwooshGrad" />
                    </header>
                  </>
                )}
                <p className="v2-prologue-text">
                  {prologuePageText.slice(0, prologueTyped)}
                  <span className="v2-prologue-caret" aria-hidden="true" />
                </p>
                <div className="v2-prologue-footer">
                  <span className="v2-prologue-page">第 {prologuePageIdx + 1} / {gateProloguePages.length} 页</span>
                  {prologuePageDone ? (
                    <span className="v2-prologue-next">▼ 点击继续</span>
                  ) : (
                    <span className="v2-prologue-fast-hint">点击显示整页</span>
                  )}
                </div>
              </div>
              {openingActReady && openingAssetsReady && (
                <button
                  type="button"
                  className="v2-prologue-skip"
                  onClick={(e) => {
                    e.stopPropagation();
                    playProloguePageTurn();
                    setPrologueFinished(true);
                  }}
                >
                  跳过序章 →
                </button>
              )}
              <button
                type="button"
                className="v2-prologue-mute"
                aria-label={prologueMuted ? "开启打字音效" : "关闭打字音效"}
                onClick={(e) => { e.stopPropagation(); setPrologueMuted((m) => !m); }}
              >
                ♪ 音效：{prologueMuted ? "关" : "开"}
              </button>
            </>
          </section>
        ) : (
          <OpeningGate
            ready={openingActReady && openingAssetsReady}
            exiting={introPhase === "exiting"}
            stage={openingActReady && !openingAssetsReady ? "validating_choices" : progress?.stage}
            progressPct={openingProgressPct}
            onStart={handleStartStory}
            onOpenMiniGame={openWaitingMiniGame}
          />
        )
      )}

      {reviewItem && !galMode && (
        <div className="v2-review-banner" role="status">
          <div className="v2-review-text">
            <b>📖 正在回看第 {reviewItem.depth + 1} 幕（只读模式）</b>
            <span>
              {reviewItem.time_marker}
              {reviewItem.next_chosen_label ? ` · 当时选择：「${reviewItem.next_chosen_label}」` : ""}
            </span>
          </div>
          <div className="v2-review-actions">
            <button
              type="button"
              className="v2-pager-btn"
              onClick={() => setReviewNodeId(null)}
            >
              回到当前进度 →
            </button>
            <button
              type="button"
              className="v2-pager-btn primary"
              disabled={busy}
              onClick={() => void onRewind(reviewItem.node_id)}
            >
              ↩ 回退到此分支重选
            </button>
          </div>
        </div>
      )}

      {node && !showOpeningGate && !waitingGameOpen && (
        <section className={`v2-card v2-story ${reviewItem ? "is-review-mode" : ""} ${introPhase === "entered" ? "gal-stage-enter" : ""}`}>
          {galMode ? (
            <GalStage
              stageKey={activeKey}
              persistKey={galPersistKey}
              segments={displaySpeechSegments ?? []}
              scenes={reviewItem ? (reviewItem.visual_plan?.scenes ?? []) : (node.visual_plan?.scenes ?? [])}
              bgUrls={galBgUrls}
              portraits={galPortraits}
              ledger={voiceLedger}
              voiceProvider={voiceProvider}
              topBanner={
                reviewItem ? (
                  <>
                    <div className="v2-review-text" role="status">
                      <b>📖 正在回看第 {reviewItem.depth + 1} 幕（只读模式）</b>
                      <span>
                        {reviewItem.time_marker}
                        {reviewItem.next_chosen_label ? ` · 当时选择：「${reviewItem.next_chosen_label}」` : ""}
                      </span>
                    </div>
                    <div className="v2-review-actions">
                      <button
                        type="button"
                        className="v2-pager-btn"
                        onClick={() => setReviewNodeId(null)}
                      >
                        回到当前进度 →
                      </button>
                      <button
                        type="button"
                        className="v2-pager-btn primary"
                        disabled={busy}
                        onClick={() => void onRewind(reviewItem.node_id)}
                      >
                        ↩ 回退到此分支重选
                      </button>
                    </div>
                  </>
                ) : null
              }
              choicesOverlay={galChoicesOverlay}
              loadingMessage={branchLoadingMessage ?? (galChoicesOverlay ? null : minigameStatus)}
              controls={controls}
              dialogTheme={dialogTheme}
              onSceneChange={(url) => setAmbientBgState({ key: activeKey, url })}
              onProgress={(index, total) => setGalPosState({ key: activeKey, index, total })}
              onDone={() => setGalDoneKey(activeKey)}
            />
          ) : (
            <>
              <VisualStage
                visual={activeVisual}
                beats={(reviewItem ? reviewItem.visual_plan?.beats : node.visual_plan?.beats)?.filter((b) => b.page_index === safePageIndex) ?? []}
                fallbackBgUrl={fallbackGenreBg}
              />
              <ParagraphText text={currentPageText} />
              <VoicePlayer
                key={`${activeKey}:${safePageIndex}`}
                segments={displaySpeechSegments}
                pageIndex={safePageIndex}
                pageCount={pages.length}
                pages={pages}
                fallbackText={currentPageText}
                playbackKey={`${activeKey}:${safePageIndex}`}
                ledger={voiceLedger}
                provider={voiceProvider}
                forceStopSignal={voiceStopSignal}
                autoPlayOnMount={normalVoiceOn || autoPlayKey === `${activeKey}:${safePageIndex}`}
                onPageComplete={pages.length > 1 ? handleAutoAdvance : undefined}
              />

              {pages.length > 1 && (
                <div className="v2-pager" aria-label="章节分页导航">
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
                    <span className="v2-page-status">本回合末页</span>
                  )}
                </div>
              )}
            </>
          )}

          {(galMode ? galDone : atLastPage || reviewItem) && (
            <>
              {!reviewItem && !galMode && (
                <div className="v2-sources">
                  {(node.source_refs ?? []).some((ref) => ref.origin_kind === "zhihu_post" && ref.url) ? (
                    <>
                      本段参考知乎原帖：
                      {(node.source_refs ?? [])
                        .filter((ref) => ref.origin_kind === "zhihu_post" && ref.url)
                        .map((ref) => (
                          <span key={ref.source_id} className="v2-source-inline">
                            <a href={ref.url} target="_blank" rel="noopener noreferrer">
                              {ref.title || "查看原帖"}
                            </a>
                            {ref.borrowed_detail ? `（借鉴：${ref.borrowed_detail}）` : ""}
                          </span>
                        ))}
                      <span>（剧情经 AI 改编与因果推演展开）</span>
                    </>
                  ) : (
                    <span>本段为 AI 依据因果账本推演续写，完整素材出处将在终局统一展示。</span>
                  )}
                </div>
              )}

              {reviewItem ? (
                <div className="v2-choices">
                  <div className="v2-choices-head">
                    <h3 className="v2-h3">当时这一幕的选择</h3>
                    <span className="v2-val-badge ok">
                      {reviewItem.next_chosen_label
                        ? `已选：「${reviewItem.next_chosen_label}」`
                        : "历史节点"}
                    </span>
                  </div>
                  {displayChoices.map((c) => {
                    const pickedHere =
                      c.choice_id === reviewItem.next_choice_id ||
                      c.label === reviewItem.next_chosen_label;
                    return (
                      <div
                        key={c.choice_id}
                        className={`v2-choice v2-choice-readonly ${pickedHere ? "past-picked" : ""}`}
                      >
                        <span>
                          {c.label}
                          {pickedHere && <em className="v2-prefetch-dot"> · ✓ 当时选了这项</em>}
                        </span>
                        {c.hint && <small>{c.hint}</small>}
                      </div>
                    );
                  })}
                </div>
              ) : (
                !galMode && !node.is_ending && node.choices.length > 0 && (
                  <div className="v2-choices">
                    <div className="v2-choices-head">
                      <h3 className="v2-h3">{choiceHeading}</h3>
                      <div className="v2-choices-head-right">
                        {choiceNavigation}
                      </div>
                    </div>
                    {node.branch_point && (
                      <div className="v2-bp-box">
                        <div><b>当前岔路口：</b>{node.branch_point.decision_trigger}</div>
                        <details className="v2-reading-details">
                          <summary>回顾故事背景</summary>
                          <p>{node.branch_point.background}</p>
                        </details>
                      </div>
                    )}
                    {node.choices.map((c) => {
                      const isReservedFallback = reservedFailureChoiceIds.has(c.choice_id);
                      return (
                        <button
                          key={c.choice_id}
                          className={`v2-choice ${c.minigame ? "has-minigame" : ""} ${isReservedFallback ? "is-minigame-fallback" : ""}`}
                          disabled={busy || minigameBusy || minigameRecovering || isReservedFallback}
                          onClick={() => onChoose(c.choice_id)}
                        >
                          <span>
                            {c.label}
                            {c.minigame && <em className="v2-prefetch-dot"> · 🎮 完成挑战后选择</em>}
                            {isReservedFallback && <em className="v2-prefetch-dot"> · 挑战失败或跳过时的备用分支</em>}
                          </span>
                          {c.hint && <small>{c.hint}</small>}
                        </button>
                      );
                    })}

                    {!hasMinigameGate && <div className="v2-custom-branch">
                      <label className="v2-label" htmlFor="v2-custom-choice-input">
                        或者，写下你自己的选择
                      </label>
                      <div className="v2-chat-input-row">
                        <input
                          id="v2-custom-choice-input"
                          type="text"
                          className="v2-input"
                          maxLength={120}
                          disabled={busy || minigameBusy || minigameRecovering}
                          placeholder="例如：不按常规路数走，先把旧人脉约出来合开一家工作室…"
                          value={customInput}
                          onChange={(e) => setCustomInput(e.target.value)}
                          onKeyDown={(e) => {
                            if (e.key === "Enter") {
                              e.preventDefault();
                              void onChooseCustom();
                            }
                          }}
                        />
                        <button
                          type="button"
                          className="v2-pager-btn primary"
                          disabled={busy || minigameBusy || minigameRecovering || customInput.trim().length < 2}
                          onClick={() => void onChooseCustom()}
                        >
                          走这条路 →
                        </button>
                      </div>
                    </div>}
                  </div>
                )
              )}
            </>
          )}
          {(reviewItem || node.prefetched || node.is_custom_choice || node.branch_retrieval || node.validation_report || readyChoiceSet.size > 0) && (
            <details className="v2-reading-details">
              <summary>本段信息</summary>
                          {node.validation_report && (
                            <span className={`v2-val-badge ${node.validation_report.passed ? "ok" : "warn"}`}>
                              {node.validation_report.passed ? "✓ 时间线与逻辑校验通过" : "已触发逻辑校验"}
                              {node.validation_report.repaired_choice_ids.length > 0
                                ? `（自动修正 ${node.validation_report.repaired_choice_ids.length} 项）`
                                : ""}
                            </span>
                          )}
              {!reviewItem && readyChoiceSet.size > 0 && <p>已有 {readyChoiceSet.size} 条可快速进入的分支。</p>}
          {reviewItem ? (
            <div className="v2-meta-badges">
              <span className="v2-runtime-badge custom">📖 历史回看 · 第 {reviewItem.depth + 1} 幕</span>
              {reviewItem.chosen_from_label && (
                <span className="v2-runtime-badge fallback">进入途径：「{reviewItem.chosen_from_label}」</span>
              )}
              {reviewItem.branch_retrieval?.matched && (
                <span className="v2-runtime-badge zhihu">
                  🔍 融合补搜《{reviewItem.branch_retrieval.post_title || "真实经历"}》
                </span>
              )}
            </div>
          ) : (
            (node.prefetched || node.is_custom_choice || node.branch_retrieval) && (
              <div className="v2-meta-badges">
                {node.prefetched && <span className="v2-runtime-badge fast">⚡ 命中 N=1 预生成</span>}
                {node.is_custom_choice && <span className="v2-runtime-badge custom">✨ 自定义分支</span>}
                {node.branch_retrieval?.matched ? (
                  <span className="v2-runtime-badge zhihu" title={node.branch_retrieval.reason}>
                    🔍 融合知乎动态补搜《{node.branch_retrieval.post_title || "真实经历"}》
                  </span>
                ) : (
                  node.branch_retrieval && node.depth > 0 && (
                    <span className="v2-runtime-badge fallback" title={node.branch_retrieval.reason}>
                      ✍️ 续写引擎直推下段
                    </span>
                  )
                )}
              </div>
            )
          )}
            </details>
          )}
        </section>
      )}

      {ledger && !showOpeningGate && (
        <details className="v2-footnote v2-reading-details">
          <summary>故事记录</summary>
          <p>主角：{ledger.anchor.protagonist_name}（{ledger.anchor.gender}，{ledger.anchor.age}）·
            已发生 {ledger.timeline.length} 件事 · 已用 {ledger.events.length} 条事实</p>
        </details>
      )}
        </div>
      </div>

        </main>
      )}

      <WaitingMiniGameOverlay
        open={waitingGameOpen}
        initialMode={waitingGame.mode}
        storyStatus={waitingStoryStatus}
        onClose={closeWaitingMiniGame}
        onEnterStoryNow={closeWaitingMiniGame}
      />
    </>
  );
}
