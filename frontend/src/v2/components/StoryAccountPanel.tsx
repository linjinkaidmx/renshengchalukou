import { useEffect, useRef, useState, type CSSProperties, type ReactNode } from "react";
import { v2Api } from "../api";
import type { StoryRun } from "../types";
import { JourneyHeader } from "./JourneyHeader";
import { StoryArchiveCard } from "./StoryArchiveCard";

type AuthStatus = Awaited<ReturnType<typeof v2Api.authMe>>;

function runLink(run: StoryRun): string {
  const rid = encodeURIComponent(run.run_id);
  if (run.status === "completed") return "/v2/ending/" + rid;
  return "/v2/story/" + rid;
}

function clearRunLocalState(runId: string): void {
  try {
    window.localStorage.removeItem(`lks-v2-minigame:${runId}`);
    const galPrefix = `lks-v2-gal:${runId}:`;
    const pagePrefix = `lks-v2-page:${runId}:`;
    const toRemove: string[] = [];
    for (let i = 0; i < window.sessionStorage.length; i += 1) {
      const k = window.sessionStorage.key(i);
      if (k && (k.startsWith(galPrefix) || k.startsWith(pagePrefix))) {
        toRemove.push(k);
      }
    }
    toRemove.forEach((k) => window.sessionStorage.removeItem(k));
  } catch {
    // Storage may be unavailable in private browsing.
  }
}

function playTime(run: StoryRun) {
  return Date.parse(run.last_played_at || run.updated_at || run.created_at) || 0;
}

export function StoryAccountPanel({ children }: { children?: ReactNode }) {
  const [auth, setAuth] = useState<AuthStatus | null>(null);
  const [runs, setRuns] = useState<StoryRun[]>([]);
  const [loading, setLoading] = useState(true);
  const [loadError, setLoadError] = useState(false);
  const [revision, setRevision] = useState(0);
  const [showAll, setShowAll] = useState(() => window.location.hash === "#story-archives");
  const [confirmDeleteId, setConfirmDeleteId] = useState<string | null>(null);
  const [deletingId, setDeletingId] = useState<string | null>(null);
  const [deleteError, setDeleteError] = useState("");
  const archives = useRef<HTMLElement>(null);
  const [arrived, setArrived] = useState(false);
  const enteredViaArchiveLink = useRef(window.location.hash === "#story-archives");

  useEffect(() => {
    if (loading || !enteredViaArchiveLink.current) return;
    enteredViaArchiveLink.current = false;
    if (window.location.hash === "#story-archives") archives.current?.scrollIntoView?.({ block: "start" });
  }, [loading]);

  useEffect(() => {
    if (!archives.current || !("IntersectionObserver" in window)) return;
    const observer = new IntersectionObserver(([entry]) => {
      if (entry.isIntersecting) {
        setArrived(true);
        observer.disconnect();
      }
    });
    observer.observe(archives.current);
    return () => observer.disconnect();
  }, []);

  function refresh() {
    setLoading(true);
    setRuns([]);
    setAuth(null);
    setLoadError(false);
    setDeleteError("");
    setConfirmDeleteId(null);
    setRevision((n) => n + 1);
  }

  useEffect(() => {
    let active = true;
    async function load() {
      try {
        // Establish the guest/account cookie before requesting its private archive.
        const who = await v2Api.authMe();
        if (!active) return;
        setAuth(who);
        const stories = await v2Api.listRuns();
        if (active) setRuns([...stories.runs].sort((a, b) => playTime(b) - playTime(a)));
      } catch {
        if (active) setLoadError(true);
      } finally {
        if (active) setLoading(false);
      }
    }
    void load();
    return () => { active = false; };
  }, [revision]);

  async function handleDeleteRun(runId: string) {
    setDeletingId(runId);
    setDeleteError("");
    try {
      await v2Api.deleteRun(runId);
      setRuns((prev) => prev.filter((item) => item.run_id !== runId));
      setConfirmDeleteId(null);
      clearRunLocalState(runId);
    } catch (e) {
      setDeleteError(e instanceof Error ? e.message : "删除存档失败，请重试。");
    } finally {
      setDeletingId(null);
    }
  }

  const visibleRuns = showAll ? runs : runs.slice(0, 2);
  return (
    <>
      <JourneyHeader auth={auth} onAccountChange={refresh} />
      {children}
      <section ref={archives} className={`sw-archives sw-width${arrived ? " is-visible" : ""}`}
        id="story-archives" aria-labelledby="sw-archives-title">
        <div className="sw-archives-head">
          <h2 id="sw-archives-title">我的人生档案</h2>
          {runs.length > 0 && <span className="sw-count">{runs.length} 份</span>}
          <button type="button" className="sw-all" aria-expanded={showAll} aria-controls="sw-archive-content"
            disabled={!runs.length} onClick={() => { setShowAll(!showAll); setConfirmDeleteId(null); }}>
            {showAll ? "收起" : "全部故事"} <span aria-hidden="true">{showAll ? "↑" : "→"}</span>
          </button>
        </div>
        {deleteError && <p className="sw-error" role="alert">{deleteError}</p>}
        <div id="sw-archive-content" aria-busy={loading}>
          {loading ? <p className="sw-empty" role="status">正在打开人生档案…</p>
            : loadError ? <div className="sw-empty" role="alert"><p>暂时没能打开人生档案。</p><button onClick={refresh}>重新加载</button></div>
            : !runs.length ? <div className="sw-empty"><h3>还没有故事档案</h3><p>开始体验后，可以在这里接着上次的选择往下走。</p></div>
            : <ul className="sw-archive-list">
              {visibleRuns.map((run, index) => (
                <li key={run.run_id} className="sw-archive-item" style={{ "--arrival": `${Math.min(index, 5) * 70}ms` } as CSSProperties}>
                  <StoryArchiveCard run={run} href={runLink(run)} expanded={showAll}>
                    {confirmDeleteId === run.run_id ? (
                      <div className="sw-delete-confirm">
                        <button type="button" disabled={deletingId !== null} onClick={() => void handleDeleteRun(run.run_id)}>
                          {deletingId ? "删除中…" : "确认删除"}
                        </button>
                        <button type="button" disabled={deletingId !== null} onClick={() => setConfirmDeleteId(null)}>取消</button>
                      </div>
                    ) : (
                      <button type="button" className="sw-delete" disabled={deletingId !== null}
                        aria-label={`删除档案 ${run.title || run.run_id}`} title="删除档案" onClick={() => setConfirmDeleteId(run.run_id)}>
                        <svg aria-hidden="true" viewBox="0 0 24 24" width="16" height="16" fill="none" stroke="currentColor" strokeWidth="1.5" strokeLinecap="round" strokeLinejoin="round">
                          <path d="M4.5 6.5h15m-11-3h7l1 3m-10 0 1 14h9l1-14M10 10v7m4-7v7" />
                        </svg>
                      </button>
                    )}
                  </StoryArchiveCard>
                </li>
              ))}
            </ul>}
        </div>
      </section>
    </>
  );
}
