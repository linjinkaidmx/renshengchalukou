from __future__ import annotations

import pytest

from app.modules.minigame.context import (
    build_dino_runner_config,
    build_evidence_desk_config,
    build_preview_evidence_desk_config,
)
from app.modules.minigame.flagship import (
    BulletDodgeGame,
    DinoRunnerGame,
    EvidenceDeskGame,
    GoldGrappleGame,
    RhythmLanesGame,
    StealthSlideGame,
    _step_slide,
)
from app.modules.minigame.games import MiniGameValidationError
from app.modules.minigame.registry import DEFAULT_MINIGAME_REGISTRY, MINIGAME_PRESETS, get_minigame_preset
from app.modules.story.models import Choice, Intent, Ledger, PersonRecord, StoryNode, StoryRun


def test_evidence_desk_adapter_contract_and_context_injection() -> None:
    game = EvidenceDeskGame()
    node = StoryNode(
        node_id="n1",
        run_id="r1",
        depth=1,
        path_id="root",
        narrative="温知许把旧保密协议和档案室调阅单拍在桌上。",
        choices=[Choice(choice_id="c1", label="逐项核查桌面案卷", tension="bold")],
    )
    run = StoryRun(
        run_id="r1",
        intent=Intent(theme="悬疑职场"),
        ledger=Ledger(
            persons=[
                PersonRecord(person_id="p_pro", name="沈知", role="protagonist", locked=True),
                PersonRecord(person_id="p_npc", name="温知许", role="supporting", locked=True),
            ]
        ),
    )
    title, cfg = build_evidence_desk_config(node, node.choices[0], run)
    assert title == "文件核对"
    assert cfg["actor_name"] == "温知许"

    chal = game.create_challenge(cfg)
    docs = chal.challenge_payload["docs"]
    assert len(docs) == 3
    assert chal.challenge_payload["time_limit_ms"] == 50000
    assert all(doc.get("reference") for doc in docs)
    # 不再出现一眼穿帮的（未备案）（空白）明示字样
    serialized = str(docs)
    assert "未备案" not in serialized and "空白" not in serialized and "涂抹" not in serialized
    assert "verdicts" not in chal.challenge_payload

    expected_decisions = [
        {"verdict": v["verdict"], "flaw_key": v["flaw_key"]}
        for v in chal.expected_answer["verdicts"]
    ]
    assert sum(1 for v in expected_decisions if v["verdict"] == "reject") == 2
    assert sum(1 for v in expected_decisions if v["verdict"] == "approve") == 1

    assert game.validate_answer({"decisions": expected_decisions}, chal.expected_answer) is True
    assert game.validate_answer({"decisions": []}, chal.expected_answer) is False

    # 仅驳回但未圈中正确破绽字段时应判负
    wrong_flaw = [
        {
            "verdict": v["verdict"],
            "flaw_key": ("wrong_key" if v["verdict"] == "reject" else None),
        }
        for v in chal.expected_answer["verdicts"]
    ]
    assert game.validate_answer({"decisions": wrong_flaw}, chal.expected_answer) is False

    with pytest.raises(MiniGameValidationError, match="passed"):
        game.validate_answer({"passed": True}, chal.expected_answer)


def test_waiting_evidence_desk_preview_has_neutral_independent_context() -> None:
    title, cfg = build_preview_evidence_desk_config()
    assert title == "文件核对"
    assert cfg["context_note"] == "限时 50 秒核对 3 份文件。发现错误，先点选错误项再驳回；全部一致，就选择通过。"
    assert cfg["actor_name"] and cfg["other_name"] and cfg["place_name"]
    assert "story" not in str(cfg).lower()



def test_dino_runner_adapter_and_story_context_binding() -> None:
    game = DinoRunnerGame()
    node = StoryNode(
        node_id="n2",
        run_id="r2",
        depth=2,
        path_id="root",
        narrative="你必须趁保安锁门前冲进三层档案室。",
        choices=[Choice(choice_id="c1", label="全速冲向档案室", tension="bold")],
    )
    run = StoryRun(run_id="r2", intent=Intent(theme="都市追逐"))
    title, cfg = build_dino_runner_config(node, node.choices[0], run)
    assert "小恐龙" in title
    assert "全速冲向档案室" in cfg["theme_label"]

    chal = game.create_challenge(cfg)
    payload = chal.challenge_payload
    assert payload["target_distance"] == 420
    assert payload["shield_total"] == 2

    valid_events = [[0, "start"], [2200, "jump"], [5400, "jump"], [9800, "duck"], [14500, "jump"], [17200, "finish"]]
    assert (
        game.validate_answer(
            {"distance": 430, "survived_ms": 17200, "hits": 1, "jumps": 3, "ducks": 1, "events": valid_events},
            chal.expected_answer,
        )
        is True
    )
    # 撞障碍超出护盾上限判负
    assert (
        game.validate_answer(
            {"distance": 430, "survived_ms": 17200, "hits": 2, "jumps": 3, "ducks": 0, "events": valid_events},
            chal.expected_answer,
        )
        is False
    )
    # 跳过挑战判负
    assert (
        game.validate_answer(
            {"distance": 0, "survived_ms": 0, "hits": 0, "jumps": 0, "ducks": 0, "events": []},
            chal.expected_answer,
        )
        is False
    )
    with pytest.raises(MiniGameValidationError, match="passed"):
        game.validate_answer({"passed": True}, chal.expected_answer)


