import { useEffect, useState } from "react";
import { Link } from "react-router-dom";
import { v2Api } from "../../shared/api";
import "./zhihu-quick-auth.css";

type AuthStatus = Awaited<ReturnType<typeof v2Api.authMe>>;

export function ZhihuQuickAuthChip({ nextPath = "/v2/community" }: { nextPath?: string }) {
  const [auth, setAuth] = useState<AuthStatus | null>(null);
  const [avatarFailed, setAvatarFailed] = useState(false);

  useEffect(() => {
    let active = true;
    void v2Api
      .authMe()
      .then((res) => {
        if (!active || !res) return;
        setAuth(res);
        setAvatarFailed(false);
      })
      .catch(() => {
        // 未连上或测试未桩时静默保持空白，避免干扰主页面
      });
    return () => {
      active = false;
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
    <a className="zh-quick-chip is-login" href={v2Api.zhihuLoginUrl(nextPath)}>
      知乎登录
    </a>
  );
}
