import { afterEach, describe, expect, it, vi } from "vitest";
import { HttpTTSProvider } from "./HttpTTSProvider";
import type { SpeechSegment } from "../types";

const segment: SpeechSegment = {
  segment_id: "n1:p0:s1",
  page_index: 0,
  order: 1,
  speaker_type: "narrator",
  character_id: null,
  text: "夜色慢慢沉下来。",
};

afterEach(() => {
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

describe("HttpTTSProvider", () => {
  it("queries /catalog first and falls back to /voices on 404", async () => {
    const fetchMock = vi
      .fn()
      .mockResolvedValueOnce({ ok: false, status: 404 })
      .mockResolvedValueOnce({
        ok: true,
        status: 200,
        json: async () => ({
          voices: [{ voice_id: "zh-warm", name: "温暖女声", lang: "zh-CN" }],
        }),
      });
    vi.stubGlobal("fetch", fetchMock);

    const provider = new HttpTTSProvider("https://tts.example.com/api");
    const voices = await provider.listVoices();
    expect(fetchMock).toHaveBeenNthCalledWith(1, "https://tts.example.com/api/catalog", { headers: {} });
    expect(fetchMock).toHaveBeenNthCalledWith(2, "https://tts.example.com/api/voices", { headers: {} });
    expect(voices).toEqual([{ id: "zh-warm", name: "温暖女声", lang: "zh-CN" }]);
  });

  it("aborts cleanly during blob download without creating leaked object URLs", async () => {
    let resolveBlob!: (value: Blob) => void;
    const blobPromise = new Promise<Blob>((resolve) => {
      resolveBlob = resolve;
    });
    const fetchMock = vi.fn().mockResolvedValue({
      ok: true,
      status: 200,
      headers: new Headers({ "content-type": "audio/mpeg" }),
      blob: () => blobPromise,
    });
    const createObjectUrlSpy = vi.spyOn(URL, "createObjectURL").mockReturnValue("blob:tts-1");
    vi.stubGlobal("fetch", fetchMock);

    const provider = new HttpTTSProvider("https://tts.example.com/api");
    const pending = provider.speak(segment, "zh-warm");
    await vi.waitFor(() => expect(fetchMock).toHaveBeenCalledOnce());

    provider.stop();
    resolveBlob(new Blob(["audio"]));
    await expect(pending).rejects.toMatchObject({ name: "AbortError" });
    expect(createObjectUrlSpy).not.toHaveBeenCalled();
  });

  it("caches synthesized audio across repeated playback and applies playbackRate", async () => {
    const fetchMock = vi.fn().mockResolvedValue({
      ok: true,
      status: 200,
      headers: new Headers({ "content-type": "audio/mpeg" }),
      blob: async () => new Blob(["audio"]),
    });
    vi.spyOn(URL, "createObjectURL").mockReturnValue("blob:cached-1");

    const playedRates: number[] = [];
    class FakeAudio {
      src: string;
      playbackRate = 1;
      currentTime = 0;
      onended: (() => void) | null = null;
      onerror: (() => void) | null = null;
      constructor(src: string) {
        this.src = src;
      }
      play() {
        playedRates.push(this.playbackRate);
        queueMicrotask(() => this.onended?.());
        return Promise.resolve();
      }
      pause() {}
    }

    vi.stubGlobal("fetch", fetchMock);
    vi.stubGlobal("Audio", FakeAudio);

    const provider = new HttpTTSProvider("https://tts.example.com/api");
    await provider.speak(segment, "zh-warm", { rate: 1 });
    await provider.speak(segment, "zh-warm", { rate: 1.5 });

    expect(fetchMock).toHaveBeenCalledOnce();
    expect(playedRates).toEqual([1, 1.5]);
  });
});
