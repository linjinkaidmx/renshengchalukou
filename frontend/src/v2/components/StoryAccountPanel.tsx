/** Optional V2 account/archive panel; keeps the existing guest start unchanged. */
import { useEffect, useState } from "react";
import { v2Api } from "../api";
import type { StoryRun } from "../types";

type AuthStatus = Awaited<ReturnType<typeof v2Api.authMe>>;

function runLink(run: StoryRun): string {
  const rid = encodeURIComponent(run.run_id);
  if (run.status === "completed") return "/v2/ending/" + rid;
  if (run.status === "selecting_opening" || run.status === "intent") return "/v2/opening/" + rid;
  return "/v2/story/" + rid;
}

export function StoryAccountPanel() {
  const [auth, setAuth] = useState<AuthStatus | null>(null);
  const [runs, setRuns] = useState<StoryRun[]>([]);
  const [nickname, setNickname] = useState("看山旅人");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");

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
      .catch(() => { if (active) setError("存档暂时无法加载"); });
    return () => { active = false; };
  }, []);

  const mockLogin = async () => {
    setBusy(true); setError("");
    try {
      await v2Api.mockLogin(nickname);
      await refresh();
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
    } catch (e) {
      setError(e instanceof Error ? e.message : "退出失败");
    } finally {
      setBusy(false);
    }
  };

  return (
    <details style={{ marginTop: 24, textAlign: "left", width: "min(420px, 100%)", fontSize: 13 }}>
      <summary style={{ cursor: "pointer", color: "#667085" }}>
        我的故事存档{runs.length > 0 ? "（" + runs.length + "）" : ""}
      </summary>
      <div style={{ marginTop: 12, padding: 14, border: "1px solid #e9eaf0", borderRadius: 12 }}>
        <p style={{ margin: "0 0 10px" }}>
          {auth?.authenticated ? "当前账号：" + auth.user?.nickname : "当前为游客，仍可直接开始故事。"}
        </p>
        {auth?.mock_login_available && (
          auth.authenticated ? (
            <button type="button" disabled={busy} onClick={() => void logout()}>退出账号</button>
          ) : (
            <div style={{ display: "flex", gap: 8 }}>
              <input aria-label="模拟账号昵称" value={nickname} maxLength={32}
                onChange={(e) => setNickname(e.target.value)} style={{ minWidth: 0, flex: 1 }} />
              <button type="button" disabled={busy || !nickname.trim()} onClick={() => void mockLogin()}>
                本地模拟登录
              </button>
            </div>
          )
        )}
        {auth?.mock_login_available && (
          <p style={{ fontSize: 12, color: "#8a8f9d", margin: "8px 0" }}>
            开发演示账号只认本机登录凭证；正式跨设备登录等待知乎 OAuth 接入。
          </p>
        )}
        {error && <p role="alert" style={{ color: "#b42318" }}>{error}</p>}
        {runs.length > 0 ? (
          <ul style={{ paddingLeft: 18, marginBottom: 0 }}>
            {runs.map((run) => (
              <li key={run.run_id}>
                <a href={runLink(run)}>{run.title || "未命名故事"}</a>
                <small style={{ marginLeft: 6 }}>（{run.status === "completed" ? "已完结" : "进行中"}）</small>
              </li>
            ))}
          </ul>
        ) : <p style={{ color: "#8a8f9d", marginBottom: 0 }}>还没有存档。</p>}
      </div>
    </details>
  );
}
