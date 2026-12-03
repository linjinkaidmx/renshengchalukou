import { useCallback, useEffect, useMemo, useRef, useState, type MouseEvent, type ReactNode } from "react";
import type { Ledger, SpeechSegment, VisualScene } from "../../shared/types";
import type { DialogThemeId } from "./dialogThemes";
import { hideBrokenImg } from "../../shared/imgFallback";
import type { VoiceProvider, VoiceSpeakOptions } from "../voice/voice.types";
import { bgmDuck } from "../music/bgmPlayer";
import {
  buildDialogueSpeakTask as buildSharedDialogueSpeakTask,
  extractSpokenDialogueText,
  isDialogueSegment,
} from "../voice/spokenText";
import "./gal.css";

/**
 * Galgame 式阅读舞台：
 * 全屏背景（随场景淡入淡出）→ 左侧单立绘（跟随当前说话人）
 * → 右下对话框（名字牌 + 台词/旁白）→ 点击屏幕任意处推进下一句。
 *
 * 与节点类型解耦：数据由父组件从 speech_segments / visual_plan.scenes /
 * visual.background+extra_backgrounds（下标一一对应）抽取后传入；
 * 回看等无视觉数据的场景传空数组，自动退回纯深色底 + 纯文字逐句。
 */

/** 由父组件接管的实时控件状态；传入后舞台内的 HUD 隐藏，由 StoryControls 统一渲染。 */
export interface GalStageControls {
  auto: boolean;
  speedIdx: number;
  voiceOn: boolean;
  collapsed: boolean;
  onAutoChange: (value: boolean) => void;
  onSpeedChange: (value: number) => void;
  onVoiceChange: (value: boolean) => void;
  onCollapsedChange: (value: boolean) => void;
}

interface GalStageProps {
  stageKey: string;
  persistKey?: string;
  segments: SpeechSegment[];
  scenes: VisualScene[];
  bgUrls: string[];
  portraits: { character_id: string; url: string }[];
  ledger: Ledger | null;
  voiceProvider?: VoiceProvider | null;
  topBanner?: ReactNode;
  choicesOverlay?: ReactNode;
  loadingMessage?: string | null;
  controls?: GalStageControls;
  dialogTheme?: DialogThemeId;
  onSceneChange?: (url: string | null) => void;
  onProgress?: (index: number, total: number) => void;
  onDone?: () => void;
}

export const TYPE_SPEEDS = [30, 12, 60] as const; // 中 / 快 / 慢，逐字间隔毫秒
export const SPEED_LABELS = ["中速", "快速", "慢速"] as const;
const GAL_SEGMENT_MAX_CHARS = 78;
const CHOICE_TAP_GUARD_MS = 400;
const CHOICE_TAP_RADIUS_PX = 28;
const GAL_NARRATION_LINE_CHARS = 42;
const GAL_NARRATION_MAX_LINES = 4;
const GAL_NARRATION_MAX_CHARS = GAL_NARRATION_LINE_CHARS * GAL_NARRATION_MAX_LINES; // 168
const NARRATION_LOGIC_BREAK_RE =
  /^(?:然而|但是|不过|可是|只是|偏偏|于是|后来|再后来|之后|不久后|没过多久|过了一会儿|过了片刻|片刻后|良久|与此同时|另一边|而此时|此时|这时|忽然|突然|紧接着|接着|第二天|次日|那天|那年|直到|终于|最后|最终|其实|原来|从那以后|自那以后)/;
const NARRATION_NO_SEP_ENDING_RE = /[。！？!?…，,;；：:、”’」』]|——$/;
const SCENE_MARK_INLINE_RE = /---SCENE:([^-\n]{1,40})---/g;

function stripCardTrailingPunct(raw: string): string {
  let out = raw.trim();
  while (out) {
    if (/[。，,;；：:、]$/.test(out)) {
      out = out.slice(0, -1).trimEnd();
    } else if (out.endsWith(".") && !out.endsWith("..") && !/\d\.$/.test(out)) {
      out = out.slice(0, -1).trimEnd();
    } else {
      break;
    }
  }
  return out;
}

function isNarrationSegment(seg: SpeechSegment): boolean {
  if (seg.beat_type === "narration") return true;
  if (!seg.beat_type && seg.speaker_type === "narrator" && !seg.character_id && !seg.speaker_name?.trim()) {
    return true;
  }
  return false;
}

