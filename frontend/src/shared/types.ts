// 新内核 v2 数据契约（严格对应 backend/app/core/models.py 与 pipeline/schemas.py）

export type WorldView = "realistic" | "surreal";
export type TensionType = "bold" | "steady" | "twist";
export type StageKind = "intro" | "development" | "turn" | "climax" | "ending";
export type RunStatus =
  | "intent"
  | "opening"
  | "selecting_opening"
  | "running"
  | "completed"
  | "archived";

export interface GenreOption {
  genre_id: string;
  label: string;
  tone_hint: string;
  description?: string;
  ask_tags?: string[];
}

export interface Intent {
  world: WorldView;
  theme: string;
  tone: string;
  takeaway: string;
  duration_estimate: string;
  genre?: string;
  keywords: string[];
  protagonist_hint: Record<string, string>;
}

export interface RawPostItem {
  content_id: string;
  title: string;
  author_name: string;
  url: string;
  content_text: string;
  vote_up_count: number;
  comment_count: number;
  rank_score: number;
  story_signal: number;
  retrieval_source: string;
  theme?: string;
}

export interface OpeningCandidate {
  opening_id: string;
  source_post_id: string;
  title: string;
  subtitle: string;
  opening_text: string;
  hook_tension: number;
  source_ref: {
    source_id?: string;
    source_type?: string;
    content_id?: string;
    title?: string;
    author_name?: string;
    url?: string;
    excerpt?: string;
    retrieval_source?: string;
    predicted_by_llm?: boolean;
  };
}

export interface CompletenessVerdict {
  is_complete: boolean;
  branch_count_ok: boolean;
  chars_ok: boolean;
  arc_complete: boolean;
  conflict_evolved: boolean;
  branchable_enough: boolean;
  detected_turning_points: number;
  target_branch_count: number;
  effective_chars: number;
  min_required_chars: number;
  current_stop_point: string;
  missing_stages: string[];
  sequel_direction: string;
  reason: string;
  checked_by: string;
}

export interface ProtagonistPrototype {
  name: string;
  gender: string;
  age: string;
  identity: string;
  background: string;
  personality_traits: string[];
  values_and_motivations: string[];
  decision_style: string;
  speech_style: string;
  resource_constraints: string[];
  key_relationships: string[];
  ooc_redlines: string[];
  anchor_details: string[];
  source_post_id: string;
}

export interface BranchPoint {
  branch_id: string;
  order: number;
  segment_text: string;
  anchor_excerpt: string;
  what_happened_before: string;
  background: string;
  decision_trigger: string;
  canonical_direction: string;
}

export interface ValidationIssue {
  choice_id: string;
  choice_label: string;
  slice_id?: string | null;
  conflict_type: string;
  severity: "critical" | "warning";
  evidence_from_story: string;
  reason: string;
  suggested_label?: string;
  suggested_hint?: string;
}

export interface ValidationReport {
  passed: boolean;
  extracted_irreversible_states: string[];
  issues: ValidationIssue[];
  repaired_choice_ids: string[];
  checked_by: "deterministic" | "hybrid_llm";
  retry_rounds: number;
}

export interface StoryBlueprint {
  opening_candidates: OpeningCandidate[];
  selected_opening_id: string | null;
  base_post: RawPostItem | null;
  collected_posts: RawPostItem[];
  sequel_queries_history: Array<{
    round: number;
    queries: string[];
    found_post_id: string | null;
    found_title: string | null;
  }>;
  completeness_history: CompletenessVerdict[];
  needs_llm_bridge: boolean;
  protagonist_prototype: ProtagonistPrototype | null;
  rewritten_story: string;
  polished_story: string;
  polish_notes: string;
  tone_alignment_score: number;
  branch_points: BranchPoint[];
  validation_logs: Array<ValidationReport & { step_index?: number; branch_id?: string }>;
  branch_retrieval_logs?: Array<BranchRetrievalDecision & { step_index?: number; node_id?: string; chosen_from_label?: string; is_custom_choice?: boolean }>;
  branch_fetched_posts?: RawPostItem[];
}

export interface BranchRetrievalDecision {
  queries: string[];
  matched: boolean;
  source: string;
  post?: RawPostItem | null;
  post_id?: string | null;
  post_title?: string | null;
  suitability_score: number;
  reason: string;
  mode: "zhihu_matched_blend" | "llm_continuation_fallback";
  continuity_guard_note?: string;
}

export interface GuideChatMessage {
  role: "user" | "assistant";
  content: string;
}

/** 字段来源与证据：走 reply.meta，不进三表 */
export interface GuideMeta {
  sources: Record<string, "user" | "derived">;
  evidence: Record<string, string>;
}

