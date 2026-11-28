// 首页：一个开始按钮 → AI 对话 → 对话流内联 Ask User 卡逐问 → 三表确认 → 进故事。
// 后端 Skill 严格三步：表一收集 → 表二推导 → 表三定死；确认表逐行可改。
import { useCallback, useEffect, useRef, useState, type ReactNode } from "react";
import { Link, useNavigate } from "react-router-dom";
import { v2Api } from "../api";
import { StoryAccountPanel } from "../components/StoryAccountPanel";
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
    protagonist_gender: "",
    writing_style: "",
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

function formatGenderLabel(raw?: string): string {
  const value = (raw || "").trim().toLowerCase();
  if (value === "male" || value === "男" || value === "男主") return "男主";
  if (value === "female" || value === "女" || value === "女主") return "女主";
  if (value === "any" || value === "都行" || value === "unspecified" || value === "不指定") return "都行";
  return raw?.trim() ? raw.trim() : "都行";
}

function formatWritingStyleLabel(raw?: string): string {
  const value = (raw || "").trim().toLowerCase();
  if (value === "ancient" || value === "古风") return "古风";
  if (value === "webnovel" || value === "网文") return "网文";
  if (value === "modern" || value === "现代") return "现代";
  if (value === "light_novel" || value === "lightnovel" || value === "日轻" || value === "轻小说") return "日轻";
  if (!value || value === "default" || value === "默认" || value === "默认（按主题）") return "默认（按主题）";
  return raw?.trim() || "默认（按主题）";
}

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

function GuideBrandIcon({ size = 18 }: { size?: number }) {
  return (
    <svg aria-hidden="true" width={size} height={size} viewBox="0 0 32 32" fill="none">
      <rect
        x="5.8"
        y="5.8"
        width="20.4"
        height="20.4"
        rx="5"
        transform="rotate(45 16 16)"
        stroke="currentColor"
        strokeWidth="1.7"
      />
      <circle cx="16" cy="16" r="3" fill="currentColor" />
    </svg>
  );
}

function GuideSkyBackdrop() {
  return (
    <div className="lg-sky" aria-hidden="true">
      <picture className="lg-sky-picture">
        <source
          media="(max-width: 768px) and (orientation: portrait), (max-width: 959px) and (max-aspect-ratio: 4 / 5)"
          srcSet="/life-crossroads/assets/bg-mobile.jpg"
        />
        <img className="lg-sky-art" src="/life-crossroads/assets/bg-desktop.jpg" alt="" decoding="async" />
      </picture>
      <div className="lg-sky-mist" />
      <div className="lg-sky-stars">
        <i /><i /><i /><i /><i /><i /><i /><i />
      </div>
    </div>
  );
}

function GuideStepper({ stage, tables }: { stage: Stage; tables: BlueprintTables }) {
  const u = tables.user_facts;
  const hasWish = Boolean(u.story_wish?.trim());
  const hasStyleAndRole = Boolean(
    u.tone?.trim() &&
    (u.time_budget?.tier || u.time_budget?.minutes) &&
    u.protagonist_gender?.trim() &&
    u.writing_style?.trim(),
  );
  const activeStep = stage === "confirm" ? 3 : !hasWish ? 1 : !hasStyleAndRole ? 2 : 3;
  const steps = [
    { num: 1, label: "主题" },
    { num: 2, label: "风格与主角" },
    { num: 3, label: "启程确认" },
  ];
  return (
    <div className="lg-stepper" aria-label="向导进度">
      {steps.map((step) => {
        const done = step.num < activeStep;
        const active = step.num === activeStep;
        return (
          <div
            key={step.num}
            className={`lg-stepper-item${done ? " is-done" : ""}${active ? " is-active" : ""}`}
          >
            <span className="lg-stepper-dot">{done ? "✓" : step.num}</span>
            <span className="lg-stepper-label">{step.label}</span>
          </div>
        );
      })}
    </div>
  );
}

