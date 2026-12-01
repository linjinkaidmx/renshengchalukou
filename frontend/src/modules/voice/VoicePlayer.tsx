import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import type { Ledger, SpeechSegment } from "../../shared/types";
import { bgmDuck } from "../music/bgmPlayer";
import { createVoiceProvider } from "./voiceProviderFactory";
import {
  DEFAULT_NARRATOR_PREF_KEY,
  DEFAULT_NARRATOR_VOICE_ID,
  VOICE_AUTOPLAY_PREF_KEY,
  VOICE_RATE_PREF_KEY,
  type VoiceProvider,
} from "./voice.types";

interface VoicePlayerProps {
  segments?: SpeechSegment[];
  pageIndex: number;
  pageCount?: number;
  fallbackText: string;
  playbackKey: string;
  ledger?: Ledger | null;
  provider?: VoiceProvider;
  forceStopSignal?: number;
  autoPlayOnMount?: boolean;
  onPageComplete?: () => void;
}

type PlaybackStatus = "idle" | "playing" | "paused";

const RATE_OPTIONS = [0.85, 1, 1.25, 1.5] as const;

function isAbortError(error: unknown): boolean {
  return error instanceof Error && error.name === "AbortError";
}

function readStoredString(key: string): string | null {
  try {
    return typeof window !== "undefined" ? window.localStorage.getItem(key) : null;
  } catch {
    return null;
  }
}

function writeStoredString(key: string, value: string): void {
  try {
    if (typeof window !== "undefined") {
      window.localStorage.setItem(key, value);
    }
  } catch {
    // 隐私模式或受限存储下忽略持久化失败
  }
}

function readStoredRate(): number {
  const raw = readStoredString(VOICE_RATE_PREF_KEY);
  const parsed = raw ? Number(raw) : 1;
  return RATE_OPTIONS.includes(parsed as (typeof RATE_OPTIONS)[number]) ? parsed : 1;
}

