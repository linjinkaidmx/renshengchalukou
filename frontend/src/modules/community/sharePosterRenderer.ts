import QRCode from "qrcode";

export type PosterThemeId = "xuan" | "cinema" | "brutalist" | "hearthstone";

export interface PosterThemeSpec {
  id: PosterThemeId;
  label: string;
  desc: string;
}

export const POSTER_THEMES: readonly PosterThemeSpec[] = [
  { id: "xuan", label: "宣纸书卷", desc: "暖宣纸与墨玉朱印，复刻东方书签" },
  { id: "cinema", label: "暗夜电影", desc: "全出血电影剧照配鎏金居中题跋" },
  { id: "brutalist", label: "粗野画报", desc: "小游戏同款炭黑网格撞荧光黄硬边" },
  { id: "hearthstone", label: "暗黑传说", desc: "炉石传说风格龙冠椭圆金框秘典卡面" },
];

export const POSTER_WIDTH = 1080;
export const POSTER_HEIGHT = 1440;

export interface SharePosterRenderInput {
  runId: string;
  title: string;
  genre: string;
  genreLabel: string;
  tone: string;
  coverUrl: string;
  completedAt: string;
  stageCount: number;
  choiceTrail: string[];
  quote: string;
  authorName: string;
  shareUrl: string | null;
  themeId: PosterThemeId;
}

const GENRE_FALLBACK_COLORS: Record<string, [string, string]> = {
  realistic: ["#263440", "#131B22"],
  romance: ["#593341", "#281721"],
  healing: ["#2E4C3E", "#162921"],
  angst: ["#2D3446", "#161B26"],
  uplift: ["#3D3522", "#1D180E"],
  suspense: ["#1C2E35", "#0C1519"],
  horror: ["#28191D", "#120A0C"],
  fantasy: ["#252B4D", "#121528"],
};

const SERIF_FONT = '"Noto Serif SC", "Songti SC", "STSong", serif';
const SANS_FONT = '"Noto Sans SC", "PingFang SC", "Microsoft YaHei", sans-serif';
const MONO_FONT = '"Cascadia Mono", "SFMono-Regular", Consolas, ui-monospace, monospace';

function roundRectPath(
  ctx: CanvasRenderingContext2D,
  x: number,
  y: number,
  w: number,
  h: number,
  r: number,
): void {
  if (r <= 0) {
    ctx.beginPath();
    ctx.rect(x, y, w, h);
    ctx.closePath();
    return;
  }
  const radius = Math.min(r, w / 2, h / 2);
  ctx.beginPath();
  ctx.moveTo(x + radius, y);
  ctx.lineTo(x + w - radius, y);
  ctx.quadraticCurveTo(x + w, y, x + w, y + radius);
  ctx.lineTo(x + w, y + h - radius);
  ctx.quadraticCurveTo(x + w, y + h, x + w - radius, y + h);
  ctx.lineTo(x + radius, y + h);
  ctx.quadraticCurveTo(x, y + h, x, y + h - radius);
  ctx.lineTo(x, y + radius);
  ctx.quadraticCurveTo(x, y, x + radius, y);
  ctx.closePath();
}

function wrapLines(
  ctx: CanvasRenderingContext2D,
  text: string,
  maxWidth: number,
  maxLines: number,
): string[] {
  const clean = (text || "").replace(/\s+/g, " ").trim();
  if (!clean) return [];
  const chars = Array.from(clean);
  const lines: string[] = [];
  let current = "";
  for (let i = 0; i < chars.length; i += 1) {
    const ch = chars[i];
    const next = current + ch;
    if (ctx.measureText(next).width > maxWidth && current) {
      lines.push(current);
      if (lines.length >= maxLines) {
        const last = lines[maxLines - 1];
        const trimmed = Array.from(last);
        while (trimmed.length > 1 && ctx.measureText(trimmed.join("") + "…").width > maxWidth) {
          trimmed.pop();
        }
        lines[maxLines - 1] = trimmed.join("") + "…";
        return lines;
      }
      current = ch;
    } else {
      current = next;
    }
  }
  if (current) lines.push(current);
  return lines.slice(0, maxLines);
}

function formatDateBadge(iso: string): string {
  const d = new Date(iso);
  if (!Number.isFinite(d.getTime())) return "2026";
  const pad = (n: number) => String(n).padStart(2, "0");
  return `${d.getFullYear()}.${pad(d.getMonth() + 1)}.${pad(d.getDate())}`;
}

function loadImage(src: string): Promise<HTMLImageElement | null> {
  if (!src || typeof Image === "undefined") return Promise.resolve(null);
  return new Promise((resolve) => {
    const img = new Image();
    img.crossOrigin = "anonymous";
    let settled = false;
    const finish = (val: HTMLImageElement | null) => {
      if (settled) return;
      settled = true;
      resolve(val);
    };
    const timer = window.setTimeout(() => finish(null), 5000);
    img.onload = () => {
      window.clearTimeout(timer);
      finish(img);
    };
    img.onerror = () => {
      window.clearTimeout(timer);
      finish(null);
    };
    img.src = src;
  });
}

async function resolveCoverImage(coverUrl: string, genre: string): Promise<HTMLImageElement | null> {
  const genreFallback = genre ? `/life-crossroads/covers/${genre}.webp` : "/life-crossroads/assets/bg-desktop.jpg";
  const primary = await loadImage(coverUrl);
  if (primary) return primary;
  if (coverUrl !== genreFallback) {
    const secondary = await loadImage(genreFallback);
    if (secondary) return secondary;
  }
  return null;
}

function drawCoverFill(
  ctx: CanvasRenderingContext2D,
  img: HTMLImageElement | null,
  genre: string,
  x: number,
  y: number,
  w: number,
  h: number,
): void {
  if (img && img.naturalWidth > 0 && img.naturalHeight > 0) {
    const scale = Math.max(w / img.naturalWidth, h / img.naturalHeight);
    const drawW = img.naturalWidth * scale;
    const drawH = img.naturalHeight * scale;
    const drawX = x + (w - drawW) / 2;
    const drawY = y + (h - drawH) * 0.36;
    ctx.drawImage(img, drawX, drawY, drawW, drawH);
    return;
  }
  const [c1, c2] = GENRE_FALLBACK_COLORS[genre] || GENRE_FALLBACK_COLORS.realistic;
  const grad = ctx.createLinearGradient(x, y, x + w, y + h);
  grad.addColorStop(0, c1);
  grad.addColorStop(1, c2);
  ctx.fillStyle = grad;
  ctx.fillRect(x, y, w, h);

  ctx.fillStyle = "rgba(255, 245, 224, 0.08)";
  ctx.beginPath();
  ctx.moveTo(x, y + h);
  ctx.lineTo(x + w * 0.25, y + h * 0.56);
  ctx.lineTo(x + w * 0.48, y + h * 0.72);
  ctx.lineTo(x + w * 0.76, y + h * 0.44);
  ctx.lineTo(x + w, y + h);
  ctx.closePath();
  ctx.fill();
}

