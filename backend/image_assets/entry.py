# -*- coding: utf-8 -*-
"""
业务入口 entry.py
ensure_portrait / ensure_scene + 分层资产契约
"""
from dataclasses import dataclass, field
from .provider import GenRequest
from .service import AssetService


@dataclass
class CharacterProfile:
    """V2-A 的人物档案"""
    character_id: str
    name: str
    gender: str
    appearance: str          # 外貌描述，用于 prompt
    style_version: int = 1


@dataclass
class Portrait:
    character_id: str
    url: str
    slot: str               # left / right
    state: str              # speaking / idle


@dataclass
class LayeredAsset:
    """分层资产契约（交付给 V2-D 渲染）"""
    node_id: str
    style_version: int
    background: dict                      # { url, fit, focus }
    portraits: list[Portrait] = field(default_factory=list)
    # 注意：text 不在资产里，由前端从 node.narrative 渲染


class StoryAssetGenerator:
    def __init__(self, service: AssetService, style_version: int = 1):
        self.service = service
        self.style_version = style_version

    def _portrait_key(self, character_id: str) -> str:
        return f"char:{character_id}:v{self.style_version}"

    def _scene_key(self, anchor_id: str) -> str:
        return f"scene:{anchor_id}:v{self.style_version}"

    async def ensure_portrait(self, profile: CharacterProfile) -> Portrait:
        key = self._portrait_key(profile.character_id)
        req = GenRequest(
            prompt=f"半身立绘，{profile.appearance}，正面朝向，居中留边，光照统一，纯色背景",
            aspect="3:4",
            transparent=True,          # 立绘需要透明底
            key=key,
        )
        result, _ = await self.service.ensure(key, req)
        return Portrait(
            character_id=profile.character_id,
            url=result.image_url,
            slot="right",
            state="idle",
        )

    async def ensure_scene(self, anchor_id: str, scene_desc: str) -> dict:
        key = self._scene_key(anchor_id)
        req = GenRequest(
            prompt=f"场景背景，{scene_desc}，无人物",
            aspect="16:9",
            transparent=False,         # 背景不透明
            key=key,
        )
        result, _ = await self.service.ensure(key, req)
        return {"url": result.image_url, "fit": "cover", "focus": "center"}

    async def compose(self, node_id: str, background_anchor: str, scene_desc: str,
                      portraits: list[CharacterProfile]) -> LayeredAsset:
        """组装一屏的分层资产"""
        bg = await self.ensure_scene(background_anchor, scene_desc)
        ps = []
        for i, p in enumerate(portraits):
            portrait = await self.ensure_portrait(p)
            portrait.slot = "left" if i % 2 else "right"
            ps.append(portrait)
        return LayeredAsset(
            node_id=node_id,
            style_version=self.style_version,
            background=bg,
            portraits=ps,
        )
