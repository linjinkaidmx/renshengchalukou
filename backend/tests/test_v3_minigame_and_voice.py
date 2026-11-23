from __future__ import annotations

import asyncio
import hashlib
from contextlib import asynccontextmanager
from datetime import timedelta

import pytest

from app.core.main_agent import MainAgent
from app.core.minigame_registry import MemorySequenceGame, MiniGameValidationError
from app.core.minigame_service import MiniGameError, MiniGameService
from app.core.models import (
    CharacterCard,
    Choice,
    Intent,
    Ledger,
    MiniGameConfig,
    PersonRecord,
    StoryNode,
    StoryRun,
    StoryTree,
    utc_now,
)
from app.core.run_store import StoryRunStore
from app.core.speech_segments import build_speech_segments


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
        pages=["小林轻声说：“我会留下。”你听完后点了点头。"],
        narrative="",
        ledger=ledger,
        path_id="root",
    )
    character = next(segment for segment in segments if segment.speaker_type == "character")
    narrator = next(segment for segment in segments if segment.speaker_type == "narrator")
    assert character.character_id == "character-xiaolin"
    assert character.text == "我会留下。"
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

    from app.core import api as api_module
    from app.main import app
    from app.core.models import StoryTree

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
                    role="supporting",
                    path_scope="shared",
                )
            ]
        ),
    )
    root = StoryNode(node_id="voice-root", run_id=run.run_id, path_id="root")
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


def test_minigame_http_start_resume_complete_and_choose_bypass_protection(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient

    from app.core import api as api_module
    from app.main import app
    from app.core.models import StoryTree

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
        (0, "p-protagonist", "我也这么想。"),
        (0, "character-xiaolin", "今天别加班了。"),
        (1, "character-xiaolin", "其实是我。"),
        (1, "character-xiaolin", "先等等，"),
        (1, "character-xiaolin", "别急。"),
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
        ("character-xiaolin", "不是这样的。"),
        ("character-xiaolin", "到了。"),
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
