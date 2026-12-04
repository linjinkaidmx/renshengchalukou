/**
 * 小游戏即时 Web Audio 按键音效合成引擎（零外部音频依赖，零网络延迟）。
 * 所有浏览器受限环境（如 SSR / jsdom 测试 / 无声卡设备）均安全静默兜底。
 */

import { effectsDestination, gameAudioContext } from "../music/audioGain";
import { effectsVolume, type VolumeUpdateOptions } from "../music/audioLevels";

const SFX_MUTE_KEY = "lks-minigame-sfx-muted";

// 五声音阶频率（C5, D5, E5, G5, A5, C6, D6, E6, G6）——按下连串线索键帽时自然悦耳
const PENTATONIC_HZ = [523.25, 587.33, 659.25, 783.99, 880.0, 1046.5, 1174.66, 1318.51, 1567.98];

function readSfxMuted(): boolean {
  try {
    return typeof window !== "undefined" && window.localStorage.getItem(SFX_MUTE_KEY) === "1";
  } catch {
    return false;
  }
}

function writeSfxMuted(muted: boolean): void {
  try {
    if (typeof window !== "undefined") {
      window.localStorage.setItem(SFX_MUTE_KEY, muted ? "1" : "0");
    }
  } catch {
    // 隐私模式忽略
  }
}

class MinigameSoundEngine {
  private muted = readSfxMuted();
  private listeners = new Set<() => void>();

  isMuted(): boolean {
    return this.volume.get() === 0;
  }

  private setMuted(muted: boolean): void {
    if (this.muted === muted) return;
    this.muted = muted;
    writeSfxMuted(muted);
    this.listeners.forEach((fn) => fn());
  }

  toggleMute(): boolean {
    if (this.isMuted()) {
      if (effectsVolume.get() === 0) effectsVolume.toggleMute();
      this.setMuted(false);
      this.playConfirm();
    } else {
      this.setMuted(true);
    }
    return this.isMuted();
  }

  onMuteChange(fn: () => void): () => void {
    this.listeners.add(fn);
    const unsubscribe = effectsVolume.subscribe(fn);
    return () => {
      this.listeners.delete(fn);
      unsubscribe();
    };
  }

  readonly volume = {
    get: () => this.muted ? 0 : effectsVolume.get(),
    set: (value: number, options?: VolumeUpdateOptions) => {
      effectsVolume.set(value, options);
      if (value > 0) this.setMuted(false);
    },
    save: effectsVolume.save,
    subscribe: (fn: () => void) => this.onMuteChange(fn),
  };

  private ensureContext(): AudioContext | null {
    if (this.muted || effectsVolume.get() === 0) return null;
    const ctx = gameAudioContext();
    if (ctx?.state === "suspended") void ctx.resume().catch(() => {});
    return ctx;
  }

  private playTone(
    freq: number,
    durationSec: number,
    type: OscillatorType,
    volume: number,
    delaySec = 0,
    endFreq?: number,
  ): void {
    const ctx = this.ensureContext();
    if (!ctx) return;
    try {
      const start = ctx.currentTime + Math.max(0, delaySec);
      const stop = start + Math.max(0.02, durationSec);
      const osc = ctx.createOscillator();
      const gain = ctx.createGain();
      osc.type = type;
      osc.frequency.setValueAtTime(freq, start);
      if (endFreq && endFreq > 20) {
        osc.frequency.exponentialRampToValueAtTime(endFreq, stop);
      }
      gain.gain.setValueAtTime(0.0001, start);
      gain.gain.linearRampToValueAtTime(Math.min(0.32, Math.max(0.005, volume)), start + 0.008);
      gain.gain.exponentialRampToValueAtTime(0.0001, stop);
      osc.connect(gain);
      gain.connect(effectsDestination(ctx));
      osc.start(start);
      osc.stop(stop + 0.01);
    } catch {
      // 忽略解码或上下文状态异常
    }
  }

  /** 机械键盘/街机大按键：清脆键轴瞬态 + 五声音阶音高 */
  playKeyPress(index = 0): void {
    const note = PENTATONIC_HZ[((index % PENTATONIC_HZ.length) + PENTATONIC_HZ.length) % PENTATONIC_HZ.length];
    this.playTone(210, 0.032, "triangle", 0.14, 0, 110);
    this.playTone(note, 0.11, "sine", 0.16, 0.004, note * 1.015);
  }

  /** 黄铜密码拨盘咔哒声 */
  playDialClick(delta = 1): void {
    const base = delta >= 0 ? 740 : 620;
    this.playTone(base, 0.038, "triangle", 0.16, 0, base * 0.62);
    this.playTone(base * 1.5, 0.025, "sine", 0.07, 0.006);
  }

  /** 岔路石板/机关旋转：机械转动 + 通电高音 + 接通和弦 */
  playTileRotate(energized = false, connected = false): void {
    this.playTone(320, 0.05, "triangle", 0.14, 0, 440);
    if (energized && !connected) {
      this.playTone(659.25, 0.09, "sine", 0.12, 0.025);
    }
    if (connected) {
      this.playTone(523.25, 0.18, "triangle", 0.15, 0.02);
      this.playTone(659.25, 0.2, "sine", 0.15, 0.08);
      this.playTone(783.99, 0.24, "sine", 0.16, 0.14);
    }
  }

  /** 扫雷标旗 / 取消标旗 */
  playFlagToggle(flagged: boolean): void {
    if (flagged) {
      this.playTone(880, 0.07, "sine", 0.14, 0, 1046.5);
    } else {
      this.playTone(460, 0.06, "triangle", 0.11, 0, 340);
    }
  }

