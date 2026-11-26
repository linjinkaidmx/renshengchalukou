import { useCallback, useEffect, useMemo, useRef, useState, type ReactNode } from "react";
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
  persistKey?: string;
  segments: SpeechSegment[];
  scenes: VisualScene[];
  bgUrls: string[];
  portraits: { character_id: string; url: string }[];
  ledger: Ledger | null;
  voiceProvider?: VoiceProvider | null;
  choicesOverlay?: ReactNode;
  loadingMessage?: string | null;
  onProgress?: (index: number, total: number) => void;
  onDone?: () => void;
}

const TYPE_SPEEDS = [30, 12, 60] as const; // 中 / 快 / 慢，逐字间隔毫秒
const SPEED_LABELS = ["中速", "快速", "慢速"] as const;
const GAL_SEGMENT_MAX_CHARS = 78;

function packUnits(units: string[], maxChars: number): string[] {
  const out: string[] = [];
  let current = "";
  for (const raw of units) {
    const unit = raw.trim();
    if (!unit) continue;
    if (!current) {
      current = unit;
    } else if (current.length + unit.length <= maxChars) {
      current += unit;
    } else {
      out.push(current);
      current = unit;
    }
  }
  if (current) out.push(current);
  return out;
}

/** 将过长的单段对话按自然段、句末标点与逗号切分为适合 Gal 对话框阅读的短块。 */
function splitGalText(raw: string, maxChars = GAL_SEGMENT_MAX_CHARS): string[] {
  const normalized = raw.trim();
  if (!normalized) return [];
  if (normalized.length <= maxChars && !normalized.includes("\n")) return [normalized];

  const chunks: string[] = [];
  for (const para of normalized.split(/\n+/)) {
    const trimmedPara = para.trim();
    if (!trimmedPara) continue;
    const sentences =
      trimmedPara.match(/[^。！？!?…]+(?:[。！？!?…]+[”’」』】）)]*|$)/gu) ?? [trimmedPara];
    const fineUnits: string[] = [];
    for (const sentence of sentences) {
      const s = sentence.trim();
      if (!s) continue;
      if (s.length <= maxChars) {
        fineUnits.push(s);
        continue;
      }
      const clauses = s.match(/[^，；,;、]+(?:[，；,;、]+[”’」』】）)]*|$)/gu) ?? [s];
      for (const clause of clauses) {
        const c = clause.trim();
        if (!c) continue;
        if (c.length <= maxChars) {
          fineUnits.push(c);
        } else {
          for (let offset = 0; offset < c.length; offset += maxChars) {
            fineUnits.push(c.slice(offset, offset + maxChars));
          }
        }
      }
    }
    chunks.push(...packUnits(fineUnits, maxChars));
  }
  return chunks.length ? chunks : [normalized];
}

function readGalProgress(key?: string): { idx: number; done: boolean } | null {
  if (!key) return null;
  try {
    const raw = window.sessionStorage.getItem(key);
    if (!raw) return null;
    const parsed = JSON.parse(raw) as { idx?: unknown; done?: unknown };
    if (typeof parsed.idx === "number" && Number.isInteger(parsed.idx) && parsed.idx >= 0) {
      return { idx: parsed.idx, done: Boolean(parsed.done) };
    }
  } catch {
    // ignore storage access errors
  }
  return null;
}

function writeGalProgress(key: string | undefined, idx: number, done: boolean): void {
  if (!key) return;
  try {
    window.sessionStorage.setItem(key, JSON.stringify({ idx, done }));
  } catch {
    // ignore storage access errors
  }
}

function buildInitialCursor(
  stageKey: string,
  persistKey: string | undefined,
  queue: SpeechSegment[],
): { key: string; idx: number; chars: number } {
  const saved = readGalProgress(persistKey);
  if (saved && queue.length > 0 && (saved.idx > 0 || saved.done)) {
    const clampedIdx = Math.min(saved.idx, queue.length - 1);
    return {
      key: stageKey,
      idx: clampedIdx,
      chars: queue[clampedIdx]?.text.length ?? 0,
    };
  }
  return { key: stageKey, idx: 0, chars: 0 };
}

