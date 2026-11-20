// 故事主流程：每回合 5~6 页沉浸阅读 -> 读完最后一页后做选择 -> 引擎实时搜帖、拼接、子树补层 -> 结局。

import { useEffect, useState } from "react";
import { useNavigate, useParams } from "react-router-dom";
import { paginateNarrative } from "../../shared/paginateNarrative";
import { BranchHistoryRail } from "../components/BranchHistoryRail";
import { useV2Genres } from "../genres";
import { useV2Store } from "../store";

function ParagraphText({ text }: { text: string }) {
  return <div className="v2-narrative">{(text || "").split(/\n\n+/).filter(Boolean).map((p, i) => <p key={i}>{p}</p>)}</div>;
}

export function V2StoryPage() {
  const { runId = "" } = useParams();
  const nav = useNavigate();
  const { run, node, ledger, history, busy, error, choose, chooseCustom, rewind, resume } = useV2Store();
  const { labelOf } = useV2Genres();
  const [reviewNodeId, setReviewNodeId] = useState<string | null>(null);
  const reviewItem = reviewNodeId
    ? history.find((item) => item.node_id === reviewNodeId && item.node_id !== node?.node_id) ?? null
    : null;
  const activeKey = reviewItem ? `rev:${reviewItem.node_id}` : (node?.node_id ?? runId);
  const [pageState, setPageState] = useState<{ key: string; index: number }>({ key: activeKey, index: 0 });
  const [customInput, setCustomInput] = useState("");
  const pageIndex = pageState.key === activeKey ? pageState.index : 0;
  const setPageIndex = (updater: number | ((prev: number) => number)) =>
    setPageState((prev) => {
      const cur = prev.key === activeKey ? prev.index : 0;
      const next = typeof updater === "function" ? updater(cur) : updater;
      return { key: activeKey, index: next };
    });

  useEffect(() => {
    if (!node && runId) resume(runId).catch(() => {});
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [runId]);

  useEffect(() => {
    window.scrollTo?.({ top: 0, behavior: "smooth" });
  }, [node?.node_id]);

  useEffect(() => {
    if (run?.status === "completed") nav(`/v2/ending/${runId}`);
    else if (run?.status === "selecting_opening") nav(`/v2/opening/${runId}`);
  }, [run?.status, runId, nav]);

  const displayNarrative = reviewItem ? reviewItem.narrative : node?.narrative;
  const displayPages = reviewItem ? reviewItem.pages : node?.pages;
  const pages = paginateNarrative(displayNarrative, displayPages);
  const safePageIndex = Math.min(pageIndex, Math.max(0, pages.length - 1));
  const currentPageText = pages[safePageIndex] ?? "";
  const atLastPage = safePageIndex >= Math.max(0, pages.length - 1);
  const totalRounds = run?.budget?.target_nodes ?? 10;
  const genreId = node?.genre || run?.intent?.genre || "realistic";
  const genreLabel = labelOf(genreId);
  const displayKanshan = reviewItem ? reviewItem.kan_shan : node?.kan_shan;
  const displayChoices = reviewItem ? reviewItem.choices : (node?.choices ?? []);
  const canRewindPrev = (node?.depth ?? 0) > 0 || history.length > 1;

  const onChoose = async (choiceId: string) => {
    if (!node || reviewItem) return;
    setReviewNodeId(null);
    await choose(runId, node.node_id, choiceId);
  };

  const onChooseCustom = async () => {
    const txt = customInput.trim();
    if (!node || reviewItem || txt.length < 2 || busy) return;
    setReviewNodeId(null);
    await chooseCustom(runId, node.node_id, txt);
    setCustomInput("");
  };

  const onRewind = async (targetNodeId?: string) => {
    if (busy) return;
    const res = await rewind(runId, targetNodeId);
    setReviewNodeId(null);
    const rewoundPages = paginateNarrative(res.node.narrative, res.node.pages);
    setPageState({
      key: res.node.node_id,
      index: Math.max(0, rewoundPages.length - 1),
    });
  };

  const readyChoiceSet = new Set(node?.prefetch_ready_choice_ids ?? []);

  return (
    <main className="v2-page v2-page-with-rail">
      <div className="v2-topbar">
        <button className="v2-link" onClick={() => nav("/v2")}>← 首页</button>
        <span className="v2-meta">
          第 {((reviewItem?.depth ?? node?.depth ?? 0)) + 1} / {totalRounds} 回合 · 第 {safePageIndex + 1} / {Math.max(1, pages.length)} 页
        </span>
        <span className="v2-genre-badge">{genreLabel}</span>
        {canRewindPrev && !reviewItem && (
          <button
            type="button"
            className="v2-link v2-rewind-link"
            disabled={busy}
            onClick={() => void onRewind()}
          >
            ↩ 回退上一分支
          </button>
        )}
        <button className="v2-link" onClick={() => nav(`/v2/tree/${runId}`)}>分支地图</button>
        <button className="v2-link" onClick={() => nav(`/v2/ledger/${runId}`)}>故事账本</button>
      </div>

      {error && <p className="v2-error">{error}</p>}
      {busy && <p className="v2-busy">正在处理分支切换（回退或命中预生成将即时完成）…</p>}

      {reviewItem && (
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

      {node && (
        <section className={`v2-card v2-story ${reviewItem ? "is-review-mode" : ""}`}>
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
          <ParagraphText text={currentPageText} />

          {pages.length > 1 && (
            <div className="v2-pager" aria-label="章节分页导航">
              <button
                type="button"
                className="v2-pager-btn"
                disabled={safePageIndex <= 0}
                onClick={() => setPageIndex((i) => Math.max(0, i - 1))}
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
                    onClick={() => setPageIndex(idx)}
                  />
                ))}
              </div>
              {!atLastPage ? (
                <button
                  type="button"
                  className="v2-pager-btn primary"
                  onClick={() => setPageIndex((i) => Math.min(pages.length - 1, i + 1))}
                >
                  下一页 →
                </button>
              ) : (
                <span className="v2-page-status">本回合末页</span>
              )}
            </div>
          )}

          {(atLastPage || reviewItem) && (
            <>
              {displayKanshan && <blockquote className="v2-kanshan">看山：{displayKanshan}</blockquote>}

              {!reviewItem && node.source_ids.length > 0 && (
                <p className="v2-sources">本段取材于 {node.source_ids.length} 条真实知乎经历</p>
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
                !node.is_ending && node.choices.length > 0 && (
                  <div className="v2-choices">
                    <div className="v2-choices-head">
                      <h3 className="v2-h3">接下来，你走哪条路？</h3>
                      <div className="v2-choices-head-right">
                        {canRewindPrev && (
                          <button
                            type="button"
                            className="v2-rewind-btn"
                            disabled={busy}
                            onClick={() => void onRewind()}
                          >
                            ↩ 不满意，退回上一分支
                          </button>
                        )}
                        {node.validation_report && (
                          <span className={`v2-val-badge ${node.validation_report.passed ? "ok" : "warn"}`}>
                            {node.validation_report.passed ? "✓ 时间线与逻辑校验通过" : "已触发逻辑校验"}
                            {node.validation_report.repaired_choice_ids.length > 0
                              ? `（自动修正 ${node.validation_report.repaired_choice_ids.length} 项）`
                              : ""}
                          </span>
                        )}
                      </div>
                    </div>
                    {node.branch_point && (
                      <div className="v2-bp-box">
                        <div><b>当前岔路口：</b>{node.branch_point.decision_trigger}</div>
                        <div><small>背景：{node.branch_point.background}</small></div>
                      </div>
                    )}
                    {node.choices.map((c) => (
                      <button key={c.choice_id} className="v2-choice" disabled={busy}
                        onClick={() => onChoose(c.choice_id)}>
                        <span>
                          {c.label}
                          {readyChoiceSet.has(c.choice_id) && <em className="v2-prefetch-dot"> · ⚡已预载</em>}
                        </span>
                        {c.hint && <small>{c.hint}</small>}
                      </button>
                    ))}

                    <div className="v2-custom-branch">
                      <label className="v2-label" htmlFor="v2-custom-choice-input">
                        或者输入你的自定义分支（结合上文先检索知乎相似经历，无匹配再交由续写引擎推进）
                      </label>
                      <div className="v2-chat-input-row">
                        <input
                          id="v2-custom-choice-input"
                          type="text"
                          className="v2-input"
                          maxLength={120}
                          disabled={busy}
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
                          disabled={busy || customInput.trim().length < 2}
                          onClick={() => void onChooseCustom()}
                        >
                          走这条路 →
                        </button>
                      </div>
                    </div>
                  </div>
                )
              )}
            </>
          )}
        </section>
      )}

      {ledger && (
        <p className="v2-footnote">
          主角：{ledger.anchor.protagonist_name}（{ledger.anchor.gender}，{ledger.anchor.age}）·
          已发生 {ledger.timeline.length} 件事 · 已用 {ledger.events.length} 条事实
        </p>
      )}

      <BranchHistoryRail
        history={history}
        currentNodeId={node?.node_id}
        reviewNodeId={reviewNodeId}
        busy={busy}
        onSelectReview={(nid) => setReviewNodeId(nid)}
        onRewind={onRewind}
      />
    </main>
  );
}