function joinNarrationUnitTexts(texts: string[]): string {
  let out = "";
  for (const raw of texts) {
    const part = raw.trim();
    if (!part) continue;
    if (!out) {
      out = part;
    } else if (NARRATION_NO_SEP_ENDING_RE.test(out)) {
      out = `${out}${part}`;
    } else {
      out = `${out}。${part}`;
    }
  }
  return out;
}

function estimateNarrationLines(text: string): number {
  let total = 0;
  for (const line of text.split(/\n/)) {
    const clean = line.trim();
    if (clean) {
      total += Math.max(1, Math.ceil(clean.length / GAL_NARRATION_LINE_CHARS));
    }
  }
  return total;
}

interface NarrationUnit {
  text: string;
  paraBreakBefore: boolean;
}

function splitNarrationIntoUnits(rawParts: string[]): NarrationUnit[] {
  const units: NarrationUnit[] = [];
  for (let rIdx = 0; rIdx < rawParts.length; rIdx += 1) {
    const trimmed = rawParts[rIdx].trim();
    if (!trimmed) continue;
    const subParas = trimmed.split(/\n+/).map((p) => p.trim()).filter(Boolean);
    for (let pIdx = 0; pIdx < subParas.length; pIdx += 1) {
      const sub = subParas[pIdx];
      const paraChanged = units.length > 0 && (pIdx > 0 || rIdx > 0);
      const sentences = sub.match(/[^。！？!?…]+(?:[。！？!?…]+[”’」』】）)]*|$)/gu) ?? [sub];
      let firstInSub = true;
      for (const sentence of sentences) {
        const s = sentence.trim();
        if (!s) continue;
        if (s.length <= GAL_NARRATION_MAX_CHARS) {
          units.push({ text: s, paraBreakBefore: paraChanged && firstInSub });
          firstInSub = false;
          continue;
        }
        const clauses = s.match(/[^，；,;、]+(?:[，；,;、]+[”’」』】）)]*|$)/gu) ?? [s];
        for (const clause of clauses) {
          const c = clause.trim();
          if (!c) continue;
          if (c.length <= GAL_NARRATION_MAX_CHARS) {
            units.push({ text: c, paraBreakBefore: paraChanged && firstInSub });
            firstInSub = false;
          } else {
            for (let offset = 0; offset < c.length; offset += GAL_NARRATION_MAX_CHARS) {
              units.push({
                text: c.slice(offset, offset + GAL_NARRATION_MAX_CHARS),
                paraBreakBefore: paraChanged && firstInSub,
              });
              firstInSub = false;
            }
          }
        }
      }
    }
  }
  return units;
}

/**
 * 连续多句旁白默认合并为同一张卡片；仅在超过约 4 行（168 字）时按段落/逻辑转折/均衡长度切分。
 */
function splitNarrationByLogic(rawParts: string[]): string[] {
  const units = splitNarrationIntoUnits(rawParts);
  if (!units.length) return [];

  const fullText = joinNarrationUnitTexts(units.map((u) => u.text));
  if (
    fullText.length <= GAL_NARRATION_MAX_CHARS &&
    estimateNarrationLines(fullText) <= GAL_NARRATION_MAX_LINES
  ) {
    const cleaned = stripCardTrailingPunct(fullText);
    return cleaned ? [cleaned] : [];
  }

  const n = units.length;
  if (n === 1) {
    const cleaned = stripCardTrailingPunct(fullText);
    return cleaned ? [cleaned] : [];
  }

  const minK = Math.max(2, Math.ceil(fullText.length / GAL_NARRATION_MAX_CHARS));
  const targetLen = fullText.length / minK;

  const dpCount = new Array<number>(n + 1).fill(Number.POSITIVE_INFINITY);
  const dpScore = new Array<number>(n + 1).fill(Number.NEGATIVE_INFINITY);
  const dpPrev = new Array<number>(n + 1).fill(-1);
  dpCount[0] = 0;
  dpScore[0] = 0;

  for (let i = 1; i <= n; i += 1) {
    for (let j = 0; j < i; j += 1) {
      if (!Number.isFinite(dpCount[j])) continue;
      const chunk = joinNarrationUnitTexts(units.slice(j, i).map((u) => u.text));
      if (chunk.length > GAL_NARRATION_MAX_CHARS && i > j + 1) continue;
      let boundaryBonus = 0;
      if (j > 0) {
        if (units[j].paraBreakBefore) boundaryBonus += 35;
        if (NARRATION_LOGIC_BREAK_RE.test(units[j].text)) boundaryBonus += 25;
        if (/[！？!?…]\s*$/.test(units[j - 1].text)) boundaryBonus += 10;
      }
      const balancePenalty = -Math.abs(chunk.length - targetLen) * 0.4;
      const orphanPenalty = chunk.length < 22 && n > 1 ? -40 : 0;
      const candCount = dpCount[j] + 1;
      const candScore = dpScore[j] + boundaryBonus + balancePenalty + orphanPenalty;
      if (candCount < dpCount[i] || (candCount === dpCount[i] && candScore > dpScore[i])) {
        dpCount[i] = candCount;
        dpScore[i] = candScore;
        dpPrev[i] = j;
      }
    }
  }

  if (dpPrev[n] === -1) {
    const cleaned = stripCardTrailingPunct(fullText);
    return cleaned ? [cleaned] : [];
  }

  const slices: string[] = [];
  let idx = n;
  while (idx > 0) {
    const prevIdx = dpPrev[idx];
    if (prevIdx < 0) break;
    const chunk = stripCardTrailingPunct(joinNarrationUnitTexts(units.slice(prevIdx, idx).map((u) => u.text)));
    if (chunk) slices.push(chunk);
    idx = prevIdx;
  }
  slices.reverse();
  return slices;
}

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
      out.push(stripCardTrailingPunct(current));
      current = unit;
    }
  }
  if (current) out.push(stripCardTrailingPunct(current));
  return out.filter(Boolean);
}

