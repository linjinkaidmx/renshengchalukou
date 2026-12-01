# -*- coding: utf-8 -*-
"""BGM 曲库单测：档案卡存储 / 选曲打分与三级兜底 / 候选池审核流转 / 管理接口。"""

from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.modules.media.music import (
    MusicCurator,
    MusicLibraryStore,
    MusicService,
    TrackCard,
    derive_need,
)


def make_card(track_id: str = "m001", mood: str = "温情治愈", timing: str = "剧情推进",
              rhythm: str = "慢", source_site: str = "Pixabay",
              source_url: str = "https://pixabay.com/music/test",
              status: str = "approved", **kw) -> TrackCard:
    return TrackCard(
        track_id=track_id,
        title=f"曲目-{track_id}",
        artist="测试作者",
        mood=mood,
        timing=timing,
        rhythm=rhythm,
        source_site=source_site,
        source_url=source_url,
        license="Pixabay License",
        filename=f"{track_id}.mp3",
        status=status,
        **kw,
    )


@pytest.fixture()
def store(tmp_path: Path) -> MusicLibraryStore:
    # approved_dir="" 跳过文件存在性检查，聚焦选曲打分逻辑；
    # 文件检查单独在 test_missing_file_treated_as_absent 用真实目录验证。
    return MusicLibraryStore(
        manifest_path=str(tmp_path / "tracks.json"),
        approved_dir="",
    )


@pytest.fixture()
def client() -> TestClient:
    from app.modules import api_v2_router as router
    from fastapi import FastAPI

    app = FastAPI()
    app.include_router(router)
    return TestClient(app)


# ---------------------------------------------------------------------------
# 档案卡存储
# ---------------------------------------------------------------------------


class TestStorage:
    def test_add_and_reload_roundtrip(self, store: MusicLibraryStore, tmp_path: Path):
        store.add(make_card())
        store.save()
        store2 = MusicLibraryStore(
            manifest_path=str(tmp_path / "tracks.json"),
            approved_dir=str(tmp_path / "approved"),
        )
        assert len(store2.list()) == 1
        card = store2.get("m001")
        assert card is not None
        assert card.title == "曲目-m001"
        assert card.rhythm == "慢"

    def test_validate_rejects_missing_source_url(self):
        card = make_card(source_url="")
        errors = card.validate()
        assert any("source_url" in e for e in errors)

    def test_add_rejects_bad_rhythm(self, store: MusicLibraryStore):
        with pytest.raises(ValueError, match="节奏"):
            store.add(make_card(rhythm="超快"))

    def test_add_rejects_nonfree_source_site(self, store: MusicLibraryStore):
        with pytest.raises(ValueError, match="source_site"):
            store.add(make_card(source_site="网易云"))

    def test_next_track_id_increments(self, store: MusicLibraryStore):
        assert store.next_track_id() == "m001"
        store.add(make_card())
        assert store.next_track_id() == "m002"


# ---------------------------------------------------------------------------
# 需求推导
# ---------------------------------------------------------------------------


class TestDeriveNeed:
    def test_intro(self):
        need = derive_need(stage_kind="intro")
        assert need.mood == "平凡日常" and need.timing == "开场铺垫" and need.rhythm == "慢"

    def test_climax_bold_is_tense_fast(self):
        need = derive_need(stage_kind="climax", tension="bold")
        assert need.mood == "紧张追逐" and need.rhythm == "快"

    def test_climax_steady_is_glory(self):
        need = derive_need(stage_kind="climax", tension="steady")
        assert need.mood == "高光成就" and need.timing == "高潮时刻"

    def test_turn(self):
        need = derive_need(stage_kind="turn", tension="twist")
        assert need.mood == "转折悬念" and need.timing == "冲突紧张段"

    def test_ending(self):
        need = derive_need(is_ending=True)
        assert need.mood == "结局余韵" and need.timing == "收尾余韵" and need.rhythm == "慢"

    def test_development_keyword_sad(self):
        need = derive_need(stage_kind="development", narrative_excerpt="她终于没能告别，泪水落了下来")
        assert need.mood == "失落低谷" and need.rhythm == "慢"

    def test_development_keyword_warm(self):
        need = derive_need(stage_kind="development", narrative_excerpt="母亲张开手臂拥抱了你")
        assert need.mood == "温情治愈"

    def test_development_default_is_striving(self):
        need = derive_need(stage_kind="development", tension="steady")
        assert need.mood == "奋斗拼搏" and need.timing == "剧情推进"


