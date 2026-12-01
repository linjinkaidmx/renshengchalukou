import { afterEach, describe, expect, it, vi } from "vitest";
import { DIALOG_THEMES, resolveDialogThemeForRun } from "./dialogThemes";

describe("dialog theme selection", () => {
  afterEach(() => {
    vi.restoreAllMocks();
    window.localStorage.clear();
  });

  it("keeps a run's theme stable when browser storage is unavailable", () => {
    vi.spyOn(Storage.prototype, "getItem").mockImplementation(() => { throw new Error("blocked"); });
    vi.spyOn(Storage.prototype, "setItem").mockImplementation(() => { throw new Error("blocked"); });

    const theme = resolveDialogThemeForRun("storage-blocked-run", () => 0.1);
    expect(DIALOG_THEMES).toContain(theme);
    expect(resolveDialogThemeForRun("storage-blocked-run", () => 0.9)).toBe(theme);
  });
});
