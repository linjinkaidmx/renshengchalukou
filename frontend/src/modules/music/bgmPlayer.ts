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

const MUTE_PREF_KEY = "lks-bgm-muted";
const VOLUME_PREF_KEY = "lks-bgm-volume";
const DUCK_FACTOR = 0.45;        // 配音期间音乐压到约一半
const FADE_TICK_MS = 60;         // 淡入淡出步进间隔
const DEFAULT_FADE_S = 1.5;

function readMutedPref(): boolean {
  try {
    return window.localStorage.getItem(MUTE_PREF_KEY) === "1";
  } catch {
    return false;
  }
}

function writeMutedPref(muted: boolean): void {
  try {
    window.localStorage.setItem(MUTE_PREF_KEY, muted ? "1" : "0");
  } catch {
    // 隐私模式或受限存储下忽略持久化失败
  }
}

/** 用户音量偏好（0~100），默认 100 = 按曲子建议音量原样播 */
function readVolumePref(): number {
  try {
    const raw = window.localStorage.getItem(VOLUME_PREF_KEY);
    const v = raw === null ? NaN : Number(raw);
    if (Number.isFinite(v)) return Math.min(Math.max(Math.round(v), 0), 100);
  } catch {
    // 同上
  }
  return 100;
}

function writeVolumePref(volume: number): void {
  try {
    window.localStorage.setItem(VOLUME_PREF_KEY, String(volume));
  } catch {
    // 同上
  }
}

class BgmPlayer {
  /** 当前幕的配乐卡（null = 本幕静默，但保留上一首继续放直到被新曲替换） */
  private currentTrackId = "";
  private currentTrack: BgmTrackView | null = null;
  private baseTrackBeforeOverride: BgmTrackView | null = null;
  private overrideActive = false;
  private currentBaseVolume = 0.6;
  private activeEl: HTMLAudioElement | null = null;
  private standbyEl: HTMLAudioElement | null = null;
  private fadeTimer: number | null = null;
  private activated = false;

  private muted = readMutedPref();
  private userVolume = readVolumePref();
  private ducked = false;
  private listeners = new Set<() => void>();
  private trackListeners = new Set<() => void>();

  private notifyChange(): void {
    this.listeners.forEach((fn) => fn());
  }

  private notifyTrackChange(): void {
    this.trackListeners.forEach((fn) => fn());
  }

  private makeEl(): HTMLAudioElement | null {
    try {
      const el = new Audio();
      el.preload = "auto";
      el.loop = true;
      return el;
    } catch {
      return null;
    }
  }

  /** 首次用户手势后调用：解锁音频上下文，并重试当前曲（此前 play() 可能被浏览器拦下） */
  activate(): void {
    this.activated = true;
    const el = this.activeEl;
    if (el && el.paused && this.currentTrackId) {
      void el.play().catch(() => {});
    }
  }

  private switchToTrack(track: BgmTrackView): void {
    if (!track.url || track.track_id === this.currentTrackId) return;
    const nextEl = this.standbyEl ?? this.makeEl();
    if (!nextEl) return;
    const prevEl = this.activeEl;
    const fadeS = typeof track.fade_seconds === "number" && track.fade_seconds > 0
      ? track.fade_seconds
      : DEFAULT_FADE_S;
    this.currentTrackId = track.track_id;
    this.currentTrack = track;
    this.currentBaseVolume = Math.min(Math.max((track.volume ?? 60) / 100, 0), 1);
    this.notifyTrackChange();

    nextEl.src = track.url;
    nextEl.volume = 0;
    if (this.activated) {
      void nextEl.play().catch(() => {});
    }

    this.activeEl = nextEl;
    this.standbyEl = prevEl;
    this.startFade(prevEl, nextEl, fadeS);
  }

  /** 幕数据进来统一走这里；track 为 null 表示该幕没有匹配到音乐 → 保持现状 */
  setTrack(track: BgmTrackView | null): void {
    if (!track || !track.url) return;
    if (this.overrideActive) {
      this.baseTrackBeforeOverride = track;
      return;
    }
    this.switchToTrack(track);
  }

  /** 进入小游戏等全屏场景时临时切到专属背景乐，退出后自动恢复原剧情配乐 */
  pushOverrideTrack(track: BgmTrackView): void {
    if (!track || !track.url) return;
    if (!this.overrideActive) {
      this.baseTrackBeforeOverride = this.currentTrack;
      this.overrideActive = true;
    }
    this.activated = true;
    this.switchToTrack({
      ...track,
      fade_seconds: typeof track.fade_seconds === "number" && track.fade_seconds > 0 ? track.fade_seconds : 0.8,
    });
  }

  /** 退出小游戏时恢复此前剧情配乐；若无原配乐则平滑淡出静默 */
  popOverrideTrack(): void {
    if (!this.overrideActive) return;
    this.overrideActive = false;
    const restore = this.baseTrackBeforeOverride;
    this.baseTrackBeforeOverride = null;
    if (restore && restore.url) {
      this.switchToTrack(restore);
      return;
    }
    this.currentTrackId = "";
    this.currentTrack = null;
    this.notifyTrackChange();
    const prevEl = this.activeEl;
    this.activeEl = null;
    this.standbyEl = prevEl;
    if (prevEl) {
      this.fadeOutAndStop(prevEl, 0.6);
    }
  }

