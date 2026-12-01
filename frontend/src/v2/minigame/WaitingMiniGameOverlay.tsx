import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { v2Api } from "../api";
import { ClassicalPlaqueBadge, GoldenBrushSwoosh } from "../components/GateDecorations";
import type { MiniGameCatalogItem, MiniGameRecord, MiniGameSession } from "../types";
import { MiniGameHost } from "./MiniGameHost";
import { minigameSfx } from "./minigameAudio";
import "./minigame.css";
import "./waiting-minigame.css";

export interface WaitingStoryStatus {
  /** 第一幕正文与首屏视觉均已就绪，退出后可直接进入阅读 */
  ready: boolean;
  /** 第一幕正文已就绪（背景图或立绘可能仍在加载） */
  actReady?: boolean;
  stage?: string | null;
  progressPct?: number | null;
  message?: string | null;
  error?: string | null;
}

export interface WaitingMiniGameOverlayProps {
  open: boolean;
  initialMode?: "picker" | "random";
  genre?: string | null;
  storyTitle?: string | null;
  storyStatus: WaitingStoryStatus;
  onClose: () => void;
  onEnterStoryNow?: () => void;
}

function isSessionExpiredError(message: string): boolean {
  return /MINIGAME_SESSION_EXPIRED|MINIGAME_PREVIEW_NOT_FOUND|已过期|已失效|未找到|404|409/i.test(message);
}

/**
 * 故事生成等待期间的全屏沉浸式小游戏覆盖层：
 * - 始终挂载于等待页面之上，不跳转路由、不卸载原等待页、绝不中断后台 SSE 生成任务；
 * - 仅调用独立的试玩与记录接口（catalog / preview/start / preview/submit / records），
 *   与故事分支、因果账本、人物关系、当前节点完全隔离；
 * - 实时感知后台 AI 生成状态：生成中显示轻量进度条，生成完成时不强行打断游玩，
 *   而是给出「第一幕已准备完成」提示，用户退出小游戏后直接进入第一幕。
 */
