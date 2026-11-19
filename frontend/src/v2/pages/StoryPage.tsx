// 故事主流程：读一段第二人称叙事 -> 做选择 -> 引擎实时搜帖、拼接、子树补层 -> 结局。

import { useEffect } from "react";
import { useNavigate, useParams } from "react-router-dom";
import { useV2Store } from "../store";

function ParagraphText({ text }: { text: string }) {
  return <div className="v2-narrative">{(text || "").split(/\n\n+/).filter(Boolean).map((p, i) => <p key={i}>{p}</p>)}</div>;
}

export function V2StoryPage() {
  const { runId = "" } = useParams();
  const nav = useNavigate();
  const { run, node, ledger, busy, error, choose, resume } = useV2Store();

  useEffect(() => {
    if (!node && runId) resume(runId).catch(() => {});
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [runId]);

  useEffect(() => {
    if (run?.status === "completed") nav(`/v2/ending/${runId}`);
  }, [run?.status, runId, nav]);

  const onChoose = async (choiceId: string) => {
    if (!node) return;
    await choose(runId, node.node_id, choiceId);
  };

  return (
    <main className="v2-page">
      <div className="v2-topbar">
        <button className="v2-link" onClick={() => nav("/v2")}>← 首页</button>
        <span className="v2-meta">第 {node?.depth ?? 0} 步 · 第二人称叙事</span>
        <button className="v2-link" onClick={() => nav(`/v2/tree/${runId}`)}>分支地图</button>
        <button className="v2-link" onClick={() => nav(`/v2/ledger/${runId}`)}>故事账本</button>
      </div>

      {error && <p className="v2-error">{error}</p>}
      {busy && <p className="v2-busy">正在实时搜帖、拼接下一段…</p>}

      {node && (
        <section className="v2-card v2-story">
          <ParagraphText text={node.narrative} />
          {node.kan_shan && <blockquote className="v2-kanshan">看山：{node.kan_shan}</blockquote>}

          {node.source_ids.length > 0 && (
            <p className="v2-sources">本段取材于 {node.source_ids.length} 条真实知乎经历</p>
          )}

          {!node.is_ending && node.choices.length > 0 && (
            <div className="v2-choices">
              <h3 className="v2-h3">接下来，你走哪条路？</h3>
              {node.choices.map((c) => (
                <button key={c.choice_id} className="v2-choice" disabled={busy}
                  onClick={() => onChoose(c.choice_id)}>
                  <span>{c.label}</span>
                  {c.hint && <small>{c.hint}</small>}
                </button>
              ))}
            </div>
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
