from __future__ import annotations

import asyncio
import hashlib
from contextlib import asynccontextmanager
from datetime import timedelta

import pytest

from app.modules.story.service import MainAgent
from app.modules.minigame.registry import MemorySequenceGame, MiniGameValidationError
from app.modules.minigame.service import MiniGameError, MiniGameService
from app.modules.story.models import (
    CharacterCard,
    Choice,
    Intent,
    Ledger,
    MiniGameConfig,
    PersonRecord,
    SpeechSegment,
    StoryNode,
    StoryRun,
    StoryTree,
    utc_now,
)
from app.modules.story.repository import StoryRunStore
from app.modules.voice.speech_parser import build_speech_segments


class _StoryAgentStub:
    def __init__(self, store: StoryRunStore) -> None:
        self.store = store
        self.lock = asyncio.Lock()
        self.choose_calls = 0

    @asynccontextmanager
    async def run_lock(self, _run_id: str):
        async with self.lock:
            yield

    async def _persist_run(self, run: StoryRun) -> None:
        await self.store.save_async(run)

    async def choose(self, run, node_id, choice_id, *, minigame_session_id=None):
        self.choose_calls += 1
        session = run.minigame_sessions[minigame_session_id]
        assert session.status in {"passed", "failed"}
        assert choice_id == session.resolved_choice_id
        child = StoryNode(
            node_id=f"next-{choice_id}",
            run_id=run.run_id,
            parent_id=node_id,
            depth=1,
            chosen_from_label=choice_id,
        )
        run.tree.add(child)
        run.tree.current_node_id = child.node_id
        session.status = "committed"
        session.next_node_id = child.node_id
        return child


def _run() -> StoryRun:
    run = StoryRun(run_id="run-v3", intent=Intent(theme="创业选择"), enable_minigames=True)
    root = StoryNode(
        node_id="root",
        run_id=run.run_id,
        depth=0,
        path_id="root",
        choices=[
            Choice(
                choice_id="bold",
                label="大胆投入",
                minigame=MiniGameConfig(
                    type="memory_sequence",
                    title="记住线索",
                    config={"sequence_length": 4, "display_ms": 800, "attempts": 1},
                    failure_choice_id="safe",
                ),
            ),
            Choice(choice_id="safe", label="稳妥试水"),
            Choice(choice_id="wait", label="先观望"),
        ],
    )
    run.tree.add(root)
    run.tree.root_id = root.node_id
    run.tree.current_node_id = root.node_id
    return run


@pytest.mark.asyncio
async def test_minigame_success_and_failure_resolve_different_story_branches(tmp_path):
    for answer_mode, expected_choice in (("success", "bold"), ("failure", "safe")):
        run = _run()
        store = StoryRunStore(tmp_path / f"{answer_mode}.sqlite")
        agent = _StoryAgentStub(store)
        service = MiniGameService()
        session = await service.start(run, "root", "bold", f"req-{answer_mode}", agent)
        assert "expected_answer" not in session.public_dump()
        assert "minigame_sessions" not in run.public_dump()
        answer = (
            session.expected_answer
            if answer_mode == "success"
            else {"sequence": ["not", "the", "right", "answer"]}
        )

        completed, child = await service.complete(run, session.session_id, answer, agent)

        assert completed.result == ("passed" if answer_mode == "success" else "failed")
        assert completed.resolved_choice_id == expected_choice
        assert child is not None and child.chosen_from_label == expected_choice
        assert run.tree.current_node_id == child.node_id
        assert completed.status == "committed"


@pytest.mark.asyncio
async def test_minigame_session_persists_resumes_and_duplicate_complete_is_idempotent(tmp_path):
    run = _run()
    db_path = tmp_path / "resume.sqlite"
    store = StoryRunStore(db_path)
    agent = _StoryAgentStub(store)
    service = MiniGameService()
    session = await service.start(run, "root", "bold", "same-request", agent)

    restored_store = StoryRunStore(db_path)
    restored = restored_store.get(run.run_id)
    assert restored is not None
    resumed = await service.resume(restored, session.session_id, _StoryAgentStub(restored_store))
    assert resumed.status == "pending"
    assert resumed.challenge_payload == session.challenge_payload

    answer = session.expected_answer
    restored_agent = _StoryAgentStub(restored_store)
    first, second = await asyncio.gather(
        service.complete(restored, session.session_id, answer, restored_agent),
        service.complete(restored, session.session_id, answer, restored_agent),
    )
    assert first[0].status == second[0].status == "committed"
    assert restored_agent.choose_calls == 1
    assert restored.tree.current_node_id == first[1].node_id


@pytest.mark.asyncio
async def test_minigame_rejects_client_passed_flag_and_stale_sessions(tmp_path):
    run = _run()
    store = StoryRunStore(tmp_path / "guard.sqlite")
    agent = _StoryAgentStub(store)
    service = MiniGameService()
    session = await service.start(run, "root", "bold", "req-guard", agent)

    with pytest.raises(MiniGameError, match="passed"):
        await service.complete(run, session.session_id, {"passed": True}, agent)
    assert run.tree.current_node_id == "root"

    run.tree.current_node_id = "another-node"
    stale = await service.resume(run, session.session_id, agent)
    assert stale.status == "invalidated"
    with pytest.raises(MiniGameError, match="INVALIDATED"):
        await service.complete(run, session.session_id, {"sequence": []}, agent)


def test_main_agent_choose_cannot_bypass_configured_minigame():
    agent = MainAgent(enable_prefetch=False)
    run = _run()
    with pytest.raises(ValueError, match="MINIGAME_REQUIRED"):
        asyncio.run(agent.choose(run, "root", "bold"))
    with pytest.raises(ValueError, match="MINIGAME_REQUIRED"):
        asyncio.run(agent.choose(run, "root", "safe"))
    with pytest.raises(ValueError, match="MINIGAME_REQUIRED"):
        asyncio.run(agent.choose(run, "root", custom_choice="我另选一条路"))
    # 同节点的其他普通选项仍走旧 choose 流程。
    agent._validate_minigame_authorization(run, run.tree.nodes["root"], "wait", None)


