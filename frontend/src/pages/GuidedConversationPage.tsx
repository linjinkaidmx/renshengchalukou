import { useEffect, useRef, useState, type FormEvent } from "react";
import { useStoryStore } from "../features/story/useStoryStore";
import type {
  GuidedConversationMessage,
  GuidedConversationTurnResult,
} from "../features/intent/guidedConversation.types";

/** 用户按下「开始游戏」后发给 Agent 的第一句话；只进模型上下文，不显示成气泡。 */
export const START_SEED = "开始游戏。请先了解我想体验什么，然后问我第一个问题。";

type ChatMessage = GuidedConversationMessage & { hidden?: boolean };

function objectValue(value: unknown): Record<string, unknown> | null {
  return value && typeof value === "object" && !Array.isArray(value)
    ? value as Record<string, unknown>
    : null;
}

function arrayValue(value: unknown): Array<Record<string, unknown>> {
  return Array.isArray(value)
    ? value.filter((item): item is Record<string, unknown> => Boolean(item) && typeof item === "object")
    : [];
}

const EXAMPLE_PROMPTS = [
  "我想体验大厂 30 岁裸辞去小城市开一家独立咖啡馆，面对现实与理想落差。",
  "我想体验应届生拿到高薪外包和大厂边缘岗两个 offer 之间的纠结与后果。",
  "我想体验父母催婚压力下，选择回家考编还是继续在一线城市打拼。",
];

