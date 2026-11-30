/**
 * BgmHost —— 全局 BGM 宿主（挂在 App 根部，与登录弹层/AskUser 同级）。
 *
 * 全局播放器单例负责实际播放；这里提供常驻曲名、静音开关和音量控制。
 * 故事页的静音入口由 StoryControls 接管，音量滑条仍保留。
 */
import { useEffect, useState } from "react";
import { bgmPlayer } from "./bgmPlayer";

export function BgmHost() {
  const [muted, setMuted] = useState(() => bgmPlayer.isMuted());
  const [volume, setVolume] = useState(() => bgmPlayer.getVolume());
  const [trackTitle, setTrackTitle] = useState<string | null>(() => bgmPlayer.currentTrackInfo()?.title ?? null);

  useEffect(() => {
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
          className={`bgm-global-btn ${muted ? "is-muted" : ""}`}
          aria-label={muted ? "开启背景音乐" : "关闭背景音乐"}
          title={muted ? "开启背景音乐" : "关闭背景音乐"}
          onClick={() => bgmPlayer.toggleMute()}
          style={{ position: "static", top: "auto", right: "auto", zIndex: "auto" }}
        >
          <svg
            width="16"
            height="16"
            viewBox="0 0 16 16"
            fill="none"
            stroke="currentColor"
            strokeWidth="1.5"
            strokeLinecap="round"
            strokeLinejoin="round"
            aria-hidden="true"
          >
            <path d="M6.4 11.4V4.4L13 3.1V10.1" />
            <circle cx="4.6" cy="11.8" r="1.8" />
            <circle cx="11.2" cy="10.5" r="1.8" />
            {muted && <path d="M2.4 2.6L13.6 13.4" />}
          </svg>
        </button>
      </div>
    </div>
  );
}
