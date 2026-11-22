"""多轮聊天引导 Agent（GuideChatAgent）：Skill 驱动的薄封装。

真正的引导逻辑在 pipeline/guide_skill.py（跨字段抽取方案）：
每轮一次 LLM 抽取所有能落的字段、证据闸门、依赖重算、缺口驱动追问、
题材联动问法，确认表核对后交付蓝图 5 字段 Intent。
本类只负责注入 LLMGateway。
"""

from __future__ import annotations

from typing import Any

from app.core.llm_gateway import LLMGateway
from app.core.pipeline._base import DynamicLLMAgent
from app.core.pipeline import guide_skill


class GuideChatAgent(DynamicLLMAgent):
    role_name = "GuideChatAgent"

    async def chat_turn(
        self,
        messages: list[dict[str, str]],
        intent: dict[str, Any] | None = None,
        *,
        confirmed: bool = False,
        answers: dict[str, Any] | None = None,
        meta: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        llm: LLMGateway = self.llm
        return await guide_skill.chat_turn(
            llm, messages, intent, confirmed=confirmed, answers=answers, meta=meta
        )
