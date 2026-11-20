// 首页 / 引导占位：前半段 AI 对话由组员实现，这里先用一个简洁的引导表单收集同样的字段，
// 产出 GuideDraft 交给后端 /intent 接入点。组员对话完成后只要把它的产出塞进 create(draft) 即可。

import { useState } from "react";
import { useNavigate } from "react-router-dom";
import { useAskUser } from "../../features/ask/useAskUser";
import { listSavedRunIds, useV2Store } from "../store";
import type { GuideDraft, WorldView } from "../types";

const TONE_OPTIONS = ["克制、真实", "温暖、释然", "压抑、纠结", "痛快、逆风翻盘"];
const LENGTH_OPTIONS: Array<{ value: GuideDraft["duration_tier"]; label: string }> = [
  { value: "short", label: "短（约 5 次选择）" },
  { value: "medium", label: "中（约 9 次选择）" },
  { value: "long", label: "长（约 14 次选择）" },
];

export function V2LandingPage() {
  const nav = useNavigate();
  const { ask } = useAskUser();
  const { create, busy, error } = useV2Store();
  const [asking, setAsking] = useState(false);
  const [draft, setDraft] = useState<GuideDraft>({
    situation: "", tone: "克制、真实", takeaway: "", duration_tier: "medium",
    extra_keywords: [], world: "realistic" as WorldView,
  });
  const [saved] = useState<string[]>(() => listSavedRunIds());

  const start = async () => {
    if (!draft.situation.trim() || asking || busy) return;
    const question = "你希望主角外表是什么样子？可以直接描述年龄、发型、穿着、体态、气质；模糊的要求也可以先原样说出来。";
    setAsking(true);
    try {
      const response = await ask({
        requestId: `protagonist-appearance-${Date.now()}`,
        questions: [{
          question,
          header: "主角外貌",
          options: [
            { label: "交给 AI 设定", description: "根据故事背景生成基础外貌；没有依据的年龄和性别会保持未知。" },
            { label: "按我输入的描述", description: "可以在下方自由输入框写下外貌细节，原话会保留。" },
          ],
        }],
      });
      const answerValue = response.answers[question];
      const answerText = Array.isArray(answerValue) ? answerValue[0] : answerValue;
      const defaults = new Set(["交给 AI 设定", "按我输入的描述", "Other"]);
      const freeText = response.response && !defaults.has(response.response.trim())
        ? response.response
        : (typeof answerText === "string" && !defaults.has(answerText.trim()) ? answerText : "");
      const protagonistDescription = response.dismissed ? "" : freeText;
      const runId = await create({ ...draft, protagonist_description: protagonistDescription });
      nav(`/v2/story/${runId}`);
    } finally {
      setAsking(false);
    }
  };

  return (
    <main className="v2-page">
      <section className="v2-hero">
        <h1>人生岔路口</h1>
        <p className="v2-tagline">每一条路，都是一段真实活过的人生。</p>
        <p className="v2-note">
          说明：引导对话入口由另一位组员开发中。此处先用简短表单收集同样的信息，
          接口已按蓝图对齐，对话代码接进来即可替换本表单。
        </p>
      </section>

      <section className="v2-card">
        <label className="v2-label">你想经历一个什么样的故事？</label>
        <textarea
          className="v2-input v2-textarea"
          placeholder="例如：想裸辞又怕空窗期，纠结要不要接手朋友的小店……"
          value={draft.situation}
          onChange={(e) => setDraft({ ...draft, situation: e.target.value })}
        />

        <label className="v2-label">想要什么感觉？</label>
        <div className="v2-chip-row">
          {TONE_OPTIONS.map((t) => (
            <button key={t} className={`v2-chip ${draft.tone === t ? "on" : ""}`}
              onClick={() => setDraft({ ...draft, tone: t })}>{t}</button>
          ))}
        </div>

        <label className="v2-label">世界观</label>
        <div className="v2-chip-row">
          <button className={`v2-chip ${draft.world === "realistic" ? "on" : ""}`}
            onClick={() => setDraft({ ...draft, world: "realistic" })}>现实本格</button>
          <button className={`v2-chip ${draft.world === "surreal" ? "on" : ""}`}
            onClick={() => setDraft({ ...draft, world: "surreal" })}>超现实变革</button>
        </div>

        <label className="v2-label">想体验多久？</label>
        <div className="v2-chip-row">
          {LENGTH_OPTIONS.map((o) => (
            <button key={o.value} className={`v2-chip ${draft.duration_tier === o.value ? "on" : ""}`}
              onClick={() => setDraft({ ...draft, duration_tier: o.value })}>{o.label}</button>
          ))}
        </div>

        {error && <p className="v2-error">{error}</p>}
        <button className="v2-primary" disabled={busy || asking || !draft.situation.trim()} onClick={start}>
          {asking ? "正在确认主角外貌…" : busy ? "正在铺开故事…" : "开始这段人生"}
        </button>
      </section>

      {saved.length > 0 && (
        <section className="v2-card">
          <h2 className="v2-h2">继续上次的故事</h2>
          <ul className="v2-list">
            {saved.map((id) => (
              <li key={id}>
                <button className="v2-link" onClick={() => nav(`/v2/story/${id}`)}>{id}</button>
              </li>
            ))}
          </ul>
        </section>
      )}
    </main>
  );
}
