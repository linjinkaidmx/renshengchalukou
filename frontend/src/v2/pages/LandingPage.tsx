// 首页：一个开始按钮 → AI 对话 → 对话流内联 Ask User 卡逐问 → 三表确认 → 进故事。
// 后端 Skill 严格三步：表一收集 → 表二推导 → 表三定死；确认表逐行可改。
import { useCallback, useRef, useState } from "react";
import { Link, useNavigate } from "react-router-dom";
import { v2Api } from "../api";
import { StoryAccountPanel } from "../components/StoryAccountPanel";
import { LandingScene } from "../components/LandingScene";
import wordmark from "../../assets/landing-original-wordmark.webp";
import { useV2Store } from "../store";
import type {
  BlueprintTables,
  GuideAskQuestion,
  GuideChatReply,
  GuideMeta,
} from "../types";
import "../../styles/landing-guide.css";
import "../../styles/home-cover.css";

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

const emptyTables = (): BlueprintTables => ({
  schema_version: "story-weaver.intent.v2",
  user_facts: {
    story_wish: "", tone: "",
    time_budget: { tier: "", minutes: null, decisions: null },
    vibe: "", avoid: [], mentioned: {},
  },
  derived: {
    genre: "", story_engine: "", element_blacklist: [],
    retrieval_queries: [], tone_directives: "", branch_budget: null,
  },
  locks: {
    immutable: { narrative_person: "second_person", factual_source: "real_zhihu_only", material_gate: true, user_avoid: [] },
    anchored: { gender: "", genre: "", era_place: "", protagonist_snapshot: {}, opening_fact: "" },
    evolvable: ["age", "identity", "class", "background", "relationships", "circumstance"],
  },
  causality_ledger: [],
});
const emptyMeta = (): GuideMeta => ({ sources: {}, evidence: {} });

const MINIGAME_PREF_KEY = "lks-v2-enable-minigames";

function readEnableMinigamesPreference(): boolean {
  try {
    const raw = window.localStorage.getItem(MINIGAME_PREF_KEY);
    if (raw === "false" || raw === "0") return false;
    if (raw === "true" || raw === "1") return true;
  } catch {
    // ignore storage access errors
  }
  return true;
}

function writeEnableMinigamesPreference(enabled: boolean): void {
  try {
    window.localStorage.setItem(MINIGAME_PREF_KEY, enabled ? "true" : "false");
  } catch {
    // ignore storage access errors
  }
}

function MiniGameToggle({
  enabled,
  onToggle,
  variant = "light",
  inline = false,
  disabled = false,
}: {
  enabled: boolean;
  onToggle: () => void;
  variant?: "home" | "light";
  inline?: boolean;
  disabled?: boolean;
}) {
  const isHome = variant === "home";
  const prefix = isHome ? "sw" : "lg";
  return (
    <button
      type="button"
      role="switch"
      aria-checked={enabled}
      aria-label="开启或关闭过场小游戏"
      disabled={disabled}
      onClick={onToggle}
      className={`${prefix}-mg-toggle${enabled ? " is-on" : ""}${!isHome && inline ? " is-inline" : ""}`}
    >
      <div className={`${prefix}-mg-copy`}>
        <span className={`${prefix}-mg-title`}>过场小游戏</span>
        <span className={`${prefix}-mg-desc`}>
          {enabled ? "已开启 · 关键抉择触发挑战" : "已关闭 · 纯文字沉浸阅读"}
        </span>
      </div>
      <span className={`${prefix}-switch-track`} aria-hidden="true">
        <span className={`${prefix}-switch-thumb`} />
      </span>
    </button>
  );
}