function GuideHeader({
  subtitle,
  stepLabel,
  onBack,
  disableBack,
}: {
  subtitle: string;
  stepLabel: string;
  onBack: () => void;
  disableBack?: boolean;
}) {
  return (
    <header className="lg-top">
      <div className="lg-brand-icon">
        <GuideBrandIcon size={20} />
      </div>
      <div className="lg-top-copy">
        <div className="t">人生岔路口 · 故事向导</div>
        <div className="s">{subtitle}</div>
      </div>
      <div className="lg-top-right">
        <button
          type="button"
          className="lg-back"
          onClick={onBack}
          disabled={disableBack}
        >
          返回首页
        </button>
        <div className="lg-step">{stepLabel}</div>
      </div>
    </header>
  );
}

function GuideLayout({ stage, tables, onBack, busy, children }: {
  stage: "chat" | "confirm"; tables: BlueprintTables; onBack: () => void; busy: boolean; children: ReactNode;
}) {
  return (
    <main className="lg-page">
      <GuideSkyBackdrop />
      <div className="lg-wrap">
        <div className="lg-guide-sidebar">
          <GuideHeader
            subtitle={stage === "confirm" ? "最后确认一下三张表" : "正在了解你想要的剧情"}
            stepLabel={stage === "confirm" ? "信息确认" : "正在收集 · 表一"}
            onBack={onBack} disableBack={busy}
          />
          <GuideStepper stage={stage} tables={tables} />
        </div>
        <div className="lg-guide-content">{children}</div>
      </div>
    </main>
  );
}

/** 已答问题的折叠态胶囊：默认收起为单行决策摘要，点击可展开回看原题。 */
function LockedAskPill({
  question,
  locked,
}: {
  question?: GuideAskQuestion;
  locked: string;
}) {
  const [expanded, setExpanded] = useState(false);

  return (
    <div className={`lg-ask locked ${expanded ? "is-expanded" : ""}`}>
      <div className="lg-answered-pill">
        <span className="tick" aria-hidden="true">✓</span>
        {question?.header && <span className="lg-answered-tag">{question.header}</span>}
        <span className="lg-answered-val">
          你的回答：<b>{locked}</b>
        </span>
        {question?.question && (
          <button
            type="button"
            className="lg-answered-toggle"
            aria-expanded={expanded}
            onClick={() => setExpanded((v) => !v)}
          >
            {expanded ? "收起 ▴" : "原题 ▾"}
          </button>
        )}
      </div>
      {expanded && question?.question && (
        <div className="lg-answered-detail">
          <div className="lg-answered-q">{question.question}</div>
          {question.description && <div className="lg-answered-desc">{question.description}</div>}
        </div>
      )}
    </div>
  );
}

