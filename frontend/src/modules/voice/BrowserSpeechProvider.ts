import type { SpeechSegment } from "../../shared/types";
import { voiceVolume } from "../music/audioLevels";
import { normalizeSpokenDoorplateNumbers } from "./spokenText";
import {
  DEFAULT_NARRATOR_VOICE_ID,
  type VoiceOption,
  type VoiceProvider,
  type VoiceSpeakOptions,
} from "./voice.types";

function createAbortError(message: string): Error {
  return typeof DOMException !== "undefined"
    ? new DOMException(message, "AbortError")
    : Object.assign(new Error(message), { name: "AbortError" });
}

export function splitIntoChunks(text: string, maxLen = 75): string[] {
  const cleaned = text.trim();
  if (!cleaned) return [];
  if (cleaned.length <= maxLen) return [cleaned];

  const sentencePieces = cleaned
    .split(/(?<=[。！？!?；;\n])/)
    .map((item) => item.trim())
    .filter(Boolean);

  const finePieces: string[] = [];
  for (const piece of sentencePieces) {
    if (piece.length <= maxLen) {
      finePieces.push(piece);
      continue;
    }
    const commaPieces = piece
      .split(/(?<=[，,])/)
      .map((item) => item.trim())
      .filter(Boolean);
    for (const sub of commaPieces) {
      if (sub.length <= maxLen) {
        finePieces.push(sub);
      } else {
        for (let idx = 0; idx < sub.length; idx += maxLen) {
          finePieces.push(sub.slice(idx, idx + maxLen));
        }
      }
    }
  }

  const merged: string[] = [];
  for (const piece of finePieces) {
    const prev = merged[merged.length - 1];
    if (prev && prev.length + piece.length <= maxLen) {
      merged[merged.length - 1] = `${prev}${piece}`;
    } else {
      merged.push(piece);
    }
  }
  return merged;
}

export function sortVoicesChineseFirst(voices: VoiceOption[]): VoiceOption[] {
  const zh: VoiceOption[] = [];
  const other: VoiceOption[] = [];
  for (const voice of voices) {
    if (voice.lang.toLowerCase().startsWith("zh")) {
      zh.push(voice);
    } else {
      other.push(voice);
    }
  }
  return [...zh, ...other];
}

export class BrowserSpeechProvider implements VoiceProvider {
  private readonly synthesis: SpeechSynthesis | null;
  private currentReject: ((reason?: unknown) => void) | null = null;
  private currentUtterance: SpeechSynthesisUtterance | null = null;
  private unsubscribeVolume: (() => void) | null = null;
  private playbackGeneration = 0;

  constructor(synthesis?: SpeechSynthesis | null) {
    this.synthesis =
      synthesis ??
      (typeof window !== "undefined" && "speechSynthesis" in window
        ? window.speechSynthesis
        : null);
  }

  async listVoices(): Promise<VoiceOption[]> {
    if (!this.synthesis) return [];
    let voices = this.synthesis.getVoices();
    if (voices.length === 0 && typeof window !== "undefined") {
      await new Promise<void>((resolve) => {
        let settled = false;
        const finish = () => {
          if (settled) return;
          settled = true;
          this.synthesis?.removeEventListener("voiceschanged", finish);
          resolve();
        };
        this.synthesis?.addEventListener("voiceschanged", finish, { once: true });
        window.setTimeout(finish, 500);
      });
      voices = this.synthesis.getVoices();
    }

    const mapped = voices.map((voice) => {
      const id = "browser:" + voice.voiceURI;
      return {
        id,
        name: voice.name,
        lang: voice.lang,
        default: voice.default,
      };
    });
    return sortVoicesChineseFirst(mapped);
  }

