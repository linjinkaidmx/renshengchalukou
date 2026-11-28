/** Home account and archive layout; guests may start without signing in. */
import { useEffect, useState, type ReactNode } from "react";
import { v2Api } from "../api";
import type { StoryRun } from "../types";
import { StoryArchiveCard } from "./StoryArchiveCard";
import rainCover from "../../assets/landing-original-rain.webp";
import travelerCover from "../../assets/landing-original-traveler.webp";

type AuthStatus = Awaited<ReturnType<typeof v2Api.authMe>>;

async function accountArchive() {
  const who = await v2Api.authMe();
  const { runs } = await v2Api.listRuns();
  return { who, runs };
}

function runLink(run: StoryRun): string {
  const rid = encodeURIComponent(run.run_id);
  if (run.status === "completed") return "/v2/ending/" + rid;
  return "/v2/story/" + rid;
}

function Chevron({ direction = "right" }: { direction?: "right" | "up" }) {
  return (
    <svg aria-hidden="true" width="14" height="14" viewBox="0 0 24 24" fill="none" style={{ transform: direction === "up" ? "rotate(-90deg)" : undefined }}>
      <path d="m9 5 7 7-7 7" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round"/>
    </svg>
  );
}

/** Small illustrative cover; the archive card retains the canonical metadata and progress logic. */
function StoryCover({ genre }: { genre: string }) {
  const rain = /suspense|horror|悬疑|恐怖|推理|惊悚/i.test(genre);
  const warm = /romance|healing|angst|言情|治愈|虐心/i.test(genre);
  return (
    <span className={`sw-cover${warm ? " is-warm" : ""}`} aria-hidden="true">
      <img src={rain ? rainCover : travelerCover} alt="" decoding="async" />
    </span>
  );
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
    // ignore storage access errors
  }
}

function ArchiveItem({
  run,
  confirming,
  deleting,
  onAskDelete,
  onCancelDelete,
  onConfirmDelete,
}: {
  run: StoryRun;
  confirming: boolean;
  deleting: boolean;
  onAskDelete: () => void;
  onCancelDelete: () => void;
  onConfirmDelete: () => void;
}) {
  const currentId = run.tree?.current_node_id;
  const current = currentId ? run.tree?.nodes?.[currentId] : undefined;
  const genreId = current?.genre || run.intent?.genre || run.story_type || "realistic";
  const label = run.title || run.run_id;
  return (
    <li className="sw-archive-item">
      <div className="sw-archive-layout">
        <StoryCover genre={genreId} />
        <StoryArchiveCard run={run} href={runLink(run)} />
        <div className="sw-archive-tools" onClick={(e) => e.stopPropagation()}>
          {confirming ? (
            <>
              <button
                type="button"
                className="sw-archive-del-confirm"
                disabled={deleting}
                onClick={onConfirmDelete}
              >
                {deleting ? "删除中…" : "确认删除"}
              </button>
              <button
                type="button"
                className="sw-archive-del-cancel"
                disabled={deleting}
                onClick={onCancelDelete}
              >
                取消
              </button>
            </>
          ) : (
            <button
              type="button"
              className="sw-archive-del"
              aria-label={`删除档案 ${label}`}
              disabled={deleting}
              onClick={onAskDelete}
            >
              删除
            </button>
          )}
        </div>
      </div>
    </li>
  );
}

