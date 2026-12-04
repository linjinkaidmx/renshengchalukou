"""角色绑定使用真实存档、分支及语音适配器，合成上游替换为可观测的测试服务。"""
import pytest

from app.modules.story.models import Ledger, PersonRecord, SpeechSegment, StoryNode, StoryRun
from app.modules.story.repository import StoryRunStore
from app.modules.story.service import MainAgent
from app.modules.voice.service import TTSService
from app.modules.voice.speech_parser import ensure_story_voice_bindings


def line(person, turn, **changes):
    fields = dict(segment_id=f"{turn}-{person.person_id}", character_id=person.person_id,
                  speaker_name=person.name, beat_type="dialogue", speaker_type="character",
                  text=f"第{turn}回合，我到了。")
    return SpeechSegment(**(fields | changes))


@pytest.mark.asyncio
async def test_ten_rounds_and_archive_replay_keep_each_original_voice(tmp_path, monkeypatch):
    catalog = [
        {"voice_id": f"{g}-{bucket}", "gender": g, "age": bucket}
        for g in ("female", "male") for bucket in ("young", "middle_aged", "old")
    ]
    catalog.append(dict(catalog[3], voice_id="male-young-2"))
    tts = TTSService(breeze_api_key="test", cache_dir=tmp_path / "audio")
    run = StoryRun(run_id="voice-ten", ledger=Ledger(persons=[
        PersonRecord(person_id=pid, name=name, aliases=[alias], age=str(age), gender=g, role=role)
        for pid, name, alias, age, g, role in (
            ("fy", "沈宁", "阿宁", 22, "女", "主角"), ("my", "许舟", "阿舟", 22, "男", "配角"),
            ("fm", "方静", "方姨", 50, "女", "配角"), ("mm", "陈峰", "陈叔", 50, "男", "配角"),
            ("fo", "孙梅", "孙奶奶", 68, "女", "配角"), ("mo", "陆衡", "陆爷爷", 68, "男", "配角"),
        )
    ]))
    first_voices = {}
    synth_calls = []
    async def upstream(text, voice, **kwargs):
        synth_calls.append(voice)
        return f"{text}/{voice}".encode()
    monkeypatch.setattr(tts, "_call_breeze_synthesize", upstream)
    store = StoryRunStore(tmp_path / "save.db")
    played = 0
    for turn in range(1, 11):
        if turn == 6:
            run.ledger.persons.insert(0, PersonRecord(person_id="new", name="苏珩", age="22", gender="男"))
        people = run.ledger.persons
        cards = [line(p, turn) for p in people]
        legacy = next(s for s in cards if s.character_id == "my")
        legacy.character_id, legacy.speaker_name = None, "阿舟"
        legacy.speaker_gender, legacy.speaker_age = "female", "68"
        parent = None if turn == 1 else ("n5" if turn == 8 else f"n{turn - 1}")
        path = f"{run.tree.nodes[parent].path_id}/{turn}" if parent else "root"
        node = StoryNode(run_id=run.run_id, node_id=f"n{turn}", path_id=path, parent_id=parent, speech_segments=cards)
        run.tree.add(node)
        run.tree.root_id = "n1"
        run.tree.current_node_id = node.node_id
        run.entered_node_ids.append(node.node_id)
        ensure_story_voice_bindings(run, cards, path_id=node.path_id, node_id=node.node_id, voices=catalog, tts_service=tts)
        assert (legacy.character_id, legacy.speaker_gender, legacy.speaker_age) == ("my", "male", "22")
        for card, p in zip(cards, people, strict=True):
            voice = card.voice_id
            assert voice and voice == run.voice_assignments[p.person_id] == p.voice_id
            assert first_voices.setdefault(p.person_id, voice) == voice
            assert tts.get_voice_gender(voice, voices=catalog) == ("female" if p.gender == "女" else "male")
            assert tts.get_voice_age_group(voice, voices=catalog) == {"22": "young", "50": "middle_aged", "68": "old"}[p.age]
            res = await tts.synthesize(card.text, voice_id=voice, character_id=p.person_id)
            assert res and res[0] == f"{card.text}/{voice}".encode()
            played += 1
        store.save(run)
        if turn in (4, 7):
            run = StoryRunStore(tmp_path / "save.db").get(run.run_id)
            assert run.voice_assignments == first_voices
    assert played == 65
    assert first_voices["new"] != first_voices["my"]
    history = MainAgent(enable_prefetch=False).path_history(run)
    assert [h["node_id"] for h in history] == ["n1", "n2", "n3", "n4", "n5", "n8", "n9", "n10"]
    before = list(synth_calls)
    for node in run.tree.nodes.values():
        for card in node.speech_segments:
            assert card.voice_id == first_voices[card.character_id]
            replay = await tts.prepare_stream(card.text, voice_id=card.voice_id, character_id=card.character_id)
            assert replay.cached_audio == f"{card.text}/{card.voice_id}".encode()
    assert synth_calls == before


