import { useEffect, useState } from "react";
import { useLocation, useNavigate } from "react-router-dom";
import { v2Api } from "../../shared/api";
import "./zhihu-quick-auth.css";

type FeedbackItem = {
  role: "alert" | "status";
  text: string;
};

const AUTO_DISMISS_MS = 4500;
const LEAVE_ANIMATION_MS = 280;

const errors = new Map<string, string>([
  ["ZHIHU_OAUTH_DENIED", "你已取消知乎授权登录。"],
  ["ZHIHU_OAUTH_STATE_INVALID", "这次登录已过期，请重新登录。"],
  ["ZHIHU_OAUTH_STATE_MISMATCH", "这次登录未能确认，请重新登录。"],
  ["ZHIHU_OAUTH_NOT_CONFIGURED", "知乎登录暂时不可用，你可以先以游客身份游玩。"],
  ["ZHIHU_MISSING_CODE", "未获取到知乎授权码，请重新登录。"],
  ["ZHIHU_TOKEN_NETWORK_ERROR", "连接知乎授权服务超时或网络异常，请稍后重试。"],
  ["ZHIHU_PROFILE_NETWORK_ERROR", "连接知乎授权服务超时或网络异常，请稍后重试。"],
  ["ZHIHU_TOKEN_EXCHANGE_FAILED", "知乎授权信息获取失败，请稍后重试。"],
  ["ZHIHU_TOKEN_MISSING", "知乎授权信息获取失败，请稍后重试。"],
  ["ZHIHU_PROFILE_FAILED", "知乎授权信息获取失败，请稍后重试。"],
  ["ZHIHU_USER_ID_MISSING", "知乎授权信息获取失败，请稍后重试。"],
  ["ZHIHU_INVALID_RESPONSE", "知乎授权信息获取失败，请稍后重试。"],
  ["ZHIHU_API_ERROR", "知乎授权信息获取失败，请稍后重试。"],
]);

function readFeedback(search: string): FeedbackItem | null {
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
  const [returned] = useState<FeedbackItem | null>(() => readFeedback(search));
  const [feedback, setFeedback] = useState<FeedbackItem | null>(returned?.role === "alert" ? returned : null);
  const [leavingFeedback, setLeavingFeedback] = useState<FeedbackItem | null>(null);
  const leaving = Boolean(feedback && leavingFeedback === feedback);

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

  useEffect(() => {
    if (!feedback || feedback.role !== "status") return;
    const fadeTimer = window.setTimeout(() => setLeavingFeedback(feedback), AUTO_DISMISS_MS);
    const clearTimer = window.setTimeout(() => setFeedback(null), AUTO_DISMISS_MS + LEAVE_ANIMATION_MS);
    return () => {
      window.clearTimeout(fadeTimer);
      window.clearTimeout(clearTimer);
    };
  }, [feedback]);

  if (!feedback) return null;
  const isError = feedback.role === "alert";
  const classes = [
    "zh-login-feedback",
    onCover ? "on-cover" : "",
    isError ? "is-error" : "is-success",
    leaving ? "is-leaving" : "",
  ]
    .filter(Boolean)
    .join(" ");

  return (
    <div className={classes} data-feedback-tone={isError ? "error" : "success"}>
      <span className="zh-login-feedback-icon" aria-hidden="true">
        {isError ? "!" : "✓"}
      </span>
      <span className="zh-login-feedback-text" role={feedback.role}>{feedback.text}</span>
      <button
        type="button"
        className="zh-login-feedback-close"
        aria-label="关闭登录提示"
        onClick={() => setFeedback(null)}
      >
        ×
      </button>
    </div>
  );
}
