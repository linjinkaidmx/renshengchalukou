import { describe, expect, it } from "vitest";
import { DEFAULT_INTENT_ANSWERS } from "./intent.types";
import { normalizeIntent } from "./intent.normalizer";
import { validateAnswers, validateIntent } from "./intent.validation";

describe("Story Weaver V1 Intent", () => {
  it("normalizes the fixed four-question answers into the exact v1 schema", () => {
    const intent = normalizeIntent({
      ...DEFAULT_INTENT_ANSWERS,
      topicTags: ["career_change", "family"],
      durationTier: "standard",
      primaryGenre: "growth",
      secondaryGenre: "realistic_choice",
      genderPreference: "female",
      requiredEventTags: ["career_failure"],
      excludedCharacterTags: ["friend"],
    });
    expect(intent).toEqual({
      schema_version: "story-weaver.intent.v1",
      entry_mode: "guided",
      topic_tags: ["career_change", "family"],
      genre_tags: ["growth", "realistic_choice"],
      duration_tier: "standard",
      target_minutes: [10, 15],
      target_decisions: [4, 5],
      protagonist_gender_preference: "female",
      required_character_tags: [],
      excluded_character_tags: ["friend"],
      required_event_tags: ["career_failure"],
      excluded_event_tags: [],
    });
    expect(Object.keys(intent)).not.toContain("user_prompt");
    expect(Object.keys(intent)).not.toContain("persona_hint");
  });
  it("makes random mode exclusive and clears topic tags", () => {
    const intent = normalizeIntent({ ...DEFAULT_INTENT_ANSWERS, random: true, topicTags: ["family"], primaryGenre: "growth" });
    expect(intent.entry_mode).toBe("random");
    expect(intent.topic_tags).toEqual([]);
  });
  it("rejects conflicting include and exclude constraints", () => {
    const errors = validateAnswers({ ...DEFAULT_INTENT_ANSWERS, topicTags: ["career_change"], primaryGenre: "growth", requiredEventTags: ["job_offer"], excludedEventTags: ["job_offer"] });
    expect(errors.some((item) => item.includes("不能同时"))).toBe(true);
  });
  it("rejects extra forbidden fields at the Intent boundary", () => {
    const intent = normalizeIntent({ ...DEFAULT_INTENT_ANSWERS, topicTags: ["career_change"], primaryGenre: "growth" });
    expect(validateIntent(intent)).toEqual([]);
    expect(validateIntent({ ...intent, situation: "自由输入" } as never).length).toBeGreaterThan(0);
  });
  it("validates answers against backend-provided dynamic taxonomy options", () => {
    const dynamicCatalog = {
      topics: [{ id: "career" }, { id: "entrepreneurship" }],
      genres: [{ id: "mystery" }],
      characters: [{ id: "partner_spouse" }],
      events: [{ id: "betrayal" }],
    };
    expect(
      validateAnswers(
        {
          ...DEFAULT_INTENT_ANSWERS,
          topicTags: ["career", "entrepreneurship"],
          primaryGenre: "mystery",
          requiredCharacterTags: ["partner_spouse"],
          excludedEventTags: ["betrayal"],
        },
        dynamicCatalog,
      ),
    ).toEqual([]);
    expect(
      validateAnswers(
        { ...DEFAULT_INTENT_ANSWERS, topicTags: ["random"], primaryGenre: "mystery" },
        dynamicCatalog,
      ),
    ).toContain("故事主题包含未知标签。");
  });
});