  /** 节拍命中：利落金属双音 */
  playStrikeHit(): void {
    this.playTone(659.25, 0.1, "triangle", 0.18, 0);
    this.playTone(987.77, 0.16, "sine", 0.18, 0.045);
  }

  /** 节拍偏离或失误：低频闷响 */
  playStrikeMiss(): void {
    this.playTone(190, 0.14, "sawtooth", 0.11, 0, 125);
  }

  /** 退格或取消 */
  playBackspace(): void {
    this.playTone(390, 0.06, "sine", 0.11, 0, 260);
  }

  /** 清空重选 */
  playReset(): void {
    this.playTone(440, 0.05, "triangle", 0.1, 0, 310);
    this.playTone(330, 0.07, "triangle", 0.1, 0.045, 220);
  }

  /** 确认 / 切换至作答阶段 */
  playConfirm(): void {
    this.playTone(587.33, 0.08, "sine", 0.13, 0);
    this.playTone(880.0, 0.13, "sine", 0.14, 0.055);
  }

  /** 挑战通关 / 未通过结果音效 */
  playResult(passed: boolean): void {
    if (passed) {
      this.playTone(523.25, 0.14, "triangle", 0.16, 0);
      this.playTone(659.25, 0.14, "triangle", 0.16, 0.08);
      this.playTone(783.99, 0.18, "sine", 0.17, 0.16);
      this.playTone(1046.5, 0.34, "sine", 0.2, 0.25);
      return;
    }
    this.playTone(392.0, 0.18, "triangle", 0.13, 0);
    this.playTone(349.23, 0.18, "triangle", 0.12, 0.11);
    this.playTone(293.66, 0.32, "sine", 0.14, 0.22);
  }

  /** 证物核查：重击盖章音效（放行清脆 / 驳回沉重双音） */
  playStampSlam(approved: boolean): void {
    this.playTone(135, 0.08, "triangle", 0.22, 0, 62);
    if (approved) {
      this.playTone(620, 0.09, "sine", 0.15, 0.02, 880);
    } else {
      this.playTone(240, 0.11, "sawtooth", 0.12, 0.015, 165);
    }
  }

  /** 纸张翻页 / 档案滑入音效 */
  playPaperSlide(): void {
    this.playTone(420, 0.06, "sine", 0.08, 0, 660);
  }

  /** 情绪天平：砝码落盘与倾斜共鸣 */
  playScaleWeight(positive: boolean): void {
    if (positive) {
      this.playTone(587.33, 0.1, "triangle", 0.15, 0);
      this.playTone(880.0, 0.14, "sine", 0.16, 0.055, 987.77);
    } else {
      this.playTone(260, 0.12, "triangle", 0.13, 0, 175);
    }
  }

  /** 弹幕突围：擦弹电火花 / 受击震荡 */
  playGrazeSpark(): void {
    this.playTone(1240, 0.055, "sine", 0.11, 0, 1680);
  }

  playDamageHit(): void {
    this.playTone(150, 0.18, "sawtooth", 0.18, 0, 72);
    this.playTone(110, 0.22, "triangle", 0.16, 0.02, 55);
  }

  /** 黄金打捞：发射绞盘 / 抓到物件 / 金币爆分 */
  playGrappleLaunch(): void {
    this.playTone(340, 0.09, "triangle", 0.12, 0, 560);
  }

  playGrappleCatch(heavy: boolean): void {
    if (heavy) {
      this.playTone(180, 0.12, "triangle", 0.16, 0, 120);
    } else {
      this.playTone(523.25, 0.08, "sine", 0.15, 0, 783.99);
    }
  }

  playCoinBurst(): void {
    this.playTone(783.99, 0.09, "sine", 0.15, 0);
    this.playTone(1046.5, 0.14, "sine", 0.17, 0.055);
    this.playTone(1318.51, 0.18, "sine", 0.15, 0.11);
  }

  /** 暗影潜行：冰面滑行 / 拾取门禁卡 */
  playSlideWhoosh(): void {
    this.playTone(460, 0.08, "sine", 0.11, 0, 290);
  }

  playKeyPickup(): void {
    this.playTone(783.99, 0.09, "triangle", 0.16, 0);
    this.playTone(1174.66, 0.18, "sine", 0.17, 0.06);
  }

  /** 四轨音游：对应轨道五声和弦击打 + 节拍脉冲 */
  playRhythmNote(lane: number, grade: "perfect" | "good" | "miss"): void {
    if (grade === "miss") {
      this.playTone(170, 0.1, "sawtooth", 0.1, 0, 110);
      return;
    }
    const laneNotes = [523.25, 659.25, 783.99, 1046.5];
    const freq = laneNotes[((lane % 4) + 4) % 4];
    const vol = grade === "perfect" ? 0.18 : 0.13;
    this.playTone(freq, 0.12, "triangle", vol, 0, freq * 1.02);
    if (grade === "perfect") {
      this.playTone(freq * 1.5, 0.1, "sine", 0.11, 0.02);
    }
  }

  playBeatTick(accent: boolean): void {
    this.playTone(accent ? 130 : 95, 0.055, "sine", accent ? 0.11 : 0.06, 0, 52);
  }

  /** 小恐龙快跑：起跳 / 下蹲滑铲 / 100m 里程碑提示 */
  playDinoJump(): void {
    this.playTone(340, 0.09, "square", 0.09, 0, 720);
    this.playTone(540, 0.07, "sine", 0.1, 0.02, 860);
  }

  playDinoDuck(): void {
    this.playTone(260, 0.055, "triangle", 0.1, 0, 150);
  }

  playDinoMilestone(): void {
    this.playTone(783.99, 0.09, "square", 0.08, 0);
    this.playTone(1046.5, 0.16, "square", 0.09, 0.075);
  }
}

export const minigameSfx = new MinigameSoundEngine();
