// 首页：一个开始按钮 → AI 对话 → 对话流内联 Ask User 卡逐问 → 设定确认表 → 进故事。
// 后端 Skill 每轮跨字段抽取：一句话可落多格；确认表 world 必确认、逐行可改。
import { useCallback, useRef, useState } from "react";
import { useNavigate } from "react-router-dom";
import { v2Api } from "../api";
import { useV2Store } from "../store";
import type { GuideAskQuestion, GuideChatReply, GuideIntent, GuideMeta } from "../types";
import "../../styles/landing-guide.css";

type Stage = "landing" | "chat" | "confirm";

interface Entry {
  id: number;
  kind: "ai" | "user" | "ask" | "busy" | "error";
  text?: string;
  question?: GuideAskQuestion;
  requestId?: string;
  locked?: string;
}

type HistoryItem = { role: "user" | "assistant"; content: string };

const emptyIntent = (): GuideIntent => ({
  world: "realistic",
  theme: "",
  tone: "",
  duration_estimate: "",
  keywords: [],
});
const emptyMeta = (): GuideMeta => ({ sources: {}, evidence: {} });

/** 单张 Ask User 卡：8 选项 + 末尾自定义。回答后就地固化，不悬浮、不遮挡历史。 */
function AskCard({
  question,
  preset,
  onAnswer,
}: {
  question: GuideAskQuestion;
  preset?: string;
  onAnswer: (value: string) => void;
}) {
  const [picked, setPicked] = useState<string>(preset ?? "");
  const [custom, setCustom] = useState(false);
  const options = question.options ?? [];

  return (
    <div className="lg-ask">
      <div className="lg-ask-head">
        <span className="lg-spark">✦</span>
        <b>Ask User</b>
        <span className="lg-tag">{question.header}</span>
        {question.aiGenerated && <span className="lg-tag ai">AI 现场生成</span>}
      </div>
      <div className="lg-ask-q">{question.question}</div>
      {question.description && <div className="lg-ask-desc">{question.description}</div>}
      <div className="lg-opts">
        {options.map((o, i) => (
          <button
            key={o.label}
            type="button"
            className={`lg-opt ${picked === o.label ? "picked" : ""}`}
            onClick={() => {
              setPicked(o.label);
              setCustom(false);
            }}
          >
            <div className="lbl">
              <span className="idx">{String(i + 1).padStart(2, "0")}</span>
              <span className="dot" />
              {o.label}
            </div>
            {o.description && <div className="desc">{o.description}</div>}
          </button>
        ))}
        <button
          type="button"
          className={`lg-opt custom ${custom ? "picked" : ""}`}
          onClick={() => {
            setCustom(true);
            setPicked("");
          }}
        >
          <div className="lbl">
            <span className="idx">＋</span>
            <span className="dot" />
            自定义 · 我自己说
          </div>
          <div className="desc">都不合适？点这里自己写，一句话说多项也行</div>
          {custom && (
            <input
              className="lg-custom-input"
              autoFocus
              value={picked}
              placeholder="例如：修仙爽文，一路打脸，二十分钟"
              onChange={(e) => setPicked(e.target.value)}
              onClick={(e) => e.stopPropagation()}
            />
          )}
        </button>
      </div>
      <div className="lg-actions">
        <span className="hint">选项只是快捷入口，自由输入始终可用</span>
        <button
          type="button"
          className="lg-ok"
          disabled={!picked.trim()}
          onClick={() => onAnswer(picked.trim())}
        >
          确定
        </button>
      </div>
    </div>
  );
}

