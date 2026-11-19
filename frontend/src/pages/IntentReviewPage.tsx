import { useEffect, useState } from "react";
import { useNavigate, useParams } from "react-router-dom";
import { CHARACTER_OPTIONS, DURATION_OPTIONS, EVENT_OPTIONS, GENRE_OPTIONS, TOPIC_OPTIONS } from "../features/intent/intent.options";
import { answersFromIntent } from "../features/intent/intent.normalizer";
import type { PlayableCatalog } from "../features/story/story.types";
import { useStoryStore } from "../features/story/useStoryStore";
import { useAskUser } from "../features/ask/useAskUser";

export function IntentReviewPage() {
  const { runId = "" } = useParams();
  const navigate = useNavigate();
  const { state, adapter, setOpeningCandidates, updateIntent, setWizard, setEditingRunId } = useStoryStore();
  const { ask } = useAskUser();
  const run = state.runs.find((item) => item.run_id === runId);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [catalog, setCatalog] = useState<PlayableCatalog | null>(null);

  useEffect(() => {
    let cancelled = false;
    adapter.getCatalog()
      .then((res) => { if (!cancelled) setCatalog(res); })
      .catch(() => {});
    return () => { cancelled = true; };
  }, [adapter]);

  if (!run) return <div className="page-narrow empty-state panel"><h2>没有找到这段故事</h2><button className="btn btn-primary" onClick={()=>navigate("/")}>返回首页</button></div>;

  const topicOptions = catalog?.topics.length ? catalog.topics : TOPIC_OPTIONS;
  const genreOptions = catalog?.genres.length ? catalog.genres : GENRE_OPTIONS;
  const characterOptions = catalog?.characters.length ? catalog.characters : CHARACTER_OPTIONS;
  const eventOptions = catalog?.events.length ? catalog.events : EVENT_OPTIONS;

  const intent = run.intent;
  const labels = (ids: string[], options: {id:string;label:string}[]) => ids.map((id) => options.find((item) => item.id === id)?.label ?? id);
  const generate = async () => {
    setBusy(true); setError("");
    try {
      // Ask User：优先向后端请求结合本局主题与补充背景的动态卡片，Demo/异常时回退本地卡片
      const fallbackToneQuestion = "生成前，想给这个故事定什么基调？";
      const fallbackConstraintQuestion = "人物与事件限定要如何处理？";
      const fallbackRequest = {
        requestId: `pregen-${runId}`,
        questions: [
          {
            question: fallbackToneQuestion,
            header: "故事基调",
            options: [
              { label: "贴合原事件", description: "按已选类型与素材原貌推进，真实克制" },
              { label: "强化成长线", description: "优先呈现尝试、调整与蜕变" },
              { label: "突出逆风翻盘", description: "先抑后扬，强化低谷后的关键反击" },
              { label: "温情治愈", description: "慢镜头细节、细腻心动与人与人之间的温度" },
              { label: "悬疑反转", description: "强化公平线索、信息差与步步紧逼的疑点" },
              { label: "惊悚恐怖", description: "日常里渗入异常，放大感官惊悚与留白恐惧" },
            ],
          },
          {
            question: fallbackConstraintQuestion,
            header: "限定处理",
            options: [
              { label: "严格保留限定", description: "按当前人物与事件限定筛选路线" },
              { label: "返回调整意图", description: "先回去改主题、人物或事件限定" },
            ],
          },
        ],
      };

      const askRequest = adapter.getAskUserQuestions
        ? await adapter.getAskUserQuestions(runId, { phase: "pre_opening" }).catch(() => fallbackRequest)
        : fallbackRequest;

      const resp = await ask(askRequest);

      if (resp.dismissed) return;
      const constraintKey = askRequest.questions[1]?.question ?? fallbackConstraintQuestion;
      if (resp.answers[constraintKey] === "返回调整意图") {
        edit();
        return;
      }

      const applyToneFallback = async () => {
        const toneKey = askRequest.questions[0]?.question ?? fallbackToneQuestion;
        const tone = String(resp.answers[toneKey] ?? "");
        const toneMap: Record<string, string> = {
          "强化成长线": "growth",
          "突出逆风翻盘": "comeback",
          "温情治愈": "healing",
          "悬疑反转": "mystery",
          "惊悚恐怖": "horror",
          "现实克制": "realistic_choice",
        };
        const toneGenre = toneMap[tone] ?? null;
        if (toneGenre && !intent.genre_tags.includes(toneGenre) && intent.genre_tags.length < 2) {
          const nextIntent = { ...intent, genre_tags: [...intent.genre_tags, toneGenre] };
          await updateIntent(runId, nextIntent);
          return nextIntent;
        }
        return intent;
      };

      let effectiveIntent = intent;
      if (adapter.submitAskUserAnswer) {
        try {
          const updated = await adapter.submitAskUserAnswer(runId, {
            phase: "pre_opening",
            askResponse: resp,
          });
          if (updated && "intent" in updated) {
            effectiveIntent = updated.intent;
          }
        } catch (submitErr) {
          // 兼容旧版未重启后端（/ask-user/answer 路由返回 404 Not Found）时回退本地基调合并
          if (submitErr instanceof Error && submitErr.message === "Not Found") {
            effectiveIntent = await applyToneFallback();
          } else {
            throw submitErr;
          }
        }
      } else {
        effectiveIntent = await applyToneFallback();
      }

      const openings = await adapter.searchOpenings(effectiveIntent, runId);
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
          <div className="summary-tags">{labels(intent.topic_tags,topicOptions).length ? labels(intent.topic_tags,topicOptions).map(x=><span className="tag tag-blue" key={x}>{x}</span>) : <span className="tag">完全随机</span>}</div>
        </div>
        <div className="summary-block">
          <span className="summary-label">体验时长</span>
          <strong>{DURATION_OPTIONS.find(x=>x.id===intent.duration_tier)?.label} · {intent.target_decisions[0]}—{intent.target_decisions[1]} 次选择</strong>
        </div>
        <div className="summary-block">
          <span className="summary-label">故事类型</span>
          <div className="summary-tags">{intent.genre_tags.length ? labels(intent.genre_tags,genreOptions).map(x=><span className="tag" key={x}>{x}</span>) : <span className="tag">不限类型</span>}</div>
        </div>
        <div className="summary-block">
          <span className="summary-label">人物与事件限定</span>
          {intent.required_character_tags.length || intent.excluded_character_tags.length || intent.required_event_tags.length || intent.excluded_event_tags.length || intent.protagonist_gender_preference !== "no_preference" ? (
            <div className="summary-constraints">
              {intent.protagonist_gender_preference !== "no_preference" ? <span>主角性别：{intent.protagonist_gender_preference==="male"?"男性":"女性"}</span> : null}
              {labels(intent.required_character_tags,characterOptions).map(x=><span className="constraint-positive" key={`c+${x}`}>希望出现 · {x}</span>)}
              {labels(intent.excluded_character_tags,characterOptions).map(x=><span className="constraint-negative" key={`c-${x}`}>不希望出现 · {x}</span>)}
              {labels(intent.required_event_tags,eventOptions).map(x=><span className="constraint-positive" key={`e+${x}`}>希望出现 · {x}</span>)}
              {labels(intent.excluded_event_tags,eventOptions).map(x=><span className="constraint-negative" key={`e-${x}`}>不希望出现 · {x}</span>)}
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