function drawBrandSealLogo(
  ctx: CanvasRenderingContext2D,
  x: number,
  y: number,
  size: number,
  sharp = false,
): void {
  const s = size / 96;
  ctx.save();
  ctx.translate(x, y);
  ctx.scale(s, s);

  const sealGrad = ctx.createLinearGradient(8, 6, 88, 90);
  sealGrad.addColorStop(0, "#1E4A3F");
  sealGrad.addColorStop(1, "#0F2822");
  roundRectPath(ctx, 4, 4, 88, 88, sharp ? 0 : 22);
  ctx.fillStyle = sealGrad;
  ctx.fill();

  roundRectPath(ctx, 9.5, 9.5, 77, 77, sharp ? 0 : 17.5);
  ctx.strokeStyle = "rgba(234, 219, 194, 0.38)";
  ctx.lineWidth = 1.5;
  ctx.stroke();

  ctx.fillStyle = "rgba(244, 236, 220, 0.12)";
  ctx.beginPath();
  ctx.moveTo(16, 69);
  ctx.lineTo(36, 47);
  ctx.lineTo(49, 60);
  ctx.lineTo(64, 43);
  ctx.lineTo(80, 69);
  ctx.closePath();
  ctx.fill();

  ctx.strokeStyle = "rgba(234, 219, 194, 0.38)";
  ctx.lineWidth = 1.6;
  ctx.lineCap = "round";
  ctx.lineJoin = "round";
  ctx.beginPath();
  ctx.moveTo(15, 69);
  ctx.lineTo(36, 47);
  ctx.lineTo(49, 60);
  ctx.lineTo(64, 43);
  ctx.lineTo(81, 69);
  ctx.stroke();

  ctx.strokeStyle = "#F6EFE0";
  ctx.lineWidth = 3.6;
  ctx.beginPath();
  ctx.moveTo(48, 77);
  ctx.lineTo(48, 52);
  ctx.bezierCurveTo(48, 40, 38, 35, 28, 29);
  ctx.stroke();

  const goldGrad = ctx.createLinearGradient(48, 52, 67, 27);
  goldGrad.addColorStop(0, "#EED9B0");
  goldGrad.addColorStop(1, "#DFB774");
  ctx.strokeStyle = goldGrad;
  ctx.lineWidth = 3.6;
  ctx.beginPath();
  ctx.moveTo(48, 52);
  ctx.bezierCurveTo(48, 39, 58, 33, 67, 27);
  ctx.stroke();

  ctx.fillStyle = "#13312A";
  ctx.strokeStyle = "#F6EFE0";
  ctx.lineWidth = 2.4;
  ctx.beginPath();
  ctx.arc(48, 52, 4.2, 0, Math.PI * 2);
  ctx.fill();
  ctx.stroke();

  ctx.fillStyle = "#F6EFE0";
  ctx.beginPath();
  ctx.arc(27, 28.5, 3.4, 0, Math.PI * 2);
  ctx.fill();

  ctx.fillStyle = "#DFB774";
  ctx.beginPath();
  ctx.moveTo(68, 17);
  ctx.lineTo(70.2, 23.8);
  ctx.lineTo(77, 26);
  ctx.lineTo(70.2, 28.2);
  ctx.lineTo(68, 35);
  ctx.lineTo(65.8, 28.2);
  ctx.lineTo(59, 26);
  ctx.lineTo(65.8, 23.8);
  ctx.closePath();
  ctx.fill();

  roundRectPath(ctx, 69, 69, 9, 9, sharp ? 0 : 2.2);
  ctx.fillStyle = "#C4533C";
  ctx.fill();

  ctx.restore();
}

function drawQrBadge(
  ctx: CanvasRenderingContext2D,
  shareUrl: string,
  x: number,
  y: number,
  boxSize: number,
  bgColor: string,
  fgColor: string,
  radius = 14,
  borderColor = "rgba(28, 38, 34, 0.16)",
  borderWidth = 1.5,
): void {
  const qr = QRCode.create(shareUrl, {
    errorCorrectionLevel: "M",
  });
  const count = qr.modules.size;
  const pad = 12;
  const inner = boxSize - pad * 2;
  const cell = inner / count;

  ctx.save();
  roundRectPath(ctx, x, y, boxSize, boxSize, radius);
  ctx.fillStyle = bgColor;
  ctx.fill();
  ctx.strokeStyle = borderColor;
  ctx.lineWidth = borderWidth;
  ctx.stroke();

  ctx.fillStyle = fgColor;
  for (let row = 0; row < count; row += 1) {
    for (let col = 0; col < count; col += 1) {
      if (qr.modules.get(row, col)) {
        const rx = x + pad + col * cell;
        const ry = y + pad + row * cell;
        ctx.fillRect(rx, ry, Math.ceil(cell * 1.02), Math.ceil(cell * 1.02));
      }
    }
  }
  ctx.restore();
}

function drawCinnabarStamp(
  ctx: CanvasRenderingContext2D,
  cx: number,
  cy: number,
  color: string,
  topText = "周目",
  bottomText = "留痕",
): void {
  ctx.save();
  ctx.translate(cx, cy);
  ctx.rotate((-6 * Math.PI) / 180);
  const w = 66;
  const h = 66;
  roundRectPath(ctx, -w / 2, -h / 2, w, h, 8);
  ctx.strokeStyle = color;
  ctx.lineWidth = 2.6;
  ctx.stroke();
  roundRectPath(ctx, -w / 2 + 4.5, -h / 2 + 4.5, w - 9, h - 9, 5);
  ctx.lineWidth = 1.1;
  ctx.stroke();
  ctx.fillStyle = color;
  ctx.font = `700 20px ${SERIF_FONT}`;
  ctx.textAlign = "center";
  ctx.textBaseline = "middle";
  ctx.fillText(topText, 0, -12);
  ctx.fillText(bottomText, 0, 13);
  ctx.restore();
}

function drawPaperGrain(ctx: CanvasRenderingContext2D, seedKey: string, isDark: boolean): void {
  let seed = 0;
  for (let i = 0; i < seedKey.length; i += 1) {
    seed = (seed * 31 + seedKey.charCodeAt(i)) >>> 0;
  }
  const nextRand = () => {
    seed = (seed * 1664525 + 1013904223) >>> 0;
    return seed / 4294967296;
  };
  ctx.save();
  for (let i = 0; i < 480; i += 1) {
    const px = nextRand() * POSTER_WIDTH;
    const py = nextRand() * POSTER_HEIGHT;
    const alpha = 0.015 + nextRand() * 0.025;
    ctx.fillStyle = isDark ? `rgba(255, 244, 220, ${alpha})` : `rgba(88, 69, 44, ${alpha})`;
    ctx.fillRect(px, py, 2, 2);
  }
  ctx.restore();
}