/** Ask User 问题：由 Skill 按缺口与题材动态生成 */
export interface GuideAskQuestion {
  header: string;
  question: string;
  description?: string;
  options: Array<{ label: string; description?: string }>;
  multiSelect?: boolean;
  /** 答案写回表一的字段名（story_wish/tone/time_budget/protagonist_gender/writing_style）；__confirm__ 表示确认问题 */
  targetField: string;
  /** 是否允许底部「自定义」自由输入（默认为 true；部分固定枚举题如文风设为 false） */
  allowCustom?: boolean;
  recap?: string;
  /** 氛围选项由 AI 现场生成（自定义题材）时前端打标 */
  aiGenerated?: boolean;
}

/** Ask User 卡片：一次一问，渲染在对话流末尾，不悬浮不遮挡 */
export interface GuideAskUser {
  requestId: string;
  questions: GuideAskQuestion[];
}

/** 蓝图 §6.4 三表契约（入口与下游唯一契约） */
export interface BlueprintTables {
  schema_version: string;
  user_facts: {
    story_wish: string;
    tone: string;
    time_budget: { tier: string; minutes: number | null; decisions: number | null };
    protagonist_gender?: string;
    writing_style?: string;
    vibe: string;
    avoid: string[];
    mentioned: Record<string, string>;
  };
  derived: {
    genre: string;
    story_engine: string;
    element_blacklist: string[];
    retrieval_queries: string[];
    tone_directives: string;
    branch_budget: number | null;
  };
  locks: {
    immutable: Record<string, unknown>;
    anchored: Record<string, unknown>;
    evolvable: string[];
  };
  causality_ledger: unknown[];
}

export interface GuideChatReply {
  reply: string;
  ready: boolean;
  need_confirm: boolean;
  missing_fields: string[];
  /** PRD §6.4 三表：入口与下游的唯一契约 */
  tables: BlueprintTables;
  ask_user: GuideAskUser | null;
  meta: GuideMeta;
  /** 入口顺手派生的开场叙事缺口，交给检索打分；旧后端缺省时为空 */
  narrative_gap?: Record<string, unknown> | null;
}

export interface ConfirmProgressEvent {
  stage: string;
  progress: number;
  message: string;
  detail?: Record<string, unknown>;
}

export interface AppearanceProfile {
  age_range: string | null;
  gender: string | null;
  hairstyle: string | null;
  clothing: string | null;
  body_type: string | null;
  temperament: string[];
  distinctive_features: string[];
  unresolved_descriptors: string[];
  inferred_fields: string[];
  inference_notes: Record<string, string>;
}

export interface CharacterCard {
  character_id?: string | null;
  name: string;
  role: "supporting";
  identity_hint: string;
  age_hint: string | null;
  appearance_hints: string[];
  behavior_hints: string[];
  relationship_to_protagonist: string;
  source_node_id: string;
  path_id: string;
  source_text: string;
  narrative_evidence: string;
  source_post_id: string | null;
  source_slice_id: string | null;
}

export interface CharacterProfile {
  characterId: string;
  name: string;
  role: "protagonist" | "supporting";
  userDescription: string | null;
  appearance: AppearanceProfile;
  unresolvedDescriptors: string[];
  inferredFields: string[];
  inferenceNotes: Record<string, string>;
  traits: string[];
  relationships: Record<string, string>;
  identityHint: string;
  firstSeenNode: string | null;
  pathScope: string;
  pathScopes: string[];
  voiceId: string | null;
  styleVersion: number;
}

export interface PersonRecord {
  person_id: string;
  characterId?: string;
  name: string;
  role: string;
  gender: string;
  age: string;
  background: string;
  identity: string;
  identity_hint?: string;
  aliases?: string[];
  user_description?: string | null;
  appearance?: AppearanceProfile;
  appearance_source_text?: string | null;
  first_seen_node?: string | null;
  voice_id?: string | null;
  style_version?: number;
  path_scopes?: string[];
  source_post_ids?: string[];
  description_history?: string[];
  merge_conflicts?: Record<string, string[]>;
  traits: string[];
  relationships?: Record<string, string>;
  observed_behaviors?: string[];
  locked: boolean;
  path_scope: string;
}

export interface TimelineRecord {
  event_id: string;
  seq: number;
  description: string;
  when?: string;
  path_scope: string;
}

export interface EventRecord {
  fact_id: string;
  fact: string;
  source_ids: string[];
  cause: string;
  path_scope: string;
  added_tags?: string[];
  removed_tags?: string[];
}

