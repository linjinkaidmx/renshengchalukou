import { BrowserSpeechProvider } from "./BrowserSpeechProvider";
import { HttpTTSProvider } from "./HttpTTSProvider";
import type { SpeechSegment } from "../../shared/types";
import type { VoiceOption, VoicePrewarmItem, VoiceProvider, VoiceSpeakOptions } from "./voice.types";

function isAutoplayBlocked(error: unknown): boolean {
  if (!(error instanceof Error)) return false;
  return (
    error.name === "NotAllowedError" ||
    /not allowed|user didn't interact|play\(\) failed/i.test(error.message)
  );
}

/**
 * 优先走同源后端云端 TTS（Breeze Blue / 智谱 GLM-TTS）；
 * 角色对白只调用已绑定音色所属的服务。
 */
class HybridVoiceProvider implements VoiceProvider {
  private readonly http: HttpTTSProvider;
  private readonly browser = new BrowserSpeechProvider();

  constructor(endpoint: string) {
    this.http = new HttpTTSProvider(endpoint, {}, { preferStream: true });
  }

  prefetch(
    segment: SpeechSegment,
    voiceId?: string | null,
    options?: VoiceSpeakOptions,
  ): void {
    if (voiceId?.startsWith("browser:")) return;
    this.http.prefetch(segment, voiceId, options);
  }

  prewarm(items: VoicePrewarmItem[]): void {
    this.http.prewarm(items.filter((item) => !item.voiceId?.startsWith("browser:")));
  }

  async listVoices(): Promise<VoiceOption[]> {
    try {
      const voices = await this.http.listVoices();
      if (voices.length) return voices;
    } catch {
      // 目录暂不可用时，仍可列出用户能手动选择的设备音色。
    }
    return this.browser.listVoices();
  }

  async speak(
    segment: SpeechSegment,
    voiceId?: string | null,
    options?: VoiceSpeakOptions,
  ): Promise<void> {
    if (segment.speaker_type === "character" || segment.beat_type === "dialogue") {
      if (!voiceId || voiceId === "browser:default" || voiceId.startsWith("auto:")) {
        throw new Error("这句对白没有绑定音色");
      }
      const provider = voiceId.startsWith("browser:") ? this.browser : this.http;
      return provider.speak(segment, voiceId, options);
    }
    try {
      return await this.http.speak(segment, voiceId, options);
    } catch (error) {
      if ((error instanceof Error && error.name === "AbortError") || isAutoplayBlocked(error)) throw error;
    }
    return this.browser.speak(segment, voiceId, options);
  }

  pause(): void {
    this.http.pause();
    this.browser.pause();
  }

  resume(): void {
    this.http.resume();
    this.browser.resume();
  }

  stop(): void {
    this.http.stop();
    this.browser.stop();
  }

  dispose(): void {
    this.http.dispose();
    this.browser.stop();
    (this.browser as VoiceProvider).dispose?.();
  }
}

export function createVoiceProvider(): VoiceProvider {
  const env = (import.meta.env as Record<string, string | undefined> | undefined) ?? {};
  const mode = (env.VITE_TTS_MODE ?? "").trim().toLowerCase();
  if (mode === "browser") {
    return new BrowserSpeechProvider();
  }
  const endpoint = (env.VITE_TTS_ENDPOINT ?? "").trim() || "/api/v2/tts";
  return new HybridVoiceProvider(endpoint);
}