// ---------- 版式 1：宣纸书卷（暖宣纸 + 朱砂引线 + 纵向岔路足迹） ----------
function renderXuanPoster(
  ctx: CanvasRenderingContext2D,
  input: SharePosterRenderInput,
  img: HTMLImageElement | null,
): void {
  const dateLabel = formatDateBadge(input.completedAt);
  const actLabel = `第 ${Math.max(1, input.stageCount)} 幕终`;
  const genreBadge = [input.genreLabel || "故事", input.tone].filter(Boolean).join(" · ");

  const bgGrad = ctx.createLinearGradient(0, 0, 0, POSTER_HEIGHT);
  bgGrad.addColorStop(0, "#F8F2E4");
  bgGrad.addColorStop(1, "#EFE4CC");
  ctx.fillStyle = bgGrad;
  ctx.fillRect(0, 0, POSTER_WIDTH, POSTER_HEIGHT);
  drawPaperGrain(ctx, input.runId + "xuan", false);

  roundRectPath(ctx, 28, 28, POSTER_WIDTH - 56, POSTER_HEIGHT - 56, 20);
  ctx.strokeStyle = "rgba(128, 108, 76, 0.34)";
  ctx.lineWidth = 1.6;
  ctx.stroke();

  const coverX = 56;
  const coverY = 56;
  const coverW = POSTER_WIDTH - 112;
  const coverH = 480;

  ctx.save();
  roundRectPath(ctx, coverX, coverY, coverW, coverH, 18);
  ctx.clip();
  drawCoverFill(ctx, img, input.genre, coverX, coverY, coverW, coverH);
  const vignette = ctx.createLinearGradient(0, coverY, 0, coverY + coverH);
  vignette.addColorStop(0, "rgba(12, 18, 16, 0.34)");
  vignette.addColorStop(0.5, "rgba(12, 18, 16, 0.05)");
  vignette.addColorStop(1, "rgba(12, 18, 16, 0.42)");
  ctx.fillStyle = vignette;
  ctx.fillRect(coverX, coverY, coverW, coverH);
  ctx.restore();

  roundRectPath(ctx, coverX, coverY, coverW, coverH, 18);
  ctx.strokeStyle = "rgba(128, 108, 76, 0.34)";
  ctx.lineWidth = 1.5;
  ctx.stroke();

  ctx.save();
  ctx.font = `600 22px ${SANS_FONT}`;
  const badgeW = Math.min(460, ctx.measureText(genreBadge).width + 38);
  roundRectPath(ctx, coverX + 22, coverY + 22, badgeW, 44, 22);
  ctx.fillStyle = "rgba(17, 45, 39, 0.88)";
  ctx.fill();
  ctx.fillStyle = "#F5ECD8";
  ctx.textAlign = "left";
  ctx.textBaseline = "middle";
  ctx.fillText(genreBadge, coverX + 41, coverY + 45);

  const rightText = `${dateLabel} · ${actLabel}`;
  const rW = ctx.measureText(rightText).width + 34;
  const rX = coverX + coverW - 22 - rW;
  roundRectPath(ctx, rX, coverY + 22, rW, 44, 22);
  ctx.fillStyle = "rgba(12, 18, 16, 0.62)";
  ctx.fill();
  ctx.fillStyle = "#F5ECE0";
  ctx.fillText(rightText, rX + 17, coverY + 45);
  ctx.restore();

  const contentX = 74;
  const contentW = POSTER_WIDTH - contentX * 2;
  let cursorY = coverY + coverH + 44;

  ctx.save();
  ctx.fillStyle = "#1A2420";
  ctx.font = `700 50px ${SERIF_FONT}`;
  ctx.textAlign = "left";
  ctx.textBaseline = "top";
  const displayTitle = input.title ? `《${input.title.replace(/^[《「]|[》」]$/g, "")}》` : "《未命名故事》";
  for (const line of wrapLines(ctx, displayTitle, contentW, 2)) {
    ctx.fillText(line, contentX, cursorY);
    cursorY += 66;
  }
  cursorY += 14;

  ctx.font = `500 30px ${SERIF_FONT}`;
  const quoteText = (input.quote || "").trim() || "每一次选择，都在静默中改写后来的风向。";
  const quoteLines = wrapLines(ctx, `“${quoteText}”`, contentW - 58, 3);
  const quoteBoxH = Math.max(88, quoteLines.length * 46 + 34);
  roundRectPath(ctx, contentX, cursorY, contentW, quoteBoxH, 12);
  ctx.fillStyle = "rgba(23, 58, 50, 0.055)";
  ctx.fill();
  roundRectPath(ctx, contentX, cursorY, 6, quoteBoxH, 3);
  ctx.fillStyle = "#BA4F3A";
  ctx.fill();

  ctx.fillStyle = "#25302B";
  let qY = cursorY + 20;
  for (const line of quoteLines) {
    ctx.fillText(line, contentX + 28, qY);
    qY += 46;
  }
  cursorY += quoteBoxH + 34;

  const trail = input.choiceTrail.filter(Boolean).slice(0, 3);
  ctx.fillStyle = "#635E52";
  ctx.font = `600 22px ${SANS_FONT}`;
  ctx.fillText(trail.length > 0 ? "我的岔路足迹" : "本局行迹", contentX, cursorY);
  cursorY += 38;

  const nodes = [...trail, "抵达此刻结局"];
  const lineStartY = cursorY + 12;
  const stepGap = 44;
  if (nodes.length > 1) {
    ctx.strokeStyle = "rgba(26, 77, 65, 0.28)";
    ctx.lineWidth = 2.5;
    ctx.beginPath();
    ctx.moveTo(contentX + 10, lineStartY);
    ctx.lineTo(contentX + 10, lineStartY + (nodes.length - 1) * stepGap);
    ctx.stroke();
  }
  ctx.font = `500 25px ${SANS_FONT}`;
  ctx.textBaseline = "middle";
  nodes.forEach((step, idx) => {
    const ny = lineStartY + idx * stepGap;
    const isLast = idx === nodes.length - 1;
    ctx.beginPath();
    ctx.arc(contentX + 10, ny, isLast ? 8 : 6, 0, Math.PI * 2);
    ctx.fillStyle = isLast ? "#DFB774" : "#1A4D41";
    ctx.fill();
    if (isLast) {
      ctx.strokeStyle = "#1A4D41";
      ctx.lineWidth = 3;
      ctx.stroke();
    }
    ctx.fillStyle = isLast ? "#174238" : "#1A2420";
    ctx.fillText(wrapLines(ctx, step, contentW - 44, 1)[0] || step, contentX + 32, ny + 1);
  });
  ctx.restore();

  const footerTop = 1146;
  ctx.save();
  ctx.strokeStyle = "rgba(116, 98, 70, 0.25)";
  ctx.lineWidth = 1.5;
  ctx.beginPath();
  ctx.moveTo(contentX, footerTop - 22);
  ctx.lineTo(POSTER_WIDTH - contentX, footerTop - 22);
  ctx.stroke();
  ctx.restore();

  const qrSize = 186;
  const qrX = POSTER_WIDTH - contentX - qrSize;
  const qrY = footerTop + 12;
  if (input.shareUrl) {
    drawQrBadge(ctx, input.shareUrl, qrX, qrY, qrSize, "#FFFFFF", "#142722");
    ctx.save();
    ctx.fillStyle = "#635E52";
    ctx.font = `500 18px ${SANS_FONT}`;
    ctx.textAlign = "center";
    ctx.textBaseline = "top";
    ctx.fillText("扫码读完整故事", qrX + qrSize / 2, qrY + qrSize + 10);
    ctx.restore();
  }

  drawCinnabarStamp(ctx, qrX - 58, qrY + 120, "#B74331");

  const logoSize = 92;
  const logoY = footerTop + 26;
  drawBrandSealLogo(ctx, contentX, logoY, logoSize);

  ctx.save();
  const brandX = contentX + logoSize + 24;
  ctx.textAlign = "left";
  ctx.textBaseline = "top";
  ctx.fillStyle = "#1A2420";
  ctx.font = `700 38px ${SERIF_FONT}`;
  ctx.fillText("人生岔路口", brandX, logoY + 4);
  ctx.fillStyle = "#635E52";
  ctx.font = `500 22px ${SANS_FONT}`;
  ctx.fillText("每一次选择，都是另一种人生", brandX, logoY + 52);

  const traveler = `旅人 · ${(input.authorName || "看山旅人").trim().slice(0, 14)}`;
  const pillY = logoY + logoSize + 26;
  ctx.font = `600 22px ${SANS_FONT}`;
  const pillW = Math.min(390, ctx.measureText(traveler).width + 34);
  roundRectPath(ctx, contentX, pillY, pillW, 42, 21);
  ctx.fillStyle = "rgba(23, 58, 50, 0.065)";
  ctx.fill();
  ctx.strokeStyle = "rgba(128, 108, 76, 0.34)";
  ctx.lineWidth = 1.2;
  ctx.stroke();
  ctx.fillStyle = "#174238";
  ctx.textBaseline = "middle";
  ctx.fillText(traveler, contentX + 17, pillY + 22);
  ctx.restore();
}

