/**
 * Waiting-state copy for first-act generation.
 * Never pass raw backend status messages to the player: they may contain story-specific details.
 */
export function getSafeOpeningStatusMessage(
  stage: string | null | undefined,
  ready: boolean,
): string {
  if (ready) return "第一幕已经准备好，随时可以开始。";
  const normalizedStage = (stage || "").trim().toLowerCase();
  if (["searching", "planning", "base_post_locked"].includes(normalizedStage)) {
    return "正在准备故事素材…";
  }
  if (["digesting", "completeness_check", "extract_protagonist"].includes(normalizedStage)) {
    return "正在整理故事线索…";
  }
  if (["materials_ready", "writing", "rewrite_story", "polish_story", "extract_branches"].includes(normalizedStage)) {
    return "正在编织第一幕…";
  }
  if (["validating_choices", "ledger", "committing", "ready"].includes(normalizedStage)) {
    return "正在完成最后检查…";
  }
  return "正在为你准备第一幕…";
}
