// 新内核 v2 数据契约（严格对应 backend/app/core/models.py 与产品架构蓝图）

export type WorldView = "realistic" | "surreal";
export type TensionType = "bold" | "steady" | "twist";
export type StageKind = "intro" | "development" | "turn" | "climax" | "ending";
export type RunStatus = "intent" | "opening" | "running" | "completed" | "archived";

export interface Intent {
  world: WorldView;
  theme: string;
  tone: string;
  takeaway: string;
  duration_estimate: string;
  keywords: string[];
  protagonist_hint: Record<string, string>;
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
  locked: boolean;
  path_scope: string;
}

export interface TimelineRecord {
  event_id: string;
  seq: number;
  description: string;
  path_scope: string;
}

export interface EventRecord {
  fact_id: string;
  fact: string;
  source_ids: string[];
  cause: string;
  path_scope: string;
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
  target_nodes: number;
  branch_per_node: number;
  ending_node_min: number;
  paragraph_words: [number, number];
}

export interface Choice {
  choice_id: string;
  label: string;
  hint: string;
  tension: TensionType;
  search_hint: string;
  source_id: string;
}

export interface StoryNode {
  node_id: string;
  run_id: string;
  parent_id: string | null;
  depth: number;
  path_id: string;
  narrative: string;
  kan_shan: string;
  choices: Choice[];
  source_ids: string[];
  narrative_source_post_id?: string | null;
  narrative_source_slice_id?: string | null;
  character_cards?: CharacterCard[];
  stage_kind: StageKind;
  phase_score: number;
  is_ending: boolean;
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
  }>;
}

export interface StoryRun {
  run_id: string;
  status: RunStatus;
  entry_mode: string;
  title: string;
  intent: Intent | null;
  ledger: Ledger;
  budget: BudgetPlan;
  ending_text: string;
  sources: Array<{ source_id: string; node_id: string }>;
  created_at: string;
  updated_at: string;
}

// 前半段 AI 引导对话（组员实现）产出的字段——这里只做接入，不实现对话
export interface GuideDraft {
  situation: string;
  tone: string;
  takeaway: string;
  duration_tier: "short" | "medium" | "long";
  extra_keywords: string[];
  world?: WorldView;
  protagonist_description?: string;
}
