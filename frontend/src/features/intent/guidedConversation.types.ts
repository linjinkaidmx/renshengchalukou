export type GuidedConversationRole = "user" | "assistant";

export interface GuidedConversationMessage {
  role: GuidedConversationRole;
  content: string;
}

export interface GuidedConversationTurnPayload {
  /** Full chat history; the Agent may ask dynamic, value-based follow-up questions. */
  messages: GuidedConversationMessage[];
  three_tables?: Record<string, unknown> | null;
  /** Optional full-text candidates supplied by an upstream provider. */
  candidate_posts?: Array<Record<string, unknown>>;
  /** Previous search results used to decide whether another high-value question is needed. */
  search_feedback?: Record<string, unknown> | null;
  refresh_search?: boolean;
  select_count?: number;
  count_per_query?: number;
  current_state?: Record<string, unknown> | null;
}

export interface GuidedConversationTurnResult {
  ok: boolean;
  action:
    | "ask_user"
    | "needs_review"
    | "search_unavailable"
    | "search_no_results"
    | "awaiting_fulltext"
    | "no_qualified_materials"
    | "material_library_ready"
    | string;
  status?: string;
  assistant_message?: string;
  question_text?: string;
  /** 可直接点击的候选答案；用户默认靠点选推进，不必打字。 */
  question_options?: string[];
  target_information?: string[];
  internal_reason?: string;
  missing_fields?: string[];
  reason?: string;
  three_tables?: Record<string, unknown>;
  intent?: Record<string, unknown> | null;
  material_library?: Record<string, unknown> | null;
  candidate_posts?: Array<Record<string, unknown>>;
  search_feedback?: Record<string, unknown> | null;
  search_plan?: Record<string, unknown> | null;
  search_result?: Record<string, unknown> | null;
  pending_fulltext?: Array<Record<string, unknown>>;
  candidate_count?: number;
  selected_count?: number;
  question_count?: number;
  tool_trace?: Array<Record<string, unknown>>;
  model_trace?: Array<Record<string, unknown>>;
  turn_count?: number;
  duration_ms?: number;
  provider?: string;
  model?: string;
}

export interface GuidedConversationStreamEvent {
  event: string;
  data: Record<string, unknown>;
}
