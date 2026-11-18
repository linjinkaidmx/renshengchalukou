/**
 * 将小说正文按自然段渲染为独立的 `<p>` 段落块；
 * 若上游偶然返回无换行的长文本，则按中文句末标点做长度均衡切分兜底。
 */
function splitNarrativeParagraphs(raw: string): string[] {
  const normalized = (raw ?? "").replace(/\r\n/g, "\n").replace(/\r/g, "\n").trim();
  if (!normalized) return [];

  const blocks = normalized
    .split(/\n+/)
    .map((line) => line.trim())
    .filter(Boolean);

  const paragraphs: string[] = [];
  for (const block of blocks) {
    if (block.length <= 240) {
      paragraphs.push(block);
      continue;
    }
    const sentences = block.match(/[^。！？!?]+[。！？!?]+[”’」』】》）]*|[^。！？!?]+$/g) ?? [block];
    if (sentences.length <= 1) {
      paragraphs.push(block);
      continue;
    }
    const totalLen = sentences.reduce((acc, s) => acc + s.length, 0);
    let consumed = 0;
    let buf = "";
    for (let i = 0; i < sentences.length; i += 1) {
      const sent = sentences[i];
      buf += sent;
      consumed += sent.length;
      const remaining = totalLen - consumed;
      if (buf.length >= 115 && remaining >= 60 && i < sentences.length - 1) {
        paragraphs.push(buf.trim());
        buf = "";
      }
    }
    if (buf.trim()) {
      paragraphs.push(buf.trim());
    }
  }
  return paragraphs;
}

export function ParagraphText({ text, className }: { text: string; className?: string }) {
  const paragraphs = splitNarrativeParagraphs(text);
  return (
    <div className={className}>
      {paragraphs.map((para, idx) => (
        <p key={idx}>{para}</p>
      ))}
    </div>
  );
}
