"""多轮聊天引导 Agent（GuideChatAgent）：Skill 驱动的薄封装。

真正的引导逻辑在 pipeline/guide_skill.py（PRD §6.4 三表契约）：
表一收集用户事实 → 表二推导检索方向与故事约束 → 表三定死锁与锚定，
跨字段抽取、缺口驱动追问、题材联动问法、确认表核对后交付三表。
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
        tables: dict[str, Any] | None = None,
        *,
        confirmed: bool = False,
        answers: dict[str, Any] | None = None,
        meta: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        llm: LLMGateway = self.llm
        return await guide_skill.chat_turn(
            llm, messages, tables, confirmed=confirmed, answers=answers, meta=meta
        )