# ---------------------------------------------------------------------------
# 选曲打分 + 三级兜底
# ---------------------------------------------------------------------------


class TestSelect:
    def test_empty_library_returns_none(self, store: MusicLibraryStore):
        service = MusicService(store)
        assert service.select(derive_need("intro")) is None

    def test_exact_mood_beats_other_mood(self, store: MusicLibraryStore):
        store.add(make_card("m001", mood="平凡日常", timing="开场铺垫", rhythm="慢"))
        store.add(make_card("m002", mood="温情治愈", timing="剧情推进", rhythm="慢"))
        sel = service_or_none(store, derive_need("intro"))
        assert sel is not None and sel.track_id == "m001"
        assert sel.is_default is False

    def test_rhythm_closeness_tiebreak(self, store: MusicLibraryStore):
        # 基调都命中，节奏更近的赢
        store.add(make_card("m001", mood="平凡日常", timing="开场铺垫", rhythm="快"))
        store.add(make_card("m002", mood="平凡日常", timing="开场铺垫", rhythm="中"))
        sel = service_or_none(store, derive_need("intro"))  # intro 需要 慢
        # 慢→快 距离2 = 0分；慢→中 距离1 = 1分 → m002 胜
        assert sel is not None and sel.track_id == "m002"

    def test_fallback_to_mood_default(self, store: MusicLibraryStore):
        # 开局需要"平凡日常"，库里只有温情治愈默认曲 → 兜底① 默认曲
        store.add(make_card("m001", mood="温情治愈", timing="剧情推进", rhythm="慢", is_default=True))
        sel = service_or_none(store, derive_need("intro"))
        assert sel is not None and sel.track_id == "m001" and sel.is_default is True

    def test_no_mood_default_returns_none(self, store: MusicLibraryStore):
        # 兜底②：该基调没有默认曲 → 不放
        store.add(make_card("m001", mood="温情治愈", timing="剧情推进", rhythm="慢"))
        sel = service_or_none(store, derive_need("intro"))
        assert sel is None

    def test_missing_file_treated_as_absent(self, store: MusicLibraryStore, tmp_path: Path):
        store.approved_dir = str(tmp_path / "approved")  # 目录里没有 m001.mp3
        store.add(make_card("m001", mood="平凡日常", timing="开场铺垫", rhythm="慢"))
        assert service_or_none(store, derive_need("intro")) is None

    def test_select_for_node_never_raises(self, store: MusicLibraryStore):
        service = MusicService(store)
        store.add(make_card())  # 已有卡但 approved_dir 文件缺失也不该炸
        sel = service.select_for_node("intro", "steady", False, "随便正文")
        # approved 空目录 → 文件不存在 → 兜底② None
        assert sel is None

    def test_rotates_same_slot_across_runs(self, store: MusicLibraryStore):
        # 同一槽位多首同分曲目，按局依次轮换，不连续放同一首
        for tid in ("m001", "m008", "m101"):
            store.add(make_card(tid, mood="平凡日常", timing="开场铺垫", rhythm="慢"))
        service = MusicService(store)
        need = derive_need("intro")
        picks = [service.select(need, run_id=f"run-{i}").track_id for i in range(1, 4)]
        assert set(picks) == {"m001", "m008", "m101"}
        assert len(set(picks)) == 3

    def test_avoids_repeats_within_run_and_wraps_to_oldest(self, store: MusicLibraryStore):
        # 同局跨幕连续命中同一个 3 曲槽位：前 3 幕不重样，第 4 幕回绕到最久未播且不连播
        for tid in ("m005", "m017", "m018"):
            store.add(make_card(tid, mood="温情治愈", timing="剧情推进", rhythm="慢"))
        service = MusicService(store)
        need = derive_need("development", narrative_excerpt="母亲温暖拥抱了你")
        history: list[str] = []
        for _ in range(5):
            sel = service.select(need, run_id="run-same", recent_track_ids=history)
            assert sel is not None
            if history:
                assert sel.track_id != history[-1]
            history.append(sel.track_id)
        assert len(set(history[:3])) == 3
        assert history[3] == history[0]

    def test_cross_act_expands_to_adjacent_rhythm_in_same_timing(self, store: MusicLibraryStore):
        # 主节奏只有 1 首、同主槽相邻节奏有 2 首时：首幕优先最佳匹配，后续幕平滑轮换到相邻节奏
        store.add(make_card("m007", mood="温情治愈", timing="剧情推进", rhythm="中"))
        store.add(make_card("m005", mood="温情治愈", timing="剧情推进", rhythm="慢"))
        store.add(make_card("m017", mood="温情治愈", timing="剧情推进", rhythm="慢"))
        service = MusicService(store)
        need = derive_need("development", narrative_excerpt="母亲温暖拥抱了你")  # 需要 (温情治愈, 剧情推进, 中)

        first = service.select(need, run_id="run-ext", recent_track_ids=[])
        assert first is not None and first.track_id == "m007"

        second = service.select(need, run_id="run-ext", recent_track_ids=["m007"])
        assert second is not None and second.track_id in {"m005", "m017"}

        third = service.select(need, run_id="run-ext", recent_track_ids=["m007", second.track_id])
        assert third is not None and third.track_id in {"m005", "m017"}
        assert third.track_id != second.track_id

    def test_main_agent_apply_bgm_uses_path_history_and_is_idempotent(self, store: MusicLibraryStore):
        from app.modules.story.service import MainAgent
        from app.modules.story.models import StoryNode, StoryRun, StoryTree

        for tid in ("m005", "m017", "m018"):
            store.add(make_card(tid, mood="温情治愈", timing="剧情推进", rhythm="慢"))
        service = MusicService(store)
        agent = MainAgent(music_service=service)

        run = StoryRun(run_id="run-chain", tree=StoryTree(run_id="run-chain"))
        n1 = StoryNode(node_id="n1", run_id="run-chain", depth=0, stage_kind="development", narrative="温暖的回忆。")
        n2 = StoryNode(node_id="n2", run_id="run-chain", parent_id="n1", depth=1, stage_kind="development", narrative="母亲的拥抱。")
        n3 = StoryNode(node_id="n3", run_id="run-chain", parent_id="n2", depth=2, stage_kind="development", narrative="温暖的陪伴。")
        for node in (n1, n2, n3):
            run.tree.add(node)

        agent._apply_bgm(run, n1)
        agent._apply_bgm(run, n2)
        agent._apply_bgm(run, n3)
        picked = [n1.bgm.track_id, n2.bgm.track_id, n3.bgm.track_id]
        assert set(picked) == {"m005", "m017", "m018"}

        # 已选好 BGM 的节点幂等保持不变
        agent._apply_bgm(run, n1)
        assert n1.bgm.track_id == picked[0]