export interface Ledger {
  anchor: {
    protagonist_name: string;
    gender: string;
    age: string;
    background: string;
    identity: string;
    world: WorldView;
    person: "second";
    factual_source_only: boolean;
    user_avoid: string[];
  };
  persons: PersonRecord[];
  characterProfiles?: CharacterProfile[];
  timeline: TimelineRecord[];
  events: EventRecord[];
  causality: string[];
}

export interface BudgetPlan {
  target_minutes?: number;
  target_nodes: number;
  branch_per_node: number;
  stage_quota?: Record<StageKind, number>;
  ending_node_min: number;
  pages_per_node?: [number, number];
  page_chars?: [number, number];
  paragraph_words: [number, number];
}

export interface Choice {
  choice_id: string;
  label: string;
  hint: string;
  tension: TensionType;
  search_hint: string;
  source_id: string;
  minigame?: MiniGameConfig | null;
}

export interface MiniGameConfig {
  type: string;
  title: string;
  config: Record<string, unknown>;
  failure_choice_id: string;
}

export interface MiniGameRecord {
  game_type: string;
  title: string;
  play_count: number;
  pass_count: number;
  best_score: number | null;
  last_played_at: string;
}

export interface MiniGameCatalogItem {
  type: string;
  title: string;
  category: string;
  summary: string;
  estimated_seconds: number;
  featured?: boolean;
  inspiration?: string;
}

export type MiniGameSessionStatus =
  | "pending"
  | "passed"
  | "failed"
  | "committed"
  | "expired"
  | "invalidated";

export interface MiniGameSession {
  session_id: string;
  run_id: string;
  node_id: string;
  choice_id: string;
  game_type: string;
  title: string;
  status: MiniGameSessionStatus;
  challenge_payload: {
    sequence?: string[];
    options?: string[];
    display_ms?: number;
    sequence_length?: number;
    reveal_expired?: boolean;
    [key: string]: unknown;
  };
  failure_choice_id: string;
  result: "passed" | "failed" | null;
  resolved_choice_id: string | null;
  next_node_id: string | null;
  expires_at: string;
  created_at: string;
  completed_at: string | null;
}

export interface SpeechSegment {
  segment_id: string;
  page_index: number;
  order: number;
  speaker_type: "narrator" | "character";
  character_id: string | null;
  speaker_name?: string | null;
  beat_type?: "dialogue" | "action" | "expression" | "inner" | "environment" | "narration" | null;
  speaker_gender?: "female" | "male" | "neutral" | null;
  speaker_age?: string | null;
  voice_id?: string | null;
  text: string;
}

export interface StorySourceRef {
  source_id: string;
  title?: string;
  author_name?: string;
  url?: string;
  retrieval_source?: string;
  origin_kind?: "zhihu_post" | "ai_prediction" | "unverified";
  material_type?: "zhihu_experience" | "background_info" | "ai_extrapolation" | "unverified";
  borrowed_detail?: string;
  act_index?: number;
  chosen_from_label?: string;
  node_id?: string;
  role?: string;
}

export interface VisualBeat {
  scene_id: string;
  page_index: number;
  mode: "narration" | "dialogue" | "action";
  text: string;
  speaker_id?: string | null;
  expression?: string;
  slot?: string;
}

export interface VisualScene {
  scene_id: string;
  anchor_id: string;
  place?: string;
  time_of_day?: string;
  weather?: string;
  mood?: string;
  prompt?: string;
  page_range?: number[];
}

export interface VisualPlanView {
  scenes: VisualScene[];
  beats: VisualBeat[];
  present_characters: string[];
  source?: string;
}

export interface VisualAssetView {
  background: { url: string; fit?: string; focus?: string } | null;
  extra_backgrounds?: { url: string; fit?: string; focus?: string }[];
  portraits: { character_id: string; url: string; slot: string; state: string; status?: string }[];
  status: "pending" | "ready" | "partial" | "failed";
  retry_count?: number;
}

/** 本幕配乐（后端曲库选曲结果；null = 静默，保持上一首） */
export interface BgmTrackView {
  track_id: string;
  title: string;
  artist?: string;
  url: string;
  mood: string;
  timing?: string;
  rhythm?: string;
  fade_seconds?: number;
  volume?: number;
  is_default?: boolean;
}

