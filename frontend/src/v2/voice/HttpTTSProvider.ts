import type { SpeechSegment } from "../types";
import type { VoiceOption, VoiceProvider, VoiceSpeakOptions } from "./voice.types";

interface CachedAudioEntry {
  url: string;
  isObjectUrl: boolean;
}

const MAX_CACHE_ENTRIES = 30;

function createAbortError(message: string): Error {
  return typeof DOMException !== "undefined"
    ? new DOMException(message, "AbortError")
    : Object.assign(new Error(message), { name: "AbortError" });
}

/**
 * 可插拔云端 TTS 适配器。仅在显式配置 endpoint 后使用；
 * 服务端必须返回真实 audio/* 响应，或 JSON { audio_url }。
 */
export class HttpTTSProvider implements VoiceProvider {
  private readonly baseUrl: string;
  private audio: HTMLAudioElement | null = null;
  private controller: AbortController | null = null;
  private currentReject: ((reason?: unknown) => void) | null = null;
  private playbackGeneration = 0;
  private voicesPromise: Promise<VoiceOption[]> | null = null;
  private readonly cache = new Map<string, CachedAudioEntry>();

  constructor(baseUrl: string, private readonly headers: Record<string, string> = {}) {
    this.baseUrl = baseUrl.replace(/\/+$/, "");
    if (!this.baseUrl) throw new Error("HttpTTSProvider 需要有效 endpoint");
  }

  listVoices(): Promise<VoiceOption[]> {
    if (this.voicesPromise) return this.voicesPromise;
    const pending = (async () => {
      let response = await fetch(this.baseUrl + "/catalog", { headers: this.headers });
      if (response.status === 404) {
        response = await fetch(this.baseUrl + "/voices", { headers: this.headers });
      }
      if (!response.ok) throw new Error("TTS 音色列表请求失败：" + response.status);
      const data = (await response.json()) as {
        voices?: Array<{ voice_id?: string; id?: string; name?: string; lang?: string }>;
      };
      return (data.voices ?? []).map((voice) => ({
        id: voice.voice_id ?? voice.id ?? "",
        name: voice.name ?? voice.voice_id ?? voice.id ?? "未知音色",
        lang: voice.lang ?? "zh-CN",
      })).filter((voice) => Boolean(voice.id));
    })().catch((error: unknown) => {
      if (this.voicesPromise === pending) {
        this.voicesPromise = null;
      }
      throw error;
    });
    this.voicesPromise = pending;
    return pending;
  }

  private getCachedUrl(key: string): string | null {
    const entry = this.cache.get(key);
    if (!entry) return null;
    this.cache.delete(key);
    this.cache.set(key, entry);
    return entry.url;
  }

  private setCachedUrl(key: string, url: string, isObjectUrl: boolean): void {
    const existing = this.cache.get(key);
    if (existing) {
      this.cache.delete(key);
      if (existing.isObjectUrl && existing.url !== url) {
        URL.revokeObjectURL(existing.url);
      }
    }
    this.cache.set(key, { url, isObjectUrl });
    while (this.cache.size > MAX_CACHE_ENTRIES) {
      const oldestKey = this.cache.keys().next().value;
      if (oldestKey === undefined) break;
      const oldest = this.cache.get(oldestKey);
      this.cache.delete(oldestKey);
      if (oldest?.isObjectUrl) {
        URL.revokeObjectURL(oldest.url);
      }
    }
  }

  private deleteCachedUrl(key: string): void {
    const entry = this.cache.get(key);
    if (!entry) return;
    this.cache.delete(key);
    if (entry.isObjectUrl) {
      URL.revokeObjectURL(entry.url);
    }
  }

