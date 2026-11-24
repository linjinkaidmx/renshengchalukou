// 公共叙事分页纯函数（无 v1 题材硬编码映射，供 v2 与 v1 共同复用）。

function packChunksIntoPages(chunks: string[], targetPages: number): string[] {
  if (chunks.length <= 1 || targetPages <= 1) {
    return chunks.length ? [chunks.join("\n\n")] : [];
  }
  const actualTarget = Math.min(targetPages, chunks.length);
  const pages: string[] = [];
  let idx = 0;
  let remainingChars = chunks.reduce((sum, item) => sum + item.length, 0);

  for (let pageIdx = 0; pageIdx < actualTarget; pageIdx += 1) {
    const remPages = actualTarget - pageIdx;
    if (remPages <= 1) {
      const tail = chunks.slice(idx).join("\n\n").trim();
      if (tail) pages.push(tail);
      break;
    }
    const targetLen = remainingChars / remPages;
    const bucket: string[] = [];
    let curLen = 0;
    while (idx < chunks.length) {
      const remAfter = chunks.length - idx - 1;
      const next = chunks[idx];
      if (bucket.length > 0 && curLen >= targetLen * 0.72) {
        if (Math.abs(curLen + next.length - targetLen) > Math.abs(curLen - targetLen)) {
          break;
        }
      }
      bucket.push(next);
      curLen += next.length;
      remainingChars -= next.length;
      idx += 1;
      if (remAfter <= remPages - 1) break;
    }
    if (bucket.length > 0) pages.push(bucket.join("\n\n"));
  }
  return pages;
}

/** Authored paragraphs; preserve single line breaks inside a paragraph. */
export function splitNarrativeParagraphs(text: string | null | undefined): string[] {
  return (text ?? "")
    .replace(/\r\n?/g, "\n")
    .split(/\n(?:[ \t\u3000]*\n)+/)
    .map((p) => p.trim())
    .filter(Boolean);
}

// Legacy stories may mix a full spoken utterance with surrounding narration.
// Only split when a complete quote has a clear speech cue; uncertain references stay inline.
const SPOKEN_QUOTE = /「[^「」\n]+」|“[^“”\n]+”|『[^『』\n]+』/g;
const SPEECH_INTRO = /(?:说(?:道|着|了)?|问(?:道|了)?|答(?:道|了)?|回答(?:道)?|喊(?:道)?|叫(?:道)?|低声道|开口|反问|提醒|解释|补充|嘀咕|嘟囔)[：:]$/;
const SPEECH_CONTEXT = /(?:电话那头|电话里|听筒|对讲机|声音|开口|问道|说道|回道|回答|反问|低声|说话|说完|话音|对话|嗓音|那头)/;
const REFERENCE_CONTEXT = /(?:纸条|纸上|屏幕|短信|消息|邮件|信上|信里|字条|写着|写了|刻着|显示|标注|印着|标题|书名|名字|字样|记录|记下|写下|读到|原文|引用|歌词|标语|招牌)/;
const ATTRIBUTION = /^[，,]?\s*(?:你|他|她|对方|那人|老人|男人|女人|物业|保安|房东|(?:[\p{Script=Han}]{2,4}))(?:(?:低声|轻声|大声|小声|冷冷地|平静地|慢慢地|沉声|笑着|轻轻地))?(?:说道|问道|答道|回道|喊道|说|问|回答)[。！？!?]/u;