export interface StoryNode {
  voice_assignments?: StoryRun["voice_assignments"];
  node_id: string;
  run_id: string;
  parent_id: string | null;
  depth: number;
  path_id: string;
  narrative: string;
  pages?: string[];
  speech_segments?: SpeechSegment[];
  visual_plan?: VisualPlanView | null;
  visual?: VisualAssetView | null;
  bgm?: BgmTrackView | null;
  genre?: string;
  choices: Choice[];
  source_ids: string[];
  source_refs?: StorySourceRef[];
  narrative_source_post_id?: string | null;
  narrative_source_slice_id?: string | null;
  character_cards?: CharacterCard[];
  stage_kind: StageKind;
  phase_score: number;
  is_ending: boolean;
  chosen_from_label?: string;
  choice_id_from?: string;
  is_custom_choice?: boolean;
  branch_point?: BranchPoint | null;
  validation_report?: ValidationReport | null;
  branch_retrieval?: BranchRetrievalDecision | null;
  prefetched?: boolean;
  prefetch_ready_choice_ids?: string[];
}

export interface TreeView {
  run_id: string;
  root_id: string;
  current_node_id: string;
  nodes: Record<string, {
    node_id: string;
    parent_id: string | null;
    depth: number;
    path_id: string;
    choices: Choice[];
    is_ending: boolean;
    frozen_state: "active" | "frozen" | "current";
    chosen_from_label?: string;
    choice_id_from?: string;
    is_custom_choice?: boolean;
    prefetched?: boolean;
  }>;
}

export interface BranchHistoryItem {
  path_id?: string;
  node_id: string;
  depth: number;
  stage_kind: StageKind;
  chosen_from_label: string;
  is_custom_choice: boolean;
  is_ending: boolean;
  is_current: boolean;
  time_marker: string;
  summary: string;
  narrative: string;
  pages: string[];
  genre?: string;
  visual?: VisualAssetView | null;
  visual_plan?: VisualPlanView | null;
  bgm?: BgmTrackView | null;
  speech_segments?: SpeechSegment[];
  choices: Choice[];
  next_chosen_label: string;
  next_choice_id: string;
  next_is_custom_choice?: boolean;
  branch_retrieval?: BranchRetrievalDecision | null;
  other_explored_count?: number;
}

export interface StoryRun {
  voice_assignments?: Record<string, string | null>;
  run_id: string;
  status: RunStatus;
  entry_mode: string;
  title: string;
  intent: Intent | null;
  ledger: Ledger;
  budget: BudgetPlan;
  opening_id?: string | null;
  blueprint?: StoryBlueprint | null;
  tree?: {
    root_id: string;
    current_node_id: string;
    nodes: Record<string, StoryNode>;
  };
  navigation_epoch?: number;
  entered_node_ids?: string[];
  pending_choice?: {
    request_id: string;
    node_id: string;
    navigation_epoch: number;
    fingerprint: string[];
  } | null;
  ending_text: string;
  sources: StorySourceRef[];
  created_at: string;
  updated_at: string;
  last_played_at?: string | null;
  story_type?: string;
  opening_preview?: string | null;
  current_stage?: number;
  total_stages?: number;
  /** 开局序章（纸嫁衣式沉浸开场，逐页大字）；空数组表示本局无序章（走兜底）。 */
  prologue?: string[];
  share_title?: string;
  share_verdict?: string;
}

export type PosterStyleId = "xuan" | "cinema" | "brutalist" | "hearthstone";

export interface CommunityPostSummary {
  post_id: string;
  user_note: string;
  poster_style: PosterStyleId;
  likes_count: number;
  replays_count: number;
}

export interface ShareCardData {
  run_id: string;
  title: string;
  genre: string;
  genre_label: string;
  tone: string;
  theme: string;
  cover_url: string;
  completed_at: string;
  stage_count: number;
  choice_trail: string[];
  verdict: string;
  verdict_source?: "llm" | "cached" | "fallback";
  verdict_error?: string | null;
  candidate_quotes: string[];
  ending_excerpt: string;
  share_post_id?: string | null;
  community_post?: CommunityPostSummary | null;
}

export interface SharedStoryPayload {
  run_id: string;
  title: string;
  genre: string;
  genre_label: string;
  prologue: string[];
  chapters: BranchHistoryItem[];
}

export interface CommunityPost {
  post_id: string;
  run_id: string;
  author_user_id?: string | null;
  author_nickname: string;
  title: string;
  genre: string;
  genre_label: string;
  tone: string;
  theme: string;
  cover_url: string;
  quote: string;
  user_note: string;
  choice_trail: string[];
  ending_excerpt: string;
  stage_count: number;
  poster_style: PosterStyleId;
  likes_count: number;
  replays_count: number;
  status?: "published" | "unlisted";
  created_at: string;
  updated_at: string;
  liked_by_me: boolean;
  is_mine: boolean;
}

export interface CommunityListResponse {
  posts: CommunityPost[];
  total: number;
}

export interface CommunityReplayResponse {
  post_id: string;
  replays_count: number;
  seed: {
    theme: string;
    genre: string;
    tone: string;
  };
}
