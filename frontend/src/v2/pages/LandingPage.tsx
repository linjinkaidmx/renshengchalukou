// 首页：纯 AI 对话收集（蓝图 PRD v2.0 FR-1~FR-4）。
// 只有一条对话入口；三句必填由引导 Skill 驱动；Ask User 卡片内嵌在 AI 气泡里；
// 三表是唯一契约，确认后直接创建 run。无 tab、无固定问卷、不在入口问主角外貌。
import { useCallback, useEffect, useRef, useState } from "react";
import { useNavigate } from "react-router-dom";
import { InlineAskCard } from "../../shared/ask/InlineAskCard";
import { v2Api } from "../api";
import { listSavedRunIds, useV2Store } from "../store";
import type { BlueprintTables, GuideAskUser } from "../types";

interface ChatMsg {
  role: "user" | "assistant";
  content: string;
  ask_user?: GuideAskUser | null;
}

export function V2LandingPage() {
  const nav = useNavigate();
  const { createFromTablesAndPrepareOpenings, busy, error } = useV2Store();
  const [messages, setMessages] = useState<ChatMsg[]>([]);
  const [tables, setTables] = useState<BlueprintTables | null>(null);
  const [input, setInput] = useState("");
  const [chatting, setChatting] = useState(false);
  const [needConfirm, setNeedConfirm] = useState(false);
  const [saved] = useState<string[]>(() => listSavedRunIds());
  const booted = useRef(false);

  const runTurn = useCallback(
    async (history: ChatMsg[], currentTables: BlueprintTables | null, confirmed = false) => {
      setChatting(true);
      try {
        const res = await v2Api.guideChat(
          history.map((m) => ({ role: m.role, content: m.content })),
          currentTables,
          confirmed,
        );
        setTables(res.tables);
        setNeedConfirm(Boolean(res.need_confirm));
        setMessages([
          ...history,
          { role: "assistant", content: res.reply, ask_user: res.ask_user },
        ]);
        return res;
      } catch (e) {
        setMessages([
          ...history,
          { role: "assistant", content: `抱歉，刚才没连上引导服务：${String((e as Error).message || e)}`, ask_user: null },
        ]);
        return null;
      } finally {
        setChatting(false);
      }
    },
    [],
  );

  // 挂载即开场：AI 主动问第一句（隐藏种子不显示，屏幕上只看到 AI 的问题）
  useEffect(() => {
    if (booted.current) return;
    booted.current = true;
    void runTurn([], null);
  }, [runTurn]);

  const send = async (value: string) => {
    const text = value.trim();
    if (!text || chatting || busy) return;
    const history: ChatMsg[] = [
      ...messages,
      { role: "user", content: text, ask_user: null },
    ];
    setMessages(history);
    setInput("");
    setNeedConfirm(false);
    await runTurn(history, tables);
  };

  const confirmAndStart = async () => {
    if (!tables || chatting || busy) return;
    const history: ChatMsg[] = [
      ...messages,
      { role: "user", content: "确认", ask_user: null },
    ];
    setMessages(history);
    setNeedConfirm(false);
    const res = await runTurn(history, tables, true);
    if (res?.ready) {
      const runId = await createFromTablesAndPrepareOpenings(res.tables);
      nav(`/v2/opening/${runId}`);
    }
  };

  // 蓝图 FR-4.2：用户可要求修改 → 清空三表重新走三句话
  const restart = () => {
    if (chatting || busy) return;
    setMessages([]);
    setTables(null);
    setNeedConfirm(false);
    void runTurn([], null);
  };

  const last = messages[messages.length - 1];
  const activeCard = !chatting && last?.role === "assistant" ? last.ask_user : null;

  return (
    <main className="v2-page">
      <section className="v2-hero">
        <h1>人生岔路口</h1>
        <p className="v2-tagline">每一条路，都是一段真实活过的人生。</p>
        <p className="v2-note">跟看山聊三句，去找三篇真实开头。</p>
      </section>

      <section className="v2-card">
        <div className="v2-chat-panel">
          <div className="v2-chat-log" aria-live="polite">
            {messages.map((m, idx) => (
              <div key={idx} className={`v2-chat-msg ${m.role}`}>
                <span className="v2-chat-role">{m.role === "assistant" ? "看山引导" : "你"}</span>
                <div className="v2-chat-bubble">{m.content}</div>
              </div>
            ))}

            {/* 最后一条 AI 消息内嵌 Ask User 卡片：选项在气泡里，不在窗口外 */}
            {activeCard && (
              <div className="v2-chat-msg assistant">
                <InlineAskCard card={activeCard} onAnswer={(v) => void send(v)} />
              </div>
            )}

            {(chatting || busy) && <p className="v2-busy">看山正在想…</p>}
            {error && <p className="v2-error">{error}</p>}
          </div>

          {needConfirm && !chatting && (
            <div className="v2-confirm-row">
              <button className="v2-primary" disabled={busy} onClick={() => void confirmAndStart()}>
                确认，去找开头 →
              </button>
              <button
                className="v2-link"
                onClick={restart}
              >
                我想改一下
              </button>
            </div>
          )}

          <div className="v2-chat-input-row">
            <input
              type="text"
              className="v2-input"
              placeholder="也可以直接打字…"
              value={input}
              disabled={chatting || busy}
              onChange={(e) => setInput(e.target.value)}
              onKeyDown={(e) => {
                if (e.key === "Enter" && !e.shiftKey) {
                  e.preventDefault();
                  void send(input);
                }
              }}
            />
            <button
              type="button"
              className="v2-pager-btn primary"
              disabled={chatting || busy || !input.trim()}
              onClick={() => void send(input)}
            >
              发送
            </button>
          </div>
        </div>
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
