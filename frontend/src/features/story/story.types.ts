import type { StoryIntent } from "../intent/intent.types";

export type RunStatus = "intent" | "opening" | "running" | "completed";
export type NodeStatus = "ready" | "frontier" | "ending" | "unplayable";

export interface StorySourceRef {
  source_id: string;
  source_type: "zhihu" | "synthetic_test";
  content_id?: string | null;
  title?: string | null;
  author_name?: string | null;
  url?: string | null;
  excerpt?: string | null;
  evidence_anchor?: unknown;
  source_fact_ids?: string[];
  test_only?: boolean;
  full_text_status?: string;
  source_verified?: boolean;
  author_permission_status?: string;
  authorization_evidence_ref?: string | null;
  human_review_status?: string;
  human_review_record_id?: string | null;
  privacy_review_status?: string;
  privacy_review_record_id?: string | null;
  publish_status?: string;
  withdrawn?: boolean;
}

export interface StoryChoice {
  id: string;
  label: string;
  hint?: string | null;
  next_node_ids: string[];
  /** Current Intent tier points to a pre-generated node; unused tiers are empty strings. */
  next_node_ids_by_tier: Record<"quick" | "standard" | "deep", string>;
}

export interface StoryNode {
  node_id: string;
  parent_node_id: string | null;
  parent_node_ids: string[];
  fragment_id: string;
  event_summary: string;
  narrative_text: string;
  pages?: string[];
  genre?: string;
  decision_prompt: string | null;
  kan_shan_comment?: string | null;
  choices: StoryChoice[];
  source_ref: StorySourceRef;
  source_id?: string;
  source_fact_ids?: string[];
  evidence_anchor?: unknown;
  source_facts: unknown[];
  protagonist_facts: Array<Record<string, unknown>>;
  state_before: unknown;
  state_delta: unknown;
  state_after: unknown;
  consistency: {
    fragment_id?: string;
    status?: string;
    compatible?: boolean;
    blocking: boolean;
    reason?: string;
    findings?: unknown[];
    checked_against_fragment_ids?: string[];
    existing_fact_id?: string | null;
    candidate_fact_id?: string | null;
  };
  adaptation?: Record<string, unknown>;
  requires: string[];
  forbids: string[];
  topic_tags: string[];
  genre_tags: string[];
  character_tags: string[];
  event_tags: string[];
  gender_dependency: boolean;
  required_gender: "male" | "female" | null;
  status: NodeStatus;
  ending_id: string | null;
  test_only: boolean;
}

export interface OpeningCandidate {
  opening_id: string;
  title: string;
  subtitle: string;
  root_node_id: string;
  opening_text: string;
  topic_tags: string[];
  genre_tags: string[];
  source_ref: StorySourceRef;
}

export interface Playthrough {
  playthrough_id: string;
  path: string[];
  choices: Record<string, string>;
  status: "active" | "completed" | "archived";
  started_at?: string;
  completed_at: string | null;
}

export interface BranchEdge {
  from_node_id: string;
  choice_id: string;
  to_node_id: string;
  duration_tier: "quick" | "standard" | "deep";
}

export interface BranchTree {
  schema_version: "story-weaver.branch-tree.v1";
  root_node_id: string;
  current_node_id: string;
  nodes: Record<string, StoryNode>;
  edges: BranchEdge[];
  playthroughs: Playthrough[];
  active_playthrough_id: string;
  target_decisions: number | [number, number];
  target_minutes?: number | [number, number];
  duration_tier?: "quick" | "standard" | "deep";
  mode?: "production" | "test";
  consistency_ledger?: unknown[];
  story_bible?: unknown;
  pre_generation_depth?: number;
}

export interface StoryRun {
  run_id: string;
  title: string;
  created_at: string;
  updated_at: string;
  saved_at: string;
  status: RunStatus;
  mode: "demo" | "api";
  intent: StoryIntent;
  opening_candidates: OpeningCandidate[];
  preview_opening_id: string | null;
  selected_opening_id: string | null;
  branch_tree: BranchTree | null;
  current_node_id: string | null;
  active_playthrough_id: string | null;
}

export interface PlaythroughReport {
  playthrough_id: string;
  path: string[];
  decisions: Array<{ node_id: string; event_summary: string; choice_id: string; choice_label: string }>;
  ending_node: StoryNode | null;
  sources: StorySourceRef[];
  summary: string;
  skill_report?: unknown;
}

export interface CatalogOption {
  id: string;
  label: string;
  description?: string;
}

export interface PlayableCatalog {
  schema_version: string;
  mode: "demo" | "api";
  synthetic_test: boolean;
  playable_opening_available: boolean;
  notice: string | null;
  topics: CatalogOption[];
  genres: CatalogOption[];
  characters: CatalogOption[];
  events: CatalogOption[];
  skill_execution?: Record<string, unknown>;
}

export interface IntentCardOption {
  id: string;
  label: string;
  description?: string;
}

export interface IntentCardSection {
  id: string;
  title: string;
  selection: "single" | "multiple";
  options: IntentCardOption[];
}

export interface IntentCard {
  card_id: "topic" | "duration" | "genre" | "restrictions";
  round: 1 | 2 | 3 | 4;
  type: "single" | "multiple";
  title: string;
  description?: string;
  required: boolean;
  allow_skip: boolean;
  allow_custom_input: false;
  max_select?: number;
  recommended_default?: string;
  options?: IntentCardOption[];
  sections?: IntentCardSection[];
}

export interface IntentCardsResponse {
  schema_version: "story-weaver.ask-cards.v1";
  mode: "demo" | "api";
  demo_only: boolean;
  playable_opening_available: boolean;
  notice: string | null;
  cards: IntentCard[];
  skill_execution?: Record<string, unknown>;
}

export interface MaterialSearchResult {
  search_id: string;
  queries: string[];
  count_per_query?: number;
  candidate_count: number;
  candidates: Array<Record<string, unknown>>;
  notice?: string;
}


export interface AgentStoryTestResult {
  ok: boolean;
  provider: "zhida";
  mode: "real_agent";
  model: string;
  duration_ms: number;
  turn_count: number;
  structured_result: {
    schema_version: "life-crossroads.agent-result.v1";
    status: string;
    intent: StoryIntent;
    source_screening: Record<string, unknown>;
    opening_screening: Record<string, unknown>;
    story: StoryRun | null;
    story_bible: unknown;
    consistency_ledger: unknown[];
    unselected_branches: unknown[];
    model_summary?: string | null;
    notice?: string | null;
  };
  tool_trace: Array<Record<string, unknown>>;
  model_trace: Array<Record<string, unknown>>;
}


export interface AgentStoryStreamEvent {
  event: "status" | "model_turn" | "tool_start" | "tool_result" | "done" | "error";
  data: Record<string, unknown>;
}
