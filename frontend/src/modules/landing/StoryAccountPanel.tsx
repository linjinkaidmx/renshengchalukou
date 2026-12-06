/** Home account and archive layout; guests may start without signing in. */
import { useCallback, useEffect, useState, type ReactNode } from "react";
import { createPath, Link, useLocation } from "react-router-dom";
import { v2Api } from "../../shared/api";
import { forgetSavedRun } from "../story/store";
import type { MiniGameRecord, StoryRun } from "../../shared/types";
import { ArchiveTime, StoryArchiveCard } from "./StoryArchiveCard";
import { ZhihuLoginFeedback } from "./ZhihuLoginFeedback";
import { onAccountPageResume } from "./accountPageResume";
import { SharePosterModal } from "../community/SharePosterModal";
import { FALLBACK_GENRES } from "../../shared/genres";

type AuthStatus = Awaited<ReturnType<typeof v2Api.authMe>>;

function runLink(run: StoryRun): string {
  const rid = encodeURIComponent(run.run_id);
  if (run.status === "completed") return "/v2/ending/" + rid;
  return "/v2/story/" + rid;
}

const isOngoing = (run: StoryRun) => run.status !== "completed" && run.status !== "archived";

/** Small illustrative cover; the archive card retains the canonical metadata and progress logic. */
function StoryCover({ run }: { run: StoryRun }) {
  const root = run.tree?.nodes[run.tree.root_id];
  const current = run.tree?.nodes[run.tree.current_node_id];
  const genre = root?.genre || current?.genre || run.intent?.genre;
  const id = FALLBACK_GENRES.find((item) => item.genre_id === genre || item.label === run.story_type)?.genre_id;
  const fallback = id ? `/life-crossroads/covers/${id}.webp` : "/life-crossroads/assets/bg-desktop.jpg";
  const scene = root?.visual?.background?.url || current?.visual?.background?.url;
  return (
    <span className="sw-cover" aria-hidden="true">
      <img src={scene && scene !== `/bg-fallback/${id}.webp` ? scene : fallback} alt="" decoding="async"
        onError={({ currentTarget }) => { if (currentTarget.getAttribute("src") !== fallback) currentTarget.src = fallback; }} />
    </span>
  );
}

