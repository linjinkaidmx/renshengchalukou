// 右上角统一角标条： Gal 模式 / 普通阅读模式共用一套实时交互控件。
// 音乐开关复用 bgmPlayer 的静音偏好（与 App 根部 BgmHost 同一个单例），
// 齿轮按钮打开 StorySettings 抽屉（导航与分支历程都收进那里）。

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
  genreLabel: string;
  progressText?: string;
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

export function StoryControls({
  genreLabel,
  progressText,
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
    <div className="v2-story-controls" role="toolbar" aria-label="阅读控制">
      <span className="v2-ctrl-badge" title={genreLabel}>{genreLabel}</span>
      {progressText && <span className="v2-ctrl-badge is-progress">{progressText}</span>}

      {galMode && (
        <>
          <button
            type="button"
            className={`v2-ctrl-btn ${auto ? "on" : ""}`}
            title="自动播放"
            aria-label="自动播放"
            aria-pressed={auto}
            onClick={() => onAutoChange?.(!auto)}
          >
            {auto ? "⏸ 自动" : "▶ 自动"}
          </button>
          <button
            type="button"
            className="v2-ctrl-btn"
            title="打字机速度"
            aria-label="打字机速度"
            onClick={() => onSpeedChange?.((speedIdx + 1) % GAL_SPEEDS.length)}
          >
            {speedLabel}
          </button>
        </>
      )}

      {hasVoice && (
        <button
          type="button"
          className={`v2-ctrl-btn ${voiceOn ? "on" : ""}`}
          title="朗读"
          aria-label="朗读"
          aria-pressed={voiceOn}
          onClick={() => onVoiceChange?.(!voiceOn)}
        >
          {voiceOn ? "🔊 朗读开" : "🔇 朗读关"}
        </button>
      )}

      <button
        type="button"
        className={`v2-ctrl-btn ${muted ? "" : "on"}`}
        title={muted ? "开启背景音乐" : "关闭背景音乐"}
        aria-label={muted ? "开启背景音乐" : "关闭背景音乐"}
        aria-pressed={!muted}
        onClick={toggleMute}
      >
        {muted ? "🔇 音乐" : "🎵 音乐"}
      </button>

      {galMode && (
        <button
          type="button"
          className={`v2-ctrl-btn ${collapsed ? "on" : ""}`}
          title="收起/展开文字"
          aria-label="收起或展开文字"
          aria-pressed={collapsed}
          onClick={() => onCollapsedChange?.(!collapsed)}
        >
          {collapsed ? "📖 展开文字" : "🖼 收起文字"}
        </button>
      )}

      <button
        type="button"
        className={`v2-ctrl-btn is-gear ${settingsOpen ? "on" : ""}`}
        title="设置与导航"
        aria-label="设置与导航"
        aria-expanded={settingsOpen}
        onClick={onToggleSettings}
      >
        ⚙
      </button>
    </div>
  );
}
