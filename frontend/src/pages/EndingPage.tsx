import { useEffect, useState } from "react";
import { useNavigate, useParams } from "react-router-dom";
import { useStoryStore } from "../features/story/useStoryStore";
import type { PlaythroughReport } from "../features/story/story.types";
import { paginateNarrative } from "../features/story/paginateNarrative";
import { SourceCard } from "../components/SourceCard";
import { BranchTreeView } from "../components/BranchTreeView";
import { ParagraphText } from "../components/ParagraphText";

export function EndingPage() {
  const { runId = "" } = useParams();
  const navigate = useNavigate();
  const { state, adapter, getReport, startReplay } = useStoryStore();
  const run = state.runs.find((item) => item.run_id === runId);
  const playthroughId = run?.active_playthrough_id ?? "";
  const [report, setReport] = useState<PlaythroughReport | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [pageState, setPageState] = useState<{ key: string; index: number }>({
    key: runId,
    index: 0,
  });

  useEffect(() => {
    if (!run) return;
    if (run.status !== "completed") {
      navigate("/story/" + runId, { replace: true });
      return;
    }
    if (!playthroughId) return;
    let cancelled = false;
    getReport(runId,playthroughId).then((result)=>{if(!cancelled)setReport(result);}).catch((reason)=>{if(!cancelled)setError(reason instanceof Error?reason.message:"结局溯源加载失败。");});
    return ()=>{cancelled=true;};
  },[runId,playthroughId,getReport,run,navigate]);

  if (!run) return <div className="page-narrow empty-state panel"><h2>没有找到这段故事</h2><button className="btn btn-primary" onClick={()=>navigate("/")}>返回首页</button></div>;
  if (run.status !== "completed") return null;

  const endingNode = report?.ending_node;
  const pageKey = endingNode?.node_id ?? runId;
  const pages = endingNode ? paginateNarrative(endingNode.narrative_text, endingNode.pages) : [];
  const pageIndex = pageState.key === pageKey ? pageState.index : 0;
  const safePageIndex = Math.min(pageIndex, Math.max(0, pages.length - 1));
  const currentEndingText = pages[safePageIndex] ?? endingNode?.narrative_text ?? "";
  const atLastPage = safePageIndex >= Math.max(0, pages.length - 1);

  const goToPage = (updater: number | ((prev: number) => number)) => {
    setPageState((prev) => {
      const cur = prev.key === pageKey ? prev.index : 0;
      const next = typeof updater === "function" ? updater(cur) : updater;
      const clamped = Math.max(0, Math.min(Math.max(0, pages.length - 1), next));
      return { key: pageKey, index: clamped };
    });
    window.scrollTo?.({ top: 0, behavior: "smooth" });
  };

  const replay = async () => {
    setBusy(true); setError("");
    try { await startReplay(runId); navigate(`/story/${runId}`); }
    catch(reason) { setError(reason instanceof Error?reason.message:"新周目创建失败。"); }
    finally { setBusy(false); }
  };

  return (
    <div className="ending-page page-narrow">
      <div className="ending-overline"><span>✳</span> ONE PATH COMPLETED</div>
      <h1 className="page-heading">这一次，你走到了这里。</h1>
      <p className="page-lead">结局不是标准答案，而是这一路选择留下的结果。</p>
      {endingNode ? (
        <section className="ending-card panel">
          <div className="ending-card-head">
            <div className="ending-stamp">本周目结局</div>
            {pages.length > 1 ? (
              <span className="scene-page-badge">第 {safePageIndex + 1} / {pages.length} 页</span>
            ) : null}
          </div>
          <div className="ending-title">{endingNode.event_summary}</div>
          <ParagraphText className="ending-text serif" text={currentEndingText} />
          {pages.length > 1 ? (
            <div className="scene-pager" aria-label="结局分页导航">
              <button
                type="button"
                className="scene-pager-btn"
                disabled={safePageIndex <= 0}
                onClick={() => goToPage((i) => i - 1)}
              >
                ← 上一页
              </button>
              <div className="scene-page-dots">
                {pages.map((_, idx) => (
                  <button
                    key={idx}
                    type="button"
                    aria-label={`第 ${idx + 1} 页`}
                    className={`scene-page-dot ${idx === safePageIndex ? "active" : ""}`}
                    onClick={() => goToPage(idx)}
                  />
                ))}
              </div>
              {!atLastPage ? (
                <button
                  type="button"
                  className="scene-pager-btn primary"
                  onClick={() => goToPage((i) => i + 1)}
                >
                  下一页 →
                </button>
              ) : (
                <span className="scene-page-status">全篇完</span>
              )}
            </div>
          ) : null}
          {atLastPage && endingNode.kan_shan_comment ? (
            <div className="kan-shan-comment ending-comment"><span className="kan-shan-mark">山</span><p>{endingNode.kan_shan_comment}</p></div>
          ) : null}
        </section>
      ) : <div className="panel loading-panel">正在整理这段人生的结局…</div>}

      <section className="ending-section">
        <div className="section-heading"><div><div className="eyebrow">YOUR DECISIONS</div><h2>这一路，你做过的选择</h2></div><span>{report?.decisions.length ?? 0} 次选择</span></div>
        <div className="decision-timeline">
          {report?.decisions.map((decision,index)=><article key={decision.node_id} className="decision-item"><span className="timeline-index">{String(index+1).padStart(2,"0")}</span><div><strong>{decision.event_summary}</strong><p>你选择了：{decision.choice_label}</p></div></article>)}
        </div>
      </section>

      <section className="ending-section">
        <div className="section-heading"><div><div className="eyebrow">SOURCE TRACE</div><h2>本局素材来源</h2></div><span>{report?.sources.length ?? 0} {adapter.mode === "demo" ? "条合成素材" : "条真实溯源"}</span></div>
        <p className="source-explain">{adapter.mode === "demo" ? "以下是本次演示路线使用的合成测试片段。它们不是知乎真实帖子，不提供虚构作者或原帖链接。" : "以下是本次路线实际经过的知乎真实来源记录，点击右侧链接可回看原帖。"}</p>
        <div className="source-list">{report?.sources.map((source)=><SourceCard key={source.source_id} source={source} />)}</div>
      </section>

      {run.branch_tree ? <section className="ending-section"><div className="section-heading"><div><div className="eyebrow">UNTAKEN ROADS</div><h2>你还没走过的路</h2></div><button className="text-link" onClick={()=>navigate(`/tree/${runId}`)}>展开完整分支图 →</button></div><div className="ending-tree-preview panel"><BranchTreeView tree={run.branch_tree} compact /></div></section> : null}
      {error ? <div className="form-error" role="alert">{error}</div> : null}
      <div className="ending-actions"><button className="btn btn-ghost" onClick={()=>navigate("/history")}>查看历史</button><button className="btn btn-primary btn-large" onClick={replay} disabled={busy}>{busy?"正在开启新周目…":"再走一次，选择另一条路 →"}</button></div>
    </div>
  );
}
