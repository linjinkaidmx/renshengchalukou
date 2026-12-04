function read(key: string): string | null {
  try {
    return window.localStorage.getItem(key);
  } catch {
    return null;
  }
}

function write(key: string, value: number): void {
  try {
    window.localStorage.setItem(key, String(value));
  } catch {
    // 受限存储下仍可调节本次游戏的音量。
  }
}

function percent(value: number): number {
  return Math.min(100, Math.max(0, Math.round(value)));
}

export interface VolumeUpdateOptions {
  deferSave?: boolean;
}

function volumeSetting(key: string, initial: number, muteKey?: string) {
  const raw = read(key);
  let saved = raw?.trim() && Number.isFinite(Number(raw)) ? percent(Number(raw)) : initial;
  let lastAudible = saved || initial;
  let muted = Boolean(muteKey && read(muteKey) === "1");
  let dirty = false;
  const listeners = new Set<() => void>();
  const get = () => muted ? 0 : saved;
  const save = () => {
    if (!dirty) return;
    write(key, saved);
    if (muteKey) write(muteKey, Number(muted));
    dirty = false;
  };
  const set = (value: number, options?: VolumeUpdateOptions) => {
    if (!Number.isFinite(value)) return;
    const next = percent(value);
    if (get() === next) {
      if (!options?.deferSave) save();
      return;
    }
    // 音乐沿用原来的静音键，快捷键重新开启时恢复上一次的音量。
    muted = Boolean(muteKey && next === 0);
    if (!muted) {
      saved = next;
      if (next > 0) lastAudible = next;
    }
    dirty = true;
    if (!options?.deferSave) save();
    listeners.forEach((notify) => notify());
  };
  return {
    get, set, save,
    getSaved: () => saved,
    toggleMute: () => set(get() > 0 ? 0 : lastAudible),
    subscribe(notify: () => void) {
      listeners.add(notify);
      return () => { listeners.delete(notify); };
    },
  };
}

export const musicVolume = volumeSetting("lks-bgm-volume", 65, "lks-bgm-muted");
export const voiceVolume = volumeSetting("lks-voice-volume", 100);
export const effectsVolume = volumeSetting("lks-effects-volume", 60);
