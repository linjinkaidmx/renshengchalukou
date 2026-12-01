"""缺口、分支缺口与主题判读 Agent（合并自 gap_agent.py、branch_gap_agent.py 与 topic_agent.py）。

- GapAgent：读三表，一次 LLM 判断开场缺口，规则兜底
- BranchGapAgent：读刚写完的一章与分支选项，一次 LLM 为每个选项派生 NarrativeGap
- TopicInferAgent：开局一次性判断主题，结果锁进 StoryRun.resolved_topic
"""

from __future__ import annotations

import json
import logging
from typing import Any

from app.infrastructure.llm import LLMGateway
from app.modules.guide.service import derive_initial_gap
from app.modules.retrieval.branch_retrieval import derive_branch_gap
from app.modules.story.agents.base import DynamicLLMAgent
from app.modules.story.agents.schemas import ContinuityContext, NarrativeGap
from app.modules.story.models import Intent

_gap_logger = logging.getLogger("app.core.pipeline.gap")
_branch_logger = logging.getLogger("app.core.pipeline.branch_gap")
_topic_logger = logging.getLogger("app.core.pipeline.topic")

_GAP_TYPES = ("motivation", "turn", "cost", "relationship", "info", "ending")

_GAP_SYSTEM = (
    "你是互动叙事的『缺口分析员』，不是写手、不是检索员。"
    "读用户确认后的三张表，判断故事开场时主角『当前处于什么状态、已经发生了什么、"
    "接下来到底缺什么』。只输出严格合法的 JSON 对象，不要 Markdown、不要解释。"
)

_BRANCH_GAP_SYSTEM = (
    "你是互动叙事的『分支缺口分析员』，不是写手、不是检索员。"
    "读刚写完的一章故事与它给出的分支选项，为每个选项判断：沿这条路走下去，"
    "主角接下来缺一个什么样的转折/动机/代价/关系/信息。"
    "只输出严格合法 JSON，不要 Markdown、不要解释。"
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
                _GAP_SYSTEM,
                user_prompt,
                temperature=0.3,
                max_tokens=900,
                required_keys=("missing",),
            )
        except Exception as exc:  # noqa: BLE001 - LLM 失败走规则兜底
            _gap_logger.warning("GapAgent LLM 判断失败，回退规则派生: %s", exc)
            return fallback
        if not isinstance(data, dict) or not str(data.get("missing") or "").strip():
            _gap_logger.warning("GapAgent LLM 未给出有效 missing，回退规则派生")
            return fallback
        return _build_llm_gap(data, tables)


