// 重走来时路：零 LLM 调用按当年原路从第 1 幕重放至结局；每幕展示完整选项，仅锁定允许点击当年所选。

import { useEffect, useMemo, useRef, useState } from "react";
import { useNavigate, useParams } from "react-router-dom";
import { formatReadingParagraphs, paginateNarrative } from "../../shared/paginateNarrative";
import { v2Api } from "../api";
import { resolveDialogThemeForRun } from "../components/dialogThemes";
import { GalStage, type GalStageControls } from "../components/GalStage";
import { syncGalFontScale } from "../components/galFontScale";
import { hideBrokenImg } from "../components/imgFallback";
import { SharePosterModal } from "../components/SharePosterModal";
import { StoryControls } from "../components/StoryControls";
import { StoryRecovery } from "../components/StoryRecovery";
import { StorySettings } from "../components/StorySettings";
import { useV2Genres } from "../genres";
import { updateBgmFromNode } from "../music/bgmPlayer";
import type { BranchHistoryItem, Choice, StoryRun } from "../types";
import { resolveSceneBgUrls } from "./StoryPage";
import { VoicePlayer } from "../voice/VoicePlayer";
import { createVoiceProvider } from "../voice/voiceProviderFactory";
import "./ReplayJourneyPage.css";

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

function ReplayVisualBanner({
  visual,
  fallbackBgUrl,
}: {
  visual: BranchHistoryItem["visual"];
  fallbackBgUrl: string;
}) {
  const rawBg =
    visual?.background?.url && !visual.background.url.startsWith("placeholder://")
      ? visual.background.url
      : null;
  const bg = rawBg || fallbackBgUrl;
  const portraits = (visual?.portraits ?? [])
    .filter((p) => p.url && !p.url.startsWith("placeholder://") && (p.status ?? "ready") !== "failed")
    .slice(0, 2);
  if (!bg && portraits.length === 0) return null;
  return (
    <div className="v2-visual-stage rj-visual-stage" aria-hidden="true">
      {bg && (
        <div
          className="rj-visual-bg"
          style={{ backgroundImage: `url(${bg})` }}
        />
      )}
      {portraits.length > 0 && (
        <div className="rj-visual-portraits">
          {portraits.map((p, i) => (
            <img
              key={`${p.character_id}-${p.state}-${i}`}
              src={p.url}
              alt=""
              onError={hideBrokenImg}
            />
          ))}
        </div>
      )}
    </div>
  );
}

