"""语音合成（TTS）路由（/api/v2/tts/*）。"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException, Request, Response
from fastapi.responses import JSONResponse, StreamingResponse

from app.modules.voice.service import TTSNotConfiguredError, TTSService, extract_spoken_dialogue_text

router = APIRouter(tags=["voice"])


@router.get("/tts/catalog")
@router.get("/tts/voices")
async def list_tts_voices() -> dict[str, Any]:
    """返回可用云端 TTS 音色目录（默认免密钥 edge-tts；配置 BREEZE_API_KEY 时优先 Breeze Blue）。"""
    svc = TTSService()
    if not svc.is_enabled:
        return {"provider": svc.active_provider, "enabled": False, "voices": []}
    try:
        voices = await svc.list_voices()
        return {"provider": svc.active_provider, "enabled": True, "voices": voices}
    except Exception as exc:  # noqa: BLE001 - 目录拉取失败不阻断前端打开页面
        return {
            "provider": svc.active_provider,
            "enabled": True,
            "voices": [],
            "error": str(exc)[:160],
        }


@router.post("/tts/synthesize")
async def synthesize_tts_audio(payload: dict[str, Any], request: Request) -> Response:
    """将纯对白正文合成为音频（默认免密钥 edge-tts；配置 BREEZE_API_KEY 优先 Breeze，或可通过 TTS_PROVIDER=zhipu 切换智谱）。"""
    beat_type = payload.get("beat_type")
    if beat_type is not None and str(beat_type).strip():
        if str(beat_type).strip().lower() != "dialogue":
            return Response(status_code=204)

    raw_text = str(payload.get("text") or "")
    if not extract_spoken_dialogue_text(raw_text):
        return Response(status_code=204)

    svc = TTSService()
    try:
        raw_speed = payload.get("speed", 1.0)
        speed = float(raw_speed) if raw_speed is not None else 1.0
    except (TypeError, ValueError):
        speed = 1.0

    persona = payload.get("persona") if isinstance(payload.get("persona"), dict) else None
    prefer_stream = bool(payload.get("prefer_stream"))
    low_priority = str(payload.get("priority") or "").strip().lower() == "low"
    req_voice_id = str(payload.get("voice_id") or "") or None
    req_gender = str(payload.get("gender") or "") or None
    req_age = (
        str(payload.get("age") or "").strip()
        or (str(persona.get("age") or persona.get("age_range") or "").strip() if persona else "")
        or None
    )
    req_char_id = str(payload.get("character_id") or "") or None

    if prefer_stream:
        try:
            prepared = await svc.prepare_stream(
                raw_text,
                voice_id=req_voice_id,
                gender=req_gender,
                age=req_age,
                character_id=req_char_id,
                speed=speed,
                persona=persona,
            )
        except TTSNotConfiguredError as exc:
            raise HTTPException(status_code=503, detail="TTS_NOT_CONFIGURED") from exc
        except Exception as exc:  # noqa: BLE001
            raise HTTPException(status_code=502, detail="TTS_SYNTHESIS_FAILED") from exc

        if prepared is None:
            return Response(status_code=204)
        if prepared.cached_audio is not None:
            return Response(
                content=prepared.cached_audio,
                media_type=prepared.media_type,
                headers={"Cache-Control": "public, max-age=86400"},
            )
        return JSONResponse({"audio_url": f"/api/v2/tts/stream/{prepared.ticket_id}"})

    try:
        res = await svc.synthesize(
            raw_text,
            voice_id=req_voice_id,
            gender=req_gender,
            age=req_age,
            character_id=req_char_id,
            speed=speed,
            persona=persona,
            is_disconnected=request.is_disconnected,
            low_priority=low_priority,
        )
    except TTSNotConfiguredError as exc:
        raise HTTPException(status_code=503, detail="TTS_NOT_CONFIGURED") from exc
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=502, detail="TTS_SYNTHESIS_FAILED") from exc

    if res is None:
        return Response(status_code=204)
    audio_bytes, media_type = res
    return Response(
        content=audio_bytes,
        media_type=media_type,
        headers={"Cache-Control": "public, max-age=86400"},
    )


@router.get("/tts/stream/{ticket_id}")
async def stream_tts_audio(ticket_id: str, request: Request) -> StreamingResponse:
    """按流式票据实时透传 MP3 音频分片，关闭代理缓冲以实现 0.5s~1s 首包起播。"""
    svc = TTSService()
    if not svc.has_stream_ticket(ticket_id):
        raise HTTPException(status_code=404, detail="TTS_STREAM_TICKET_NOT_FOUND")
    return StreamingResponse(
        svc.stream_by_ticket(ticket_id, is_disconnected=request.is_disconnected),
        media_type="audio/mpeg",
        headers={
            "Cache-Control": "no-transform",
            "X-Accel-Buffering": "no",
        },
    )
