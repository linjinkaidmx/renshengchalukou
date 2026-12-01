import type { SyntheticEvent } from "react";

/**
 * 图片加载失败时隐藏 <img>，避免浏览器破图图标。
 * 背景图是 CSS background-image，失败时自然露出底层渐变，不需要此处理。
 */
export function hideBrokenImg(event: SyntheticEvent<HTMLImageElement>): void {
  event.currentTarget.style.display = "none";
}
