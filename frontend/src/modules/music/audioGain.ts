import { effectsVolume } from "./audioLevels";

const LEVEL_FADE_SECONDS = 0.1;
let context: AudioContext | null = null;

export function gameAudioContext(): AudioContext | null {
  try {
    const Context = window.AudioContext ??
      (window as Window & { webkitAudioContext?: typeof AudioContext }).webkitAudioContext;
    if (!context && Context) context = new Context();
    return context;
  } catch {
    return null;
  }
}

export function activateGameAudio(): void {
  const ctx = gameAudioContext();
  if (ctx && ctx.state !== "running") void ctx.resume().catch(() => {});
}

/** 保存渐变的起止点，快速反向拖动时从当前实际增益接着走。 */
class GainEnvelope {
  private from: number;
  private target: number;
  private start = 0;
  end = 0;

  constructor(initial: number) {
    this.from = this.target = initial;
  }

  at(time: number): number {
    if (time >= this.end) return this.target;
    const progress = Math.max(0, (time - this.start) / (this.end - this.start));
    return this.from + (this.target - this.from) * progress;
  }

  move(target: number, time: number, seconds: number, param?: AudioParam): void {
    if (target === this.target) return;
    this.from = this.at(time);
    this.target = target;
    this.start = time;
    this.end = time + seconds;
    if (param) {
      param.cancelScheduledValues(time);
      param.setValueAtTime(this.from, time);
      param.linearRampToValueAtTime(target, this.end);
    }
  }
}

let effectsBus: GainNode | null = null;

/** 打字、翻页和小游戏共用这条输出，已经排队的提示音也会跟随滑杆。 */
export function effectsDestination(ctx: AudioContext): GainNode {
  if (effectsBus) return effectsBus;
  const bus = ctx.createGain();
  const initial = effectsVolume.get() / 100;
  const level = new GainEnvelope(initial);
  bus.gain.value = initial;
  bus.connect(ctx.destination);
  effectsVolume.subscribe(() => {
    level.move(effectsVolume.get() / 100, ctx.currentTime, LEVEL_FADE_SECONDS, bus.gain);
  });
  effectsBus = bus;
  return bus;
}

function connectMedia(audio: HTMLAudioElement, level: number, fade: number) {
  try {
    const url = new URL(audio.src, window.location.href);
    // 无 CORS 授权的外站媒体接到 Web Audio 后会无声，保留原生播放路径。
    if (url.origin !== window.location.origin && url.protocol !== "data:") return null;
    const ctx = gameAudioContext();
    if (!ctx) return null;
    const volumeNode = ctx.createGain();
    const fadeNode = ctx.createGain();
    volumeNode.gain.value = level;
    fadeNode.gain.value = fade;
    const source = ctx.createMediaElementSource(audio);
    source.connect(fadeNode).connect(volumeNode).connect(ctx.destination);
    return { ctx, source, volumeNode, fadeNode };
  } catch {
    return null;
  }
}

/** 音轨淡入淡出和玩家音量分别相乘，换曲途中拖动滑杆也不会跳音量。 */
export class MediaGain {
  private readonly nodes: ReturnType<typeof connectMedia>;
  private readonly level: GainEnvelope;
  private readonly fade: GainEnvelope;
  private timer: number | null = null;

  constructor(private readonly audio: HTMLAudioElement, level: number, fade = 1) {
    this.level = new GainEnvelope(level);
    this.fade = new GainEnvelope(fade);
    this.nodes = connectMedia(audio, level, fade);
    if (!this.nodes) this.writeElementVolume();
  }

  setLevel(level: number): void {
    this.level.move(level, this.now(), LEVEL_FADE_SECONDS, this.nodes?.volumeNode.gain);
    this.updateElement();
  }

  fadeTo(gain: number, seconds: number): void {
    this.fade.move(gain, this.now(), seconds, this.nodes?.fadeNode.gain);
    this.updateElement();
  }

  dispose(): void {
    if (this.timer !== null) window.clearInterval(this.timer);
    this.nodes?.source.disconnect();
    this.nodes?.fadeNode.disconnect();
    this.nodes?.volumeNode.disconnect();
  }

  private now(): number {
    return this.nodes?.ctx.currentTime ?? performance.now() / 1000;
  }

  private writeElementVolume(): void {
    const now = this.now();
    const value = this.level.at(now) * this.fade.at(now);
    try {
      this.audio.volume = Math.max(0, Math.min(1, value));
    } catch {
      // 某些内嵌播放器只开放静音控制。
    }
    this.audio.muted = value === 0;
    if (this.timer !== null && now >= Math.max(this.level.end, this.fade.end)) {
      window.clearInterval(this.timer);
      this.timer = null;
    }
  }

  private updateElement(): void {
    if (this.nodes || this.timer !== null) return;
    this.timer = window.setInterval(() => this.writeElementVolume(), 16);
    this.writeElementVolume();
  }
}
