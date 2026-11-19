export const GENRE_LABELS: Record<string, string> = {
  realistic: "现实·克制",
  romance: "言情·温情",
  healing: "治愈·释然",
  angst: "虐心·纠结",
  uplift: "爽文·逆袭",
  suspense: "悬疑·推理",
  horror: "恐怖·惊悚",
  fantasy: "奇幻·科幻",
  realistic_choice: "现实抉择",
  comeback: "逆风翻盘",
  mystery: "悬疑推理",
  tragedy: "虐心·沉重",
  supernatural: "灵异怪谈",
  growth: "成长蜕变",
  light_daily: "轻松日常",
  twists: "反转不断",
};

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

function splitParagraphBySentences(para: string): string[] {
  const clean = para.trim();
  if (!clean) return [];
  const rawSentences = clean.split(/(?<=[。！？!?])/).map((s) => s.trim()).filter(Boolean);
  if (rawSentences.length <= 1) return [clean];
  const merged: string[] = [];
  for (const sent of rawSentences) {
    if (merged.length > 0 && merged[merged.length - 1].length < 48) {
      merged[merged.length - 1] = `${merged[merged.length - 1]}${sent}`;
    } else {
      merged.push(sent);
    }
  }
  return merged;
}

/**
 * 将长篇章节切分为 5~6 页手机阅读页。
 * - 若服务端已返回 2 页以上 explicitPages，直接沿用；
 * - 若正文包含 `---PAGE---`，按标记切分；
 * - 若为多段长文本（>=220字），前端兜底按段落/句子均衡分页，保证每次选择之间有充实阅读空间；
 * - 极短文本（如演示模式 <220 字单句节点）保留原样 1 页，避免强行切碎。
 */
export function paginateNarrative(
  narrativeText: string | null | undefined,
  explicitPages?: string[] | null,
): string[] {
  const cleanExplicit = (explicitPages ?? []).map((p) => (p ?? "").trim()).filter(Boolean);
  if (cleanExplicit.length >= 2) {
    return cleanExplicit;
  }

  const raw = (narrativeText ?? "").trim();
  if (!raw) return [];

  if (/-{2,}\s*PAGE\s*-{2,}/i.test(raw)) {
    const bySep = raw
      .split(/\s*-{2,}\s*PAGE\s*-{2,}\s*/i)
      .map((p) => p.trim())
      .filter(Boolean);
    if (bySep.length >= 2) return bySep;
  }

  const paras = raw
    .split(/\n\n+/)
    .map((p) => p.trim())
    .filter(Boolean);

  if (raw.length < 220 && paras.length <= 2) {
    return [raw];
  }

  const targetPages =
    raw.length >= 900
      ? 6
      : paras.length >= 5
        ? paras.length >= 6 && raw.length >= 780
          ? 6
          : 5
        : raw.length >= 420
          ? 5
          : Math.max(2, Math.min(5, Math.round(raw.length / 95)));

  let units = paras;
  if (units.length < targetPages) {
    const expanded: string[] = [];
    for (const p of units) {
      if (p.length >= 160 || units.length === 1) {
        expanded.push(...splitParagraphBySentences(p));
      } else {
        expanded.push(p);
      }
    }
    if (expanded.length >= 2) {
      units = expanded;
    }
  }

  if (units.length <= 1) {
    return [raw];
  }

  const packed = packChunksIntoPages(units, targetPages);
  return packed.length > 0 ? packed : [raw];
}
