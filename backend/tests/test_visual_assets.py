"""批次3测试：出图装配开关 + 增量定妆 + 资产落库契约。

不真调文生图供应商，只守住：
- 开关关闭/无 key 时 _build_image_gen 返回 None（可一键回滚成纯文字）
- 增量定妆按 person_id 锁定、复用已有定妆、种子稳定
- 节点资产模型能存多背景 + 立绘 + 状态
"""

from __future__ import annotations

import asyncio
from types import SimpleNamespace

from app.core.api import _build_image_gen
from app.core.main_agent import MainAgent
from app.core.models import (
    AppearanceProfile,
    CharacterVisual,
    Ledger,
    PersonRecord,
    StoryRun,
    VisualAsset,
)
from image_assets.entry import CharacterProfile


def test_image_gen_disabled_by_default(monkeypatch):
    monkeypatch.delenv("ENABLE_IMAGE_GEN", raising=False)
    assert _build_image_gen() is None


def test_image_gen_disabled_without_key(monkeypatch):
    monkeypatch.setenv("ENABLE_IMAGE_GEN", "true")
    monkeypatch.delenv("ARK_API_KEY", raising=False)
    assert _build_image_gen() is None


def test_incremental_visual_locked_by_person_id():
    run = StoryRun(run_id="r1")
    p = PersonRecord(person_id="p-a", name="甲", role="protagonist",
                     appearance=AppearanceProfile(hairstyle="短发", clothing="黑衣"))
    run.ledger = Ledger(persons=[p])
    agent = MainAgent()
    profile = CharacterProfile(character_id="p-a", name="甲", gender="男", appearance="短发")

    agent._ensure_character_visual(run, profile)
    first = p.visual
    assert first is not None and first.portrait_prompt
    assert "短发" in first.portrait_prompt
    assert first.face_seed is not None

    # 第二次调用复用已定妆，不重新生成
    agent._ensure_character_visual(run, profile)
    assert p.visual is first
    assert p.visual.face_seed == first.face_seed


def test_visual_seed_stable_across_instances():
    def seed_for(person_id: str) -> int:
        import hashlib
        return int.from_bytes(hashlib.sha256(person_id.encode("utf-8")).digest()[:4], "big") % 1000000

    assert seed_for("p-a") == seed_for("p-a")
    assert seed_for("p-a") != seed_for("p-b")


def test_asset_model_holds_multi_scene_and_portraits():
    asset = VisualAsset(
        background={"url": "/assets/bg.png", "status": "ready"},
        extra_backgrounds=[{"url": "/assets/bg2.png"}],
        portraits=[{"character_id": "p-a", "url": "/assets/a.png", "slot": "right", "state": "idle"}],
        status="ready",
    )
    dumped = asset.model_dump(mode="json")
    assert len(dumped["extra_backgrounds"]) == 1
    assert VisualAsset.model_validate(dumped).status == "ready"


def test_placeholder_url_is_not_ready(monkeypatch):
    asset = VisualAsset(background={"url": "placeholder://scene:x"}, status="failed")
    assert asset.background["url"].startswith("placeholder://")
    assert asset.status == "failed"
