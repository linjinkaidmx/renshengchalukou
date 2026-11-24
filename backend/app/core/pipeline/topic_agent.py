"""开局主题 Agent：只在开局问一次大模型，定下这一局"到底讲哪件事"。

为什么要单独做这一步：
- 关键词表只能认固定说法。玩家写"修仙/宗门/渡劫"时旧词表一个不命中，主题落空，
  检索就退化成"按点赞数全库捞"，恐怖局/修仙局于是抽到二战考研帖。
- 但主题判定在一局里会被用到几十次（开局、每章续写、每个分支），全交给大模型
  会把开局时间预算吃光。所以这里只判一次，结果锁进 StoryRun.resolved_topic，
  后面的检索全部复用；帖子级的"这条讲的是什么"仍交给关键词表高频判定。
- 失败永远退回 None：调用方继续用关键词兜底，绝不因为这一步卡住开局。
"""

from __future__ import annotations

import logging
from typing import Any

from ..llm_gateway import LLMGateway
from ..models import Intent
from ._base import DynamicLLMAgent

logger = logging.getLogger("app.core.pipeline.topic")

# 必须与 search_agent._TOPIC_SIGNATURES 的键保持一致；LLM 返回其他值一律不收。
TOPIC_KEYS: tuple[str, ...] = (
    "career_quit", "kaoyan", "startup", "romance", "horror", "suspense", "fantasy",
)

_TOPIC_GUIDE = (
    "career_quit=裸辞/离职/职场/空窗这类工作去留；"
    "kaoyan=考研/上岸/复试/读研；"
    "startup=创业/开店/摆摊/副业；"
    "romance=分手/恋爱/相亲/复合；"
    "horror=灵异/恐怖/鬼故事/民间怪谈/惊悚；"
    "suspense=悬疑/推理/失踪案/追查真相；"
    "fantasy=奇幻/修仙/修真/仙侠/宗门/渡劫/穿越/科幻/超能力"
)

_SYSTEM = (
    "你是互动叙事的『题材判读员』。读玩家选的世界观与故事想法，判断它最接近哪一类真实经历素材，"
    "以便从素材库里找对味的帖子。只输出严格合法的 JSON 对象，不要 Markdown、不要解释。"
)


class TopicInferAgent(DynamicLLMAgent):
    """开局一次性判断主题；失败返回 None，由关键词表兜底。"""

    role_name = "TopicInferAgent"

    def __init__(self, llm: LLMGateway | None = None) -> None:
        super().__init__(llm)

    async def infer(self, intent: Intent) -> str | None:
        if self.llm is None or not getattr(self.llm, "is_live", False):
            return None
        user_prompt = (
            f"故事主题（玩家原话）：{intent.theme or '（未填写）'}\n"
            f"世界观：{intent.world or '（未填写）'}\n"
            f"题材：{intent.genre or '（未填写）'}\n"
            f"基调：{intent.tone or '（未填写）'}\n"
            f"关键词：{'、'.join(intent.keywords[:8]) or '（无）'}\n\n"
            f"候选类别：{_TOPIC_GUIDE}\n"
            "请只输出 JSON：{\"topic\": \"类别英文键\"}。"
            "如果明显不属于任何一类，输出 {\"topic\": \"\"}。"
            "注意：修仙、宗门、渡劫属于 fantasy，不属于 career_quit；"
            "灵异、鬼故事、民间怪谈属于 horror；悬疑推理属于 suspense。"
        )
        try:
            data: Any = await self.llm.chat_json(
                _SYSTEM, user_prompt, temperature=0.1, max_tokens=200,
                required_keys=("topic",),
            )
        except Exception as exc:  # noqa: BLE001 - 判主题失败绝不能挡住开局
            logger.warning("开局主题判定失败，回退关键词推断: %s", exc)
            return None
        if not isinstance(data, dict):
            return None
        topic = data.get("topic")
        if isinstance(topic, str) and topic.strip() in TOPIC_KEYS:
            return topic.strip()
        logger.info("开局主题判定返回无效值，回退关键词推断: %r", topic)
        return None
