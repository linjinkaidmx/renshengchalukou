export type DurationTier = "quick" | "standard" | "deep";
export type GenderPreference = "male" | "female" | "no_preference";

export interface StoryIntent {
  schema_version: "story-weaver.intent.v1";
  entry_mode: "guided" | "random";
  topic_tags: string[];
  genre_tags: string[];
  duration_tier: DurationTier;
  target_minutes: [number, number];
  target_decisions: [number, number];
  protagonist_gender_preference: GenderPreference;
  required_character_tags: string[];
  excluded_character_tags: string[];
  required_event_tags: string[];
  excluded_event_tags: string[];
}

export interface IntentAnswers {
  topicTags: string[];
  random: boolean;
  durationTier: DurationTier;
  primaryGenre: string | null;
  secondaryGenre: string | null;
  unlimitedGenre: boolean;
  genderPreference: GenderPreference;
  requiredCharacterTags: string[];
  excludedCharacterTags: string[];
  requiredEventTags: string[];
  excludedEventTags: string[];
  q4Skipped: boolean;
}

export const DEFAULT_INTENT_ANSWERS: IntentAnswers = {
  topicTags: [],
  random: false,
  durationTier: "standard",
  primaryGenre: null,
  secondaryGenre: null,
  unlimitedGenre: false,
  genderPreference: "no_preference",
  requiredCharacterTags: [],
  excludedCharacterTags: [],
  requiredEventTags: [],
  excludedEventTags: [],
  q4Skipped: false,
};
