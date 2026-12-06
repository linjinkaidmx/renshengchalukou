// v2 开场三选一页：同时展示从 Top 5 筛选出的 Top 3 开头候选 -> 选择定基文 -> 实时 SSE 进度推送进入故事。

import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { useNavigate, useParams } from "react-router-dom";
import { useV2Store } from "./store";
import { StoryRecovery } from "./StoryRecovery";
import { getSafeOpeningStatusMessage } from "./openingStatus";
import { WaitingMiniGameOverlay } from "../minigame/WaitingMiniGameOverlay";

const PIPELINE_STEPS = [
  { key: "base_post_locked", label: "确定故事素材" },
  { key: "completeness_check", label: "检查信息完整" },
  { key: "extract_protagonist", label: "整理人物设定" },
  { key: "rewrite_story", label: "编写故事内容" },
  { key: "polish_story", label: "调整表达" },
  { key: "extract_branches", label: "设计选择" },
  { key: "validate_first_choices", label: "检查逻辑" },
];

export function V2OpeningPage() {
  const { runId = "" } = useParams();
  const nav = useNavigate();
  const {
    run,
    openingCandidates,
    progress,
    busy,
    error,
    loadOpenings,
    confirmOpening,
  } = useV2Store();

  const [selectedId, setSelectedId] = useState<string>("");
  const [confirming, setConfirming] = useState(false);
  const [confirmedReady, setConfirmedReady] = useState(false);
  const confirmedReadyRef = useRef(confirmedReady);
  useEffect(() => {
    confirmedReadyRef.current = confirmedReady;
  }, [confirmedReady]);
  const hasCurrentNode = Boolean(run?.tree?.current_node_id);
  const hasCurrentNodeRef = useRef(hasCurrentNode);
  useEffect(() => {
    hasCurrentNodeRef.current = hasCurrentNode;
  }, [hasCurrentNode]);
  const [waitingGame, setWaitingGame] = useState<{ open: boolean; mode: "picker" | "random" }>({
    open: false,
    mode: "picker",
  });
  const waitingGameOpen = waitingGame.open;
  const waitingGameOpenRef = useRef(false);
  const openWaitingMiniGame = useCallback((mode: "picker" | "random" = "picker") => {
    waitingGameOpenRef.current = true;
    setWaitingGame({ open: true, mode });
  }, []);
  const closeWaitingMiniGame = useCallback(() => {
    waitingGameOpenRef.current = false;
    setWaitingGame((prev) => (prev.open ? { ...prev, open: false } : prev));
    if (confirmedReadyRef.current || hasCurrentNodeRef.current) {
      nav(`/v2/story/${runId}`);
    }
  }, [nav, runId]);

  const [retryOpeningId, setRetryOpeningId] = useState<string | null>(null);
  const load = () => {
    if (!runId) return;
    void loadOpenings(runId)
      .then((cands) => {
        if (cands.length > 0) {
          setSelectedId((prev) => prev || cands[0].opening_id);
        }
      })
      .catch(() => {});
  };
  useEffect(() => {
    load();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [runId, loadOpenings]);

  useEffect(() => {
    if (busy || error || confirming || waitingGameOpen) return;
    if (run?.status === "completed") {
      nav("/v2/ending/" + runId, { replace: true });
    } else if (run?.tree?.current_node_id || run?.opening_id || run?.blueprint?.selected_opening_id) {
      nav(`/v2/story/${runId}`);
    }
  }, [run, runId, confirming, busy, error, waitingGameOpen, nav]);

  const activeCandidate =
    openingCandidates.find((c) => c.opening_id === selectedId) ?? openingCandidates[0];

  const onConfirm = async () => {
    const id = retryOpeningId || activeCandidate?.opening_id;
    if (!id || !runId || busy || confirming) return;
    setRetryOpeningId(id);
    setConfirming(true);
    setConfirmedReady(false);
    try {
      await confirmOpening(runId, id);
      if (waitingGameOpenRef.current) {
        setConfirmedReady(true);
      } else {
        nav(`/v2/story/${runId}`);
      }
    } catch {
      /* 错误已由 store 写入 error */
    } finally {
      setConfirming(false);
    }
  };

  const pct = Math.min(100, Math.max(0, progress?.progress ?? 0));
  const hasOpeningError = Boolean(error);
  const waitingStoryStatus = useMemo(
    () => ({
      ready: confirmedReady,
      failed: hasOpeningError,
    }),
    [confirmedReady, hasOpeningError],
  );

  const renderMain = () => {
    if (error || (!openingCandidates.length && (busy || !run))) {
      return <main className="v2-page is-xuan-theme is-loading-stage">
        <StoryRecovery busy={!error && (busy || !run)} error={error}
          message={error ? "准备过程暂时中断，请重试或返回故事列表。" : getSafeOpeningStatusMessage(progress?.stage, false)}
          busyTitle="正在准备开局"
          errorTitle="开局准备中断"
          errorMessage="开局候选或定基文尚未准备完成，可以继续尝试。"
          busyActionLabel="正在准备…"
          retryLabel={retryOpeningId ? "继续生成第一幕" : "重新读取开局候选"}
          onRetry={() => retryOpeningId ? void onConfirm() : load()}
          onBack={() => nav("/v2#story-archives")} />
      </main>;
    }
    if (!openingCandidates.length && run?.status !== "running" && run?.status !== "completed" && !run?.opening_id) {
      return <main className="v2-page is-xuan-theme is-loading-stage">
        <StoryRecovery busy={false} error="暂无开局候选，请继续生成。"
          errorTitle="暂时没有开局候选"
          errorMessage="当前没有可用的开局候选，可以重新读取。"
          retryLabel="重新读取开局候选"
          onRetry={load} onBack={() => nav("/v2#story-archives")} />
      </main>;
    }

    return (
      <main className="v2-page is-xuan-theme">
        <div className="v2-topbar">
          <button className="v2-link" onClick={() => nav("/v2")}>← 首页</button>
          <span className="v2-meta">挑选定基文 · 从 5 篇检索中优选 Top 3 开头</span>
        </div>

        <section className="v2-card">
          <h1 className="v2-h2">请先选一个最有共鸣的开头（将作为本局「定基文」）</h1>
          <p className="v2-note">
            系统已检索知乎亲历并筛出最贴合主题的 {openingCandidates.length || 3} 个开局视角。选定后，主人公身份与性格将被锁定，后续补齐续集、防 OOC 改写与分支点抓取都围绕它展开。
          </p>

          {error && <p className="v2-error">{error}</p>}

          {openingCandidates.length === 0 ? (
            <p className="v2-busy">{busy ? "正在检索 Top 5 并筛选 3 个开局候选…" : "暂无开场候选"}</p>
          ) : (
            <div className="v2-opening-grid">
              {openingCandidates.map((cand, idx) => {
                const isSelected = cand.opening_id === activeCandidate?.opening_id;
                const isAiPredicted =
                  cand.source_ref?.predicted_by_llm ||
                  cand.source_ref?.retrieval_source === "llm_generated" ||
                  cand.source_ref?.retrieval_source === "llm_heuristic_fallback" ||
                  cand.source_post_id.startsWith("llm-");
                return (
                  <article
                    key={cand.opening_id}
                    className={`v2-opening-card ${isSelected ? "selected" : ""}`}
                    onClick={() => !confirming && !retryOpeningId && setSelectedId(cand.opening_id)}
                  >
                    <div className="v2-opening-card-head">
                      <span className="v2-genre-badge">开头 {idx + 1}</span>
                      <span className="v2-meta">
                        {isAiPredicted
                          ? "AI 预测开篇"
                          : cand.source_ref?.title
                            ? `原帖：《${cand.source_ref.title.slice(0, 18)}》`
                            : "知乎亲历"}
                      </span>
                    </div>
                    <h2 className="v2-opening-title">{cand.title}</h2>
                    {cand.subtitle && <p className="v2-opening-sub">{cand.subtitle}</p>}
                    <div className="v2-opening-body">
                      {cand.opening_text.split(/\n\n+/).filter(Boolean).map((p, pi) => (
                        <p key={pi}>{p}</p>
                      ))}
                    </div>
                    <button
                      type="button"
                      className={`v2-chip ${isSelected ? "on" : ""}`}
                      disabled={confirming || Boolean(retryOpeningId)}
                      onClick={(e) => {
                        e.stopPropagation();
                        setSelectedId(cand.opening_id);
                      }}
                    >
                      {isSelected ? "✓ 已选为定基文" : "选择此开头"}
                    </button>
                  </article>
                );
              })}
            </div>
          )}

          {(confirming || progress) && (
            <div className="v2-progress-box" aria-live="polite">
              <div className="v2-progress-head">
                <span>{getSafeOpeningStatusMessage(progress?.stage, confirmedReady)}</span>
                <span>准备中</span>
              </div>
              <div className="v2-progress-bar">
                <div className="v2-progress-fill" style={{ width: `${pct}%` }} />
              </div>
              <div className="v2-progress-steps">
                {PIPELINE_STEPS.map((st, idx) => {
                  const threshold = (idx + 1) * 13;
                  const active = progress?.stage === st.key;
                  const done = pct >= threshold;
                  return (
                    <span
                      key={st.key}
                      className={`v2-step-pill ${active ? "active" : done ? "done" : ""}`}
                    >
                      {st.label}
                    </span>
                  );
                })}
              </div>
              {confirming ? (
                <div className="v2-opening-progress-minigame">
                  <span className="v2-opening-progress-minigame-note">
                    等待期间可以玩一局小游戏，不会影响故事准备或改变故事走向
                  </span>
                  <div className="v2-opening-progress-minigame-actions">
                    <button
                      type="button"
                      className="v2-gate-minigame-btn"
                      onClick={() => openWaitingMiniGame("picker")}
                    >
                      <span aria-hidden="true">🎮</span>
                      <span>玩一局小游戏</span>
                    </button>
                    <button
                      type="button"
                      className="v2-gate-minigame-random"
                      onClick={() => openWaitingMiniGame("random")}
                    >
                      🎲 随机开玩
                    </button>
                  </div>
                </div>
              ) : null}
            </div>
          )}

          {error && <p className="v2-error">{error}</p>}

          <button
            className="v2-primary"
            disabled={!activeCandidate || busy || confirming}
            onClick={onConfirm}
          >
            {confirming ? "正在补全续集、改写润色并校验分支…" : "选定此开头作为定基文并进入故事 →"}
          </button>
        </section>
      </main>
    );
  };

  return (
    <>
      {renderMain()}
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
