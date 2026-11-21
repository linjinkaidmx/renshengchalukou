import type { SpeechSegment } from "../types";
import type { VoiceOption, VoiceProvider } from "./voice.types";

/**
 * 可插拔云端 TTS 适配器。仅在显式配置 endpoint 后使用；
 * 服务端必须返回真实 audio/* 响应，或 JSON { audio_url }。
 */
export class HttpTTSProvider implements VoiceProvider {
  private readonly baseUrl: string;
  private audio: HTMLAudioElement | null = null;
  private objectUrl: string | null = null;
  private controller: AbortController | null = null;
  private currentReject: ((reason?: unknown) => void) | null = null;

  constructor(baseUrl: string, private readonly headers: Record<string, string> = {}) {
    this.baseUrl = baseUrl.replace(/\/+$/, "");
    if (!this.baseUrl) throw new Error("HttpTTSProvider 需要有效 endpoint");
  }

  async listVoices(): Promise<VoiceOption[]> {
    const response = await fetch(this.baseUrl + "/voices", { headers: this.headers });
    if (!response.ok) throw new Error("TTS 音色列表请求失败：" + response.status);
    const data = (await response.json()) as {
      voices?: Array<{ voice_id?: string; id?: string; name?: string; lang?: string }>;
    };
    return (data.voices ?? []).map((voice) => ({
      id: voice.voice_id ?? voice.id ?? "",
      name: voice.name ?? voice.voice_id ?? voice.id ?? "未知音色",
      lang: voice.lang ?? "zh-CN",
    })).filter((voice) => Boolean(voice.id));
  }

  async speak(segment: SpeechSegment, voiceId?: string | null): Promise<void> {
    this.stop();
    const controller = new AbortController();
    this.controller = controller;
    const response = await fetch(this.baseUrl + "/synthesize", {
      method: "POST",
      headers: { "Content-Type": "application/json", ...this.headers },
      signal: controller.signal,
      body: JSON.stringify({
        text: segment.text,
        voice_id: voiceId ?? null,
        segment_id: segment.segment_id,
        speaker_type: segment.speaker_type,
      }),
    });
    if (controller.signal.aborted) {
      throw new DOMException("TTS playback stopped", "AbortError");
    }
    if (!response.ok) throw new Error("TTS 合成请求失败：" + response.status);

    const contentType = response.headers.get("content-type") ?? "";
    let source: string;
    if (contentType.startsWith("audio/")) {
      this.objectUrl = URL.createObjectURL(await response.blob());
      source = this.objectUrl;
    } else {
      const data = (await response.json()) as { audio_url?: string };
      if (!data.audio_url) throw new Error("TTS 服务没有返回可播放的音频");
      source = data.audio_url;
    }

    const audio = new Audio(source);
    this.audio = audio;
    await new Promise<void>((resolve, reject) => {
      this.currentReject = reject;
      audio.onended = () => {
        this.currentReject = null;
        this.cleanup();
        resolve();
      };
      audio.onerror = () => {
        this.currentReject = null;
        this.cleanup();
        reject(new Error("云端 TTS 音频播放失败"));
      };
      void audio.play().catch((error: unknown) => {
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
      const error = typeof DOMException !== "undefined"
        ? new DOMException("TTS playback stopped", "AbortError")
        : Object.assign(new Error("TTS playback stopped"), { name: "AbortError" });
      reject(error);
    }
  }

  private cleanup(): void {
    if (this.audio) {
      this.audio.onended = null;
      this.audio.onerror = null;
    }
    this.audio = null;
    this.controller = null;
    if (this.objectUrl) {
      URL.revokeObjectURL(this.objectUrl);
      this.objectUrl = null;
    }
  }
}
