import { useEffect, useMemo, useRef, useState } from "react";
import type { Ledger, SpeechSegment } from "../types";
import { BrowserSpeechProvider } from "./BrowserSpeechProvider";
import {
  DEFAULT_NARRATOR_VOICE_ID,
  type VoiceProvider,
} from "./voice.types";

interface VoicePlayerProps {
  segments?: SpeechSegment[];
  pageIndex: number;
  fallbackText: string;
  playbackKey: string;
  ledger?: Ledger | null;
  provider?: VoiceProvider;
}

type PlaybackStatus = "idle" | "playing" | "paused";

function isAbortError(error: unknown): boolean {
  return error instanceof Error && error.name === "AbortError";
}

export function VoicePlayer({
  segments = [],
  pageIndex,
  fallbackText,
  playbackKey,
  ledger,
  provider: injectedProvider,
}: VoicePlayerProps) {
  const provider = useMemo(
    () => injectedProvider ?? new BrowserSpeechProvider(),
    [injectedProvider],
  );
  const tokenRef = useRef(0);
  const [status, setStatus] = useState<PlaybackStatus>("idle");
  const [error, setError] = useState<string | null>(null);

  const pageSegments = useMemo(() => {
    const matched = segments
      .filter((segment) => segment.page_index === pageIndex && segment.text.trim())
      .sort((a, b) => a.order - b.order);
    if (matched.length > 0) return matched;
    if (!fallbackText.trim()) return [];
    return [{
      segment_id: playbackKey + ":narrator",
      page_index: pageIndex,
      order: 1,
      speaker_type: "narrator" as const,
      character_id: null,
      text: fallbackText,
    }];
  }, [segments, pageIndex, fallbackText, playbackKey]);

  useEffect(() => {
    return () => {
      tokenRef.current += 1;
      provider.stop();
    };
  }, [provider, playbackKey]);

  const voiceIdFor = (segment: SpeechSegment): string => {
    if (segment.voice_id) return segment.voice_id;
    if (segment.speaker_type === "character" && segment.character_id) {
      const profile = ledger?.characterProfiles?.find(
        (item) => item.characterId === segment.character_id,
      );
      if (profile?.voiceId) return profile.voiceId;
    }
    return DEFAULT_NARRATOR_VOICE_ID;
  };

  const play = async () => {
    if (pageSegments.length === 0) return;
    const token = ++tokenRef.current;
    setError(null);
    setStatus("playing");

    for (const segment of pageSegments) {
      if (token !== tokenRef.current) return;
      const selectedVoiceId = voiceIdFor(segment);
      try {
        await provider.speak(segment, selectedVoiceId);
      } catch (playError) {
        if (token !== tokenRef.current || isAbortError(playError)) return;
        // 指定音色异常时重试默认旁白音色；默认音色也失败则只提示，不阻塞阅读。
        try {
          provider.stop();
          await provider.speak(segment, DEFAULT_NARRATOR_VOICE_ID);
        } catch (fallbackError) {
          if (token !== tokenRef.current || isAbortError(fallbackError)) return;
          setError("当前设备暂时无法播放语音，可以继续阅读故事。");
          provider.stop();
          setStatus("idle");
          return;
        }
      }
    }

    if (token === tokenRef.current) setStatus("idle");
  };

  const pause = () => {
    provider.pause();
    setStatus("paused");
  };

  const resume = () => {
    provider.resume();
    setStatus("playing");
  };

  const stop = () => {
    tokenRef.current += 1;
    provider.stop();
    setStatus("idle");
  };

  if (pageSegments.length === 0) return null;

  return (
    <div className="voice-player" aria-label="故事语音播放器">
      <span className="voice-player-label">朗读本页</span>
      <div className="voice-player-actions">
        {status === "playing" ? (
          <button type="button" onClick={pause}>暂停</button>
        ) : status === "paused" ? (
          <button type="button" onClick={resume}>继续</button>
        ) : (
          <button type="button" onClick={() => void play()}>播放</button>
        )}
        <button type="button" className="voice-stop" onClick={stop} disabled={status === "idle"}>
          停止
        </button>
      </div>
      <span className="voice-player-hint">
        {status === "playing" ? "正在播放" : status === "paused" ? "已暂停" : "旁白与人物音色自动切换"}
      </span>
      {error ? <span className="voice-player-error" role="status">{error}</span> : null}
    </div>
  );
}
