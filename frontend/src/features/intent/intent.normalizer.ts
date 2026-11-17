import { DURATION_OPTIONS } from "./intent.options";
import type { IntentAnswers, StoryIntent } from "./intent.types";

export function normalizeIntent(answers: IntentAnswers): StoryIntent {
  const duration = DURATION_OPTIONS.find((item) => item.id === answers.durationTier) ?? DURATION_OPTIONS[1];
  const genreTags = answers.unlimitedGenre
    ? []
    : [answers.primaryGenre, answers.secondaryGenre].filter((tag): tag is string => Boolean(tag));

  return {
    schema_version: "story-weaver.intent.v1",
    entry_mode: answers.random ? "random" : "guided",
    topic_tags: answers.random ? [] : answers.topicTags.slice(0, 2),
    genre_tags: genreTags,
    duration_tier: answers.durationTier,
    target_minutes: [...duration.targetMinutes],
    target_decisions: [...duration.targetDecisions],
    protagonist_gender_preference: answers.q4Skipped ? "no_preference" : answers.genderPreference,
    required_character_tags: answers.q4Skipped ? [] : [...answers.requiredCharacterTags],
    excluded_character_tags: answers.q4Skipped ? [] : [...answers.excludedCharacterTags],
    required_event_tags: answers.q4Skipped ? [] : [...answers.requiredEventTags],
    excluded_event_tags: answers.q4Skipped ? [] : [...answers.excludedEventTags],
  };
}

export function answersFromIntent(intent: StoryIntent): IntentAnswers {
  return {
    topicTags: [...intent.topic_tags],
    random: intent.entry_mode === "random",
    durationTier: intent.duration_tier,
    primaryGenre: intent.genre_tags[0] ?? null,
    secondaryGenre: intent.genre_tags[1] ?? null,
    unlimitedGenre: intent.genre_tags.length === 0,
    genderPreference: intent.protagonist_gender_preference,
    requiredCharacterTags: [...intent.required_character_tags],
    excludedCharacterTags: [...intent.excluded_character_tags],
    requiredEventTags: [...intent.required_event_tags],
    excludedEventTags: [...intent.excluded_event_tags],
    q4Skipped:
      intent.protagonist_gender_preference === "no_preference" &&
      intent.required_character_tags.length === 0 &&
      intent.excluded_character_tags.length === 0 &&
      intent.required_event_tags.length === 0 &&
      intent.excluded_event_tags.length === 0,
  };
}
