import { useEffect, useMemo, useRef, useState } from "react";
import type { CharacterProfile } from "../../shared/types";
import { v2Api } from "../../shared/api";
import { createVoiceProvider } from "./voiceProviderFactory";
import {
  DEFAULT_NARRATOR_PREF_KEY,
  DEFAULT_NARRATOR_VOICE_ID,
  type VoiceOption,
  type VoiceProvider,
} from "./voice.types";

interface VoiceSelectorProps {
  runId: string;
  character: CharacterProfile;
  provider?: VoiceProvider;
  onUpdated: (profile: CharacterProfile) => void;
}

interface NarratorVoiceSelectorProps {
  provider?: VoiceProvider;
}

interface VoicePickerFieldProps {
  label: string;
  selected: string;
  voices: VoiceOption[];
  loading: boolean;
  saving?: boolean;
  error: string | null;
  previewText: string;
  previewSegmentId: string;
  speakerType: "narrator" | "character";
  characterId: string | null;
  provider: VoiceProvider;
  defaultOptionLabel: string;
  onSelect: (voiceId: string) => void | Promise<void>;
}

function VoicePickerField({
  label,
  selected,
  voices,
  loading,
  saving = false,
  error,
  previewText,
  previewSegmentId,
  speakerType,
  characterId,
  provider,
  defaultOptionLabel,
  onSelect,
}: VoicePickerFieldProps) {
  const [previewing, setPreviewing] = useState(false);
  const [previewError, setPreviewError] = useState<string | null>(null);
  const previewTokenRef = useRef(0);

  useEffect(() => {
    return () => {
      previewTokenRef.current += 1;
      provider.stop();
    };
  }, [provider]);

  const zhVoices = useMemo(
    () => voices.filter((voice) => voice.lang.toLowerCase().startsWith("zh")),
    [voices],
  );
  const otherVoices = useMemo(
    () => voices.filter((voice) => !voice.lang.toLowerCase().startsWith("zh")),
    [voices],
  );
  const isUnlistedVoice =
    selected !== DEFAULT_NARRATOR_VOICE_ID &&
    !voices.some((voice) => voice.id === selected);

  const togglePreview = async () => {
    if (previewing) {
      previewTokenRef.current += 1;
      provider.stop();
      setPreviewing(false);
      return;
    }
    const token = ++previewTokenRef.current;
    setPreviewError(null);
    setPreviewing(true);
    try {
      await provider.speak(
        {
          segment_id: previewSegmentId,
          page_index: 0,
          order: 1,
          speaker_type: speakerType,
          character_id: characterId,
          text: previewText,
        },
        selected,
      );
    } catch (err) {
      if (token !== previewTokenRef.current) return;
      if (err instanceof Error && err.name === "AbortError") return;
      setPreviewError("当前设备无法试听该音色，实际播放时将自动回退默认音色。");
    } finally {
      if (token === previewTokenRef.current) {
        setPreviewing(false);
      }
    }
  };

  return (
    <div className="voice-selector">
      <span>{label}</span>
      <div className="voice-selector-controls">
        <select
          aria-label={label}
          value={selected}
          disabled={loading || saving}
          onChange={(event) => void onSelect(event.target.value)}
        >
          <option value={DEFAULT_NARRATOR_VOICE_ID}>{defaultOptionLabel}</option>
          {isUnlistedVoice ? (
            <option value={selected}>其他设备已绑定音色（当前设备将回退默认）</option>
          ) : null}
          {zhVoices.length > 0 ? (
            <optgroup label="中文音色">
              {zhVoices.map((voice) => (
                <option value={voice.id} key={voice.id}>
                  {voice.name} · {voice.lang}
                </option>
              ))}
            </optgroup>
          ) : null}
          {otherVoices.length > 0 ? (
            <optgroup label="其他音色">
              {otherVoices.map((voice) => (
                <option value={voice.id} key={voice.id}>
                  {voice.name} · {voice.lang}
                </option>
              ))}
            </optgroup>
          ) : null}
        </select>
        <button
          type="button"
          className="voice-preview-btn"
          disabled={loading}
          onClick={() => void togglePreview()}
        >
          {previewing ? "停止" : "试听"}
        </button>
      </div>
      {loading ? <small>正在读取设备音色…</small> : null}
      {!loading && voices.length === 0 ? <small>本设备未列出可选音色，播放时自动回退默认音色。</small> : null}
      {saving ? <small>正在保存…</small> : null}
      {error ? <small className="voice-selector-error">{error}</small> : null}
      {previewError ? <small className="voice-selector-error">{previewError}</small> : null}
    </div>
  );
}

