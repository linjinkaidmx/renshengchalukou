import { BrowserSpeechProvider } from "./BrowserSpeechProvider";
import { HttpTTSProvider } from "./HttpTTSProvider";
import type { VoiceProvider } from "./voice.types";

export function createVoiceProvider(): VoiceProvider {
  const endpoint = (
    (import.meta.env as Record<string, string | undefined> | undefined)?.VITE_TTS_ENDPOINT ?? ""
  ).trim();
  if (endpoint) {
    return new HttpTTSProvider(endpoint);
  }
  return new BrowserSpeechProvider();
}
