"""BGM 曲库管理路由（/api/v2/music/*）。"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException

from app.common import deps

router = APIRouter(tags=["media"])


def _require_music():
    music = deps._MUSIC
    if music is None or not hasattr(music, "curator"):
        raise HTTPException(status_code=503, detail="MUSIC_LIBRARY_UNAVAILABLE")
    return music


@router.get("/music/tracks")
async def list_music_tracks(status: str | None = None) -> dict[str, Any]:
    """列出曲库档案卡；status 可选 candidate / approved / disabled。"""
    music = _require_music()
    if status and status not in ("candidate", "approved", "disabled"):
        raise HTTPException(status_code=400, detail="INVALID_STATUS")
    cards = music.store.list(status=status)
    return {"tracks": [music.track_view(c) for c in cards]}


@router.get("/music/candidates")
async def list_music_candidates() -> dict[str, Any]:
    """列出 candidates/ 目录里还没登记档案卡的音频文件。"""
    music = _require_music()
    return {"candidates": music.curator.list_candidate_files()}


@router.post("/music/tracks")
async def register_music_track(payload: dict[str, Any]) -> dict[str, Any]:
    """登记候选文件为档案卡（status=candidate），试听通过后再调 approve 转正。"""
    music = _require_music()
    filename = payload.get("filename")
    title = payload.get("title")
    if not isinstance(filename, str) or not filename.strip():
        raise HTTPException(status_code=400, detail="FILENAME_REQUIRED")
    if not isinstance(title, str) or not title.strip():
        raise HTTPException(status_code=400, detail="TITLE_REQUIRED")
    try:
        card = music.curator.register(
            filename=filename.strip(),
            title=title.strip(),
            artist=str(payload.get("artist", "") or ""),
            mood=str(payload.get("mood", "") or ""),
            timing=str(payload.get("timing", "") or ""),
            rhythm=str(payload.get("rhythm", "中") or "中"),
            source_site=str(payload.get("source_site", "") or ""),
            source_url=str(payload.get("source_url", "") or ""),
            license=str(payload.get("license", "") or ""),
            note=str(payload.get("note", "") or ""),
        )
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    music.store.save()
    return {"track": music.track_view(card)}


@router.patch("/music/tracks/{track_id}")
async def update_music_track(track_id: str, payload: dict[str, Any]) -> dict[str, Any]:
    """改档案卡标签 / 介绍 / 播放细节（fade_seconds / volume / is_default 等）。"""
    music = _require_music()
    if not isinstance(payload, dict) or not payload:
        raise HTTPException(status_code=400, detail="EMPTY_PATCH")
    try:
        card = music.store.update(track_id, payload)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    music.store.save()
    return {"track": music.track_view(card)}


@router.post("/music/tracks/{track_id}/approve")
async def approve_music_track(track_id: str, payload: dict[str, Any] | None = None) -> dict[str, Any]:
    """试听通过：候选 → 正式（文件搬到 approved/），可顺手设默认曲与播放细节。"""
    music = _require_music()
    body = payload or {}
    try:
        card = music.curator.approve(
            track_id,
            is_default=body.get("is_default"),
            fade_seconds=body.get("fade_seconds"),
            volume=body.get("volume"),
        )
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except (ValueError, FileNotFoundError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {"track": music.track_view(card)}


@router.post("/music/tracks/{track_id}/disable")
async def disable_music_track(track_id: str) -> dict[str, Any]:
    """停用一首歌（不再参与选曲，文件保留在原位）。"""
    music = _require_music()
    try:
        card = music.curator.disable(track_id)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {"track": music.track_view(card)}
