"""Edge 基础音色与 Breeze 中年女声共用时的选声、存档和 HTTP 播放。"""
from contextlib import asynccontextmanager
import json

from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles
from fastapi.testclient import TestClient
import httpx
import pytest

from app.modules.story.models import Ledger, PersonRecord, SpeechSegment, StoryRun
from app.modules.story.repository import StoryRunStore
from app.modules.voice import router as voice_router
from app.modules.voice import service as voice_service
from app.modules.voice.service import TTSNotConfiguredError, TTSService
from app.modules.voice.speech_parser import ensure_story_voice_bindings


XIAOXIAO = "zh-CN-XiaoxiaoNeural"
COACH = "voc_8w4s5q7pv35b"


@pytest.mark.asyncio
async def test_only_eligible_characters_can_draw_the_supplemental_voice(tmp_path):
    mixed = TTSService(tts_provider="edge_breeze", breeze_api_key="test", cache_dir=tmp_path)
    single = TTSService(tts_provider="edge", breeze_api_key="test")
    no_key = TTSService(tts_provider="edge_breeze", breeze_api_key="", cache_dir=tmp_path)
    catalog = await mixed.list_voices()
    assert catalog == mixed.get_cached_voices()
    assert {v["voice_id"] for v in catalog if v["provider"] == "breeze"} == {COACH}
    assert await single.list_voices() == await no_key.list_voices()
    for svc in (single, no_key):
        assert not svc.is_voice_compatible(COACH)
        assert not any(v["voice_id"] == COACH for v in svc.get_cached_voices())
        assert svc.resolve_voice_id(None, gender="女", age="50", exclude_voice_ids=[XIAOXIAO]) == XIAOXIAO

    used = [v["voice_id"] for v in catalog if v["voice_id"] != COACH]
    assert mixed.is_voice_compatible(COACH)
    assert mixed.resolve_voice_id(None, gender="女", age="50") == XIAOXIAO
    assert mixed.resolve_voice_id(None, gender="女", age="50", exclude_voice_ids=used) == COACH
    assert mixed.resolve_voice_id(None, gender="女", age="50", exclude_voice_ids=[*used, COACH]) in (XIAOXIAO, COACH)
    assert mixed.resolve_voice_id(None, gender="女", age="50", exclude_voice_ids=used, provider_override="edge") == XIAOXIAO
    for gender, age in (("女", "22"), ("女", "68"), ("男", "50"), ("女", None), (None, "50")):
        assert mixed.resolve_voice_id(None, gender=gender, age=age, exclude_voice_ids=used) != COACH
    ticket = await mixed.prepare_stream("我明天再来。", voice_id=COACH, gender="女", age="50", character_id="zhou")
    assert ticket and ticket.ticket_id
    with pytest.raises(TTSNotConfiguredError):
        await anext(no_key.stream_by_ticket(ticket.ticket_id))


def test_newcomer_and_key_changes_preserve_archived_character_voices(tmp_path):
    old = PersonRecord(person_id="fang", name="方静", gender="女", age="50")
    run = StoryRun(run_id="coach", ledger=Ledger(persons=[old]))
    database = tmp_path / "save.db"
    no_key = TTSService(tts_provider="edge_breeze", breeze_api_key="")
    mixed = TTSService(tts_provider="edge_breeze", breeze_api_key="test")
    for turn in range(1, 11):
        if turn == 6:
            run.ledger.persons.insert(0, PersonRecord(person_id="zhou", name="周敏", gender="女", age="50"))
        cards = [
            SpeechSegment(segment_id=f"{turn}-{p.person_id}", character_id=p.person_id, speaker_name=p.name,
                          beat_type="dialogue", speaker_type="character", text="我来拿钥匙。")
            for p in run.ledger.persons
        ]
        svc = mixed if turn in (6, 7, 10) else no_key
        ensure_story_voice_bindings(run, cards, tts_service=svc)
        expected = {"fang": XIAOXIAO} if turn < 6 else {"fang": XIAOXIAO, "zhou": COACH}
        assert run.voice_assignments == expected
        assert {s.character_id: s.voice_id for s in cards} == expected
        StoryRunStore(database).save(run)
        run = StoryRunStore(database).get("coach")
        assert run.voice_assignments == expected


