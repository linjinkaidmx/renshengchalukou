// 首页 / 引导占位：前半段 AI 对话由组员实现，这里同时提供简短表单与 AskUser 卡片定调入口，
// 产出 GuideDraft 交给后端 /intent 接入点。

import { useEffect, useState } from "react";
import { useNavigate } from "react-router-dom";
import { useAskUser } from "../../features/ask/useAskUser";
import { v2Api } from "../api";
import { listSavedRunIds, useV2Store } from "../store";
import type { GenreOption, GuideDraft, WorldView } from "../types";

const DEFAULT_GENRES: GenreOption[] = [
  { genre_id: "realistic", label: "现实·克制", tone_hint: "克制、真实", description: "克制白描、真实数字与职场/生活质感，用细节推动选择" },
  { genre_id: "romance", label: "言情·温情", tone_hint: "温情、心动、细腻", description: "言情细腻推拉、心动细节与对白潜台词，情感按台阶升温" },
  { genre_id: "healing", label: "治愈·释然", tone_hint: "温暖、释然", description: "温情治愈慢镜头、小事件大温度，人与人的真实靠近与释然" },
  { genre_id: "angst", label: "虐心·纠结", tone_hint: "压抑、纠结", description: "克制钝痛与真实两难，没有纯坏人，每个选择都有重量" },
  { genre_id: "uplift", label: "爽文·逆袭", tone_hint: "痛快、逆风翻盘", description: "先抑后扬、有现实逻辑的痛快反击与逆风翻盘" },
  { genre_id: "suspense", label: "悬疑·推理", tone_hint: "悬疑、烧脑、步步紧逼", description: "公平线索、信息控制与步步紧逼的反转钩子" },
  { genre_id: "horror", label: "恐怖·惊悚", tone_hint: "恐怖、惊悚、细思极恐", description: "日常中渗入异常、感官惊悚与留白恐惧，细思极恐" },
  { genre_id: "fantasy", label: "奇幻·科幻", tone_hint: "奇幻、想象力、超现实", description: "规则先行、代价驱动的奇幻/科幻/冒险求生体验" },
];

const LENGTH_OPTIONS: Array<{ minutes: number; tier: GuideDraft["duration_tier"]; label: string }> = [
  { minutes: 5, tier: "short", label: "5 分钟（约 5 回合）" },
  { minutes: 10, tier: "medium", label: "10 分钟（约 10 回合）" },
  { minutes: 15, tier: "medium", label: "15 分钟（约 15 回合）" },
  { minutes: 20, tier: "long", label: "20 分钟（约 20 回合）" },
];

const ASK_TOPIC_PRESETS: Array<{ label: string; description: string; situation: string; keywords: string[] }> = [
  { label: "职场转型与裸辞", description: "辞职、空窗期、大厂抉择或转行试错", situation: "在工作瓶颈与生活压力之间考虑是否裸辞转型", keywords: ["裸辞", "职场"] },
  { label: "感情与恋爱关系", description: "暗恋、暧昧拉扯、异地恋或分手复合", situation: "面对一段让人反复心动又犹豫的感情关系，不知该靠近还是抽身", keywords: ["恋爱", "感情"] },
  { label: "家庭与亲情和解", description: "代际沟通、返乡还是留在大城市", situation: "家人催促与个人理想拉扯，回到家后在日常相处中重新理解彼此", keywords: ["家人", "陪伴"] },
  { label: "创业与副业开店", description: "合伙做小店、现金流压力与市场试探", situation: "决定合伙开一家小店，却在资金见底和合作分歧前陷入两难", keywords: ["创业", "开店"] },
  { label: "灵异怪谈与深夜异常", description: "老屋异响、都市怪谈或细思极恐的遭遇", situation: "搬进一间老屋后，半夜开始出现无法用常理解释的细微异常", keywords: ["灵异", "诡异"] },
  { label: "奇幻规则与生存考验", description: "超现实代价机制、时间异常或冒险求生", situation: "偶然触碰到一条隐秘的现实规则，每次使用都要付出真实代价", keywords: ["奇幻", "规则"] },
];

