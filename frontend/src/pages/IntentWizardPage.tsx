import { useEffect, useMemo, useRef, useState } from "react";
import { useNavigate, useParams } from "react-router-dom";
import { validateAnswers, type ValidationCatalog } from "../features/intent/intent.validation";
import { useStoryStore } from "../features/story/useStoryStore";
import { useAskUser } from "../features/ask/useAskUser";
import { TagChip } from "../components/TagChip";
import type { IntentAnswers, DurationTier } from "../features/intent/intent.types";
import type { IntentCardsResponse } from "../features/story/story.types";

const steps = [
  { label: "故事主题", title: "这次想经历一个什么样的故事？", desc: "选择 1—2 个主题。第一个是主要方向，第二个作为辅助偏好。" },
  { label: "体验时长", title: "你想把这段故事走多远？", desc: "时长决定关键选择的数量，故事会在合适的位置自然收束。" },
  { label: "故事类型", title: "你更想体验哪种故事类型？", desc: "选择主要类型，也可以添加一个次要类型；不限则由素材决定。" },
  { label: "人物与事件", title: "有哪些人物或事件，希望出现或避开？", desc: "这是可选限定。跳过后，人物关系与事件都交给故事路线决定。" },
];

export function IntentWizardPage() {
  const { step: stepParam } = useParams();
  const step = Math.min(4, Math.max(1, Number(stepParam) || 1));
  const navigate = useNavigate();
  const { state, setWizard, createRun, updateIntent, adapter } = useStoryStore();
  const { ask } = useAskUser();
  const introAskedRef = useRef(false);
  const [preamble, setPreamble] = useState(() => sessionStorage.getItem("ask-user-preamble") ?? "");
  const [error, setError] = useState("");
  const [cardsResponse, setCardsResponse] = useState<IntentCardsResponse | null>(null);
  const [cardsError, setCardsError] = useState("");
  const answers = state.wizard;

  useEffect(() => {
    let cancelled = false;
    adapter.getIntentCards()
      .then((response) => { if (!cancelled) setCardsResponse(response); })
      .catch((reason) => { if (!cancelled) setCardsError(reason instanceof Error ? reason.message : "无法读取 Story Weaver 固定四题。"); });
    return () => { cancelled = true; };
  }, [adapter]);

  // Ask User：进入开场意图收集时，Agent 先反问一次收集方式与主题范围
  useEffect(() => {
    if (step !== 1 || introAskedRef.current) return;
    introAskedRef.current = true;
    if (sessionStorage.getItem("ask-intro-asked") === "1") return;
    sessionStorage.setItem("ask-intro-asked", "1");
    void (async () => {
      const modeQuestion = "开始收集意图前，你想怎么进行？";
      const scopeQuestion = "主题范围要怎么定？";
      const feelQuestion = "想要哪种叙事感受（匹配专属写作提示词）？";
      const resp = await ask({
        requestId: "intent-intro",
        questions: [
          {
            question: modeQuestion,
            header: "收集方式",
            options: [
              { label: "按引导题开始", description: "用下面四题快速收集，不需要额外补充" },
              { label: "我有背景想补充", description: "在下方输入你此刻的想法，AI 会记下来" },
            ],
          },
          {
            question: scopeQuestion,
            header: "主题范围",
            options: [
              { label: "自己挑主题", description: "由你在第一题选择 1—2 个主题" },
              { label: "完全随机", description: "把主题交给未知，直接进入随机开局" },
            ],
          },
          {
            question: feelQuestion,
            header: "叙事感受",
            options: [
              { label: "现实抉择 · 克制真实", description: "白描烟火气、真实数字与职场/生活质感" },
              { label: "温情治愈 · 细腻心动", description: "言情推拉或慢镜头治愈，重点写情感温度" },
              { label: "逆风翻盘 · 痛快爽文", description: "先抑后扬、有现实逻辑的底牌反击" },
              { label: "悬疑推理 · 步步反转", description: "公平线索、时间线漏洞与高密度信息感" },
              { label: "惊悚恐怖 · 灵异怪谈", description: "日常里渗入异常，靠细节和留白让人脊背发凉" },
              { label: "悲剧纠结 · 钝痛现实", description: "没有纯坏人的真实两难，每个选择都有重量" },
              { label: "先不定，后面再选", description: "跳到第 3 题时再慢慢挑故事类型" },
            ],
          },
        ],
      });
      if (resp.dismissed) return;

      // Other 自由文本会被写成答案值：非预设 label 的内容即用户补充的背景
      const modeAnswer = resp.answers[modeQuestion];
      if (typeof modeAnswer === "string" && modeAnswer !== "按引导题开始" && modeAnswer !== "我有背景想补充") {
        setPreamble(modeAnswer);
        sessionStorage.setItem("ask-user-preamble", modeAnswer);
      }

      const scopeAnswer = resp.answers[scopeQuestion];
      const patch: Partial<IntentAnswers> = {};
      if (scopeAnswer === "完全随机" && !answers.random) { patch.random = true; patch.topicTags = []; }
      if (scopeAnswer === "自己挑主题" && answers.random) patch.random = false;

      const feelAnswer = resp.answers[feelQuestion];
      const feelToGenre: Record<string, string> = {
        "现实抉择 · 克制真实": "realistic_choice",
        "温情治愈 · 细腻心动": "healing",
        "逆风翻盘 · 痛快爽文": "comeback",
        "悬疑推理 · 步步反转": "mystery",
        "惊悚恐怖 · 灵异怪谈": "horror",
        "悲剧纠结 · 钝痛现实": "tragedy",
      };
      if (typeof feelAnswer === "string" && feelToGenre[feelAnswer]) {
        patch.primaryGenre = feelToGenre[feelAnswer];
        patch.unlimitedGenre = false;
      }

      if (Object.keys(patch).length) setWizard({ ...answers, ...patch });
    })();
  }, [step, ask, answers, setWizard]);

  const card = (id: string) => cardsResponse?.cards.find((item) => item.card_id === id);
  const topicOptions = card("topic")?.options ?? [];
  const genreOptions = card("genre")?.options ?? [];
  const durationOptions = (card("duration")?.options ?? []).map((option) => {
    const parts = option.label.split(" · ");
    return { id: option.id as DurationTier, label: parts[0], detail: parts[1] ?? "", decisions: parts.slice(2).join(" · ") };
  });
  const restrictionSections = card("restrictions")?.sections ?? [];
  const section = (id: string) => restrictionSections.find((item) => item.id === id)?.options ?? [];
  const characterOptions = section("include_character_tags");
  const eventOptions = section("include_event_tags");
  const genderOptions = section("gender");
  const randomAvailable = topicOptions.some((item) => item.id === "random");
  const unlimitedOption = genreOptions.find((item) => item.id === "unlimited");
  const config = { ...steps[step - 1], title: card(["topic", "duration", "genre", "restrictions"][step - 1])?.title ?? steps[step - 1].title };

  const update = (patch: Partial<IntentAnswers>) => {
    setError("");
    setWizard({ ...answers, ...patch });
  };

  const toggleTopic = (tag: string) => {
    if (answers.random) update({ random: false, topicTags: [tag] });
    else update({ topicTags: answers.topicTags.includes(tag) ? answers.topicTags.filter((item) => item !== tag) : answers.topicTags.length < 2 ? [...answers.topicTags, tag] : [answers.topicTags[0], tag] });
  };

  const toggleGenre = (tag: string) => {
    if (answers.unlimitedGenre) update({ unlimitedGenre: false, primaryGenre: tag, secondaryGenre: null });
    else if (answers.primaryGenre === tag) update({ primaryGenre: answers.secondaryGenre, secondaryGenre: null });
    else if (answers.secondaryGenre === tag) update({ secondaryGenre: null });
    else if (!answers.primaryGenre) update({ primaryGenre: tag });
    else if (!answers.secondaryGenre) update({ secondaryGenre: tag });
    else update({ primaryGenre: tag, secondaryGenre: answers.primaryGenre });
  };

  const toggleConstraint = (key: "requiredCharacterTags" | "excludedCharacterTags" | "requiredEventTags" | "excludedEventTags", tag: string) => {
    const otherKey = ({
      requiredCharacterTags: "excludedCharacterTags",
      excludedCharacterTags: "requiredCharacterTags",
      requiredEventTags: "excludedEventTags",
      excludedEventTags: "requiredEventTags",
    } as const)[key];
    if (answers[otherKey].includes(tag)) {
      setError("同一标签不能同时设置为希望出现和不希望出现。");
      return;
    }
    const current = answers[key];
    update({ [key]: current.includes(tag) ? current.filter((item) => item !== tag) : [...current, tag], q4Skipped: false });
  };

  const skipQ4 = () => {
    update({ genderPreference: "no_preference", requiredCharacterTags: [], excludedCharacterTags: [], requiredEventTags: [], excludedEventTags: [], q4Skipped: true });
  };

  const activeCatalog = useMemo<ValidationCatalog | undefined>(() => {
    if (!cardsResponse) return undefined;
    const findCard = (id: string) => cardsResponse.cards.find((item) => item.card_id === id);
    const restrictionList = findCard("restrictions")?.sections ?? [];
    const findSection = (id: string) => restrictionList.find((item) => item.id === id)?.options ?? [];
    return {
      topics: (findCard("topic")?.options ?? []).filter((item) => item.id !== "random"),
      genres: (findCard("genre")?.options ?? []).filter((item) => item.id !== "unlimited"),
      characters: findSection("include_character_tags"),
      events: findSection("include_event_tags"),
    };
  }, [cardsResponse]);

  const errors = useMemo(() => validateAnswers(answers, activeCatalog), [answers, activeCatalog]);
  const canContinue = Boolean(cardsResponse) && !cardsError && (
    step === 1
      ? (answers.random ? randomAvailable : answers.topicTags.length > 0 && answers.topicTags.every((tag) => tag !== "random" && topicOptions.some((item) => item.id === tag)))
      : step === 2
        ? durationOptions.some((item) => item.id === answers.durationTier)
        : step === 3
          ? (answers.unlimitedGenre ? Boolean(unlimitedOption) : Boolean(answers.primaryGenre && genreOptions.some((item) => item.id === answers.primaryGenre)))
          : true
  );

  const next = async () => {
    setError("");
    if (!canContinue) return;
    if (step < 4) {
      navigate(`/guide/${step + 1}`);
      return;
    }
    const validation = validateAnswers(answers, activeCatalog);
    if (validation.length) {
      setError(validation[0]);
      return;
    }
    try {
      const intent = await adapter.validateIntent(answers);
      const userPreamble = preamble.trim() || undefined;
      const run = state.editingRunId
        ? await updateIntent(state.editingRunId, intent, userPreamble)
        : await createRun(intent, userPreamble);
      sessionStorage.removeItem("ask-user-preamble");
      navigate(`/intent/${run.run_id}`);
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "意图整理失败，请重试。");
    }
  };

  return (
    <div className="wizard-page page-narrow">
      <div className="wizard-topline">
        <button className="back-link" onClick={() => step === 1 ? navigate("/") : navigate(`/guide/${step - 1}`)}>← {step === 1 ? "返回首页" : "上一步"}</button>
        <span className="wizard-step-label">问题 {step} / 4</span>
      </div>
      <div className="wizard-progress" aria-label={`第 ${step} 题，共四题`}>
        {steps.map((item, index) => <span key={item.label} className={index < step ? "done" : ""} />)}
      </div>
      <section className="wizard-heading">
        <div className="eyebrow">BUILD YOUR STORY INTENT</div>
        <h1>{config.title}</h1>
        <p>{config.desc}</p>
      </section>
      {preamble ? <div className="review-note ask-preamble"><span>✎</span><p><strong>你补充的背景：</strong>{preamble}</p></div> : null}

      {cardsError ? <div className="form-error" role="alert">{cardsError}</div> : null}
      {adapter.mode === "api" && cardsResponse && !cardsResponse.playable_opening_available ? (
        <div className="form-error catalog-gate-notice" role="alert">
          {cardsResponse.notice ?? "当前暂无已授权审核的可玩素材。真实故事开局已暂停。"}
        </div>
      ) : null}
      {adapter.mode === "demo" ? <div className="demo-mode-note">演示模式 · 当前选项来自独立 synthetic_test 素材。</div> : null}
      {!cardsResponse && !cardsError ? <div className="panel loading-panel">正在从 Story Weaver Skill 读取固定四题…</div> : null}
      <section className="wizard-card panel">
        {step === 1 ? (
          <div className="wizard-options">
            <div className="option-grid topic-grid">
              {topicOptions.filter((option) => option.id !== "random").map((option) => (
                <button key={option.id} className={`topic-option ${answers.topicTags.includes(option.id) && !answers.random ? "selected" : ""}`} onClick={() => toggleTopic(option.id)} aria-pressed={answers.topicTags.includes(option.id) && !answers.random}>
                  <span className="option-check">{answers.topicTags.includes(option.id) && !answers.random ? "✓" : "＋"}</span>
                  <strong>{option.label}</strong><small>{option.description}</small>
                </button>
              ))}
            </div>
            <button className={`random-option ${answers.random ? "selected" : ""}`} onClick={() => update({ random: !answers.random, topicTags: [] })} aria-pressed={answers.random}>
              <span className="random-icon">✳</span><span><strong>完全随机</strong><small>把下一段人生交给未知</small></span><span className="random-arrow">→</span>
            </button>
            <div className="selection-hint">{answers.random ? "已选择随机开局" : `已选 ${answers.topicTags.length} / 2 个主题`}</div>
          </div>
        ) : null}

        {step === 2 ? (
          <div className="duration-grid">
            {durationOptions.map((option, index) => (
              <button key={option.id} className={`duration-option ${answers.durationTier === option.id ? "selected" : ""}`} onClick={() => update({ durationTier: option.id })} aria-pressed={answers.durationTier === option.id}>
                <span className="duration-index">0{index + 1}</span><strong>{option.label}</strong><b>{option.detail}</b><small>{option.decisions}</small>
                <span className="duration-radio">{answers.durationTier === option.id ? "✓" : ""}</span>
              </button>
            ))}
          </div>
        ) : null}

        {step === 3 ? (
          <div className="genre-selection">
            <div className="genre-grid">
              {genreOptions.filter((option) => option.id !== "unlimited").map((option) => {
                const primary = answers.primaryGenre === option.id;
                const secondary = answers.secondaryGenre === option.id;
                return <button key={option.id} className={`genre-option ${primary || secondary ? "selected" : ""}`} onClick={() => toggleGenre(option.id)} aria-pressed={primary || secondary}>
                  <span className="genre-rank">{primary ? "主要" : secondary ? "次要" : "类型"}</span><strong>{option.label}</strong><small>{option.description}</small>
                </button>;
              })}
            </div>
            <button className={`unlimited-option ${answers.unlimitedGenre ? "selected" : ""}`} onClick={() => update({ unlimitedGenre: !answers.unlimitedGenre, primaryGenre: null, secondaryGenre: null })} aria-pressed={answers.unlimitedGenre}>
              <span>✦</span><strong>不限类型</strong><small>让素材自己决定故事走向</small>
            </button>
            <div className="selection-hint">{answers.unlimitedGenre ? "不限制故事类型" : answers.primaryGenre ? `主要：${genreOptions.find(x=>x.id===answers.primaryGenre)?.label ?? ""}${answers.secondaryGenre ? ` · 次要：${genreOptions.find(x=>x.id===answers.secondaryGenre)?.label ?? ""}` : ""}` : "请选择一个主要类型"}</div>
          </div>
        ) : null}

        {step === 4 ? (
          <div className="restriction-form">
            <div className="restriction-section">
              <div className="restriction-title"><strong>人物关系</strong><small>希望出现 / 不希望出现</small></div>
              <div className="restriction-columns">
                <div><label>希望出现</label><div className="chip-wrap">{characterOptions.map((item)=><TagChip key={item.id} label={item.label} selected={answers.requiredCharacterTags.includes(item.id)} tone="positive" onClick={()=>toggleConstraint("requiredCharacterTags",item.id)}/>)}</div></div>
                <div><label>不希望出现</label><div className="chip-wrap">{characterOptions.map((item)=><TagChip key={item.id} label={item.label} selected={answers.excludedCharacterTags.includes(item.id)} tone="negative" onClick={()=>toggleConstraint("excludedCharacterTags",item.id)}/>)}</div></div>
              </div>
            </div>
            <div className="divider" />
            <div className="restriction-section">
              <div className="restriction-title"><strong>关键事件</strong><small>希望出现 / 不希望出现</small></div>
              <div className="restriction-columns">
                <div><label>希望出现</label><div className="chip-wrap">{eventOptions.map((item)=><TagChip key={item.id} label={item.label} selected={answers.requiredEventTags.includes(item.id)} tone="positive" onClick={()=>toggleConstraint("requiredEventTags",item.id)}/>)}</div></div>
                <div><label>不希望出现</label><div className="chip-wrap">{eventOptions.map((item)=><TagChip key={item.id} label={item.label} selected={answers.excludedEventTags.includes(item.id)} tone="negative" onClick={()=>toggleConstraint("excludedEventTags",item.id)}/>)}</div></div>
              </div>
            </div>
            <div className="divider" />
            <div className="restriction-section">
              <div className="restriction-title"><strong>主角性别偏好</strong><small>仅作为素材筛选条件，不替主角预设身份</small></div>
              <div className="gender-options">
                {genderOptions.map((item)=><button key={item.id} className={answers.genderPreference===item.id?"selected":""} onClick={()=>update({genderPreference:item.id as IntentAnswers["genderPreference"],q4Skipped:false})} aria-pressed={answers.genderPreference===item.id}>{item.label}</button>)}
              </div>
            </div>
            <div className={`skip-note ${answers.q4Skipped ? "active" : ""}`}>{answers.q4Skipped ? "已跳过本题，人物与事件不作限定。" : "不想设置限定？可以跳过本题，之后仍可正常体验故事。"}</div>
            <button className="skip-question" onClick={() => answers.q4Skipped ? update({ q4Skipped: false }) : skipQ4()}>{answers.q4Skipped ? "重新设置本题" : "跳过本题"}</button>
          </div>
        ) : null}
      </section>

      {error || (step === 4 && errors.length > 0 && !answers.q4Skipped) ? <div className="form-error" role="alert">{error || errors[0]}</div> : null}
      <div className="wizard-footer">
        <span>{step === 4 ? "所有选择都可以在开局前微调" : "你的选择会整理成 Story Intent"}</span>
        <button className="btn btn-primary" onClick={next} disabled={!canContinue} data-testid="wizard-next">{step === 4 ? "确认意图 →" : "下一题 →"}</button>
      </div>
    </div>
  );
}