// ---------- 版式 2：暗夜电影（电影节居中对称构图 + 全出血融边剧照 + 鎏金题跋） ----------
function renderCinemaPoster(
  ctx: CanvasRenderingContext2D,
  input: SharePosterRenderInput,
  img: HTMLImageElement | null,
): void {
  const dateLabel = formatDateBadge(input.completedAt);
  const actLabel = `ACT ${String(Math.max(1, input.stageCount)).padStart(2, "0")}`;
  const genreBadge = [input.genreLabel || "故事", input.tone].filter(Boolean).join(" · ");

  const bgGrad = ctx.createLinearGradient(0, 0, 0, POSTER_HEIGHT);
  bgGrad.addColorStop(0, "#091012");
  bgGrad.addColorStop(1, "#101E21");
  ctx.fillStyle = bgGrad;
  ctx.fillRect(0, 0, POSTER_WIDTH, POSTER_HEIGHT);
  drawPaperGrain(ctx, input.runId + "cinema", true);

  // 全出血剧照融边
  const coverH = 660;
  ctx.save();
  drawCoverFill(ctx, img, input.genre, 0, 0, POSTER_WIDTH, coverH);
  const topFade = ctx.createLinearGradient(0, 0, 0, 180);
  topFade.addColorStop(0, "rgba(9, 16, 18, 0.88)");
  topFade.addColorStop(1, "rgba(9, 16, 18, 0)");
  ctx.fillStyle = topFade;
  ctx.fillRect(0, 0, POSTER_WIDTH, 180);

  const bottomFade = ctx.createLinearGradient(0, 290, 0, coverH);
  bottomFade.addColorStop(0, "rgba(9, 16, 18, 0)");
  bottomFade.addColorStop(0.68, "rgba(9, 16, 18, 0.72)");
  bottomFade.addColorStop(1, "#0B1315");
  ctx.fillStyle = bottomFade;
  ctx.fillRect(0, 290, POSTER_WIDTH, coverH - 290);
  ctx.restore();

  // 电影天眉
  ctx.save();
  ctx.strokeStyle = "rgba(223, 183, 116, 0.36)";
  ctx.lineWidth = 1.2;
  ctx.strokeRect(30, 30, POSTER_WIDTH - 60, POSTER_HEIGHT - 60);

  ctx.fillStyle = "rgba(223, 183, 116, 0.88)";
  ctx.font = `600 18px ${MONO_FONT}`;
  ctx.textBaseline = "middle";
  ctx.textAlign = "left";
  ctx.fillText("A LIFE CROSSROADS FILM", 62, 62);
  ctx.textAlign = "right";
  ctx.fillText(`${dateLabel}  /  ${actLabel}`, POSTER_WIDTH - 62, 62);
  ctx.beginPath();
  ctx.moveTo(62, 84);
  ctx.lineTo(POSTER_WIDTH - 62, 84);
  ctx.strokeStyle = "rgba(223, 183, 116, 0.28)";
  ctx.stroke();

  // 剧照下方居中题材标牌
  ctx.font = `600 21px ${SANS_FONT}`;
  const gW = Math.min(440, ctx.measureText(genreBadge).width + 44);
  roundRectPath(ctx, (POSTER_WIDTH - gW) / 2, 578, gW, 42, 21);
  ctx.fillStyle = "rgba(12, 22, 24, 0.85)";
  ctx.fill();
  ctx.strokeStyle = "rgba(223, 183, 116, 0.52)";
  ctx.lineWidth = 1.2;
  ctx.stroke();
  ctx.fillStyle = "#EAD09F";
  ctx.textAlign = "center";
  ctx.fillText(genreBadge, POSTER_WIDTH / 2, 600);

  // 居中大字片名
  let cursorY = 656;
  ctx.fillStyle = "#FAF3E4";
  ctx.font = `700 54px ${SERIF_FONT}`;
  ctx.textBaseline = "top";
  const cleanTitle = (input.title || "未命名故事").replace(/^[《「]|[》」]$/g, "");
  for (const line of wrapLines(ctx, cleanTitle, 880, 2)) {
    ctx.fillText(line, POSTER_WIDTH / 2, cursorY);
    cursorY += 70;
  }

  // 鎏金装饰短线
  cursorY += 12;
  ctx.beginPath();
  ctx.moveTo(POSTER_WIDTH / 2 - 140, cursorY);
  ctx.lineTo(POSTER_WIDTH / 2 + 140, cursorY);
  ctx.strokeStyle = "rgba(223, 183, 116, 0.65)";
  ctx.lineWidth = 2;
  ctx.stroke();
  cursorY += 32;

  // 居中题跋金句（前后对角角标）
  ctx.font = `500 31px ${SERIF_FONT}`;
  const quoteText = (input.quote || "").trim() || "每一次选择，都在静默中改写后来的风向。";
  const qLines = wrapLines(ctx, quoteText, 780, 3);
  const qHeight = qLines.length * 48;
  const qLeft = 110;
  const qRight = POSTER_WIDTH - 110;
  ctx.strokeStyle = "rgba(223, 183, 116, 0.55)";
  ctx.lineWidth = 2;
  ctx.beginPath();
  ctx.moveTo(qLeft, cursorY + 18);
  ctx.lineTo(qLeft, cursorY - 6);
  ctx.lineTo(qLeft + 24, cursorY - 6);
  ctx.moveTo(qRight - 24, cursorY + qHeight + 10);
  ctx.lineTo(qRight, cursorY + qHeight + 10);
  ctx.lineTo(qRight, cursorY + qHeight - 14);
  ctx.stroke();

  ctx.fillStyle = "#E8D7B4";
  for (const line of qLines) {
    ctx.fillText(line, POSTER_WIDTH / 2, cursorY);
    cursorY += 48;
  }

  // 横排星迹胶囊（与宣纸的纵向树完全不同）
  const trail = input.choiceTrail.filter(Boolean).slice(0, 3);
  const pills = [...trail, "终幕"];
  let pxY = Math.max(cursorY + 34, 1020);
  ctx.font = `500 22px ${SANS_FONT}`;
  ctx.fillStyle = "#8BA09B";
  ctx.textBaseline = "middle";
  ctx.fillText("—  STORY TIMELINE  —", POSTER_WIDTH / 2, pxY);
  pxY += 42;

  ctx.textAlign = "left";
  ctx.font = `500 22px ${SANS_FONT}`;
  const rowItems = pills.slice(0, 3);
  const colW = 286;
  const startX = (POSTER_WIDTH - rowItems.length * colW - (rowItems.length - 1) * 16) / 2;
  rowItems.forEach((step, idx) => {
    const bx = startX + idx * (colW + 16);
    roundRectPath(ctx, bx, pxY - 22, colW, 44, 22);
    ctx.fillStyle = idx === rowItems.length - 1 && trail.length < 3 ? "rgba(223, 183, 116, 0.16)" : "rgba(255, 255, 255, 0.06)";
    ctx.fill();
    ctx.strokeStyle = "rgba(223, 183, 116, 0.32)";
    ctx.lineWidth = 1;
    ctx.stroke();
    ctx.fillStyle = "#EAD09F";
    const label = `${idx + 1}. ${wrapLines(ctx, step, colW - 58, 1)[0] || step}`;
    ctx.fillText(label, bx + 18, pxY + 1);
  });

  // 底部影展落款
  const footerY = 1164;
  ctx.beginPath();
  ctx.moveTo(62, footerY - 22);
  ctx.lineTo(POSTER_WIDTH - 62, footerY - 22);
  ctx.strokeStyle = "rgba(223, 183, 116, 0.24)";
  ctx.stroke();

  const qrSize = 176;
  const qrX = POSTER_WIDTH - 70 - qrSize;
  if (input.shareUrl) {
    drawQrBadge(ctx, input.shareUrl, qrX, footerY + 6, qrSize, "#FAF3E4", "#0E181A", 12, "#DFB774", 2);
    ctx.fillStyle = "#A5B0AA";
    ctx.font = `500 18px ${SANS_FONT}`;
    ctx.textAlign = "center";
    ctx.textBaseline = "top";
    ctx.fillText("扫码读全片", qrX + qrSize / 2, footerY + qrSize + 14);
  }

  drawCinnabarStamp(ctx, qrX - 58, footerY + 108, "#DFB774", "终幕", "特映");

  drawBrandSealLogo(ctx, 70, footerY + 14, 90);
  ctx.textAlign = "left";
  ctx.fillStyle = "#FAF3E4";
  ctx.font = `700 38px ${SERIF_FONT}`;
  ctx.fillText("人生岔路口", 182, footerY + 18);
  ctx.fillStyle = "#A5B0AA";
  ctx.font = `500 22px ${SANS_FONT}`;
  ctx.fillText("每一次选择，都是另一种人生", 182, footerY + 68);
  ctx.fillStyle = "#DFB774";
  ctx.font = `600 22px ${MONO_FONT}`;
  ctx.fillText(`PRESENTED FOR  ${(input.authorName || "看山旅人").trim().slice(0, 14)}`, 70, footerY + 132);
  ctx.restore();
}