  /** The illustrated cover has no game soundtrack or music controls. */
  leaveGame(): void {
    if (this.fadeTimer !== null) window.clearInterval(this.fadeTimer);
    this.fadeTimer = null;
    this.activeEl?.pause();
    this.standbyEl?.pause();
    this.activeEl = this.standbyEl = null;
    this.currentTrackId = "";
    this.currentTrack = null;
    this.baseTrackBeforeOverride = null;
    this.overrideActive = false;
    this.activated = false;
    this.ducked = false;
    this.notifyTrackChange();
  }

  /** 配音开始/结束时压低与恢复 */
  duck(on: boolean): void {
    if (this.ducked === on) return;
    this.ducked = on;
    this.applyVolume(this.activeEl, 1);
  }

  isMuted(): boolean {
    return this.muted;
  }

  /** 用户音量偏好 0~100（与曲子建议音量相乘后生效） */
  getVolume(): number {
    return this.userVolume;
  }

  setVolume(volume: number): void {
    const v = Math.min(Math.max(Math.round(volume), 0), 100);
    if (v === this.userVolume) return;
    this.userVolume = v;
    writeVolumePref(v);
    this.applyVolume(this.activeEl, 1);
    this.notifyChange();
  }

  /** 当前正在播放的曲子信息（供界面显示歌名）；无曲在播返回 null */
  currentTrackInfo(): { title: string; artist: string } | null {
    if (!this.currentTrack) return null;
    return { title: this.currentTrack.title, artist: this.currentTrack.artist ?? "" };
  }

  toggleMute(): boolean {
    this.muted = !this.muted;
    writeMutedPref(this.muted);
    this.applyVolume(this.activeEl, 1);
    this.notifyChange();
    return this.muted;
  }

  onMuteChange(fn: () => void): () => void {
    this.listeners.add(fn);
    return () => this.listeners.delete(fn);
  }

  /** 音量变化订阅（与静音共用变更通道） */
  onVolumeChange(fn: () => void): () => void {
    this.listeners.add(fn);
    return () => this.listeners.delete(fn);
  }

  /** 当前曲子切换（含换歌/清空）订阅 */
  onTrackChange(fn: () => void): () => void {
    this.trackListeners.add(fn);
    return () => this.trackListeners.delete(fn);
  }

  /** 目标音量 = 曲子建议音量 × 用户音量 × 静音 × 配音压低，按淡入进度缩放 */
  private applyVolume(el: HTMLAudioElement | null, fadeIn: number): void {
    if (!el) return;
    const target = this.muted
      ? 0
      : this.currentBaseVolume * (this.userVolume / 100) * (this.ducked ? DUCK_FACTOR : 1) * fadeIn;
    el.volume = Math.min(Math.max(target, 0), 1);
  }

  private startFade(
    outEl: HTMLAudioElement | null,
    inEl: HTMLAudioElement,
    fadeS: number,
  ): void {
    if (this.fadeTimer !== null) {
      window.clearInterval(this.fadeTimer);
      this.fadeTimer = null;
    }
    const steps = Math.max(1, Math.round((fadeS * 1000) / FADE_TICK_MS));
    let step = 0;
    this.fadeTimer = window.setInterval(() => {
      step += 1;
      const t = Math.min(step / steps, 1);
      this.applyVolume(inEl, t);
      if (outEl) {
        try {
          const base = this.muted ? 0 : this.currentBaseVolume * (this.userVolume / 100);
          outEl.volume = Math.max(base * (1 - t), 0);
          if (t >= 1) {
            outEl.pause();
            outEl.src = "";
          }
        } catch {
          // 旧曲清理失败无碍
        }
      }
      if (t >= 1) {
        if (this.fadeTimer !== null) {
          window.clearInterval(this.fadeTimer);
          this.fadeTimer = null;
        }
      }
    }, FADE_TICK_MS);
  }
  private fadeOutAndStop(outEl: HTMLAudioElement, fadeS: number): void {
    if (this.fadeTimer !== null) {
      window.clearInterval(this.fadeTimer);
      this.fadeTimer = null;
    }
    const startVol = outEl.volume;
    const steps = Math.max(1, Math.round((fadeS * 1000) / FADE_TICK_MS));
    let step = 0;
    this.fadeTimer = window.setInterval(() => {
      step += 1;
      const t = Math.min(step / steps, 1);
      try {
        outEl.volume = Math.max(startVol * (1 - t), 0);
        if (t >= 1) {
          outEl.pause();
          outEl.src = "";
        }
      } catch {
        // 清理失败无碍
      }
      if (t >= 1 && this.fadeTimer !== null) {
        window.clearInterval(this.fadeTimer);
        this.fadeTimer = null;
      }
    }, FADE_TICK_MS);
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
