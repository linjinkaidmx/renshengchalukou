// 结局页：因果结局 + 本局真实原帖清单 + 开新周目。

import { useEffect, useState } from "react";
import { useNavigate, useParams } from "react-router-dom";
import { v2Api } from "../api";
import type { StoryRun } from "../types";

export function V2EndingPage() {
  const { runId = "" } = useParams();
  const nav = useNavigate();
  const [run, setRun] = useState<StoryRun | null>(null);

  useEffect(() => {
    v2Api.getRun(runId).then((r) => setRun(r.run)).catch(() => {});
  }, [runId]);

  return (
    <main className="v2-page">
      <div className="v2-topbar">
        <button className="v2-link" onClick={() => nav("/v2")}>← 首页</button>
        <span className="v2-meta">结局 · 一个周目</span>
        <button className="v2-link" onClick={() => nav(`/v2/tree/${runId}`)}>分支地图</button>
      </div>
      {!run ? <p>加载结局…</p> : (
        <>
          <section className="v2-card v2-story">
            <h2 className="v2-h2">后来</h2>
            {(run.ending_text || "（结局生成中）").split(/\n\n+/).filter(Boolean).map((p, i) => <p key={i}>{p}</p>)}
          </section>
          <section className="v2-card">
            <h2 className="v2-h2">本局走过的真实知乎经历（{run.sources.length} 条）</h2>
            <ul className="v2-list">
              {run.sources.map((s, i) => <li key={i}>{s.source_id} · 出现于 {s.node_id}</li>)}
            </ul>
          </section>
          <button className="v2-primary" onClick={() => nav("/v2")}>再走一条路（新周目）</button>
        </>
      )}
    </main>
  );
}
