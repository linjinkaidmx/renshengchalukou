import { CHARACTER_OPTIONS, DURATION_OPTIONS, EVENT_OPTIONS, GENRE_OPTIONS, TOPIC_OPTIONS } from "./intent.options";
import type { IntentAnswers, StoryIntent } from "./intent.types";

export interface ValidationCatalog {
  topics?: { id: string }[];
  genres?: { id: string }[];
  characters?: { id: string }[];
  events?: { id: string }[];
}

const ids = (options: { id: string }[]) => new Set(options.map((item) => item.id));

export function validateAnswers(answers: IntentAnswers, catalog?: ValidationCatalog): string[] {
  const errors: string[] = [];
  const topicIds = ids(catalog?.topics ?? TOPIC_OPTIONS);
  const genreIds = ids(catalog?.genres ?? GENRE_OPTIONS);
  const characterIds = ids(catalog?.characters ?? CHARACTER_OPTIONS);
  const eventIds = ids(catalog?.events ?? EVENT_OPTIONS);

  if (!answers.random && (answers.topicTags.length < 1 || answers.topicTags.length > 2)) errors.push("请选择 1—2 个故事主题，或选择完全随机。");
  if (answers.random && answers.topicTags.length) errors.push("完全随机与具体主题不能同时选择。");
  if (answers.topicTags.some((tag) => !topicIds.has(tag))) errors.push("故事主题包含未知标签。");
  if (!DURATION_OPTIONS.some((item) => item.id === answers.durationTier)) errors.push("请选择有效的体验时长。");
  if (!answers.unlimitedGenre && !answers.primaryGenre) errors.push("请选择主要故事类型，或选择不限。");
  if ([answers.primaryGenre, answers.secondaryGenre].some((tag) => tag && !genreIds.has(tag))) errors.push("故事类型包含未知标签。");
  if (answers.primaryGenre && answers.primaryGenre === answers.secondaryGenre) errors.push("主要类型和次要类型不能重复。");

  if (answers.requiredCharacterTags.some((tag) => !characterIds.has(tag)) || answers.excludedCharacterTags.some((tag) => !characterIds.has(tag))) errors.push("人物限定包含未知标签。");
  if (answers.requiredEventTags.some((tag) => !eventIds.has(tag)) || answers.excludedEventTags.some((tag) => !eventIds.has(tag))) errors.push("事件限定包含未知标签。");
  if (answers.requiredCharacterTags.some((tag) => answers.excludedCharacterTags.includes(tag))) errors.push("同一人物关系不能同时设为希望出现和不希望出现。");
  if (answers.requiredEventTags.some((tag) => answers.excludedEventTags.includes(tag))) errors.push("同一事件不能同时设为希望出现和不希望出现。");
  return errors;
}

export function validateIntent(intent: StoryIntent): string[] {
  const errors: string[] = [];
  if (intent.schema_version !== "story-weaver.intent.v1") errors.push("Intent schema_version 不匹配。");
  if (intent.entry_mode === "guided" && (intent.topic_tags.length < 1 || intent.topic_tags.length > 2)) errors.push("guided 模式必须选择 1—2 个主题。");
  if (intent.entry_mode === "random" && intent.topic_tags.length !== 0) errors.push("random 模式的 topic_tags 必须为空。");
  if (intent.genre_tags.length > 2) errors.push("genre_tags 最多两个。");
  if (intent.required_character_tags.some((tag) => intent.excluded_character_tags.includes(tag))) errors.push("人物包含与排除条件冲突。");
  if (intent.required_event_tags.some((tag) => intent.excluded_event_tags.includes(tag))) errors.push("事件包含与排除条件冲突。");
  const forbidden = ["situation", "tone", "takeaway", "extra_keywords", "persona_hint", "user_prompt", "custom_text"];
  if (forbidden.some((key) => Object.prototype.hasOwnProperty.call(intent, key))) errors.push("Intent 包含 V3 禁止字段。");
  return errors;
}
