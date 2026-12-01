export const DIALOG_THEMES = ["midnight", "jade-paper", "amber-parchment", "plum-mist"] as const;
export type DialogThemeId = (typeof DIALOG_THEMES)[number];

const STORAGE_PREFIX = "story-dialog-theme:run:";
const LAST_THEME_KEY = "story-dialog-theme:last";
const memory = new Map<string, string>();

function readStored(key: string): string | null {
  try {
    if (typeof window !== "undefined") {
      return window.localStorage.getItem(key) ?? memory.get(key) ?? null;
    }
  } catch {
    // Storage can be unavailable in private browsing or restricted contexts.
  }
  return memory.get(key) ?? null;
}

function writeStored(key: string, value: string): void {
  try {
    if (typeof window !== "undefined") {
      window.localStorage.setItem(key, value);
      memory.delete(key);
      return;
    }
  } catch {
    // Keep the current session stable even when persistent storage is unavailable.
  }
  memory.set(key, value);
}

function isDialogTheme(value: string | null): value is DialogThemeId {
  return value !== null && DIALOG_THEMES.some((theme) => theme === value);
}

export function resolveDialogThemeForRun(
  runId: string | undefined,
  random: () => number = Math.random,
): DialogThemeId {
  if (!runId) return "midnight";

  const key = `${STORAGE_PREFIX}${runId}`;
  const existing = readStored(key);
  if (isDialogTheme(existing)) return existing;

  const previous = readStored(LAST_THEME_KEY);
  const choices = isDialogTheme(previous)
    ? DIALOG_THEMES.filter((theme) => theme !== previous)
    : DIALOG_THEMES;
  const sample = random();
  const index = Number.isFinite(sample)
    ? Math.min(choices.length - 1, Math.max(0, Math.floor(sample * choices.length)))
    : 0;
  const selected = choices[index];
  writeStored(key, selected);
  writeStored(LAST_THEME_KEY, selected);
  return selected;
}
