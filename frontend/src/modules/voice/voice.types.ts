import type { SpeechSegment } from "../../shared/types";

export interface VoiceOption {
  id: string;
  name: string;
  lang: string;
  default?: boolean;
}

export interface CharacterVoicePersona {
  name?: string;
  role?: string;
  gender?: string;
  age?: string;
  identity?: string;
  background?: string;
  traits?: string[];
  temperament?: string[];
  features?: string[];
  relationships?: string[];
  user_description?: string;
}

export interface VoiceSpeakOptions {
  buffered?: boolean;
  rate?: number;
  persona?: CharacterVoicePersona | null;
  stageCue?: string | null;
  instructions?: string | null;
  gender?: string | null;
  age?: string | null;
  priority?: "high" | "low";
}

export interface VoicePrewarmItem {
  segment: SpeechSegment;
  voiceId?: string | null;
  options?: VoiceSpeakOptions;
}

export interface VoiceProvider {
  listVoices(): Promise<VoiceOption[]>;
  speak(segment: SpeechSegment, voiceId?: string | null, options?: VoiceSpeakOptions): Promise<void>;
  prefetch?(segment: SpeechSegment, voiceId?: string | null, options?: VoiceSpeakOptions): void;
  prewarm?(items: VoicePrewarmItem[]): void;
  pause(): void;
  resume(): void;
  stop(): void;
  dispose?(): void;
}

/** ASR 扩展契约；本轮只定义接口，不接入录音与转写实现。 */
export interface VoiceInputProvider {
  transcribe(audio: Blob): Promise<string>;
}

export const DEFAULT_NARRATOR_VOICE_ID = "browser:default";
export const DEFAULT_NARRATOR_PREF_KEY = "lks-v2-narrator-voice";
export const VOICE_RATE_PREF_KEY = "lks-v2-voice-rate";
export const VOICE_AUTOPLAY_PREF_KEY = "lks-v2-voice-autoplay";