// ---------- 版式 3：粗野画报（复刻小游戏 Neo-Brutalist Editorial Web 五色视觉） ----------
function renderBrutalistPoster(
  ctx: CanvasRenderingContext2D,
  input: SharePosterRenderInput,
  img: HTMLImageElement | null,
): void {
  const INK = "#161514";
  const PAPER = "#FFF3DF";
  const YELLOW = "#EEFF53";
  const BLUE = "#ABD0FF";
  const RED = "#FA4437";

  const dateLabel = formatDateBadge(input.completedAt);
  const serial = input.runId.replace(/^run-?/i, "").slice(0, 6).toUpperCase() || "000001";
  const genreBadge = [input.genreLabel || "故事", input.tone].filter(Boolean).join(" / ");

  // 1. 炭黑网格舞台底
  ctx.fillStyle = INK;
  ctx.fillRect(0, 0, POSTER_WIDTH, POSTER_HEIGHT);
  ctx.save();
  ctx.strokeStyle = "rgba(255, 243, 223, 0.09)";
  ctx.lineWidth = 1;
  for (let gx = 0; gx <= POSTER_WIDTH; gx += 36) {
    ctx.beginPath();
    ctx.moveTo(gx, 0);
    ctx.lineTo(gx, POSTER_HEIGHT);
    ctx.stroke();
  }
  for (let gy = 0; gy <= POSTER_HEIGHT; gy += 36) {
    ctx.beginPath();
    ctx.moveTo(0, gy);
    ctx.lineTo(POSTER_WIDTH, gy);
    ctx.stroke();
  }
  ctx.restore();

  // 2. 主海报纸白卡片（朱红硬偏移阴影 + 全直角粗黑框 + 顶部 16px 荧光黄撞色带）
  const px = 46;
  const py = 54;
  const pw = POSTER_WIDTH - 104;
  const ph = POSTER_HEIGHT - 114;

  ctx.fillStyle = RED;
  ctx.fillRect(px + 14, py + 14, pw, ph);
  ctx.fillStyle = PAPER;
  ctx.fillRect(px, py, pw, ph);
  ctx.fillStyle = YELLOW;
  ctx.fillRect(px, py, pw, 18);
  ctx.strokeStyle = INK;
  ctx.lineWidth = 5;
  ctx.strokeRect(px, py, pw, ph);
  ctx.beginPath();
  ctx.moveTo(px, py + 18);
  ctx.lineTo(px + pw, py + 18);
  ctx.stroke();

  // 右上角小游戏标志性荧光黄十字准星方块
  const crossSize = 62;
  const cxBox = px + pw - crossSize + 18;
  const cyBox = py - 18;
  ctx.fillStyle = INK;
  ctx.fillRect(cxBox + 6, cyBox + 6, crossSize, crossSize);
  ctx.fillStyle = YELLOW;
  ctx.fillRect(cxBox, cyBox, crossSize, crossSize);
  ctx.strokeStyle = INK;
  ctx.lineWidth = 4;
  ctx.strokeRect(cxBox, cyBox, crossSize, crossSize);
  ctx.beginPath();
  ctx.moveTo(cxBox + crossSize / 2, cyBox);
  ctx.lineTo(cxBox + crossSize / 2, cyBox + crossSize);
  ctx.moveTo(cxBox, cyBox + crossSize / 2);
  ctx.lineTo(cxBox + crossSize, cyBox + crossSize / 2);
  ctx.lineWidth = 2.5;
  ctx.stroke();

  // 3. 报头标签行（L 形折角标 + 单色代码 + 朱红题材贴纸 + 冰蓝幕数贴纸）
  const innerX = px + 36;
  const innerW = pw - 72;
  ctx.save();
  ctx.fillStyle = INK;
  ctx.beginPath();
  ctx.moveTo(innerX, py + 44);
  ctx.lineTo(innerX + 26, py + 44);
  ctx.lineTo(innerX + 26, py + 58);
  ctx.lineTo(innerX + 14, py + 58);
  ctx.lineTo(innerX + 14, py + 70);
  ctx.lineTo(innerX, py + 70);
  ctx.closePath();
  ctx.fill();

  ctx.font = `700 22px ${MONO_FONT}`;
  ctx.textBaseline = "middle";
  ctx.textAlign = "left";
  ctx.fillText(`ISSUE NO.${serial} // ${dateLabel}`, innerX + 38, py + 58);

  const actTag = `${Math.max(1, input.stageCount)} ACTS CLEAR`;
  ctx.font = `800 20px ${MONO_FONT}`;
  const actW = ctx.measureText(actTag).width + 26;
  const actX = innerX + innerW - actW - 18;
  ctx.fillStyle = INK;
  ctx.fillRect(actX + 4, py + 42, actW, 34);
  ctx.fillStyle = BLUE;
  ctx.fillRect(actX, py + 38, actW, 34);
  ctx.strokeStyle = INK;
  ctx.lineWidth = 3;
  ctx.strokeRect(actX, py + 38, actW, 34);
  ctx.fillStyle = INK;
  ctx.fillText(actTag, actX + 13, py + 56);

  // 4. 剧照硬框图
  const imgX = innerX;
  const imgY = py + 94;
  const imgW = innerW;
  const imgH = 384;
  ctx.fillStyle = INK;
  ctx.fillRect(imgX + 10, imgY + 10, imgW, imgH);
  ctx.save();
  ctx.beginPath();
  ctx.rect(imgX, imgY, imgW, imgH);
  ctx.clip();
  drawCoverFill(ctx, img, input.genre, imgX, imgY, imgW, imgH);
  // 微弱半调网格压印效果
  ctx.fillStyle = "rgba(22, 21, 20, 0.14)";
  ctx.fillRect(imgX, imgY, imgW, imgH);
  ctx.restore();
  ctx.strokeStyle = INK;
  ctx.lineWidth = 4.5;
  ctx.strokeRect(imgX, imgY, imgW, imgH);

  // 左下朱红贴纸
  ctx.font = `700 22px ${SANS_FONT}`;
  const redW = Math.min(440, ctx.measureText(genreBadge).width + 32);
  ctx.fillStyle = INK;
  ctx.fillRect(imgX + 18 + 5, imgY + imgH - 58 + 5, redW, 42);
  ctx.fillStyle = RED;
  ctx.fillRect(imgX + 18, imgY + imgH - 58, redW, 42);
  ctx.strokeStyle = INK;
  ctx.lineWidth = 3;
  ctx.strokeRect(imgX + 18, imgY + imgH - 58, redW, 42);
  ctx.fillStyle = "#FFFFFF";
  ctx.fillText(genreBadge, imgX + 34, imgY + imgH - 36);

  // 5. 标题大字
  let curY = imgY + imgH + 34;
  ctx.fillStyle = INK;
  ctx.font = `900 50px ${SANS_FONT}`;
  ctx.textBaseline = "top";
  const cleanTitle = (input.title || "未命名故事").replace(/^[《「]|[》」]$/g, "");
  for (const line of wrapLines(ctx, cleanTitle, innerW, 2)) {
    ctx.fillText(line, innerX, curY);
    curY += 64;
  }
  curY += 12;

  // 6. 荧光黄硬边通关判词块
  ctx.font = `700 29px ${SANS_FONT}`;
  const quoteText = (input.quote || "").trim() || "每一次选择，都在静默中改写后来的风向。";
  const qLines = wrapLines(ctx, quoteText, innerW - 56, 3);
  const qBoxH = Math.max(88, qLines.length * 42 + 34);
  ctx.fillStyle = INK;
  ctx.fillRect(innerX + 8, curY + 8, innerW, qBoxH);
  ctx.fillStyle = YELLOW;
  ctx.fillRect(innerX, curY, innerW, qBoxH);
  ctx.strokeStyle = INK;
  ctx.lineWidth = 4;
  ctx.strokeRect(innerX, curY, innerW, qBoxH);

  ctx.fillStyle = INK;
  let qY = curY + 18;
  for (const line of qLines) {
    ctx.fillText(line, innerX + 24, qY);
    qY += 42;
  }
  curY += qBoxH + 28;

  // 7. 编号抉择足迹方块列表
  const trail = input.choiceTrail.filter(Boolean).slice(0, 3);
  const steps = [...trail, "达成结局 // FINISH"];
  const stepH = 42;
  steps.slice(0, 4).forEach((step, idx) => {
    const sy = curY + idx * (stepH + 10);
    const isLast = idx === steps.length - 1;
    // 左号牌
    ctx.fillStyle = INK;
    ctx.fillRect(innerX, sy, 54, stepH);
    ctx.fillStyle = isLast ? RED : YELLOW;
    ctx.font = `800 20px ${MONO_FONT}`;
    ctx.textAlign = "center";
    ctx.textBaseline = "middle";
    ctx.fillText(isLast ? "★" : `0${idx + 1}`, innerX + 27, sy + stepH / 2 + 1);

    // 右内容栏
    ctx.fillStyle = isLast ? BLUE : "#FFFFFF";
    ctx.fillRect(innerX + 54, sy, innerW - 54, stepH);
    ctx.strokeStyle = INK;
    ctx.lineWidth = 3.5;
    ctx.strokeRect(innerX, sy, innerW, stepH);

    ctx.fillStyle = INK;
    ctx.textAlign = "left";
    ctx.font = `700 22px ${SANS_FONT}`;
    ctx.fillText(wrapLines(ctx, step, innerW - 92, 1)[0] || step, innerX + 72, sy + stepH / 2 + 1);
  });

  // 8. 底部硬边框通栏（Logo + 署名 + 二维码 + CLEAR 印章）
  const footY = py + ph - 216;
  ctx.beginPath();
  ctx.moveTo(px, footY);
  ctx.lineTo(px + pw, footY);
  ctx.strokeStyle = INK;
  ctx.lineWidth = 4.5;
  ctx.stroke();

  const qrSize = 172;
  const qrX = px + pw - 36 - qrSize;
  const qrY = footY + 22;
  if (input.shareUrl) {
    ctx.fillStyle = INK;
    ctx.fillRect(qrX + 6, qrY + 6, qrSize, qrSize);
    drawQrBadge(ctx, input.shareUrl, qrX, qrY, qrSize, "#FFFFFF", INK, 0, INK, 4);
  }

  // 朱红斜切 CLEAR 标签章
  ctx.save();
  ctx.translate(qrX - 58, footY + 114);
  ctx.rotate((-7 * Math.PI) / 180);
  ctx.fillStyle = RED;
  ctx.fillRect(-46, -24, 92, 48);
  ctx.strokeStyle = INK;
  ctx.lineWidth = 3.5;
  ctx.strokeRect(-46, -24, 92, 48);
  ctx.fillStyle = "#FFFFFF";
  ctx.font = `900 21px ${MONO_FONT}`;
  ctx.textAlign = "center";
  ctx.textBaseline = "middle";
  ctx.fillText("CLEAR", 0, 1);
  ctx.restore();

  // 左下 Logo 与品牌名
  const logoX = innerX;
  const logoY = footY + 26;
  ctx.fillStyle = YELLOW;
  ctx.fillRect(logoX + 6, logoY + 6, 86, 86);
  drawBrandSealLogo(ctx, logoX, logoY, 86, true);
  ctx.strokeStyle = INK;
  ctx.lineWidth = 3.5;
  ctx.strokeRect(logoX, logoY, 86, 86);

  ctx.textAlign = "left";
  ctx.textBaseline = "top";
  ctx.fillStyle = INK;
  ctx.font = `900 38px ${SANS_FONT}`;
  ctx.fillText("人生岔路口", logoX + 108, logoY + 4);
  ctx.font = `600 20px ${SANS_FONT}`;
  ctx.fillStyle = "#4E473F";
  ctx.fillText("每一次选择，都是另一种人生", logoX + 108, logoY + 52);

  // 旅人白纸卡条
  const playerTxt = `PLAYER // ${(input.authorName || "看山旅人").trim().slice(0, 14)}`;
  ctx.font = `700 20px ${MONO_FONT}`;
  const pW = Math.min(420, ctx.measureText(playerTxt).width + 28);
  const pY = logoY + 112;
  ctx.fillStyle = INK;
  ctx.fillRect(logoX + 5, pY + 5, pW, 38);
  ctx.fillStyle = BLUE;
  ctx.fillRect(logoX, pY, pW, 38);
  ctx.strokeStyle = INK;
  ctx.lineWidth = 3;
  ctx.strokeRect(logoX, pY, pW, 38);
  ctx.fillStyle = INK;
  ctx.textBaseline = "middle";
  ctx.fillText(playerTxt, logoX + 14, pY + 20);
  ctx.restore();
}

