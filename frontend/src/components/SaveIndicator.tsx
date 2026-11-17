export function SaveIndicator({ mode }: { mode: "demo" | "api" }) {
  return <span className="save-indicator"><span className="save-check">✓</span>{mode === "api" ? "服务端存档 · 本地缓存" : "本地自动存档"}</span>;
}
