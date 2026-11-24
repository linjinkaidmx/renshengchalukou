import { useCallback, useEffect, useState } from "react";
import { Link } from "react-router-dom";
import { v2Api } from "../api";
import { MiniGameHost } from "../minigame/MiniGameHost";
import type { MiniGameCatalogItem, MiniGameSession } from "../types";
import "../../styles/v2.css";

interface PlayStats {
  played: number;
  passed: number;
}

export function MiniGamePlaygroundPage() {
  const [games, setGames] = useState<MiniGameCatalogItem[]>([]);
  const [loading, setLoading] = useState(true);
  const [pageError, setPageError] = useState<string | null>(null);
  const [activeSession, setActiveSession] = useState<MiniGameSession | null>(null);
  const [busy, setBusy] = useState(false);
  const [modalError, setModalError] = useState<string | null>(null);
  const [statsByType, setStatsByType] = useState<Record<string, PlayStats>>({});

  useEffect(() => {
    let alive = true;
    v2Api
      .listMinigameCatalog()
      .then((res) => {
        if (!alive) return;
        setGames(res.games ?? []);
        setPageError(null);
      })
      .catch((err: unknown) => {
        if (!alive) return;
        setPageError(String((err as Error)?.message || err));
      })
      .finally(() => {
        if (alive) setLoading(false);
      });
    return () => {
      alive = false;
    };
  }, []);

  const handleStart = useCallback(async (gameType: string) => {
    setBusy(true);
    setModalError(null);
    setPageError(null);
    try {
      const res = await v2Api.startMinigamePreview(gameType);
      setActiveSession(res.session);
    } catch (err: unknown) {
      const msg = String((err as Error)?.message || err);
      if (activeSession) {
        setModalError(msg);
      } else {
        setPageError(msg);
      }
    } finally {
      setBusy(false);
    }
  }, [activeSession]);

  const handleSubmit = useCallback(
    async (answer: Record<string, unknown>) => {
      if (!activeSession || busy) return;
      setBusy(true);
      setModalError(null);
      try {
        const res = await v2Api.submitMinigamePreview(activeSession.session_id, answer);
        const updated = res.session;
        setActiveSession(updated);
        setStatsByType((prev) => {
          const cur = prev[updated.game_type] ?? { played: 0, passed: 0 };
          return {
            ...prev,
            [updated.game_type]: {
              played: cur.played + 1,
              passed: cur.passed + (updated.result === "passed" ? 1 : 0),
            },
          };
        });
      } catch (err: unknown) {
        setModalError(String((err as Error)?.message || err));
      } finally {
        setBusy(false);
      }
    },
    [activeSession, busy],
  );

  return (
    <main className="v2-page">
      <div className="v2-topbar">
        <Link className="v2-link" to="/v2">
          ← 返回首页
        </Link>
        <span className="v2-meta">小游戏实验室 · 不影响正式剧情对局</span>
      </div>

      <section className="v2-hero">
        <h1>过场小游戏实验室</h1>
        <p className="v2-tagline">
          共 {games.length || 6} 款风格各异的轻挑战。故事开启小游戏开关后，将在关键节点自动轮换触发。
        </p>
      </section>

      {pageError ? (
        <div className="v2-card" role="alert">
          <p className="minigame-error">{pageError}</p>
        </div>
      ) : null}

      {loading ? (
        <div className="v2-card">正在加载小游戏目录…</div>
      ) : (
        <section className="mg-lab-grid" aria-label="小游戏列表">
          {games.map((game) => {
            const stat = statsByType[game.type];
            const statCls = stat
              ? stat.passed > 0
                ? "is-passed"
                : "is-failed"
              : "";
            return (
              <article className="mg-lab-card" key={game.type}>
                <div className="mg-lab-card-head">
                  <span className="mg-lab-badge">{game.category}</span>
                  <span className="mg-lab-time">约 {game.estimated_seconds} 秒</span>
                </div>
                <h2>{game.title}</h2>
                <p className="mg-lab-summary">{game.summary}</p>
                <div className="mg-lab-card-foot">
                  <span className={`mg-lab-record ${statCls}`}>
                    {stat ? `已试玩 ${stat.played} 次 · 通关 ${stat.passed} 次` : `类型：${game.type}`}
                  </span>
                  <button
                    className="minigame-primary"
                    type="button"
                    disabled={busy}
                    onClick={() => void handleStart(game.type)}
                  >
                    开始试玩
                  </button>
                </div>
              </article>
            );
          })}
        </section>
      )}

      {activeSession ? (
        <MiniGameHost
          session={activeSession}
          busy={busy}
          error={modalError}
          eyebrow="小游戏实验室 · 试玩挑战"
          continueLabel="返回实验室"
          onReplay={() => void handleStart(activeSession.game_type)}
          onSubmit={(ans) => void handleSubmit(ans)}
          onContinue={() => {
            setActiveSession(null);
            setModalError(null);
          }}
        />
      ) : null}
    </main>
  );
}