/** 单张 Ask User 卡：8 选项 + 末尾自定义。回答后就地固化，不悬浮、不遮挡历史。 */
function AskCard({
  question, preset, onAnswer,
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
          <button key={o.label} type="button"
            className={`lg-opt ${picked === o.label ? "picked" : ""}`}
            onClick={() => { setPicked(o.label); setCustom(false); }}>
            <div className="lbl">
              <span className="idx">{String(i + 1).padStart(2, "0")}</span>
              <span className="dot" />{o.label}
            </div>
            {o.description && <div className="desc">{o.description}</div>}
          </button>
        ))}
        <button type="button"
          className={`lg-opt custom ${custom ? "picked" : ""}`}
          onClick={() => { setCustom(true); setPicked(""); }}>
          <div className="lbl">
            <span className="idx">＋</span><span className="dot" />自定义 · 我自己说
          </div>
          <div className="desc">都不合适？点这里自己写，一句话说多项也行</div>
          {custom && (
            <input className="lg-custom-input" autoFocus value={picked}
              placeholder="例如：修仙爽文，一路打脸，二十分钟"
              onChange={(e) => setPicked(e.target.value)}
              onClick={(e) => e.stopPropagation()} />
          )}
        </button>
      </div>
      <div className="lg-actions">
        <span className="hint">选项只是快捷入口，自由输入始终可用</span>
        <button type="button" className="lg-ok" disabled={!picked.trim()}
          onClick={() => onAnswer(picked.trim())}>确定</button>
      </div>
    </div>
  );
}