def test_memory_game_validates_exact_sequence_and_rejects_forged_result():
    game = MemorySequenceGame()
    challenge = game.create_challenge({"sequence_length": 4, "display_ms": 800, "attempts": 1})
    assert game.validate_answer(challenge.expected_answer, challenge.expected_answer)
    with pytest.raises(ValueError, match="passed"):
        game.validate_answer({"passed": True}, challenge.expected_answer)


def test_speech_segments_bind_character_voice_and_default_to_narrator():
    ledger = Ledger(
        persons=[
            PersonRecord(
                person_id="character-xiaolin",
                name="小林",
                role="supporting",
                voice_id="browser:voice-xiaolin",
                path_scope="shared",
            )
        ]
    )
    segments = build_speech_segments(
        node_id="node-1",
        pages=["小林轻声说：“我会留下。”\n\n窗外的路灯亮着，风轻轻吹过走廊。"],
        narrative="",
        ledger=ledger,
        path_id="root",
    )
    character = next(segment for segment in segments if segment.speaker_type == "character")
    narrator = next(segment for segment in segments if segment.speaker_type == "narrator")
    assert character.character_id == "character-xiaolin"
    assert character.text == "我会留下"
    assert narrator.character_id is None


def test_minigame_trigger_only_marks_first_bold_key_choice():
    key_node = StoryNode(
        node_id="key",
        run_id="run-v3",
        depth=1,
        choices=[
            Choice(choice_id="bold", label="冲出去", tension="bold"),
            Choice(choice_id="safe", label="先等等", tension="steady"),
        ],
    )
    MainAgent._attach_demo_minigame_gate(key_node)
    assert key_node.choices[0].minigame is not None
    assert key_node.choices[0].minigame.failure_choice_id == "safe"

    ordinary_node = StoryNode(
        node_id="ordinary",
        run_id="run-v3",
        depth=1,
        choices=[
            Choice(choice_id="a", label="先观察", tension="twist"),
            Choice(choice_id="b", label="再考虑", tension="steady"),
        ],
    )
    MainAgent._attach_demo_minigame_gate(ordinary_node)
    assert all(choice.minigame is None for choice in ordinary_node.choices)


