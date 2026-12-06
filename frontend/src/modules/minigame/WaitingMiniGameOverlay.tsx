import { memo, useCallback, useEffect, useMemo, useRef, useState } from "react";
import { v2Api } from "../../shared/api";
import type { MiniGameCatalogItem, MiniGameRecord, MiniGameSession } from "../../shared/types";
import { MiniGameHost } from "./MiniGameHost";
import { minigameSfx } from "./minigameAudio";
import "./minigame.css";
import "./waiting-minigame.css";

export interface WaitingStoryStatus {
  /** 第一幕正文与首屏视觉均已就绪，退出后可直接进入阅读 */
  ready: boolean;
  /** 后台准备过程是否中断；具体错误留在故事页面处理，不在小游戏里暴露 */
  failed?: boolean;
}

export interface WaitingMiniGameOverlayProps {
  open: boolean;
  initialMode?: "picker" | "random";
  storyStatus: WaitingStoryStatus;
  onClose: () => void;
  onEnterStoryNow?: () => void;
}

function isSessionExpiredError(message: string): boolean {
  return /MINIGAME_SESSION_EXPIRED|MINIGAME_PREVIEW_NOT_FOUND|已过期|已失效|未找到|404|409/i.test(message);
}

function cleanGameTitle(title: string): string {
  if (/台灯证物核查|文件核对/i.test(title)) return "文件核对";
  const cleaned = title.replace(/\s*[·・]\s*(?:案卷|横版|全屏|交互|独立)?试玩\s*$/, "").trim();
  return cleaned || title;
}

/**
 * 故事生成等待期间的全屏沉浸式小游戏覆盖层：
 * - 始终挂载于等待页面之上，不跳转路由、不卸载原等待页、绝不中断后台 SSE 生成任务；
 * - 仅调用独立的试玩与记录接口（catalog / preview/start / preview/submit / records），
 *   与故事分支、因果账本、人物关系、当前节点完全隔离；
 * - 实时感知后台 AI 生成状态：生成中显示紧凑单行进度条，生成完成时不强行打断游玩，
 *   而是给出「第一幕已就绪」提示，用户退出小游戏后直接进入第一幕。
 */
