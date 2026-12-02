import { FALLBACK_GENRES, getGenreLabel } from "../../shared/genres";
import type { BranchHistoryItem, ShareCardData, StoryRun } from "../../shared/types";
import type { PosterThemeId } from "./sharePosterRenderer";

export function resolveDefaultEndingPosterTheme(
  _genre?: string | null,
  _storyType?: string | null,
): PosterThemeId {
  return "xuan";
}

export function readTravelerNickname(authorName?: string): string {
  if (authorName?.trim()) return authorName.trim();
  try {
    return window.localStorage.getItem("lks-v2-mock-nickname") || "看山旅人";
  } catch {
    return "看山旅人";
  }
}

export function buildFallbackShareCard(
  runId: string,
  run?: StoryRun | null,
  history?: BranchHistoryItem[],
): ShareCardData {
  const root = run?.tree?.root_id ? run.tree.nodes?.[run.tree.root_id] : undefined;
  const current = run?.tree?.current_node_id ? run.tree.nodes?.[run.tree.current_node_id] : undefined;
  const genre = root?.genre || current?.genre || run?.intent?.genre || "realistic";
  const genreLabel = run?.story_type || getGenreLabel(FALLBACK_GENRES, genre);
  const bgUrl = current?.visual?.background?.url || root?.visual?.background?.url;
  const coverUrl =
    bgUrl && !bgUrl.startsWith("/bg-fallback/") && !bgUrl.startsWith("placeholder://")
      ? bgUrl
      : `/life-crossroads/covers/${genre}.webp`;
  const choiceTrail = (history || [])
    .filter((item) => item.depth >= 1 && item.chosen_from_label)
    .map((item) => item.chosen_from_label)
    .slice(0, 4);
  const rawEnding = (run?.ending_text || current?.narrative || run?.opening_preview || "")
    .replace(/\s+/g, " ")
    .trim();
  const sentences = rawEnding
    .split(/[。！？\n]+/)
    .map((s) => s.trim())
    .filter((s) => s.length >= 12 && s.length <= 48)
    .slice(0, 3)
    .map((s) => `${s}。`);
  const verdict =
    run?.share_verdict?.trim() ||
    sentences[0] ||
    "有些路不是想明白了才走，而是迈出第一步才看见方向。";
  const candidateQuotes = Array.from(new Set([verdict, ...sentences])).slice(0, 4);

  return {
    run_id: runId,
    title: run?.share_title?.trim() || run?.title || `${genreLabel} · 终章`,
    genre,
    genre_label: genreLabel,
    tone: run?.intent?.tone || "",
    theme: run?.intent?.theme || "",
    cover_url: coverUrl,
    completed_at: run?.last_played_at || run?.updated_at || new Date().toISOString(),
    stage_count: Math.max((history || []).length, (run?.current_stage || 0) + 1),
    choice_trail: choiceTrail,
    verdict,
    candidate_quotes: candidateQuotes,
    ending_excerpt: rawEnding.slice(0, 140),
  };
}

export function resolvePosterShareUrl(card: ShareCardData, publishedPostId?: string | null): string {
  const origin = typeof window !== "undefined" ? window.location.origin : "https://renshengchalukou.example";
  const postId = publishedPostId || card.community_post?.post_id || card.share_post_id;
  return postId
    ? `${origin}/v2/share/${encodeURIComponent(postId)}`
    : `${origin}/v2/community?from=poster&genre=${encodeURIComponent(card.genre || "realistic")}`;
}
