// 故事账本：展示三张表（人物/时间线/事件）+ 定基文主人公原型/防 OOC 红线 + 收集原帖与分支点蓝图。

import { useEffect, useMemo, useState } from "react";
import { useNavigate, useParams } from "react-router-dom";
import { v2Api } from "../../shared/api";
import type { CharacterProfile, Ledger, StoryBlueprint } from "../../shared/types";
import { NarratorVoiceSelector, VoiceSelector } from "../voice/VoiceSelector";
import { createVoiceProvider } from "../voice/voiceProviderFactory";

export function V2LedgerPage() {
  const { runId = "" } = useParams();
  const nav = useNavigate();
  const [ledger, setLedger] = useState<Ledger | null>(null);
  const [blueprint, setBlueprint] = useState<StoryBlueprint | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [loadKey, setLoadKey] = useState(0);
  const voiceProvider = useMemo(() => createVoiceProvider(), []);

  useEffect(() => {
    return () => {
      voiceProvider.dispose?.();
    };
  }, [voiceProvider]);

  useEffect(() => {
    setError(null);
    setLedger(null);
    setBlueprint(null);
    Promise.all([
      v2Api.getLedger(runId).then((r) => setLedger(r.ledger)),
      v2Api.getBlueprint(runId).then((r) => setBlueprint(r.blueprint)),
    ]).catch(() => setError("账本加载失败，请重试"));
  }, [runId, loadKey]);

  const proto = blueprint?.protagonist_prototype;
  const updateVoiceProfile = (profile: CharacterProfile) => {
    setLedger((current) => current ? {
      ...current,
      characterProfiles: (current.characterProfiles ?? []).map((item) =>
        item.characterId === profile.characterId ? profile : item,
      ),
      persons: current.persons.map((person) =>
        person.person_id === profile.characterId ? { ...person, voice_id: profile.voiceId } : person,
      ),
    } : current);
  };

  return (
    <main className="v2-page is-xuan-theme v2-ledger-page">
      <div className="v2-topbar">
        <button className="v2-link" onClick={() => nav(`/v2/story/${runId}`)}>← 回到故事</button>
        <span className="v2-meta">故事账本 · 三张表 & 流水线蓝图</span>
      </div>
      {error ? (
        <div className="v2-card v2-recovery">
          <p className="v2-recovery-detail">{error}</p>
          <div className="v2-recovery-actions">
            <button className="v2-primary" onClick={() => setLoadKey((k) => k + 1)}>重试</button>
          </div>
        </div>
      ) : !ledger ? <div className="v2-card"><p className="v2-busy">正在翻开故事账本…</p></div> : (
        <>
          <section className="v2-card">
            <h2 className="v2-h2">身份锚（开局浇死，全程不变）</h2>
            <p>主角：{ledger.anchor.protagonist_name} · {ledger.anchor.gender} · {ledger.anchor.age}</p>
            <p>身世：{ledger.anchor.background || "未定"} · 身份：{ledger.anchor.identity || "未定"}</p>
            <p>世界观：{ledger.anchor.world === "realistic" ? "现实本格" : "超现实变革"} · 人称：第二人称「你」</p>
          </section>

          {proto && (
            <section className="v2-card">
              <h2 className="v2-h2">定基文主人公原型与防 OOC 红线</h2>
              <p>性格特征：{proto.personality_traits.join("、") || "未指定"}</p>
              <p>决策风格：{proto.decision_style || "未指定"}</p>
              <p>现实约束：{proto.resource_constraints.join("；") || "无"}</p>
              <h3 className="v2-h3">防 OOC 红线</h3>
              <ul className="v2-list">
                {proto.ooc_redlines.map((line, i) => <li key={i}>{line}</li>)}
              </ul>
            </section>
          )}

          {blueprint && blueprint.collected_posts.length > 0 && (
            <section className="v2-card">
              <h2 className="v2-h2">定基文与续集故事集（{blueprint.collected_posts.length} 篇）</h2>
              <ul className="v2-list">
                {blueprint.collected_posts.map((p, idx) => (
                  <li key={p.content_id}>
                    <span className="v2-badge">{idx === 0 ? "定基文" : `续集 ${idx}`}</span>{" "}
                    <b>{p.title || p.content_id}</b>（{p.content_text.length} 字）
                  </li>
                ))}
              </ul>
              {blueprint.polish_notes && (
                <p className="v2-genre-hint">润色与基调评估（{blueprint.tone_alignment_score}）：{blueprint.polish_notes}</p>
              )}
            </section>
          )}

          {blueprint && blueprint.branch_points.length > 0 && (
            <section className="v2-card">
              <h2 className="v2-h2">Catch 转折点子 Agent 分支档案（{blueprint.branch_points.length}）</h2>
              <ul className="v2-list">
                {blueprint.branch_points.map((bp) => (
                  <li key={bp.branch_id}>
                    <b>分支点 {bp.order}：</b>
                    之前：{bp.what_happened_before.slice(0, 50)} ｜ 背景：{bp.background.slice(0, 45)} ｜ 触发：{bp.decision_trigger.slice(0, 50)}
                  </li>
                ))}
              </ul>
            </section>
          )}

          {blueprint && blueprint.branch_retrieval_logs && blueprint.branch_retrieval_logs.length > 0 && (
            <section className="v2-card">
              <h2 className="v2-h2">游玩期分支动态二次检索日志（{blueprint.branch_retrieval_logs.length}）</h2>
              <ul className="v2-list">
                {blueprint.branch_retrieval_logs.map((item, idx) => (
                  <li key={idx}>
                    <span className="v2-badge">{item.matched ? `命中(${item.source})` : "回退续写"}</span>{" "}
                    第 {item.step_index} 步{item.is_custom_choice ? "[自定义]" : ""}「{item.chosen_from_label}」→ {item.reason}
                  </li>
                ))}
              </ul>
            </section>
          )}

          <section className="v2-card">
            <h2 className="v2-h2">人物表（{ledger.persons.length}）</h2>
            <ul className="v2-list">
              {ledger.persons.map((p) => {
                const roleLabel =
                  p.role === "protagonist"
                    ? "主角"
                    : p.role === "supporting"
                      ? "配角"
                      : p.role || "配角";
                const relEntries = Object.values(p.relationships ?? {}).filter(Boolean);
                const latestBehavior =
                  p.observed_behaviors && p.observed_behaviors.length > 0
                    ? p.observed_behaviors.slice(-1)[0]
                    : "";
                return (
                  <li key={p.person_id}>
                    <b>{p.name}</b> · {roleLabel}
                    {p.identity ? `(${p.identity})` : ""}
                    {p.gender ? ` · ${p.gender}` : ""}
                    {p.age ? ` · ${p.age}` : ""}
                    {relEntries.length > 0 ? ` · 关系：${relEntries.join(" / ")}` : ""}
                    {p.traits.length > 0 ? ` · 性格特征：${p.traits.join("、")}` : ""}
                    {latestBehavior ? ` · 近期举动：${latestBehavior}` : ""}
                    {p.locked && " · 已锁定"}
                  </li>
                );
              })}
            </ul>
          </section>

          <section className="v2-card">
            <h2 className="v2-h2">人物音色绑定</h2>
            <p className="v2-genre-hint">可分别设置旁白和已出场人物的音色并点击试听；设备没有对应音色时，播放自动回退到默认旁白。</p>
            <div className="voice-profile-list">
              <div className="voice-profile-row">
                <div>
                  <b>故事旁白</b>
                  <small>未匹配到特定人物说话的叙述正文</small>
                </div>
                <NarratorVoiceSelector provider={voiceProvider} />
              </div>
              {(ledger.characterProfiles ?? []).map((profile) => (
                <div className="voice-profile-row" key={profile.characterId}>
                  <div>
                    <b>{profile.name}</b>
                    <small>{profile.role}</small>
                  </div>
                  <VoiceSelector
                    runId={runId}
                    character={profile}
                    provider={voiceProvider}
                    onUpdated={updateVoiceProfile}
                  />
                </div>
              ))}
            </div>
          </section>

          <section className="v2-card">
            <h2 className="v2-h2">时间线表（{ledger.timeline.length}）</h2>
            <ol className="v2-list">
              {ledger.timeline.slice(-12).map((t) => (
                <li key={t.event_id}>
                  {t.seq}. {t.when ? <span className="v2-badge">{t.when}</span> : null} {t.description}
                </li>
              ))}
            </ol>
          </section>

          <section className="v2-card">
            <h2 className="v2-h2">事件表（{ledger.events.length}）</h2>
            <ul className="v2-list">
              {ledger.events.slice(-12).map((e) => (
                <li key={e.fact_id}>
                  {e.fact}（来源 {e.source_ids.length} 条）
                  {e.cause ? ` · 因果：${e.cause}` : ""}
                  {e.added_tags && e.added_tags.length > 0 ? ` · 状态+[${e.added_tags.join(",")}]` : ""}
                </li>
              ))}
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
