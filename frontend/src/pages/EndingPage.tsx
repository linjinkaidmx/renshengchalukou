import { useEffect, useState } from "react";
import { useNavigate, useParams } from "react-router-dom";
import { useStoryStore } from "../features/story/useStoryStore";
import type { PlaythroughReport } from "../features/story/story.types";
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
      {report?.ending_node ? (
        <section className="ending-card panel">
          <div className="ending-stamp">本周目结局</div>
          <div className="ending-title">{report.ending_node.event_summary}</div>
          <ParagraphText className="ending-text serif" text={report.ending_node.narrative_text} />
          <div className="kan-shan-comment ending-comment"><span className="kan-shan-mark">山</span><p>{report.ending_node.kan_shan_comment}</p></div>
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
