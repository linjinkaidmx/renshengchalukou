import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import type { Ledger, SpeechSegment, VisualScene } from "../types";
import type { VoiceProvider } from "../voice/voice.types";
import { DEFAULT_NARRATOR_VOICE_ID } from "../voice/voice.types";
import "./gal.css";

/**
 * Galgame 式阅读舞台：
 * 全屏背景（随场景淡入淡出）→ 左右贴边立绘（说话人高亮、其余压暗）
 * → 底部对话框（名字牌 + 台词/旁白）→ 点击屏幕任意处推进下一句。
 *
 * 与节点类型解耦：数据由父组件从 speech_segments / visual_plan.scenes /
 * visual.background+extra_backgrounds（下标一一对应）抽取后传入；
 * 回看等无视觉数据的场景传空数组，自动退回纯深色底 + 纯文字逐句。
 */

interface GalStageProps {
  stageKey: string;
  segments: SpeechSegment[];
  scenes: VisualScene[];
  bgUrls: string[];
  portraits: { character_id: string; url: string }[];
  ledger: Ledger | null;
  voiceProvider?: VoiceProvider | null;
  onProgress?: (index: number, total: number) => void;
  onDone?: () => void;
}

const TYPE_SPEEDS = [30, 12, 60] as const; // 中 / 快 / 慢，逐字间隔毫秒
const SPEED_LABELS = ["中速", "快速", "慢速"] as const;

