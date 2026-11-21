import { useEffect, useMemo, useState } from "react";
import type { CharacterProfile } from "../types";
import { v2Api } from "../api";
import { BrowserSpeechProvider } from "./BrowserSpeechProvider";
import { DEFAULT_NARRATOR_VOICE_ID, type VoiceOption } from "./voice.types";

interface VoiceSelectorProps {
  runId: string;
  character: CharacterProfile;
  onUpdated: (profile: CharacterProfile) => void;
}

export function VoiceSelector({ runId, character, onUpdated }: VoiceSelectorProps) {
  const provider = useMemo(() => new BrowserSpeechProvider(), []);
  const [voices, setVoices] = useState<VoiceOption[]>([]);
  const [selected, setSelected] = useState(character.voiceId ?? DEFAULT_NARRATOR_VOICE_ID);
  const [loading, setLoading] = useState(true);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    let alive = true;
    void provider.listVoices().then((items) => {
      if (alive) setVoices(items);
    }).catch(() => {
      if (alive) setVoices([]);
    }).finally(() => {
      if (alive) setLoading(false);
    });
    return () => { alive = false; };
  }, [provider]);

  const update = async (voiceId: string) => {
    setSelected(voiceId);
    setSaving(true);
    setError(null);
    try {
      const response = await v2Api.updateCharacterVoice(runId, character.characterId, voiceId);
      onUpdated(response.character_profile);
    } catch (updateError) {
      setError(updateError instanceof Error ? updateError.message : "人物音色保存失败");
      setSelected(character.voiceId ?? DEFAULT_NARRATOR_VOICE_ID);
    } finally {
      setSaving(false);
    }
  };

  return (
    <label className="voice-selector">
      <span>人物音色</span>
      <select
        value={selected}
        disabled={loading || saving}
        onChange={(event) => void update(event.target.value)}
      >
        <option value={DEFAULT_NARRATOR_VOICE_ID}>跟随默认旁白</option>
        {voices.map((voice) => (
          <option value={voice.id} key={voice.id}>
            {voice.name} · {voice.lang}
          </option>
        ))}
      </select>
      {loading ? <small>正在读取浏览器音色…</small> : null}
      {!loading && voices.length === 0 ? <small>本设备未列出可选音色，播放时自动回退默认音色。</small> : null}
      {saving ? <small>正在保存…</small> : null}
      {error ? <small className="voice-selector-error">{error}</small> : null}
    </label>
  );
}
