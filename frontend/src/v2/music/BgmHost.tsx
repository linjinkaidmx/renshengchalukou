/**
 * BgmHost —— 全局 BGM 宿主（挂在 App 根部，与登录弹层/AskUser 同级）。
 *
 * 职责只有两件事：
 * 1. 监听首次用户手势解锁音频（浏览器规定"没点过页面不许出声"）；
 * 2. 右上角常驻一个静音开关（偏好记 localStorage，下次打开记住）。
 * 播放本身全部在 bgmPlayer 单例里，页面切换不经过这里。
 */
import { useEffect, useState } from "react";
import { bgmPlayer } from "./bgmPlayer";

export function BgmHost() {
  const [muted, setMuted] = useState(() => bgmPlayer.isMuted());

  useEffect(() => {
    // 首次点击/按键即激活播放（一次性）
    const activate = () => bgmPlayer.activate();
    window.addEventListener("pointerdown", activate, { once: true });
    window.addEventListener("keydown", activate, { once: true });
    return () => {
      window.removeEventListener("pointerdown", activate);
      window.removeEventListener("keydown", activate);
    };
  }, []);

  useEffect(() => bgmPlayer.onMuteChange(() => setMuted(bgmPlayer.isMuted())), []);

  return (
    <button
      type="button"
      className="bgm-global-btn"
      aria-label={muted ? "开启背景音乐" : "关闭背景音乐"}
      title={muted ? "开启背景音乐" : "关闭背景音乐"}
      onClick={() => bgmPlayer.toggleMute()}
      style={{
        position: "fixed",
        top: 12,
        right: 14,
        zIndex: 1200,
        width: 34,
        height: 34,
        borderRadius: "50%",
        border: "1px solid rgba(120,110,95,0.35)",
        background: "rgba(246,241,231,0.85)",
        cursor: "pointer",
        fontSize: 15,
        lineHeight: "32px",
        textAlign: "center",
        padding: 0,
        opacity: muted ? 0.55 : 0.9,
      }}
    >
      {muted ? "🔇" : "🎵"}
    </button>
  );
}
