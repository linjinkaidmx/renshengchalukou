"""多轮聊天引导 Agent（GuideChatAgent）：Skill 驱动的薄封装。

真正的引导逻辑在 pipeline/guide_skill.py（蓝图 PRD v2.0 FR-1~FR-4）：
只问三项必填、增量写三表、按 Skill 决定 ask_user 时机、收尾复述确认。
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
    ) -> dict[str, Any]:
        llm: LLMGateway = self.llm
        return await guide_skill.chat_turn(llm, messages, tables, confirmed=confirmed)
