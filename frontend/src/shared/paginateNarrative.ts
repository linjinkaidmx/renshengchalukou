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
  const cleanExplicit = (explicitPages ?? []).map((p) => (p ?? "").trim()).filter(Boolean);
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
    if (bySep.length >= 2) return bySep;
  }

  const paras = splitNarrativeParagraphs(raw);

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

  if (paras.length <= 1) return [raw];

  const packed = packChunksIntoPages(paras, targetPages);
  return packed.length > 0 ? packed : [raw];
}