/** 设定确认表：world 必确认，逐行可改 */
function ReviewTable({
  intent,
  meta,
  onEdit,
  onConfirm,
  busy,
}: {
  intent: GuideIntent;
  meta: GuideMeta;
  onEdit: (field: string) => void;
  onConfirm: () => void;
  busy: boolean;
}) {
  const src = (field: string) => {
    if (field === "world") {
      return meta.sources.world === "user" ? (
        <span className="lg-src me">你确认的</span>
      ) : (
        <span className="lg-src must">我推的 · 请确认</span>
      );
    }
    return meta.sources[field] === "user" ? (
      <span className="lg-src me">你告诉我的</span>
    ) : (
      <span className="lg-src ai">我推理的</span>
    );
  };
  const worldValue =
    intent.world === "surreal" ? "超现实（surreal）" : "现实（realistic）";

  return (
    <div className="lg-review">
      <div className="lg-review-head">
        <span className="lg-badge">Intent</span>
        <h2>故事设定确认表</h2>
        <span className="sub">共 5 项 · 蓝图字段</span>
      </div>
      <table className="lg-table">
        <tbody>
          <tr>
            <th>world<small>世界观</small></th>
            <td>
              <span className="val">{worldValue}</span>
              {src("world")}
              <button className="lg-edit" onClick={() => onEdit("world")}>改</button>
              {meta.evidence.world && <div className="desc">{meta.evidence.world}</div>}
            </td>
          </tr>
          <tr>
            <th>theme<small>故事题材</small></th>
            <td>
              <span className="val">{intent.theme}</span>
              {src("theme")}
              <button className="lg-edit" onClick={() => onEdit("theme")}>改</button>
            </td>
          </tr>
          <tr>
            <th>tone<small>故事氛围</small></th>
            <td>
              <span className="val">{intent.tone}</span>
              {src("tone")}
              <button className="lg-edit" onClick={() => onEdit("tone")}>改</button>
            </td>
          </tr>
          <tr>
            <th>duration_estimate<small>阅读时长</small></th>
            <td>
              <span className="val">{intent.duration_estimate}</span>
              {src("duration_estimate")}
              <button className="lg-edit" onClick={() => onEdit("duration_estimate")}>改</button>
            </td>
          </tr>
          <tr>
            <th>keywords<small>检索方向</small></th>
            <td>
              <span className="lg-kw">
                {(intent.keywords ?? []).map((k) => <span key={k}>{k}</span>)}
              </span>
              {src("keywords")}
              <button className="lg-edit" onClick={() => onEdit("keywords")}>改</button>
            </td>
          </tr>
        </tbody>
      </table>
      <div className="lg-review-foot">
        <span className="tip">
          这张表就是最后交给故事生成器的设定。<br />
          世界观是我按你的描述推的，请确认；不对就点「改」。其他行也可改。
        </span>
        <button className="lg-confirm" onClick={onConfirm} disabled={busy}>
          确认，准备开始 →
        </button>
      </div>
    </div>
  );
}