def test_character_voice_update_endpoint_reuses_existing_ledger_person(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient

    from app.common import deps as api_module
    from app.main import app
    from app.modules.story.models import StoryTree

    store = StoryRunStore(tmp_path / "voice-api.sqlite")
    agent = MainAgent(on_run_mutated=store.save_async)
    run = StoryRun(
        anon_token=hashlib.sha256(("a" * 64).encode()).hexdigest(),
        run_id="run-voice-api",
        intent=Intent(theme="人物音色"),
        ledger=Ledger(
            persons=[
                PersonRecord(
                    person_id="character-voice-1",
                    name="小林",
                    gender="男",
                    age="22",
                    role="supporting",
                    path_scope="shared",
                )
            ]
        ),
    )
    root = StoryNode(
        node_id="voice-root",
        run_id=run.run_id,
        path_id="root",
        speech_segments=[
            SpeechSegment(
                segment_id="voice-seg-1",
                page_index=0,
                order=0,
                speaker_type="character",
                character_id="character-voice-1",
                speaker_name="小林",
                beat_type="dialogue",
                text="我会一直在这里。",
            )
        ],
    )
    run.tree = StoryTree(run_id=run.run_id, root_id=root.node_id, current_node_id=root.node_id)
    run.tree.add(root)
    asyncio.run(store.save_async(run))
    monkeypatch.setattr(api_module, "_RUNS", store)
    monkeypatch.setattr(api_module, "_AGENT", agent)

    client = TestClient(app)
    client.cookies.set("lks_anon", "a" * 64)
    response = client.patch(
        f"/api/v2/stories/{run.run_id}/characters/character-voice-1/voice",
        json={"voice_id": "browser:voice-xiaolin"},
    )
    assert response.status_code == 200
    assert response.json()["character_profile"]["voiceId"] == "browser:voice-xiaolin"
    restored = store.get(run.run_id)
    assert restored is not None
    assert restored.ledger.persons[0].voice_id == "browser:voice-xiaolin"
    assert restored.voice_assignments.get("character-voice-1") == "browser:voice-xiaolin"
    assert restored.tree.nodes["voice-root"].speech_segments[0].voice_id == "browser:voice-xiaolin"

    url = f"/api/v2/stories/{run.run_id}/characters/character-voice-1/voice"
    assert client.patch(url, json={"voice_id": "zh-CN-YunxiaNeural"}).status_code == 422
    assert client.patch(url, json={"voice_id": "zh-CN-YunjianNeural"}).status_code == 422
    assert store.get(run.run_id).voice_assignments["character-voice-1"] == "browser:voice-xiaolin"
    selected = client.patch(url, json={"voice_id": "zh-CN-YunyangNeural"})
    assert selected.status_code == 200
    assert selected.json()["character_profile"]["voiceId"] == "zh-CN-YunyangNeural"
    auto_voice = client.patch(url, json={"voice_id": "browser:default"}).json()["character_profile"]["voiceId"]
    assert auto_voice in {"zh-CN-YunxiNeural", "zh-CN-YunyangNeural"}


def test_minigame_http_start_resume_complete_and_choose_bypass_protection(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient

    from app.common import deps as api_module
    from app.main import app
    from app.modules.story.models import StoryTree

    store = StoryRunStore(tmp_path / "minigame-api.sqlite")
    agent = MainAgent(on_run_mutated=store.save_async)
    run = StoryRun(
        anon_token=hashlib.sha256(("a" * 64).encode()).hexdigest(),
        run_id="run-minigame-api",
        intent=Intent(theme="雨夜追人"),
        enable_minigames=True,
    )
    root = StoryNode(
        node_id="root",
        run_id=run.run_id,
        depth=0,
        path_id="root",
        choices=[
            Choice(
                choice_id="chase",
                label="冲出去追上他",
                tension="bold",
                minigame=MiniGameConfig(
                    type="memory_sequence",
                    title="记住线索",
                    config={"sequence_length": 4, "display_ms": 800, "attempts": 1},
                    failure_choice_id="miss",
                ),
            ),
            Choice(choice_id="miss", label="错过了他", tension="steady"),
        ],
    )
    run.tree = StoryTree(run_id=run.run_id, root_id=root.node_id, current_node_id=root.node_id)
    run.tree.add(root)
    asyncio.run(store.save_async(run))
    monkeypatch.setattr(api_module, "_RUNS", store)
    monkeypatch.setattr(api_module, "_AGENT", agent)
    monkeypatch.setattr(api_module, "_MINIGAMES", MiniGameService())

    client = TestClient(app)
    client.cookies.set("lks_anon", "a" * 64)
    bypass = client.post(
        f"/api/v2/stories/{run.run_id}/nodes/root/choose",
        json={"choice_id": "miss"},
    )
    assert bypass.status_code == 400
    assert "MINIGAME_REQUIRED" in bypass.json()["detail"]

    started = client.post(
        f"/api/v2/stories/{run.run_id}/nodes/root/choices/chase/minigame/start",
        json={"client_request_id": "api-request-1"},
    )
    assert started.status_code == 200
    public_session = started.json()["session"]
    assert "expected_answer" not in public_session
    assert public_session["status"] == "pending"

    resumed = client.get(
        f"/api/v2/stories/{run.run_id}/minigame-sessions/{public_session['session_id']}"
    )
    assert resumed.status_code == 200
    assert resumed.json()["session"]["status"] == "pending"

    choose_calls = 0

    async def deterministic_choose(run_arg, node_id, choice_id, *, minigame_session_id=None, custom_choice=None):
        nonlocal choose_calls
        choose_calls += 1
        assert choice_id == "miss"
        session = run_arg.minigame_sessions[minigame_session_id]
        child = StoryNode(
            node_id="after-failure",
            run_id=run_arg.run_id,
            parent_id=node_id,
            depth=1,
            chosen_from_label="错过了他",
        )
        run_arg.tree.add(child)
        run_arg.tree.current_node_id = child.node_id
        session.status = "committed"
        session.next_node_id = child.node_id
        await store.save_async(run_arg)
        return child

    monkeypatch.setattr(agent, "choose", deterministic_choose)
    completed = client.post(
        f"/api/v2/stories/{run.run_id}/minigame-sessions/{public_session['session_id']}/complete",
        json={"answer": {"sequence": ["wrong"]}},
    )
    assert completed.status_code == 200
    assert completed.json()["result"] == "failed"
    assert completed.json()["resolved_choice_id"] == "miss"
    assert completed.json()["node"]["node_id"] == "after-failure"

    replay = client.post(
        f"/api/v2/stories/{run.run_id}/minigame-sessions/{public_session['session_id']}/complete",
        json={"answer": {"sequence": ["wrong"]}},
    )
    assert replay.status_code == 200
    assert replay.json()["node"]["node_id"] == "after-failure"
    assert choose_calls == 1


@pytest.mark.asyncio
async def test_minigame_start_expires_stale_pending_and_hides_sequence_after_display_deadline(tmp_path):
    run = _run()
    store = StoryRunStore(tmp_path / "expire.sqlite")
    agent = _StoryAgentStub(store)
    service = MiniGameService()

    first = await service.start(run, "root", "bold", "req-1", agent)
    assert "sequence" in first.public_dump()["challenge_payload"]

    # 模拟超过展示窗口，再调用 resume() 时不得重新泄露序列答案。
    first.display_deadline = utc_now() - timedelta(seconds=1)
    resumed = await service.resume(run, first.session_id, agent)
    resumed_payload = resumed.public_dump()["challenge_payload"]
    assert "sequence" not in resumed_payload
    assert resumed_payload.get("reveal_expired") is True

    # 模拟超过整体 TTL，再次 start() 必须把旧会话标为 expired 并新建会话。
    first.expires_at = utc_now() - timedelta(seconds=1)
    second = await service.start(run, "root", "bold", "req-2", agent)
    assert first.status == "expired"
    assert second.session_id != first.session_id
    assert second.status == "pending"
    assert len(service._session_locks) == 0


def test_memory_game_supports_custom_symbols_and_rejects_invalid_symbols():
    game = MemorySequenceGame()
    challenge = game.create_challenge(
        {
            "sequence_length": 3,
            "display_ms": 2200,
            "attempts": 1,
            "symbols": ["门禁", "车票", "密钥", "工牌"],
        }
    )
    assert len(challenge.challenge_payload["sequence"]) == 3
    assert set(challenge.challenge_payload["sequence"]).issubset({"门禁", "车票", "密钥", "工牌"})
    assert challenge.challenge_payload["options"] == ["门禁", "车票", "密钥", "工牌"]

    with pytest.raises(MiniGameValidationError, match="重复"):
        game.create_challenge({"symbols": ["门禁", "门禁", "车票"]})
    with pytest.raises(MiniGameValidationError, match="3~8"):
        game.create_challenge({"symbols": ["门禁", "车票"]})


def test_speech_segments_supports_protagonist_colon_continuation_and_proximity():
    ledger = Ledger(
        persons=[
            PersonRecord(
                person_id="p-protagonist",
                name="林舟",
                role="protagonist",
                voice_id="browser:protag",
                path_scope="shared",
            ),
            PersonRecord(
                person_id="character-xiaolin",
                name="小林",
                role="supporting",
                voice_id="browser:xiaolin",
                path_scope="shared",
            ),
            PersonRecord(
                person_id="character-chen",
                name="陈明远",
                role="supporting",
                voice_id="browser:chen",
                path_scope="shared",
            ),
        ]
    )
    pages = [
        "你说：“我也这么想。”小林：“今天别加班了。”",
        "小林看着陈明远说：“其实是我。”“先等等，”小林顿了顿，又补充道：“别急。”",
    ]
    segments = build_speech_segments(
        node_id="n-speech",
        pages=pages,
        narrative="",
        ledger=ledger,
        path_id="root",
    )
    char_segments = [(seg.page_index, seg.character_id, seg.text) for seg in segments if seg.speaker_type == "character"]
    assert char_segments == [
        (0, "p-protagonist", "我也这么想"),
        (0, "character-xiaolin", "今天别加班了"),
        (1, "character-xiaolin", "其实是我"),
        (1, "character-xiaolin", "【停顿了片刻】 先等等，别急"),
    ]


@pytest.mark.asyncio
async def test_rewind_preserves_voice_ids_and_path_history_includes_speech_segments(tmp_path):
    store = StoryRunStore(tmp_path / "rewind-voice.sqlite")
    agent = MainAgent(enable_prefetch=False, on_run_mutated=store.save_async)
    run = StoryRun(
        run_id="run-rewind-voice",
        intent=Intent(theme="夜班抉择"),
        ledger=Ledger(
            persons=[
                PersonRecord(
                    person_id="p-protagonist",
                    name="林舟",
                    role="protagonist",
                    voice_id="browser:protag-v1",
                    path_scope="shared",
                )
            ]
        ),
    )
    root = StoryNode(
        node_id="root",
        run_id=run.run_id,
        depth=0,
        path_id="root",
        pages=["小林轻声说：“先看看情况。”"],
        narrative="小林轻声说：“先看看情况。”",
        character_cards=[
            CharacterCard(
                character_id="character-xiaolin",
                name="小林",
                identity_hint="同事",
                relationship_to_protagonist="同事",
                source_node_id="root",
                path_id="root",
                source_text="小林轻声说",
                narrative_evidence="小林轻声说",
                source_post_id=None,
                source_slice_id=None,
            )
        ],
        choices=[Choice(choice_id="c1", label="继续")],
    )
    child = StoryNode(
        node_id="child-1",
        run_id=run.run_id,
        parent_id="root",
        depth=1,
        path_id="root",
        pages=["你叹了口气：“走吧。”"],
        narrative="你叹了口气：“走吧。”",
        chosen_from_label="继续",
        choice_id_from="c1",
    )
    run.tree = StoryTree(run_id=run.run_id, root_id="root", current_node_id="child-1")
    run.tree.add(root)
    run.tree.add(child)
    agent._commit_ledger_delta(run, root)
    agent._commit_ledger_delta(run, child)

    xiaolin = next(p for p in run.ledger.persons if p.person_id == "character-xiaolin")
    xiaolin.voice_id = "browser:xiaolin-v2"
    run.voice_assignments[xiaolin.person_id] = xiaolin.voice_id

    history_before = agent.path_history(run)
    assert len(history_before) == 2
    assert len(history_before[0]["speech_segments"]) >= 1
    assert history_before[0]["speech_segments"][-1]["character_id"] == "character-xiaolin"

    rewound = await agent.rewind(run)
    assert rewound.node_id == "root"

    protag_after = next(p for p in run.ledger.persons if p.person_id == "p-protagonist")
    xiaolin_after = next(p for p in run.ledger.persons if p.person_id == "character-xiaolin")
    assert protag_after.voice_id == "browser:protag-v1"
    assert xiaolin_after.voice_id == "browser:xiaolin-v2"


def test_speech_segments_does_not_misattribute_possessive_or_recipient_you():
    ledger = Ledger(
        persons=[
            PersonRecord(
                person_id="p-protagonist",
                name="林舟",
                role="protagonist",
                voice_id="browser:protag",
                path_scope="shared",
            ),
            PersonRecord(
                person_id="character-xiaolin",
                name="小林",
                role="supporting",
                voice_id="browser:xiaolin",
                path_scope="shared",
            ),
        ]
    )
    pages = [
        "你的朋友叹了口气：“走吧。”你们齐声说道：“好的。”"
        "小林替你解释道：“不是这样的。”小林给你发消息：“到了。”"
    ]
    segments = build_speech_segments(
        node_id="n-you-guard",
        pages=pages,
        narrative="",
        ledger=ledger,
        path_id="root",
    )
    char_segments = [(seg.character_id, seg.text) for seg in segments if seg.speaker_type == "character"]
    assert char_segments == [
        ("character-xiaolin", "不是这样的，到了"),
    ]


@pytest.mark.asyncio
async def test_validate_minigame_authorization_handles_naive_expires_at(tmp_path):
    run = _run()
    store = StoryRunStore(tmp_path / "naive-dt.sqlite")
    agent_stub = _StoryAgentStub(store)
    service = MiniGameService()
    session = await service.start(run, "root", "bold", "req-naive", agent_stub)
    session.status = "passed"
    session.result = "passed"
    session.resolved_choice_id = "bold"
    session.submitted_answer_hash = "hash-1"
    session.expires_at = (utc_now() + timedelta(minutes=5)).replace(tzinfo=None)

    main_agent = MainAgent(enable_prefetch=False)
    main_agent._validate_minigame_authorization(run, run.tree.nodes["root"], "bold", session.session_id)


def test_minigame_two_step_judge_then_commit(tmp_path, monkeypatch):
    import hashlib
    from fastapi.testclient import TestClient

    from app.common import deps as api_module
    from app.main import app
    from app.modules.story.models import StoryTree

    store = StoryRunStore(tmp_path / "two-step.sqlite")
    agent = MainAgent(enable_prefetch=False, on_run_mutated=store.save_async)
    run = StoryRun(
        anon_token=hashlib.sha256(("a" * 64).encode()).hexdigest(),
        run_id="run-two-step",
        intent=Intent(theme="雨夜选择"),
        enable_minigames=True,
    )
    root = StoryNode(
        node_id="root",
        run_id=run.run_id,
        depth=0,
        path_id="root",
        choices=[
            Choice(
                choice_id="chase",
                label="追上去",
                tension="bold",
                minigame=MiniGameConfig(
                    type="memory_sequence",
                    title="记住线索",
                    config={"sequence_length": 4, "display_ms": 800, "attempts": 1},
                    failure_choice_id="miss",
                ),
            ),
            Choice(choice_id="miss", label="停在原地", tension="steady"),
        ],
    )
    run.tree = StoryTree(run_id=run.run_id, root_id=root.node_id, current_node_id=root.node_id)
    run.tree.add(root)
    asyncio.run(store.save_async(run))
    monkeypatch.setattr(api_module, "_RUNS", store)
    monkeypatch.setattr(api_module, "_AGENT", agent)
    monkeypatch.setattr(api_module, "_MINIGAMES", MiniGameService())

    choose_calls = 0

    async def deterministic_choose(run_arg, node_id, choice_id, *, minigame_session_id=None, custom_choice=None):
        nonlocal choose_calls
        choose_calls += 1
        session = run_arg.minigame_sessions[minigame_session_id]
        child = StoryNode(
            node_id="after-step-2",
            run_id=run_arg.run_id,
            parent_id=node_id,
            depth=1,
            chosen_from_label="停在原地",
        )
        run_arg.tree.add(child)
        run_arg.tree.current_node_id = child.node_id
        session.status = "committed"
        session.next_node_id = child.node_id
        await store.save_async(run_arg)
        return child

    monkeypatch.setattr(agent, "choose", deterministic_choose)
    client = TestClient(app)
    client.cookies.set("lks_anon", "a" * 64)

    started = client.post(
        f"/api/v2/stories/{run.run_id}/nodes/root/choices/chase/minigame/start",
        json={"client_request_id": "req-two-step"},
    )
    assert started.status_code == 200
    session_id = started.json()["session"]["session_id"]

    bad_commit = client.post(
        f"/api/v2/stories/{run.run_id}/minigame-sessions/{session_id}/complete",
        json={"answer": {"sequence": ["wrong"]}, "commit": "false"},
    )
    assert bad_commit.status_code == 400
    assert bad_commit.json()["detail"] == "MINIGAME_COMMIT_MUST_BE_BOOL"

    judged = client.post(
        f"/api/v2/stories/{run.run_id}/minigame-sessions/{session_id}/complete",
        json={"answer": {"sequence": ["wrong"]}, "commit": False},
    )
    assert judged.status_code == 200
    assert judged.json()["result"] == "failed"
    assert judged.json()["session"]["status"] == "failed"
    assert judged.json()["node"] is None
    assert choose_calls == 0

    committed = client.post(
        f"/api/v2/stories/{run.run_id}/minigame-sessions/{session_id}/complete",
        json={},
    )
    assert committed.status_code == 200
    assert committed.json()["session"]["status"] == "committed"
    assert committed.json()["node"]["node_id"] == "after-step-2"
    assert choose_calls == 1


@pytest.mark.asyncio
async def test_cancel_prefetch_cancels_unselected_sibling_and_keeps_chosen_worker(tmp_path, monkeypatch):
    store = StoryRunStore(tmp_path / "cancel-orch.sqlite")
    agent = MainAgent(enable_prefetch=True, on_run_mutated=store.save_async)
    run = StoryRun(
        run_id="run-cancel-orch",
        status="running",
        intent=Intent(theme="预生成取消测试"),
    )
    root = StoryNode(
        node_id="root",
        run_id=run.run_id,
        depth=0,
        path_id="root",
        narrative="你在十字路口停下。",
        choices=[
            Choice(choice_id="c1", label="左转"),
            Choice(choice_id="c2", label="右转"),
        ],
    )
    run.tree = StoryTree(run_id=run.run_id, root_id="root", current_node_id="root")
    run.tree.add(root)

    started_c2 = asyncio.Event()
    built_choices: list[str] = []

    async def fast_gaps(**_kwargs):
        return {}

    async def fake_build_child(_run_arg, _parent, *, choice_id: str, **_kwargs):
        if choice_id == "c2":
            started_c2.set()
            await asyncio.sleep(10)
        built_choices.append(choice_id)
        return (
            StoryNode(
                node_id=f"child-{choice_id}",
                run_id=run.run_id,
                parent_id="root",
                depth=1,
                choice_id_from=choice_id,
                narrative="一段有效后续剧情正文。",
            ),
            None,
        )

    monkeypatch.setattr(agent.branch_gap_agent, "derive_for_choices", fast_gaps)
    monkeypatch.setattr(agent, "_build_child_node", fake_build_child)

    agent.schedule_lookahead(run, root)
    await started_c2.wait()
    assert agent.has_active_prefetch(run.run_id)

    # 选择 c1 时，c2 必须被取消；c1 应能顺利完成并不残留 c2 任务
    await agent.cancel_prefetch(run.run_id, parent_node_id="root", keep_choice_id="c1", await_cancelled=True)
    kept_task = agent._prefetch_tasks.get((run.run_id, "root", "c1"))
    if kept_task is not None:
        await kept_task
    assert (run.run_id, "root", "c2") not in agent._prefetch_tasks
    assert "c1" in built_choices
    assert "c2" not in built_choices


def test_five_new_minigame_adapters_contracts_and_forged_flag_guards():
    from app.modules.minigame.registry import (
        ClueLockGame,
        CrossroadRouteGame,
        DEFAULT_MINIGAME_REGISTRY,
        MinefieldScanGame,
        StroopCalmGame,
        TimingStrikeGame,
    )
    from app.modules.minigame.games import is_route_connected

    assert set(DEFAULT_MINIGAME_REGISTRY.list_types()) == {
        "evidence_desk",
        "dino_runner",
        "bullet_dodge",
        "gold_grapple",
        "stealth_slide",
        "rhythm_lanes",
        "memory_sequence",
        "timing_strike",
        "minefield_scan",
        "stroop_calm",
        "clue_lock",
        "crossroad_route",
    }

    # 1. TimingStrikeGame
    timing = TimingStrikeGame()
    tc = timing.create_challenge({})
    win_centers = [round((w[0] + w[1]) / 2, 4) for w in tc.expected_answer["windows"]]
    assert timing.validate_answer({"positions": win_centers}, tc.expected_answer) is True
    assert timing.validate_answer({"positions": [0.0, 0.0, 0.0]}, tc.expected_answer) is False
    assert timing.validate_answer({"positions": []}, tc.expected_answer) is False
    with pytest.raises(MiniGameValidationError, match="passed"):
        timing.validate_answer({"passed": True}, tc.expected_answer)

    # 2. MinefieldScanGame: 25 次唯一解压力测试 + 禁止泄露 clue
    mine = MinefieldScanGame()
    for _ in range(25):
        mc = mine.create_challenge({"rows": 4, "cols": 4, "mines": 3, "hidden_safe_count": 3})
        payload = mc.challenge_payload
        revealed_clues = {}
        unknown_cells = []
        for cell in payload["cells"]:
            coord = (cell["r"], cell["c"])
            if cell["revealed"]:
                assert isinstance(cell["clue"], int)
                revealed_clues[coord] = cell["clue"]
            else:
                assert cell["clue"] is None
                assert "is_mine" not in cell
                unknown_cells.append(coord)
        assert (
            MinefieldScanGame._count_unique_solutions(
                payload["rows"],
                payload["cols"],
                revealed_clues,
                sorted(unknown_cells),
                payload["mine_count"],
            )
            == 1
        )
        assert mine.validate_answer({"flagged": mc.expected_answer["mines"]}, mc.expected_answer) is True
        assert mine.validate_answer({"flagged": []}, mc.expected_answer) is False
        wrong_mines = [f"{r},{c}" for r, c in unknown_cells if f"{r},{c}" not in mc.expected_answer["mines"]]
        assert mine.validate_answer({"flagged": wrong_mines}, mc.expected_answer) is False
    with pytest.raises(MiniGameValidationError, match="passed"):
        mine.validate_answer({"passed": True}, mc.expected_answer)

    # 3. StroopCalmGame
    stroop = StroopCalmGame()
    sc = stroop.create_challenge({"rounds": 5, "required_correct": 4, "round_ms": 2000})
    assert "answers" not in sc.challenge_payload
    assert stroop.validate_answer({"answers": sc.expected_answer["answers"]}, sc.expected_answer) is True
    almost = list(sc.expected_answer["answers"])
    almost[0] = "wrong"
    assert stroop.validate_answer({"answers": almost}, sc.expected_answer) is True
    bad = ["wrong"] * len(almost)
    assert stroop.validate_answer({"answers": bad}, sc.expected_answer) is False
    assert stroop.validate_answer({"answers": []}, sc.expected_answer) is False
    with pytest.raises(MiniGameValidationError, match="passed"):
        stroop.validate_answer({"passed": True}, sc.expected_answer)

    # 4. ClueLockGame: 25 次唯一解压力测试
    lock = ClueLockGame()
    for _ in range(25):
        lc = lock.create_challenge({})
        clues_tuples = [(c["code"], c["exact"], c["misplaced"]) for c in lc.challenge_payload["clues"]]
        assert all(c["exact"] < 3 for c in lc.challenge_payload["clues"])
        assert ClueLockGame._matching_candidates(clues_tuples) == [lc.expected_answer["code"]]
        assert lock.validate_answer({"code": lc.expected_answer["code"]}, lc.expected_answer) is True
        assert lock.validate_answer({"code": ""}, lc.expected_answer) is False
        wrong_code = "999" if lc.expected_answer["code"] != "999" else "000"
        assert lock.validate_answer({"code": wrong_code}, lc.expected_answer) is False
    with pytest.raises(MiniGameValidationError, match="passed"):
        lock.validate_answer({"passed": True}, lc.expected_answer)

    # 5. CrossroadRouteGame: 20 次初始未通且任意可行通路都可过关
    route = CrossroadRouteGame()
    for _ in range(20):
        rc = route.create_challenge({"size": 3})
        init_rots = [tile["rotation"] for tile in rc.challenge_payload["tiles"]]
        kinds = rc.expected_answer["kinds"]
        assert is_route_connected(3, kinds, init_rots) is False
        assert route.validate_answer({"rotations": init_rots}, rc.expected_answer) is False
        assert route.validate_answer({"rotations": []}, rc.expected_answer) is False

    # 非唯一解兼容测试：两条不同路径都能通时也判过
    alt_expected = {
        "size": 3,
        "kinds": [
            "corner", "straight", "corner",
            "straight", "corner", "straight",
            "corner", "straight", "corner",
        ],
        "initial_rotations": [0] * 9,
    }
    # 上路通法：(0,0) W-E -> 用 tee/straight; 用上面预设替换顶部 2 格为直/弯可通，或用全 cross 测试多路径
    multi_expected = {"size": 3, "kinds": ["cross"] * 9, "initial_rotations": [0] * 9}
    assert route.validate_answer({"rotations": [0] * 9}, multi_expected) is True
    assert route.validate_answer({"rotations": [1, 2, 3, 0, 1, 2, 3, 0, 1]}, multi_expected) is True
    assert route.validate_answer({"rotations": []}, alt_expected) is False
    with pytest.raises(MiniGameValidationError, match="passed"):
        route.validate_answer({"passed": True}, multi_expected)


def test_minigame_catalog_preview_endpoints_and_gate_types(tmp_path):
    from fastapi.testclient import TestClient

    from app.modules.minigame.registry import MINIGAME_PRESETS
    from app.main import app

    client = TestClient(app)
    catalog_resp = client.get("/api/v2/minigames/catalog")
    assert catalog_resp.status_code == 200
    games = catalog_resp.json()["games"]
    assert len(games) == len(MINIGAME_PRESETS) == 8
    retired_types = {"memory_sequence", "timing_strike", "minefield_scan", "crossroad_route"}
    assert retired_types.isdisjoint({item["type"] for item in games})
    for retired in retired_types:
        retired_resp = client.post("/api/v2/minigames/preview/start", json={"game_type": retired})
        assert retired_resp.status_code == 404

    valid_answers = {
        "evidence_desk": {"decisions": []},
        "dino_runner": {"distance": 0, "survived_ms": 0, "hits": 0, "jumps": 0, "ducks": 0, "events": []},
        "bullet_dodge": {"survived_ms": 0, "hits": 0, "grazes": 0, "shards": 0, "trajectory": []},
        "gold_grapple": {"caught_ids": [], "elapsed_ms": 0},
        "stealth_slide": {"moves": []},
        "rhythm_lanes": {"hits": []},
        "memory_sequence": {"sequence": []},
        "timing_strike": {"positions": []},
        "minefield_scan": {"flagged": []},
        "stroop_calm": {"answers": []},
        "clue_lock": {"code": ""},
        "crossroad_route": {"rotations": []},
    }

    for item in games:
        gtype = item["type"]
        started = client.post("/api/v2/minigames/preview/start", json={"game_type": gtype})
        assert started.status_code == 200
        session = started.json()["session"]
        assert "expected_answer" not in session
        assert session["game_type"] == gtype
        assert session["status"] == "pending"

        submitted = client.post(
            f"/api/v2/minigames/preview/{session['session_id']}/submit",
            json={"answer": valid_answers[gtype]},
        )
        assert submitted.status_code == 200
        done = submitted.json()["session"]
        assert done["status"] == "committed"
        assert done["result"] == "failed"

        # 提交后应已清理一次性预览会话，不能重复提交
        replay = client.post(
            f"/api/v2/minigames/preview/{session['session_id']}/submit",
            json={"answer": valid_answers[gtype]},
        )
        assert replay.status_code == 404

        # MainAgent 支持按类型挂载全部 6 款小游戏
        node = StoryNode(
            node_id=f"n-{gtype}",
            run_id="run-gate",
            depth=1,
            choices=[
                Choice(choice_id="bold", label="迎难而上", tension="bold"),
                Choice(choice_id="safe", label="稳步推进", tension="steady"),
            ],
        )
        MainAgent._attach_demo_minigame_gate(node, game_type=gtype)
        assert node.choices[0].minigame is not None
        assert node.choices[0].minigame.type == gtype


def test_memory_sequence_reverse_mode_and_story_context_clues():
    from app.modules.minigame.context import (
        GENRE_CLUE_POOLS,
        build_memory_sequence_config,
        extract_story_clue_symbols,
    )
    from app.modules.story.models import ForeshadowRecord

    game = MemorySequenceGame()
    reverse_challenge = game.create_challenge(
        {
            "sequence_length": 4,
            "display_ms": 2400,
            "attempts": 1,
            "symbols": ["股权协议", "财务报表", "陈总监", "录音笔", "会议室", "公章"],
            "mode": "reverse",
            "prompt_hint": "围绕「当场核对股权协议」，记住以下线索，再倒序复现。",
        }
    )
    shown_seq = reverse_challenge.challenge_payload["sequence"]
    assert reverse_challenge.challenge_payload["mode"] == "reverse"
    assert reverse_challenge.expected_answer["sequence"] == list(reversed(shown_seq))
    assert game.validate_answer({"sequence": shown_seq}, reverse_challenge.expected_answer) is False
    assert game.validate_answer({"sequence": list(reversed(shown_seq))}, reverse_challenge.expected_answer) is True

    with pytest.raises(MiniGameValidationError, match="mode"):
        game.create_challenge({"sequence_length": 4, "mode": "invalid"})

    run = StoryRun(
        run_id="run-clue-ctx",
        intent=Intent(theme="创业股权纠纷", genre="realistic"),
        ledger=Ledger(
            persons=[
                PersonRecord(
                    person_id="p-chen",
                    name="陈总监",
                    role="supporting",
                    path_scope="shared",
                )
            ],
            foreshadows=[
                ForeshadowRecord(
                    foreshadow_id="fs-1",
                    hook="会议室桌面上的录音笔还没有关",
                    planted_at="root",
                    path_scope="shared",
                )
            ],
        ),
    )
    parent = StoryNode(
        node_id="root",
        run_id=run.run_id,
        depth=0,
        path_id="root",
        genre="realistic",
        narrative="昨晚的邮件里提到了那笔违约金，你把保险柜里的公章也检查了一遍。",
    )
    bold_choice = Choice(
        choice_id="c-bold",
        label="当场核对股权协议",
        hint="把桌上的财务报表和协议摊开对比",
        tension="bold",
        search_hint="股权协议 财务报表",
    )
    child = StoryNode(
        node_id="n1",
        run_id=run.run_id,
        parent_id="root",
        depth=1,
        path_id="root",
        genre="realistic",
        narrative="你在会议室摊开文件夹，里面的劳动合同和财务报表数字对不上。",
        choices=[bold_choice, Choice(choice_id="c-safe", label="先等等", tension="steady")],
    )
    run.tree.add(parent)
    run.tree.add(child)

    extracted = extract_story_clue_symbols(child, bold_choice, run, limit=6)
    assert len(extracted) == 6
    assert len(set(extracted)) == 6
    assert all(2 <= len(word) <= 6 for word in extracted)
    assert "股权协议" in extracted
    assert "财务报表" in extracted
    assert any(word in extracted for word in ("陈总监", "录音笔", "会议室", "违约金", "劳动合同"))

    title, cfg = build_memory_sequence_config(child, bold_choice, run, mode="reverse")
    assert "倒序" in title
    assert "当场核对股权协议" in cfg["prompt_hint"]
    created = game.create_challenge(cfg)
    assert created.challenge_payload["mode"] == "reverse"
    assert set(created.challenge_payload["options"]) == set(extracted)

    # 短文本下按 node.genre 题材词库补齐，而不是固定旧词表
    horror_choice = Choice(choice_id="hb", label="推门", tension="bold")
    horror_node = StoryNode(
        node_id="h1",
        run_id="run-h",
        depth=1,
        genre="horror",
        narrative="灯熄了。",
        choices=[horror_choice, Choice(choice_id="hs", label="先退后", tension="steady")],
    )
    horror_symbols = extract_story_clue_symbols(horror_node, horror_choice, limit=6)
    assert len(horror_symbols) == 6
    assert any(word in GENRE_CLUE_POOLS["horror"] for word in horror_symbols)

    MainAgent._attach_demo_minigame_gate(child, run=run, game_type="memory_sequence")
    assert child.choices[0].minigame is not None
    assert "股权协议" in child.choices[0].minigame.config["symbols"]


def test_minigame_scheduler_plans_half_evenly_and_hits_key_beats():
    from app.modules.minigame.service import plan_minigame_depths
    from app.modules.story.models import BudgetPlan, _split_stage_quota

    assert plan_minigame_depths(BudgetPlan(target_nodes=0)) == ()
    assert plan_minigame_depths(BudgetPlan(target_nodes=1)) == ()

    for rounds in range(3, 13):
        budget = BudgetPlan(target_nodes=rounds, stage_quota=_split_stage_quota(rounds))
        depths = plan_minigame_depths(budget)
        assert len(depths) == max(1, rounds // 2)
        assert list(depths) == sorted(depths)
        assert all(1 <= d < rounds for d in depths)
        assert all(depths[idx + 1] - depths[idx] >= 2 for idx in range(len(depths) - 1))
        if rounds >= 6:
            assert depths[0] <= 2
        assert any(
            budget.stage_for_depth(d) in {"turn", "climax"}
            or budget.structure_role_for_depth(d) == "twist"
            for d in depths
        )


def test_minigame_scheduler_path_pacing_catchup_and_no_repeat_types():
    from app.modules.minigame.registry import MINIGAME_PRESETS, get_minigame_preset
    from app.modules.minigame.service import plan_minigame_depths, should_attach_minigame
    from app.modules.story.models import BudgetPlan, _split_stage_quota

    all_types = [preset["type"] for preset in MINIGAME_PRESETS]
    remaining_only = get_minigame_preset(exclude_types=all_types[:-1])
    assert remaining_only["type"] == all_types[-1]
    fallback_when_exhausted = get_minigame_preset(exclude_types=all_types)
    assert fallback_when_exhausted["type"] in all_types

    budget = BudgetPlan(target_nodes=10, stage_quota=_split_stage_quota(10))
    planned = plan_minigame_depths(budget)
    assert planned == (1, 3, 5, 7, 9)

    def _simulate(
        *,
        enable_minigames: bool,
        missing_bold_depths: set[int] = (),
    ) -> tuple[StoryRun, list[tuple[int, str]]]:
        run = StoryRun(
            run_id=f"run-sched-{int(enable_minigames)}-{len(missing_bold_depths)}",
            intent=Intent(theme="创业抉择"),
            budget=budget,
            enable_minigames=enable_minigames,
        )
        root = StoryNode(
            node_id="n0",
            run_id=run.run_id,
            depth=0,
            path_id="root",
            choices=[
                Choice(choice_id="b-0", label="正面应对", tension="bold"),
                Choice(choice_id="s-0", label="先观察", tension="steady"),
            ],
        )
        run.tree.add(root)
        run.tree.root_id = root.node_id

        attached: list[tuple[int, str]] = []
        for depth in range(1, 11):
            is_ending = depth == 10
            choices = []
            if not is_ending:
                first_tension = "twist" if depth in missing_bold_depths else "bold"
                choices = [
                    Choice(choice_id=f"c1-{depth}", label="果断行动", tension=first_tension),
                    Choice(choice_id=f"c2-{depth}", label="稳妥推进", tension="steady"),
                ]
            child = StoryNode(
                node_id=f"n{depth}",
                run_id=run.run_id,
                parent_id=f"n{depth - 1}",
                depth=depth,
                path_id="root",
                is_ending=is_ending,
                choices=choices,
            )
            should_attach, used_types = should_attach_minigame(run, f"n{depth - 1}", depth)
            if should_attach:
                MainAgent._attach_demo_minigame_gate(child, run=run, exclude_types=used_types)
            run.tree.add(child)
            for c in child.choices:
                if c.minigame is not None:
                    attached.append((depth, c.minigame.type))
        return run, attached

    _, disabled_hits = _simulate(enable_minigames=False)
    assert disabled_hits == []

    normal_run, normal_hits = _simulate(enable_minigames=True)
    assert [depth for depth, _ in normal_hits] == [1, 3, 5, 7, 9]
    assert len({gtype for _, gtype in normal_hits}) == 5
    # 紧邻已触发节点后的回合处于冷却期，绝不连续插入小游戏
    for cooled_parent, cooled_next in (("n1", 2), ("n3", 4)):
        cooldown_flag, _ = should_attach_minigame(normal_run, cooled_parent, cooled_next)
        assert cooldown_flag is False

    # 计划节点(3)缺少 bold 选项时，下一符合条件的节点(4)自动补位，且仍保持 >=2 间距与同局不重样
    _, catchup_hits = _simulate(enable_minigames=True, missing_bold_depths={3})
    catchup_depths = [depth for depth, _ in catchup_hits]
    assert catchup_depths == [1, 4, 6, 8]
    assert all(catchup_depths[i + 1] - catchup_depths[i] >= 2 for i in range(len(catchup_depths) - 1))
    assert len({gtype for _, gtype in catchup_hits}) == len(catchup_hits)

    # 在前序已积压未触发额度时，仍遵守 >=2 冷却间距
    _, deferred_hits = _simulate(enable_minigames=True, missing_bold_depths={5})
    assert [depth for depth, _ in deferred_hits] == [1, 3, 6, 8]
