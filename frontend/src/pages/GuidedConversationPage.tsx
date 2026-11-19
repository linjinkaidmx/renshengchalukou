import { useEffect, useRef, useState, type FormEvent } from "react";
import { useStoryStore } from "../features/story/useStoryStore";
import type {
  GuidedConversationMessage,
  GuidedConversationTurnResult,
} from "../features/intent/guidedConversation.types";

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

export function GuidedConversationPage() {
  const { adapter } = useStoryStore();
  const [messages, setMessages] = useState<GuidedConversationMessage[]>([]);
  const [input, setInput] = useState("");
  const [threeTables, setThreeTables] = useState<Record<string, unknown> | null>(null);
  const [candidatePosts, setCandidatePosts] = useState<Array<Record<string, unknown>>>([]);
  const [searchFeedback, setSearchFeedback] = useState<Record<string, unknown> | null>(null);
  const [lastAction, setLastAction] = useState<string | null>(null);
  const [terminal, setTerminal] = useState(false);
  const [pending, setPending] = useState(false);
  const [error, setError] = useState("");
  const endRef = useRef<HTMLDivElement>(null);
  const hasConversation = messages.length > 0;
  const awaitingUser = lastAction === "ask_user";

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
      summary = "\n\n知乎检索暂时没有成功。请检查 CLI 登录状态、额度或网络后重试。";
    }

    const reply = `${result.assistant_message ?? "本轮处理已结束。"}${summary}`;
    setMessages((current) => [...current, { role: "assistant", content: reply }]);
    setLastAction(result.action);
    setTerminal(
      result.action === "material_library_ready"
      || result.action === "awaiting_fulltext"
      || result.action === "needs_review"
    );
  };

  const handleSubmit = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    const content = input.trim();
    if (!content || pending || terminal) return;
    if (!adapter.runGuidedConversationTurnStream) {
      setError("当前模式没有连接对话接口。");
      return;
    }

    const nextMessages: GuidedConversationMessage[] = [
      ...messages,
      { role: "user", content },
    ];
    setMessages(nextMessages);
    setInput("");
    setPending(true);
    setError("");
    try {
      const result = await adapter.runGuidedConversationTurnStream({
        messages: nextMessages,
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

  const resetConversation = () => {
    setMessages([]);
    setInput("");
    setThreeTables(null);
    setCandidatePosts([]);
    setSearchFeedback(null);
    setLastAction(null);
    setTerminal(false);
    setError("");
  };

  const placeholder = terminal
    ? "本轮已到达当前阶段终点；点击“新对话”开始新的故事方向。"
    : awaitingUser
      ? "回答上面的问题，AI 会根据回答继续判断…"
      : hasConversation
        ? "继续补充你想体验的处境、选择或限制…"
        : "用自己的话描述想体验的故事、处境、选择或限制…";

  const footer = terminal
    ? "当前阶段已完成；完整原文补齐或审核通过后才能进入正式素材库。"
    : awaitingUser
      ? "回答当前问题即可；不设固定问题顺序或固定追问次数。"
      : hasConversation
        ? "可以继续补充；AI 会按信息价值决定是否需要下一步追问。"
        : "先描述想体验的故事；AI 会动态判断是否需要补充信息。";

  useEffect(() => {
    endRef.current?.scrollIntoView?.({ behavior: "smooth", block: "end" });
  }, [messages, pending, error]);

  return (
    <main className="guided-page">
      <header className="guided-header">
        <h1>人生岔路口</h1>
      </header>

      <section className="guided-chat-card" aria-label="故事偏好输入">
        <div className="guided-chat-scroll" aria-live="polite">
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

        <form className="guided-composer" onSubmit={handleSubmit}>
          <textarea
            id="guided-input"
            aria-label="描述想体验的故事"
            value={input}
            onChange={(event) => setInput(event.target.value)}
            placeholder={placeholder}
            rows={4}
            disabled={pending || terminal}
          />
          <div className="guided-composer-footer">
            <span>{footer}</span>
            <div className="guided-composer-actions">
              <button className="btn btn-secondary" type="button" onClick={resetConversation} disabled={pending || !hasConversation}>
                新对话
              </button>
              <button className="btn btn-primary" type="submit" disabled={pending || terminal || !input.trim()}>
                {pending ? "处理中…" : awaitingUser ? "提交回答" : hasConversation ? "继续" : "开始体验"}
              </button>
            </div>
          </div>
        </form>
      </section>
    </main>
  );
}
