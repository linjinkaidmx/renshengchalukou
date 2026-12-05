import { useEffect, useState } from "react";
import { createPath, Link, useLocation } from "react-router-dom";
import { v2Api } from "../../shared/api";
import { onAccountPageResume } from "./accountPageResume";
import "./zhihu-quick-auth.css";

type AuthStatus = Awaited<ReturnType<typeof v2Api.authMe>>;

export function ZhihuQuickAuthChip() {
  const location = useLocation();
  const [auth, setAuth] = useState<AuthStatus | null>(null);
  const [avatarFailed, setAvatarFailed] = useState(false);

  useEffect(() => {
    let active = true;
    async function refresh() {
      try {
        const res = await v2Api.authMe();
        if (active) { setAuth(res); setAvatarFailed(false); }
      } catch {
        if (active) setAuth(null);
      }
    }
    void refresh();
    const unsubscribe = onAccountPageResume(refresh);
    return () => {
      active = false;
      unsubscribe();
    };
  }, []);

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
    <a className="zh-quick-chip is-login" href={v2Api.zhihuLoginUrl(createPath(location))}>
      知乎登录
    </a>
  );
}
