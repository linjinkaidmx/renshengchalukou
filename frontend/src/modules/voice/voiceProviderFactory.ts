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
 * 后端未启用 TTS 或请求不可用时自动平滑回退到浏览器自带语音合成，不影响剧情体验。
 */
class HybridVoiceProvider implements VoiceProvider {
  private readonly http: HttpTTSProvider;
  private readonly browser = new BrowserSpeechProvider();
  private cloudUnavailable = false;

  constructor(endpoint: string) {
    this.http = new HttpTTSProvider(endpoint, {}, { preferStream: true });
  }

  prefetch(
    segment: SpeechSegment,
    voiceId?: string | null,
    options?: VoiceSpeakOptions,
  ): void {
    if (this.cloudUnavailable) return;
    this.http.prefetch(segment, voiceId, options);
  }

  prewarm(items: VoicePrewarmItem[]): void {
    if (this.cloudUnavailable) return;
    this.http.prewarm(items);
  }

  async listVoices(): Promise<VoiceOption[]> {
    if (!this.cloudUnavailable) {
      try {
        const cloudVoices = await this.http.listVoices();
        if (cloudVoices.length > 0) {
          return cloudVoices;
        }
        this.cloudUnavailable = true;
      } catch {
        // 云端目录不可用时回退设备音色列表
      }
    }
    return this.browser.listVoices();
  }

  async speak(
    segment: SpeechSegment,
    voiceId?: string | null,
    options?: VoiceSpeakOptions,
  ): Promise<void> {
    if (!this.cloudUnavailable) {
      try {
        await this.http.speak(segment, voiceId, options);
        return;
      } catch (error) {
        if (error instanceof Error && error.name === "AbortError") {
          throw error;
        }
        if (isAutoplayBlocked(error)) {
          throw error;
        }
        if (error instanceof Error && /503/.test(error.message)) {
          this.cloudUnavailable = true;
        }
      }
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