export function VoicePlayer({
  segments = [],
  pageIndex,
  pageCount,
  fallbackText,
  playbackKey,
  ledger,
  provider: injectedProvider,
  forceStopSignal,
  autoPlayOnMount = false,
  onPageComplete,
}: VoicePlayerProps) {
  const provider = useMemo(
    () => injectedProvider ?? createVoiceProvider(),
    [injectedProvider],
  );
  const tokenRef = useRef(0);
  const prevForceStopRef = useRef(forceStopSignal ?? 0);
  const [status, setStatus] = useState<PlaybackStatus>("idle");
  // 配音压音乐（ducking）：人物开口说话时 BGM 自动压低，说完恢复——bgmPlayer 内部再静默吞错
  useEffect(() => {
    bgmDuck(status === "playing");
    return () => bgmDuck(false);
  }, [status]);
  const [error, setError] = useState<string | null>(null);
  const [activeSpeakerLabel, setActiveSpeakerLabel] = useState<string | null>(null);
  const [rate, setRate] = useState<number>(() => readStoredRate());
  const [autoPlay, setAutoPlay] = useState<boolean>(
    () => readStoredString(VOICE_AUTOPLAY_PREF_KEY) === "true",
  );

  const rateRef = useRef(rate);
  rateRef.current = rate;
  const autoPlayRef = useRef(autoPlay);
  autoPlayRef.current = autoPlay;
  const onPageCompleteRef = useRef(onPageComplete);
  onPageCompleteRef.current = onPageComplete;

  const pageSegments = useMemo(() => {
    const nonEmptySegments = segments.filter((segment) => segment.text.trim());
    const allZeroPage =
      nonEmptySegments.length > 0 && nonEmptySegments.every((segment) => segment.page_index === 0);
    const totalSegmentChars = nonEmptySegments.reduce((sum, item) => sum + item.text.trim().length, 0);
    const fallbackChars = fallbackText.trim().length;
    const isRepaginatedMismatch =
      Boolean(pageCount && pageCount > 1) &&
      allZeroPage &&
      pageIndex === 0 &&
      fallbackChars > 0 &&
      totalSegmentChars > fallbackChars * 1.35;

    const matched = isRepaginatedMismatch
      ? []
      : nonEmptySegments
          .filter((segment) => segment.page_index === pageIndex)
          .sort((a, b) => a.order - b.order);

    const base: SpeechSegment[] =
      matched.length > 0
        ? matched
        : fallbackText.trim()
          ? [{
              segment_id: playbackKey + ":narrator",
              page_index: pageIndex,
              order: 1,
              speaker_type: "narrator" as const,
              character_id: null,
              text: fallbackText,
            }]
          : [];

    return base;
  }, [segments, pageIndex, pageCount, fallbackText, playbackKey]);

  const getNarratorVoiceId = useCallback(() => {
    const saved = readStoredString(DEFAULT_NARRATOR_PREF_KEY)?.trim();
    return saved || DEFAULT_NARRATOR_VOICE_ID;
  }, []);

  const voiceIdFor = useCallback(
    (segment: SpeechSegment): string => {
      if (segment.voice_id && segment.voice_id !== DEFAULT_NARRATOR_VOICE_ID) {
        return segment.voice_id;
      }
      if (segment.speaker_type === "character" && segment.character_id) {
        const profile = ledger?.characterProfiles?.find(
          (item) => item.characterId === segment.character_id,
        );
        if (profile?.voiceId && profile.voiceId !== DEFAULT_NARRATOR_VOICE_ID) {
          return profile.voiceId;
        }
        const person = ledger?.persons?.find(
          (item) => item.person_id === segment.character_id,
        );
        if (person?.voice_id && person.voice_id !== DEFAULT_NARRATOR_VOICE_ID) {
          return person.voice_id;
        }
      }
      return getNarratorVoiceId();
    },
    [ledger, getNarratorVoiceId],
  );

  const speakerLabelFor = useCallback(
    (segment: SpeechSegment): string => {
      if (segment.speaker_type === "character") {
        if (segment.speaker_name === "你") return "你";
        const person = segment.character_id
          ? ledger?.persons?.find((item) => item.person_id === segment.character_id)
          : undefined;
        const role = (person?.role || "").trim().toLowerCase();
        if (role === "protagonist" || role === "主角") return "你";
        if (segment.speaker_name) return segment.speaker_name;
        if (segment.character_id) {
          const profile = ledger?.characterProfiles?.find(
            (item) => item.characterId === segment.character_id,
          );
          if (profile?.name) return profile.name;
          if (person?.name) return person.name;
        }
        return "人物";
      }
      return "旁白";
    },
    [ledger],
  );

  const speakWithCurrentRate = useCallback(
    (segment: SpeechSegment, voiceId: string) => {
      const currentRate = rateRef.current;
      return currentRate === 1
        ? provider.speak(segment, voiceId)
        : provider.speak(segment, voiceId, { rate: currentRate });
    },
    [provider],
  );

  const play = useCallback(async () => {
    if (pageSegments.length === 0) return;
    const token = ++tokenRef.current;
    setError(null);
    setStatus("playing");

    for (const segment of pageSegments) {
      if (token !== tokenRef.current) return;
      setActiveSpeakerLabel(speakerLabelFor(segment));
      const selectedVoiceId = voiceIdFor(segment);
      const narratorVoiceId = getNarratorVoiceId();
      try {
        await speakWithCurrentRate(segment, selectedVoiceId);
      } catch (playError) {
        if (token !== tokenRef.current) return;
        if (isAbortError(playError)) {
          setStatus("idle");
          setActiveSpeakerLabel(null);
          return;
        }
        // 指定音色异常时仅在非默认旁白音色时回退默认旁白重试一次。
        if (selectedVoiceId !== narratorVoiceId) {
          try {
            provider.stop();
            await speakWithCurrentRate(segment, narratorVoiceId);
            continue;
          } catch (fallbackError) {
            if (token !== tokenRef.current) return;
            if (isAbortError(fallbackError)) {
              setStatus("idle");
              setActiveSpeakerLabel(null);
              return;
            }
          }
        }
        setError("当前设备暂时无法播放语音，可以继续阅读故事。");
        provider.stop();
        setStatus("idle");
        setActiveSpeakerLabel(null);
        return;
      }
    }

    if (token === tokenRef.current) {
      setStatus("idle");
      setActiveSpeakerLabel(null);
      if (autoPlayRef.current && onPageCompleteRef.current) {
        onPageCompleteRef.current();
      }
    }
  }, [
    pageSegments,
    speakerLabelFor,
    voiceIdFor,
    getNarratorVoiceId,
    speakWithCurrentRate,
    provider,
  ]);

  useEffect(() => {
    setStatus("idle");
    setError(null);
    setActiveSpeakerLabel(null);
    return () => {
      tokenRef.current += 1;
      provider.stop();
    };
  }, [provider, playbackKey]);

  useEffect(() => {
    return () => {
      if (!injectedProvider) {
        provider.dispose?.();
      }
    };
  }, [injectedProvider, provider]);

  useEffect(() => {
    if (forceStopSignal !== undefined && forceStopSignal > prevForceStopRef.current) {
      prevForceStopRef.current = forceStopSignal;
      tokenRef.current += 1;
      provider.stop();
      setStatus("idle");
      setActiveSpeakerLabel(null);
    }
  }, [forceStopSignal, provider]);

  useEffect(() => {
    if (autoPlayOnMount && pageSegments.length > 0) {
      void play();
    }
    // 仅在切页挂载且需要自动续播时触发
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [autoPlayOnMount, playbackKey]);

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
    setActiveSpeakerLabel(null);
  };

  const changeRate = (nextRate: number) => {
    setRate(nextRate);
    writeStoredString(VOICE_RATE_PREF_KEY, String(nextRate));
  };

  const toggleAutoPlay = (checked: boolean) => {
    setAutoPlay(checked);
    writeStoredString(VOICE_AUTOPLAY_PREF_KEY, checked ? "true" : "false");
  };

  if (pageSegments.length === 0) return null;

  return (
    <div className="voice-player" data-playback-status={status} aria-label="故事语音播放器">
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
      <label className="voice-player-rate">
        <span>语速</span>
        <select
          aria-label="朗读语速"
          value={rate}
          onChange={(event) => changeRate(Number(event.target.value))}
        >
          {RATE_OPTIONS.map((item) => (
            <option key={item} value={item}>{item}x</option>
          ))}
        </select>
      </label>
      {onPageComplete ? (
        <label className="voice-player-autoplay">
          <input
            type="checkbox"
            checked={autoPlay}
            onChange={(event) => toggleAutoPlay(event.target.checked)}
          />
          <span>自动连播</span>
        </label>
      ) : null}
      <span className="voice-player-hint">
        {status === "playing"
          ? `正在朗读 · ${activeSpeakerLabel ?? "旁白"}`
          : status === "paused"
            ? `已暂停 · ${activeSpeakerLabel ?? "旁白"}`
            : "旁白与人物音色自动切换"}
      </span>
      {error ? <span className="voice-player-error" role="status">{error}</span> : null}
    </div>
  );
}
