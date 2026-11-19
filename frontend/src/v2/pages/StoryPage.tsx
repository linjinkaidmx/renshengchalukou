// 故事主流程：每回合 5~6 页沉浸阅读 -> 读完最后一页后做选择 -> 引擎实时搜帖、拼接、子树补层 -> 结局。

import { useEffect, useState } from "react";
import { useNavigate, useParams } from "react-router-dom";
import { GENRE_LABELS, paginateNarrative } from "../../features/story/paginateNarrative";
import { useV2Store } from "../store";

function ParagraphText({ text }: { text: string }) {
  return <div className="v2-narrative">{(text || "").split(/\n\n+/).filter(Boolean).map((p, i) => <p key={i}>{p}</p>)}</div>;
}

export function V2StoryPage() {
  const { runId = "" } = useParams();
  const nav = useNavigate();
  const { run, node, ledger, busy, error, choose, resume } = useV2Store();
  const activeKey = node?.node_id ?? runId;
  const [pageState, setPageState] = useState<{ key: string; index: number }>({ key: activeKey, index: 0 });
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

  const pages = paginateNarrative(node?.narrative, node?.pages);
  const safePageIndex = Math.min(pageIndex, Math.max(0, pages.length - 1));
  const currentPageText = pages[safePageIndex] ?? "";
  const atLastPage = safePageIndex >= Math.max(0, pages.length - 1);
  const totalRounds = run?.budget?.target_nodes ?? 10;
  const genreId = node?.genre || run?.intent?.genre || "realistic";
  const genreLabel = GENRE_LABELS[genreId] || genreId;

  const onChoose = async (choiceId: string) => {
    if (!node) return;
    await choose(runId, node.node_id, choiceId);
  };

  return (
    <main className="v2-page">
      <div className="v2-topbar">
        <button className="v2-link" onClick={() => nav("/v2")}>← 首页</button>
        <span className="v2-meta">
          第 {(node?.depth ?? 0) + 1} / {totalRounds} 回合 · 第 {safePageIndex + 1} / {Math.max(1, pages.length)} 页
        </span>
        <span className="v2-genre-badge">{genreLabel}</span>
        <button className="v2-link" onClick={() => nav(`/v2/tree/${runId}`)}>分支地图</button>
        <button className="v2-link" onClick={() => nav(`/v2/ledger/${runId}`)}>故事账本</button>
      </div>

      {error && <p className="v2-error">{error}</p>}
      {busy && <p className="v2-busy">正在实时搜帖、拼接下一段…</p>}

      {node && (
        <section className="v2-card v2-story">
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

          {atLastPage && (
            <>
              {node.kan_shan && <blockquote className="v2-kanshan">看山：{node.kan_shan}</blockquote>}

              {node.source_ids.length > 0 && (
                <p className="v2-sources">本段取材于 {node.source_ids.length} 条真实知乎经历</p>
              )}

              {!node.is_ending && node.choices.length > 0 && (
                <div className="v2-choices">
                  <div className="v2-choices-head">
                    <h3 className="v2-h3">接下来，你走哪条路？</h3>
                    {node.validation_report && (
                      <span className={`v2-val-badge ${node.validation_report.passed ? "ok" : "warn"}`}>
                        {node.validation_report.passed ? "✓ 时间线与逻辑校验通过" : "已触发逻辑校验"}
                        {node.validation_report.repaired_choice_ids.length > 0
                          ? `（自动修正 ${node.validation_report.repaired_choice_ids.length} 项）`
                          : ""}
                      </span>
                    )}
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
                      <span>{c.label}</span>
                      {c.hint && <small>{c.hint}</small>}
                    </button>
                  ))}
                </div>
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
    </main>
  );
}