function clearRunLocalState(runId: string): void {
  try {
    forgetSavedRun(runId);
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
  onShare,
  onAskDelete,
  onCancelDelete,
  onConfirmDelete,
}: {
  run: StoryRun;
  confirming: boolean;
  deleting: boolean;
  onShare: () => void;
  onAskDelete: () => void;
  onCancelDelete: () => void;
  onConfirmDelete: () => void;
}) {
  const label = run.title || run.run_id;
  return (
    <li className="sw-archive-item">
      <div className="sw-archive-layout">
        <StoryCover run={run} />
        <StoryArchiveCard run={run} href={runLink(run)} />
        <div className="sw-archive-tools">
          {run.status === "completed" && !confirming && (
            <button
              type="button"
              className="sw-share-btn"
              onClick={onShare}
            >
              分享海报
            </button>
          )}
          {run.tree?.root_id && !confirming && (
            <Link className="sw-history-link" to={runLink(run) + "?review=" + encodeURIComponent(run.tree.root_id)}>查看历史剧情</Link>
          )}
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
  const location = useLocation();
  const [auth, setAuth] = useState<AuthStatus | null>(null);
  const [avatarFailed, setAvatarFailed] = useState(false);
  const [runs, setRuns] = useState<StoryRun[]>([]);
  const [nickname, setNickname] = useState(() => {
    try { return localStorage.getItem("lks-v2-mock-nickname") || "看山旅人"; } catch { return "看山旅人"; }
  });
  const [loginCode, setLoginCode] = useState("");
  const [visibleCode, setVisibleCode] = useState("");
  const [notice, setNotice] = useState("");
  const [records, setRecords] = useState<MiniGameRecord[] | null>(null);
  const [recordError, setRecordError] = useState(false);
  const [busy, setBusy] = useState(false);
  const [loggingOut, setLoggingOut] = useState(false);
  const [redirectingZhihu, setRedirectingZhihu] = useState(false);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");
  const [filter, setFilter] = useState<"全部故事" | "进行中" | "已完成">("全部故事");
  const [revision, setRevision] = useState(0);
  const [confirmDeleteId, setConfirmDeleteId] = useState<string | null>(null);
  const [deletingId, setDeletingId] = useState<string | null>(null);
  const [sharingRun, setSharingRun] = useState<StoryRun | null>(null);

  const refresh = useCallback(() => {
    setAuth(null);
    setRuns([]);
    setRecords(null);
    setRecordError(false);
    setError("");
    setRedirectingZhihu(false);
    setLoading(true);
    setConfirmDeleteId(null);
    setFilter("全部故事");
    setRevision((value) => value + 1);
  }, []);

  useEffect(() => {
    const onPageShow = () => setRedirectingZhihu(false);
    window.addEventListener("pageshow", onPageShow);
    return () => window.removeEventListener("pageshow", onPageShow);
  }, []);

  useEffect(() => {
    if (!auth) return;
    let active = true;
    const unsubscribe = onAccountPageResume(async () => {
      try {
        const who = await v2Api.authMe();
        if (!active || who.user?.id === auth.user?.id) return;
      } catch {
        if (!active || !auth.authenticated) return;
      }
      setVisibleCode("");
      setLoginCode("");
      setNotice("");
      setSharingRun(null);
      refresh();
    });
    return () => { active = false; unsubscribe(); };
  }, [auth, refresh]);

  useEffect(() => {
    let active = true;
    void v2Api.authMe()
      .then(async (who) => {
        if (!active) return;
        setAuth(who);
        setAvatarFailed(false);
        void v2Api.minigameRecords().then(({ records: recent }) => {
          if (active) setRecords(recent);
        }).catch(() => { if (active) setRecordError(true); });
        const { runs: ownedRuns } = await v2Api.listRuns();
        if (active) setRuns(ownedRuns);
      })
      .catch(() => { if (active) setError("账号或档案暂时无法读取"); })
      .finally(() => { if (active) setLoading(false); });
    return () => { active = false; };
  }, [revision]);

  const mockLogin = async () => {
    setBusy(true); setError("");
    try {
      const { user, claimed_runs_count } = await v2Api.mockLogin(nickname.trim(), loginCode.trim() || undefined);
      setNickname(user.nickname);
      try { localStorage.setItem("lks-v2-mock-nickname", user.nickname); } catch { /* optional name hint */ }
      setLoginCode("");
      setNotice(claimed_runs_count ? `已将 ${claimed_runs_count} 份游客档案收入你的账号。` : "");
      refresh();
    } catch (e) {
      setError(e instanceof Error ? e.message : "登录失败");
    } finally {
      setBusy(false);
    }
  };

  const logout = async () => {
    if (busy || loggingOut) return;
    setBusy(true);
    setLoggingOut(true);
    setError("");
    try {
      await v2Api.logout();
      setVisibleCode("");
      setLoginCode("");
      setNotice("已退出账号，当前为游客模式。");
      refresh();
    } catch (e) {
      setError(e instanceof Error ? e.message : "退出失败");
    } finally {
      setLoggingOut(false);
      setBusy(false);
    }
  };

  const showMockCode = async () => {
    if (!auth?.user) return;
    setBusy(true);
    try {
      const data = await v2Api.mockLoginCode();
      if (data.user?.id === auth.user.id && data.mock_login_code) setVisibleCode(data.mock_login_code);
      else refresh();
    } catch { setError("暂时无法读取模拟登录码"); }
    finally { setBusy(false); }
  };

  const sortedRuns = [...runs].sort((a, b) =>
    Date.parse(b.last_played_at || b.updated_at) - Date.parse(a.last_played_at || a.updated_at)
  );
  const latest = sortedRuns.find(isOngoing);
  const visibleRuns = sortedRuns.filter((run) =>
    filter === "全部故事" || (filter === "进行中" ? isOngoing(run) : run.status === "completed")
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
        <Link className="sw-brand" to="/v2" title="返回首页">
          <svg aria-hidden="true" width="27" height="27" viewBox="0 0 32 32" fill="none">
            <rect x="5.8" y="5.8" width="20.4" height="20.4" rx="5" transform="rotate(45 16 16)" stroke="currentColor" strokeWidth="1.7"/>
            <circle cx="16" cy="16" r="3" fill="currentColor"/>
          </svg>
          <span>人生岔路口 <span className="sw-brand-en">· 个人中心</span></span>
        </Link>
        <nav className="sw-topbar-links" aria-label="个人中心导航">
          <Link className="sw-home-link" to="/v2/community">社区广场</Link>
          <Link className="sw-home-link" to="/v2">← 返回首页</Link>
        </nav>
      </header>
      <aside className="sw-account-column">
        <section className="sw-profile" id="account" aria-labelledby="sw-profile-name">
          <div className="sw-profile-heading">
            <span className="sw-profile-avatar" role="img" aria-label={auth?.user ? "昵称头像" : "游客头像"}>
              {auth?.user?.avatar_url && !avatarFailed ? (
                <img src={auth.user.avatar_url} alt="" onError={() => setAvatarFailed(true)} />
              ) : (
                auth?.user ? Array.from(auth.user.nickname)[0] : "客"
              )}
            </span>
            <div>
              <h1 id="sw-profile-name">{auth?.user?.nickname || (auth ? "游客" : loading ? "正在读取账号…" : "账号暂不可用")}</h1>
              {auth && (
                <p>
                  {auth.authenticated
                    ? auth.user?.auth_source === "mock"
                      ? "模拟账号 · 已登录"
                      : auth.user?.auth_source === "zhihu"
                        ? auth.user.headline
                          ? `知乎账号 · ${auth.user.headline}`
                          : "知乎账号 · 已登录"
                        : "已登录"
                    : "游客模式 · 故事自动保存"}
                </p>
              )}
            </div>
          </div>
          {auth?.authenticated ? (
            <div className="sw-profile-actions">
              <button type="button" disabled={busy || loggingOut} aria-busy={loggingOut || undefined} onClick={() => void logout()}>
                {loggingOut ? "退出中…" : "退出账号"}
              </button>
              {auth.mock_login_available && auth.user?.auth_source === "mock" && (
                visibleCode ? <label className="sw-code-label">模拟登录码<input readOnly value={visibleCode} onFocus={(e) => e.target.select()} /></label>
                  : <button className="sw-text-button" type="button" disabled={busy} onClick={() => void showMockCode()}>显示模拟登录码</button>
              )}
              {visibleCode && <p className="sw-profile-note">在其他浏览器输入此码，可打开这个模拟账号的档案。</p>}
            </div>
          ) : (
            <>
              {auth?.zhihu_oauth_available && (
                <div className="sw-profile-actions">
                  <a
                    className={redirectingZhihu ? "sw-zhihu-login-btn is-redirecting" : "sw-zhihu-login-btn"}
                    href={v2Api.zhihuLoginUrl(createPath(location))}
                    aria-disabled={redirectingZhihu || undefined}
                    aria-busy={redirectingZhihu || undefined}
                    onClick={(e) => {
                      if (e.metaKey || e.ctrlKey || e.shiftKey || e.altKey || e.button !== 0) return;
                      if (redirectingZhihu) {
                        e.preventDefault();
                        return;
                      }
                      setRedirectingZhihu(true);
                      setError("");
                      setNotice("正在前往知乎授权…");
                    }}
                  >
                    {redirectingZhihu ? "正在跳转知乎…" : "知乎账号登录"}
                  </a>
                  <p className="sw-profile-note">授权登录后，当前浏览器的游客故事档案与游戏记录会自动收入你的知乎账号。</p>
                </div>
              )}
              {auth?.mock_login_available && (
                <form className="sw-login-form" onSubmit={(e) => { e.preventDefault(); void mockLogin(); }}>
                  <label>昵称<input value={nickname} maxLength={32} autoComplete="nickname" onChange={(e) => setNickname(e.target.value)} /></label>
                  <details><summary>使用已有模拟登录码</summary>
                    <input aria-label="已有模拟登录码" type="password" autoComplete="off" maxLength={32} value={loginCode} onChange={(e) => setLoginCode(e.target.value)} />
                  </details>
                  <button type="submit" disabled={busy || !nickname.trim()}>开发模拟登录</button>
                  <p className="sw-profile-note">登录后，你的游客档案和小游戏记录会自动收入账号。</p>
                </form>
              )}
              {auth && !auth.zhihu_oauth_available && (
                <p className="sw-profile-note">知乎登录暂时不可用。你可以先以游客身份游玩，之后用这个浏览器登录即可接续进度。</p>
              )}
            </>
          )}
          <ZhihuLoginFeedback key={revision} />
          {notice && <p role="status" className="sw-profile-note sw-profile-status">{notice}</p>}
        </section>
        {children}
      </aside>
      <section className="sw-archives" id="story-archives" aria-labelledby="sw-archives-title">
        <div className="sw-archives-head">
          <h2 id="sw-archives-title">我的人生档案{runs.length > 0 ? "（" + runs.length + "）" : ""}</h2>
          {latest && <Link className="sw-resume" to={runLink(latest)} onClick={() => void v2Api.markPlayed(latest.run_id).catch(() => {})}>继续上次游戏 →</Link>}
        </div>
        {error && <div role="alert" className="sw-error">{error} <button type="button" className="sw-text-button" onClick={refresh}>重新加载</button></div>}
        <div className="sw-archive-filters" role="group" aria-label="故事状态">
          {(["全部故事", "进行中", "已完成"] as const).map((name) => (
            <button key={name} type="button" aria-pressed={filter === name} onClick={() => setFilter(name)}>{name}</button>
          ))}
        </div>
        {visibleRuns.length ? (
          <ul className="sw-archive-list" id="sw-archive-list">
            {visibleRuns.map((run) => (
              <ArchiveItem
                key={run.run_id} run={run}
                confirming={confirmDeleteId === run.run_id}
                deleting={deletingId === run.run_id}
                onShare={() => setSharingRun(run)}
                onAskDelete={() => setConfirmDeleteId(run.run_id)}
                onCancelDelete={() => setConfirmDeleteId(null)}
                onConfirmDelete={() => void handleDeleteRun(run.run_id)}
              />
            ))}
          </ul>
        ) : (
          <p className="sw-empty">{loading ? "正在打开人生档案…" : error ? "档案暂时无法显示。" : filter === "全部故事" ? "还没有故事档案。开启旅程，留下你的第一段人生。" : `还没有${filter}的故事。`}</p>
        )}
        <SharePosterModal
          open={Boolean(sharingRun)}
          runId={sharingRun?.run_id || ""}
          initialRun={sharingRun}
          authorName={auth?.user?.nickname || nickname || "看山旅人"}
          onClose={() => setSharingRun(null)}
        />
        <section className="sw-game-history" aria-labelledby="sw-game-title">
          <div className="sw-archives-head"><h2 id="sw-game-title">历史游戏记录</h2></div>
          {records?.length ? (
            <ul className="sw-game-list">
              {records.map((game) => (
                <li key={game.game_type}>
                  <Link to={`/v2/minigames/${encodeURIComponent(game.game_type)}`}>{game.title}</Link>
                  <span>试玩 {game.play_count} 次 · 通关 {game.pass_count} 次</span>
                  <span>最佳成绩 {game.best_score != null ? game.best_score + " 分" : game.pass_count ? "已通关" : "—"}</span>
                  <span>最近游玩 <ArchiveTime value={game.last_played_at} /></span>
                </li>
              ))}
            </ul>
          ) : <p className="sw-empty">{recordError ? "游戏记录暂时无法读取。" : records ? "到小游戏实验室试玩一次，这里就会留下记录。" : auth || loading ? "正在读取试玩记录…" : "游戏记录暂时无法显示。"} {recordError && <button type="button" className="sw-text-button" onClick={refresh}>重试</button>}</p>}
        </section>
      </section>
    </>
  );
}
