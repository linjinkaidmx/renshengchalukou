import { useEffect, useRef, useState } from "react";
import { v2Api } from "../api";

type AuthStatus = Awaited<ReturnType<typeof v2Api.authMe>>;

export function JourneyHeader({ auth, onAccountChange }: {
  auth: AuthStatus | null; onAccountChange: () => void;
}) {
  const [open, setOpen] = useState(false);
  const [busy, setBusy] = useState(false);
  const [nickname, setNickname] = useState("看山旅人");
  const [error, setError] = useState("");
  const [hash, setHash] = useState(window.location.hash);
  const menu = useRef<HTMLDivElement>(null);
  const trigger = useRef<HTMLButtonElement>(null);

  useEffect(() => {
    const changed = () => setHash(window.location.hash);
    window.addEventListener("hashchange", changed);
    return () => window.removeEventListener("hashchange", changed);
  }, []);

  useEffect(() => {
    if (!open) return;
    function dismiss(event: PointerEvent) {
      if (!menu.current?.contains(event.target as Node)) setOpen(false);
    }
    function escape(event: KeyboardEvent) {
      if (event.key === "Escape") { setOpen(false); trigger.current?.focus(); }
    }
    document.addEventListener("pointerdown", dismiss);
    document.addEventListener("keydown", escape);
    return () => {
      document.removeEventListener("pointerdown", dismiss);
      document.removeEventListener("keydown", escape);
    };
  }, [open]);

  async function changeAccount() {
    if (!auth || busy) return;
    setError("");
    setBusy(true);
    try {
      if (auth.authenticated) await v2Api.logout();
      else await v2Api.mockLogin(nickname.trim());
      onAccountChange();
      setOpen(false);
      trigger.current?.focus();
    } catch (e) {
      setError(e instanceof Error ? e.message : "账号操作失败，请重试。");
    } finally {
      setBusy(false);
    }
  }

  return (
    <header className="sw-topbar">
      <div className="sw-width sw-masthead">
        <a href="#journey-home" className="sw-brand">
          <svg aria-hidden="true" width="29" height="29" viewBox="0 0 32 32" fill="none">
            <rect x="5.8" y="5.8" width="20.4" height="20.4" rx="5" transform="rotate(45 16 16)" stroke="currentColor" strokeWidth="1.7" />
            <circle cx="16" cy="16" r="3" fill="currentColor" />
          </svg>
          人生岔路口
        </a>
        <nav className="sw-nav" aria-label="主导航">
          <a href="#journey-home" aria-current={!hash || hash === "#journey-home" ? "location" : undefined}>首页</a>
          <a href="#story-archives" aria-current={hash === "#story-archives" ? "location" : undefined}>我的人生档案</a>
          <a href="#journey-explore" aria-current={hash === "#journey-explore" ? "location" : undefined}>探索</a>
        </nav>
        <div className="sw-account" ref={menu}
          onBlur={(event) => { if (event.relatedTarget && !event.currentTarget.contains(event.relatedTarget)) setOpen(false); }}>
          <button type="button" className="sw-account-trigger" ref={trigger} aria-label="个人账号"
            aria-expanded={open} aria-controls="sw-account-menu" onClick={() => setOpen(!open)}>
            <svg aria-hidden="true" width="21" height="21" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.5">
              <circle cx="12" cy="7.5" r="3.75" /><path d="M4.5 20a7.5 7.5 0 0 1 15 0" strokeLinecap="round" />
            </svg>
            <span>个人账号</span>
          </button>
          {open && (
            <div className="sw-account-card" id="sw-account-menu">
              <p>{!auth ? "账号信息暂未加载。" : auth.authenticated ? `当前账号 · ${auth.user?.nickname}` : "你正在以游客身份旅行。"}</p>
              {auth?.mock_login_available && (
                <form onSubmit={(event) => { event.preventDefault(); void changeAccount(); }}>
                  {!auth.authenticated && <input aria-label="模拟账号昵称" value={nickname} maxLength={32}
                    onChange={(event) => setNickname(event.target.value)} />}
                  <button disabled={busy || (!auth.authenticated && !nickname.trim())}>
                    {auth.authenticated ? "退出账号" : "本地模拟登录"}
                  </button>
                </form>
              )}
              {auth?.mock_login_available && <small>本地演示账号使用这台设备的登录凭证。</small>}
              {error && <p role="alert" className="sw-error">{error}</p>}
            </div>
          )}
        </div>
      </div>
    </header>
  );
}
