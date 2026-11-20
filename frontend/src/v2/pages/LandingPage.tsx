// 首页 / 引导占位：前半段 AI 对话由组员实现，这里同时提供简短表单与 AskUser 卡片定调入口，
// 产出 GuideDraft 交给后端 /intent 接入点。

import { useState } from "react";
import { useNavigate } from "react-router-dom";
import { useAskUser } from "../../shared/ask/useAskUser";
import { v2Api } from "../api";
import { useV2Genres } from "../genres";
import { listSavedRunIds, useV2Store } from "../store";
import type {
  GuideChatMessage,
  GuideChatQuickOption,
  GuideDraft,
  WorldView,
} from "../types";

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
  const { genres } = useV2Genres();
  const [asking, setAsking] = useState(false);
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
  const [entryTab, setEntryTab] = useState<"chat" | "form">("form");
  const [chatMessages, setChatMessages] = useState<GuideChatMessage[]>([]);
  const [chatQuickOptions, setChatQuickOptions] = useState<GuideChatQuickOption[]>([]);
  const [chatInput, setChatInput] = useState("");
  const [chatBusy, setChatBusy] = useState(false);
  const [chatReady, setChatReady] = useState(false);
  const [chatDraft, setChatDraft] = useState<Partial<GuideDraft>>({});

  const currentGenre = genres.find((g) => g.genre_id === draft.genre) ?? genres[0];

  const initChatIfNeeded = async () => {
    if (chatMessages.length > 0 || chatBusy) return;
    setChatBusy(true);
    try {
      const res = await v2Api.guideChat([], chatDraft);
      setChatMessages([{ role: "assistant", content: res.reply }]);
      setChatQuickOptions(res.quick_options || []);
      setChatReady(Boolean(res.ready));
    } catch {
      setChatMessages([
        { role: "assistant", content: "你好！告诉我你想体验什么样的故事主题、题材感受和大概时长？" },
      ]);
    } finally {
      setChatBusy(false);
    }
  };

  const switchEntryTab = (next: "chat" | "form") => {
    setEntryTab(next);
    if (next === "chat") {
      void initChatIfNeeded();
    }
  };

  const sendChatMessage = async (rawText: string) => {
    const content = rawText.trim();
    if (!content || chatBusy) return;
    const nextHistory: GuideChatMessage[] = [...chatMessages, { role: "user", content }];
    setChatMessages(nextHistory);
    setChatInput("");
    setChatBusy(true);
    try {
      const res = await v2Api.guideChat(nextHistory, chatDraft);
      setChatMessages([...nextHistory, { role: "assistant", content: res.reply }]);
      setChatQuickOptions(res.quick_options || []);
      setChatReady(Boolean(res.ready));
      if (res.draft) {
        setChatDraft(res.draft);
        setDraft((prev) => ({
          ...prev,
          ...(res.draft.situation ? { situation: res.draft.situation } : {}),
          ...(res.draft.tone ? { tone: res.draft.tone } : {}),
          ...(res.draft.genre ? { genre: res.draft.genre } : {}),
          ...(res.draft.world ? { world: res.draft.world } : {}),
          ...(res.draft.duration_tier ? { duration_tier: res.draft.duration_tier } : {}),
          ...(res.draft.target_minutes ? { target_minutes: res.draft.target_minutes } : {}),
          ...(res.draft.duration_estimate ? { duration_estimate: res.draft.duration_estimate } : {}),
          ...(res.draft.extra_keywords?.length ? { extra_keywords: res.draft.extra_keywords } : {}),
        }));
      }
    } finally {
      setChatBusy(false);
    }
  };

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
      const runId = await createAndPrepareOpenings({
        ...draft,
        protagonist_description: protagonistDescription,
      });
      nav(`/v2/opening/${runId}`);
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
          每回合提供 5~6 页沉浸连载，选择不同题材将调用专属写作规范与节奏控制（10 分钟 ≈ 10 个抉择回合）。
        </p>
      </section>

      <section className="v2-card">
        <div className="v2-mode-tabs" role="tablist" aria-label="故事收集方式">
          <button
            type="button"
            role="tab"
            aria-selected={entryTab === "chat"}
            className={`v2-mode-tab ${entryTab === "chat" ? "on" : ""}`}
            onClick={() => switchEntryTab("chat")}
          >
            💬 AI 对话收集（推荐）
          </button>
          <button
            type="button"
            role="tab"
            aria-selected={entryTab === "form"}
            className={`v2-mode-tab ${entryTab === "form" ? "on" : ""}`}
            onClick={() => switchEntryTab("form")}
          >
            📝 快速表单 / AskUser
          </button>
        </div>

        {entryTab === "chat" ? (
          <div className="v2-chat-panel">
            <div className="v2-chat-summary">
              <span className="v2-step-pill done">世界观：{draft.world === "surreal" ? "超现实" : "现实本格"}</span>
              <span className={`v2-step-pill ${draft.situation ? "done" : ""}`}>
                主题：{draft.situation ? draft.situation.slice(0, 14) : "待确定"}
              </span>
              <span className={`v2-step-pill ${chatDraft.genre || draft.genre ? "done" : ""}`}>
                题材：{currentGenre?.label || draft.genre}
              </span>
              <span className="v2-step-pill done">
                时长：{draft.duration_estimate || `${draft.target_minutes ?? 10}分钟`}
              </span>
            </div>

            <div className="v2-chat-log" aria-live="polite">
              {chatMessages.map((m, idx) => (
                <div key={idx} className={`v2-chat-msg ${m.role}`}>
                  <span className="v2-chat-role">{m.role === "assistant" ? "看山引导" : "你"}</span>
                  <div className="v2-chat-bubble">{m.content}</div>
                </div>
              ))}
              {chatBusy && <p className="v2-busy">引导助手思考中…</p>}
            </div>

            {chatQuickOptions.length > 0 && (
              <div className="v2-chat-options">
                {chatQuickOptions.map((opt) => (
                  <button
                    key={opt.label}
                    type="button"
                    className="v2-chip"
                    disabled={chatBusy}
                    title={opt.description || opt.value}
                    onClick={() => sendChatMessage(opt.value)}
                  >
                    {opt.label}
                  </button>
                ))}
              </div>
            )}

            <div className="v2-chat-input-row">
              <input
                type="text"
                className="v2-input"
                placeholder="输入你的想法，例如：我想体验30岁裸辞去小城市开咖啡馆，悬疑带点克制，10分钟"
                value={chatInput}
                disabled={chatBusy}
                onChange={(e) => setChatInput(e.target.value)}
                onKeyDown={(e) => {
                  if (e.key === "Enter" && !e.shiftKey) {
                    e.preventDefault();
                    void sendChatMessage(chatInput);
                  }
                }}
              />
              <button
                type="button"
                className="v2-pager-btn primary"
                disabled={chatBusy || !chatInput.trim()}
                onClick={() => void sendChatMessage(chatInput)}
              >
                发送
              </button>
            </div>

            {error && <p className="v2-error">{error}</p>}
            <button
              className="v2-primary"
              disabled={busy || asking || !draft.situation.trim()}
              onClick={start}
            >
              {asking
                ? "正在确认主角外貌…"
                : busy
                  ? "正在搜寻 Top 5 并生成 3 个开头…"
                  : chatReady
                    ? "属性已齐备 · 开始生成 3 个开头 →"
                    : "按当前设定直接生成 3 个开头 →"}
            </button>
          </div>
        ) : (
          <>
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
            <button className="v2-primary" disabled={busy || asking || !draft.situation.trim()} onClick={start}>
              {asking ? "正在确认主角外貌…" : busy ? "正在铺开故事…" : "开始这段人生"}
            </button>
          </>
        )}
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