  async speak(
    segment: SpeechSegment,
    voiceId?: string | null,
    options?: VoiceSpeakOptions,
  ): Promise<void> {
    if (!this.synthesis || typeof SpeechSynthesisUtterance === "undefined") {
      throw new Error("当前浏览器不支持语音合成");
    }
    const chunks = splitIntoChunks(normalizeSpokenDoorplateNumbers(segment.text));
    if (chunks.length === 0) return;

    if (
      this.currentReject ||
      Boolean(this.synthesis.speaking || this.synthesis.pending)
    ) {
      this.stop();
    }
    const generation = this.playbackGeneration;
    let available = this.synthesis.getVoices();
    if (available.length === 0) {
      await this.listVoices();
      available = this.synthesis.getVoices();
    }
    if (generation !== this.playbackGeneration) {
      throw createAbortError("语音播放已停止");
    }

    // VoicePlayer 与 VoiceSelector 各自持有 Provider 实例；按持久化 voiceURI
    // 在当前播放实例的设备音色列表中解析，不能依赖另一个实例的内存 Map。
    const requested = voiceId && voiceId !== DEFAULT_NARRATOR_VOICE_ID
      ? available.find((voice) => "browser:" + voice.voiceURI === voiceId)
      : undefined;
    if ((segment.speaker_type === "character" || segment.beat_type === "dialogue") && !requested) {
      throw new Error("当前设备没有这个角色绑定的音色");
    }
    const chineseDefault =
      available.find((voice) => voice.lang.toLowerCase().startsWith("zh") && voice.default) ??
      available.find((voice) => voice.lang.toLowerCase().startsWith("zh")) ??
      available.find((voice) => voice.default) ??
      available[0];
    const selected = requested ?? chineseDefault;
    const rawRate = options?.rate ?? 1;
    const rate = Number.isFinite(rawRate) ? Math.min(2, Math.max(0.5, rawRate)) : 1;

    for (const chunk of chunks) {
      if (generation !== this.playbackGeneration) {
        throw createAbortError("语音播放已停止");
      }
      const utterance = new SpeechSynthesisUtterance(chunk);
      utterance.lang = selected?.lang || "zh-CN";
      utterance.rate = rate;
      utterance.pitch = 1;
      // 系统朗读引擎在 speak 时读取音量，每个新语段使用滑杆的最新值。
      utterance.volume = voiceVolume.get() / 100;
      if (selected) utterance.voice = selected;

      await new Promise<void>((resolve, reject) => {
        this.currentUtterance = utterance;
        this.currentReject = reject;
        this.unsubscribeVolume = voiceVolume.subscribe(() => {
          if (voiceVolume.get() !== 0 || this.currentUtterance !== utterance) return;
          // 系统朗读不能可靠地改变半句的响度。拉到零时立即结束本段，避免继续出声。
          utterance.onend = utterance.onerror = null;
          this.clearUtterance(utterance);
          this.synthesis?.cancel();
          resolve();
        });
        utterance.onend = () => {
          this.clearUtterance(utterance);
          resolve();
        };
        utterance.onerror = (event) => {
          this.clearUtterance(utterance);
          if (event.error === "canceled" || event.error === "interrupted") {
            reject(createAbortError("语音播放已停止"));
            return;
          }
          reject(new Error("浏览器语音播放失败：" + (event.error || "unknown")));
        };
        try {
          this.synthesis?.speak(utterance);
        } catch (error) {
          this.clearUtterance(utterance);
          reject(error);
        }
      });
    }
  }

  private clearUtterance(utterance: SpeechSynthesisUtterance): void {
    if (this.currentUtterance !== utterance) return;
    this.unsubscribeVolume?.();
    this.unsubscribeVolume = null;
    this.currentUtterance = null;
    this.currentReject = null;
  }

  pause(): void {
    this.synthesis?.pause();
  }

  resume(): void {
    this.synthesis?.resume();
  }

  stop(): void {
    this.playbackGeneration += 1;
    const reject = this.currentReject;
    this.currentReject = null;
    if (this.currentUtterance) {
      this.currentUtterance.onend = null;
      this.currentUtterance.onerror = null;
      this.clearUtterance(this.currentUtterance);
    }
    this.synthesis?.cancel();
    if (reject) {
      reject(createAbortError("语音播放已停止"));
    }
  }
}