function useAvailableVoices(provider: VoiceProvider) {
  const [voices, setVoices] = useState<VoiceOption[]>([]);
  const [loading, setLoading] = useState(true);

  useEffect(() => {
    let alive = true;
    void provider
      .listVoices()
      .then((items) => {
        if (alive) setVoices(items);
      })
      .catch(() => {
        if (alive) setVoices([]);
      })
      .finally(() => {
        if (alive) setLoading(false);
      });
    return () => {
      alive = false;
    };
  }, [provider]);

  return { voices, loading };
}

export function VoiceSelector({
  runId,
  character,
  provider: injectedProvider,
  onUpdated,
}: VoiceSelectorProps) {
  const provider = useMemo(
    () => injectedProvider ?? createVoiceProvider(),
    [injectedProvider],
  );
  const { voices, loading } = useAvailableVoices(provider);
  const [pendingVoiceId, setPendingVoiceId] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const selected = pendingVoiceId ?? character.voiceId ?? DEFAULT_NARRATOR_VOICE_ID;

  const update = async (voiceId: string) => {
    setPendingVoiceId(voiceId);
    setSaving(true);
    setError(null);
    try {
      const response = await v2Api.updateCharacterVoice(runId, character.characterId, voiceId);
      onUpdated(response.character_profile);
    } catch (updateError) {
      setError(updateError instanceof Error ? updateError.message : "人物音色保存失败");
    } finally {
      setPendingVoiceId(null);
      setSaving(false);
    }
  };

  return (
    <VoicePickerField
      label="人物音色"
      selected={selected}
      voices={voices}
      loading={loading}
      saving={saving}
      error={error}
      previewText={`你好，我是${character.name}，接下来的路我陪你一起看。`}
      previewSegmentId={`preview:${character.characterId}`}
      speakerType="character"
      characterId={character.characterId}
      provider={provider}
      defaultOptionLabel="默认音色（按性别自动分配）"
      onSelect={update}
    />
  );
}

export function NarratorVoiceSelector({
  provider: injectedProvider,
}: NarratorVoiceSelectorProps) {
  const provider = useMemo(
    () => injectedProvider ?? createVoiceProvider(),
    [injectedProvider],
  );
  const { voices, loading } = useAvailableVoices(provider);
  const [selected, setSelected] = useState<string>(() => {
    try {
      return (
        (typeof window !== "undefined" &&
          window.localStorage.getItem(DEFAULT_NARRATOR_PREF_KEY)) ||
        DEFAULT_NARRATOR_VOICE_ID
      );
    } catch {
      return DEFAULT_NARRATOR_VOICE_ID;
    }
  });

  const update = (voiceId: string) => {
    setSelected(voiceId);
    try {
      if (typeof window !== "undefined") {
        window.localStorage.setItem(DEFAULT_NARRATOR_PREF_KEY, voiceId);
      }
    } catch {
      // 忽略受限存储写入失败
    }
  };

  return (
    <VoicePickerField
      label="默认旁白音色"
      selected={selected}
      voices={voices}
      loading={loading}
      error={null}
      previewText="夜色降临，这段人生岔路口的故事正等着你做出选择。"
      previewSegmentId="preview:narrator"
      speakerType="narrator"
      characterId={null}
      provider={provider}
      defaultOptionLabel="设备默认中文音色"
      onSelect={update}
    />
  );
}
