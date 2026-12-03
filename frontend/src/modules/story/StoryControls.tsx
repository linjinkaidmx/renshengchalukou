// 右上角统一角标条：墨玉鎏金双段式控件坞（左信息铭牌 + 右操作玉条）。
// 音乐开关复用 bgmPlayer 的静音偏好（与 App 根部 BgmHost 同一个单例），
// 齿轮按钮打开 StorySettings 抽屉（导航、字号偏好与分支历程都收进那里）。

import { useEffect, useState } from "react";
import { bgmPlayer } from "../music/bgmPlayer";
import "./story-controls.css";

export const GAL_SPEEDS = [30, 12, 60] as const;
export const GAL_SPEED_LABELS = ["中速", "快速", "慢速"] as const;

/** 订阅 BgmHost 同一个静音偏好：不改播放器逻辑，只把开关多挂一个入口。 */
export function useBgmMuted(): [boolean, () => void] {
  const [muted, setMuted] = useState(() => bgmPlayer.isMuted());
  useEffect(() => bgmPlayer.onMuteChange(() => setMuted(bgmPlayer.isMuted())), []);
  return [muted, () => bgmPlayer.toggleMute()];
}

interface StoryControlsProps {
  genreLabel?: string;
  progressText?: string;
  hidePlaque?: boolean;
  /** Gal 模式才有自动/速度/朗读/收字；普通阅读模式只有朗读/音乐。 */
  galMode: boolean;
  auto?: boolean;
  speedIdx?: number;
  voiceOn?: boolean;
  collapsed?: boolean;
  hasVoice?: boolean;
  onAutoChange?: (value: boolean) => void;
  onSpeedChange?: (value: number) => void;
  onVoiceChange?: (value: boolean) => void;
  onCollapsedChange?: (value: boolean) => void;
  settingsOpen: boolean;
  onToggleSettings: () => void;
}

function IconAuto({ playing }: { playing: boolean }) {
  return playing ? (
    <svg className="v2-ctrl-icon" viewBox="0 0 16 16" fill="none" aria-hidden="true">
      <rect x="4" y="3.2" width="2.6" height="9.6" rx="1" fill="currentColor" />
      <rect x="9.4" y="3.2" width="2.6" height="9.6" rx="1" fill="currentColor" />
    </svg>
  ) : (
    <svg className="v2-ctrl-icon" viewBox="0 0 16 16" fill="none" aria-hidden="true">
      <path d="M5 3.4L12.4 8L5 12.6V3.4Z" fill="currentColor" />
    </svg>
  );
}

/** 速度三档柱形指示：慢速 1 格 / 中速 2 格 / 快速 3 格 */
function IconSpeed({ speedIdx }: { speedIdx: number }) {
  const level = speedIdx === 1 ? 3 : speedIdx === 2 ? 1 : 2;
  return (
    <svg className="v2-ctrl-icon" viewBox="0 0 16 16" fill="none" aria-hidden="true">
      <rect x="2.5" y="9.5" width="2.4" height="3.8" rx="0.9" fill="currentColor" opacity={level >= 1 ? 1 : 0.28} />
      <rect x="6.8" y="6.3" width="2.4" height="7" rx="0.9" fill="currentColor" opacity={level >= 2 ? 1 : 0.28} />
      <rect x="11.1" y="3" width="2.4" height="10.3" rx="0.9" fill="currentColor" opacity={level >= 3 ? 1 : 0.28} />
    </svg>
  );
}

function IconVoice({ on }: { on: boolean }) {
  return (
    <svg className="v2-ctrl-icon" viewBox="0 0 16 16" fill="none" stroke="currentColor" strokeWidth="1.5" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
      <path d="M2.6 6.2H5L8.4 3.4V12.6L5 9.8H2.6A0.9 0.9 0 0 1 1.7 8.9V7.1A0.9 0.9 0 0 1 2.6 6.2Z" />
      {on ? (
        <>
          <path className="v2-ctrl-wave v2-ctrl-wave--1" d="M10.9 5.9A3.1 3.1 0 0 1 10.9 10.1" />
          <path className="v2-ctrl-wave v2-ctrl-wave--2" d="M12.9 4.2A5.5 5.5 0 0 1 12.9 11.8" />
        </>
      ) : (
        <path d="M10.8 6.1L14.2 9.9M14.2 6.1L10.8 9.9" />
      )}
    </svg>
  );
}

function IconMusic({ on }: { on: boolean }) {
  return (
    <svg className="v2-ctrl-icon" viewBox="0 0 16 16" fill="none" stroke="currentColor" strokeWidth="1.5" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
      <path d="M6.4 11.4V4.4L13 3.1V10.1" />
      <circle cx="4.6" cy="11.8" r="1.8" />
      <circle cx="11.2" cy="10.5" r="1.8" />
      {!on && <path d="M2.4 2.6L13.6 13.4" />}
    </svg>
  );
}