@pytest.mark.asyncio
async def test_wrong_binding_expires_once_and_two_seniors_can_share(tmp_path, monkeypatch, caplog):
    catalog = [
        {"voice_id": "y", "gender": "male", "age": "young"},
        {"voice_id": "o", "gender": "male", "age": "old"},
    ]
    older = PersonRecord(person_id="old1", name="吴松", age="68", gender="男", voice_id="y")
    other = PersonRecord(person_id="old2", name="唐森", age="68", gender="男", voice_id="o")
    missing = PersonRecord(person_id="gap", name="周岚", age="50", gender="女")
    run = StoryRun(run_id="migration", ledger=Ledger(persons=[older, other, missing]),
                   voice_assignments={"old1": "y", "old2": "o"})
    old_line = line(older, 1, voice_id="y")
    run.tree.add(StoryNode(node_id="past", run_id=run.run_id, speech_segments=[old_line]))
    tts = TTSService(breeze_api_key="test", cache_dir=tmp_path)
    calls = []
    async def upstream(text, voice, **kwargs):
        calls.append(voice)
        return voice.encode()
    monkeypatch.setattr(tts, "_call_breeze_synthesize", upstream)
    assert (await tts.synthesize(old_line.text, voice_id="y", character_id="old1"))[0] == b"y"
    new_lines = [line(p, 2) for p in (older, other, missing)]
    assert ensure_story_voice_bindings(run, new_lines, voices=catalog, tts_service=tts)
    assert run.voice_assignments == {"old1": "o", "old2": "o", "gap": None}
    assert [s.voice_id for s in new_lines] == ["o", "o", None]
    assert old_line.voice_id == "o"
    assert not ensure_story_voice_bindings(run, new_lines, voices=catalog[::-1], tts_service=tts)
    assert caplog.text.count("角色音色缺口") == 1
    assert (await tts.synthesize(old_line.text, voice_id=old_line.voice_id, character_id="old1"))[0] == b"o"
    offline = TTSService(enable_tts=False, cache_dir=tmp_path)
    assert (await offline.prepare_stream(old_line.text, voice_id="o", character_id="old1")).cached_audio == b"o"
    assert calls == ["y", "o"]


def test_branch_names_and_ids_do_not_cross(tmp_path):
    protagonist = PersonRecord(person_id="hero", role="主角", name="林心", gender="女", age="22")
    left = PersonRecord(person_id="left", name="周野", aliases=["小周"], gender="男", age="50", path_scope="root/a")
    right = PersonRecord(person_id="right", name="周野", aliases=["小周"], gender="女", age="22", path_scope="root/b")
    run = StoryRun(run_id="names", ledger=Ledger(persons=[protagonist, left, right]))
    tts = TTSService(tts_provider="edge", cache_dir=tmp_path)
    for branch, expected in (("a", "left"), ("b", "right")):
        cards = [line(left, 1, character_id=None, speaker_name="小周"), line(left, 2, speaker_name="你")]
        ensure_story_voice_bindings(run, cards, path_id="root/" + branch, tts_service=tts)
        assert cards[0].character_id == expected
        assert cards[1].character_id == "left" and cards[1].speaker_name == "周野"
    run.ledger.persons.append(left.model_copy(update={"person_id": "twin"}))
    ambiguous = line(left, 3, character_id=None, voice_id="stale")
    ensure_story_voice_bindings(run, [ambiguous], path_id="root/a", tts_service=tts)
    assert ambiguous.character_id is None and ambiguous.voice_id is None