/** 单张问答卡：一问一卡聚焦 + 数字/方向键/回车快捷交互 + 自定义入口。 */
function AskCard({
  question,
  preset,
  isActive = true,
  stepNumber,
  onAnswer,
}: {
  question: GuideAskQuestion;
  preset?: string;
  isActive?: boolean;
  stepNumber?: number;
  onAnswer: (value: string) => void;
}) {
  const [picked, setPicked] = useState<string>(preset ?? "");
  const [custom, setCustom] = useState(false);
  const options = question.options ?? [];
  const allowCustom = options.length === 0 || question.allowCustom !== false;

  useEffect(() => {
    if (!isActive) return;
    const onKeyDown = (e: KeyboardEvent) => {
      if (e.isComposing || e.metaKey || e.ctrlKey || e.altKey) return;
      const target = e.target;
      if (target instanceof HTMLElement && target.closest("input, textarea, select")) {
        if (e.key === "Escape" && custom) {
          e.preventDefault();
          setCustom(false);
          setPicked("");
        }
        return;
      }
      if (target instanceof HTMLElement && target.closest("button:not(.lg-opt), a")) {
        return;
      }

      if (/^[1-9]$/.test(e.key)) {
        const idx = Number(e.key) - 1;
        if (idx < options.length) {
          e.preventDefault();
          setCustom(false);
          setPicked(options[idx].label);
        }
        return;
      }
      if (e.key === "0") {
        if (!allowCustom) return;
        e.preventDefault();
        setCustom(true);
        setPicked("");
        return;
      }
      if (
        options.length > 0 &&
        (e.key === "ArrowDown" || e.key === "ArrowRight" || e.key === "ArrowUp" || e.key === "ArrowLeft")
      ) {
        e.preventDefault();
        const delta = e.key === "ArrowDown" || e.key === "ArrowRight" ? 1 : -1;
        const curIdx = options.findIndex((o) => o.label === picked);
        const nextIdx =
          curIdx < 0
            ? delta > 0
              ? 0
              : options.length - 1
            : (curIdx + delta + options.length) % options.length;
        setCustom(false);
        setPicked(options[nextIdx].label);
        return;
      }
      if (e.key === "Enter" && !custom && picked.trim()) {
        e.preventDefault();
        onAnswer(picked.trim());
      }
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [isActive, options, allowCustom, custom, picked, onAnswer]);

  const shortcutHint =
    options.length > 0
      ? allowCustom
        ? `按 1–${Math.min(options.length, 9)} 快选 · 0 自定义 · Enter 确认`
        : `按 1–${Math.min(options.length, 9)} 快选 · Enter 确认`
      : "输入后按 Enter 确认";

  return (
    <div className={`lg-ask ${isActive ? "is-active" : ""}`}>
      <div className="lg-ask-head">
        <span className="lg-spark">✦</span>
        <b>岔路问答</b>
        {typeof stepNumber === "number" && <span className="lg-ask-step">第 {stepNumber} 问</span>}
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
            className={`lg-opt ${picked === o.label && !custom ? "picked" : ""}`}
            aria-pressed={picked === o.label && !custom}
            onClick={() => {
              setPicked(o.label);
              setCustom(false);
            }}
          >
            <div className="lbl">
              <kbd className="lg-kbd" aria-hidden="true">{i + 1}</kbd>
              <span className="dot" />
              <span>{o.label}</span>
            </div>
            {o.description && <div className="desc">{o.description}</div>}
          </button>
        ))}
        {allowCustom && (
          <button
            type="button"
            className={`lg-opt custom ${custom ? "picked" : ""}`}
            aria-pressed={custom}
            onClick={() => {
              setCustom(true);
              setPicked("");
            }}
          >
            <div className="lbl">
              <kbd className="lg-kbd" aria-hidden="true">0</kbd>
              <span className="dot" />
              <span>自定义 · 我自己说</span>
            </div>
            <div className="desc">都不合适？点这里或按 0 自己写，一句话说多项也行</div>
            {custom && (
              <input
                className="lg-custom-input"
                autoFocus
                value={picked}
                placeholder="例如：修仙爽文，一路打脸，二十分钟"
                onChange={(e) => setPicked(e.target.value)}
                onClick={(e) => e.stopPropagation()}
                onKeyDown={(e) => {
                  if (e.key === "Enter" && picked.trim()) {
                    e.preventDefault();
                    onAnswer(picked.trim());
                  } else if (e.key === "Escape") {
                    e.preventDefault();
                    setCustom(false);
                    setPicked("");
                  }
                }}
              />
            )}
          </button>
        )}
      </div>
      <div className="lg-actions">
        <span className="hint">{shortcutHint}</span>
        <button
          type="button"
          className="lg-ok"
          disabled={!picked.trim()}
          onClick={() => onAnswer(picked.trim())}
        >
          确定
          <svg aria-hidden="true" width="15" height="15" viewBox="0 0 24 24" fill="none">
            <path d="M5 12h13m-5-5 5 5-5 5" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" />
          </svg>
        </button>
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
              <button type="button" className="lg-edit" onClick={() => onEdit("story_wish")}>改</button></td>
          </tr>
          <tr>
            <th>tone<small>故事氛围</small></th>
            <td><span className="val">{u.tone}</span>{src("tone")}
              <button type="button" className="lg-edit" onClick={() => onEdit("tone")}>改</button></td>
          </tr>
          <tr>
            <th>time_budget<small>阅读时长</small></th>
            <td><span className="val">{budget.minutes ?? budget.tier} 分钟</span>{src("time_budget")}
              <button type="button" className="lg-edit" onClick={() => onEdit("time_budget")}>改</button></td>
          </tr>
          <tr>
            <th>protagonist_gender<small>主角性别</small></th>
            <td><span className="val">{formatGenderLabel(u.protagonist_gender || String(a.gender || ""))}</span>{src("protagonist_gender")}
              <button type="button" className="lg-edit" onClick={() => onEdit("protagonist_gender")}>改</button></td>
          </tr>
          <tr>
            <th>writing_style<small>小说文风</small></th>
            <td><span className="val">{formatWritingStyleLabel(u.writing_style)}</span>{src("writing_style")}
              <button type="button" className="lg-edit" onClick={() => onEdit("writing_style")}>改</button></td>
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
              <button type="button" className="lg-edit" onClick={() => onEdit("retrieval_queries")}>改</button></td>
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
              <button type="button" className="lg-edit" onClick={() => onEdit("world")}>改</button>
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
        <button type="button" className="lg-confirm" onClick={onConfirm} disabled={busy}>
          确认，开启这段人生 →
        </button>
      </div>
    </div>
  );
}

