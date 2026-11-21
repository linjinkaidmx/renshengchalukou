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
});