def test_audition_rejections_migrate_once_and_keep_child_voice_out_of_adult_dialogue(tmp_path):
    tts = TTSService(tts_provider="edge", cache_dir=tmp_path)
    cast = [
        PersonRecord(person_id="m22", name="许舟", gender="男", age="22", voice_id="zh-CN-YunxiaNeural"),
        PersonRecord(person_id="f50", name="方静", gender="女", age="50", voice_id="zh-TW-HsiaoYuNeural"),
        PersonRecord(person_id="m50", name="陈峰", gender="男", age="50", voice_id="zh-TW-YunJheNeural"),
        PersonRecord(person_id="extra", name="苏珩", gender="男", age="22", voice_id="zh-CN-YunxiNeural"),
    ]
    run = StoryRun(run_id="audition", ledger=Ledger(persons=cast),
                   voice_assignments={p.person_id: p.voice_id for p in cast})
    assert ensure_story_voice_bindings(run, [], tts_service=tts)
    assert run.voice_assignments["extra"] == "zh-CN-YunxiNeural"
    assert run.voice_assignments["m22"] == "zh-CN-YunyangNeural"
    assert run.voice_assignments["f50"] == "zh-CN-XiaoxiaoNeural"
    assert run.voice_assignments["m50"] == "zh-CN-YunjianNeural"
    assert tts.resolve_voice_id(None, gender="男", age="9岁") == "zh-CN-YunxiaNeural"
    assert not ensure_story_voice_bindings(run, [], tts_service=tts)


@pytest.mark.asyncio
async def test_yunyang_archive_keeps_young_voice_and_corrects_middle_aged_replay_once(tmp_path, monkeypatch):
    yunyang = "zh-CN-YunyangNeural"
    yunjian = "zh-CN-YunjianNeural"
    cast = [
        PersonRecord(person_id="mid", name="陈峰", gender="男", age="50", voice_id=yunyang),
        PersonRecord(person_id="young", name="苏珩", gender="男", age="22", voice_id=yunyang),
        PersonRecord(person_id="peer", name="方平", gender="男", age="50", voice_id=yunjian),
    ]
    text = "我去拿钥匙。"
    run = StoryRun(run_id="yunyang-archive", ledger=Ledger(persons=cast),
                   voice_assignments={p.person_id: p.voice_id for p in cast})
    cards = [line(p, 1, text=text, voice_id=p.voice_id) for p in cast]
    run.tree.add(StoryNode(node_id="past", run_id=run.run_id, speech_segments=cards))
    db = tmp_path / "save.db"
    StoryRunStore(db).save(run)

    tts = TTSService(tts_provider="edge_breeze", cache_dir=tmp_path / "audio")
    calls = []

    async def upstream(spoken, voice_id, speed):
        calls.append(voice_id)
        return voice_id.encode()

    monkeypatch.setattr(tts, "_call_edge_synthesize", upstream)
    await tts.synthesize(text, voice_id=yunyang)  # 旧档里两人说过同一句，已有云扬的缓存。
    run = StoryRunStore(db).get(run.run_id)
    assert run is not None
    assert ensure_story_voice_bindings(run, [], tts_service=tts)
    assert run.voice_assignments == {"mid": yunjian, "young": yunyang, "peer": yunjian}
    StoryRunStore(db).save(run)

    restored = StoryRunStore(db).get(run.run_id)
    assert restored is not None
    assert not ensure_story_voice_bindings(restored, [], tts_service=tts)
    for card in restored.tree.nodes["past"].speech_segments:
        assert card.voice_id == run.voice_assignments[card.character_id]
        replay = await tts.prepare_stream(
            card.text, character_id=card.character_id, voice_id=card.voice_id, buffered=True,
        )
        assert replay and replay.cached_audio == card.voice_id.encode()
    assert calls == [yunyang, yunjian]


def test_cached_dialogue_exposes_seekable_original_audio(tmp_path, monkeypatch):
    from fastapi import FastAPI
    from fastapi.staticfiles import StaticFiles
    from fastapi.testclient import TestClient
    from app.modules.voice import router as voice_router

    data = b"sample-original-voice" * 32
    tts = TTSService(tts_provider="edge", cache_dir=tmp_path / "tts")
    calls = []
    async def synth(text, voice, speed):
        calls.append(voice)
        return data
    monkeypatch.setattr(tts, "_call_edge_synthesize", synth)
    monkeypatch.setattr(voice_router, "TTSService", lambda: tts)
    api = FastAPI()
    api.include_router(voice_router.router)
    api.mount("/assets", StaticFiles(directory=tmp_path))
    client = TestClient(api)
    body = dict(text="我拿钥匙", character_id="my", speaker_type="character", voice_id="zh-CN-YunxiNeural",
                gender="male", age="22", prefer_url=True)
    url = client.post("/tts/synthesize", json=body).json()["audio_url"]
    assert client.post("/tts/synthesize", json=body | {"prefer_stream": True}).json() == {"audio_url": url}
    response = client.get(url, headers={"Range": "bytes=0-7"})
    assert response.status_code == 206 and response.content == data[:8]
    assert calls == ["zh-CN-YunxiNeural"]
