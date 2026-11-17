import { beforeEach, describe, expect, it } from "vitest";
import { DEFAULT_INTENT_ANSWERS } from "../features/intent/intent.types";
import { loadAppState, saveAppState, STORAGE_KEY } from "./localStorage";

describe("localStorage autosave", () => {
  beforeEach(() => localStorage.clear());
  it("persists wizard answers and restores them after reload", () => {
    saveAppState({ schema_version: 1, runs: [], active_run_id: null, wizard: { ...DEFAULT_INTENT_ANSWERS, topicTags: ["family"], primaryGenre: "growth" }, editing_run_id: null });
    expect(localStorage.getItem(STORAGE_KEY)?.startsWith("lz:")).toBe(true);
    const loaded = loadAppState();
    expect(loaded.error).toBeNull();
    expect(loaded.state.wizard.topicTags).toEqual(["family"]);
    expect(loaded.state.wizard.primaryGenre).toBe("growth");
  });
  it("does not delete an unsupported original storage payload", () => {
    localStorage.setItem(STORAGE_KEY, JSON.stringify({ schema_version: 99, runs: [] }));
    const loaded = loadAppState();
    expect(loaded.error).toContain("旧版");
    expect(localStorage.getItem(STORAGE_KEY)).not.toBeNull();
  });
});