export function ReplayJourneyPage() {
  const { runId = "" } = useParams();
  const nav = useNavigate();
  const { labelOf } = useV2Genres();

  const [run, setRun] = useState<StoryRun | null>(null);
  const [history, setHistory] = useState<BranchHistoryItem[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [reloadTick, setReloadTick] = useState(0);

  const [stepIdx, setStepIdx] = useState(0);
  const [replayGen, setReplayGen] = useState(0);
  const [rewinding, setRewinding] = useState(false);
  const [shareOpen, setShareOpen] = useState(false);

  const [auto, setAuto] = useState(false);
  const [speedIdx, setSpeedIdx] = useState(0);
  const [voiceOn, setVoiceOn] = useState(true);
  const [normalVoiceOn, setNormalVoiceOn] = useState(false);
  const [collapsed, setCollapsed] = useState(false);
  const [settingsOpen, setSettingsOpen] = useState(false);
  const [autoPlayKey, setAutoPlayKey] = useState<string | null>(null);

  const [pageState, setPageState] = useState<{ key: string; index: number }>({ key: "", index: 0 });
  const [galDoneKey, setGalDoneKey] = useState<string | null>(null);
  const [galPosState, setGalPosState] = useState<{ key: string; index: number; total: number }>({
    key: "",
    index: 0,
    total: 0,
  });
  const [ambientBgState, setAmbientBgState] = useState<{ key: string; url: string | null }>({
    key: "",
    url: null,
  });

  const voiceProvider = useMemo(() => createVoiceProvider(), []);
  const dialogTheme = useMemo(() => resolveDialogThemeForRun(runId), [runId]);
  const mountedRef = useRef(true);

  useEffect(() => {
    mountedRef.current = true;
    syncGalFontScale();
    return () => {
      mountedRef.current = false;
      voiceProvider.dispose?.();
    };
  }, [voiceProvider]);

  useEffect(() => {
    if (!runId) return;
    let active = true;
    Promise.all([v2Api.getRun(runId), v2Api.getHistory(runId)])
      .then(([{ run: freshRun }, { history: items }]) => {
        if (!active) return;
        if (freshRun.status !== "completed") {
          nav(`/v2/story/${encodeURIComponent(runId)}`, { replace: true });
          return;
        }
        setRun(freshRun);
        setHistory(items || []);
        setStepIdx(0);
        setError(null);
      })
      .catch((e) => {
        if (!active) return;
        setError(e instanceof Error ? e.message : "原路记录读取失败，请稍后重试");
      })
      .finally(() => {
        if (active) setLoading(false);
      });
    return () => {
      active = false;
    };
  }, [runId, nav, reloadTick]);

  const safeStepIdx = Math.min(stepIdx, Math.max(0, history.length - 1));
  const currentItem = history[safeStepIdx];
  const stageKey = currentItem ? `${runId}:replay:${replayGen}:${currentItem.node_id}` : `${runId}:replay:empty`;

  useEffect(() => {
    updateBgmFromNode(currentItem?.bgm ? { bgm: currentItem.bgm } : null);
  }, [currentItem]);

  const genreId = currentItem?.genre || run?.intent?.genre || "realistic";
  const genreLabel = labelOf(genreId);
  const fallbackGenreBg = `/bg-fallback/${genreId}.webp`;
  const displaySpeechSegments = currentItem?.speech_segments ?? [];
  const galMode = displaySpeechSegments.length > 0;

  const pages = useMemo(
    () => (currentItem ? paginateNarrative(currentItem.narrative, currentItem.pages) : []),
    [currentItem],
  );
  const pageIndex = pageState.key === stageKey ? pageState.index : 0;
  const safePageIndex = Math.min(pageIndex, Math.max(0, pages.length - 1));
  const currentPageText = pages[safePageIndex] ?? "";
  const atLastPage = safePageIndex >= Math.max(0, pages.length - 1);
  const galDone = galDoneKey === stageKey;
  const galPos = galPosState.key === stageKey ? galPosState : { index: 0, total: 0 };

  const galBgUrls = useMemo(
    () => resolveSceneBgUrls(currentItem?.visual ?? null, genreId),
    [currentItem?.visual, genreId],
  );
  const galPortraits = useMemo(
    () =>
      (currentItem?.visual?.portraits ?? [])
        .filter((p) => p.url && !p.url.startsWith("placeholder://") && (p.status ?? "ready") !== "failed")
        .map((p) => ({ character_id: p.character_id, url: p.url })),
    [currentItem?.visual],
  );

  const ambientBgUrl =
    ambientBgState.key === stageKey
      ? ambientBgState.url
      : galMode
        ? galBgUrls[0] ?? fallbackGenreBg
        : null;

  const isLastStep = safeStepIdx >= Math.max(0, history.length - 1);
  const pickedChoiceId = resolvePickedChoiceId(currentItem);
  const choices: Choice[] = currentItem?.choices ?? [];

  const jumpToStep = (nextIdx: number) => {
    const clamped = Math.max(0, Math.min(nextIdx, Math.max(0, history.length - 1)));
    setAutoPlayKey(null);
    setStepIdx(clamped);
    setSettingsOpen(false);
    window.scrollTo?.({ top: 0, behavior: "instant" });
  };

  const restartReplay = () => {
    setAutoPlayKey(null);
    setStepIdx(0);
    setReplayGen((g) => g + 1);
    setGalDoneKey(null);
    setPageState({ key: "", index: 0 });
    window.scrollTo?.({ top: 0, behavior: "instant" });
  };

  const handleRewindToBranch = async () => {
    if (!currentItem || rewinding) return;
    setRewinding(true);
    try {
      await v2Api.rewind(runId, currentItem.node_id);
      nav(`/v2/story/${encodeURIComponent(runId)}`);
    } catch (e) {
      if (mountedRef.current) {
        setError(e instanceof Error ? e.message : "回退到此幕重选失败");
        setRewinding(false);
      }
    }
  };

  const handleAutoAdvancePage = () => {
    if (safePageIndex >= pages.length - 1) return;
    const nextPage = safePageIndex + 1;
    setAutoPlayKey(`${stageKey}:${nextPage}`);
    setPageState({ key: stageKey, index: nextPage });
  };

  if (loading || error || !run || !currentItem) {
    return (
      <main className="v2-page is-xuan-theme is-loading-stage">
        <StoryRecovery
          busy={loading}
          error={error || (!loading ? "未能读取该故事的完整来时路记录。" : null)}
          busyTitle="正在铺展来时路"
          errorTitle="暂时无法进入来时路回放"
          errorMessage="原路记录暂时无法读取，你可以重试或返回结局页。"
          busyActionLabel="正在加载原路…"
          retryLabel="重新加载"
          onRetry={() => {
            setLoading(true);
            setError(null);
            setReloadTick((t) => t + 1);
          }}
          onBack={() => nav(`/v2/ending/${encodeURIComponent(runId)}`)}
        />
      </main>
    );
  }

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

  const progressText = galMode
    ? `来时路 ${safeStepIdx + 1}/${history.length} 幕 · ${
        galPos.total > 0 ? `第 ${Math.min(galPos.index + 1, galPos.total)}/${galPos.total} 句` : "逐句回放"
      }`
    : `来时路 ${safeStepIdx + 1}/${history.length} 幕 · 第 ${safePageIndex + 1}/${Math.max(1, pages.length)} 页`;

  const renderReplayBannerContent = () => (
    <>
      <div className="v2-review-text rj-banner-text" role="status">
        <b>
          🛤 重走来时路 · 第 {safeStepIdx + 1} / {history.length} 幕
          {currentItem.time_marker ? ` · ${currentItem.time_marker}` : ""}
        </b>
        <span>
          原路回放不重新消耗大模型
          {currentItem.chosen_from_label ? ` · 本幕由「${currentItem.chosen_from_label}」进入` : ""}
        </span>
      </div>
      <div className="v2-review-actions rj-banner-actions">
        {!isLastStep && (
          <button
            type="button"
            className="v2-pager-btn"
            disabled={rewinding}
            onClick={() => void handleRewindToBranch()}
          >
            {rewinding ? "正在回退…" : "↩ 回退到此幕改选"}
          </button>
        )}
        <button
          type="button"
          className="v2-pager-btn primary"
          onClick={() => nav(`/v2/ending/${encodeURIComponent(runId)}`)}
        >
          返回结局页
        </button>
      </div>
    </>
  );

  const renderReplayChoiceBlock = (inGal: boolean) => {
    if (isLastStep) {
      return (
        <div className={inGal ? "rj-complete-gal" : "rj-complete-card"} role="region" aria-label="原路回放完成">
          <h3>你已重走完这段来时路</h3>
          <p>
            每一幕文本与抉择都按当年原貌重现，全程未重复调用大模型。若想探索其他命运走向，可随时在任意一幕点击「回退到此幕改选」。
          </p>
          <div className="rj-complete-actions">
            <button
              type="button"
              className="v2-pager-btn primary"
              onClick={() => nav(`/v2/ending/${encodeURIComponent(runId)}`)}
            >
              回到结局页
            </button>
            <button
              type="button"
              className="v2-pager-btn"
              onClick={restartReplay}
            >
              再重走一遍
            </button>
            <button
              type="button"
              className="v2-pager-btn"
              onClick={() => setShareOpen(true)}
            >
              生成分享海报
            </button>
          </div>
        </div>
      );
    }

    const headRow = (
      <div className={inGal ? "gal-choices-head rj-choices-head" : "v2-choices-head"}>
        <span>{inGal ? "当年在此分岔（仅可沿原路继续）：" : "当年在此分岔 · 仅可沿来时路推进"}</span>
        <button
          type="button"
          className={inGal ? "gal-choices-rewind" : "v2-rewind-btn"}
          disabled={rewinding}
          onClick={() => void handleRewindToBranch()}
        >
          {rewinding ? "正在回退…" : "↩ 想改选别的路？回退到此幕推演"}
        </button>
      </div>
    );

    const hasPickedPreset = Boolean(pickedChoiceId);

    return (
      <div className={inGal ? "rj-gal-choices" : "v2-choices rj-choices"} role="group" aria-label="当年分支选择">
        {headRow}
        {choices.map((c) => {
          const isPicked = pickedChoiceId === c.choice_id;
          if (inGal) {
            return (
              <button
                key={c.choice_id}
                type="button"
                className={`gal-choice-strip ${isPicked ? "is-replay-picked" : "is-replay-locked"}`}
                disabled={!isPicked}
                aria-disabled={!isPicked}
                onClick={() => {
                  if (isPicked) jumpToStep(safeStepIdx + 1);
                }}
              >
                <span className="gal-choice-icon" aria-hidden="true">
                  {isPicked ? "✓" : "•"}
                </span>
                <span className="gal-choice-body">
                  <span className="gal-choice-title">
                    {c.label}
                    <em className="gal-choice-tag">
                      {isPicked ? "✓ 当年你的选择" : "未走此路"}
                    </em>
                  </span>
                  {c.hint && <span className="gal-choice-hint">{c.hint}</span>}
                </span>
              </button>
            );
          }

          return (
            <button
              key={c.choice_id}
              type="button"
              className={`v2-choice ${isPicked ? "is-replay-picked" : "is-replay-locked"}`}
              disabled={!isPicked}
              aria-disabled={!isPicked}
              onClick={() => {
                if (isPicked) jumpToStep(safeStepIdx + 1);
              }}
            >
              <span>
                {c.label}
                <em className={isPicked ? "rj-tag-picked" : "rj-tag-locked"}>
                  {isPicked ? " · ✓ 当年你的选择（点击继续）" : " · 未走此路"}
                </em>
              </span>
              {c.hint && <small>{c.hint}</small>}
            </button>
          );
        })}

        {!hasPickedPreset && (
          <button
            type="button"
            className={
              inGal
                ? "gal-choice-strip is-replay-picked"
                : "v2-choice is-replay-picked"
            }
            onClick={() => jumpToStep(safeStepIdx + 1)}
          >
            {inGal && <span className="gal-choice-icon" aria-hidden="true">✓</span>}
            <span className={inGal ? "gal-choice-body" : undefined}>
              <span className={inGal ? "gal-choice-title" : undefined}>
                {currentItem.next_chosen_label || "沿当年轨迹继续下一幕"}
                <em className={inGal ? "gal-choice-tag" : "rj-tag-picked"}>
                  {inGal ? "✓ 当年你写下的选择" : " · ✓ 当年你写下的选择（点击继续）"}
                </em>
              </span>
            </span>
          </button>
        )}
      </div>
    );
  };

  return (
    <main className={`v2-page rj-page ${ambientBgUrl ? "has-ambient" : ""}`}>
      {ambientBgUrl && (
        <div
          className="v2-ambient-backdrop is-entering"
          aria-hidden="true"
          style={{ backgroundImage: `url(${ambientBgUrl})` }}
        />
      )}

      <StoryControls
        genreLabel={`${genreLabel} · 来时路`}
        progressText={progressText}
        galMode={galMode}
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
        canRewindPrev={!isLastStep}
        busy={rewinding}
        history={history}
        currentNodeId={currentItem.node_id}
        reviewNodeId={null}
        minigamesEnabled={false}
        onToggleMinigames={() => {}}
        onHome={() => nav("/v2")}
        onTree={() => nav(`/v2/tree/${encodeURIComponent(runId)}`)}
        onLedger={() => nav(`/v2/ledger/${encodeURIComponent(runId)}`)}
        onRewind={() => {
          void handleRewindToBranch();
        }}
        onSelectReview={(nid) => {
          if (!nid) return;
          const idx = history.findIndex((item) => item.node_id === nid);
          if (idx >= 0) jumpToStep(idx);
        }}
      />

      <div className="v2-story-shell">
        <div className="v2-story-main">
          {!galMode && (
            <div className="v2-review-banner rj-banner" role="banner">
              {renderReplayBannerContent()}
            </div>
          )}

          <section className="v2-card v2-story rj-story-card">
            {galMode ? (
              <GalStage
                stageKey={stageKey}
                segments={displaySpeechSegments}
                scenes={currentItem.visual_plan?.scenes ?? []}
                bgUrls={galBgUrls}
                portraits={galPortraits}
                ledger={run.ledger}
                voiceProvider={voiceProvider}
                topBanner={renderReplayBannerContent()}
                choicesOverlay={galDone ? renderReplayChoiceBlock(true) : null}
                controls={controls}
                dialogTheme={dialogTheme}
                onSceneChange={(url) => setAmbientBgState({ key: stageKey, url })}
                onProgress={(index, total) => setGalPosState({ key: stageKey, index, total })}
                onDone={() => setGalDoneKey(stageKey)}
              />
            ) : (
              <>
                <ReplayVisualBanner visual={currentItem.visual ?? null} fallbackBgUrl={fallbackGenreBg} />
                <h2 className="v2-h2">
                  第 {safeStepIdx + 1} 幕 · {currentItem.chosen_from_label || "开局定基文"}
                </h2>
                <div className="v2-narrative">
                  {formatReadingParagraphs(currentPageText).map((p, i) => (
                    <p key={i}>{p}</p>
                  ))}
                </div>
                <VoicePlayer
                  key={`${stageKey}:${safePageIndex}`}
                  segments={displaySpeechSegments}
                  pageIndex={safePageIndex}
                  pageCount={pages.length}
                  fallbackText={currentPageText}
                  playbackKey={`${stageKey}:${safePageIndex}`}
                  ledger={run.ledger}
                  provider={voiceProvider}
                  autoPlayOnMount={normalVoiceOn || autoPlayKey === `${stageKey}:${safePageIndex}`}
                  onPageComplete={pages.length > 1 ? handleAutoAdvancePage : undefined}
                />

                {pages.length > 1 && (
                  <div className="v2-pager" aria-label="章节分页导航">
                    <button
                      type="button"
                      className="v2-pager-btn"
                      disabled={safePageIndex <= 0}
                      onClick={() => {
                        setAutoPlayKey(null);
                        setPageState({ key: stageKey, index: Math.max(0, safePageIndex - 1) });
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
                            setPageState({ key: stageKey, index: idx });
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
                          setPageState({ key: stageKey, index: Math.min(pages.length - 1, safePageIndex + 1) });
                        }}
                      >
                        下一页 →
                      </button>
                    ) : (
                      <span className="v2-page-status">{isLastStep ? "全篇完" : "本幕末页"}</span>
                    )}
                  </div>
                )}

                {atLastPage && renderReplayChoiceBlock(false)}
              </>
            )}
          </section>
        </div>
      </div>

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