/**
 * 将同类型单段正文按自然段与句末标点分组：
 * - 环境/动作/心理/不同说话人已在 SpeechSegment 层切分，绝不跨段粘连；
 * - 同一段内过短的连续句子按 maxChars 舒适合并，避免“行。”“嗯。”单字成卡过碎；
 * - 超长段落仍按句末/分句边界平滑翻页。
 */
function splitGalText(raw: string, maxChars = GAL_SEGMENT_MAX_CHARS): string[] {
  const normalized = raw.trim();
  if (!normalized) return [];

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
  if (chunks.length) return chunks;
  const stripped = stripCardTrailingPunct(normalized);
  return stripped ? [stripped] : [normalized];
}

function formatStageSegmentText(seg: SpeechSegment, text: string): string {
  const cleaned = stripCardTrailingPunct(text).replace(/】[，,]+\s*/g, "】 ");
  if (!cleaned) return "";
  if (seg.beat_type === "action" || seg.beat_type === "expression") {
    if (cleaned.startsWith("【") && cleaned.endsWith("】")) {
      return cleaned;
    }
    return `【${cleaned.replace(/^【+|】+$/g, "")}】`;
  }
  return cleaned;
}

function expandSegmentWithSceneSplit(seg: SpeechSegment): SpeechSegment[] {
  const matches = [...seg.text.matchAll(SCENE_MARK_INLINE_RE)];
  if (!matches.length) {
    return [seg];
  }
  const envLabel = matches
    .map((m) =>
      m[1]
        .split(/[·・/|]/)
        .map((p) => p.trim())
        .filter(Boolean)
        .slice(0, 3)
        .join(" · "),
    )
    .find(Boolean);
  const body = seg.text.replace(SCENE_MARK_INLINE_RE, "").trim();
  const out: SpeechSegment[] = [];
  if (envLabel) {
    out.push({
      ...seg,
      segment_id: `${seg.segment_id}#env`,
      speaker_type: "narrator",
      character_id: null,
      speaker_name: null,
      beat_type: "environment",
      text: envLabel,
    });
  }
  if (body) {
    out.push({ ...seg, text: body });
  }
  return out;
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

/**
 * 预加载图片：用 new Image() 提前把 URL 加载进浏览器缓存，
 * 返回「已加载完成」的 URL 集合。用于背景图/立绘「加载完再一次性淡入」，
 * 避免大图渐进式解码（从黑一点点生成）的观感。
 */
function usePreloadedImages(urls: string[]): Set<string> {
  const [loaded, setLoaded] = useState<Set<string>>(new Set());
  useEffect(() => {
    const target = urls.filter((u) => !!u);
    if (!target.length) return;
    let alive = true;
    for (const url of target) {
      const img = new Image();
      img.onload = () => {
        if (!alive) return;
        setLoaded((prev) => {
          if (prev.has(url)) return prev;
          const next = new Set(prev);
          next.add(url);
          return next;
        });
      };
      img.src = url;
    }
    return () => {
      alive = false;
    };
  }, [urls.join("|")]);
  return loaded;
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
  topBanner,
  choicesOverlay,
  loadingMessage,
  controls,
  dialogTheme = "midnight",
  onSceneChange,
  onProgress,
  onDone,
}: GalStageProps) {
  const queue = useMemo<SpeechSegment[]>(() => {
    const sorted = segments
      .filter((seg) => seg.text.trim())
      .sort((a, b) => a.page_index - b.page_index || a.order - b.order);
    const sceneExpanded = sorted.flatMap((rawSeg) => expandSegmentWithSceneSplit(rawSeg));
    const expanded: SpeechSegment[] = [];
    let narrationRun: SpeechSegment[] = [];

    const flushNarrationRun = () => {
      if (!narrationRun.length) return;
      const base = narrationRun[0];
      const parts = splitNarrationByLogic(narrationRun.map((item) => item.text));
      parts.forEach((part, partIdx) => {
        const cleaned = formatStageSegmentText(base, part);
        if (!cleaned) return;
        expanded.push({
          ...base,
          segment_id: parts.length === 1 ? base.segment_id : `${base.segment_id}#${partIdx}`,
          speaker_type: "narrator",
          character_id: null,
          speaker_name: null,
          beat_type: "narration",
          text: cleaned,
        });
      });
      narrationRun = [];
    };

    for (const seg of sceneExpanded) {
      if (isNarrationSegment(seg)) {
        if (narrationRun.length && narrationRun[0].page_index !== seg.page_index) {
          flushNarrationRun();
        }
        narrationRun.push(seg);
        continue;
      }
      flushNarrationRun();
      const parts = splitGalText(seg.text);
      if (parts.length === 0) continue;
      if (parts.length === 1) {
        expanded.push({ ...seg, text: formatStageSegmentText(seg, parts[0]) });
      } else {
        parts.forEach((part, partIdx) => {
          expanded.push({
            ...seg,
            segment_id: `${seg.segment_id}#${partIdx}`,
            text: formatStageSegmentText(seg, part),
          });
        });
      }
    }
    flushNarrationRun();
    return expanded;
  }, [segments]);

  const [cursor, setCursor] = useState<{ key: string; idx: number; chars: number }>(() =>
    buildInitialCursor(stageKey, persistKey, queue),
  );
  // 先出图片、再浮现字幕：切换幕时先展示背景/立绘，短暂延迟后再让字幕淡入 + 打字机。
  const hasSceneArt = bgUrls.some(Boolean) || portraits.some((portrait) => Boolean(portrait.url));
  const animateIntro = hasSceneArt && !window.matchMedia?.("(prefers-reduced-motion: reduce)").matches;
  const [introducedStage, setIntroducedStage] = useState<string | null>(null);
  const introDone = !animateIntro || introducedStage === stageKey;
  useEffect(() => {
    if (!animateIntro) return;
    const timer = window.setTimeout(() => setIntroducedStage(stageKey), 320);
    return () => window.clearTimeout(timer);
  }, [stageKey, animateIntro]);
  // 受控模式（StoryPage）：状态在父组件，舞台内 HUD 隐藏；
  // 未传 controls 时保留组件自有状态与 HUD，兼容既有单测与独立使用。
  const [selfSpeedIdx, setSelfSpeedIdx] = useState(0);
  const [selfAuto, setSelfAuto] = useState(false);
  const [selfVoiceOn, setSelfVoiceOn] = useState(true);
  const [selfCollapsed, setSelfCollapsed] = useState(false);
  const speedIdx = controls?.speedIdx ?? selfSpeedIdx;
  const auto = controls?.auto ?? selfAuto;
  const voiceOn = controls?.voiceOn ?? selfVoiceOn;
  const collapsed = controls?.collapsed ?? selfCollapsed;
  const setSpeedIdx = (value: number | ((prev: number) => number)) =>
    controls
      ? controls.onSpeedChange(typeof value === "function" ? value(controls.speedIdx) : value)
      : setSelfSpeedIdx(value);
  const setAuto = (value: boolean) => (controls ? controls.onAutoChange(value) : setSelfAuto(value));
  const setVoiceOn = (value: boolean) => (controls ? controls.onVoiceChange(value) : setSelfVoiceOn(value));
  const setCollapsed = (value: boolean) => (controls ? controls.onCollapsedChange(value) : setSelfCollapsed(value));
  const ledgerRef = useRef(ledger);
  ledgerRef.current = ledger;
  const pendingAutoplayRef = useRef<{
    seg: SpeechSegment;
    voiceId: string;
    options?: VoiceSpeakOptions;
  } | null>(null);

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
    if (!typing || loadingMessage || !introDone) return;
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
  }, [typing, loadingMessage, introDone, speedIdx, stageKey, persistKey, queue]);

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
    // 切幕时重新上报，上一幕和当前幕可能刚好停在相同的句次。
    onProgressRef.current?.(idx, queue.length);
  }, [stageKey, idx, queue.length]);
  useEffect(() => {
    if (done) onDoneRef.current?.();
  }, [stageKey, done]);

  const advance = useCallback(() => {
    if (loadingMessage) return;
    if (
      pendingAutoplayRef.current &&
      voiceOn &&
      typeof voiceProvider?.speak === "function" &&
      seg
    ) {
      const pending = pendingAutoplayRef.current;
      if (pending.seg.segment_id === seg.segment_id) {
        pendingAutoplayRef.current = null;
        bgmDuck(true);
        const replayPromise = pending.options
          ? voiceProvider.speak(pending.seg, pending.voiceId, pending.options)
          : voiceProvider.speak(pending.seg, pending.voiceId);
        void replayPromise
          .catch((err: unknown) => {
            if (!(err instanceof Error && err.name === "AbortError")) {
              console.warn("[GalStage] 点击重播语音失败:", err);
            }
          })
          .finally(() => bgmDuck(false));
        if (!typing) {
          return;
        }
      }
    }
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
  }, [loadingMessage, typing, voiceOn, voiceProvider, seg, stageKey, persistKey, queue]);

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
    if (!auto || typing || done || loadingMessage) return;
    const timer = window.setTimeout(advance, 1400);
    return () => window.clearTimeout(timer);
  }, [auto, typing, done, loadingMessage, advance]);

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

  // 预加载背景图，加载完成才显示（避免大图渐进式解码）
  const loadedBg = usePreloadedImages(bgUrls);
  const currentBgLoaded = currentBg.url ? loadedBg.has(currentBg.url) : false;

  const onSceneChangeRef = useRef(onSceneChange);
  onSceneChangeRef.current = onSceneChange;
  useEffect(() => {
    onSceneChangeRef.current?.(currentBg.url ?? null);
  }, [currentBg.url]);

  // —— 立绘：只显示一位、始终固定在左侧，跟随当前说话人切换。
  //    旁白/动作卡沿用最近说话人，台词间隙不会突然空台；换幕后旧人物无立绘则回退到本幕首位角色。 ——
  const portraitById = useMemo(() => new Map(portraits.map((p) => [p.character_id, p.url])), [portraits]);
  const speakerId = seg?.speaker_type === "character" ? seg.character_id : null;
  const [lastSpeakerId, setLastSpeakerId] = useState<string | null>(null);
  useEffect(() => {
    if (speakerId && portraitById.has(speakerId)) setLastSpeakerId(speakerId);
  }, [speakerId, portraitById]);
  const fallbackPortraitId = useMemo(() => {
    for (const s of queue) {
      if (s.speaker_type === "character" && s.character_id && portraitById.has(s.character_id)) {
        return s.character_id;
      }
    }
    return portraits[0]?.character_id ?? null;
  }, [queue, portraitById, portraits]);
  const activePortraitId =
    (speakerId && portraitById.has(speakerId) ? speakerId : null) ??
    (lastSpeakerId && portraitById.has(lastSpeakerId) ? lastSpeakerId : null) ??
    fallbackPortraitId;
  const activePortraitUrl =
    activePortraitId && portraitById.has(activePortraitId)
      ? portraitById.get(activePortraitId) ?? null
      : null;
  // 立绘加载完成才淡入（按 URL 追踪并检查 img.complete，防止缓存命中或 effect 重置卡在 opacity: 0）
  const portraitImgRef = useRef<HTMLImageElement | null>(null);
  const [loadedPortraitUrl, setLoadedPortraitUrl] = useState<string | null>(null);
  const isPortraitLoaded = Boolean(activePortraitUrl && loadedPortraitUrl === activePortraitUrl);
  useEffect(() => {
    const img = portraitImgRef.current;
    if (activePortraitUrl && img && img.complete && img.naturalWidth > 0) {
      setLoadedPortraitUrl(activePortraitUrl);
    }
  }, [activePortraitUrl]);

  // —— 名字与语音：仅对白/动作/神态卡片左上角展示对应人物（主角标注「你」，未具名陌生人标注「???」），心理描写/旁白/环境一律不标人名 ——
  const nameFor = useCallback(
    (s: SpeechSegment | undefined): string | null => {
      if (!s) return null;
      if (s.beat_type === "inner" || s.beat_type === "narration" || s.beat_type === "environment") {
        return null;
      }
      const isCharBeat =
        s.speaker_type === "character" ||
        Boolean(s.speaker_name?.trim()) ||
        s.beat_type === "dialogue" ||
        s.beat_type === "action" ||
        s.beat_type === "expression";
      if (!isCharBeat && !s.character_id) return null;
      if (s.speaker_name === "你") return "你";
      if (s.character_id === "__unknown__" || s.speaker_name === "???" || s.speaker_name === "？？？") {
        return "???";
      }
      const person = s.character_id
        ? ledger?.persons?.find((item) => item.person_id === s.character_id)
        : undefined;
      const role = (person?.role || "").trim().toLowerCase();
      if (role === "protagonist" || role === "主角") return "你";
      if (s.speaker_name) return s.speaker_name;
      if (!s.character_id) {
        return s.beat_type === "dialogue" && s.speaker_type === "character" ? "???" : null;
      }
      const profile = ledger?.characterProfiles?.find((item) => item.characterId === s.character_id);
      if (profile?.name) return profile.name;
      return person?.name ?? "???";
    },
    [ledger],
  );
  const buildDialogueSpeakTask = useCallback(
    (targetSeg: SpeechSegment) => buildSharedDialogueSpeakTask(targetSeg, ledgerRef.current),
    [],
  );

  // 逐句朗读：仅语言描写（dialogue）读出，且剥离【动作/神态】提示只读纯台词内容
  useEffect(() => {
    if (typeof voiceProvider?.stop === "function") {
      voiceProvider.stop();
    }
    pendingAutoplayRef.current = null;
    bgmDuck(false);
    if (
      !voiceOn ||
      typeof voiceProvider?.speak !== "function" ||
      !seg ||
      loadingMessage
    ) {
      return;
    }
    if (!isDialogueSegment(seg)) return;
    const task = buildDialogueSpeakTask(seg);
    if (!task) return;
    const { spokenSegment, chosenVoice, speakOptions } = task;
    let cancelled = false;
    bgmDuck(true);
    const playPromise = speakOptions
      ? voiceProvider.speak(spokenSegment, chosenVoice, speakOptions)
      : voiceProvider.speak(spokenSegment, chosenVoice);
    void playPromise
      .catch((err: unknown) => {
        if (
          err instanceof Error &&
          (err.name === "NotAllowedError" ||
            /not allowed|user didn't interact|play\(\) failed/i.test(err.message))
        ) {
          pendingAutoplayRef.current = {
            seg: spokenSegment,
            voiceId: chosenVoice,
            ...(speakOptions ? { options: speakOptions } : {}),
          };
          return;
        }
        if (!(err instanceof Error && err.name === "AbortError")) {
          console.warn("[GalStage] 语音播放失败:", err);
        }
      })
      .finally(() => {
        if (!cancelled) {
          bgmDuck(false);
        }
      });
    return () => {
      cancelled = true;
      bgmDuck(false);
    };
  }, [voiceOn, idx, voiceProvider, seg, buildDialogueSpeakTask, loadingMessage]);
  // 后台错峰前瞻预热后续最多 5 句对白（旁白/动作阶段 50ms 立即启动，对白中延迟 350ms 避免抢占首包）；
  // 若注入的是仅实现 prefetch 的旧测试桩，则退回单句 prefetch 保持行为兼容
  useEffect(() => {
    if (!voiceOn || !seg || loadingMessage) return;
    const hasPrewarm = typeof voiceProvider?.prewarm === "function";
    const hasPrefetch = typeof voiceProvider?.prefetch === "function";
    if (!hasPrewarm && !hasPrefetch) return;

    const upcomingTasks: NonNullable<ReturnType<typeof buildDialogueSpeakTask>>[] = [];
    for (let j = idx + 1; j < queue.length; j += 1) {
      const cand = queue[j];
      if (!cand || !isDialogueSegment(cand) || !extractSpokenDialogueText(cand.text)) {
        continue;
      }
      const task = buildDialogueSpeakTask(cand);
      if (task) {
        upcomingTasks.push(task);
        if (!hasPrewarm || upcomingTasks.length >= 5) {
          break;
        }
      }
    }
    if (!upcomingTasks.length) return;

    const delayMs = hasPrewarm
      ? (isDialogueSegment(seg) ? 350 : 50)
      : (isDialogueSegment(seg) ? 900 : 120);
    const timer = window.setTimeout(() => {
      if (hasPrewarm) {
        voiceProvider.prewarm?.(
          upcomingTasks.map((t) => ({
            segment: t.spokenSegment,
            voiceId: t.chosenVoice,
            ...(t.speakOptions ? { options: t.speakOptions } : {}),
          })),
        );
      } else {
        const first = upcomingTasks[0];
        if (first.speakOptions) {
          voiceProvider.prefetch?.(first.spokenSegment, first.chosenVoice, first.speakOptions);
        } else {
          voiceProvider.prefetch?.(first.spokenSegment, first.chosenVoice);
        }
      }
    }, delayMs);
    return () => window.clearTimeout(timer);
  }, [voiceOn, idx, queue, voiceProvider, seg, buildDialogueSpeakTask, loadingMessage]);
  useEffect(
    () => () => {
      bgmDuck(false);
      if (typeof voiceProvider?.stop === "function") {
        voiceProvider.stop();
      }
    },
    [voiceProvider]
  );

  const [ripple, setRipple] = useState<{ id: number; x: number; y: number } | null>(null);
  const dialogRef = useRef<HTMLDivElement | null>(null);
  const lastReadingTap = useRef<{ stage: string; at: number; x: number; y: number } | null>(null);

  const triggerDialogRipple = useCallback(
    (clientX?: number, clientY?: number) => {
      if (loadingMessage || collapsed || done) return;
      const el = dialogRef.current;
      if (!el) return;
      const rect = el.getBoundingClientRect();
      const x = typeof clientX === "number" && rect.width > 0 ? clientX - rect.left : rect.width - 36;
      const y = typeof clientY === "number" && rect.height > 0 ? clientY - rect.top : rect.height - 26;
      setRipple({ id: Date.now() + Math.random(), x, y });
    },
    [loadingMessage, collapsed, done],
  );

  const speakerName = nameFor(seg);
  const isNarrator = !speakerName;
  const progressRatio = queue.length > 0 ? Math.min(1, (idx + 1) / queue.length) : 0;

  const uniqueBgUrls = useMemo(() => Array.from(new Set(bgUrls)), [bgUrls]);

  function advanceFromClick(event: MouseEvent<HTMLElement>) {
    if (!done && !loadingMessage && event.detail > 0) {
      lastReadingTap.current = { stage: stageKey, at: performance.now(), x: event.clientX, y: event.clientY };
    }
    triggerDialogRipple(event.clientX, event.clientY);
    advance();
  }

  function guardChoiceClick(event: MouseEvent<HTMLElement>) {
    const tap = lastReadingTap.current;
    // 只拦截翻页后落在原处的连点。换个位置、用键盘或从存档回来时，都能直接选。
    if (
      done && event.detail > 0 && tap?.stage === stageKey &&
      performance.now() - tap.at < CHOICE_TAP_GUARD_MS &&
      Math.hypot(event.clientX - tap.x, event.clientY - tap.y) <= CHOICE_TAP_RADIUS_PX
    ) {
      event.preventDefault();
      event.stopPropagation();
    }
  }

  if (!queue.length) return null;

  return (
    <section
      className="gal"
      data-dialog-theme={dialogTheme}
      aria-label="剧情舞台"
      onClick={advanceFromClick}
    >
      <div className="gal-bg-stack" aria-hidden="true">
        {!currentBgLoaded ? (
          <div className="gal-bg is-current gal-bg-fallback" />
        ) : (
          uniqueBgUrls.filter((url) => loadedBg.has(url)).map((url) => (
            <div
              key={url}
              className={`gal-bg ${url === currentBg.url ? "is-current" : ""}`}
              style={{ backgroundImage: `url(${url})`, zIndex: 0 }}
            />
          ))
        )}
      </div>

      <div className="gal-vignette" aria-hidden="true" />

      <div className="gal-portraits" aria-hidden="true">
        {activePortraitUrl && (
          <img
            ref={portraitImgRef}
            key={activePortraitUrl}
            src={activePortraitUrl}
            alt=""
            onLoad={() => setLoadedPortraitUrl(activePortraitUrl)}
            onError={hideBrokenImg}
            className={`gal-portrait left ${isPortraitLoaded ? "is-loaded" : ""}`}
          />
        )}
      </div>

      {!controls && (
        <div className="gal-hud" onClick={(e) => e.stopPropagation()}>
          <button type="button" className={`gal-hud-btn ${auto ? "on" : ""}`} title="自动播放" onClick={() => setAuto(!auto)}>
            {auto ? "⏸ 自动" : "▶ 自动"}
          </button>
          <button
            type="button"
            className="gal-hud-btn"
            title="打字机速度"
            onClick={() => setSpeedIdx((speedIdx + 1) % TYPE_SPEEDS.length)}
          >
            {SPEED_LABELS[speedIdx]}
          </button>
          {voiceProvider && (
            <button type="button" className={`gal-hud-btn ${voiceOn ? "on" : ""}`} title="朗读本句" onClick={() => setVoiceOn(!voiceOn)}>
              {voiceOn ? "🔊 朗读开" : "🔇 朗读关"}
            </button>
          )}
          <button type="button" className={`gal-hud-btn ${collapsed ? "on" : ""}`} title="收起/展开文字" onClick={() => setCollapsed(!collapsed)}>
            {collapsed ? "📖 展开文字" : "🖼 收起文字"}
          </button>
        </div>
      )}

      {topBanner && (
        <div className="gal-top-banner" onClick={(e) => e.stopPropagation()}>
          {topBanner}
        </div>
      )}

      {loadingMessage && (
        <div className="gal-loading" role="status" onClick={(e) => e.stopPropagation()}>
          <span className="gal-loading-dots" aria-hidden="true"><i /><i /><i /></span>
          <span>{loadingMessage}</span>
        </div>
      )}

      {choicesOverlay && (
        <div
          className={`gal-choices-overlay ${collapsed ? "is-collapsed" : ""}`}
          inert={collapsed}
          onClickCapture={guardChoiceClick}
          onClick={(e) => e.stopPropagation()}
        >
          {choicesOverlay}
        </div>
      )}

      <div
        ref={dialogRef}
        className={`gal-dialog ${collapsed ? "is-collapsed" : ""} ${introDone ? "is-visible" : ""} ${speakerName ? "has-speaker" : ""}`}
        data-dialog-theme={dialogTheme}
        data-beat-type={seg?.beat_type ?? undefined}
        inert={collapsed}
      >
        <span
          className="gal-dialog-filament"
          aria-hidden="true"
          style={{ transform: `scaleX(${progressRatio})` }}
        />
        {ripple && (
          <span
            key={ripple.id}
            className="gal-dialog-ripple"
            aria-hidden="true"
            style={{ left: ripple.x, top: ripple.y }}
            onAnimationEnd={() => setRipple(null)}
          />
        )}
        {speakerName && (
          <div key={speakerName} className="gal-dialog-name">
            {speakerName}
          </div>
        )}
        <p className={`gal-dialog-text ${isNarrator ? "is-narrator" : ""}`}>
          {text.slice(0, chars)}
          {typing && <span className="gal-caret" />}
        </p>
        {!typing && !done && (
          <button
            type="button"
            className="gal-next-hint"
            aria-label="继续下一句"
            disabled={Boolean(loadingMessage)}
            onClick={(event) => {
              event.stopPropagation();
              advanceFromClick(event);
            }}
          >
            <span aria-hidden="true">
              <svg width="16" height="16" viewBox="0 0 18 18" fill="none">
                <path d="M4.5 6.2L9 10.6L13.5 6.2" stroke="currentColor" strokeWidth="1.6" strokeLinecap="round" strokeLinejoin="round" />
                <path d="M6.5 11.4L9 13.8L11.5 11.4" stroke="currentColor" strokeWidth="1.4" strokeLinecap="round" strokeLinejoin="round" opacity="0.62" />
              </svg>
            </span>
          </button>
        )}
        {done && <span className="gal-end">本回合完</span>}
      </div>
    </section>
  );
}
