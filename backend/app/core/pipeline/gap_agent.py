"""缺口 Agent（主链路第一步）：主 Agent 用它读三表，判断「当前缺什么」。

主链路：三表 -> 本 Agent（一次 LLM 判断）-> NarrativeGap -> 搜索 Agent。
LLM 不可用或返回不完整时，回退到 guide_skill 的规则派生，保证离线可跑。
本 Agent 不改三表本体，也不写故事、不检索。
"""

from __future__ import annotations

import logging
from typing import Any

from ..llm_gateway import LLMGateway
from .guide_skill import derive_initial_gap
from .schemas import NarrativeGap

logger = logging.getLogger("app.core.pipeline.gap")

_GAP_TYPES = ("motivation", "turn", "cost", "relationship", "info", "ending")

_SYSTEM = (
    "你是互动叙事的『缺口分析员』，不是写手、不是检索员。"
    "读用户确认后的三张表，判断故事开场时主角『当前处于什么状态、已经发生了什么、"
    "接下来到底缺什么』。只输出严格合法的 JSON 对象，不要 Markdown、不要解释。"
)


def _table_text(tables: dict[str, Any]) -> str:
    blocks: list[str] = []
    for key, label in (
        ("user_facts", "表一·用户事实"),
        ("derived", "表二·推导演技"),
        ("locks", "表三·锁定与锚定"),
    ):
        value = tables.get(key)
        if isinstance(value, dict) and value:
            import json
            blocks.append(f"【{label}】\n{json.dumps(value, ensure_ascii=False)}")
    return "\n\n".join(blocks) or "（三表为空）"


def _build_llm_gap(data: dict[str, Any], tables: dict[str, Any]) -> NarrativeGap:
    """把 LLM 返回的字段投影成 NarrativeGap，缺失处用规则派生补齐。"""
    fallback = derive_initial_gap(tables)
    def text(key: str, limit: int = 200) -> str:
        value = data.get(key)
        if isinstance(value, str) and value.strip():
            return " ".join(value.split())[:limit]
        return ""

    hints_raw = data.get("retrieval_hints") or []
    hints = [h.strip()[:40] for h in hints_raw if isinstance(h, str) and h.strip()][:5] or fallback.retrieval_hints
    must_raw = data.get("must_have") or []
    must = [m.strip()[:24] for m in must_raw if isinstance(m, str) and m.strip()][:6] or fallback.must_have
    ban_raw = data.get("must_not") or []
    banned = [b.strip()[:24] for b in ban_raw if isinstance(b, str) and b.strip()][:8] or fallback.must_not
    gap_type = data.get("gap_type")
    if gap_type not in _GAP_TYPES:
        gap_type = fallback.gap_type

    return NarrativeGap(
        phase="opening",
        current_state=text("current_state", 160) or fallback.current_state,
        what_happened=text("what_happened", 160) or fallback.what_happened,
        missing=text("missing", 180) or fallback.missing,
        gap_type=gap_type,
        retrieval_hints=hints,
        must_have=must,
        must_not=banned,
        source="main_agent_llm",
    )


class GapAgent:
    """无状态：一次 LLM 判断开场缺口，规则兜底。"""

    role_name = "GapAgent"

    def __init__(self, llm: LLMGateway | None = None) -> None:
        self.llm = llm

    async def derive_gap(self, tables: dict[str, Any]) -> NarrativeGap:
        fallback = derive_initial_gap(tables)
        if self.llm is None or not getattr(self.llm, "is_live", False):
            return fallback
        user_prompt = (
            f"{_table_text(tables)}\n\n"
            "请判断开场缺口，输出 JSON，字段：\n"
            "- current_state：主角此刻的状态与处境（1~2 句）\n"
            "- what_happened：已经发生、当作既定事实的事（1~2 句）\n"
            "- missing：接下来最缺什么——一个具体的转折、动机、代价或关系缺口（1~2 句）\n"
            "- gap_type：motivation / turn / cost / relationship / info / ending 之一\n"
            "- retrieval_hints：最多 5 条、贴着『缺什么』的检索短语（不要硬凑）\n"
            "- must_have：缺口必须命中的关键词（最多 6 个）\n"
            "- must_not：绝不能出现的元素（最多 8 个，取自用户避雷与黑名单）\n"
            "基调、时长、题材本身不是缺口，不要写进 missing。只输出 JSON。"
        )
        try:
            data = await self.llm.chat_json(
                _SYSTEM,
                user_prompt,
                temperature=0.3,
                max_tokens=900,
                required_keys=("missing",),
            )
        except Exception as exc:  # noqa: BLE001 - LLM 失败走规则兜底
            logger.warning("GapAgent LLM 判断失败，回退规则派生: %s", exc)
            return fallback
        if not isinstance(data, dict) or not str(data.get("missing") or "").strip():
            logger.warning("GapAgent LLM 未给出有效 missing，回退规则派生")
            return fallback
        return _build_llm_gap(data, tables)