export function GalStage({
  stageKey,
  persistKey,
  segments,
  scenes,
  bgUrls,
  portraits,
  ledger,
  voiceProvider,
  choicesOverlay,
  loadingMessage,
  onProgress,
  onDone,
}: GalStageProps) {
  const queue = useMemo<SpeechSegment[]>(() => {
    const sorted = segments
      .filter((seg) => seg.text.trim())
      .sort((a, b) => a.page_index - b.page_index || a.order - b.order);
    const expanded: SpeechSegment[] = [];
    for (const seg of sorted) {
      const parts = splitGalText(seg.text);
      if (parts.length <= 1) {
        expanded.push(seg);
      } else {
        parts.forEach((part, partIdx) => {
          expanded.push({
            ...seg,
            segment_id: `${seg.segment_id}#${partIdx}`,
            text: part,
          });
        });
      }
    }
    return expanded;
  }, [segments]);

  const [cursor, setCursor] = useState<{ key: string; idx: number; chars: number }>(() =>
    buildInitialCursor(stageKey, persistKey, queue),
  );
  const [speedIdx, setSpeedIdx] = useState(0);
  const [auto, setAuto] = useState(false);
  const [voiceOn, setVoiceOn] = useState(false);
  const [collapsed, setCollapsed] = useState(false);

  const effectiveCursor =
    cursor.key === stageKey ? cursor : buildInitialCursor(stageKey, persistKey, queue);
  const idx = Math.min(effectiveCursor.idx, Math.max(0, queue.length - 1));
  const chars = effectiveCursor.chars;

  const seg = queue[idx];
  const text = seg?.text ?? "";
  const typing = chars < text.length;
  const done = !typing && idx >= queue.length - 1;

  // 打字机
  useEffect(() => {
    if (!typing) return;
    const timer = window.setInterval(() => {
      setCursor((prev) => {
        const base =
          prev.key === stageKey ? prev : buildInitialCursor(stageKey, persistKey, queue);
        const safeIdx = Math.min(base.idx, Math.max(0, queue.length - 1));
        const curText = queue[safeIdx]?.text ?? "";
        return { key: stageKey, idx: safeIdx, chars: Math.min(base.chars + 1, curText.length) };
      });
    }, TYPE_SPEEDS[speedIdx]);
    return () => window.clearInterval(timer);
  }, [typing, speedIdx, stageKey, persistKey, queue]);

  // 持久化当前句进度（切去分支地图/故事账本后回来续看）
  useEffect(() => {
    if (queue.length > 0 && (idx > 0 || done)) {
      writeGalProgress(persistKey, idx, done);
    }
  }, [persistKey, idx, done, queue.length]);

  // 进度与完成回调
  const onProgressRef = useRef(onProgress);
  onProgressRef.current = onProgress;
  const onDoneRef = useRef(onDone);
  onDoneRef.current = onDone;
  useEffect(() => {
    onProgressRef.current?.(idx, queue.length);
  }, [idx, queue.length]);
  useEffect(() => {
    if (done) onDoneRef.current?.();
  }, [done]);

  // 点击推进：打字中 → 立即补全；已完整 → 下一句
  const advance = useCallback(() => {
    if (loadingMessage) return;
    setCursor((prev) => {
      const base =
        prev.key === stageKey ? prev : buildInitialCursor(stageKey, persistKey, queue);
      const safeIdx = Math.min(base.idx, Math.max(0, queue.length - 1));
      const curText = queue[safeIdx]?.text ?? "";
      if (base.chars < curText.length) {
        return { key: stageKey, idx: safeIdx, chars: curText.length };
      }
      if (safeIdx >= queue.length - 1) return base;
      return { key: stageKey, idx: safeIdx + 1, chars: 0 };
    });
  }, [loadingMessage, stageKey, persistKey, queue]);

  // 键盘快捷键：Enter / Space 补全当前句或跳到下一段对话（避开输入框与按钮焦点）
  useEffect(() => {
    if (!queue.length || done || loadingMessage) return;
    const onKeyDown = (e: KeyboardEvent) => {
      if (e.isComposing || e.metaKey || e.ctrlKey || e.altKey) return;
      if (e.key !== "Enter" && e.key !== " " && e.code !== "Space") return;
      const target = e.target;
      if (
        target instanceof HTMLElement &&
        target.closest("input, textarea, select, button, a, [contenteditable='true']")
      ) {
        return;
      }
      e.preventDefault();
      advance();
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [advance, done, loadingMessage, queue.length]);

  // 自动播放：本句打完停顿片刻自动下一句
  useEffect(() => {
    if (!auto || typing || idx >= queue.length - 1) return;
    const timer = window.setTimeout(
      () =>
        setCursor((prev) => {
          const base =
            prev.key === stageKey ? prev : buildInitialCursor(stageKey, persistKey, queue);
          const safeIdx = Math.min(base.idx, Math.max(0, queue.length - 1));
          if (safeIdx >= queue.length - 1) return base;
          return { key: stageKey, idx: safeIdx + 1, chars: 0 };
        }),
      1400,
    );
    return () => window.clearTimeout(timer);
  }, [auto, typing, idx, queue.length, stageKey, persistKey, queue]);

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

  if (!queue.length) return null;

  return (
    <section className="gal" aria-label="剧情舞台" onClick={advance}>
      <div className="gal-bg-stack" aria-hidden="true">
        {bgUrls.map((url) => (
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

      {loadingMessage && (
        <div className="gal-loading" role="status" onClick={(e) => e.stopPropagation()}>
          <span className="gal-loading-dots" aria-hidden="true"><i /><i /><i /></span>
          <span>{loadingMessage}</span>
        </div>
      )}

      {choicesOverlay && (
        <div
          className={`gal-choices-overlay ${collapsed ? "is-collapsed" : ""}`}
          onClick={(e) => e.stopPropagation()}
        >
          {choicesOverlay}
        </div>
      )}

      <div className={`gal-dialog ${collapsed ? "is-collapsed" : ""}`} onClick={(e) => e.stopPropagation()}>
        {speakerName && <div className="gal-dialog-name">{speakerName}</div>}
        <p className={`gal-dialog-text ${isNarrator ? "is-narrator" : ""}`}>
          {text.slice(0, chars)}
          {typing && <span className="gal-caret" />}
        </p>
        {!typing && !done && <span className="gal-next-hint" aria-hidden="true">▼</span>}
        {done && <span className="gal-next-hint is-end">本回合完</span>}
      </div>
    </section>
  );
}
