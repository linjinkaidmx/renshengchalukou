import { useState } from "react";
import { useNavigate, useParams } from "react-router-dom";
import { CHARACTER_OPTIONS, DURATION_OPTIONS, EVENT_OPTIONS, GENRE_OPTIONS, TOPIC_OPTIONS } from "../features/intent/intent.options";
import { answersFromIntent } from "../features/intent/intent.normalizer";
import { useStoryStore } from "../features/story/useStoryStore";

export function IntentReviewPage() {
  const { runId = "" } = useParams();
  const navigate = useNavigate();
  const { state, adapter, setOpeningCandidates, setWizard, setEditingRunId } = useStoryStore();
  const run = state.runs.find((item) => item.run_id === runId);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  if (!run) return <div className="page-narrow empty-state panel"><h2>没有找到这段故事</h2><button className="btn btn-primary" onClick={()=>navigate("/")}>返回首页</button></div>;

  const intent = run.intent;
  const labels = (ids: string[], options: {id:string;label:string}[]) => ids.map((id) => options.find((item) => item.id === id)?.label ?? id);
  const generate = async () => {
    setBusy(true); setError("");
    try {
      const openings = await adapter.searchOpenings(intent);
      if (!openings.length) {
        setError("当前演示素材没有满足这些限定的完整路线。可以返回调整主题或人物、事件限定。");
        return;
      }
      await setOpeningCandidates(runId, openings);
      navigate(`/opening/${runId}`);
    } catch (reason) { setError(reason instanceof Error ? reason.message : "开场检索失败。"); }
    finally { setBusy(false); }
  };
  const edit = () => {
    setWizard(answersFromIntent(intent));
    setEditingRunId(runId);
    navigate("/guide/1");
  };

  return (
    <div className="page-narrow review-page">
      <div className="eyebrow">INTENT READY</div>
      <h1 className="page-heading">你的故事意图，已经整理好了。</h1>
      <p className="page-lead">先确认这次想经历的方向。开场生成前仍可返回微调。</p>
      <section className="intent-summary panel">
        <div className="summary-block">
          <span className="summary-label">故事主题</span>
          <div className="summary-tags">{labels(intent.topic_tags,TOPIC_OPTIONS).length ? labels(intent.topic_tags,TOPIC_OPTIONS).map(x=><span className="tag tag-blue" key={x}>{x}</span>) : <span className="tag">完全随机</span>}</div>
        </div>
        <div className="summary-block">
          <span className="summary-label">体验时长</span>
          <strong>{DURATION_OPTIONS.find(x=>x.id===intent.duration_tier)?.label} · {intent.target_decisions[0]}—{intent.target_decisions[1]} 次选择</strong>
        </div>
        <div className="summary-block">
          <span className="summary-label">故事类型</span>
          <div className="summary-tags">{intent.genre_tags.length ? labels(intent.genre_tags,GENRE_OPTIONS).map(x=><span className="tag" key={x}>{x}</span>) : <span className="tag">不限类型</span>}</div>
        </div>
        <div className="summary-block">
          <span className="summary-label">人物与事件限定</span>
          {intent.required_character_tags.length || intent.excluded_character_tags.length || intent.required_event_tags.length || intent.excluded_event_tags.length || intent.protagonist_gender_preference !== "no_preference" ? (
            <div className="summary-constraints">
              {intent.protagonist_gender_preference !== "no_preference" ? <span>主角性别：{intent.protagonist_gender_preference==="male"?"男性":"女性"}</span> : null}
              {labels(intent.required_character_tags,CHARACTER_OPTIONS).map(x=><span className="constraint-positive" key={`c+${x}`}>希望出现 · {x}</span>)}
              {labels(intent.excluded_character_tags,CHARACTER_OPTIONS).map(x=><span className="constraint-negative" key={`c-${x}`}>不希望出现 · {x}</span>)}
              {labels(intent.required_event_tags,EVENT_OPTIONS).map(x=><span className="constraint-positive" key={`e+${x}`}>希望出现 · {x}</span>)}
              {labels(intent.excluded_event_tags,EVENT_OPTIONS).map(x=><span className="constraint-negative" key={`e-${x}`}>不希望出现 · {x}</span>)}
            </div>
          ) : <span className="muted">未设置限定</span>}
        </div>
      </section>
      <div className="review-note"><span>i</span><p>系统会先筛选满足硬性主题、人物和事件条件的路线；故事类型与第二主题作为软偏好排序。{adapter.mode === "demo" ? "当前使用独立 synthetic_test 合成素材，非知乎真实帖子。" : "真实模式只使用通过原文、授权、人工审核、隐私审核、发布和撤回门禁的素材。"}</p></div>
      {error ? <div className="form-error" role="alert">{error}</div> : null}
      <div className="review-actions">
        <button className="btn btn-ghost" onClick={edit}>← 返回微调</button>
        <button className="btn btn-primary btn-large" onClick={generate} disabled={busy}>{busy ? "正在筛选路线…" : "生成故事开场 →"}</button>
      </div>
    </div>
  );
}
