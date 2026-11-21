import type { SpeechSegment } from "../types";

export interface VoiceOption {
  id: string;
  name: string;
  lang: string;
  default?: boolean;
}

export interface VoiceProvider {
  listVoices(): Promise<VoiceOption[]>;
  speak(segment: SpeechSegment, voiceId?: string | null): Promise<void>;
  pause(): void;
  resume(): void;
  stop(): void;
}

/** ASR 扩展契约；本轮只定义接口，不接入录音与转写实现。 */
export interface VoiceInputProvider {
  transcribe(audio: Blob): Promise<string>;
}

export const DEFAULT_NARRATOR_VOICE_ID = "browser:default";