export function GalStage({
  stageKey,
  segments,
  scenes,
  bgUrls,
  portraits,
  ledger,
  voiceProvider,
  onProgress,
  onDone,
}: GalStageProps) {
  const queue = useMemo<SpeechSegment[]>(
    () => segments.filter((seg) => seg.text.trim()).sort((a, b) => a.page_index - b.page_index || a.order - b.order),
    [segments],
  );

  const [idx, setIdx] = useState(0);
  const [chars, setChars] = useState(0);
  const [speedIdx, setSpeedIdx] = useState(0);
  const [auto, setAuto] = useState(false);
  const [voiceOn, setVoiceOn] = useState(false);
  const [collapsed, setCollapsed] = useState(false);

  const seg = queue[Math.min(idx, Math.max(0, queue.length - 1))];
  const text = seg?.text ?? "";
  const typing = chars < text.length;
  const done = !typing && idx >= queue.length - 1;

  // 换节点/换句时重置打字机进度
  useEffect(() => {
    setIdx(0);
    setChars(0);
  }, [stageKey]);
  useEffect(() => {
    setChars(0);
  }, [idx]);

  // 打字机
  useEffect(() => {
    if (!typing) return;
    const timer = window.setInterval(() => {
      setChars((c) => Math.min(c + 1, text.length));
    }, TYPE_SPEEDS[speedIdx]);
    return () => window.clearInterval(timer);
  }, [typing, text, speedIdx]);

  // 进度与完成回调
  const onProgressRef = useRef(onProgress);
  onProgressRef.current = onProgress;
  const onDoneRef = useRef(onDone);
  onDoneRef.current = onDone;
  useEffect(() => {
    onProgressRef.current?.(Math.min(idx, Math.max(0, queue.length - 1)), queue.length);
  }, [idx, queue.length]);
  useEffect(() => {
    if (done) onDoneRef.current?.();
  }, [done]);

  // 点击推进：打字中 → 立即补全；已完整 → 下一句
  const advance = useCallback(() => {
    if (typing) {
      setChars(text.length);
      return;
    }
    setIdx((i) => Math.min(i + 1, queue.length - 1));
  }, [typing, text.length, queue.length]);

  // 自动播放：本句打完停顿片刻自动下一句
  useEffect(() => {
    if (!auto || typing || idx >= queue.length - 1) return;
    const timer = window.setTimeout(() => setIdx((i) => i + 1), 1400);
    return () => window.clearTimeout(timer);
  }, [auto, typing, idx, queue.length]);

  // —— 背景：scenes 与背景资产按下标对应，按当前句所在页定位场景 ——
  const currentBg = useMemo(() => {
    const pageIdx = seg?.page_index ?? 0;
    for (let i = scenes.length - 1; i >= 0; i -= 1) {
      const range = scenes[i]?.page_range;
      if (Array.isArray(range) && range.length === 2 && pageIdx >= range[0] && pageIdx <= range[1]) {
        return { scene: scenes[i], url: bgUrls[i] ?? bgUrls[0] ?? null };
      }
    }
    return { scene: scenes[0] ?? null, url: bgUrls[0] ?? null };
  }, [seg?.page_index, scenes, bgUrls]);

  // —— 立绘：按首次出场顺序定左右站位，跨句不跳变 ——
  const portraitById = useMemo(() => new Map(portraits.map((p) => [p.character_id, p.url])), [portraits]);
  const slots = useMemo(() => {
    const order: string[] = [];
    for (const s of queue) {
      if (s.speaker_type === "character" && s.character_id && portraitById.has(s.character_id)) {
        if (!order.includes(s.character_id)) order.push(s.character_id);
      }
    }
    const map = new Map<string, "left" | "right">();
    order.slice(0, 2).forEach((cid, i) => map.set(cid, i === 0 ? "left" : "right"));
    return map;
  }, [queue, portraitById]);
  const speakerId = seg?.speaker_type === "character" ? seg.character_id : null;

  // —— 名字与语音 ——
  const nameFor = useCallback(
    (s: SpeechSegment | undefined): string | null => {
      if (!s || s.speaker_type !== "character" || !s.character_id) return null;
      const profile = ledger?.characterProfiles?.find((item) => item.characterId === s.character_id);
      if (profile?.name) return profile.name;
      const person = ledger?.persons?.find((item) => item.person_id === s.character_id);
      return person?.name ?? "？？？";
    },
    [ledger],
  );
  const voiceIdFor = useCallback(
    (s: SpeechSegment): string => {
      if (s.speaker_type !== "character" || !s.character_id) {
        return s.voice_id && s.voice_id !== DEFAULT_NARRATOR_VOICE_ID ? s.voice_id : DEFAULT_NARRATOR_VOICE_ID;
      }
      const profile = ledger?.characterProfiles?.find((item) => item.characterId === s.character_id);
      const profileVoice = (profile as unknown as { voiceId?: string } | undefined)?.voiceId;
      if (profileVoice) return profileVoice;
      const person = ledger?.persons?.find((item) => item.person_id === s.character_id);
      if (person?.voice_id) return person.voice_id;
      return s.voice_id ?? DEFAULT_NARRATOR_VOICE_ID;
    },
    [ledger],
  );

  // 逐句朗读：开启时每次换句朗读当前句
  useEffect(() => {
    if (!voiceOn || !voiceProvider || !seg) return;
    voiceProvider.stop();
    void voiceProvider.speak(seg, voiceIdFor(seg)).catch(() => {});
  }, [voiceOn, idx, voiceProvider, seg, voiceIdFor]);
  useEffect(() => () => voiceProvider?.stop(), [voiceProvider]);

  const speakerName = nameFor(seg);
  const isNarrator = !speakerName;
  const sceneLabel = currentBg.scene
    ? [currentBg.scene.place, currentBg.scene.time_of_day, currentBg.scene.weather].filter(Boolean).join(" · ")
    : "";

  if (!queue.length) return null;

  return (
    <section className="gal" aria-label="剧情舞台" onClick={advance}>
      <div className="gal-bg-stack" aria-hidden="true">
        {bgUrls.map((url, i) => (
          <div
            key={url}
            className={`gal-bg ${url === currentBg.url ? "is-current" : ""}`}
            style={{ backgroundImage: `url(${url})`, zIndex: 0 }}
          />
        ))}
        {!bgUrls.length && <div className="gal-bg is-current gal-bg-fallback" />}
      </div>

      <div className="gal-portraits" aria-hidden="true">
        {[...slots.entries()].map(([cid, slot]) => (
          <img
            key={cid}
            src={portraitById.get(cid)}
            alt=""
            className={`gal-portrait ${slot} ${speakerId && speakerId !== cid ? "is-dim" : ""}`}
          />
        ))}
      </div>

      <div className="gal-hud" onClick={(e) => e.stopPropagation()}>
        <span className="gal-progress">{done ? "本回合完" : `第 ${idx + 1}/${queue.length} 句`}</span>
        <button type="button" className={`gal-hud-btn ${auto ? "on" : ""}`} title="自动播放" onClick={() => setAuto((v) => !v)}>
          {auto ? "⏸ 自动" : "▶ 自动"}
        </button>
        <button
          type="button"
          className="gal-hud-btn"
          title="打字机速度"
          onClick={() => setSpeedIdx((v) => (v + 1) % TYPE_SPEEDS.length)}
        >
          {SPEED_LABELS[speedIdx]}
        </button>
        {voiceProvider && (
          <button type="button" className={`gal-hud-btn ${voiceOn ? "on" : ""}`} title="朗读本句" onClick={() => setVoiceOn((v) => !v)}>
            {voiceOn ? "🔊 朗读开" : "🔇 朗读关"}
          </button>
        )}
        <button type="button" className={`gal-hud-btn ${collapsed ? "on" : ""}`} title="收起/展开文字" onClick={() => setCollapsed((v) => !v)}>
          {collapsed ? "📖 展开文字" : "🖼 收起文字"}
        </button>
      </div>

      <div className={`gal-dialog ${collapsed ? "is-collapsed" : ""}`} onClick={(e) => e.stopPropagation()}>
        {speakerName && <div className="gal-dialog-name">{speakerName}</div>}
        <p className={`gal-dialog-text ${isNarrator ? "is-narrator" : ""}`}>
          {text.slice(0, chars)}
          {typing && <span className="gal-caret" />}
        </p>
        {!typing && !done && <span className="gal-next-hint" aria-hidden="true">▼</span>}
        {done && <span className="gal-next-hint is-end">本回合完</span>}
        {sceneLabel && <span className="gal-scene-label">{sceneLabel}</span>}
      </div>
    </section>
  );
}
