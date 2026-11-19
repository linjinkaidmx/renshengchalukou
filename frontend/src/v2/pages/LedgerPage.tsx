// 故事账本：展示三张表（人物/时间线/事件）+ 身份锚 + 因果账本，让"不跑偏"可见。

import { useEffect, useState } from "react";
import { useNavigate, useParams } from "react-router-dom";
import { v2Api } from "../api";
import type { Ledger } from "../types";

export function V2LedgerPage() {
  const { runId = "" } = useParams();
  const nav = useNavigate();
  const [ledger, setLedger] = useState<Ledger | null>(null);

  useEffect(() => {
    v2Api.getLedger(runId).then((r) => setLedger(r.ledger)).catch(() => {});
  }, [runId]);

  return (
    <main className="v2-page">
      <div className="v2-topbar">
        <button className="v2-link" onClick={() => nav(`/v2/story/${runId}`)}>← 回到故事</button>
        <span className="v2-meta">故事账本 · 三张表</span>
      </div>
      {!ledger ? <p>加载账本…</p> : (
        <>
          <section className="v2-card">
            <h2 className="v2-h2">身份锚（开局浇死，全程不变）</h2>
            <p>主角：{ledger.anchor.protagonist_name} · {ledger.anchor.gender} · {ledger.anchor.age}</p>
            <p>身世：{ledger.anchor.background || "未定"} · 身份：{ledger.anchor.identity || "未定"}</p>
            <p>世界观：{ledger.anchor.world === "realistic" ? "现实本格" : "超现实变革"} · 人称：第二人称「你」</p>
          </section>

          <section className="v2-card">
            <h2 className="v2-h2">人物表（{ledger.persons.length}）</h2>
            <ul className="v2-list">
              {ledger.persons.map((p) => (
                <li key={p.person_id}><b>{p.name}</b> · {p.role} · {p.gender} {p.age}{p.locked && " · 已锁定"}</li>
              ))}
            </ul>
          </section>

          <section className="v2-card">
            <h2 className="v2-h2">时间线表（{ledger.timeline.length}）</h2>
            <ol className="v2-list">
              {ledger.timeline.slice(-12).map((t) => <li key={t.event_id}>{t.seq}. {t.description}</li>)}
            </ol>
          </section>

          <section className="v2-card">
            <h2 className="v2-h2">事件表（{ledger.events.length}）</h2>
            <ul className="v2-list">
              {ledger.events.slice(-12).map((e) => <li key={e.fact_id}>{e.fact}（来源 {e.source_ids.length} 条）</li>)}
            </ul>
          </section>

          <section className="v2-card">
            <h2 className="v2-h2">因果账本</h2>
            <ul className="v2-list">
              {ledger.causality.slice(-8).map((c, i) => <li key={i}>{c}</li>)}
            </ul>
          </section>
        </>
      )}
    </main>
  );
}