export function V2LandingPage({ openGuide = false }: { openGuide?: boolean }) {
  const nav = useNavigate();
  const { quickStartFromTables, busy, error, progress } = useV2Store();

  const [stage, setStage] = useState<Stage>(openGuide ? "chat" : "landing");
  const guideStarted = useRef(false);
  const [entries, setEntries] = useState<Entry[]>([]);
  const [tables, setTables] = useState<BlueprintTables>(emptyTables());
  const [meta, setMeta] = useState<GuideMeta>(emptyMeta());
  const [editEntries, setEditEntries] = useState<Entry[]>([]);
  const [guideLoading, setGuideLoading] = useState(false);
  const [enableMinigames, setEnableMinigames] = useState<boolean>(readEnableMinigamesPreference);

  const tablesRef = useRef<BlueprintTables>(emptyTables());
  const metaRef = useRef<GuideMeta>(emptyMeta());
  const gapRef = useRef<Record<string, unknown> | null>(null);
  const enableMinigamesRef = useRef<boolean>(enableMinigames);
  const historyRef = useRef<HistoryItem[]>([]);
  const entriesRef = useRef<Entry[]>([]);
  const idRef = useRef(0);
  const sessionTokenRef = useRef(0);
  const bottomRef = useRef<HTMLDivElement | null>(null);
  const cardResolvers = useRef<Record<number, (value: string) => void>>({});
  const editResolvers = useRef<Record<number, (value: string) => void>>({});
  const [, forceRender] = useState(0);

  useEffect(() => {
    if (stage === "landing") return;
    bottomRef.current?.scrollIntoView?.({ behavior: "smooth", block: "end" });
  }, [stage, entries.length, editEntries.length, guideLoading]);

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
  const removeEntry = (id: number) => {
    const next = entriesRef.current.filter((e) => e.id !== id);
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

  const resetToLanding = useCallback(() => {
    if (busy) return;
    sessionTokenRef.current += 1;
    if (openGuide) { nav("/v2", { replace: true }); return; }
    setGuideLoading(false);
    setStage("landing");
    tablesRef.current = emptyTables();
    metaRef.current = emptyMeta();
    gapRef.current = null;
    historyRef.current = [];
    entriesRef.current = [];
    cardResolvers.current = {};
    editResolvers.current = {};
    setTables(emptyTables());
    setMeta(emptyMeta());
    setEntries([]);
    setEditEntries([]);
  }, [busy, nav, openGuide]);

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
      const turnSession = sessionTokenRef.current;
      const busyId = pushEntry({ kind: "busy", text: "看山思考中…" });
      setGuideLoading(true);
      let res: GuideChatReply;
      try {
        res = await v2Api.guideChat(
          history,
          tablesRef.current,
          confirmed,
          answers ?? null,
          metaRef.current,
        );
      } catch (e) {
        removeEntry(busyId);
        if (sessionTokenRef.current === turnSession) {
          pushEntry({ kind: "error", text: `引导服务没能连上：${String((e as Error).message || e)}` });
        }
        return null;
      } finally {
        if (sessionTokenRef.current === turnSession) {
          setGuideLoading(false);
        }
      }

      removeEntry(busyId);
      if (sessionTokenRef.current !== turnSession) {
        return null;
      }

      try {
        updateState(res);
        pushEntry({ kind: "ai", text: res.reply });
        historyRef.current = [...history, { role: "assistant", content: res.reply }];

        if (res.ready) {
          // 后端已确认三表定稿：直接建局进故事，不再等用户二次操作
          try {
            await goStory(res.tables);
          } catch (e) {
            if (sessionTokenRef.current === turnSession) {
              pushEntry({ kind: "error", text: `建局失败：${String((e as Error).message || e)}` });
            }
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
        if (sessionTokenRef.current === turnSession) {
          pushEntry({ kind: "error", text: `引导服务没能连上：${String((e as Error).message || e)}` });
        }
        return null;
      }
    },
    [goStory],
  );

  useEffect(() => {
    if (!openGuide || guideStarted.current) return;
    guideStarted.current = true;
    void runTurn();
  }, [openGuide, runTurn]);

  const start = () => {
    sessionTokenRef.current += 1;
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
      if (field === "protagonist_gender") {
        return {
          header: "主角性别", question: "这一段人生里，你想以什么身份代入？",
          description: "决定主角视角，也可以交给故事自由安排。",
          targetField: "protagonist_gender",
          options: [
            { label: "男主", description: "男性主角视角" },
            { label: "女主", description: "女性主角视角" },
            { label: "都行", description: "不指定，按故事自然展开" },
          ],
        };
      }
      if (field === "writing_style") {
        return {
          header: "小说文风",
          question: "希望故事读起来是什么文风？",
          description: "选「默认」则按所选主题自动匹配原定文风。",
          targetField: "writing_style",
          allowCustom: false,
          options: [
            { label: "古风", description: "古典意象与雅致语感，克制留白、对话带古韵" },
            { label: "网文", description: "强节奏与密集钩子，冲突直接、推进干脆利落" },
            { label: "现代", description: "当代都市白描口语，烟火气与真实生活质感" },
            { label: "日轻", description: "轻小说 / Gal 感，高密对白与冷幽默内心吐槽" },
            { label: "默认", description: "按所选主题自动匹配最贴合的原定文风" },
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
      const turnSession = sessionTokenRef.current;
      const answers: Record<string, string> = { [field]: value };
      setGuideLoading(true);
      let res: GuideChatReply;
      try {
        res = await v2Api.guideChat(
          historyRef.current,
          tablesRef.current,
          false,
          answers,
          metaRef.current,
        );
      } finally {
        if (sessionTokenRef.current === turnSession) {
          setGuideLoading(false);
        }
      }
      if (sessionTokenRef.current !== turnSession) return;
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
      <main className="lg-home sw-archive-hub">
        <StoryAccountPanel>
          <div className="sw-hub-nav">
            <Link to="/v2">← 返回首页</Link>
            <button type="button" onClick={start}>开启另一段人生 →</button>
          </div>
          <div className="sw-minigame-bar" id="preferences">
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
      <GuideLayout stage={stage} tables={tables} onBack={resetToLanding} busy={busy}>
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
            {(() => {
              let activeEditAskIndex = -1;
              for (let i = editEntries.length - 1; i >= 0; i -= 1) {
                if (editEntries[i].kind === "ask" && editEntries[i].locked === undefined) {
                  activeEditAskIndex = i;
                  break;
                }
              }
              return editEntries.map((e, idx) => (
                <div className={`lg-msg ${e.locked !== undefined ? "is-collapsed-ask" : ""}`} key={e.id}>
                  <div className="lg-avatar"><GuideBrandIcon size={16} /></div>
                  <div className="lg-body" style={{ maxWidth: "96%" }}>
                    {e.locked !== undefined ? (
                      <LockedAskPill question={e.question} locked={e.locked} />
                    ) : (
                      <>
                        <div className="lg-who">故事向导 · 请确认修改</div>
                        <AskCard
                          question={e.question!}
                          isActive={idx === activeEditAskIndex}
                          onAnswer={(v) => editResolvers.current[e.id]?.(v)}
                        />
                      </>
                    )}
                  </div>
                </div>
              ));
            })()}
          </div>
          <div ref={bottomRef} />
      </GuideLayout>
    );
  }

  let activeAskIndex = -1;
  for (let i = entries.length - 1; i >= 0; i -= 1) {
    if (entries[i].kind === "ask" && entries[i].locked === undefined) {
      activeAskIndex = i;
      break;
    }
  }
  const hasActiveAsk = activeAskIndex >= 0;
  let askCount = 0;

  return (
    <GuideLayout stage={stage} tables={tables} onBack={resetToLanding} busy={busy}>
        <div className={`lg-log ${hasActiveAsk ? "has-active-ask" : ""}`}>
          {entries.map((e, idx) => {
            const isAsk = e.kind === "ask";
            if (isAsk) askCount += 1;
            const isHistory = hasActiveAsk && idx < activeAskIndex;
            const isCollapsedAsk = isAsk && e.locked !== undefined;
            const msgCls = [
              "lg-msg",
              e.kind === "user" ? "user" : "",
              isHistory ? "is-history" : "",
              isCollapsedAsk ? "is-collapsed-ask" : "",
            ]
              .filter(Boolean)
              .join(" ");

            return (
              <div className={msgCls} key={e.id}>
                {e.kind === "user" ? (
                  <div className="lg-body">
                    <div className="lg-who">你</div>
                    <div className="lg-bubble">{e.text}</div>
                  </div>
                ) : e.kind === "ask" ? (
                  <>
                    <div className="lg-avatar"><GuideBrandIcon size={16} /></div>
                    <div className="lg-body" style={{ maxWidth: "96%" }}>
                      {e.locked !== undefined ? (
                        <LockedAskPill question={e.question} locked={e.locked} />
                      ) : (
                        <>
                          <div className="lg-who">故事向导 · 请你选一下</div>
                          <AskCard
                            question={e.question!}
                            isActive={idx === activeAskIndex}
                            stepNumber={askCount}
                            onAnswer={(v) => cardResolvers.current[e.id]?.(v)}
                          />
                        </>
                      )}
                    </div>
                  </>
                ) : e.kind === "busy" ? (
                  <>
                    <div className="lg-avatar"><GuideBrandIcon size={16} /></div>
                    <div className="lg-busy">{e.text}</div>
                  </>
                ) : e.kind === "error" ? (
                  <>
                    <div className="lg-avatar"><GuideBrandIcon size={16} /></div>
                    <div className="lg-error">{e.text}</div>
                  </>
                ) : (
                  <>
                    <div className="lg-avatar"><GuideBrandIcon size={16} /></div>
                    <div className="lg-body">
                      <div className="lg-who">故事向导</div>
                      <div className="lg-bubble">{e.text}</div>
                    </div>
                  </>
                )}
              </div>
            );
          })}
          {guideLoading && (
            <div className="lg-msg" aria-live="polite">
              <div className="lg-avatar"><GuideBrandIcon size={16} /></div>
              <div className="lg-body">
                <div className="lg-who">故事向导</div>
                <div className="lg-typing-bubble">
                  <span className="lg-typing" aria-hidden="true"><i /><i /><i /></span>
                  <span>故事向导正在斟酌下一问…</span>
                </div>
              </div>
            </div>
          )}
          {busy && <div className="lg-busy">{progress?.message || "正在准备故事…"}</div>}
          {error && <div className="lg-error">{error}</div>}
          <div ref={bottomRef} />
        </div>
    </GuideLayout>
  );
}

export default V2LandingPage;
