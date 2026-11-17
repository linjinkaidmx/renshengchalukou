import { useLayoutEffect } from "react";
import { useNavigate, useParams } from "react-router-dom";
import { useStoryStore } from "../features/story/useStoryStore";
import { BranchTreeView } from "../components/BranchTreeView";

export function BranchMapPage() {
  const { runId = "" } = useParams();
  const navigate = useNavigate();
  useLayoutEffect(() => {
    window.scrollTo(0, 0);
    document.documentElement.scrollTop = 0;
    document.body.scrollTop = 0;
  }, []);
  const { state } = useStoryStore();
  const run = state.runs.find((item) => item.run_id === runId);
  if (!run || !run.branch_tree) return <div className="page-narrow empty-state panel"><h2>分支地图还没有生成</h2><button className="btn btn-primary" onClick={()=>navigate("/")}>返回首页</button></div>;
  const back = run.status === "completed" ? `/ending/${runId}` : `/story/${runId}`;
  return (
    <div className="page branch-page">
      <div className="branch-page-heading">
        <div><div className="eyebrow">THE STORY TREE</div><h1 className="page-heading">{run.title}</h1><p className="page-lead">已生成的路线都会留在这里。当前路线高亮显示，未选择的分支仍可在新周目探索。</p></div>
        <button className="btn btn-secondary" onClick={()=>navigate(back)}>← 返回故事</button>
      </div>
      <section className="panel branch-panel"><BranchTreeView tree={run.branch_tree} /></section>
      <div className="branch-footer-note">分支图只记录已经生成的故事节点与选择关系，不会把线性幕次伪装成完整分支。</div>
    </div>
  );
}
