import { useEffect, useState } from "react";
import { useNavigate } from "react-router-dom";
import { TOPIC_OPTIONS } from "../features/intent/intent.options";
import type { PlayableCatalog } from "../features/story/story.types";
import { useStoryStore } from "../features/story/useStoryStore";

function destination(run: {run_id:string;status:string}) {
  if (run.status === "intent") return `/intent/${run.run_id}`;
  if (run.status === "opening") return `/opening/${run.run_id}`;
  if (run.status === "completed") return `/ending/${run.run_id}`;
  return `/story/${run.run_id}`;
}

export function HistoryPage() {
  const navigate = useNavigate();
  const { state, adapter } = useStoryStore();
  const [catalog, setCatalog] = useState<PlayableCatalog | null>(null);

  useEffect(() => {
    let cancelled = false;
    adapter.getCatalog()
      .then((res) => { if (!cancelled) setCatalog(res); })
      .catch(() => {});
    return () => { cancelled = true; };
  }, [adapter]);

  const topicOptions = catalog?.topics.length ? catalog.topics : TOPIC_OPTIONS;
  const topicLabel = (id: string) => topicOptions.find((item) => item.id === id)?.label ?? id;

  return (
    <div className="page history-page">
      <div className="eyebrow">YOUR JOURNEY ARCHIVE</div>
      <h1 className="page-heading">走过的每一条路，都在这里。</h1>
      <p className="page-lead">故事会自动保存在当前浏览器。你可以继续未完成的体验，也可以回看已经抵达的结局。</p>
      {state.runs.length ? (
        <div className="history-list">
          {state.runs.map((run,index)=>(
            <article key={run.run_id} className="history-card panel">
              <div className="history-card-index">{String(index+1).padStart(2,"0")}</div>
              <div className="history-card-main">
                <div className="history-card-meta"><span className={run.status==="completed"?"history-status completed":"history-status"}>{run.status==="completed"?"已完成":run.status==="running"?"进行中":run.status==="opening"?"等待确认开场":"意图待确认"}</span><span>{new Date(run.updated_at).toLocaleString("zh-CN",{month:"2-digit",day:"2-digit",hour:"2-digit",minute:"2-digit"})}</span></div>
                <h2>{run.title}</h2>
                <p>{run.intent.topic_tags.length?run.intent.topic_tags.map(topicLabel).join(" · "):"完全随机"} · {run.intent.duration_tier==="quick"?"快速体验":run.intent.duration_tier==="deep"?"深度体验":"沉浸体验"}</p>
                <small>{run.branch_tree ? `已保留 ${Object.keys(run.branch_tree.nodes).length} 个节点 · ${run.branch_tree.playthroughs.length} 个周目` : "故事路线尚未生成"}</small>
              </div>
              <button className="btn btn-secondary history-open" onClick={()=>navigate(destination(run))}>{run.status==="completed"?"回看结局":"继续体验"} <span>→</span></button>
            </article>
          ))}
        </div>
      ) : (
        <div className="empty-history panel"><div className="empty-history-icon">↗</div><h2>这里还没有故事</h2><p>用一段话描述想体验的故事，系统会一次性整理偏好；候选帖子由上游提供。</p><button className="btn btn-primary" onClick={()=>navigate("/guide")}>描述故事偏好 →</button></div>
      )}
    </div>
  );
}