export const WaitingMiniGameOverlay = memo(function WaitingMiniGameOverlay({
  open,
  initialMode = "picker",
  storyStatus,
  onClose,
  onEnterStoryNow,
}: WaitingMiniGameOverlayProps) {
  const [games, setGames] = useState<MiniGameCatalogItem[]>([]);
  const [records, setRecords] = useState<MiniGameRecord[]>([]);
  const [catalogLoading, setCatalogLoading] = useState(false);
  const [catalogError, setCatalogError] = useState<string | null>(null);

  const [launchingType, setLaunchingType] = useState<string | null>(null);
  const [pickerError, setPickerError] = useState<string | null>(null);

  const [activeSession, setActiveSession] = useState<MiniGameSession | null>(null);
  const [submitting, setSubmitting] = useState(false);
  const [gameError, setGameError] = useState<string | null>(null);
  const [submitExpired, setSubmitExpired] = useState(false);
  const [lastScore, setLastScore] = useState<number | null>(null);
  const [pendingAnswer, setPendingAnswer] = useState<Record<string, unknown> | null>(null);

  const openEpochRef = useRef(0);
  const requestSeqRef = useRef(0);
  const lastGameTypeRef = useRef<string | null>(null);
  const gamesRef = useRef<MiniGameCatalogItem[]>([]);

  useEffect(() => {
    gamesRef.current = games;
  }, [games]);

  const refreshRecords = useCallback(async (epoch: number) => {
    try {
      const res = await v2Api.minigameRecords();
      if (openEpochRef.current === epoch) {
        setRecords(res.records ?? []);
      }
    } catch {
      // 历史记录读取失败不影响小游戏启动与游玩
    }
  }, []);

  const loadCatalog = useCallback(async (epoch: number) => {
    setCatalogLoading(true);
    setCatalogError(null);
    try {
      const res = await v2Api.listMinigameCatalog();
      if (openEpochRef.current !== epoch) return;
      setGames(res.games ?? []);
    } catch {
      if (openEpochRef.current !== epoch) return;
      setCatalogError("小游戏列表暂时无法加载，请重试。故事准备不会受到影响。");
    } finally {
      if (openEpochRef.current === epoch) {
        setCatalogLoading(false);
      }
    }
  }, []);

  const startGame = useCallback(async (requestedType: string) => {
    const epoch = openEpochRef.current;
    const seq = ++requestSeqRef.current;
    setLaunchingType(requestedType);
    setPickerError(null);
    setGameError(null);
    setSubmitExpired(false);
    setLastScore(null);
    setPendingAnswer(null);

    try {
      let targetType = requestedType;
      let excludeTypes: string[] | undefined;
      if (requestedType === "random") {
        const available = gamesRef.current;
        if (available.length > 0) {
          const pool = available.filter((g) => g.type !== lastGameTypeRef.current);
          const source = pool.length > 0 ? pool : available;
          const picked = source[Math.floor(Math.random() * source.length)];
          targetType = picked.type;
        } else if (lastGameTypeRef.current) {
          excludeTypes = [lastGameTypeRef.current];
        }
      }

      const res = await v2Api.startMinigamePreview(
        targetType,
        excludeTypes ? { excludeTypes } : undefined,
      );
      if (openEpochRef.current !== epoch || requestSeqRef.current !== seq) return;
      lastGameTypeRef.current = res.session.game_type;
      setActiveSession(res.session);
    } catch {
      if (openEpochRef.current !== epoch || requestSeqRef.current !== seq) return;
      const friendly = "这款小游戏暂时无法启动，不影响故事准备。请重试或换一款。";
      if (activeSession) {
        setGameError(friendly);
      } else {
        setPickerError(friendly);
      }
    } finally {
      if (openEpochRef.current === epoch && requestSeqRef.current === seq) {
        setLaunchingType(null);
      }
    }
  }, [activeSession]);

  // 打开/关闭覆盖层时的生命周期管理
  useEffect(() => {
    if (!open) {
      openEpochRef.current += 1;
      requestSeqRef.current += 1;
      setActiveSession(null);
      setLaunchingType(null);
      setPickerError(null);
      setGameError(null);
      setSubmitting(false);
      setSubmitExpired(false);
      setLastScore(null);
      setPendingAnswer(null);
      return;
    }

    const epoch = ++openEpochRef.current;
    setPickerError(null);
    setGameError(null);

    if (gamesRef.current.length === 0) {
      void loadCatalog(epoch);
    }
    void refreshRecords(epoch);

    if (initialMode === "random") {
      void startGame("random");
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [open, initialMode]);

  // 打开覆盖层时锁住背景滚动，关闭时完整恢复
  useEffect(() => {
    if (!open || typeof document === "undefined") return;
    const prevOverflow = document.body.style.overflow;
    document.body.style.overflow = "hidden";
    return () => {
      document.body.style.overflow = prevOverflow;
    };
  }, [open]);

  // 选择大厅中按 Esc 快捷返回等待界面
  useEffect(() => {
    if (!open || activeSession) return;
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key === "Escape") {
        event.preventDefault();
        onClose();
      }
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [open, activeSession, onClose]);

  const handleSubmit = useCallback(
    async (answer: Record<string, unknown>) => {
      if (!activeSession || submitting) return;
      const epoch = openEpochRef.current;
      const sessionId = activeSession.session_id;
      setSubmitting(true);
      setGameError(null);
      setSubmitExpired(false);
      setPendingAnswer(answer);
      try {
        const res = await v2Api.submitMinigamePreview(sessionId, answer);
        if (openEpochRef.current !== epoch) return;
        setActiveSession(res.session);
        setLastScore(typeof res.score === "number" ? res.score : null);
        setPendingAnswer(null);
        void refreshRecords(epoch);
      } catch (err: unknown) {
        if (openEpochRef.current !== epoch) return;
        const msg = err instanceof Error ? err.message : String(err || "成绩提交失败");
        if (isSessionExpiredError(msg)) {
          setSubmitExpired(true);
          setGameError("本局会话已过期，成绩未能保存（不影响故事生成）。可重开一局或直接返回。");
        } else {
          setSubmitExpired(false);
          setGameError("成绩暂时没有保存成功，不影响故事准备。可以重试提交、重开一局或直接返回。");
        }
      } finally {
        if (openEpochRef.current === epoch) {
          setSubmitting(false);
        }
      }
    },
    [activeSession, refreshRecords, submitting],
  );

  const handleExit = useCallback(() => {
    if (storyStatus.ready && onEnterStoryNow) {
      onEnterStoryNow();
      return;
    }
    onClose();
  }, [onClose, onEnterStoryNow, storyStatus.ready]);

  const handleSubmitRef = useRef(handleSubmit);
  useEffect(() => {
    handleSubmitRef.current = handleSubmit;
  }, [handleSubmit]);
  const stableOnSubmit = useCallback((ans: Record<string, unknown>) => {
    void handleSubmitRef.current(ans);
  }, []);

  const startGameRef = useRef(startGame);
  useEffect(() => {
    startGameRef.current = startGame;
  }, [startGame]);
  const activeGameTypeRef = useRef<string | null>(null);
  useEffect(() => {
    activeGameTypeRef.current = activeSession?.game_type ?? null;
  }, [activeSession?.game_type]);
  const stableOnReplay = useCallback(() => {
    const gameType = activeGameTypeRef.current;
    if (gameType) void startGameRef.current(gameType);
  }, []);

  const handleBackToPicker = useCallback(() => {
    requestSeqRef.current += 1;
    setActiveSession(null);
    setLaunchingType(null);
    setGameError(null);
    setSubmitting(false);
    setSubmitExpired(false);
    setLastScore(null);
    setPendingAnswer(null);
    if (gamesRef.current.length === 0) {
      void loadCatalog(openEpochRef.current);
    }
  }, [loadCatalog]);

  const featuredGames = useMemo(() => games.filter((g) => g.featured), [games]);
  const classicGames = useMemo(() => games.filter((g) => !g.featured), [games]);

  const recordMap = useMemo(() => {
    const map = new Map<string, MiniGameRecord>();
    for (const item of records) {
      map.set(item.game_type, item);
    }
    return map;
  }, [records]);

  if (!open) return null;

  const renderStoryBanner = (variant: "host" | "picker") => {
    if (storyStatus.failed) {
      return (
        <div
          className={`wmg-story-banner is-error is-${variant}`}
          role="alert"
          aria-live="assertive"
        >
          <div className="wmg-story-banner-copy">
            <span className="wmg-story-badge is-error">准备中断</span>
            <span className="wmg-story-text">返回故事页面后，可以继续处理这次准备任务。</span>
          </div>
          <button
            type="button"
            className="wmg-story-banner-btn is-error"
            onClick={onClose}
          >
            返回处理 →
          </button>
        </div>
      );
    }

    if (storyStatus.ready) {
      return (
        <div
          className={`wmg-story-banner is-ready is-${variant}`}
          role="status"
          aria-live="polite"
        >
          <div className="wmg-story-banner-copy">
            <span className="wmg-story-badge is-ready">✦ 第一幕已准备好</span>
            <span className="wmg-story-text">你可以继续玩，也可以现在开始阅读。</span>
          </div>
          <button
            type="button"
            className="wmg-story-banner-btn is-ready"
            onClick={handleExit}
          >
            开始阅读 →
          </button>
        </div>
      );
    }

    return (
      <div
        className={`wmg-story-banner is-generating is-${variant}`}
        role="status"
        aria-live="polite"
      >
        <div className="wmg-story-banner-copy">
          <span className="wmg-story-badge is-generating">
            <span className="wmg-pulse-dot" aria-hidden="true" />
            <span>正在准备</span>
          </span>
          <span className="wmg-story-text">正在为你准备第一幕。小游戏独立运行，不会影响故事进度。</span>
        </div>
      </div>
    );
  };

  // 全屏游戏舞台：复用现有 MiniGameHost（使用紧凑的等待模式顶部栏与宣纸青绿皮肤）
  if (activeSession) {
    const scoreSuffix = lastScore !== null ? `（得分 ${lastScore}）` : "";
    const resultMessageOverride = {
      passed: storyStatus.ready
        ? `挑战成功${scoreSuffix}！成绩已记录，你可以开始阅读第一幕。`
        : `挑战成功${scoreSuffix}！成绩已记录，故事仍在准备中。`,
      failed: storyStatus.ready
        ? "本局未通过，不影响故事。第一幕已经准备好，可以开始阅读。"
        : "本局未通过，不影响故事准备，可以再试一局。",
    };

    const errorRecoveryActions = gameError ? (
      <>
        {!submitExpired && pendingAnswer ? (
          <button
            type="button"
            className="minigame-secondary"
            disabled={submitting}
            onClick={() => void handleSubmit(pendingAnswer)}
          >
            重试提交成绩
          </button>
        ) : null}
        <button
          type="button"
          className="minigame-secondary"
          disabled={Boolean(launchingType)}
          onClick={() => void startGame(activeSession.game_type)}
        >
          重开一局
        </button>
        <button
          type="button"
          className="minigame-primary"
          onClick={handleExit}
        >
          {storyStatus.ready ? "开始阅读 →" : "返回等待界面"}
        </button>
      </>
    ) : null;

    const extraResultAction = activeSession.status === "committed" ? (
      <button
        type="button"
        className="minigame-secondary"
        disabled={Boolean(launchingType) || submitting}
        onClick={() => {
          minigameSfx.playBackspace();
          handleBackToPicker();
        }}
      >
        换一款游戏
      </button>
    ) : null;

    const switchGameBtn = !submitting ? (
      <button
        type="button"
        className="mg-switch-btn"
        onClick={() => {
          minigameSfx.playBackspace();
          handleBackToPicker();
        }}
      >
        换游戏
      </button>
    ) : null;

    return (
      <MiniGameHost
        variant="waiting"
        session={activeSession}
        displayTitle={cleanGameTitle(activeSession.title)}
        busy={submitting || Boolean(launchingType)}
        error={gameError}
        continueLabel={storyStatus.ready ? "开始阅读 →" : "返回等待界面"}
        genre={null}
        backgroundUrl={null}
        storyContext={null}
        backLabel={storyStatus.ready ? "← 开始阅读" : "← 返回"}
        backAlwaysEnabled
        replayLabel="再玩一局"
        headerExtraAction={switchGameBtn}
        statusBanner={renderStoryBanner("host")}
        resultMessageOverride={resultMessageOverride}
        extraResultAction={extraResultAction}
        errorAction={errorRecoveryActions}
        onBack={handleExit}
        onReplay={stableOnReplay}
        onSubmit={stableOnSubmit}
        onContinue={handleExit}
      />
    );
  }

  // 全屏游戏选择廊（宣纸青绿浅色水彩底，手机首屏直出游戏卡片）
  const renderGameCard = (game: MiniGameCatalogItem) => {
    const rec = recordMap.get(game.type);
    const isLaunching = launchingType === game.type;
    return (
      <article className="wmg-game-card" key={game.type}>
        <div className="wmg-game-card-head">
          <span className={`wmg-game-cat ${game.featured ? "is-featured" : ""}`}>
            {game.category}
          </span>
          <span className="wmg-game-time">约 {game.estimated_seconds} 秒</span>
        </div>
        <h3 className="wmg-game-title">{game.title}</h3>
        <p className="wmg-game-summary">{game.summary}</p>
        <div className="wmg-game-card-foot">
          <span className="wmg-game-record">
            {rec
              ? `玩过 ${rec.play_count} 次 · 通关 ${rec.pass_count} 次${rec.best_score !== null ? ` · 最高 ${rec.best_score}` : ""}`
              : "随时可退出"}
          </span>
          <button
            type="button"
            className="wmg-play-btn"
            disabled={Boolean(launchingType)}
            onClick={() => void startGame(game.type)}
          >
            {isLaunching ? "进入中…" : "开始玩 →"}
          </button>
        </div>
      </article>
    );
  };

  return (
    <div
      className="wmg-overlay"
      role="dialog"
      aria-modal="true"
      aria-labelledby="wmg-picker-title"
    >
      <div className="wmg-backdrop" aria-hidden="true" />
      <div className="wmg-shell">
        <header className="wmg-topbar">
          <button
            type="button"
            className="wmg-back-btn"
            onClick={handleExit}
          >
            {storyStatus.ready ? "← 开始阅读" : "← 返回"}
          </button>
          <button
            type="button"
            className="wmg-random-btn"
            disabled={Boolean(launchingType)}
            onClick={() => void startGame("random")}
          >
            <span aria-hidden="true">🎲</span>
            <span>{launchingType === "random" ? "抽选中…" : "随机来一局"}</span>
          </button>
        </header>

        {renderStoryBanner("picker")}

        <section className="wmg-picker-head">
          <h2 id="wmg-picker-title" className="wmg-picker-title">
            边等边玩 · 选一款小游戏
          </h2>
          <p className="wmg-picker-desc">
            小游戏独立运行，退出后可继续等待故事准备完成。成绩只记录在小游戏里，不会改变故事走向。
          </p>
        </section>

        {pickerError ? (
          <div className="wmg-inline-alert" role="alert">
            <span>{pickerError}</span>
            <button
              type="button"
              className="wmg-inline-retry"
              onClick={() => void startGame("random")}
              disabled={Boolean(launchingType)}
            >
              再试随机开局
            </button>
          </div>
        ) : null}

        {catalogError ? (
          <div className="wmg-inline-alert" role="alert">
            <span>{catalogError}</span>
            <button
              type="button"
              className="wmg-inline-retry"
              onClick={() => void loadCatalog(openEpochRef.current)}
              disabled={catalogLoading}
            >
              重新加载
            </button>
          </div>
        ) : null}

        {launchingType && !activeSession ? (
          <div className="wmg-loading-card" role="status" aria-live="polite">
            <span className="v2-gate-dots" aria-hidden="true">
              <i />
              <i />
              <i />
            </span>
            <span>正在进入小游戏…</span>
          </div>
        ) : null}

        {catalogLoading && games.length === 0 ? (
          <div className="wmg-loading-card" role="status">
            正在加载小游戏列表…
          </div>
        ) : (
          <>
            {featuredGames.length > 0 ? (
              <section className="wmg-section" aria-label="热门精选小游戏">
                <div className="wmg-section-head">
                  <h3>热门精选（{featuredGames.length} 款）</h3>
                  <span>互动节奏快</span>
                </div>
                <div className="wmg-grid">{featuredGames.map(renderGameCard)}</div>
              </section>
            ) : null}

            {classicGames.length > 0 ? (
              <section className="wmg-section" aria-label="轻松益智小游戏">
                <div className="wmg-section-head">
                  <h3>轻松益智（{classicGames.length} 款）</h3>
                  <span>轻巧解谜</span>
                </div>
                <div className="wmg-grid">{classicGames.map(renderGameCard)}</div>
              </section>
            ) : null}
          </>
        )}
      </div>
    </div>
  );
});
