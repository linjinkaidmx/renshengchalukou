import { useCallback, useEffect, useRef, useState } from "react";
import { useLocation, useNavigate, useParams } from "react-router-dom";
import { v2Api } from "../../shared/api";
import { MiniGameHost } from "./MiniGameHost";
import { useV2Store } from "../story/store";
import type { MiniGameSession, StoryNode } from "../../shared/types";
import "../../styles/v2.css";

interface MiniGameRouteState {
  session?: MiniGameSession;
  backgroundUrl?: string | null;
  genre?: string | null;
  storyContext?: string | null;
}

interface StoredVisualContext {
  backgroundUrl?: string | null;
  genre?: string | null;
  storyContext?: string | null;
}

function readStoredContext(runId: string): StoredVisualContext {
  if (!runId) return {};
  try {
    const raw = window.localStorage.getItem(`lks-v2-minigame:${runId}`);
    if (!raw) return {};
    return JSON.parse(raw) as StoredVisualContext;
  } catch {
    return {};
  }
}

/**
 * 独立全屏小游戏舞台页面：
 * - 剧情路线 `/v2/story/:runId/minigame/:gameType/:sessionId`：完成后写回新节点并跳回 `/v2/story/:runId`；
 * - 试玩路线 `/v2/minigames/:gameType`：无副作用试玩并可返回 `/v2/minigames` 实验室。
 */