// ---------- 版式 4：暗黑传说（炉石传说恐怖/暗黑秘典卡面灵感） ----------
function renderHearthstonePoster(
  ctx: CanvasRenderingContext2D,
  input: SharePosterRenderInput,
  img: HTMLImageElement | null,
): void {
  const actCount = Math.max(1, input.stageCount);
  const genreBadge = [input.genreLabel || "传说", input.tone].filter(Boolean).join(" · ");

  // 1. 深渊暗黑石纹背景
  const outerBg = ctx.createRadialGradient(540, 420, 80, 540, 720, 920);
  outerBg.addColorStop(0, "#231218");
  outerBg.addColorStop(0.55, "#110B10");
  outerBg.addColorStop(1, "#070508");
  ctx.fillStyle = outerBg;
  ctx.fillRect(0, 0, POSTER_WIDTH, POSTER_HEIGHT);
  drawPaperGrain(ctx, input.runId + "hs", true);

  // 2. 金属浮雕卡身（多层暗金与玄铁包边）
  const cx = 42;
  const cy = 54;
  const cw = POSTER_WIDTH - 84;
  const ch = POSTER_HEIGHT - 96;

  const goldRimGrad = ctx.createLinearGradient(cx, cy, cx + cw, cy + ch);
  goldRimGrad.addColorStop(0, "#DFB774");
  goldRimGrad.addColorStop(0.35, "#78572A");
  goldRimGrad.addColorStop(0.7, "#C89B54");
  goldRimGrad.addColorStop(1, "#5A3E1B");

  roundRectPath(ctx, cx - 6, cy - 6, cw + 12, ch + 12, 46);
  ctx.fillStyle = goldRimGrad;
  ctx.fill();

  const cardBodyGrad = ctx.createLinearGradient(0, cy, 0, cy + ch);
  cardBodyGrad.addColorStop(0, "#23181C");
  cardBodyGrad.addColorStop(0.5, "#1A1216");
  cardBodyGrad.addColorStop(1, "#120C10");
  roundRectPath(ctx, cx, cy, cw, ch, 42);
  ctx.fillStyle = cardBodyGrad;
  ctx.fill();
  ctx.strokeStyle = "rgba(255, 224, 160, 0.25)";
  ctx.lineWidth = 2;
  ctx.stroke();

  // 四角古铜铆钉
  const rivets: [number, number][] = [
    [cx + 34, cy + 34],
    [cx + cw - 34, cy + 34],
    [cx + 34, cy + ch - 34],
    [cx + cw - 34, cy + ch - 34],
  ];
  for (const [rx, ry] of rivets) {
    ctx.beginPath();
    ctx.arc(rx, ry, 10, 0, Math.PI * 2);
    ctx.fillStyle = goldRimGrad;
    ctx.fill();
    ctx.strokeStyle = "#160D0F";
    ctx.lineWidth = 2;
    ctx.stroke();
  }

  // 3. 顶部传说龙冠尖翼饰（环抱中央椭圆画框上方）
  const ovalCx = 540;
  const ovalCy = 368;
  const ovalRx = 312;
  const ovalRy = 250;

  ctx.save();
  ctx.fillStyle = goldRimGrad;
  ctx.strokeStyle = "#2E1C0C";
  ctx.lineWidth = 3;
  // 左翼龙刺
  ctx.beginPath();
  ctx.moveTo(ovalCx - 338, ovalCy - 30);
  ctx.quadraticCurveTo(ovalCx - 355, 118, ovalCx - 178, 72);
  ctx.quadraticCurveTo(ovalCx - 90, 48, ovalCx, 36);
  ctx.quadraticCurveTo(ovalCx + 90, 48, ovalCx + 178, 72);
  ctx.quadraticCurveTo(ovalCx + 355, 118, ovalCx + 338, ovalCy - 30);
  ctx.lineTo(ovalCx + 278, ovalCy - 20);
  ctx.quadraticCurveTo(ovalCx, 102, ovalCx - 278, ovalCy - 20);
  ctx.closePath();
  ctx.fill();
  ctx.stroke();

  // 冠顶暗红宝珠
  ctx.beginPath();
  ctx.arc(ovalCx, 72, 16, 0, Math.PI * 2);
  ctx.fillStyle = "#B53226";
  ctx.fill();
  ctx.strokeStyle = "#F0CE89";
  ctx.lineWidth = 2.5;
  ctx.stroke();
  ctx.restore();

  // 4. 中央巨型椭圆剧照画框
  ctx.save();
  ctx.beginPath();
  ctx.ellipse(ovalCx, ovalCy, ovalRx + 14, ovalRy + 14, 0, 0, Math.PI * 2);
  ctx.fillStyle = goldRimGrad;
  ctx.fill();
  ctx.strokeStyle = "#120A0D";
  ctx.lineWidth = 4;
  ctx.stroke();

  ctx.beginPath();
  ctx.ellipse(ovalCx, ovalCy, ovalRx, ovalRy, 0, 0, Math.PI * 2);
  ctx.clip();
  drawCoverFill(
    ctx,
    img,
    input.genre,
    ovalCx - ovalRx,
    ovalCy - ovalRy,
    ovalRx * 2,
    ovalRy * 2,
  );
  // 暗黑恐怖蚀边暗角
  const innerShade = ctx.createRadialGradient(
    ovalCx,
    ovalCy - 20,
    ovalRx * 0.42,
    ovalCx,
    ovalCy,
    ovalRx * 1.05,
  );
  innerShade.addColorStop(0, "rgba(10, 6, 10, 0)");
  innerShade.addColorStop(0.75, "rgba(16, 8, 12, 0.28)");
  innerShade.addColorStop(1, "rgba(10, 4, 8, 0.84)");
  ctx.fillStyle = innerShade;
  ctx.fillRect(ovalCx - ovalRx, ovalCy - ovalRy, ovalRx * 2, ovalRy * 2);
  ctx.restore();

  ctx.save();
  ctx.beginPath();
  ctx.ellipse(ovalCx, ovalCy, ovalRx, ovalRy, 0, 0, Math.PI * 2);
  ctx.strokeStyle = "#F0D18D";
  ctx.lineWidth = 2.5;
  ctx.stroke();
  ctx.restore();

  // 5. 左上角切面法力水晶（显示本局幕数）
  const gemX = 128;
  const gemY = 148;
  const gemR = 62;
  ctx.save();
  ctx.beginPath();
  for (let i = 0; i < 6; i += 1) {
    const angle = (Math.PI / 3) * i - Math.PI / 6;
    const gx = gemX + Math.cos(angle) * (gemR + 8);
    const gy = gemY + Math.sin(angle) * (gemR + 8);
    if (i === 0) ctx.moveTo(gx, gy);
    else ctx.lineTo(gx, gy);
  }
  ctx.closePath();
  ctx.fillStyle = "#B8C7D6";
  ctx.fill();
  ctx.strokeStyle = "#161B26";
  ctx.lineWidth = 4;
  ctx.stroke();

  const crystalGrad = ctx.createLinearGradient(gemX - gemR, gemY - gemR, gemX + gemR, gemY + gemR);
  crystalGrad.addColorStop(0, "#75D2FF");
  crystalGrad.addColorStop(0.45, "#2373E6");
  crystalGrad.addColorStop(1, "#122E78");
  ctx.beginPath();
  for (let i = 0; i < 6; i += 1) {
    const angle = (Math.PI / 3) * i - Math.PI / 6;
    const gx = gemX + Math.cos(angle) * gemR;
    const gy = gemY + Math.sin(angle) * gemR;
    if (i === 0) ctx.moveTo(gx, gy);
    else ctx.lineTo(gx, gy);
  }
  ctx.closePath();
  ctx.fillStyle = crystalGrad;
  ctx.fill();

  // 水晶高光棱面
  ctx.fillStyle = "rgba(255, 255, 255, 0.24)";
  ctx.beginPath();
  ctx.moveTo(gemX, gemY - gemR);
  ctx.lineTo(gemX + gemR * 0.86, gemY - gemR * 0.5);
  ctx.lineTo(gemX, gemY - 6);
  ctx.lineTo(gemX - gemR * 0.86, gemY - gemR * 0.5);
  ctx.closePath();
  ctx.fill();

  ctx.fillStyle = "#FFFFFF";
  ctx.font = `900 50px ${SANS_FONT}`;
  ctx.textAlign = "center";
  ctx.textBaseline = "middle";
  ctx.shadowColor = "rgba(0, 0, 0, 0.78)";
  ctx.shadowBlur = 8;
  ctx.fillText(String(actCount), gemX, gemY - 4);
  ctx.shadowBlur = 0;
  ctx.font = `700 16px ${SANS_FONT}`;
  ctx.fillStyle = "#DCEFFF";
  ctx.fillText("幕终", gemX, gemY + 32);
  ctx.restore();

  // 6. 横跨画框底部的卷轴名牌（故事标题）
  const banX = 114;
  const banY = 562;
  const banW = POSTER_WIDTH - 228;
  const banH = 92;
  ctx.save();
  // 卷轴两侧折耳
  ctx.fillStyle = "#2A0E12";
  ctx.beginPath();
  ctx.moveTo(banX - 36, banY + 14);
  ctx.lineTo(banX + 12, banY + 14);
  ctx.lineTo(banX + 12, banY + banH + 10);
  ctx.lineTo(banX - 24, banY + banH + 10);
  ctx.closePath();
  ctx.fill();
  ctx.beginPath();
  ctx.moveTo(banX + banW + 36, banY + 14);
  ctx.lineTo(banX + banW - 12, banY + 14);
  ctx.lineTo(banX + banW - 12, banY + banH + 10);
  ctx.lineTo(banX + banW + 24, banY + banH + 10);
  ctx.closePath();
  ctx.fill();

  const ribbonGrad = ctx.createLinearGradient(banX, banY, banX, banY + banH);
  ribbonGrad.addColorStop(0, "#4F1820");
  ribbonGrad.addColorStop(0.5, "#320D13");
  ribbonGrad.addColorStop(1, "#22080C");
  roundRectPath(ctx, banX, banY, banW, banH, 16);
  ctx.fillStyle = ribbonGrad;
  ctx.fill();
  ctx.strokeStyle = "#DFB774";
  ctx.lineWidth = 3.5;
  ctx.stroke();

  const cleanTitle = (input.title || "未命名故事").replace(/^[《「]|[》」]$/g, "");
  ctx.fillStyle = "#FDF2D6";
  ctx.textAlign = "center";
  ctx.textBaseline = "middle";
  ctx.shadowColor = "rgba(0, 0, 0, 0.85)";
  ctx.shadowBlur = 6;
  const titleFontSize = cleanTitle.length > 13 ? 34 : 42;
  ctx.font = `700 ${titleFontSize}px ${SERIF_FONT}`;
  const tLine = wrapLines(ctx, cleanTitle, banW - 56, 1)[0] || cleanTitle;
  ctx.fillText(tLine, POSTER_WIDTH / 2, banY + banH / 2 + 1);
  ctx.restore();

  // 7. 正中传说橙色稀有度宝石
  const rarCx = 540;
  const rarCy = 678;
  ctx.save();
  ctx.beginPath();
  ctx.moveTo(rarCx, rarCy - 24);
  ctx.lineTo(rarCx + 34, rarCy);
  ctx.lineTo(rarCx, rarCy + 24);
  ctx.lineTo(rarCx - 34, rarCy);
  ctx.closePath();
  ctx.fillStyle = goldRimGrad;
  ctx.fill();
  ctx.strokeStyle = "#160D0F";
  ctx.lineWidth = 3;
  ctx.stroke();

  const legGem = ctx.createRadialGradient(rarCx - 4, rarCy - 5, 2, rarCx, rarCy, 22);
  legGem.addColorStop(0, "#FFE28A");
  legGem.addColorStop(0.55, "#FF8A1F");
  legGem.addColorStop(1, "#9E3107");
  ctx.beginPath();
  ctx.moveTo(rarCx, rarCy - 17);
  ctx.lineTo(rarCx + 24, rarCy);
  ctx.lineTo(rarCx, rarCy + 17);
  ctx.lineTo(rarCx - 24, rarCy);
  ctx.closePath();
  ctx.fillStyle = legGem;
  ctx.fill();
  ctx.restore();

  // 8. 暗影古羊皮卡面描述石板（通关判词 + 抉择铭文）
  const boxX = 114;
  const boxY = 716;
  const boxW = POSTER_WIDTH - 228;
  const boxH = 382;
  ctx.save();
  const stoneGrad = ctx.createLinearGradient(0, boxY, 0, boxY + boxH);
  stoneGrad.addColorStop(0, "#2A201D");
  stoneGrad.addColorStop(1, "#1D1514");
  roundRectPath(ctx, boxX, boxY, boxW, boxH, 22);
  ctx.fillStyle = stoneGrad;
  ctx.fill();
  ctx.strokeStyle = "#8C6936";
  ctx.lineWidth = 3;
  ctx.stroke();

  roundRectPath(ctx, boxX + 10, boxY + 10, boxW - 20, boxH - 20, 16);
  ctx.strokeStyle = "rgba(223, 183, 116, 0.25)";
  ctx.lineWidth = 1.2;
  ctx.stroke();

  ctx.textAlign = "center";
  ctx.textBaseline = "middle";
  ctx.fillStyle = "#C99F59";
  ctx.font = `700 20px ${SERIF_FONT}`;
  ctx.fillText(`〔 ${genreBadge} · 终末判词 〕`, POSTER_WIDTH / 2, boxY + 42);

  // 判词正文
  const quoteText = (input.quote || "").trim() || "每一次选择，都在静默中改写后来的风向。";
  ctx.font = `600 31px ${SERIF_FONT}`;
  ctx.fillStyle = "#F7E9C8";
  const qLines = wrapLines(ctx, quoteText, boxW - 92, 3);
  const startQy = boxY + 86 + (qLines.length <= 2 ? 20 : 0);
  ctx.textBaseline = "top";
  qLines.forEach((line, idx) => {
    ctx.fillText(line, POSTER_WIDTH / 2, startQy + idx * 46);
  });

  // 细分割线 + 抉择铭文
  const divY = boxY + 242;
  ctx.beginPath();
  ctx.moveTo(boxX + 64, divY);
  ctx.lineTo(boxX + boxW - 64, divY);
  ctx.strokeStyle = "rgba(223, 183, 116, 0.3)";
  ctx.lineWidth = 1.2;
  ctx.stroke();

  const trail = input.choiceTrail.filter(Boolean).slice(0, 3);
  const chronicle = trail.length > 0 ? trail.map((t) => `◆ ${t}`).join("   ") : "◆ 一念成章 · 尘埃落定";
  ctx.fillStyle = "#C6B69C";
  ctx.font = `500 22px ${SANS_FONT}`;
  const cLines = wrapLines(ctx, chronicle, boxW - 88, 2);
  cLines.forEach((line, idx) => {
    ctx.fillText(line, POSTER_WIDTH / 2, divY + 22 + idx * 36);
  });
  ctx.restore();

  // 9. 左右双角属性徽章（左下抉择数 / 右下终局徽）
  const trailCount = Math.max(1, input.choiceTrail.filter(Boolean).length);
  ctx.save();
  // 左徽章（古铜八角星标）
  const lbX = 114;
  const lbY = 1084;
  ctx.beginPath();
  ctx.arc(lbX, lbY, 44, 0, Math.PI * 2);
  ctx.fillStyle = "#A36824";
  ctx.fill();
  ctx.strokeStyle = "#DFB774";
  ctx.lineWidth = 4;
  ctx.stroke();
  ctx.fillStyle = "#FFF4D9";
  ctx.textAlign = "center";
  ctx.textBaseline = "middle";
  ctx.font = `900 32px ${SANS_FONT}`;
  ctx.fillText(String(trailCount), lbX, lbY - 6);
  ctx.font = `700 15px ${SANS_FONT}`;
  ctx.fillText("抉择", lbX, lbY + 22);

  // 右徽章（猩红盾标）
  const rbX = POSTER_WIDTH - 114;
  const rbY = 1084;
  ctx.beginPath();
  ctx.moveTo(rbX - 40, rbY - 34);
  ctx.lineTo(rbX + 40, rbY - 34);
  ctx.lineTo(rbX + 40, rbY + 6);
  ctx.quadraticCurveTo(rbX + 36, rbY + 34, rbX, rbY + 46);
  ctx.quadraticCurveTo(rbX - 36, rbY + 34, rbX - 40, rbY + 6);
  ctx.closePath();
  ctx.fillStyle = "#8C1E1B";
  ctx.fill();
  ctx.strokeStyle = "#DFB774";
  ctx.lineWidth = 4;
  ctx.stroke();
  ctx.fillStyle = "#FFF4D9";
  ctx.font = `700 21px ${SERIF_FONT}`;
  ctx.fillText("终局", rbX, rbY - 4);
  ctx.font = `600 14px ${MONO_FONT}`;
  ctx.fillText("END", rbX, rbY + 20);
  ctx.restore();

  // 10. 卡底暗金托盘（Logo + 品牌名 + 旅人 + 二维码）
  const footY = 1166;
  const qrSize = 164;
  const qrX = POSTER_WIDTH - 96 - qrSize;
  if (input.shareUrl) {
    drawQrBadge(ctx, input.shareUrl, qrX, footY, qrSize, "#F5E9CE", "#1A1214", 14, "#C99B54", 3);
    ctx.save();
    ctx.fillStyle = "#C6B69C";
    ctx.font = `500 17px ${SANS_FONT}`;
    ctx.textAlign = "center";
    ctx.textBaseline = "top";
    ctx.fillText("扫码读全文", qrX + qrSize / 2, footY + qrSize + 8);
    ctx.restore();
  }

  drawBrandSealLogo(ctx, 96, footY + 6, 86);
  ctx.save();
  ctx.textAlign = "left";
  ctx.textBaseline = "top";
  ctx.fillStyle = "#F5DFB0";
  ctx.font = `700 36px ${SERIF_FONT}`;
  ctx.fillText("人生岔路口", 204, footY + 10);
  ctx.fillStyle = "#B8A589";
  ctx.font = `500 20px ${SANS_FONT}`;
  ctx.fillText("每一次选择，都是另一种人生", 204, footY + 56);

  const traveler = `封印旅人 · ${(input.authorName || "看山旅人").trim().slice(0, 14)}`;
  ctx.fillStyle = "#DFB774";
  ctx.font = `600 22px ${SERIF_FONT}`;
  ctx.fillText(traveler, 96, footY + 124);
  ctx.restore();
}