export function StoryAccountPanel({ children }: { children?: ReactNode }) {
  const [auth, setAuth] = useState<AuthStatus | null>(null);
  const [runs, setRuns] = useState<StoryRun[]>([]);
  const [nickname, setNickname] = useState("看山旅人");
  const [busy, setBusy] = useState(false);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");
  const [accountOpen, setAccountOpen] = useState(() => window.location.hash === "#account");
  const [showAll, setShowAll] = useState(true);
  const [confirmDeleteId, setConfirmDeleteId] = useState<string | null>(null);
  const [deletingId, setDeletingId] = useState<string | null>(null);

  const refresh = async () => {
    setAuth(null);
    setRuns([]);
    setLoading(true);
    try {
      const data = await accountArchive();
      setAuth(data.who);
      setRuns(data.runs);
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    let active = true;
    void accountArchive()
      .then(({ who, runs: ownedRuns }) => {
        if (active) { setAuth(who); setRuns(ownedRuns); }
      })
      .catch(() => { if (active) setError("存档暂时无法加载"); })
      .finally(() => { if (active) setLoading(false); });
    return () => { active = false; };
  }, []);

  const mockLogin = async () => {
    setBusy(true); setError("");
    try {
      await v2Api.mockLogin(nickname);
      await refresh();
      setAccountOpen(false);
    } catch (e) {
      setError(e instanceof Error ? e.message : "登录失败");
    } finally {
      setBusy(false);
    }
  };

  const logout = async () => {
    setBusy(true); setError("");
    try {
      await v2Api.logout();
      await refresh();
      setAccountOpen(false);
    } catch (e) {
      setError(e instanceof Error ? e.message : "退出失败");
    } finally {
      setBusy(false);
    }
  };

  useEffect(() => {
    if (!accountOpen) return;
    const onEscape = (event: KeyboardEvent) => { if (event.key === "Escape") setAccountOpen(false); };
    window.addEventListener("keydown", onEscape);
    return () => window.removeEventListener("keydown", onEscape);
  }, [accountOpen]);

  const sortedRuns = [...runs].sort((a, b) =>
    Date.parse(b.last_played_at || b.updated_at) - Date.parse(a.last_played_at || a.updated_at)
  );

  const handleDeleteRun = async (runId: string) => {
    setDeletingId(runId);
    setError("");
    try {
      await v2Api.deleteRun(runId);
      setRuns((prev) => prev.filter((item) => item.run_id !== runId));
      setConfirmDeleteId((prev) => (prev === runId ? null : prev));
      clearRunLocalState(runId);
    } catch (e) {
      setError(e instanceof Error ? e.message : "删除存档失败");
    } finally {
      setDeletingId(null);
    }
  };

  return (
    <>
      <header className="sw-topbar">
        <div className="sw-brand">
          <svg aria-hidden="true" width="27" height="27" viewBox="0 0 32 32" fill="none">
            <rect x="5.8" y="5.8" width="20.4" height="20.4" rx="5" transform="rotate(45 16 16)" stroke="currentColor" strokeWidth="1.7"/>
            <circle cx="16" cy="16" r="3" fill="currentColor"/>
          </svg>
          <span>人生岔路口 <span className="sw-brand-en">· Story Weaver</span></span>
        </div>
        <div className="sw-account">
          <button type="button" className="sw-account-trigger" aria-label="账号" aria-expanded={accountOpen} aria-controls="sw-account-menu" onClick={() => setAccountOpen(!accountOpen)}>
            <svg aria-hidden="true" width="27" height="27" viewBox="0 0 24 24" fill="none">
              <circle cx="12" cy="7.5" r="4" stroke="currentColor" strokeWidth="1.65"/>
              <path d="M4.5 21v-2a7.5 7.5 0 0 1 15 0v2z" stroke="currentColor" strokeWidth="1.65" strokeLinejoin="round"/>
            </svg>
          </button>
          {accountOpen && (
            <div className="sw-account-card" id="sw-account-menu">
              <p>{auth?.authenticated ? "当前账号：" + auth.user?.nickname : "当前为游客，仍可直接开始故事。"}</p>
              {auth?.mock_login_available && (
                auth.authenticated ? (
                  <button type="button" disabled={busy} onClick={() => void logout()}>退出账号</button>
                ) : (
                  <div className="sw-login-row">
                    <input aria-label="模拟账号昵称" value={nickname} maxLength={32} onChange={(e) => setNickname(e.target.value)} />
                    <button type="button" disabled={busy || !nickname.trim()} onClick={() => void mockLogin()}>本地模拟登录</button>
                  </div>
                )
              )}
              {auth?.mock_login_available && <p className="sw-muted">开发演示账号只认本机登录凭证；正式跨设备登录等待知乎 OAuth 接入。</p>}
              {error && <p role="alert" className="sw-error">{error}</p>}
            </div>
          )}
        </div>
      </header>
      {children}
      <section className="sw-archives" id="story-archives" aria-labelledby="sw-archives-title">
        <div className="sw-archives-head">
          <h2 id="sw-archives-title">我的人生档案{runs.length > 0 ? "（" + runs.length + "）" : ""}</h2>
          {runs.length > 1 && (
            <button type="button" aria-expanded={showAll} aria-controls="sw-archive-list" onClick={() => setShowAll(!showAll)}>
              {showAll ? "收起" : "全部故事"} <Chevron direction={showAll ? "up" : "right"} />
            </button>
          )}
        </div>
        {error && !accountOpen && <p role="alert" className="sw-error">{error}</p>}
        {sortedRuns.length ? (
          <ul className={`sw-archive-list${showAll ? "" : " is-collapsed"}`} id="sw-archive-list">
            {sortedRuns.map((run) => (
              <ArchiveItem
                key={run.run_id}
                run={run}
                confirming={confirmDeleteId === run.run_id}
                deleting={deletingId === run.run_id}
                onAskDelete={() => setConfirmDeleteId(run.run_id)}
                onCancelDelete={() => setConfirmDeleteId(null)}
                onConfirmDelete={() => void handleDeleteRun(run.run_id)}
              />
            ))}
          </ul>
        ) : (
          <p className="sw-empty">{loading ? "正在打开人生档案…" : error ? "稍后再来查看你的档案。" : "还没有故事档案。开启旅程，留下你的第一段人生。"}</p>
        )}
      </section>
    </>
  );
}