def test_bullet_dodge_grapple_rhythm_and_stealth_solvability() -> None:
    # 1. BulletDodgeGame
    dodge = BulletDodgeGame()
    dc = dodge.create_challenge({"duration_ms": 10000, "max_hits": 2})
    samples = [[i * 500, 0.5, 0.5] for i in range(21)]
    assert dodge.validate_answer(
        {"survived_ms": 10000, "hits": 1, "grazes": 4, "shards": 2, "trajectory": samples},
        dc.expected_answer,
    ) is True
    assert dodge.validate_answer(
        {"survived_ms": 10000, "hits": 3, "grazes": 0, "shards": 0, "trajectory": samples},
        dc.expected_answer,
    ) is False
    assert dodge.validate_answer(
        {"survived_ms": 0, "hits": 0, "grazes": 0, "shards": 0, "trajectory": []},
        dc.expected_answer,
    ) is False

    # 2. GoldGrappleGame
    grapple = GoldGrappleGame()
    gc = grapple.create_challenge({"duration_ms": 28000, "target_score": 720})
    all_ids = [it["id"] for it in gc.challenge_payload["items"]]
    assert grapple.validate_answer({"caught_ids": all_ids, "elapsed_ms": 18000}, gc.expected_answer) is True
    assert grapple.validate_answer({"caught_ids": [], "elapsed_ms": 0}, gc.expected_answer) is False
    with pytest.raises(MiniGameValidationError):
        grapple.validate_answer({"caught_ids": ["fake-id"], "elapsed_ms": 5000}, gc.expected_answer)

    # 3. RhythmLanesGame
    rhythm = RhythmLanesGame()
    rc = rhythm.create_challenge({"bpm": 120})
    perfect_hits = [
        {"note_id": n["id"], "lane": n["lane"], "hit_ms": n["time_ms"]}
        for n in rc.challenge_payload["notes"]
    ]
    assert rhythm.validate_answer({"hits": perfect_hits}, rc.expected_answer) is True
    assert rhythm.validate_answer({"hits": []}, rc.expected_answer) is False

    # 4. StealthSlideGame: 20 次压力测试必有解（BFS 最短路可复现验证）
    from collections import deque

    stealth = StealthSlideGame()
    for _ in range(20):
        sc = stealth.create_challenge({"size": 7})
        exp = sc.expected_answer
        size = exp["size"]
        walls = {(w[0], w[1]) for w in exp["walls"]}
        start = (exp["start"][0], exp["start"][1])
        key_pos = (exp["key_pos"][0], exp["key_pos"][1])
        exit_pos = (exp["exit_pos"][0], exp["exit_pos"][1])

        q = deque([(start, start == key_pos, [])])
        visited = {(start, start == key_pos)}
        solution = None
        while q:
            pos, has_key, path = q.popleft()
            for direction in ("U", "D", "L", "R"):
                nxt_pos, nxt_key, reached = _step_slide(
                    size, walls, pos, direction, key_pos, exit_pos, has_key
                )
                nxt_path = [*path, direction]
                if reached:
                    solution = nxt_path
                    break
                if (nxt_pos, nxt_key) not in visited:
                    visited.add((nxt_pos, nxt_key))
                    q.append((nxt_pos, nxt_key, nxt_path))
            if solution is not None:
                break
        assert solution is not None
        assert len(solution) <= exp["max_steps"]
        assert stealth.validate_answer({"moves": solution}, exp) is True
        assert stealth.validate_answer({"moves": []}, exp) is False


def test_featured_six_games_prioritized_in_registry_and_rotation() -> None:
    featured = {p["type"] for p in MINIGAME_PRESETS if p.get("featured")}
    classic = {p["type"] for p in MINIGAME_PRESETS if not p.get("featured")}
    assert featured == {
        "evidence_desk",
        "dino_runner",
        "bullet_dodge",
        "gold_grapple",
        "stealth_slide",
        "rhythm_lanes",
    }
    assert classic == {"stroop_calm", "clue_lock"}
    for retired in ("memory_sequence", "timing_strike", "minefield_scan", "crossroad_route"):
        assert retired not in {p["type"] for p in MINIGAME_PRESETS}
    assert {p["type"] for p in MINIGAME_PRESETS} <= set(DEFAULT_MINIGAME_REGISTRY.list_types())
    for _ in range(12):
        picked = get_minigame_preset()
        assert picked["type"] in featured
    # 排除全部 6 款旗舰后，只会在 stroop_calm 与 clue_lock 之间轮换
    for _ in range(10):
        fallback_picked = get_minigame_preset(exclude_types=featured)
        assert fallback_picked["type"] in classic
