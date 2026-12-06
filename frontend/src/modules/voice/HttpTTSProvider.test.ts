import { afterEach, describe, expect, it, vi } from "vitest";
import { HttpTTSProvider } from "./HttpTTSProvider";
import { voiceVolume } from "../music/audioLevels";
import type { SpeechSegment } from "../../shared/types";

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
  it("uses the latest level after synthesis, then ramps the playing clip without restarting it", async () => {
    vi.useFakeTimers();
    let respond!: (response: Response) => void;
    const fetchMock = vi.fn(() => new Promise<Response>((resolve) => { respond = resolve; }));
    vi.stubGlobal("fetch", fetchMock);
    const el = document.createElement("audio");
    el.play = vi.fn().mockResolvedValue(undefined);
    vi.stubGlobal("Audio", class { constructor() { return el; } });
    const provider = new HttpTTSProvider("/tts");
    try {
      const pending = provider.speak(segment);
      voiceVolume.set(70);
      respond(Response.json({ audio_url: "/sample.wav" }));
      await vi.advanceTimersByTimeAsync(1);
      expect(el.volume).toBeCloseTo(0.7);
      voiceVolume.set(20);
      await vi.advanceTimersByTimeAsync(48);
      expect(el.volume).toBeGreaterThan(0.2);
      expect(el.volume).toBeLessThan(0.7);
      await vi.advanceTimersByTimeAsync(64);
      expect(el.volume).toBeCloseTo(0.2);
      expect(el.play).toHaveBeenCalledOnce();
      expect(fetchMock).toHaveBeenCalledOnce();
      el.dispatchEvent(new Event("ended"));
      await pending;
      const startVolumeRamp = vi.spyOn(window, "setInterval");
      voiceVolume.set(80);
      expect(startVolumeRamp).not.toHaveBeenCalled();
      await vi.advanceTimersByTimeAsync(160);
      expect(el.volume).toBeCloseTo(0.2);
    } finally {
      provider.dispose();
      voiceVolume.set(100);
      vi.useRealTimers();
    }
  });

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

  it("ignores stale play rejection after stop/restart and revokes cached URLs on dispose", async () => {
    let callIdx = 0;
    const audios: Array<{
      paused: boolean;
      onended: (() => void) | null;
      rejectPlay?: (err: unknown) => void;
    }> = [];
    const fetchMock = vi.fn().mockImplementation(async () => {
      callIdx += 1;
      return {
        ok: true,
        status: 200,
        headers: new Headers({ "content-type": "audio/mpeg" }),
        blob: async () => new Blob([`audio-${callIdx}`]),
      };
    });
    let blobSeq = 0;
    vi.spyOn(URL, "createObjectURL").mockImplementation(() => `blob:tts-${++blobSeq}`);
    const revokeSpy = vi.spyOn(URL, "revokeObjectURL").mockImplementation(() => undefined);

    class FakeAudio {
      paused = false;
      playbackRate = 1;
      currentTime = 0;
      onended: (() => void) | null = null;
      onerror: (() => void) | null = null;
      private idx: number;
      constructor() {
        this.idx = audios.length;
        audios.push(this);
      }
      play() {
        return new Promise<void>((resolve, reject) => {
          if (this.idx === 0) {
            audios[0].rejectPlay = reject;
          } else {
            resolve();
          }
        });
      }
      pause() {
        this.paused = true;
      }
    }

    vi.stubGlobal("fetch", fetchMock);
    vi.stubGlobal("Audio", FakeAudio);

    const provider = new HttpTTSProvider("https://tts.example.com/api");
    const first = provider.speak({ ...segment, text: "第一段" }, "zh-warm");
    const firstAssertion = expect(first).rejects.toMatchObject({ name: "AbortError" });
    await vi.waitFor(() => expect(audios).toHaveLength(1));

    provider.stop();
    const second = provider.speak({ ...segment, text: "第二段" }, "zh-warm");
    const secondAssertion = expect(second).rejects.toMatchObject({ name: "AbortError" });
    await vi.waitFor(() => expect(audios).toHaveLength(2));

    // 第一段因 pause 异步以 AbortError reject，不应破坏第二段的播放与 stop 能力。
    audios[0].rejectPlay?.(new DOMException("aborted", "AbortError"));
    await firstAssertion;

    // 第二段依然可被 stop() 正常中止（证明 this.audio 与 currentReject 未被清理破坏）。
    provider.stop();
    expect(audios[1].paused).toBe(true);
    await secondAssertion;

    provider.dispose();
    expect(revokeSpy).toHaveBeenCalledWith("blob:tts-1");
    expect(revokeSpy).toHaveBeenCalledWith("blob:tts-2");
  });

  it("deduplicates concurrent listVoices requests", async () => {
    const fetchMock = vi.fn().mockResolvedValue({
      ok: true,
      status: 200,
      json: async () => ({
        voices: [{ voice_id: "zh-1", name: "旁白", lang: "zh-CN" }],
      }),
    });
    vi.stubGlobal("fetch", fetchMock);

    const provider = new HttpTTSProvider("https://tts.example.com/api");
    const [a, b] = await Promise.all([provider.listVoices(), provider.listVoices()]);
    expect(fetchMock).toHaveBeenCalledOnce();
    expect(a).toEqual(b);
  });

  it("handles 204 No Content silently without throwing", async () => {
    const fetchMock = vi.fn().mockResolvedValue({
      ok: true,
      status: 204,
      headers: new Headers(),
    });
    vi.stubGlobal("fetch", fetchMock);

    const provider = new HttpTTSProvider("https://tts.example.com/api");
    await expect(provider.speak(segment, "auto:female")).resolves.toBeUndefined();
    expect(fetchMock).toHaveBeenCalledOnce();
  });

  it("forwards character persona and stageCue in POST /synthesize payload when provided", async () => {
    const fetchMock = vi.fn().mockResolvedValue({
      ok: true,
      status: 204,
      headers: new Headers(),
    });
    vi.stubGlobal("fetch", fetchMock);

    const provider = new HttpTTSProvider("https://tts.example.com/api");
    await provider.speak(
      {
        ...segment,
        segment_id: "seg-1",
        speaker_type: "character",
        character_id: "char-1",
        beat_type: "dialogue",
        text: "先别碰这份记录",
      },
      "auto:female",
      {
        persona: {
          name: "林晚",
          gender: "女",
          age: "26岁",
          identity: "档案研究员",
          traits: ["清冷", "克制"],
        },
        stageCue: "轻扶镜框",
      },
    );

    const req = fetchMock.mock.calls[0]?.[1] as RequestInit;
    expect(JSON.parse(String(req.body))).toEqual({
      text: "先别碰这份记录",
      voice_id: "auto:female",
      segment_id: "seg-1",
      speaker_type: "character",
      character_id: "char-1",
      beat_type: "dialogue",
      speed: 1,
      persona: {
        name: "林晚",
        gender: "女",
        age: "26岁",
        identity: "档案研究员",
        traits: ["清冷", "克制"],
      },
      stage_cue: "轻扶镜框",
    });
  });

  it("requests prefer_stream URL when configured and reuses prefetched cache on speak", async () => {
    const playUrls: string[] = [];

    class FakeAudio {
      playbackRate = 1;
      onended: (() => void) | null = null;
      onerror: (() => void) | null = null;
      constructor(public src: string) {
        playUrls.push(src);
      }
      play() {
        queueMicrotask(() => this.onended?.());
        return Promise.resolve();
      }
      pause() {}
    }

    const fetchMock = vi
      .fn()
      .mockResolvedValueOnce({
        ok: true,
        status: 200,
        headers: new Headers({ "content-type": "application/json" }),
        json: async () => ({ audio_url: "/api/v2/tts/stream/ticket-123" }),
      })
      .mockResolvedValueOnce({
        ok: true,
        status: 200,
        headers: new Headers({ "content-type": "audio/mpeg" }),
        blob: async () => new Blob(["prefetched-mp3"]),
      });
    vi.spyOn(URL, "createObjectURL").mockReturnValue("blob:prefetched-1");
    vi.stubGlobal("fetch", fetchMock);
    vi.stubGlobal("Audio", FakeAudio);

    const provider = new HttpTTSProvider("https://tts.example.com/api", {}, { preferStream: true });
    await provider.speak(
      { ...segment, segment_id: "s-stream", speaker_type: "character", character_id: "c1", text: "你好" },
      "auto:female",
    );
    expect(JSON.parse(String((fetchMock.mock.calls[0]?.[1] as RequestInit | undefined)?.body))).toMatchObject({
      text: "你好",
      prefer_stream: true,
    });
    expect(playUrls[0]).toBe("/api/v2/tts/stream/ticket-123");

    // prefetch 后 speak 命中同 key 的在途/完成缓存，只发一次请求且不带 prefer_stream
    const nextSeg: SpeechSegment = {
      ...segment,
      segment_id: "s-next",
      speaker_type: "character",
      character_id: "c1",
      text: "下一句",
    };
    provider.prefetch(nextSeg, "auto:female");
    expect(JSON.parse(String((fetchMock.mock.calls[1]?.[1] as RequestInit | undefined)?.body)).prefer_stream).toBeUndefined();
    await provider.speak(nextSeg, "auto:female");
    expect(fetchMock).toHaveBeenCalledTimes(2);
    expect(playUrls[1]).toBe("blob:prefetched-1");
  });

  it("releases audio src cleanly on stop, avoids caching stream tickets, and aborts other inflight prefetches on speak", async () => {
    const events: string[] = [];
    const abortSignals: AbortSignal[] = [];

    class FakeDomAudio {
      playbackRate = 1;
      currentTime = 0;
      src = "";
      onended: (() => void) | null = null;
      onerror: (() => void) | null = null;
      constructor(src: string) {
        this.src = src;
      }
      play() {
        events.push("play");
        return new Promise<void>(() => {
          // stay pending until stop()
        });
      }
      pause() {
        events.push("pause");
      }
      removeAttribute(attr: string) {
        events.push(`removeAttribute:${attr}:${this.onerror === null ? "detached" : "attached"}`);
        if (attr === "src") {
          this.src = "";
          // real browsers fire error if onerror wasn't cleared first
          this.onerror?.();
        }
      }
      load() {
        events.push("load");
      }
    }

    const fetchMock = vi.fn(async (_url: string, init?: RequestInit) => {
      if (init?.signal) abortSignals.push(init.signal);
      const body = init?.body ? (JSON.parse(String(init.body)) as { text?: string }) : {};
      if (body.text === "预取旧句") {
        return await new Promise<Response>((_resolve, reject) => {
          init?.signal?.addEventListener("abort", () => {
            events.push("prefetch-aborted");
            reject(new DOMException("Aborted", "AbortError"));
          });
        });
      }
      return {
        ok: true,
        status: 200,
        headers: new Headers({ "content-type": "application/json" }),
        json: async () => ({ audio_url: "/api/v2/tts/stream/ticket-ephemeral" }),
      };
    });

    vi.stubGlobal("fetch", fetchMock);
    vi.stubGlobal("Audio", FakeDomAudio);

    const provider = new HttpTTSProvider("https://tts.example.com/api", {}, { preferStream: true });
    provider.prefetch({ ...segment, segment_id: "s-pre", text: "预取旧句" }, "auto:female");

    const curSeg: SpeechSegment = {
      ...segment,
      segment_id: "s-cur",
      speaker_type: "character",
      character_id: "c1",
      text: "当前句",
    };
    const pendingSpeak = provider.speak(curSeg, "auto:female");
    // abort other inflight prefetch immediately and reach audio.play()
    await vi.waitFor(() => expect(events).toContain("prefetch-aborted"));
    expect(abortSignals[0]?.aborted).toBe(true);
    await vi.waitFor(() => expect(events).toContain("play"));

    provider.stop();
    await expect(pendingSpeak).rejects.toMatchObject({ name: "AbortError" });
    expect(events).toContain("removeAttribute:src:detached");
    expect(events).toContain("load");

    // stream ticket URL must NOT be cached: speaking curSeg again hits /synthesize again
    const callsBefore = fetchMock.mock.calls.length;
    const secondSpeak = provider.speak(curSeg, "auto:female");
    await vi.waitFor(() => expect(fetchMock.mock.calls.length).toBe(callsBefore + 1));
    provider.stop();
    await expect(secondSpeak).rejects.toMatchObject({ name: "AbortError" });
  });

  it("drains prewarm serially with priority=low, hits cache on speak, and pauses/resumes on cache miss", async () => {
    let inflightCount = 0;
    let maxInflight = 0;
    const callPayloads: Array<Record<string, unknown>> = [];
    const gates: Record<string, () => void> = {};

    class FakeAudio {
      playbackRate = 1;
      currentTime = 0;
      src = "";
      onended: (() => void) | null = null;
      onerror: (() => void) | null = null;
      constructor(src: string) {
        this.src = src;
      }
      play() {
        queueMicrotask(() => this.onended?.());
        return Promise.resolve();
      }
      pause() {}
    }

    const fetchMock = vi.fn(async (_url: string, init?: RequestInit) => {
      const body = JSON.parse(String(init?.body || "{}")) as Record<string, unknown>;
      callPayloads.push(body);
      const text = String(body.text || "");
      inflightCount += 1;
      maxInflight = Math.max(maxInflight, inflightCount);
      try {
        if (text === "预热第二句") {
          await new Promise<void>((resolve, reject) => {
            gates[text] = resolve;
            init?.signal?.addEventListener("abort", () => reject(new DOMException("Aborted", "AbortError")));
          });
        }
        return {
          ok: true,
          status: 200,
          headers: new Headers({ "content-type": "audio/mpeg" }),
          blob: async () => new Blob([`mp3:${text}`]),
        };
      } finally {
        inflightCount -= 1;
      }
    });

    let seq = 0;
    vi.spyOn(URL, "createObjectURL").mockImplementation(() => `blob:warm-${++seq}`);
    vi.stubGlobal("fetch", fetchMock);
    vi.stubGlobal("Audio", FakeAudio);

    const provider = new HttpTTSProvider("https://tts.example.com/api", {}, { preferStream: true });
    const s1: SpeechSegment = { ...segment, segment_id: "w1", speaker_type: "character", character_id: "c1", text: "预热第一句" };
    const s2: SpeechSegment = { ...segment, segment_id: "w2", speaker_type: "character", character_id: "c1", text: "预热第二句" };
    const s3: SpeechSegment = { ...segment, segment_id: "w3", speaker_type: "character", character_id: "c1", text: "预热第三句" };
    const sMiss: SpeechSegment = { ...segment, segment_id: "w-miss", speaker_type: "character", character_id: "c1", text: "未预热插队句" };

    // 启动串行预热：第1句自动放行完成后，第2句挂在 gates["预热第二句"] 上
    provider.prewarm([
      { segment: s1, voiceId: "auto:female" },
      { segment: s2, voiceId: "auto:female" },
      { segment: s3, voiceId: "auto:female" },
    ]);
    await vi.waitFor(() => expect(callPayloads.map((p) => p.text)).toEqual(["预热第一句", "预热第二句"]));
    expect(maxInflight).toBe(1);
    expect(callPayloads[0].priority).toBe("low");
    expect(callPayloads[1].priority).toBe("low");

    // 播放已预热完成的第 1 句：直接命中本地 blob 缓存，零请求且不打断第 2 句预热
    const countBeforeHit = callPayloads.length;
    await provider.speak(s1, "auto:female");
    expect(callPayloads.length).toBe(countBeforeHit);

    // 播放未预热的插队句：立即中止正在等的「预热第二句」并暂停队列；播完后再自动恢复预热「预热第三句」
    await provider.speak(sMiss, "auto:female");
    expect(callPayloads.some((p) => p.text === "未预热插队句" && p.priority === undefined)).toBe(true);
    await vi.waitFor(() => expect(callPayloads.some((p) => p.text === "预热第三句")).toBe(true));
  });
});
