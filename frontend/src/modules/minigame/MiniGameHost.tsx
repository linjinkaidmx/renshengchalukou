import { useCallback, useEffect, useId, useRef, useState, type ComponentType, type ReactNode } from "react";
import type { MiniGameSession } from "../../shared/types";
import { bgmPlayer, popMinigameBgm, pushMinigameBgm } from "../music/bgmPlayer";
import { VolumeControls } from "../music/VolumeControls";
import { BulletDodgeGame } from "./BulletDodgeGame";
import { ClueLockGame } from "./ClueLockGame";
import { CrossroadRouteGame } from "./CrossroadRouteGame";
import { DinoRunnerGame } from "./DinoRunnerGame";
import { EvidenceDeskGame } from "./EvidenceDeskGame";
import { GoldGrappleGame } from "./GoldGrappleGame";
import { MemorySequenceGame } from "./MemorySequenceGame";
import { MinefieldScanGame } from "./MinefieldScanGame";
import { RhythmLanesGame } from "./RhythmLanesGame";
import { StealthSlideGame } from "./StealthSlideGame";
import { StroopCalmGame } from "./StroopCalmGame";
import { TimingStrikeGame } from "./TimingStrikeGame";
import { minigameSfx } from "./minigameAudio";
import { getMinigameTheme, resolveMinigameBackground } from "./minigameThemes";
import "./minigame.css";

interface MiniGameHostProps {
  session: MiniGameSession;
  busy?: boolean;
  error?: string | null;
  variant?: "story" | "waiting";
  displayTitle?: string;
  eyebrow?: string;
  continueLabel?: string;
  backgroundUrl?: string | null;
  genre?: string | null;
  storyContext?: string | null;
  contextPrefix?: string;
  backLabel?: string;
  backAlwaysEnabled?: boolean;
  replayLabel?: string;
  headerExtraAction?: ReactNode;
  statusBanner?: ReactNode;
  resultMessageOverride?: { passed?: string; failed?: string };
  extraResultAction?: ReactNode;
  errorAction?: ReactNode;
  onBack?: () => void;
  onReplay?: () => void;
  onSubmit: (answer: Record<string, unknown>) => void;
  onContinue: () => void;
}

type GameComponentProps = {
  sessionId: string;
  challenge: Record<string, unknown>;
  busy?: boolean;
  onSubmit: (answer: Record<string, unknown>) => void;
};

const EMPTY_CHALLENGE: Record<string, unknown> = {};

const GAME_COMPONENTS: Record<string, ComponentType<GameComponentProps>> = {
  evidence_desk: EvidenceDeskGame,
  dino_runner: DinoRunnerGame,
  bullet_dodge: BulletDodgeGame,
  gold_grapple: GoldGrappleGame,
  stealth_slide: StealthSlideGame,
  rhythm_lanes: RhythmLanesGame,
  memory_sequence: MemorySequenceGame,
  timing_strike: TimingStrikeGame,
  minefield_scan: MinefieldScanGame,
  stroop_calm: StroopCalmGame,
  clue_lock: ClueLockGame,
  crossroad_route: CrossroadRouteGame,
};

const DEFAULT_RESULT_COPY = {
  passed: "你守住了这次关键节点，故事将沿着原本选择的方向继续。",
  failed: "这一次没能过关，故事将进入预先安排的备用分支。",
};