export function V2LandingPage() {
  const nav = useNavigate();
  const { ask } = useAskUser();
  const { createAndPrepareOpenings, busy, error } = useV2Store();
  const [genres, setGenres] = useState<GenreOption[]>(DEFAULT_GENRES);
  const [draft, setDraft] = useState<GuideDraft>({
    situation: "",
    tone: "克制、真实",
    takeaway: "",
    duration_tier: "medium",
    target_minutes: 10,
    duration_estimate: "10分钟",
    genre: "realistic",
    extra_keywords: [],
    world: "realistic" as WorldView,
  });
  const [saved] = useState<string[]>(() => listSavedRunIds());

  useEffect(() => {
    let cancelled = false;
    v2Api.listGenres()
      .then((res) => {
        if (!cancelled && Array.isArray(res.genres) && res.genres.length > 0) {
          setGenres(res.genres);
        }
      })
      .catch(() => {});
    return () => { cancelled = true; };
  }, []);

  const currentGenre = genres.find((g) => g.genre_id === draft.genre) ?? genres[0];

  const openAskUserSetup = async () => {
    const qTopic = "你想经历哪类生活处境或故事方向？";
    const qGenre = "希望故事整体是什么感受？（将匹配对应写作提示词规范）";
    const qDuration = "想体验多长时间？（每回合 5~6 页，约 1 分钟 1 回合）";
    const resp = await ask({
      requestId: `v2-landing-${Date.now()}`,
      questions: [
        {
          question: qTopic,
          header: "故事方向",
          options: ASK_TOPIC_PRESETS.map((t) => ({ label: t.label, description: t.description })),
        },
        {
          question: qGenre,
          header: "写作题材",
          options: genres.map((g) => ({
            label: g.label,
            description: g.description || g.tone_hint,
          })),
        },
        {
          question: qDuration,
          header: "体验时长",
          options: LENGTH_OPTIONS.map((o) => ({
            label: o.label,
            description: `全篇约 ${o.minutes} 个抉择回合，步步铺陈`,
          })),
        },
      ],
    });
    if (resp.dismissed) return;

    const topicVal = String(resp.answers[qTopic] ?? "").trim();
    const genreVal = String(resp.answers[qGenre] ?? "").trim();
    const durVal = String(resp.answers[qDuration] ?? "").trim();

    const matchedTopic = ASK_TOPIC_PRESETS.find((t) => t.label === topicVal);
    const matchedGenre = genres.find((g) => g.label === genreVal || g.genre_id === genreVal);
    const matchedLen = LENGTH_OPTIONS.find((o) => o.label === durVal);

    setDraft((prev) => {
      const nextGenreId = matchedGenre?.genre_id ?? prev.genre ?? "realistic";
      const nextWorld: WorldView =
        nextGenreId === "fantasy" || topicVal.includes("奇幻") || topicVal.includes("规则")
          ? "surreal"
          : prev.world ?? "realistic";
      return {
        ...prev,
        situation: matchedTopic
          ? matchedTopic.situation
          : topicVal || prev.situation,
        extra_keywords: matchedTopic
          ? matchedTopic.keywords
          : prev.extra_keywords,
        genre: nextGenreId,
        tone: matchedGenre?.tone_hint ?? (genreVal || prev.tone),
        world: nextWorld,
        duration_tier: matchedLen?.tier ?? prev.duration_tier,
        target_minutes: matchedLen?.minutes ?? prev.target_minutes,
        duration_estimate: matchedLen ? `${matchedLen.minutes}分钟` : prev.duration_estimate,
      };
    });
  };

  const start = async () => {
    if (!draft.situation.trim()) return;
    const runId = await createAndPrepareOpenings(draft);
    nav(`/v2/opening/${runId}`);
  };

  return (
    <main className="v2-page">
      <section className="v2-hero">
        <h1>人生岔路口</h1>
        <p className="v2-tagline">每一条路，都是一段真实活过的人生。</p>
        <p className="v2-note">
          每回合提供 5~6 页沉浸连载，选择不同题材将调用专属写作规范与节奏控制（10 分钟 ≈ 10 个抉择回合）。
        </p>
      </section>

      <section className="v2-card">
        <div className="v2-card-head">
          <label className="v2-label">你想经历一个什么样的故事？</label>
          <button type="button" className="v2-link" onClick={openAskUserSetup}>
            用 AskUser 卡片快速定调 →
          </button>
        </div>
        <textarea
          className="v2-input v2-textarea"
          placeholder="例如：想裸辞又怕空窗期，纠结要不要接手朋友的小店；或搬进老屋后半夜总听见楼上弹珠声……"
          value={draft.situation}
          onChange={(e) => setDraft({ ...draft, situation: e.target.value })}
        />

        <label className="v2-label">想要什么感觉？（决定整套写作提示词）</label>
        <div className="v2-chip-row">
          {genres.map((g) => (
            <button
              key={g.genre_id}
              type="button"
              className={`v2-chip ${draft.genre === g.genre_id ? "on" : ""}`}
              onClick={() => setDraft({ ...draft, genre: g.genre_id, tone: g.tone_hint })}
            >
              {g.label}
            </button>
          ))}
        </div>
        {currentGenre?.description && (
          <p className="v2-genre-hint">
            当前规范：{currentGenre.description}
          </p>
        )}

        <label className="v2-label">世界观</label>
        <div className="v2-chip-row">
          <button type="button" className={`v2-chip ${draft.world === "realistic" ? "on" : ""}`}
            onClick={() => setDraft({ ...draft, world: "realistic" })}>现实本格</button>
          <button type="button" className={`v2-chip ${draft.world === "surreal" ? "on" : ""}`}
            onClick={() => setDraft({ ...draft, world: "surreal" })}>超现实变革</button>
        </div>

        <label className="v2-label">想体验多久？</label>
        <div className="v2-chip-row">
          {LENGTH_OPTIONS.map((o) => (
            <button
              key={o.minutes}
              type="button"
              className={`v2-chip ${draft.target_minutes === o.minutes ? "on" : ""}`}
              onClick={() => setDraft({
                ...draft,
                duration_tier: o.tier,
                target_minutes: o.minutes,
                duration_estimate: `${o.minutes}分钟`,
              })}
            >
              {o.label}
            </button>
          ))}
        </div>

        {error && <p className="v2-error">{error}</p>}
        <button className="v2-primary" disabled={busy || !draft.situation.trim()} onClick={start}>
          {busy ? "正在铺开故事…" : "开始这段人生"}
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