def service_or_none(store: MusicLibraryStore, need):
    return MusicService(store).select(need)


# ---------------------------------------------------------------------------
# 候选池审核流转
# ---------------------------------------------------------------------------


class TestCurator:
    def test_register_and_approve_moves_file(self, tmp_path: Path):
        candidates = tmp_path / "candidates"
        approved = tmp_path / "approved"
        candidates.mkdir()
        (candidates / "温情治愈-剧情推进-snowy.mp3").write_bytes(b"fake")
        store = MusicLibraryStore(str(tmp_path / "tracks.json"), str(approved))
        curator = MusicCurator(store, str(candidates), str(approved))

        assert "温情治愈-剧情推进-snowy.mp3" in curator.list_candidate_files()
        card = curator.register(
            filename="温情治愈-剧情推进-snowy.mp3",
            title="Snowy Home",
            artist="KM",
            mood="温情治愈",
            timing="剧情推进",
            rhythm="慢",
            source_site="Pixabay",
            source_url="https://pixabay.com/music/snowy",
        )
        assert card.status == "candidate"
        assert card.filename not in curator.list_candidate_files()

        approved_card = curator.approve(card.track_id, is_default=True)
        assert approved_card.status == "approved"
        assert (approved / "温情治愈-剧情推进-snowy.mp3").is_file()
        assert not (candidates / "温情治愈-剧情推进-snowy.mp3").exists()
        assert store.default_for_mood("温情治愈") is not None

    def test_default_flag_exclusive_within_mood(self, tmp_path: Path):
        candidates = tmp_path / "candidates"
        approved = tmp_path / "approved"
        candidates.mkdir()
        approved.mkdir()
        for name in ("a.mp3", "b.mp3"):
            (candidates / name).write_bytes(b"x")
        store = MusicLibraryStore(str(tmp_path / "tracks.json"), str(approved))
        curator = MusicCurator(store, str(candidates), str(approved))
        c1 = curator.register("a.mp3", "A", mood="温情治愈", timing="剧情推进",
                              source_site="Pixabay", source_url="https://x.y/a")
        c2 = curator.register("b.mp3", "B", mood="温情治愈", timing="剧情推进",
                              source_site="Pixabay", source_url="https://x.y/b")
        curator.approve(c1.track_id, is_default=True)
        curator.approve(c2.track_id, is_default=True)
        # 后设的成为默认曲，前一首被自动摘掉
        assert store.get(c1.track_id).is_default is False
        assert store.get(c2.track_id).is_default is True

    def test_register_requires_complete_card(self, tmp_path: Path):
        candidates = tmp_path / "candidates"
        candidates.mkdir()
        (candidates / "x.mp3").write_bytes(b"x")
        store = MusicLibraryStore(str(tmp_path / "tracks.json"), str(tmp_path / "approved"))
        curator = MusicCurator(store, str(candidates), str(tmp_path / "approved"))
        # 缺基调/时机 → 登记时就拦下，不给进候选池
        with pytest.raises(ValueError):
            curator.register("x.mp3", "X", mood="", timing="",
                             source_site="Pixabay", source_url="https://x.y")