function splitClearDialogue(paragraph: string): string[] {
  const out: string[] = [];
  let cursor = 0;
  for (const match of paragraph.matchAll(SPOKEN_QUOTE)) {
    const start = match.index;
    const quote = match[0];
    // A fragment like 「走了」 or 「8:47」 isn't an independent utterance.
    if (!/[。！？!?…][」”』]$/.test(quote)) continue;
    const before = paragraph.slice(cursor, start);
    const after = paragraph.slice(start + quote.length);
    const lead = before.trimEnd();
    const recent = lead.slice(-100);
    const explicitIntro = SPEECH_INTRO.test(lead);
    const atSentenceBoundary = /[。！？!?]$/.test(lead);
    const attribution = after.match(ATTRIBUTION);
    const startsNewTurn = !lead && out.length > 0;
    const clearSpoken = explicitIntro || startsNewTurn ||
      ((!lead || atSentenceBoundary) &&
        (Boolean(attribution) || SPEECH_CONTEXT.test(recent)));
    // Never split written quotations or quoted terminology just because they end in punctuation.
    const precedingSentence = recent.split(/[。！？!?]/).filter(Boolean).pop() ?? "";
    if (!clearSpoken || (!explicitIntro && REFERENCE_CONTEXT.test(precedingSentence) && !SPEECH_CONTEXT.test(precedingSentence))) continue;
    // Don't pull a quote out of a grammatical phrase or add a paragraph before an attribution-only tail.
    if (lead && !explicitIntro && !atSentenceBoundary) continue;
    if (/^[的中里上内外旁边之后以前和与、，]/.test(after) && !attribution) continue;
    if (before.trim()) out.push(before.trim());
    const end = start + quote.length + (attribution?.[0].length ?? 0);
    out.push(paragraph.slice(start, end).trim());
    cursor = end;
  }
  if (paragraph.slice(cursor).trim()) out.push(paragraph.slice(cursor).trim());
  return out.length ? out : [paragraph];
}

/** Reader-only paragraph layout: preserve authored paragraphs, reflow confident direct speech. */
export function formatReadingParagraphs(text: string | null | undefined): string[] {
  return splitNarrativeParagraphs(text).flatMap(splitClearDialogue);
}

/** 剥离写作时给配图用的场景机器标记，玩家不可见（服务端分镜读它，前端只负责不显示）。 */
export function stripSceneMarks(text: string): string {
  return text.replace(/^\s*---SCENE:[^\-\n]{1,40}---\s*$/gm, "").trim();
}

/**
 * 将长篇章节切分为 5~6 页手机阅读页。
 * - 沿用服务端显式分页（包括完整单页），保持朗读页索引一致；
 * - 若正文包含 `---PAGE---`，按标记切分；
 * - 若为多段长文本（>=220字），前端兜底按完整自然段分页，不机械切句；
 * - 极短文本（如演示模式 <220 字单句节点）保留原样 1 页，避免强行切碎。
 */
export function paginateNarrative(
  narrativeText: string | null | undefined,
  explicitPages?: string[] | null,
): string[] {
  const cleanExplicit = (explicitPages ?? [])
    .map((p) => stripSceneMarks(p ?? ""))
    .filter(Boolean);
  if (cleanExplicit.length >= 2) {
    return cleanExplicit;
  }

  const raw = (narrativeText ?? "").replace(/\r\n?/g, "\n").trim();
  if (cleanExplicit.length === 1 && (!raw || cleanExplicit[0].replace(/\r\n?/g, "\n") === raw)) return cleanExplicit;
  if (!raw) return [];

  if (/-{2,}\s*PAGE\s*-{2,}/i.test(raw)) {
    const bySep = raw
      .split(/\s*-{2,}\s*PAGE\s*-{2,}\s*/i)
      .map((p) => p.trim())
      .filter(Boolean);
    if (bySep.length >= 2) return bySep.map(stripSceneMarks);
  }

  const cleanRaw = stripSceneMarks(raw);
  const paras = splitNarrativeParagraphs(cleanRaw);

  if (cleanRaw.length < 140 && paras.length <= 2) {
    return [cleanRaw];
  }

  // 一页一镜：正文自带 ---PAGE--- 时优先采用；这里只管没有分隔符时的兜底切分。
  // 原阈值每页 150~220 字，现在按 70~110 字切，配合分镜化。
  const targetPages =
    cleanRaw.length >= 900
      ? 10
      : paras.length >= 5
        ? paras.length >= 6 && cleanRaw.length >= 780
          ? 10
          : 8
        : cleanRaw.length >= 420
          ? 8
          : Math.max(2, Math.min(10, Math.round(cleanRaw.length / 95)));

  if (paras.length <= 1) return [raw];

  const packed = packChunksIntoPages(paras, targetPages);
  return packed.length > 0 ? packed : [raw];
}