export function MiniGamePlayPage() {
  const { runId = "", gameType = "", sessionId = "" } = useParams();
  const isStoryMode = Boolean(runId && sessionId);
  const location = useLocation();
  const nav = useNavigate();
  const { run, applyCommittedNode } = useV2Store();

  const routeState = (location.state ?? null) as MiniGameRouteState | null;
  const storedCtx = isStoryMode ? readStoredContext(runId) : {};

  const [session, setSession] = useState<MiniGameSession | null>(() => routeState?.session ?? null);
  const [loading, setLoading] = useState(!routeState?.session);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const completedNodeRef = useRef<StoryNode | null>(null);
  const pendingPreview = useRef<{ gameType: string; request: ReturnType<typeof v2Api.startMinigamePreview> } | null>(null);

  const backgroundUrl = routeState?.backgroundUrl ?? storedCtx.backgroundUrl ?? null;
  const genre = routeState?.genre ?? storedCtx.genre ?? null;
  const storyContext = routeState?.storyContext ?? storedCtx.storyContext ?? null;

  const returnToOrigin = useCallback(() => {
    if (isStoryMode) {
      window.localStorage.removeItem(`lks-v2-minigame:${runId}`);
      nav(`/v2/story/${encodeURIComponent(runId)}`, { replace: true });
    } else {
      nav("/v2/minigames", { replace: true });
    }
  }, [isStoryMode, nav, runId]);

  const loadPreview = useCallback(async () => {
    if (!gameType || pendingPreview.current?.gameType === gameType) return;
    setLoading(true);
    setError(null);
    const request = v2Api.startMinigamePreview(gameType);
    pendingPreview.current = { gameType, request };
    try {
      const res = await request;
      if (pendingPreview.current?.request === request) setSession(res.session);
    } catch (err: unknown) {
      if (pendingPreview.current?.request === request) setError(err instanceof Error ? err.message : "小游戏加载失败");
    } finally {
      if (pendingPreview.current?.request === request) {
        pendingPreview.current = null;
        setLoading(false);
      }
    }
  }, [gameType]);

  // 刷新恢复或试玩直达加载
  useEffect(() => {
    let alive = true;
    if (isStoryMode) {
      if (routeState?.session && routeState.session.session_id === sessionId) {
        setSession(routeState.session);
        setLoading(false);
        return () => {
          alive = false;
        };
      }
      setLoading(true);
      setError(null);
      void (async () => {
        try {
          const res = await v2Api.getMinigameSession(runId, sessionId);
          if (!alive) return;
          const fetched = res.session;
          setSession(fetched);
          if (fetched.status === "passed" || fetched.status === "failed") {
            const committed = await v2Api.completeMinigame(runId, fetched.session_id);
            if (!alive) return;
            completedNodeRef.current = committed.node;
            setSession(committed.session);
          } else if (fetched.status === "expired" || fetched.status === "invalidated") {
            setError("这次小游戏会话已失效，请返回原对话页面重新选择。");
          }
        } catch (err: unknown) {
          if (!alive) return;
          setError(err instanceof Error ? err.message : "恢复小游戏失败");
        } finally {
          if (alive) setLoading(false);
        }
      })();
    } else if (!routeState?.session) {
      void loadPreview();
    } else {
      setLoading(false);
    }
    return () => {
      alive = false;
    };
  }, [isStoryMode, loadPreview, routeState?.session, runId, sessionId]);

  const handleSubmit = useCallback(
    async (answer: Record<string, unknown>) => {
      if (!session || busy) return;
      setBusy(true);
      setError(null);
      if (isStoryMode) {
        try {
          const judged = await v2Api.completeMinigame(runId, session.session_id, answer, { commit: false });
          completedNodeRef.current = judged.node;
          setSession(judged.session);
          if (judged.session.status === "passed" || judged.session.status === "failed") {
            const committed = await v2Api.completeMinigame(runId, session.session_id);
            completedNodeRef.current = committed.node;
            setSession(committed.session);
          }
        } catch (err: unknown) {
          setError(err instanceof Error ? err.message : "小游戏判定失败");
          try {
            const recovered = await v2Api.getMinigameSession(runId, session.session_id);
            setSession(recovered.session);
          } catch {
            // 保留当前错误提示，允许玩家手动重试或返回
          }
        } finally {
          setBusy(false);
        }
        return;
      }

      try {
        const res = await v2Api.submitMinigamePreview(session.session_id, answer);
        setSession(res.session);
      } catch (err: unknown) {
        setError(err instanceof Error ? err.message : "试玩结算失败");
      } finally {
        setBusy(false);
      }
    },
    [busy, isStoryMode, runId, session],
  );

  const handleContinue = useCallback(async () => {
    if (!session || busy) return;
    if (!isStoryMode) {
      nav("/v2/minigames");
      return;
    }

    setBusy(true);
    setError(null);
    try {
      let nextNode = completedNodeRef.current;
      if (session.status === "passed" || session.status === "failed") {
        const committed = await v2Api.completeMinigame(runId, session.session_id);
        setSession(committed.session);
        nextNode = committed.node;
      }
      window.localStorage.removeItem(`lks-v2-minigame:${runId}`);
      completedNodeRef.current = null;
      if (run) {
        await applyCommittedNode(runId, nextNode);
      }
      nav(`/v2/story/${encodeURIComponent(runId)}`, { replace: true });
    } catch (err: unknown) {
      setError(err instanceof Error ? err.message : "继续剧情失败，请返回原对话重试");
    } finally {
      setBusy(false);
    }
  }, [applyCommittedNode, busy, isStoryMode, nav, run, runId, session]);

  if (loading) {
    return (
      <main className="v2-page">
        <div className="v2-card" role="status">
          正在部署独立挑战舞台…
        </div>
      </main>
    );
  }

  if (!session) {
    return (
      <main className="v2-page">
        <div className="v2-card" role="alert">
          <p className="minigame-error">{error || "未找到小游戏会话"}</p>
          <button type="button" className="minigame-primary" onClick={returnToOrigin}>
            {isStoryMode ? "返回原对话页面" : "返回小游戏实验室"}
          </button>
        </div>
      </main>
    );
  }

  return (
    <MiniGameHost
      session={session}
      busy={busy}
      error={error}
      eyebrow={isStoryMode ? "独立挑战舞台 · 完成后回到原对话" : "小游戏实验室 · 独立试玩舞台"}
      continueLabel={isStoryMode ? "回到原对话继续剧情" : "返回实验室"}
      backgroundUrl={backgroundUrl}
      genre={genre}
      storyContext={storyContext}
      backLabel={isStoryMode ? undefined : "← 返回实验室"}
      onBack={isStoryMode ? undefined : () => nav("/v2/minigames")}
      onReplay={isStoryMode ? undefined : () => void loadPreview()}
      onSubmit={(ans) => void handleSubmit(ans)}
      onContinue={() => void handleContinue()}
    />
  );
}