# ---------------------------------------------------------------------------
# 管理接口（挂在 /api/v2 下）
# ---------------------------------------------------------------------------


class TestMusicAPI:
    def test_music_service_loads_when_backend_not_on_sys_path(self):
        """线上 uvicorn 控制台脚本启动时 sys.path[0]=.venv/bin，裸 import 会挂。

        这里把 backend/ 从 sys.path 与 sys.modules 里摘掉后重新装配，
        验证 _ensure_backend_on_path() 兜底能让曲库在真实部署形态下加载。
        """
        import importlib
        import sys

        backend_dir = str(Path(__file__).resolve().parents[1])
        saved_path = list(sys.path)
        saved_modules = {
            k: v for k, v in sys.modules.items()
            if k == "app.modules.media.music" or k.startswith("app.modules.media.music.")
        }
        try:
            for k in list(saved_modules):
                del sys.modules[k]
            sys.path[:] = [p for p in sys.path if Path(p).resolve() != Path(backend_dir).resolve()]
            import app.common.deps as api
            importlib.reload(api)
            assert api._MUSIC is not None
            assert len(api._MUSIC.store.approved_tracks()) >= 8
        finally:
            sys.path[:] = saved_path
            for k in list(sys.modules):
                if k == "app.modules.media.music" or k.startswith("app.modules.media.music."):
                    del sys.modules[k]
            sys.modules.update(saved_modules)
            importlib.reload(sys.modules["app.common.deps"])

    def test_list_tracks_returns_list(self, client: TestClient):
        # 曲库进 git：首批人工审核曲目 + 仓库原创合成曲目都在，只校验返回结构稳定。
        resp = client.get("/api/v2/music/tracks")
        assert resp.status_code == 200
        tracks = resp.json()["tracks"]
        assert isinstance(tracks, list)
        assert len(tracks) >= 8
        assert any(t["source_site"] == "原创合成" for t in tracks)

    def test_register_rejects_missing_file(self, client: TestClient):
        resp = client.post("/api/v2/music/tracks", json={
            "filename": "ghost.mp3", "title": "T", "mood": "平凡日常",
            "timing": "剧情推进", "source_site": "Pixabay", "source_url": "https://x.y",
        })
        assert resp.status_code == 404

    def test_invalid_status_filter(self, client: TestClient):
        resp = client.get("/api/v2/music/tracks", params={"status": "bogus"})
        assert resp.status_code == 400