class BranchGapAgent(DynamicLLMAgent):
    """一次 LLM 读故事，按选项派生多个缺口。"""

    role_name = "BranchGapAgent"

    async def derive_for_choices(
        self,
        narrative: str,
        choices: list[dict[str, str]],
        intent: Intent,
        context_before: ContinuityContext | None = None,
    ) -> dict[str, NarrativeGap]:
        """返回 {choice_id 或 label: NarrativeGap}。失败时每选项走规则兜底。"""
        result: dict[str, NarrativeGap] = {}
        if not choices:
            return result

        def fallback_for(label: str) -> NarrativeGap:
            ctx = context_before or ContinuityContext(genre=intent.genre, world=intent.world)
            return derive_branch_gap(label, ctx, [])

        if self.llm is None or not getattr(self.llm, "is_live", False):
            for c in choices:
                result[c.get("choice_id") or c["label"]] = fallback_for(c["label"])
            return result

        lines = [
            f"主题：{intent.theme}",
            f"基调：{intent.tone}",
            f"已确证事实：{'；'.join(context_before.established_facts[-8:]) if context_before else '暂无'}",
            f"刚写完的这一章（结尾停在岔路口）：\n{(narrative or '')[-900:]}",
            "",
            "分支选项：",
        ]
        for i, c in enumerate(choices, 1):
            lines.append(f"  {i}. [{c.get('choice_id', f'c{i}')}] {c['label']} —— {c.get('hint', '')}")
        lines.append(
            "\n请输出 JSON：{\"gaps\":[{\"choice_id\":\"选项里的 choice_id\","
            "\"missing\":\"接下来缺什么（1~2 句贴合当前主题与基调的转折/代价/关系/信息，非悬疑题材不得要求查案/跟踪）\","
            "\"gap_type\":\"motivation/turn/cost/relationship/info/ending 之一\","
            "\"retrieval_hints\":[\"2~3条剥离具体虚构人名和道具名后的通用知乎真实经历搜索词，每条6~22字，贴合主题基调且含经历/后来/怎么办等信号\"]}]}。"
            "基调、时长不是缺口，不要写进 missing；每个选项的缺口必须互不相同。"
        )
        try:
            data = await self.llm.chat_json(
                _BRANCH_GAP_SYSTEM, "\n".join(lines), temperature=0.35, max_tokens=1200,
                required_keys=("gaps",),
            )
        except Exception as exc:  # noqa: BLE001
            _branch_logger.warning("BranchGapAgent LLM 失败，回退规则派生: %s", exc)
            for c in choices:
                result[c.get("choice_id") or c["label"]] = fallback_for(c["label"])
            return result

        gaps_raw = data.get("gaps") if isinstance(data, dict) else None
        if not isinstance(gaps_raw, list):
            for c in choices:
                result[c.get("choice_id") or c["label"]] = fallback_for(c["label"])
            return result

        by_id: dict[str, dict[str, Any]] = {}
        for g in gaps_raw:
            if isinstance(g, dict) and g.get("choice_id"):
                by_id[str(g["choice_id"])] = g

        for i, c in enumerate(choices):
            cid = c.get("choice_id") or c["label"]
            label = c["label"]
            g = by_id.get(cid)
            fb = fallback_for(label)
            if not isinstance(g, dict) or not str(g.get("missing") or "").strip():
                result[cid] = fb
                continue
            hints = [
                h.strip()[:40] for h in (g.get("retrieval_hints") or []) if isinstance(h, str) and h.strip()
            ][:5] or fb.retrieval_hints
            gap_type = g.get("gap_type")
            if gap_type not in _GAP_TYPES:
                gap_type = fb.gap_type
            result[cid] = NarrativeGap(
                phase="ending" if gap_type == "ending" else "branch",
                current_state=fb.current_state,
                what_happened=f"刚选择「{label[:60]}」之前的局面：{(narrative or '')[-160:]}".strip()[:220],
                missing=" ".join(str(g["missing"]).split())[:200],
                gap_type=gap_type,  # type: ignore[arg-type]
                retrieval_hints=hints,
                must_have=fb.must_have,
                must_not=fb.must_not,
                source="branch_gap_llm",
            )
        return result


# 必须与 retrieval.service._TOPIC_SIGNATURES 的键保持一致；LLM 返回其他值一律不收。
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

_TOPIC_SYSTEM = (
    "你是互动叙事的『题材判读员』。读玩家选的世界观与故事想法，判断它最接近哪一类真实经历素材，"
    "以便从素材库里找对味的帖子。只输出严格合法 JSON 对象，不要 Markdown、不要解释。"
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
                _TOPIC_SYSTEM, user_prompt, temperature=0.1, max_tokens=200,
                required_keys=("topic",),
            )
        except Exception as exc:  # noqa: BLE001 - 判主题失败绝不能挡住开局
            _topic_logger.warning("开局主题判定失败，回退关键词推断: %s", exc)
            return None
        if not isinstance(data, dict):
            return None
        topic = data.get("topic")
        if isinstance(topic, str) and topic.strip() in TOPIC_KEYS:
            return topic.strip()
        _topic_logger.info("开局主题判定返回无效值，回退关键词推断: %r", topic)
        return None