def test_http_serves_each_original_voice_and_caches_it_for_offline_replay(tmp_path, monkeypatch):
    monkeypatch.setenv("TTS_PROVIDER", "edge_breeze")
    monkeypatch.setenv("BREEZE_API_KEY", "test-only")
    monkeypatch.setattr(voice_router, "TTSService", lambda: TTSService(cache_dir=tmp_path / "tts"))
    edge_calls, breeze_calls = [], []

    def breeze(request):
        assert request.headers["xi-api-key"] == "test-only"
        text = json.loads(request.content)["text"]
        breeze_calls.append((request.url.path, text))
        if text == "服务暂时中断。":
            return httpx.Response(503)
        return httpx.Response(200, content=f"{COACH}/{text}".encode())

    @asynccontextmanager
    async def upstream(timeout):
        async with httpx.AsyncClient(transport=httpx.MockTransport(breeze)) as client:
            yield client

    async def edge(self, spoken, voice_id, speed):
        edge_calls.append(voice_id)
        return f"{voice_id}/{spoken}".encode()

    monkeypatch.setattr(voice_service, "_borrow_httpx_client", upstream)
    monkeypatch.setattr(TTSService, "_call_edge_synthesize", edge)
    app = FastAPI()
    app.include_router(voice_router.router, prefix="/api/v2")
    app.mount("/assets", StaticFiles(directory=tmp_path))
    url = "/api/v2/tts/synthesize"
    text = "我来拿钥匙。"
    old = dict(character_id="fang", voice_id=XIAOXIAO, text=text, beat_type="dialogue", gender="女", age="50")
    new = old | dict(character_id="zhou", voice_id=COACH)
    voice_path = "/v1/text-to-speech/" + COACH
    with TestClient(app) as client:
        catalog = client.get("/api/v2/tts/catalog").json()["voices"]
        assert next(v for v in catalog if v["voice_id"] == COACH)["provider"] == "breeze"
        edge_url = client.post(url, json=old | dict(prefer_url=True)).json()["audio_url"]
        ticket = client.post(url, json=new | dict(prefer_stream=True)).json()["audio_url"]
        assert client.get(ticket).content == f"{COACH}/{text}".encode()
        coach_url = client.post(url, json=new | dict(prefer_url=True)).json()["audio_url"]
        assert coach_url != edge_url
        assert client.get(edge_url).content == f"{XIAOXIAO}/{text}".encode()
        assert client.get(coach_url).content == f"{COACH}/{text}".encode()

        preload = new | dict(text="这是下一句。", priority="low", prefer_url=True)
        assert client.post(url, json=preload).json()["audio_url"].startswith("/assets/tts/")
        failed = new | dict(text="服务暂时中断。")
        for _ in range(2):
            assert client.post(url, json=failed).status_code == 502
        assert client.post(url, json=old | dict(text="我接着说。")).status_code == 200
        assert client.post(url, json=new | dict(gender="男")).status_code == 204
        assert client.post(url, json=new | dict(voice_id="voc_other")).status_code == 503

        monkeypatch.setenv("BREEZE_API_KEY", "")
        assert client.post(url, json=new | dict(prefer_stream=True, prefer_url=True)).json() == {"audio_url": coach_url}
        assert client.post(url, json=new).content == f"{COACH}/{text}".encode()
        assert client.post(url, json=failed | dict(prefer_stream=True)).status_code == 503
    assert edge_calls == [XIAOXIAO, XIAOXIAO]
    assert breeze_calls == [(voice_path + "/stream", text), (voice_path, preload["text"]),
                            (voice_path, failed["text"]), (voice_path, failed["text"])]
