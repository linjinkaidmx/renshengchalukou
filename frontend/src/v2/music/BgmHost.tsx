/**
 * BgmHost —— 全局 BGM 宿主（挂在 App 根部，与登录弹层/AskUser 同级）。
 *
 * 职责：
 * 1. 监听首次用户手势解锁音频（浏览器规定"没点过页面不许出声"）；
 * 2. 右上角常驻控制块：正在播放的曲名 + 静音开关 + 音量滑条
 *    （静音/音量偏好都记 localStorage，下次打开记住）。
 * 播放本身全部在 bgmPlayer 单例里，页面切换不经过这里。
 */
import { useEffect, useState } from "react";
import { bgmPlayer } from "./bgmPlayer";

export function BgmHost() {
  const [muted, setMuted] = useState(() => bgmPlayer.isMuted());
  const [volume, setVolume] = useState(() => bgmPlayer.getVolume());
  const [trackTitle, setTrackTitle] = useState<string | null>(() => bgmPlayer.currentTrackInfo()?.title ?? null);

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
  useEffect(() => bgmPlayer.onVolumeChange(() => setVolume(bgmPlayer.getVolume())), []);
  useEffect(
    () =>
      bgmPlayer.onTrackChange(() => {
        const info = bgmPlayer.currentTrackInfo();
        setTrackTitle(info ? info.title : null);
      }),
    [],
  );

  return (
    <div
      style={{
        position: "fixed",
        top: 12,
        right: 14,
        zIndex: 1200,
        display: "flex",
        flexDirection: "column",
        alignItems: "flex-end",
        gap: 6,
        pointerEvents: "none",
      }}
    >
      {trackTitle && (
        <div
          title={`正在播放：${trackTitle}`}
          style={{
            pointerEvents: "none",
            fontSize: 12,
            color: "rgba(90,80,66,0.92)",
            background: "rgba(246,241,231,0.88)",
            border: "1px solid rgba(120,110,95,0.28)",
            borderRadius: 12,
            padding: "3px 10px",
            maxWidth: 240,
            overflow: "hidden",
            textOverflow: "ellipsis",
            whiteSpace: "nowrap",
            lineHeight: "18px",
          }}
        >
          ♪ {trackTitle}
        </div>
      )}
      <div style={{ display: "flex", alignItems: "center", gap: 8, pointerEvents: "auto" }}>
        <input
          type="range"
          min={0}
          max={100}
          step={1}
          value={volume}
          onChange={(e) => bgmPlayer.setVolume(Number(e.target.value))}
          aria-label="背景音乐音量"
          title={`背景音乐音量 ${volume}%`}
          style={{
            width: 92,
            height: 4,
            accentColor: "#8a7a5e",
            cursor: "pointer",
            opacity: muted ? 0.45 : 0.85,
          }}
        />
        <button
          type="button"
          className="bgm-global-btn"
          aria-label={muted ? "开启背景音乐" : "关闭背景音乐"}
          title={muted ? "开启背景音乐" : "关闭背景音乐"}
          onClick={() => bgmPlayer.toggleMute()}
          style={{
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
      </div>
    </div>
  );
}
