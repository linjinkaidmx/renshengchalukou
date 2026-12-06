import type { BranchHistoryItem } from "./types";

/**
 * Resolves the preset choice ID selected in a recorded branch history item.
 */
export function resolvePickedChoiceId(item: BranchHistoryItem | undefined): string | null {
  if (!item || item.next_is_custom_choice) return null;
  const choices = item.choices ?? [];
  if (!choices.length) return null;
  const byId = item.next_choice_id
    ? choices.find((c) => c.choice_id === item.next_choice_id)
    : undefined;
  if (byId) return byId.choice_id;
  const byLabel = item.next_chosen_label
    ? choices.find((c) => c.label === item.next_chosen_label)
    : undefined;
  return byLabel ? byLabel.choice_id : null;
}

/**
 * Returns a concise single-line summary for a branch history item.
 */
export function summarizeBranchItem(item: BranchHistoryItem, maxLen = 90): string {
  const summary = (item.summary || "").trim();
  if (summary) return summary;
  const fallback = (item.narrative || item.pages?.[0] || "").replace(/\s+/g, " ").trim();
  if (!fallback) return "暂无本幕概括";
  return fallback.length > maxLen ? `${fallback.slice(0, maxLen)}…` : fallback;
}
