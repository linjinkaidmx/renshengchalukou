import { useEffect, useMemo, useState } from "react";
import { useNavigate, useParams } from "react-router-dom";
import { useStoryStore } from "../features/story/useStoryStore";
import { SourceCard } from "../components/SourceCard";
import { ParagraphText } from "../components/ParagraphText";

export function OpeningPage() {
  const { runId = "" } = useParams();
  const navigate = useNavigate();
  const { state, adapter, setOpeningCandidates, setPreviewOpening, confirmOpening } = useStoryStore();
  const run = state.runs.find((item) => item.run_id === runId);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");

  useEffect(() => {
    if (!run || run.opening_candidates.length) return;
    let cancelled = false;
    adapter.searchOpenings(run.intent, runId).then((items) => {
      if (!cancelled) return setOpeningCandidates(runId, items);
    }).catch((reason) => { if (!cancelled) setError(reason instanceof Error ? reason.message : "无法生成开场。"); });
    return () => { cancelled = true; };
  }, [adapter, run, runId, setOpeningCandidates]);

  const selected = useMemo(() => run?.opening_candidates.find((item) => item.opening_id === run.preview_opening_id) ?? run?.opening_candidates[0], [run]);
  if (!run) return <div className="page-narrow empty-state panel"><h2>没有找到这段故事</h2><button className="btn btn-primary" onClick={()=>navigate("/")}>返回首页</button></div>;

  const changeOpening = async () => {
    if (run.opening_candidates.length < 2 || !selected) return;
    const index = run.opening_candidates.findIndex((item) => item.opening_id === selected.opening_id);
    const next = run.opening_candidates[(index + 1) % run.opening_candidates.length];
    await setPreviewOpening(runId, next.opening_id);
  };
  const confirm = async () => {
    if (!selected) return;
    setBusy(true); setError("");
    try {
      await confirmOpening(runId, selected.opening_id);
      navigate(`/story/${runId}`);
    } catch (reason) { setError(reason instanceof Error ? reason.message : "确认开局失败。"); }
    finally { setBusy(false); }
  };

  return (
    <div className="page-narrow opening-page">
      <div className="eyebrow">THE OPENING</div>
      <div className="opening-heading-row"><div><h1 className="page-heading">故事，从这里开始。</h1><p className="page-lead">先读一读这 {run.opening_candidates.length > 1 ? run.opening_candidates.length : 1} 个开场候选，选定最触动你的那篇作为定基文。</p></div><span className="opening-count">{run.opening_candidates.length ? `候选 ${run.opening_candidates.findIndex(x=>x.opening_id===selected?.opening_id)+1} / ${run.opening_candidates.length}` : "正在准备"}</span></div>
      {run.opening_candidates.length > 1 && (
        <div className="opening-candidates-strip" role="tablist" aria-label="三个开场候选">
          {run.opening_candidates.map((cand, idx) => {
            const active = cand.opening_id === selected?.opening_id;
            return (
              <button
                key={cand.opening_id}
                type="button"
                role="tab"
                aria-selected={active}
                className={`opening-cand-tab ${active ? "active" : ""}`}
                onClick={() => setPreviewOpening(runId, cand.opening_id)}
              >
                <span className="opening-cand-idx">开头 {idx + 1}</span>
                <strong className="opening-cand-title">{cand.title}</strong>
                <span className="opening-cand-excerpt">{cand.opening_text.slice(0, 44)}…</span>
              </button>
            );
          })}
        </div>
      )}
      {selected ? (
        <section className="opening-card panel">
          <div className="opening-card-top"><span className="tag tag-blue">故事开场</span><span className="opening-time">第一人称 · {adapter.mode === "demo" ? "synthetic_test 合成素材" : "已授权审核素材"}</span></div>
          <h2>{selected.title}</h2>
          <p className="opening-subtitle">{selected.subtitle}</p>
          <ParagraphText className="opening-text serif" text={selected.opening_text} />
          <div className="opening-source"><SourceCard source={selected.source_ref} compact /></div>
        </section>
      ) : <div className="panel empty-state"><p>正在根据你的意图筛选可玩的路线…</p></div>}
      {error ? <div className="form-error" role="alert">{error}</div> : null}
      <div className="opening-actions">
        <button className="btn btn-ghost" onClick={changeOpening} disabled={run.opening_candidates.length < 2}>↻ 换一个</button>
        <button className="btn btn-primary btn-large" onClick={confirm} disabled={!selected || busy}>{busy ? "正在进入故事…" : "确认开局 →"}</button>
      </div>
    </div>
  );
}
