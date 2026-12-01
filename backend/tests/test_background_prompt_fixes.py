"""2026-11-29 背景图"画成一张巨大人脸"线上实锤的四处修复回归测试。

- 分镜 prompt 不再拼 composition（排版指令被模型读成画人）
- 背景 prompt 前置画风族锚点、负向词内嵌（智谱 API 不收 negative_prompt 字段）
- speaking 图补透明底构图（否则白底抠图留白框）
- style_version 升到 6，旧缓存自动失效
"""
from __future__ import annotations

import asyncio
from types import SimpleNamespace

from app.common.deps import _build_image_gen
from app.modules.story.models import VisualBible
from app.modules.story.agents.visual import VisualPlanAgent
from app.modules.media.image.entry import (
    BACKGROUND_STYLE_ANCHORS,
    BG_NEGATIVE_PROMPT,
    PORTRAIT_STYLE,
    STYLE_ANCHORS,
    CharacterProfile,
    StoryAssetGenerator,
    face_variation,
)
from app.modules.media.image.provider import MockProvider


def _scene_prompt_with_composition():
    """构造一个带 composition 的 bible，确认它不出现在场景 prompt 里。"""
    page = "---SCENE:市立医院住院部走廊·傍晚·阴---\n走廊尽头的灯忽明忽暗。"
    bible = VisualBible(
        art_style="电影感写实，低饱和",
        composition="主体偏右，画面左侧留白给立绘",
    )
    plan = VisualPlanAgent().build_plan(
        node_id="n1", pages=[page], speech_segments=[], bible=bible,
        scene_registry={}, ledger=SimpleNamespace(persons=[]), path_id="root",
    )
    return plan.scenes[0].prompt


def test_composition_not_in_scene_prompt():
    """composition 是排版指令，绝不能进生图 prompt——模型会画出一个巨大人物。"""
    prompt = _scene_prompt_with_composition()
    assert "写实" in prompt
    assert "住院部走廊" in prompt
    assert "留白" not in prompt
    assert "主体偏右" not in prompt


def _generator_prompt(scene_desc, art_family):
    gen = StoryAssetGenerator(service=SimpleNamespace(
        ensure_batch=None,
        ensure=lambda key, req: asyncio.sleep(0, result=SimpleNamespace(
            image_url="/assets/x.png")),
    ))
    return gen._scene_prompt(scene_desc, art_family)


def test_scene_prompt_has_art_family_anchor_and_negative():
    prompt = _generator_prompt("老屋，深夜，雨", "ink-wash")
    assert BACKGROUND_STYLE_ANCHORS["ink-wash"] in prompt
    assert BG_NEGATIVE_PROMPT in prompt
    assert "场景背景" in prompt
    assert "老屋" in prompt
    # 锚点里不能夹带人物词（五官/衣纹），否则背景又画出人
    for person_word in ("人物五官", "衣纹", "皮肤"):
        assert person_word not in prompt


def test_scene_prompt_unknown_family_still_has_negative():
    prompt = _generator_prompt("医院走廊", "")
    assert BG_NEGATIVE_PROMPT in prompt
    assert "医院走廊" in prompt


def test_speaking_prompt_has_portrait_style():
    """speaking 图必须带透明底构图规范，否则智谱画白底人像、抠图留白框。"""
    captured = []

    class FakeService:
        async def ensure(self, key, req):
            captured.append((key, req.prompt))
            return SimpleNamespace(image_url=f"/assets/{key}.png"), "generated"

    gen = StoryAssetGenerator(service=FakeService())
    profile = CharacterProfile(character_id="p-a", name="甲", gender="女",
                               appearance="短发，黑衣", art_family="photo-cinematic")
    asyncio.run(gen.ensure_portrait(profile, "speaking"))

    # 两次 ensure：先 idle 基准图，再 speaking 表情差分
    assert len(captured) == 2
    speaking_prompt = captured[1][1]
    assert PORTRAIT_STYLE in speaking_prompt
    assert "透明底" in speaking_prompt
    assert "保持长相" in speaking_prompt
    assert "正在说话" in speaking_prompt


def test_face_variation_is_deterministic():
    """同一角色跨章必须得到同一组五官，否则定妆脸会漂移。"""
    a = face_variation("char-42", "suspense", "photo-cinematic")
    b = face_variation("char-42", "suspense", "photo-cinematic")
    assert a == b


def test_face_variation_differs_across_characters():
    """不同角色必须拿到不同的五官组合，打破「一张脸换衣服」。"""
    results = {face_variation(f"char-{i}", "realistic", "photo-cinematic")
               for i in range(30)}
    # 30 个角色至少要有 10 种不同组合（6^6 空间，允许少量碰撞）
    assert len(results) >= 10


def test_face_variation_has_genre_lighting_and_angle():
    """写实族必须带题材调色 + 朝向分叉，不能全是正面正面光。"""
    suspense = face_variation("char-s", "suspense", "photo-cinematic")
    healing = face_variation("char-h", "healing", "photo-cinematic")
    assert "冷蓝灰" in suspense
    assert "暖黄" in healing
    variants = [face_variation(f"c{i}", "realistic", "photo-cinematic")
                for i in range(20)]
    # 不用逗号切分：题材光线本身含逗号（如「自然光，柔和侧光」）
    assert any("正面朝向镜头" in v for v in variants)
    assert any("四分之三侧脸朝向镜头" in v for v in variants)


def test_face_variation_ink_wash_is_simpler():
    """水墨族保留写意感，不叠加写实类肤色/年龄纹理。"""
    ink = face_variation("char-i", "fantasy", "ink-wash")
    assert "冷白皮" not in ink
    assert "法令纹" not in ink
    assert "，".join(ink.split("，")[:3]) == ink  # 恰好三个维度


def test_custom_portrait_prompt_includes_variation():
    """定制图（库图没匹配上）必须注入面部变量，否则还会收敛到平均脸。"""
    captured = []

    class FakeService:
        async def ensure(self, key, req):
            captured.append(req.prompt)
            return SimpleNamespace(image_url="/assets/x.png"), "generated"

    gen = StoryAssetGenerator(service=FakeService())
    profile = CharacterProfile(character_id="custom-x", name="乙", gender="男",
                               appearance="寸头，夹克", art_family="photo-cinematic",
                               genre="suspense")
    asyncio.run(gen.ensure_portrait(profile, "idle"))

    assert len(captured) == 1
    prompt = captured[0]
    expected = face_variation("custom-x", "suspense", "photo-cinematic")
    assert expected in prompt
    assert "冷蓝灰" in prompt


def test_style_version_bumped_to_seven():
    """缓存 key 必须换版本，否则线上旧的平均脸定制图会一直命中缓存。"""
    monkeypatch_env = {
        "ENABLE_IMAGE_GEN": "true",
        "ARK_API_KEY": "",
        "ZHIPU_API_KEY": "zp-test",
    }
    import os
    old = {k: os.environ.get(k) for k in monkeypatch_env}
    try:
        for k, v in monkeypatch_env.items():
            os.environ[k] = v
        gen = _build_image_gen()
        assert gen is not None
        assert getattr(gen, "style_version", None) == 7
    finally:
        for k, v in old.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
