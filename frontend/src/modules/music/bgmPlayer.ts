/**
 * BGM 全局单例播放器（bgmPlayer.ts）
 *
 * 设计要点（对应 BGM 音乐库设计方案 §五）：
 * - 全局单例：挂在 App 根部，页面切换、翻幕不打断音乐；
 * - 随基调切换：新幕拿到不同 track_id 才换歌，旧曲淡出新曲淡入（fade_seconds，默认 1.5s）；
 * - 配音压音乐（ducking）：人物开口说话时音乐压到约一半，说完恢复；
 * - 玩家控制：静音偏好与音量大小记 localStorage，下次打开记住；
 * - 浏览器自动播放限制：首次用户手势（点击/按键）后 activate()；
 * - 红线：所有浏览器异常一律静默吞掉，绝不影响页面功能。
 */
import type { BgmTrackView } from "../../shared/types";
import { activateGameAudio, MediaGain } from "./audioGain";
import { musicVolume, voiceVolume } from "./audioLevels";

const DUCK_FACTOR = 0.45;
const DEFAULT_FADE_S = 1.5;

interface PlayingTrack {
  audio: HTMLAudioElement;
  gain: MediaGain;
}

function release(track: PlayingTrack): void {
  track.audio.pause();
  track.gain.dispose();
  track.audio.removeAttribute("src");
  track.audio.load();
}

class BgmPlayer {
  private currentTrack: BgmTrackView | null = null;
  private baseTrackBeforeOverride: BgmTrackView | null = null;
  private overrideActive = false;
  private active: PlayingTrack | null = null;
  private fading = new Map<PlayingTrack, number>();
  private activated = false;
  private ducked = false;
  private trackListeners = new Set<() => void>();

  constructor() {
    musicVolume.subscribe(() => this.updateLevels());
    voiceVolume.subscribe(() => this.updateLevels());
  }

  private mixLevel(): number {
    const duck = this.ducked && voiceVolume.get() > 0;
    return (musicVolume.get() / 100) * (duck ? DUCK_FACTOR : 1);
  }

  private updateLevels(): void {
    const level = this.mixLevel();
    this.active?.gain.setLevel(level);
    this.fading.forEach((_, track) => track.gain.setLevel(level));
  }

  private notifyTrackChange(): void {
    this.trackListeners.forEach((fn) => fn());
  }

  activate(): void {
    this.activated = true;
    activateGameAudio();
    if (this.active?.audio.paused) void this.active.audio.play().catch(() => {});
  }

  private fadeOut(track: PlayingTrack, seconds: number): void {
    track.gain.fadeTo(0, seconds);
    const timer = window.setTimeout(() => {
      this.fading.delete(track);
      release(track);
    }, seconds * 1000);
    this.fading.set(track, timer);
  }

  private switchToTrack(track: BgmTrackView): void {
    if (!track.url || track.track_id === this.currentTrack?.track_id) return;
    const seconds = track.fade_seconds && track.fade_seconds > 0 ? track.fade_seconds : DEFAULT_FADE_S;
    const audio = new Audio();
    audio.preload = "auto";
    audio.loop = true;
    audio.src = track.url;
    const gain = new MediaGain(audio, this.mixLevel(), 0);
    if (this.active) this.fadeOut(this.active, seconds);
    this.active = { audio, gain };
    this.currentTrack = track;
    gain.fadeTo(Math.min(1, Math.max(0, (track.volume ?? 60) / 100)), seconds);
    if (this.activated) void audio.play().catch(() => {});
    this.notifyTrackChange();
  }

  setTrack(track: BgmTrackView | null): void {
    if (!track?.url) return;
    if (this.overrideActive) {
      this.baseTrackBeforeOverride = track;
    } else {
      this.switchToTrack(track);
    }
  }

  pushOverrideTrack(track: BgmTrackView): void {
    if (!track?.url) return;
    if (!this.overrideActive) this.baseTrackBeforeOverride = this.currentTrack;
    this.overrideActive = true;
    this.activated = true;
    this.switchToTrack({ ...track, fade_seconds: track.fade_seconds && track.fade_seconds > 0 ? track.fade_seconds : 0.8 });
  }

  popOverrideTrack(): void {
    if (!this.overrideActive) return;
    this.overrideActive = false;
    const restore = this.baseTrackBeforeOverride;
    this.baseTrackBeforeOverride = null;
    if (restore?.url) {
      this.switchToTrack(restore);
      return;
    }
    if (this.active) this.fadeOut(this.active, 0.6);
    this.active = null;
    this.currentTrack = null;
    this.notifyTrackChange();
  }

  leaveGame(): void {
    if (this.active) release(this.active);
    this.fading.forEach((timer, track) => {
      window.clearTimeout(timer);
      release(track);
    });
    this.fading.clear();
    this.active = null;
    this.currentTrack = null;
    this.baseTrackBeforeOverride = null;
    this.overrideActive = this.activated = this.ducked = false;
    this.notifyTrackChange();
  }

  duck(on: boolean): void {
    if (this.ducked === on) return;
    this.ducked = on;
    this.updateLevels();
  }

  isMuted(): boolean { return musicVolume.get() === 0; }
  getVolume(): number { return musicVolume.getSaved(); }
  setVolume(volume: number): void { musicVolume.set(volume); }

  toggleMute(): boolean {
    musicVolume.toggleMute();
    return this.isMuted();
  }

  onMuteChange = musicVolume.subscribe;
  onVolumeChange = musicVolume.subscribe;

  currentTrackInfo(): { title: string; artist: string } | null {
    if (!this.currentTrack) return null;
    return { title: this.currentTrack.title, artist: this.currentTrack.artist ?? "" };
  }

  onTrackChange(fn: () => void): () => void {
    this.trackListeners.add(fn);
    return () => this.trackListeners.delete(fn);
  }
}

export const bgmPlayer = new BgmPlayer();

/** 便捷入口：从幕数据更新 BGM；任何异常静默 */
export function updateBgmFromNode(node: { bgm?: BgmTrackView | null } | null | undefined): void {
  try {
    bgmPlayer.setTrack(node?.bgm ?? null);
  } catch {
    // 音乐永不影响页面
  }
}

/** 进入小游戏临时切换专属 BGM */
export function pushMinigameBgm(track: BgmTrackView): void {
  try {
    bgmPlayer.pushOverrideTrack(track);
  } catch {
    // 音乐永不影响页面
  }
}

/** 离开小游戏恢复剧情原有 BGM */
export function popMinigameBgm(): void {
  try {
    bgmPlayer.popOverrideTrack();
  } catch {
    // 音乐永不影响页面
  }
}

/** 配音 ducking 便捷入口 */
export function bgmDuck(on: boolean): void {
  try {
    bgmPlayer.duck(on);
  } catch {
    // 同上
  }
}
