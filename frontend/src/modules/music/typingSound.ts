/**
 * 序章打字音效（typingSound.ts）
 *
 * 设计要点：
 * - Web Audio 现场合成，不下载任何音频文件、零成本：白噪声脉冲 + 带通滤波，
 *   模拟老式打字机每字一声的轻「嗒」，音量极低只做氛围；
 * - 浏览器自动播放限制：AudioContext 需在用户手势后才能出声，首次点击即解锁
 *   （序章本身就是点击翻页的交互，正好满足）；未解锁前静默失败不报错；
 * - 玩家控制：静音偏好记 localStorage，下次打开记住；右上角可随时关；
 * - 红线：所有浏览器异常一律静默吞掉，绝不影响页面功能。
 */

const MUTE_PREF_KEY = "lks-prologue-typing-muted";

let ctx: AudioContext | null = null;
let noiseBuf: AudioBuffer | null = null;
let muted = readMutedPref();

function readMutedPref(): boolean {
  try {
    return window.localStorage.getItem(MUTE_PREF_KEY) === "1";
  } catch {
    return false;
  }
}

export function isTypingMuted(): boolean {
  return muted;
}

export function setTypingMuted(value: boolean): void {
  muted = value;
  try {
    window.localStorage.setItem(MUTE_PREF_KEY, value ? "1" : "0");
  } catch {
    // 隐私模式或受限存储下忽略持久化失败
  }
}

/** 提前创建/唤醒 AudioContext（用户手势后调用最有效）；失败静默。 */
export function primeTypingAudio(): void {
  try {
    const ac = ensureCtx();
    if (ac && ac.state === "suspended") void ac.resume();
  } catch {
    // 静默
  }
}

function ensureCtx(): AudioContext | null {
  try {
    if (!ctx) {
      const AC: typeof AudioContext | undefined =
        window.AudioContext ??
        (window as unknown as { webkitAudioContext?: typeof AudioContext }).webkitAudioContext;
      if (!AC) return null;
      ctx = new AC();
    }
    return ctx;
  } catch {
    return null;
  }
}

function getNoise(ac: AudioContext): AudioBuffer {
  if (!noiseBuf) {
    const len = Math.floor(ac.sampleRate * 0.03); // 30ms 白噪声脉冲
    noiseBuf = ac.createBuffer(1, len, ac.sampleRate);
    const data = noiseBuf.getChannelData(0);
    for (let i = 0; i < len; i++) data[i] = Math.random() * 2 - 1;
  }
  return noiseBuf;
}

/**
 * 打字滴答声：每流出一个字调一次。
 * 随机微调音高与音量，避免机械重复感；静音或音频环境不可用时直接跳过。
 */
export function playTypingTick(): void {
  if (muted) return;
  try {
    const ac = ensureCtx();
    if (!ac) return;
    if (ac.state === "suspended") {
      void ac.resume();
      return; // 本拍先不出声，解锁后自然恢复
    }
    const now = ac.currentTime;
    const src = ac.createBufferSource();
    src.buffer = getNoise(ac);
    src.playbackRate.value = 0.85 + Math.random() * 0.3;
    const filter = ac.createBiquadFilter();
    filter.type = "bandpass";
    filter.frequency.value = 2300 + Math.random() * 1000;
    filter.Q.value = 8;
    const gain = ac.createGain();
    const vol = 0.03 + Math.random() * 0.02;
    gain.gain.setValueAtTime(vol, now);
    gain.gain.exponentialRampToValueAtTime(0.0001, now + 0.05);
    src.connect(filter);
    filter.connect(gain);
    gain.connect(ac.destination);
    src.start(now);
    src.stop(now + 0.06);
  } catch {
    // 静默：音效失败绝不影响打字流
  }
}

/**
 * 翻页声：比滴答更低沉的一声短促「啪」，标记一页读完、玩家点击翻页的节点感。
 */
export function playProloguePageTurn(): void {
  if (muted) return;
  try {
    const ac = ensureCtx();
    if (!ac) return;
    if (ac.state === "suspended") {
      void ac.resume();
      return;
    }
    const now = ac.currentTime;
    const src = ac.createBufferSource();
    src.buffer = getNoise(ac);
    src.playbackRate.value = 0.6;
    const filter = ac.createBiquadFilter();
    filter.type = "bandpass";
    filter.frequency.value = 520 + Math.random() * 160;
    filter.Q.value = 3.5;
    const gain = ac.createGain();
    gain.gain.setValueAtTime(0.06, now);
    gain.gain.exponentialRampToValueAtTime(0.0001, now + 0.14);
    src.connect(filter);
    filter.connect(gain);
    gain.connect(ac.destination);
    src.start(now);
    src.stop(now + 0.16);
  } catch {
    // 静默
  }
}
