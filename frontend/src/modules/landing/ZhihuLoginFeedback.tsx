import { useEffect, useState } from "react";
import { useLocation, useNavigate } from "react-router-dom";
import { v2Api } from "../../shared/api";
import "./zhihu-quick-auth.css";

const errors = new Map([
  ["ZHIHU_OAUTH_DENIED", "你已取消知乎授权登录。"],
  ["ZHIHU_OAUTH_STATE_INVALID", "这次登录已过期，请重新登录。"],
  ["ZHIHU_OAUTH_STATE_MISMATCH", "这次登录未能确认，请重新登录。"],
  ["ZHIHU_OAUTH_NOT_CONFIGURED", "知乎登录暂时不可用，你可以先以游客身份游玩。"],
]);

function readFeedback(search: string) {
  const params = new URLSearchParams(search);
  const error = params.get("auth_error");
  if (error) return { role: "alert", text: errors.get(error) || "知乎登录未完成，请稍后重试。" };
  if (params.get("auth_login") !== "zhihu") return null;
  const count = Number(params.get("claimed"));
  return {
    role: "status",
    text: Number.isSafeInteger(count) && count > 0
      ? `知乎账号登录成功，已将 ${count} 份游客档案收入你的账号。`
      : "知乎账号登录成功。",
  };
}

export function ZhihuLoginFeedback({ onCover = false }: { onCover?: boolean }) {
  const { pathname, search, hash, state } = useLocation();
  const navigate = useNavigate();
  const [returned] = useState(() => readFeedback(search));
  const [feedback, setFeedback] = useState(returned?.role === "alert" ? returned : null);

  useEffect(() => {
    if (returned?.role !== "status") return;
    let active = true;
    void v2Api.authMe().then((who) => {
      if (active) setFeedback(who.authenticated && who.user?.auth_source === "zhihu"
        ? returned
        : { role: "alert", text: "登录状态未保存，请重新登录。" });
    }).catch(() => {
      if (active) setFeedback({ role: "alert", text: "暂时无法确认登录状态，请刷新后查看个人账号。" });
    });
    return () => { active = false; };
  }, [returned]);

  useEffect(() => {
    const params = new URLSearchParams(search);
    if (!params.has("auth_login") && !params.has("auth_error")) return;
    for (const key of ["auth_login", "auth_error", "claimed"]) params.delete(key);
    navigate({ pathname, search: params.toString(), hash }, { replace: true, state, preventScrollReset: true });
  }, [pathname, search, hash, state, navigate]);

  if (!feedback) return null;
  return (
    <div className={onCover ? "zh-login-feedback on-cover" : "zh-login-feedback"}>
      <span role={feedback.role}>{feedback.text}</span>
      <button type="button" aria-label="关闭登录提示" onClick={() => setFeedback(null)}>×</button>
    </div>
  );
}
