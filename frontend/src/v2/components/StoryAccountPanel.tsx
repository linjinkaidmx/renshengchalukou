/** Home account and archive layout; guests may start without signing in. */
import { useEffect, useState, type ReactNode } from "react";
import { v2Api } from "../api";
import type { StoryRun } from "../types";
import { StoryArchiveCard } from "./StoryArchiveCard";

type AuthStatus = Awaited<ReturnType<typeof v2Api.authMe>>;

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
  const rain = genre === "suspense" || genre === "horror";
  const warm = ["romance", "healing", "angst"].includes(genre);
  return (
    <span className="sw-cover" aria-hidden="true">
      <svg viewBox="0 0 90 106" preserveAspectRatio="xMidYMid slice">
        {rain ? (
          <>
            <rect width="90" height="106" fill="#172b45"/>
            <rect x="8" y="5" width="74" height="75" rx="2" fill="#385b7b"/>
            <path d="M10 67 19 57 25 60 25 45 35 45 35 68 48 68 48 51 60 51 60 61 67 52 80 63V79H10Z" fill="#263b55"/>
            {Array.from({ length: 18 }, (_, i) => <path key={i} d={"M"+(11+(i*17)%69)+" "+(8+(i*19)%58)+"v"+(6+i%8)} stroke="#b8d8ed" strokeWidth=".6" opacity=".37"/>)}
            <g fill="#d7aa77" opacity=".8"><circle cx="23" cy="65" r="1.4"/><circle cx="42" cy="62" r="1.7"/><circle cx="63" cy="70" r="1.2"/><circle cx="74" cy="60" r="1"/></g>
            <path d="M44 5V80M8 44H82" stroke="#192b40" strokeWidth="2.5"/>
            <path d="M0 80H90V106H0Z" fill="#172a40"/>
            <path d="M0 80H90" stroke="#66819a" strokeWidth="2"/>
            <ellipse cx="29" cy="99" rx="12" ry="2.2" fill="#0f1c2c"/>
            <path d="M21 89H35L33 99H23Z" fill="#253c50"/>
            <path d="M35 91q8 0 2 5h-3" fill="none" stroke="#253c50" strokeWidth="2.4"/>
          </>
        ) : (
          <>
            <rect width="90" height="106" fill={warm ? "#8b7582" : "#45688c"}/>
            <circle cx="66" cy="25" r="13" fill={warm ? "#e9c8a4" : "#c6d9ed"} opacity=".8"/>
            <path d="M0 58 21 33 38 53 51 43 70 60 90 36V106H0Z" fill={warm ? "#6c6477" : "#35516f"}/>
            <path d="M0 70Q20 45 46 68T90 65V106H0Z" fill={warm ? "#514d63" : "#29445e"}/>
            <path d="M45 106 40 86 52 69 49 85 64 106Z" fill={warm ? "#d6b6a2" : "#adc9df"} opacity=".7"/>
            <path d="M0 96Q20 87 35 95L45 106H0ZM90 89Q67 90 61 106H90Z" fill="#20344b"/>
          </>
        )}
      </svg>
    </span>
  );
}

function ArchiveItem({ run }: { run: StoryRun }) {
  const currentId = run.tree?.current_node_id;
  const current = currentId ? run.tree?.nodes?.[currentId] : undefined;
  const genreId = current?.genre || run.intent?.genre || "realistic";
  return (
    <li className="sw-archive-item">
      <div className="sw-archive-layout">
        <StoryCover genre={genreId} />
        <StoryArchiveCard run={run} href={runLink(run)} />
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
  const [accountOpen, setAccountOpen] = useState(false);
  const [showAll, setShowAll] = useState(() => window.location.hash === "#story-archives");

  const refresh = async () => {
    const [who, stories] = await Promise.all([v2Api.authMe(), v2Api.listRuns()]);
    setAuth(who);
    setRuns(stories.runs);
  };

  useEffect(() => {
    let active = true;
    void Promise.all([v2Api.authMe(), v2Api.listRuns()])
      .then(([who, stories]) => {
        if (active) { setAuth(who); setRuns(stories.runs); }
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
            {sortedRuns.map((run) => <ArchiveItem key={run.run_id} run={run} />)}
          </ul>
        ) : (
          <p className="sw-empty">{loading ? "正在打开人生档案…" : error ? "稍后再来查看你的档案。" : "还没有故事档案。开启旅程，留下你的第一段人生。"}</p>
        )}
      </section>
    </>
  );
}
