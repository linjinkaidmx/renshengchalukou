// 字幕字号缩放偏好（由 StorySettings 切换、StoryPage 挂载时同步至 --gal-font-scale）

const FONT_SCALE_STORAGE_KEY = "lks-v2-gal-font-scale";

export const GAL_FONT_SCALES = [
  { id: "sm", label: "精致", scale: "0.9" },
  { id: "md", label: "标准", scale: "1" },
  { id: "lg", label: "舒朗", scale: "1.14" },
] as const;

export type GalFontScaleId = (typeof GAL_FONT_SCALES)[number]["id"];

export function readStoredFontScale(): GalFontScaleId {
  try {
    const raw = window.localStorage.getItem(FONT_SCALE_STORAGE_KEY);
    if (raw === "sm" || raw === "md" || raw === "lg") return raw;
  } catch {
    // 隐私模式下静默退回标准字号
  }
  return "md";
}

/** 读取并应用已保存的字幕字号缩放比例 */
export function syncGalFontScale(id?: GalFontScaleId): GalFontScaleId {
  const target = id ?? readStoredFontScale();
  const entry = GAL_FONT_SCALES.find((item) => item.id === target) ?? GAL_FONT_SCALES[1];
  try {
    document.documentElement.style.setProperty("--gal-font-scale", entry.scale);
    if (id) {
      window.localStorage.setItem(FONT_SCALE_STORAGE_KEY, target);
    }
  } catch {
    // 忽略存储受限异常
  }
  return target;
}