export function V2LandingPage() {
  const nav = useNavigate();
  const { quickStartFromIntent, busy, error, progress } = useV2Store();

  const [stage, setStage] = useState<Stage>("landing");
  const [entries, setEntries] = useState<Entry[]>([]);
  const [intent, setIntent] = useState<GuideIntent>(emptyIntent());
  const [meta, setMeta] = useState<GuideMeta>(emptyMeta());
  const [editEntries, setEditEntries] = useState<Entry[]>([]);

  const entriesRef = useRef<Entry[]>([]);
  const intentRef = useRef<GuideIntent>(emptyIntent());
  const metaRef = useRef<GuideMeta>(emptyMeta());
  const historyRef = useRef<HistoryItem[]>([]);
  const idRef = useRef(0);
  const cardResolvers = useRef<Record<number, (value: string) => void>>({});
  const editResolvers = useRef<Record<number, (value: string) => void>>({});
  const [, forceRender] = useState(0);

  const pushEntry = (e: Omit<Entry, "id">): number => {
    const id = ++idRef.current;
    const next = [...entriesRef.current, { ...e, id } as Entry];
    entriesRef.current = next;
    setEntries(next);
    return id;
  };
  const replaceEntry = (id: number, patch: Partial<Entry>) => {
    const next = entriesRef.current.map((e) => (e.id === id ? { ...e, ...patch } : e));
    entriesRef.current = next;
    setEntries(next);
  };
  const updateState = (reply: GuideChatReply) => {
    intentRef.current = reply.intent;
    metaRef.current = reply.meta ?? emptyMeta();
    setIntent(reply.intent);
    setMeta(reply.meta ?? emptyMeta());
  };

  const goStory = useCallback(
    async (finalIntent: GuideIntent) => {
      const runId = await quickStartFromIntent(finalIntent);
      nav(`/v2/story/${runId}`);
    },
    [nav, quickStartFromIntent],
  );

  /** 跑一轮：调 Skill → 出 AI 话 → 有卡片就等用户点 → 答案回传下一轮 */
  const runTurn = useCallback(
    async (confirmed = false, answers?: Record<string, string>): Promise<GuideChatReply | null> => {
      const history = historyRef.current;
      try {
        const res = await v2Api.guideChat(
          history,
          intentRef.current,
          confirmed,
          answers ?? null,
          metaRef.current,
        );
        updateState(res);
        pushEntry({ kind: "ai", text: res.reply });
        historyRef.current = [...history, { role: "assistant", content: res.reply }];

        if (res.ready) return res;

        if (res.ask_user?.questions?.length) {
          return await new Promise<GuideChatReply | null>((resolve) => {
            const q = res.ask_user!.questions[0];
            const cardId = pushEntry({
              kind: "ask",
              question: q,
              requestId: res.ask_user!.requestId,
            });
            const isConfirm = q.targetField === "__confirm__";
            cardResolvers.current[cardId] = (value: string) => {
              replaceEntry(cardId, { locked: value });
              pushEntry({ kind: "user", text: value });
              historyRef.current = [
                ...historyRef.current,
                { role: "user", content: value },
              ];
              const nextAnswers: Record<string, string> | undefined = isConfirm
                ? { __confirm__: value }
                : { [q.targetField]: value };
              void runTurn(isConfirm && value.startsWith("确认"), nextAnswers)
                .then(resolve)
                .catch(() => resolve(null));
            };
            forceRender((t) => t + 1);
          });
        }

        if (res.need_confirm) {
          setStage("confirm");
          return res;
        }
        return res;
      } catch (e) {
        pushEntry({ kind: "error", text: `引导服务没能连上：${String((e as Error).message || e)}` });
        return null;
      }
    },
    [],
  );

  const start = () => {
    setStage("chat");
    void runTurn();
  };

  /** 确认表逐行改：不直接改前端表，回传 Skill 让它重算依赖后重发确认 */
  const editField = (field: string) => {
    const makeQuestion = (): GuideAskQuestion => {
      if (field === "theme") {
        return {
          header: "故事题材", question: "想换成什么题材？",
          description: "改题材会重算世界观、氛围和检索方向，时长保留。",
          targetField: "theme", options: [],
        };
      }
      if (field === "tone") {
        return {
          header: "故事氛围", question: "想要什么味道？",
          description: "可以直接写，比如「克制真实」或「爽文打脸」。",
          targetField: "tone", options: [],
        };
      }
      if (field === "duration_estimate") {
        return {
          header: "阅读时长", question: "想改成多久？",
          description: "例如 10 分钟、二十分钟。",
          targetField: "duration_estimate", options: [],
        };
      }
      if (field === "world") {
        return {
          header: "世界观", question: "世界观要改成现实还是超现实？",
          description: "现实=本格人生；超现实=穿越、重生、系统这类设定。",
          targetField: "world",
          options: [
            { label: "realistic", description: "现实世界 · 本格" },
            { label: "surreal", description: "超现实世界 · 变革" },
          ],
        };
      }
      return {
        header: "检索方向", question: "想换成哪些关键词？",
        description: "用逗号隔开，最多 3 个。",
        targetField: "keywords", options: [],
      };
    };

    const q = makeQuestion();
    const id = ++idRef.current;
    setEditEntries((old) => [
      ...old,
      { id, kind: "ask", question: q, requestId: `edit-${id}` },
    ]);
    editResolvers.current[id] = async (value: string) => {
      setEditEntries((old) =>
        old.map((e) => (e.id === id ? { ...e, locked: value } : e)),
      );
      const answers: Record<string, string> = { [field]: value };
      const res = await v2Api.guideChat(
        historyRef.current,
        intentRef.current,
        false,
        answers,
        metaRef.current,
      );
      updateState(res);
      // 改上游后可能还要补问（如换题材要重选氛围）→ 回对话流继续
      if (res.ask_user?.questions?.length && !res.need_confirm) {
        setEditEntries([]);
        setStage("chat");
        pushEntry({ kind: "user", text: value });
        historyRef.current = [...historyRef.current, { role: "user", content: value }];
        const nextQ = res.ask_user.questions[0];
        const cardId = pushEntry({
          kind: "ask", question: nextQ, requestId: res.ask_user.requestId,
        });
        cardResolvers.current[cardId] = (v: string) => {
          replaceEntry(cardId, { locked: v });
          pushEntry({ kind: "user", text: v });
          historyRef.current = [...historyRef.current, { role: "user", content: v }];
          const nextAnswers: Record<string, string> = { [nextQ.targetField]: v };
          void runTurn(false, nextAnswers);
        };
        forceRender((t) => t + 1);
      }
    };
    forceRender((t) => t + 1);
  };

  if (stage === "landing") {
    return (
      <main className="lg-page">
        <section className="lg-landing">
          <div className="lg-mark" />
          <h1>人生岔路口</h1>
          <p className="lg-tagline">
            每一次选择，都是一条新的人生路。<br />
            先花一分钟，告诉我你想走哪一条。
          </p>
          <button className="lg-start" onClick={start}>开始</button>
          <div className="lg-hint">点击开始，与向导聊几句</div>
        </section>
      </main>
    );
  }

  if (stage === "confirm") {
    return (
      <main className="lg-page">
        <div className="lg-wrap">
          <div className="lg-top">
            <div className="mini" />
            <div>
              <div className="t">人生岔路口 · 故事向导</div>
              <div className="s">最后确认一下</div>
            </div>
            <div className="lg-step">信息确认</div>
          </div>
          <ReviewTable
            intent={intent}
            meta={meta}
            onEdit={editField}
            onConfirm={() => void goStory(intent)}
            busy={busy}
          />
          {busy && <div className="lg-busy">{progress?.message || "正在准备故事…"}</div>}
          {error && <div className="lg-error">{error}</div>}
          <div className="lg-edit-log">
            {editEntries.map((e) => (
              <div className="lg-msg" key={e.id}>
                <div className="lg-avatar">AI</div>
                <div className="lg-body" style={{ maxWidth: "96%" }}>
                  <div className="lg-who">故事向导 · 请确认修改</div>
                  {e.locked !== undefined ? (
                    <div className="lg-ask locked">
                      <div className="lg-locked">
                        <span className="tick">✓</span>你的回答：<b>{e.locked}</b>
                      </div>
                    </div>
                  ) : (
                    <AskCard
                      question={e.question!}
                      onAnswer={(v) => editResolvers.current[e.id]?.(v)}
                    />
                  )}
                </div>
              </div>
            ))}
          </div>
        </div>
      </main>
    );
  }

  return (
    <main className="lg-page">
      <div className="lg-wrap">
        <div className="lg-top">
          <div className="mini" />
          <div>
            <div className="t">人生岔路口 · 故事向导</div>
            <div className="s">正在了解你想要的剧情</div>
          </div>
          <div className="lg-step">正在收集</div>
        </div>
        <div className="lg-log">
          {entries.map((e) => (
            <div className={`lg-msg ${e.kind === "user" ? "user" : ""}`} key={e.id}>
              {e.kind === "user" ? (
                <>
                  <div className="lg-body">
                    <div className="lg-who">你</div>
                    <div className="lg-bubble">{e.text}</div>
                  </div>
                  <div className="lg-uface">我</div>
                </>
              ) : e.kind === "ask" ? (
                <>
                  <div className="lg-avatar">AI</div>
                  <div className="lg-body" style={{ maxWidth: "96%" }}>
                    <div className="lg-who">故事向导 · 请你选一下</div>
                    {e.locked !== undefined ? (
                      <div className="lg-ask locked">
                        <div className="lg-locked">
                          <span className="tick">✓</span>你的回答：<b>{e.locked}</b>
                        </div>
                      </div>
                    ) : (
                      <AskCard
                        question={e.question!}
                        onAnswer={(v) => cardResolvers.current[e.id]?.(v)}
                      />
                    )}
                  </div>
                </>
              ) : e.kind === "busy" ? (
                <>
                  <div className="lg-avatar">AI</div>
                  <div className="lg-busy">{e.text}</div>
                </>
              ) : e.kind === "error" ? (
                <>
                  <div className="lg-avatar">AI</div>
                  <div className="lg-error">{e.text}</div>
                </>
              ) : (
                <>
                  <div className="lg-avatar">AI</div>
                  <div className="lg-body">
                    <div className="lg-who">故事向导</div>
                    <div className="lg-bubble">{e.text}</div>
                  </div>
                </>
              )}
            </div>
          ))}
        </div>
      </div>
    </main>
  );
}

export default V2LandingPage;
