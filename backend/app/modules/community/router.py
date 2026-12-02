"""社区广场路由（/api/v2/community/posts*）。"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request

from app.common import deps
from app.modules.auth.service import IDENTITIES, Actor, get_actor
from app.modules.community.repository import StoryShareSnapshot, VALID_POSTER_STYLES
from app.modules.story.models import StoryRun

router = APIRouter(tags=["community"])


def resolve_author_nickname(raw: str, actor: Actor, request: Request) -> str:
    nickname = str(raw or "").strip()[:24]
    if not nickname and actor.user_id:
        user = IDENTITIES.session_user(request.cookies.get("lks_sid"))
        if user and user.get("nickname"):
            nickname = str(user["nickname"]).strip()[:24]
    return nickname or "看山旅人"


async def prepare_story_share(
    run: StoryRun,
    *,
    refresh_verdict: bool = False,
    expected_ending_node_id: str | None = None,
) -> tuple[dict[str, Any], StoryShareSnapshot]:
    if run.status != "completed":
        raise HTTPException(status_code=400, detail="故事尚未完结，通关后即可生成分享海报")
    ending_node_id, navigation_epoch = run.tree.current_node_id, run.navigation_epoch
    if expected_ending_node_id and expected_ending_node_id != ending_node_id:
        raise HTTPException(status_code=409, detail="结局已更新，请重新打开海报")
    snapshot = StoryShareSnapshot.capture(run, deps._AGENT.path_history(run))
    if snapshot is None:
        raise HTTPException(status_code=400, detail="完整故事暂不可用")
    try:
        card = await deps._AGENT.generate_share_card(run, force_refresh_verdict=refresh_verdict)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    if run.status != "completed" or (run.tree.current_node_id, run.navigation_epoch) != (ending_node_id, navigation_epoch):
        raise HTTPException(status_code=409, detail="结局已更新，请重新打开海报")
    return card, snapshot


@router.post("/community/posts")
async def publish_community_post(
    payload: dict[str, Any],
    request: Request,
    actor: Actor = Depends(get_actor),
) -> dict[str, Any]:
    """将已完结的对局连同海报判词、版式与旅人感想发布到社区广场。"""
    run_id = str(payload.get("run_id") or "").strip()
    if not run_id:
        raise HTTPException(status_code=400, detail="RUN_ID_REQUIRED")
    run = deps._get_run(run_id, actor)
    if run.status != "completed":
        raise HTTPException(status_code=400, detail="STORY_NOT_COMPLETED")

    card, snapshot = await prepare_story_share(
        run, expected_ending_node_id=str(payload.get("ending_node_id") or "").strip() or None,
    )

    raw_title = (
        str(payload.get("title") or "")
        .replace("\r", " ")
        .replace("\n", " ")
        .strip()
        .strip("《》「」『』\"' ")[:24]
    )
    post_title = raw_title or str(card.get("title") or run.title or "人生岔路口")[:24]

    raw_quote = str(payload.get("quote") or "").replace("\r", " ").replace("\n", " ").strip()
    quote = (raw_quote or str(card.get("verdict") or "")).strip()[:80]
    if not quote:
        quote = "有些路不是想明白了才走，而是迈出第一步才看见方向。"

    user_note = (
        str(payload["user_note"] or "").replace("\r", " ").replace("\n", " ").strip()[:140]
        if "user_note" in payload
        else None
    )
    raw_style = str(payload.get("poster_style") or "xuan").strip().lower()
    poster_style = raw_style if raw_style in VALID_POSTER_STYLES else "xuan"

    nickname = resolve_author_nickname(str(payload.get("author_nickname") or ""), actor, request)

    post = deps._COMMUNITY.save_share_post(
        snapshot=snapshot,
        actor=actor,
        author_nickname=nickname,
        title=post_title,
        genre=str(card.get("genre") or "realistic"),
        genre_label=str(card.get("genre_label") or "都市·现实"),
        tone=str(card.get("tone") or ""),
        theme=str(card.get("theme") or ""),
        cover_url=str(card.get("cover_url") or ""),
        quote=quote,
        status="published",
        user_note=user_note,
        poster_style=poster_style,
    )
    return {"post": post}


@router.get("/community/posts")
async def list_community_posts(
    genre: str | None = None,
    sort: str = "latest",
    limit: int = 24,
    offset: int = 0,
    actor: Actor = Depends(get_actor),
) -> dict[str, Any]:
    """公开获取社区广场作品列表，支持题材筛选与最新/最多共鸣排序。"""
    norm_sort = "popular" if sort == "popular" else "latest"
    posts, total = deps._COMMUNITY.list_posts(
        genre=genre,
        sort=norm_sort,
        limit=limit,
        offset=offset,
        actor=actor,
    )
    return {"posts": posts, "total": total}


@router.get("/community/posts/{post_id}")
async def get_community_post(
    post_id: str,
    actor: Actor = Depends(get_actor),
) -> dict[str, Any]:
    """公开获取单个分享作品详情及关联的完整故事历程（序章、全幕正文与岔路选项）。"""
    detail = deps._COMMUNITY.get_post_detail(post_id, actor=actor)
    if detail is None:
        raise HTTPException(status_code=404, detail="COMMUNITY_POST_NOT_FOUND")
    post, saved_story = detail
    run = deps._RUNS.get(post["run_id"])
    if saved_story is None and run is not None and run.status == "completed":
        candidate = StoryShareSnapshot.capture(run, deps._AGENT.path_history(run))
        if candidate is not None:
            saved_story = deps._COMMUNITY.backfill_story_snapshot(post_id, candidate)

    story_payload: dict[str, Any] | None = None
    if saved_story is not None:
        if run is not None:
            StoryShareSnapshot.fill_missing_images(saved_story, run)
        story_payload = {
            "run_id": post["run_id"],
            "title": post["title"],
            "genre": post["genre"],
            "genre_label": post["genre_label"],
            **saved_story,
        }
    return {"post": post, "story": story_payload}


@router.post("/community/posts/{post_id}/like")
async def toggle_community_like(
    post_id: str,
    actor: Actor = Depends(get_actor),
) -> dict[str, Any]:
    """为社区作品切换共鸣点赞状态（同访客/用户自动去重）。"""
    result = deps._COMMUNITY.toggle_like(post_id, actor)
    if result is None:
        raise HTTPException(status_code=404, detail="COMMUNITY_POST_NOT_FOUND")
    liked, likes_count = result
    return {"post_id": post_id, "liked": liked, "likes_count": likes_count}


@router.post("/community/posts/{post_id}/replay")
async def replay_community_post(
    post_id: str,
    actor: Actor = Depends(get_actor),
) -> dict[str, Any]:
    """记录同主题再走一遍次数，并返回可直接建局的种子设定。"""
    post = deps._COMMUNITY.record_replay(post_id, actor=actor)
    if post is None:
        raise HTTPException(status_code=404, detail="COMMUNITY_POST_NOT_FOUND")
    return {
        "post_id": post_id,
        "replays_count": post["replays_count"],
        "seed": {
            "theme": post["theme"] or post["title"],
            "genre": post["genre"],
            "tone": post["tone"] or "克制真实",
        },
    }


@router.delete("/community/posts/{post_id}")
async def delete_community_post(
    post_id: str,
    actor: Actor = Depends(get_actor),
) -> dict[str, Any]:
    """作者撤回自己发布到社区广场的作品。"""
    outcome = deps._COMMUNITY.delete_post(post_id, actor)
    if outcome == "not_found":
        raise HTTPException(status_code=404, detail="COMMUNITY_POST_NOT_FOUND")
    if outcome == "forbidden":
        raise HTTPException(status_code=403, detail="COMMUNITY_POST_FORBIDDEN")
    return {"deleted": True, "post_id": post_id}
