import { describe, expect, it, vi } from "vitest";
import type { Ledger, SpeechSegment } from "../../shared/types";
import { buildDialogueSpeakTask, speakDialogue, voiceLedgerForPath } from "./spokenText";
import type { VoiceProvider } from "./voice.types";

const ledger = {
  anchor: { protagonist_name: "沈宁", gender: "女", age: "22" },
  persons: [
    { person_id: "hero", name: "沈宁", role: "主角", gender: "女", age: "22", path_scope: "shared" },
    { person_id: "left", name: "许舟", aliases: ["阿舟"], gender: "男", age: "50", path_scope: "root/a" },
    { person_id: "right", name: "许舟", aliases: ["阿舟"], gender: "女", age: "68", path_scope: "root/b" },
  ],
} as Ledger;
const legacy: SpeechSegment = {
  segment_id: "legacy", page_index: 0, order: 0, text: "你回来啦！", beat_type: "dialogue", speaker_type: "character",
  character_id: null, speaker_name: "阿舟", voice_id: "wrong", speaker_gender: "female", speaker_age: "22",
};
const bindings = { hero: "young-f", left: "middle-m", right: "old-f" };

describe("分支中的对白绑定", () => {
  it("缺编号时只匹配本分支唯一的姓名或别名，已确认的档案优先", () => {
    const l = voiceLedgerForPath(ledger, "root/a/1", bindings);
    for (const speaker_name of ["许舟", "阿舟"]) {
      const task = buildDialogueSpeakTask({ ...legacy, speaker_name }, l);
      expect(task?.spokenSegment.character_id).toBe("left");
      expect(task?.chosenVoice).toBe("middle-m");
      expect(task?.speakOptions).toMatchObject({ gender: "male", age: "50" });
    }
    expect(buildDialogueSpeakTask(legacy, voiceLedgerForPath(ledger, "root/b", bindings))?.chosenVoice).toBe("old-f");
    expect(buildDialogueSpeakTask({ ...legacy, character_id: "left", speaker_name: "你" }, l)?.chosenVoice).toBe("middle-m");
  });

  it("同名、无名、失配编号或音色缺口只留字幕", () => {
    const persons = [...ledger.persons, { ...ledger.persons[1], person_id: "double" }];
    const l = voiceLedgerForPath({ ...ledger, persons }, "root/a", { ...bindings, hero: null });
    for (const segment of [legacy, { ...legacy, speaker_name: "???" }, { ...legacy, speaker_name: "你" },
      { ...legacy, character_id: "__unknown__" }]) {
      expect(buildDialogueSpeakTask(segment, l)).toBeNull();
    }
    expect(buildDialogueSpeakTask({ ...legacy, character_id: "missing", voice_id: "stale" }, l)).toBeNull();
  });

  it("播放中途换句时，迟到的失败也不会重放前一句", async () => {
    const task = buildDialogueSpeakTask(legacy, voiceLedgerForPath(ledger, "root/a", bindings))!;
    const speak = vi.fn().mockRejectedValue(new Error("late error"));
    await expect(speakDialogue({ speak } as unknown as VoiceProvider, task, () => false)).rejects.toThrow("late error");
    expect(speak).toHaveBeenCalledTimes(1);
  });
});