function IconViewText({ collapsed }: { collapsed: boolean }) {
  return collapsed ? (
    <svg className="v2-ctrl-icon" viewBox="0 0 16 16" fill="none" stroke="currentColor" strokeWidth="1.5" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
      <path d="M1.8 8C3.2 5.3 5.4 3.8 8 3.8C10.6 3.8 12.8 5.3 14.2 8C12.8 10.7 10.6 12.2 8 12.2C5.4 12.2 3.2 10.7 1.8 8Z" />
      <circle cx="8" cy="8" r="2" />
    </svg>
  ) : (
    <svg className="v2-ctrl-icon" viewBox="0 0 16 16" fill="none" stroke="currentColor" strokeWidth="1.5" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
      <rect x="2.2" y="3" width="11.6" height="10" rx="2.2" />
      <path d="M4.8 10.2L7 7.8L8.9 9.5L10.6 7.9L12.1 10.2" />
      <circle cx="5.4" cy="5.8" r="0.85" fill="currentColor" stroke="none" />
    </svg>
  );
}

function IconSettings() {
  return (
    <svg className="v2-ctrl-icon v2-ctrl-gear-svg" viewBox="0 0 16 16" fill="none" stroke="currentColor" strokeWidth="1.45" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
      <circle cx="8" cy="8" r="2.35" />
      <path d="M8 1.9V3.2M8 12.8V14.1M1.9 8H3.2M12.8 8H14.1M3.7 3.7L4.6 4.6M11.4 11.4L12.3 12.3M12.3 3.7L11.4 4.6M4.6 11.4L3.7 12.3" />
    </svg>
  );
}

export function StoryControls({
  genreLabel = "",
  progressText,
  hidePlaque = false,
  galMode,
  auto = false,
  speedIdx = 0,
  voiceOn = true,
  collapsed = false,
  hasVoice = true,
  onAutoChange,
  onSpeedChange,
  onVoiceChange,
  onCollapsedChange,
  settingsOpen,
  onToggleSettings,
}: StoryControlsProps) {
  const [muted, toggleMute] = useBgmMuted();
  const speedLabel = GAL_SPEED_LABELS[speedIdx] ?? GAL_SPEED_LABELS[0];

  return (
    <div
      className={`v2-story-controls ${collapsed ? "is-collapsed" : ""}`}
      role="toolbar"
      aria-label="阅读控制"
    >
      {!hidePlaque && (
        <div className="v2-ctrl-plaque" aria-label="当前篇章信息">
          <span className="v2-ctrl-plaque-dot" aria-hidden="true" />
          <span className="v2-ctrl-badge v2-ctrl-genre" title={genreLabel}>
            {genreLabel}
          </span>
          {progressText && (
            <>
              <span className="v2-ctrl-plaque-sep" aria-hidden="true" />
              <span className="v2-ctrl-badge is-progress">{progressText}</span>
            </>
          )}
        </div>
      )}

      <div className="v2-ctrl-dock">
        {galMode && (
          <>
            <button
              type="button"
              className={`v2-ctrl-btn ${auto ? "on is-auto-active" : ""}`}
              title={auto ? "暂停自动播放 (A)" : "开启自动播放 (A)"}
              aria-label="自动播放"
              aria-pressed={auto}
              onClick={() => onAutoChange?.(!auto)}
            >
              <IconAuto playing={auto} />
              <span className="v2-ctrl-label">自动</span>
              {auto && <span className="v2-ctrl-pulse" aria-hidden="true" />}
            </button>
            <button
              type="button"
              className="v2-ctrl-btn v2-ctrl-speed"
              title="切换打字机速度"
              aria-label="打字机速度"
              onClick={() => onSpeedChange?.((speedIdx + 1) % GAL_SPEEDS.length)}
            >
              <IconSpeed speedIdx={speedIdx} />
              <span className="v2-ctrl-label">{speedLabel}</span>
            </button>
          </>
        )}

        {hasVoice && (
          <button
            type="button"
            className={`v2-ctrl-btn ${voiceOn ? "on" : ""}`}
            title={voiceOn ? "关闭朗读 (V)" : "开启朗读 (V)"}
            aria-label="朗读"
            aria-pressed={voiceOn}
            onClick={() => onVoiceChange?.(!voiceOn)}
          >
            <IconVoice on={voiceOn} />
            <span className="v2-ctrl-label">{voiceOn ? "朗读开" : "朗读关"}</span>
          </button>
        )}

        <button
          type="button"
          className={`v2-ctrl-btn ${muted ? "" : "on"}`}
          title={muted ? "开启背景音乐 (M)" : "关闭背景音乐 (M)"}
          aria-label={muted ? "开启背景音乐" : "关闭背景音乐"}
          aria-pressed={!muted}
          onClick={toggleMute}
        >
          <IconMusic on={!muted} />
          <span className="v2-ctrl-label">音乐</span>
        </button>

        {galMode && (
          <button
            type="button"
            className={`v2-ctrl-btn is-collapse-btn ${collapsed ? "on" : ""}`}
            title={collapsed ? "恢复显示文字 (H)" : "收起文字欣赏画面 (H)"}
            aria-label="收起或展开文字"
            aria-pressed={collapsed}
            onClick={() => onCollapsedChange?.(!collapsed)}
          >
            <IconViewText collapsed={collapsed} />
            <span className="v2-ctrl-label">{collapsed ? "展开文字" : "收起文字"}</span>
          </button>
        )}

        <span className="v2-ctrl-sep" aria-hidden="true" />

        <button
          type="button"
          className={`v2-ctrl-btn is-gear ${settingsOpen ? "on" : ""}`}
          title="设置与导航"
          aria-label="设置与导航"
          aria-expanded={settingsOpen}
          onClick={onToggleSettings}
        >
          <IconSettings />
        </button>
      </div>
    </div>
  );
}