  async speak(
    segment: SpeechSegment,
    voiceId?: string | null,
    options?: VoiceSpeakOptions,
  ): Promise<void> {
    if (!segment.text.trim()) return;
    this.stop();
    const generation = this.playbackGeneration;

    const rawRate = options?.rate ?? 1;
    const rate = Number.isFinite(rawRate) ? Math.min(2, Math.max(0.5, rawRate)) : 1;
    const cueSuffix = options?.instructions || options?.stageCue
      ? `:cue=${options.instructions ?? options.stageCue}`
      : "";
    const cacheKey = `${voiceId ?? ""}:${segment.character_id ?? ""}::${segment.text}${cueSuffix}`;
    let source = this.getCachedUrl(cacheKey);

    if (!source) {
      const controller = new AbortController();
      this.controller = controller;
      const bodyPayload: Record<string, unknown> = {
        text: segment.text,
        voice_id: voiceId ?? null,
        segment_id: segment.segment_id,
        speaker_type: segment.speaker_type,
        character_id: segment.character_id ?? null,
        beat_type: segment.beat_type ?? null,
        speed: rate,
      };
      if (options?.gender) bodyPayload.gender = options.gender;
      if (options?.persona) bodyPayload.persona = options.persona;
      if (options?.stageCue) bodyPayload.stage_cue = options.stageCue;
      if (options?.instructions) bodyPayload.instructions = options.instructions;

      const response = await fetch(this.baseUrl + "/synthesize", {
        method: "POST",
        headers: { "Content-Type": "application/json", ...this.headers },
        signal: controller.signal,
        body: JSON.stringify(bodyPayload),
      });
      if (controller.signal.aborted || generation !== this.playbackGeneration) {
        throw createAbortError("TTS playback stopped");
      }
      if (response.status === 204) {
        if (this.controller === controller) {
          this.controller = null;
        }
        return;
      }
      if (!response.ok) throw new Error("TTS 合成请求失败：" + response.status);

      const contentType = response.headers.get("content-type") ?? "";
      if (contentType.startsWith("audio/")) {
        const blob = await response.blob();
        if (controller.signal.aborted || generation !== this.playbackGeneration) {
          throw createAbortError("TTS playback stopped");
        }
        source = URL.createObjectURL(blob);
        this.setCachedUrl(cacheKey, source, true);
      } else {
        const data = (await response.json()) as { audio_url?: string };
        if (controller.signal.aborted || generation !== this.playbackGeneration) {
          throw createAbortError("TTS playback stopped");
        }
        if (!data.audio_url) throw new Error("TTS 服务没有返回可播放的音频");
        source = data.audio_url;
        this.setCachedUrl(cacheKey, source, false);
      }
      if (this.controller === controller) {
        this.controller = null;
      }
    }

    if (generation !== this.playbackGeneration) {
      throw createAbortError("TTS playback stopped");
    }

    const audio = new Audio(source);
    audio.playbackRate = rate;
    this.audio = audio;
    await new Promise<void>((resolve, reject) => {
      this.currentReject = reject;
      audio.onended = () => {
        if (generation !== this.playbackGeneration || this.audio !== audio || this.currentReject !== reject) {
          return;
        }
        this.currentReject = null;
        this.cleanup();
        resolve();
      };
      audio.onerror = () => {
        if (generation !== this.playbackGeneration || this.audio !== audio || this.currentReject !== reject) {
          return;
        }
        this.currentReject = null;
        this.cleanup();
        this.deleteCachedUrl(cacheKey);
        reject(new Error("云端 TTS 音频播放失败"));
      };
      void audio.play().catch((error: unknown) => {
        if (generation !== this.playbackGeneration || this.audio !== audio || this.currentReject !== reject) {
          return;
        }
        this.currentReject = null;
        this.cleanup();
        reject(error instanceof Error ? error : new Error("浏览器拒绝播放云端音频"));
      });
    });
  }

  pause(): void {
    this.audio?.pause();
  }

  resume(): void {
    if (this.audio) void this.audio.play().catch(() => undefined);
  }

  stop(): void {
    this.playbackGeneration += 1;
    const reject = this.currentReject;
    this.currentReject = null;
    this.controller?.abort();
    this.controller = null;
    if (this.audio) {
      this.audio.pause();
      this.audio.currentTime = 0;
    }
    this.cleanup();
    if (reject) {
      reject(createAbortError("TTS playback stopped"));
    }
  }

  dispose(): void {
    this.stop();
    for (const entry of this.cache.values()) {
      if (entry.isObjectUrl) {
        URL.revokeObjectURL(entry.url);
      }
    }
    this.cache.clear();
    this.voicesPromise = null;
  }

  private cleanup(): void {
    if (this.audio) {
      this.audio.onended = null;
      this.audio.onerror = null;
    }
    this.audio = null;
    this.controller = null;
  }
}
