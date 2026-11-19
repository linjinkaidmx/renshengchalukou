"""流水线子 Agent 基类：支持显式注入 LLMGateway，未显式注入时按当前环境变量动态解析。"""

from __future__ import annotations

from app.engine.agents.base_agent import BaseAgent, LLMGateway


class DynamicLLMAgent(BaseAgent):
    """继承 BaseAgent：未显式传入 llm 时动态读取 get_settings()，避免模块级单例冻结旧环境变量。"""

    def __init__(self, llm: LLMGateway | None = None) -> None:
        self._explicit_llm = llm

    @property
    def llm(self) -> LLMGateway:  # type: ignore[override]
        return self._explicit_llm if self._explicit_llm is not None else LLMGateway()

    @llm.setter
    def llm(self, value: LLMGateway | None) -> None:
        self._explicit_llm = value
