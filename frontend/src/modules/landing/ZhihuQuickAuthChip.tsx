import { useEffect, useState } from "react";
import { createPath, Link, useLocation } from "react-router-dom";
import { v2Api } from "../../shared/api";
import { onAccountPageResume } from "./accountPageResume";
import "./zhihu-quick-auth.css";

type AuthStatus = Awaited<ReturnType<typeof v2Api.authMe>>;

export function ZhihuQuickAuthChip() {
  const location = useLocation();
  const [auth, setAuth] = useState<AuthStatus | null>(null);
  const [loading, setLoading] = useState(true);
  const [avatarFailed, setAvatarFailed] = useState(false);
  const [redirecting, setRedirecting] = useState(false);

  useEffect(() => {
    let active = true;
    async function refresh() {
      try {
        const res = await v2Api.authMe();
        if (active) {
          setAuth(res);
          setAvatarFailed(false);
          setRedirecting(false);
        }
      } catch {
        if (active) setAuth(null);
      } finally {
        if (active) setLoading(false);
      }
    }
    void refresh();
    const onPageShow = () => {
      if (active) setRedirecting(false);
    };
    window.addEventListener("pageshow", onPageShow);
    const unsubscribe = onAccountPageResume(refresh);
    return () => {
      active = false;
      window.removeEventListener("pageshow", onPageShow);
      unsubscribe();
    };
  }, []);

  if (loading) {
    return <span className="zh-quick-chip is-placeholder" aria-hidden="true" />;
  }

  if (!auth) return null;

  if (auth.authenticated && auth.user) {
    return (
      <Link
        className="zh-quick-chip is-signed-in"
        to="/v2/archives#account"
        title={`${auth.user.nickname} · 查看个人档案`}
      >
        <span className="zh-quick-avatar" aria-hidden="true">
          {auth.user.avatar_url && !avatarFailed ? (
            <img src={auth.user.avatar_url} alt="" onError={() => setAvatarFailed(true)} />
          ) : (
            Array.from(auth.user.nickname || "旅")[0]
          )}
        </span>
        <span className="zh-quick-name">{auth.user.nickname}</span>
      </Link>
    );
  }

  if (!auth.zhihu_oauth_available) return null;

  return (
    <a
      className={redirecting ? "zh-quick-chip is-login is-loading" : "zh-quick-chip is-login"}
      href={v2Api.zhihuLoginUrl(createPath(location))}
      aria-disabled={redirecting || undefined}
      aria-busy={redirecting || undefined}
      onClick={(e) => {
        if (e.metaKey || e.ctrlKey || e.shiftKey || e.altKey || e.button !== 0) return;
        if (redirecting) {
          e.preventDefault();
          return;
        }
        setRedirecting(true);
      }}
    >
      {redirecting ? "正在跳转…" : "知乎登录"}
    </a>
  );
}