export function GuidedConversationPage() {
  const { adapter } = useStoryStore();
  const [history, setHistory] = useState<ChatMessage[]>([]);
  const [input, setInput] = useState("");
  const [threeTables, setThreeTables] = useState<Record<string, unknown> | null>(null);
  const [candidatePosts, setCandidatePosts] = useState<Array<Record<string, unknown>>>([]);
  const [searchFeedback, setSearchFeedback] = useState<Record<string, unknown> | null>(null);
  const [lastAction, setLastAction] = useState<string | null>(null);
  const [options, setOptions] = useState<string[]>([]);
  const [quickReplies, setQuickReplies] = useState<string[]>([]);
  const [terminal, setTerminal] = useState(false);
  const [pending, setPending] = useState(false);
  const [error, setError] = useState("");
  const endRef = useRef<HTMLDivElement>(null);
  const startedRef = useRef(false);
  const messages = history.filter((message) => !message.hidden);
  const hasConversation = messages.length > 0;
  const awaitingUser = lastAction === "ask_user";
  // 正常追问给 AI 生成的选项；检索失败时给两条兜底出路，保证永远有点得动的东西
  const chips = options.length > 0 ? options : quickReplies;

  const applyResult = (result: GuidedConversationTurnResult) => {
    if (result.three_tables) setThreeTables(result.three_tables);
    if (Array.isArray(result.candidate_posts)) setCandidatePosts(arrayValue(result.candidate_posts));
    if (objectValue(result.search_feedback)) setSearchFeedback(objectValue(result.search_feedback));

    const library = objectValue(result.material_library);
    const counts = objectValue(library?.counts);
    let summary = "";
    if (result.action === "material_library_ready" && counts) {
      const pendingCount = Number(counts.pending_fulltext ?? 0);
      const unavailableCount = Number(counts.unavailable_sources ?? 0);
      summary = `

候选 ${String(result.candidate_count ?? 0)} 篇；合格事件片段 ${String(counts.eligible_fragments ?? 0)} 个；已抽取 ${String(counts.selected_fragments ?? 0)} 个。${pendingCount ? "\n待补全文 " + pendingCount + " 篇。" : ""}${unavailableCount ? "\n原文不可用 " + unavailableCount + " 篇。" : ""}`;
    } else if (result.action === "awaiting_fulltext") {
      const pendingItems = arrayValue(result.pending_fulltext);
      const pendingCount = pendingItems.length || Number(counts?.pending_fulltext ?? 0);
      const partialCount = Number(counts?.partial_sources ?? 0);
      const summaryOnlyCount = Number(counts?.summary_only_sources ?? 0);
      const pendingLinks = pendingItems.slice(0, 8).map((item) => {
        const title = String(item.title ?? item.content_id ?? "待补全文候选");
        const url = String(item.url ?? item.source_url ?? "");
        return url ? title + "：" + url : title;
      }).join("\n");
      summary = `

目前有 ${pendingCount} 篇候选等待完整正文（搜索摘要 ${summaryOnlyCount} 篇，部分正文 ${partialCount} 篇）。摘要或部分正文只能初筛和保留临时证据，不能作为完整故事。${pendingLinks ? "\n\n待补全文：\n" + pendingLinks : ""}`;
    } else if (result.action === "search_no_results") {
      summary = "\n\n本轮没有找到候选。可以补充更具体的处境或决策方向后继续。";
    } else if (result.action === "no_qualified_materials") {
      const unavailableCount = Number(counts?.unavailable_sources ?? 0);
      summary = unavailableCount
        ? `\n\n候选已完成三表筛选，但 ${unavailableCount} 篇原文无法读取，当前没有可入选片段。可以补充新的故事方向后继续。`
        : "\n\n候选已完成三表筛选，但暂时没有片段达到入选条件。可以补充新的故事方向后继续。";
    } else if (result.action === "search_unavailable") {
      summary = "\n\n可以先点下面的选项继续聊，或者换个方向再试一次。";
    }

    const reply = `${result.assistant_message ?? "本轮处理已结束。"}${summary}`;
    setHistory((current) => [...current, { role: "assistant", content: reply }]);
    setLastAction(result.action);
    setOptions(
      result.action === "ask_user" && Array.isArray(result.question_options)
        ? result.question_options.filter((item): item is string => typeof item === "string" && item.trim().length > 0)
        : [],
    );
    // 检索失败/无结果时给两条可点的出路，避免只剩一个空输入框
    setQuickReplies(
      result.action === "search_unavailable"
        ? ["先别搜了，继续问我", "换个故事方向"]
        : result.action === "search_no_results" || result.action === "no_qualified_materials"
          ? ["换个方向再搜", "先别搜了，继续问我"]
          : [],
    );
    setTerminal(
      result.action === "material_library_ready"
      || result.action === "awaiting_fulltext"
      || result.action === "needs_review"
    );
  };

  const runTurn = async (nextHistory: ChatMessage[]) => {
    if (!adapter.runGuidedConversationTurnStream) {
      setError("当前模式没有连接对话接口。");
      return;
    }
    setHistory(nextHistory);
    setPending(true);
    setError("");
    setOptions([]);
    setQuickReplies([]);
    try {
      const result = await adapter.runGuidedConversationTurnStream({
        messages: nextHistory.map(({ role, content }) => ({ role, content })),
        three_tables: threeTables,
        candidate_posts: candidatePosts,
        search_feedback: searchFeedback,
        refresh_search: Boolean(searchFeedback),
      }, () => undefined);
      applyResult(result);
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "本轮处理失败，请重试或新建对话。");
    } finally {
      setPending(false);
    }
  };

  // 从入口按下「开始游戏」进来：由 AI 先开口，用户不需要先打字
  useEffect(() => {
    if (startedRef.current) return;
    startedRef.current = true;
    void runTurn([{ role: "user", content: START_SEED, hidden: true }]);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [adapter]);

  const pickOption = (option: string) => {
    if (pending || terminal) return;
    void runTurn([...history, { role: "user", content: option }]);
  };

  const handleSubmit = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    const content = input.trim();
    if (!content || pending || terminal) return;
    setInput("");
    await runTurn([...history, { role: "user", content }]);
  };

  const resetConversation = () => {
    setInput("");
    setThreeTables(null);
    setCandidatePosts([]);
    setSearchFeedback(null);
    setLastAction(null);
    setOptions([]);
    setQuickReplies([]);
    setTerminal(false);
    setError("");
    void runTurn([{ role: "user", content: START_SEED, hidden: true }]);
  };

  const placeholder = terminal
    ? "本轮已到达当前阶段终点；点击“新对话”重新开始。"
    : chips.length > 0
      ? "点上面的选项即可；想补充别的就直接写一句。"
      : awaitingUser
        ? "回答上面的问题，AI 会根据回答继续判断…"
        : hasConversation
          ? "继续补充你想体验的处境、选择或限制…"
          : "AI 正在准备第一个问题…";

  const footer = terminal
    ? "当前阶段已完成；完整原文补齐或审核通过后才能进入正式素材库。"
    : chips.length > 0
      ? "直接点一个最接近的选项，也可以自己补一句。"
      : awaitingUser
        ? "回答当前问题即可；不设固定问题顺序或固定追问次数。"
        : hasConversation
          ? "可以继续补充；AI 会按信息价值决定是否需要下一步追问。"
          : "AI 会先问你一个问题，再按需要继续。";

  useEffect(() => {
    endRef.current?.scrollIntoView?.({ behavior: "smooth", block: "end" });
  }, [messages, pending, error, chips]);

  return (
    <main className="guided-page">
      <header className="guided-header">
        <h1>人生岔路口</h1>
      </header>

      <section className="guided-chat-card" aria-label="故事偏好输入">
        <div className="guided-chat-scroll" aria-live="polite">
          {!hasConversation && !pending ? (
            <div className="guided-welcome">
              <span className="guided-avatar">AI</span>
              <div className="guided-bubble">
                <p><strong>告诉我你想亲自走一遍怎样的人生岔路口。</strong></p>
                <p>你可以描述想代入的角色处境、面临的抉择冲突，或者在意的现实约束。我会按信息缺口动态追问，再去匹配或检索知乎真实亲历素材。</p>
              </div>
            </div>
          ) : null}
          {messages.map((message, index) => (
            <div className={"guided-message " + message.role} key={index}>
              {message.role === "assistant" ? <span className="guided-avatar">AI</span> : null}
              <div className="guided-bubble"><p>{message.content}</p></div>
            </div>
          ))}
          {pending ? <div className="guided-activity" role="status">AI 正在分析信息、检索候选或筛选素材…</div> : null}
          {error ? <div className="guided-error-panel" role="alert">{error}</div> : null}
          <div ref={endRef} />
        </div>

        {chips.length > 0 && !pending && !terminal ? (
          <div className="guided-options" role="group" aria-label="可选回答">
            {chips.map((option) => (
              <button
                className="guided-option"
                type="button"
                key={option}
                onClick={() => pickOption(option)}
                data-testid="guided-option"
              >
                {option}
              </button>
            ))}
          </div>
        ) : null}

        {!hasConversation && !pending ? (
          <div className="guided-options" aria-label="快捷示例方向">
            {EXAMPLE_PROMPTS.map((sample) => (
              <button
                key={sample}
                className="guided-option"
                type="button"
                onClick={() => setInput(sample)}
              >
                {sample}
              </button>
            ))}
          </div>
        ) : null}

        <form className="guided-composer" onSubmit={handleSubmit}>
          <textarea
            id="guided-input"
            aria-label="描述想体验的故事"
            value={input}
            onChange={(event) => setInput(event.target.value)}
            placeholder={placeholder}
            rows={chips.length > 0 ? 2 : 4}
            disabled={pending || terminal}
          />
          <div className="guided-composer-footer">
            <span>{footer}</span>
            <div className="guided-composer-actions">
              <button className="btn btn-secondary" type="button" onClick={resetConversation} disabled={pending}>
                新对话
              </button>
              <button className="btn btn-primary" type="submit" disabled={pending || terminal || !input.trim()}>
                {pending ? "处理中…" : awaitingUser ? "提交回答" : "继续"}
              </button>
            </div>
          </div>
        </form>
      </section>
    </main>
  );
}