const latestRenderByCanvas = new WeakMap<HTMLCanvasElement, symbol>();

export async function renderSharePoster(
  canvas: HTMLCanvasElement,
  input: SharePosterRenderInput,
  signal?: AbortSignal,
): Promise<boolean> {
  const target = canvas.getContext("2d");
  if (!target || signal?.aborted) return false;

  const renderId = Symbol();
  latestRenderByCanvas.set(canvas, renderId);
  const isCurrent = () => latestRenderByCanvas.get(canvas) === renderId && !signal?.aborted;

  try {
    if (typeof document !== "undefined" && document.fonts?.ready) {
      await Promise.race([
        document.fonts.ready,
        new Promise((resolve) => window.setTimeout(resolve, 1200)),
      ]);
    }
  } catch {
    // 字体未就绪时使用系统字体回退
  }

  if (!isCurrent()) return false;
  const img = await resolveCoverImage(input.coverUrl, input.genre);
  if (!isCurrent()) return false;

  const frame = canvas.ownerDocument.createElement("canvas");
  frame.width = POSTER_WIDTH;
  frame.height = POSTER_HEIGHT;
  const ctx = frame.getContext("2d");
  if (!ctx) return false;

  if (input.themeId === "brutalist") {
    renderBrutalistPoster(ctx, input, img);
  } else if (input.themeId === "hearthstone") {
    renderHearthstonePoster(ctx, input, img);
  } else if (input.themeId === "cinema") {
    renderCinemaPoster(ctx, input, img);
  } else {
    renderXuanPoster(ctx, input, img);
  }

  canvas.width = POSTER_WIDTH;
  canvas.height = POSTER_HEIGHT;
  target.drawImage(frame, 0, 0);
  return true;
}

export function canvasToPngBlob(canvas: HTMLCanvasElement): Promise<Blob> {
  return new Promise((resolve, reject) => {
    canvas.toBlob((blob) => {
      if (blob) resolve(blob);
      else reject(new Error("无法生成 PNG 图片"));
    }, "image/png");
  });
}