/** 三表确认：表一可改，表二表三只读展示（改表一会自动重推） */
function ReviewTables({
  tables, meta, onEdit, onConfirm, busy,
}: {
  tables: BlueprintTables;
  meta: GuideMeta;
  onEdit: (field: string) => void;
  onConfirm: () => void;
  busy: boolean;
}) {
  const u = tables.user_facts;
  const d = tables.derived;
  const a = tables.locks.anchored;
  const src = (field: string, derived = false) => {
    if (derived || meta.sources[field] === "derived") {
      return <span className="lg-src ai">我推理的</span>;
    }
    return meta.sources[field] === "user"
      ? <span className="lg-src me">你告诉我的</span>
      : <span className="lg-src ai">我推理的</span>;
  };
  const worldValue = String(a.genre || d.genre || "现实向");
  const eraPlace = String(a.era_place || "当代");
  const budget = u.time_budget ?? { tier: "", minutes: null, decisions: null };

  return (
    <div className="lg-review">
      <div className="lg-review-head">
        <span className="lg-badge">三表契约</span>
        <h2>故事设定确认表</h2>
        <span className="sub">表一你填 · 表二我推 · 表三定死</span>
      </div>

      <div className="lg-table-group">表一 · 你告诉我的</div>
      <table className="lg-table">
        <tbody>
          <tr>
            <th>story_wish<small>故事题材</small></th>
            <td><span className="val">{u.story_wish}</span>{src("story_wish")}
              <button className="lg-edit" onClick={() => onEdit("story_wish")}>改</button></td>
          </tr>
          <tr>
            <th>tone<small>故事氛围</small></th>
            <td><span className="val">{u.tone}</span>{src("tone")}
              <button className="lg-edit" onClick={() => onEdit("tone")}>改</button></td>
          </tr>
          <tr>
            <th>time_budget<small>阅读时长</small></th>
            <td><span className="val">{budget.minutes ?? budget.tier} 分钟</span>{src("time_budget")}
              <button className="lg-edit" onClick={() => onEdit("time_budget")}>改</button></td>
          </tr>
          {(u.avoid ?? []).length > 0 && (
            <tr>
              <th>avoid<small>你的雷区</small></th>
              <td><span className="val">{(u.avoid ?? []).join("、")}</span>
                <span className="lg-src me">你告诉我的</span></td>
            </tr>
          )}
        </tbody>
      </table>

      <div className="lg-table-group">表二 · 我从你的话里推导</div>
      <table className="lg-table">
        <tbody>
          <tr>
            <th>genre<small>题材分类</small></th>
            <td><span className="val">{d.genre || "未定"}</span>{src("genre", true)}</td>
          </tr>
          <tr>
            <th>story_engine<small>故事发动机</small></th>
            <td><span className="val">{d.story_engine || "未定"}</span>{src("story_engine", true)}</td>
          </tr>
          <tr>
            <th>retrieval_queries<small>检索方向</small></th>
            <td><span className="lg-kw">{(d.retrieval_queries ?? []).map((k) => <span key={k}>{k}</span>)}</span>
              {src("retrieval_queries")}
              <button className="lg-edit" onClick={() => onEdit("retrieval_queries")}>改</button></td>
          </tr>
          <tr>
            <th>branch_budget<small>分支预算</small></th>
            <td><span className="val">{d.branch_budget ?? "按时长折算"} 个分叉</span></td>
          </tr>
        </tbody>
      </table>

      <div className="lg-table-group">表三 · 写开头前定死</div>
      <table className="lg-table">
        <tbody>
          <tr>
            <th>anchored.genre<small>世界观</small></th>
            <td><span className="val">{worldValue}</span>{src("world")}
              <button className="lg-edit" onClick={() => onEdit("world")}>改</button>
              <div className="desc">按题材定死的本格/变革，不对请点「改」</div></td>
          </tr>
          <tr>
            <th>era_place<small>时代地点</small></th>
            <td><span className="val">{eraPlace}</span></td>
          </tr>
          <tr>
            <th>immutable<small>铁律</small></th>
            <td><span className="val">第二人称「你」 · 只用真实素材 · 素材门禁</span></td>
          </tr>
          <tr>
            <th>evolvable<small>可演化</small></th>
            <td><span className="val">{(tables.locks.evolvable ?? []).join(" / ")}</span>
              <div className="desc">这些会变，但每次变化必须有因果铺垫</div></td>
          </tr>
        </tbody>
      </table>

      <div className="lg-review-foot">
        <span className="tip">
          这三张表就是最后交给故事生成器的设定。<br />
          表二是我推的、表三是按题材定死的；改表一会连带重算，其余保留。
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
  const { quickStartFromTables, busy, error, progress } = useV2Store();

  const [stage, setStage] = useState<Stage>("landing");
  const [entries, setEntries] = useState<Entry[]>([]);
  const [tables, setTables] = useState<BlueprintTables>(emptyTables());
  const [meta, setMeta] = useState<GuideMeta>(emptyMeta());
  const [editEntries, setEditEntries] = useState<Entry[]>([]);
  const [enableMinigames, setEnableMinigames] = useState<boolean>(readEnableMinigamesPreference);

  const tablesRef = useRef<BlueprintTables>(emptyTables());
  const metaRef = useRef<GuideMeta>(emptyMeta());
  const gapRef = useRef<Record<string, unknown> | null>(null);
  const enableMinigamesRef = useRef<boolean>(enableMinigames);
  const historyRef = useRef<HistoryItem[]>([]);
  const entriesRef = useRef<Entry[]>([]);
  const idRef = useRef(0);
  const cardResolvers = useRef<Record<number, (value: string) => void>>({});
  const editResolvers = useRef<Record<number, (value: string) => void>>({});
  const [, forceRender] = useState(0);

  const toggleMinigames = () => {
    const next = !enableMinigamesRef.current;
    enableMinigamesRef.current = next;
    setEnableMinigames(next);
    writeEnableMinigamesPreference(next);
  };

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
    tablesRef.current = reply.tables;
    metaRef.current = reply.meta ?? emptyMeta();
    gapRef.current = reply.narrative_gap ?? null;
    setTables(reply.tables);
    setMeta(reply.meta ?? emptyMeta());
  };

  const goStory = useCallback(
    async (finalTables: BlueprintTables) => {
      const runId = await quickStartFromTables(
        finalTables,
        gapRef.current,
        enableMinigamesRef.current,
      );
      nav(`/v2/story/${runId}`);
    },
    [nav, quickStartFromTables],
  );

  /** 跑一轮：调 Skill → 出 AI 话 → 有卡片就等用户点 → 答案回传下一轮 */
  const runTurn = useCallback(
    async (confirmed = false, answers?: Record<string, string>): Promise<GuideChatReply | null> => {
      const history = historyRef.current;
      try {
        const res = await v2Api.guideChat(
          history,
          tablesRef.current,
          confirmed,
          answers ?? null,
          metaRef.current,
        );
        updateState(res);
        pushEntry({ kind: "ai", text: res.reply });
        historyRef.current = [...history, { role: "assistant", content: res.reply }];

        if (res.ready) {
          // 后端已确认三表定稿：直接建局进故事，不再等用户二次操作
          try {
            await goStory(res.tables);
          } catch (e) {
            pushEntry({ kind: "error", text: `建局失败：${String((e as Error).message || e)}` });
          }
          return res;
        }

        if (res.ask_user?.questions?.length) {
          return await new Promise<GuideChatReply | null>((resolve) => {
            const q = res.ask_user!.questions[0];
            const cardId = pushEntry({
              kind: "ask", question: q, requestId: res.ask_user!.requestId,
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
    [goStory],
  );

  const start = () => {
    setStage("chat");
    void runTurn();
  };

  /** 确认表逐行改：回传 Skill 重算依赖后重发确认 */
  const editField = (field: string) => {
    const makeQuestion = (): GuideAskQuestion => {
      if (field === "story_wish") {
        return {
          header: "故事题材", question: "想换成什么题材？",
          description: "改题材会重算表二推导和表三锚定，时长保留。",
          targetField: "story_wish", options: [],
        };
      }
      if (field === "tone") {
        return {
          header: "故事氛围", question: "想要什么味道？",
          description: "可以直接写，比如「克制真实」或「爽文打脸」。",
          targetField: "tone", options: [],
        };
      }
      if (field === "time_budget") {
        return {
          header: "阅读时长", question: "想改成多久？",
          description: "例如 10 分钟、二十分钟。",
          targetField: "time_budget", options: [],
        };
      }
      if (field === "world") {
        return {
          header: "世界观", question: "世界观要改成现实还是超现实？",
          description: "现实=本格人生；超现实=穿越、重生、系统这类设定。",
          targetField: "world",
          options: [
            { label: "现实向", description: "现实世界 · 本格" },
            { label: "fantasy", description: "超现实世界 · 变革" },
          ],
        };
      }
      return {
        header: "检索方向", question: "想换成哪些检索方向？",
        description: "用逗号隔开，最多 5 个。",
        targetField: "retrieval_queries", options: [],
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
        tablesRef.current,
        false,
        answers,
        metaRef.current,
      );
      updateState(res);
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
      <main className="lg-home">
        <StoryAccountPanel>
          <section className="sw-hero" aria-labelledby="sw-title">
            <LandingScene />
            <div className="sw-hero-copy">
              <h1 id="sw-title"><img src={wordmark} alt="人生岔路口" /></h1>
              <p className="sw-lead">如果人生有另一条路，你会怎么选？</p>
              <p className="sw-subtitle">以知乎故事为灵感，由你决定故事的结局。</p>
            </div>
            <div className="sw-action">
              <button type="button" className="sw-start" onClick={start}>
                开启另一段人生
                <svg aria-hidden="true" width="23" height="23" viewBox="0 0 24 24" fill="none"><path d="M4 12h15m-6-6 6 6-6 6" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round"/></svg>
              </button>
            </div>
          </section>
          <div className="sw-minigame-bar">
            <MiniGameToggle enabled={enableMinigames} onToggle={toggleMinigames} variant="home" />
            <Link className="sw-lab-entry" to="/v2/minigames">
              先试玩过场小游戏（6 款实验室）→
            </Link>
          </div>
        </StoryAccountPanel>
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
              <div className="s">最后确认一下三张表</div>
            </div>
            <div className="lg-step">信息确认</div>
          </div>
          <ReviewTables
            tables={tables}
            meta={meta}
            onEdit={editField}
            onConfirm={() => void goStory(tables)}
            busy={busy}
          />
          <MiniGameToggle enabled={enableMinigames} onToggle={toggleMinigames} inline disabled={busy} />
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
                    <AskCard question={e.question!} onAnswer={(v) => editResolvers.current[e.id]?.(v)} />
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
          <div className="lg-step">正在收集 · 表一</div>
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
                      <AskCard question={e.question!} onAnswer={(v) => cardResolvers.current[e.id]?.(v)} />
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
          {busy && <div className="lg-busy">{progress?.message || "正在准备故事…"}</div>}
          {error && <div className="lg-error">{error}</div>}
        </div>
      </div>
    </main>
  );
}

export default V2LandingPage;
