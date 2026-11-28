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
import "./BgmHost.css";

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
      className={`bgm-global-btn${muted ? " is-muted" : ""}`}
      aria-label={muted ? "开启背景音乐" : "关闭背景音乐"}
      title={muted ? "开启背景音乐" : "关闭背景音乐"}
      onClick={() => bgmPlayer.toggleMute()}
    >
      <span aria-hidden="true">{muted ? "🔇" : "🎵"}</span>
      <svg aria-hidden="true" width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.5" strokeLinecap="round" strokeLinejoin="round">
        <path d="M9 18V6l11-2v12M9 9l11-2" />
        <ellipse cx="6" cy="18.5" rx="3" ry="2.5" /><ellipse cx="17" cy="16.5" rx="3" ry="2.5" />
        {muted && <path d="m3 3 18 18" />}
      </svg>
    </button>
  );
}
