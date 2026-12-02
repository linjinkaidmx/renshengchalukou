"""Archive metadata derived only from the committed opening and visited path."""
from __future__ import annotations

import re
from typing import TYPE_CHECKING, Any

from app.modules.guide.prompts import select_genre
from app.common.text_utils import clean_markdown_title, looks_like_planning_outline, sanitize_story_prose

if TYPE_CHECKING:
    from app.modules.story.models import StoryRun, Intent

_GENERIC = {
    "未命名故事", "未命名岔路口", "一段人生岔路口", "人生岔路口", "岔路口开篇",
    "解谜烧脑", "悬疑推理", "恐怖悬疑", "现实人生", "浪漫爱情", "奇幻冒险",
    "细思极恐", "惊悚刺激", "规则怪谈", "心理压迫", "反转再反转", "克苏鲁",
    "现实克制", "言情温情", "治愈释然", "虐心纠结", "爽文逆袭", "恐怖惊悚", "奇幻科幻",
}

# 场景标记（---SCENE:地点·时间·天气---）：给配图 Agent 用的机器标记，
# 档案页摘要/标题兜底里绝不能露出来（2026-11-29 线上实测漏出过）。
_SCENE_MARK_RE = re.compile(r"^\s*---SCENE:[^\-\n]{1,40}---\s*$", re.MULTILINE)
_INLINE_SCENE_MARK_RE = re.compile(r"---SCENE:[^\-\n]{1,40}---")


def _key(text: str) -> str:
    return re.sub(r"[\W_]+", "", text).casefold()


def genre_label(run: StoryRun) -> str:
    return select_genre(run.intent).label if run.intent else "故事"


def _is_placeholder(title: str, intent: Intent | None) -> bool:
    cleaned = clean_markdown_title(title)
    key = _key(cleaned)
    generic = {_key(v) for v in _GENERIC}
    if intent:
        pack = select_genre(intent)
        generic.update(_key(v) for v in (intent.theme, intent.theme[:24], intent.tone, pack.label, pack.genre_id))
    return (
        not key
        or key in generic
        or "待生成" in cleaned
        or bool(re.search(r"创作方案|写作方案|写作大纲|章节定位", cleaned))
        or bool(re.fullmatch(r"开局路线\s*\d+", cleaned))
    )


def clean_opening(text: str) -> str:
    text = sanitize_story_prose(text or "")
    text = re.sub(r"---PAGE---|<<<[^>]+>>>", " ", text)
    text = _SCENE_MARK_RE.sub(" ", text)
    text = _INLINE_SCENE_MARK_RE.sub(" ", text)
    return re.sub(r"\s+", " ", text).strip()


def share_path_summary(
    chapters: list[dict[str, Any]], clean_ending: str, current_stage: int,
) -> tuple[list[str], str, int]:
    choice_trail = [
        chapter["chosen_from_label"].strip()
        for chapter in chapters
        if chapter["depth"] >= 1 and chapter["chosen_from_label"].strip()
    ][:4]
    ending_excerpt = clean_ending[:160] + ("…" if len(clean_ending) > 160 else "")
    return choice_trail, ending_excerpt, max(len(chapters), current_stage + 1)


def committed_opening(run: StoryRun) -> str:
    root = run.tree.nodes.get(run.tree.root_id)
    if root is None:
        return ""
    return clean_opening(root.narrative or " ".join(root.pages))


def opening_title(proposed: str, opening: str, intent: Intent | None) -> str:
    """Validate model titles; missing/old titles use an actual opening phrase, never new fiction."""
    raw_line = clean_markdown_title(((proposed or "").strip().splitlines() or [""])[0])
    title = raw_line.strip("《》「」『』\"' **：:")
    title = re.sub(r"^(?:故事)?标题[：:]\s*", "", title).strip("《》")
    if 6 <= len(title) <= 18 and not _is_placeholder(title, intent):
        return title
    clean = "" if looks_like_planning_outline(opening) else clean_opening(opening)
    clauses = [s.strip(" ，。！？；：、\"“”‘’《》") for s in re.split(r"[。！？；\n，：]", clean)]
    for phrase in clauses:
        if len(phrase) >= 6 and not _is_placeholder(phrase, intent):
            return phrase[:18].rstrip(" ，。！？；：、")
    return clean[:18].rstrip(" ，。！？；：、")


def backfill_title(run: StoryRun) -> bool:
    """Only replace a legacy category/placeholder when the saved root contains prose."""
    opening = committed_opening(run)
    if not opening or not _is_placeholder(run.title, run.intent):
        return False
    candidate = ""
    if run.blueprint and run.opening_id:
        candidate = next((c.title for c in run.blueprint.opening_candidates
                          if c.opening_id == run.opening_id), "")
    title = opening_title(candidate, opening, run.intent)
    if title and title != run.title:
        run.title = title
        return True
    return False


def archive_fields(run: StoryRun) -> dict:
    opening = committed_opening(run)
    title = run.title
    if not opening and run.status in ("intent", "opening", "selecting_opening"):
        title = f"{genre_label(run)} · 待生成"
    elif opening and _is_placeholder(title, run.intent):
        title = opening_title("", opening, run.intent)
    preview = (opening[:59] + "…") if len(opening) > 60 else opening
    current = run.tree.nodes.get(run.tree.current_node_id)
    total = max(0, run.budget.target_nodes)
    depth = min(total, max(0, current.depth)) if current else 0
    return {
        "title": title or f"{genre_label(run)} · 待生成",
        "story_type": genre_label(run),
        "opening_preview": preview or None,
        "current_stage": depth,
        "total_stages": total,
        "last_played_at": (run.last_played_at or run.updated_at).isoformat(),
    }

from app.modules.story.agents.schemas import (  # noqa: E402,F401
    BranchPoint,
    BranchRetrievalDecision,
    CandidateChoiceSpec,
    ContinuityContext,
    LedgerDelta,
    NarrativeGap,
    RawPostItem,
    StoryBlueprint,
)
