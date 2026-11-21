import type { SpeechSegment } from "../types";
import {
  DEFAULT_NARRATOR_VOICE_ID,
  type VoiceOption,
  type VoiceProvider,
} from "./voice.types";

export class BrowserSpeechProvider implements VoiceProvider {
  private readonly synthesis: SpeechSynthesis | null;
  private readonly voicesById = new Map<string, SpeechSynthesisVoice>();
  private currentReject: ((reason?: unknown) => void) | null = null;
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

    this.voicesById.clear();
    return voices.map((voice) => {
      const id = "browser:" + voice.voiceURI;
      this.voicesById.set(id, voice);
      return {
        id,
        name: voice.name,
        lang: voice.lang,
        default: voice.default,
      };
    });
  }

  async speak(segment: SpeechSegment, voiceId?: string | null): Promise<void> {
    if (!this.synthesis || typeof SpeechSynthesisUtterance === "undefined") {
      throw new Error("当前浏览器不支持语音合成");
    }
    if (!segment.text.trim()) return;

    this.stop();
    const generation = this.playbackGeneration;
    let available = this.synthesis.getVoices();
    if (available.length === 0) {
      await this.listVoices();
      available = this.synthesis.getVoices();
    }
    if (generation !== this.playbackGeneration) {
      throw new DOMException("语音播放已停止", "AbortError");
    }

    // VoicePlayer 与 VoiceSelector 各自持有 Provider 实例；按持久化 voiceURI
    // 在当前播放实例的设备音色列表中解析，不能依赖另一个实例的内存 Map。
    const requested = voiceId && voiceId !== DEFAULT_NARRATOR_VOICE_ID
      ? this.voicesById.get(voiceId) ?? available.find((voice) => "browser:" + voice.voiceURI === voiceId)
      : undefined;
    const chineseDefault =
      available.find((voice) => voice.lang.toLowerCase().startsWith("zh") && voice.default) ??
      available.find((voice) => voice.lang.toLowerCase().startsWith("zh")) ??
      available.find((voice) => voice.default) ??
      available[0];
    const selected = requested ?? chineseDefault;
    const utterance = new SpeechSynthesisUtterance(segment.text);
    utterance.lang = selected?.lang || "zh-CN";
    utterance.rate = 1;
    utterance.pitch = 1;
    if (selected) utterance.voice = selected;

    await new Promise<void>((resolve, reject) => {
      this.currentReject = reject;
      utterance.onend = () => {
        this.currentReject = null;
        resolve();
      };
      utterance.onerror = (event) => {
        this.currentReject = null;
        reject(new Error("浏览器语音播放失败：" + (event.error || "unknown")));
      };
      this.synthesis?.speak(utterance);
    });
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
    this.synthesis?.cancel();
    if (reject) {
      const error =
        typeof DOMException !== "undefined"
          ? new DOMException("语音播放已停止", "AbortError")
          : Object.assign(new Error("语音播放已停止"), { name: "AbortError" });
      reject(error);
    }
  }
}
