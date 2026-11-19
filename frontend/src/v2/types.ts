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

export interface PersonRecord {
  person_id: string;
  name: string;
  role: string;
  gender: string;
  age: string;
  background: string;
  identity: string;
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
}
