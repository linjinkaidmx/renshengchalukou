import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { BgmTrackView } from "../../shared/types";

const track = (id: string, volume: number): BgmTrackView => ({
  track_id: id, title: id, url: "/music/" + id, mood: "日常", fade_seconds: 1, volume,
});

beforeEach(() => {
  localStorage.clear();
  vi.resetModules();
});

afterEach(() => {
  vi.useRealTimers();
  vi.unstubAllGlobals();
  localStorage.clear();
});

describe("游戏音量", () => {
  it("读取旧的音乐音量和静音状态，各声道独立保存，刷新后仍可恢复音乐", async () => {
    localStorage.setItem("lks-bgm-volume", "37");
    localStorage.setItem("lks-bgm-muted", "1");
    const { musicVolume, voiceVolume, effectsVolume } = await import("./audioLevels");
    expect([musicVolume.get(), voiceVolume.get(), effectsVolume.get()]).toEqual([0, 100, 60]);
    musicVolume.toggleMute();
    expect(musicVolume.get()).toBe(37);
    voiceVolume.set(0);
    effectsVolume.set(24);
    musicVolume.set(53);
    musicVolume.set(0);
    vi.resetModules();
    const refreshed = await import("./audioLevels");
    expect([refreshed.musicVolume.get(), refreshed.voiceVolume.get(), refreshed.effectsVolume.get()])
      .toEqual([0, 0, 24]);
    refreshed.musicVolume.toggleMute();
    expect(refreshed.musicVolume.get()).toBe(53);
  });

  it("换曲时两首歌继续按各自的淡入淡出比例调节，静音配音会解除压低", async () => {
    vi.useFakeTimers();
    const elements: HTMLAudioElement[] = [];
    class AudioMock {
      constructor() {
        const el = document.createElement("audio");
        el.pause = vi.fn();
        el.load = vi.fn();
        elements.push(el);
        return el;
      }
    }
    vi.stubGlobal("Audio", AudioMock);
    vi.stubGlobal("AudioContext", undefined);
    const { musicVolume, voiceVolume } = await import("./audioLevels");
    const { bgmPlayer } = await import("./bgmPlayer");
    musicVolume.set(100);
    bgmPlayer.setTrack(track("story", 80));
    vi.advanceTimersByTime(1024);
    bgmPlayer.setTrack(track("next", 40));
    vi.advanceTimersByTime(240);
    const [old, current] = elements;
    expect(old.volume).toBeCloseTo(0.8 * 0.76, 2);
    expect(current.volume).toBeCloseTo(0.4 * 0.24, 2);

    musicVolume.set(50);
    vi.advanceTimersByTime(48);
    expect(old.volume).toBeCloseTo(0.8 * 0.712 * 0.76, 2);
    expect(current.volume).toBeCloseTo(0.4 * 0.288 * 0.76, 2);
    bgmPlayer.duck(true);
    vi.advanceTimersByTime(1024);
    expect(old.pause).toHaveBeenCalledOnce();
    expect(current.volume).toBeCloseTo(0.4 * 0.5 * 0.45, 5);
    voiceVolume.set(0);
    vi.advanceTimersByTime(112);
    expect(current.volume).toBeCloseTo(0.4 * 0.5, 5);
    musicVolume.set(0);
    vi.advanceTimersByTime(112);
    expect(current.volume).toBe(0);
    bgmPlayer.leaveGame();
    expect(vi.getTimerCount()).toBe(0);
  });
});