const RESULT_COPY: Record<string, { passed: string; failed: string }> = {
  evidence_desk: {
    passed: "你识破了所有纸面漏洞并果断落章，故事将沿着原本选择的方向继续。",
    failed: "部分证物核查出现偏差或超时，故事将切入预先安排的备用分支。",
  },
  dino_runner: {
    passed: "你一路跨越障碍全速冲线，稳稳抢占了先机。",
    failed: "路上被障碍拖住了脚步，故事将转入预先安排的备用分支。",
  },
  bullet_dodge: {
    passed: "你在密集压迫中稳住了心志并成功突围，顺利推进原本路线。",
    failed: "防线终究被冲击打穿，故事将转入预先安排的备用分支。",
  },
  gold_grapple: {
    passed: "关键证物已被悉数打捞到手，你抢在期限前拿到了筹码。",
    failed: "打捞估值未能达标，时间耗尽迫使你走上备用分支。",
  },
  stealth_slide: {
    passed: "你精准拿到门禁卡并悄无声息地滑出封锁线，顺利突破重围。",
    failed: "潜行路线出现失误未能撤离，故事将转入预先安排的备用分支。",
  },
  rhythm_lanes: {
    passed: "节拍全程精准咬合，你把最关键的爆发时刻稳稳收入囊中。",
    failed: "几处节拍出现偏差，能量未达标，故事将转入备用分支。",
  },
  memory_sequence: {
    passed: "你守住了这组线索，故事将沿着原本选择的方向继续。",
    failed: "线索没有记全，故事将进入预先安排的备用分支。",
  },
  timing_strike: {
    passed: "你精准抓住了最佳时机，顺利按原计划切入后续选择。",
    failed: "节拍稍有偏差，局面迫使你转入备用分支。",
  },
  minefield_scan: {
    passed: "你识破了所有暗雷隐患，避开陷阱继续推进当前路线。",
    failed: "暗雷位置未能完全排查，故事将转入备用分支。",
  },
  stroop_calm: {
    passed: "你在干扰下稳住了心态，得以沿原定选择坚定前行。",
    failed: "节奏被干扰打乱，故事将切入较为稳妥的备用分支。",
  },
  clue_lock: {
    passed: "密码锁应声解开，隐藏的道路为你敞开。",
    failed: "密码未能解开，故事将沿着备用分支继续发展。",
  },
  crossroad_route: {
    passed: "眼前的岔路已彻底打通，你顺利走向既定破局方向。",
    failed: "通路尚未接通，故事将切入预先安排的备用分支。",
  },
};

function MinigameVolumeMenu({ compact }: { compact: boolean }) {
  const [open, setOpen] = useState(false);
  const panelId = useId();
  const trigger = useRef<HTMLButtonElement>(null);
  const panel = useRef<HTMLElement>(null);

  function dismiss() {
    setOpen(false);
    trigger.current?.focus({ preventScroll: true });
  }

  useEffect(() => {
    if (!open) return;
    panel.current?.querySelector("input")?.focus({ preventScroll: true });
    const escape = (event: KeyboardEvent) => {
      if (event.key !== "Escape") return;
      event.preventDefault();
      event.stopImmediatePropagation();
      dismiss();
    };
    window.addEventListener("keydown", escape, true);
    return () => window.removeEventListener("keydown", escape, true);
  }, [open]);

  return (
    <div
      className="mg-volume-menu"
      onKeyDown={(event) => event.stopPropagation()}
      onKeyUp={(event) => event.stopPropagation()}
      onBlur={(event) => {
        if (event.relatedTarget && !event.currentTarget.contains(event.relatedTarget)) setOpen(false);
      }}
    >
      <button
        ref={trigger}
        type="button"
        className={`mg-audio-btn mg-volume-trigger${compact ? " is-compact" : ""}`}
        aria-label="调节音量"
        aria-expanded={open}
        aria-controls={panelId}
        onClick={() => setOpen((shown) => !shown)}
      >音量</button>
      {open && (
        <div
          className="mg-volume-dismiss"
          aria-hidden="true"
          onPointerDown={(event) => event.preventDefault()}
          onClick={dismiss}
        />
      )}
      <section
        ref={panel}
        id={panelId}
        className="mg-volume-panel"
        aria-label="小游戏音量"
        inert={!open}
        aria-hidden={!open}
        tabIndex={-1}
      >
        <VolumeControls includeVoice={false} effects={minigameSfx.volume} onEffectsPreview={() => minigameSfx.playConfirm()} />
      </section>
    </div>
  );
}

