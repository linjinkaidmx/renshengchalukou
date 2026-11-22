import { describe, expect, it, vi } from "vitest";
import { BrowserSpeechProvider } from "./BrowserSpeechProvider";
import type { SpeechSegment } from "../types";

class FakeUtterance {
  text: string;
  lang = "";
  rate = 1;
  pitch = 1;
  voice: SpeechSynthesisVoice | null = null;
  onend: (() => void) | null = null;
  onerror: ((event: { error: string }) => void) | null = null;
  constructor(text: string) { this.text = text; }
}

const segment: SpeechSegment = {
  segment_id: "node:p0:s1",
  page_index: 0,
  order: 1,
  speaker_type: "character",
  character_id: "character-1",
  text: "我会留下。",
};

describe("BrowserSpeechProvider", () => {
  it("resolves a persisted browser voiceId in its own provider instance", async () => {
    vi.stubGlobal("SpeechSynthesisUtterance", FakeUtterance);
    const selectedVoice = {
      voiceURI: "voice-xiaolin",
      name: "小林音色",
      lang: "zh-CN",
      default: false,
    } as SpeechSynthesisVoice;
    const defaultVoice = {
      voiceURI: "voice-default",
      name: "系统普通话",
      lang: "zh-CN",
      default: true,
    } as SpeechSynthesisVoice;
    const spoken: FakeUtterance[] = [];
    const synthesis = {
      getVoices: () => [defaultVoice, selectedVoice],
      speak: (value: FakeUtterance) => { spoken.push(value); },
      cancel: vi.fn(),
      pause: vi.fn(),
      resume: vi.fn(),
      addEventListener: vi.fn(),
      removeEventListener: vi.fn(),
    } as unknown as SpeechSynthesis;
    const provider = new BrowserSpeechProvider(synthesis);

    const pending = provider.speak(segment, "browser:voice-xiaolin");
    expect(spoken[0]?.voice?.voiceURI).toBe("voice-xiaolin");
    spoken[0]?.onend?.();
    await pending;
    vi.unstubAllGlobals();
  });

  it("supports pause, resume and stop without leaving a pending promise", async () => {
    vi.stubGlobal("SpeechSynthesisUtterance", FakeUtterance);
    const spoken: FakeUtterance[] = [];
    const synthesis = {
      getVoices: () => [],
      speak: (value: FakeUtterance) => { spoken.push(value); },
      cancel: vi.fn(),
      pause: vi.fn(),
      resume: vi.fn(),
      addEventListener: vi.fn((_name: string, callback: () => void) => callback()),
      removeEventListener: vi.fn(),
    } as unknown as SpeechSynthesis;
    const provider = new BrowserSpeechProvider(synthesis);
    const pending = provider.speak(segment);
    provider.pause();
    provider.resume();
    expect(synthesis.pause).toHaveBeenCalledOnce();
    expect(synthesis.resume).toHaveBeenCalledOnce();
    provider.stop();
    await expect(pending).rejects.toMatchObject({ name: "AbortError" });
    vi.unstubAllGlobals();
  });

  it("splits long text into bounded utterances and clamps speech rate", async () => {
    vi.stubGlobal("SpeechSynthesisUtterance", FakeUtterance);
    const spoken: FakeUtterance[] = [];
    const synthesis = {
      getVoices: () => [{ voiceURI: "v1", name: "中文", lang: "zh-CN", default: true } as SpeechSynthesisVoice],
      speak: (value: FakeUtterance) => {
        spoken.push(value);
        queueMicrotask(() => value.onend?.());
      },
      cancel: vi.fn(),
      pause: vi.fn(),
      resume: vi.fn(),
      addEventListener: vi.fn(),
      removeEventListener: vi.fn(),
    } as unknown as SpeechSynthesis;
    const provider = new BrowserSpeechProvider(synthesis);

    const longText = "第一句话需要切分出来以便浏览器稳定播放，不会触发十五秒静音限制。" +
      "第二句话继续延展场景细节，讲述窗外雨声渐渐停歇之后的街道景象。" +
      "第三句话把整段字数推高到一百字以上，确保按句号顺利拆分成多条语音片段。";
    await provider.speak({ ...segment, text: longText }, "browser:default", { rate: 3 });
    expect(spoken.length).toBeGreaterThanOrEqual(2);
    expect(spoken.every((item) => item.rate === 2)).toBe(true);
    expect(synthesis.cancel).not.toHaveBeenCalled();
    vi.unstubAllGlobals();
  });

  it("treats canceled and interrupted speech errors as AbortError", async () => {
    vi.stubGlobal("SpeechSynthesisUtterance", FakeUtterance);
    const spoken: FakeUtterance[] = [];
    const synthesis = {
      getVoices: () => [{ voiceURI: "v1", name: "中文", lang: "zh-CN", default: true } as SpeechSynthesisVoice],
      speak: (value: FakeUtterance) => {
        spoken.push(value);
      },
      cancel: vi.fn(),
      pause: vi.fn(),
      resume: vi.fn(),
      addEventListener: vi.fn(),
      removeEventListener: vi.fn(),
    } as unknown as SpeechSynthesis;
    const provider = new BrowserSpeechProvider(synthesis);

    const pending = provider.speak(segment);
    spoken[0]?.onerror?.({ error: "interrupted" });
    await expect(pending).rejects.toMatchObject({ name: "AbortError" });
    vi.unstubAllGlobals();
  });
});
