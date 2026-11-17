import { compressToUTF16, decompressFromUTF16 } from "lz-string";
import { DEFAULT_INTENT_ANSWERS, type IntentAnswers } from "../features/intent/intent.types";
import type { StoryRun } from "../features/story/story.types";

export const STORAGE_KEY = "story-weaver.prototype.v1";
export interface PersistedAppState {
  schema_version: 1;
  runs: StoryRun[];
  active_run_id: string | null;
  wizard: IntentAnswers;
  editing_run_id: string | null;
  saved_at: string;
}

export function emptyPersistedState(): PersistedAppState {
  return { schema_version: 1, runs: [], active_run_id: null, wizard: { ...DEFAULT_INTENT_ANSWERS }, editing_run_id: null, saved_at: new Date().toISOString() };
}

export function loadAppState(): { state: PersistedAppState; error: string | null } {
  if (typeof window === "undefined") return { state: emptyPersistedState(), error: null };
  try {
    const raw = window.localStorage.getItem(STORAGE_KEY);
    if (!raw) return { state: emptyPersistedState(), error: null };
    const decoded = raw.startsWith("lz:")
      ? decompressFromUTF16(raw.slice(3))
      : raw;
    if (!decoded) throw new Error("本地压缩存档无法解码。");
    const parsed = JSON.parse(decoded) as Partial<PersistedAppState>;
    if (parsed.schema_version !== 1 || !Array.isArray(parsed.runs)) {
      return { state: emptyPersistedState(), error: "发现旧版或损坏的本地存档，已保留原数据并创建新的演示存档空间。" };
    }
    return {
      state: {
        schema_version: 1,
        runs: parsed.runs,
        active_run_id: typeof parsed.active_run_id === "string" ? parsed.active_run_id : null,
        wizard: parsed.wizard ?? { ...DEFAULT_INTENT_ANSWERS },
        editing_run_id: typeof parsed.editing_run_id === "string" ? parsed.editing_run_id : null,
        saved_at: typeof parsed.saved_at === "string" ? parsed.saved_at : new Date().toISOString(),
      },
      error: null,
    };
  } catch {
    return { state: emptyPersistedState(), error: "本地存档无法读取；原始 localStorage 内容未自动清除。" };
  }
}

export function saveAppState(state: Omit<PersistedAppState, "saved_at">): void {
  if (typeof window === "undefined") return;
  const serialized = JSON.stringify({ ...state, saved_at: new Date().toISOString() });
  window.localStorage.setItem(STORAGE_KEY, "lz:" + compressToUTF16(serialized));
}