export function WaitingMiniGameOverlay({
  open,
  initialMode = "picker",
  genre,
  storyTitle,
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
    } catch (err: unknown) {
      if (openEpochRef.current !== epoch) return;
      const msg = err instanceof Error ? err.message : String(err || "目录加载失败");
      setCatalogError(`小游戏目录暂时无法加载（${msg}），后台故事生成不受影响。`);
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
    } catch (err: unknown) {
      if (openEpochRef.current !== epoch || requestSeqRef.current !== seq) return;
      const msg = err instanceof Error ? err.message : String(err || "启动失败");
      const friendly = `小游戏暂时启动失败（${msg}），不影响正在生成的故事，你可以重试或换一款。`;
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
          setGameError("本局小游戏会话已过期，成绩未能记录（不影响正在生成的故事）。你可以重开一局或直接返回。");
        } else {
          setSubmitExpired(false);
          setGameError(`本局成绩提交失败（${msg}），不影响正在生成的故事。你可以重试提交、重开一局或直接返回。`);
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

  const pct =
    typeof storyStatus.progressPct === "number" && Number.isFinite(storyStatus.progressPct) && storyStatus.progressPct > 0
      ? Math.max(8, Math.min(99, Math.round(storyStatus.progressPct)))
      : null;
  const pickerTopbarNote = storyStatus.error
    ? "故事生成遇到问题 · 请返回处理"
    : storyStatus.ready
      ? "第一幕已准备就绪 · 可随时进入"
      : "后台 AI 持续生成中 · 游玩不影响剧情与账本";

  const renderStoryBanner = (variant: "host" | "picker") => {
    if (storyStatus.error) {
      return (
        <div
          className={`wmg-story-banner is-error is-${variant}`}
          role="alert"
          aria-live="assertive"
        >
          <div className="wmg-story-banner-copy">
            <span className="wmg-story-badge is-error">生成异常</span>
            <span className="wmg-story-text">
              后台故事连接出现异常：{storyStatus.error}
            </span>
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
            <span className="wmg-story-badge is-ready">✦ 第一幕已就绪</span>
            <span className="wmg-story-text">
              故事已经准备完成，可继续玩完本局，退出小游戏后将直接进入第一幕。
            </span>
          </div>
          <button
            type="button"
            className="wmg-story-banner-btn is-ready"
            onClick={handleExit}
          >
            进入第一幕 →
          </button>
        </div>
      );
    }

    const statusCopy = storyStatus.actReady
      ? "第一幕正文已就绪，正在加载场景与人物画面…"
      : storyStatus.message || "AI 正在后台为你生成第一幕故事…";

    return (
      <div
        className={`wmg-story-banner is-generating is-${variant}`}
        role="status"
        aria-live="polite"
      >
        <div className="wmg-story-banner-copy">
          <span className="wmg-story-badge is-generating">
            <span className="wmg-pulse-dot" aria-hidden="true" />
            <span>后台生成中{pct !== null ? ` · ${pct}%` : ""}</span>
          </span>
          <span className="wmg-story-text">{statusCopy}</span>
        </div>
        {variant === "host" && !submitting ? (
          <button
            type="button"
            className="wmg-story-banner-btn is-subtle"
            onClick={() => {
              minigameSfx.playBackspace();
              handleBackToPicker();
            }}
          >
            换一款游戏
          </button>
        ) : null}
      </div>
    );
  };

  // 全屏游戏舞台：直接复用现有 MiniGameHost（完整保留动画、音效、配乐与背景）
  if (activeSession) {
    const scoreSuffix = lastScore !== null ? `（得分 ${lastScore}）` : "";
    const resultMessageOverride = {
      passed: storyStatus.ready
        ? `本局挑战成功${scoreSuffix}！成绩已记入档案，第一幕故事已准备完成，退出即可直接进入阅读。`
        : `本局挑战成功${scoreSuffix}！成绩已记入小游戏档案，完全不影响当前故事剧情与因果账本。`,
      failed: storyStatus.ready
        ? "本局未通过，仅作等待热身，不影响任何剧情——第一幕故事已准备完成，退出即可直接进入阅读。"
        : "本局未通过，仅作等待热身，完全不影响第一幕故事生成与剧情分支。",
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
          {storyStatus.ready ? "进入第一幕 →" : "返回等待界面"}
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

    return (
      <MiniGameHost
        session={activeSession}
        busy={submitting || Boolean(launchingType)}
        error={gameError}
        eyebrow="等待第一幕 · 休闲游艺"
        continueLabel={storyStatus.ready ? "进入第一幕 →" : "返回等待界面"}
        genre={genre}
        storyContext={
          storyTitle
            ? `后台正在编织「${storyTitle}」，本局游玩与故事剧情完全隔离`
            : "后台正在持续生成第一幕，本局游玩与故事剧情完全隔离"
        }
        contextPrefix=""
        backLabel={storyStatus.ready ? "← 进入第一幕" : "← 返回等待界面"}
        backAlwaysEnabled
        replayLabel="再玩一局"
        statusBanner={renderStoryBanner("host")}
        resultMessageOverride={resultMessageOverride}
        extraResultAction={extraResultAction}
        errorAction={errorRecoveryActions}
        onBack={handleExit}
        onReplay={() => void startGame(activeSession.game_type)}
        onSubmit={(ans) => void handleSubmit(ans)}
        onContinue={handleExit}
      />
    );
  }

  // 全屏游戏选择廊（沿用人生岔路口宣纸青绿 · 墨玉鎏金视觉体系）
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
        {game.inspiration ? (
          <p className="wmg-game-inspiration">{game.inspiration}</p>
        ) : null}
        <p className="wmg-game-summary">{game.summary}</p>
        <div className="wmg-game-card-foot">
          <span className="wmg-game-record">
            {rec
              ? `玩过 ${rec.play_count} 次 · 通关 ${rec.pass_count} 次${rec.best_score !== null ? ` · 最高 ${rec.best_score}` : ""}`
              : "独立成绩记录"}
          </span>
          <button
            type="button"
            className="wmg-play-btn"
            disabled={Boolean(launchingType)}
            onClick={() => void startGame(game.type)}
          >
            {isLaunching ? "正在开局…" : "开始游玩 →"}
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
            {storyStatus.ready ? "← 进入第一幕" : "← 返回等待界面"}
          </button>
          <span className="wmg-topbar-note">
            {pickerTopbarNote}
          </span>
        </header>

        {renderStoryBanner("picker")}

        <section className="wmg-hero-card">
          <span className="v2-gate-corner v2-gate-corner--tl" aria-hidden="true" />
          <span className="v2-gate-corner v2-gate-corner--tr" aria-hidden="true" />
          <span className="v2-gate-corner v2-gate-corner--bl" aria-hidden="true" />
          <span className="v2-gate-corner v2-gate-corner--br" aria-hidden="true" />

          <ClassicalPlaqueBadge text="候幕 · 游艺一局" accent={storyStatus.ready} />
          <h2 id="wmg-picker-title" className="wmg-hero-title">
            等第一幕落笔时，先玩一局小游戏
          </h2>
          <GoldenBrushSwoosh gradientId="wmgPickerSwooshGrad" />
          <p className="wmg-hero-desc">
            从现役 {games.length || 8} 款小游戏中任选一款，或直接随机开局。生成完成后会即时提醒，随时退出即可进入第一幕。
          </p>

          <div className="wmg-hero-actions">
            <button
              type="button"
              className="wmg-random-btn"
              disabled={Boolean(launchingType)}
              onClick={() => void startGame("random")}
            >
              <span aria-hidden="true">🎲</span>
              <span>{launchingType === "random" ? "正在随机抽选开局…" : "随机来一局"}</span>
            </button>
            <button
              type="button"
              className="wmg-return-secondary"
              onClick={handleExit}
            >
              {storyStatus.ready ? "直接进入第一幕 →" : "先回等待界面看进度"}
            </button>
          </div>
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
              重新加载目录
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
            <span>正在为你部署全屏小游戏舞台…</span>
          </div>
        ) : null}

        {catalogLoading && games.length === 0 ? (
          <div className="wmg-loading-card" role="status">
            正在读取正式小游戏目录…
          </div>
        ) : (
          <>
            {featuredGames.length > 0 ? (
              <section className="wmg-section" aria-label="旗舰推荐小游戏">
                <div className="wmg-section-head">
                  <h3>✦ 旗舰推荐（{featuredGames.length} 款）</h3>
                  <span>高互动节奏 · 随时可进可退</span>
                </div>
                <div className="wmg-grid">{featuredGames.map(renderGameCard)}</div>
              </section>
            ) : null}

            {classicGames.length > 0 ? (
              <section className="wmg-section" aria-label="经典益智小游戏">
                <div className="wmg-section-head">
                  <h3>✦ 经典益智（{classicGames.length} 款）</h3>
                  <span>轻巧解谜 · 舒缓等幕</span>
                </div>
                <div className="wmg-grid">{classicGames.map(renderGameCard)}</div>
              </section>
            ) : null}
          </>
        )}
      </div>
    </div>
  );
}