export function MiniGameHost({
  session,
  busy = false,
  error,
  variant = "story",
  displayTitle,
  eyebrow = "关键选择 · 过场挑战",
  continueLabel = "继续故事",
  backgroundUrl,
  genre,
  storyContext,
  contextPrefix = "当前抉择：",
  backLabel = "← 返回",
  backAlwaysEnabled = false,
  replayLabel = "换一题再试",
  headerExtraAction,
  statusBanner,
  resultMessageOverride,
  extraResultAction,
  errorAction,
  onBack,
  onReplay,
  onSubmit,
  onContinue,
}: MiniGameHostProps) {
  const isWaiting = variant === "waiting";
  const resolvedTitle = displayTitle?.trim() || session.title;
  const Game = GAME_COMPONENTS[session.game_type];
  const challenge = (session.challenge_payload ?? EMPTY_CHALLENGE) as Record<string, unknown>;
  const onSubmitRef = useRef(onSubmit);
  useEffect(() => {
    onSubmitRef.current = onSubmit;
  }, [onSubmit]);
  const stableOnSubmit = useCallback((answer: Record<string, unknown>) => {
    onSubmitRef.current(answer);
  }, []);
  const committed = session.status === "committed";
  const hasResult = committed || session.status === "passed" || session.status === "failed";
  const isPassed =
    session.result === "passed" || (session.result == null && session.status === "passed");
  const baseResultCopy = RESULT_COPY[session.game_type] ?? DEFAULT_RESULT_COPY;
  const resultCopy = {
    passed: resultMessageOverride?.passed ?? baseResultCopy.passed,
    failed: resultMessageOverride?.failed ?? baseResultCopy.failed,
  };

  const theme = getMinigameTheme(session.game_type);
  const resolvedBgUrl = resolveMinigameBackground({
    backgroundUrl,
    genre,
    gameType: session.game_type,
    contextHint: storyContext || session.title,
  });

  const [bgmMuted, setBgmMuted] = useState(() => bgmPlayer.isMuted());
  const [sfxMuted, setSfxMuted] = useState(() => minigameSfx.isMuted());
  const resultSoundKeyRef = useRef<string>("");

  useEffect(() => {
    const unsubBgm = bgmPlayer.onMuteChange(() => setBgmMuted(bgmPlayer.isMuted()));
    const unsubSfx = minigameSfx.onMuteChange(() => setSfxMuted(minigameSfx.isMuted()));
    return () => {
      unsubBgm();
      unsubSfx();
    };
  }, []);

  // 进入小游戏即平滑切入专属背景乐，退出舞台时恢复原剧情配乐
  useEffect(() => {
    pushMinigameBgm(theme.bgm);
    return () => {
      popMinigameBgm();
    };
  }, [theme]);

  // 结算时刻播放胜负音效
  useEffect(() => {
    if (!hasResult) return;
    const key = `${session.session_id}:${isPassed ? "passed" : "failed"}`;
    if (resultSoundKeyRef.current === key) return;
    resultSoundKeyRef.current = key;
    minigameSfx.playResult(isPassed);
  }, [hasResult, isPassed, session.session_id]);

  useEffect(() => {
    if (!committed || busy) return;
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key === "Escape") {
        event.preventDefault();
        minigameSfx.playConfirm();
        onContinue();
      }
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [committed, busy, onContinue]);

  return (
    <div
      className={`minigame-overlay mg-fullscreen ${theme.themeClass}${isWaiting ? " is-waiting-mode" : ""}`}
      role="presentation"
      onPointerDown={() => bgmPlayer.activate()}
    >
      <div
        className="mg-stage-bg"
        aria-hidden="true"
        style={{ backgroundImage: `url("${resolvedBgUrl}")` }}
      />
      <div className="mg-stage-vignette" aria-hidden="true" />

      <section
        className="minigame-dialog mg-stage-shell"
        role="dialog"
        aria-modal="true"
        aria-labelledby="minigame-title"
      >
        {isWaiting ? (
          <header className="mg-waiting-hud">
            <div className="mg-waiting-hud-left">
              {onBack ? (
                <button
                  type="button"
                  className="mg-back-btn is-compact"
                  disabled={!backAlwaysEnabled && busy}
                  onClick={() => {
                    minigameSfx.playBackspace();
                    onBack();
                  }}
                >
                  {backLabel}
                </button>
              ) : null}
              <h2 id="minigame-title" className="mg-waiting-title">
                {resolvedTitle}
              </h2>
            </div>

            <div className="mg-waiting-hud-right" aria-label="游戏快捷控制">
              {headerExtraAction}
              <MinigameVolumeMenu compact />
              <button
                type="button"
                className={`mg-audio-btn is-compact ${bgmMuted ? "is-muted" : ""}`}
                aria-pressed={!bgmMuted}
                aria-label={bgmMuted ? "配乐已关，点击开启" : "配乐开，点击关闭"}
                onClick={() => bgmPlayer.toggleMute()}
              >
                <span aria-hidden="true">{bgmMuted ? "🔇" : "🎵"}</span>
                <span className="mg-audio-text">{bgmMuted ? "配乐关" : "配乐"}</span>
              </button>
              <button
                type="button"
                className={`mg-audio-btn is-compact ${sfxMuted ? "is-muted" : ""}`}
                aria-pressed={!sfxMuted}
                aria-label={sfxMuted ? "音效已关，点击开启" : "音效开，点击关闭"}
                onClick={() => minigameSfx.toggleMute()}
              >
                <span aria-hidden="true">{sfxMuted ? "🔕" : "🔊"}</span>
                <span className="mg-audio-text">{sfxMuted ? "音效关" : "音效"}</span>
              </button>
            </div>
          </header>
        ) : (
          <header className="mg-hud-bar">
            <div className="minigame-dialog-header">
              <div className="mg-hud-tags">
                <span className="mg-editorial-mark" aria-hidden="true" />
                {onBack ? (
                  <button
                    type="button"
                    className="mg-back-btn"
                    disabled={!backAlwaysEnabled && busy}
                    onClick={() => {
                      minigameSfx.playBackspace();
                      onBack();
                    }}
                  >
                    {backLabel}
                  </button>
                ) : null}
                <span className="minigame-eyebrow">{eyebrow}</span>
                <span className="mg-hud-category">{theme.categoryLabel}</span>
              </div>
              <h2 id="minigame-title">{resolvedTitle}</h2>
              {storyContext ? (
                <p className="mg-hud-context">{contextPrefix}{storyContext}</p>
              ) : null}
            </div>

            <div className="mg-hud-audio" aria-label="音频控制">
              <MinigameVolumeMenu compact={false} />
              <button
                type="button"
                className={`mg-audio-btn ${bgmMuted ? "is-muted" : ""}`}
                aria-pressed={!bgmMuted}
                onClick={() => bgmPlayer.toggleMute()}
              >
                <span aria-hidden="true">{bgmMuted ? "🔇" : "🎵"}</span>
                <span>{bgmMuted ? "配乐已关" : "配乐开"}</span>
              </button>
              <button
                type="button"
                className={`mg-audio-btn ${sfxMuted ? "is-muted" : ""}`}
                aria-pressed={!sfxMuted}
                onClick={() => minigameSfx.toggleMute()}
              >
                <span aria-hidden="true">{sfxMuted ? "🔕" : "🔊"}</span>
                <span>{sfxMuted ? "音效已关" : "音效开"}</span>
              </button>
            </div>
          </header>
        )}

        {statusBanner ? <div className="mg-host-status-slot">{statusBanner}</div> : null}

        <div className="mg-stage-arena">
          {hasResult ? (
            <div className={"minigame-result mg-result-board " + (isPassed ? "is-passed" : "is-failed")}>
              {!isWaiting ? <span className="mg-editorial-cross" aria-hidden="true" /> : null}
              <span className="mg-result-seal" aria-hidden="true">
                {isWaiting ? (isPassed ? "挑战通过" : "再接再厉") : isPassed ? "CLEAR" : "RETRY"}
              </span>
              <strong>{isPassed ? "挑战成功" : "挑战未通过"}</strong>
              <p>{isPassed ? resultCopy.passed : resultCopy.failed}</p>
              <div className="minigame-actions">
                {committed && onReplay ? (
                  <button
                    className="minigame-secondary"
                    type="button"
                    disabled={busy}
                    onClick={() => {
                      minigameSfx.playReset();
                      onReplay();
                    }}
                  >
                    {replayLabel}
                  </button>
                ) : null}
                {extraResultAction}
                <button
                  className="minigame-primary"
                  type="button"
                  disabled={busy}
                  onClick={() => {
                    minigameSfx.playConfirm();
                    onContinue();
                  }}
                >
                  {committed
                    ? continueLabel
                    : busy
                      ? "正在推演后续剧情…"
                      : "重新生成后续剧情"}
                </button>
              </div>
            </div>
          ) : Game ? (
            <div className="mg-board-surface">
              {!isWaiting ? <span className="mg-editorial-cross" aria-hidden="true" /> : null}
              <Game
                key={session.session_id}
                sessionId={session.session_id}
                challenge={challenge}
                busy={busy}
                onSubmit={stableOnSubmit}
              />
            </div>
          ) : (
            <div className="minigame-result mg-result-board is-failed">
              <strong>暂不支持此小游戏</strong>
              <p>这个挑战类型尚未加载，故事不会被卡住。</p>
              <button className="minigame-primary" type="button" onClick={onContinue}>
                返回故事
              </button>
            </div>
          )}

          {error ? (
            <div className="mg-error-box" role="alert">
              <p className="minigame-error">{error}</p>
              {errorAction ? <div className="mg-error-actions">{errorAction}</div> : null}
            </div>
          ) : null}
        </div>
      </section>
    </div>
  );
}
