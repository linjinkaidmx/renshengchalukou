"""画风 Agent：开局按题材定一次整局美术风格，锁定后跨章不变。

为什么要单独做：
- 风格不锁，第一章写实、第二章动漫，玩家看着像两个游戏拼起来。
- 只在开局问一次大模型，结果落进 StoryRun.visual_bible；后续每章出图都读它，
  既不重复调用拖慢开局，也不会中途换风格。
- 失败永远有预设模板兜底：按世界观取一套固定画风，出图链路不依赖大模型可用性。
"""

from __future__ import annotations

import logging
from typing import Any

from ..llm_gateway import LLMGateway
from ..models import Intent, VisualBible
from ._base import DynamicLLMAgent

logger = logging.getLogger("app.core.pipeline.visual_bible")

_SYSTEM = (
    "你是互动叙事游戏的美术总监。读玩家选的题材与基调，定一套贯穿全篇的绘画风格，"
    "让每一页的插画看起来出自同一位画师之手。只输出严格合法的 JSON 对象，不要 Markdown、不要解释。"
)

# 大模型不可用/返回非法时的预设风格：按世界观分两套，保证任何情况下都有画风可用。
_FALLBACK = {
    "surreal": VisualBible(
        art_style="细腻数字绘画，略带幻想色彩，柔和质感",
        palette="低饱和蓝紫为主，暖色点缀",
        lighting="柔光侧逆光，避免硬阴影",
        composition="主体居中，画面左侧留白给立绘",
        negative_prompt="文字，水印，多余人物，畸形手，低清晰度",
        style_version=1,
        locked=True,
    ),
    "realistic": VisualBible(
        art_style="电影感写实，低饱和，轻胶片颗粒",
        palette="冷灰蓝与米白为主，暗红点缀",
        lighting="自然柔光，避免过曝",
        composition="主体偏右，画面左侧留白给立绘",
        negative_prompt="文字，水印，多余人物，畸形手，低清晰度",
        style_version=1,
        locked=True,
    ),
}


class VisualBibleAgent(DynamicLLMAgent):
    """开局定一次画风；失败返回预设模板，绝不卡住开局。"""

    role_name = "VisualBibleAgent"

    def __init__(self, llm: LLMGateway | None = None) -> None:
        super().__init__(llm)

    def fallback(self, intent: Intent) -> VisualBible:
        world = intent.world if intent.world in _FALLBACK else "realistic"
        return _FALLBACK[world].model_copy(deep=True)

    async def derive(self, intent: Intent) -> VisualBible:
        if self.llm is None or not getattr(self.llm, "is_live", False):
            return self.fallback(intent)
        user_prompt = (
            f"故事主题：{intent.theme or '人生抉择'}\n"
            f"世界观：{intent.world or '现实'}\n"
            f"题材：{intent.genre or '生活'}\n"
            f"基调：{intent.tone or '克制'}\n"
            f"想传达的感受：{intent.takeaway or '真实抉择'}\n\n"
            "请输出 JSON：\n"
            "{\n"
            '  "art_style": "画风，如电影感写实/日漫/水彩，含质感描述",\n'
            '  "palette": "主色、辅色、强调色",\n'
            '  "lighting": "统一光线描述",\n'
            '  "composition": "构图与留白规则，说明给立绘留哪一侧",\n'
            '  "negative_prompt": "全局负面词，含文字/水印/多余人物/畸形手"\n'
            "}\n"
            "要求：风格要贴合题材基调，描述具体可执行，避免空泛形容词。"
        )
        try:
            data: Any = await self.llm.chat_json(
                _SYSTEM, user_prompt, temperature=0.3, max_tokens=400,
                required_keys=("art_style", "palette", "negative_prompt"),
            )
        except Exception as exc:  # noqa: BLE001 - 定画风失败必须走预设，不能挡开局
            logger.warning("画风推导失败，使用预设模板: %s", exc)
            return self.fallback(intent)
        if not isinstance(data, dict) or not str(data.get("art_style") or "").strip():
            logger.info("画风推导返回无效值，使用预设模板")
            return self.fallback(intent)

        def field(key: str, default: str) -> str:
            value = data.get(key)
            return str(value).strip()[:200] if isinstance(value, str) and value.strip() else default

        base = self.fallback(intent)
        return VisualBible(
            art_style=field("art_style", base.art_style),
            palette=field("palette", base.palette),
            lighting=field("lighting", base.lighting),
            composition=field("composition", base.composition),
            negative_prompt=field("negative_prompt", base.negative_prompt),
            style_version=1,
            locked=True,
        )
