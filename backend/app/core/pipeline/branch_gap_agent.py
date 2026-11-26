"""分支缺口 Agent（主链路中枢一步）：主 Agent 用它读回刚写好的故事 + 选项，
一次 LLM 判断，为每个选项派生「接下来缺什么」的 NarrativeGap。

主链路：拼接 Agent 回传故事 -> 主 Agent 读一遍 -> 本 Agent（一次 LLM） ->
        每个选项一个 NarrativeGap -> 各自驱动搜索 + 拼接写出该分支整章。
LLM 不可用时回退到规则派生 derive_branch_gap，保证离线可跑。
"""

from __future__ import annotations

import logging
from typing import Any

from ..models import Intent
from ._base import DynamicLLMAgent
from .branch_retrieval_agent import derive_branch_gap
from .schemas import ContinuityContext, NarrativeGap

logger = logging.getLogger("app.core.pipeline.branch_gap")

_SYSTEM = (
    "你是互动叙事的『分支缺口分析员』，不是写手、不是检索员。"
    "读刚写完的一章故事与它给出的分支选项，为每个选项判断：沿这条路走下去，"
    "主角接下来缺一个什么样的转折/动机/代价/关系/信息。"
    "只输出严格合法 JSON，不要 Markdown、不要解释。"
)

_GAP_TYPES = ("motivation", "turn", "cost", "relationship", "info", "ending")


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

        # 离线/无 LLM：全部规则派生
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
                _SYSTEM, "\n".join(lines), temperature=0.35, max_tokens=1200,
                required_keys=("gaps",),
            )
        except Exception as exc:  # noqa: BLE001
            logger.warning("BranchGapAgent LLM 失败，回退规则派生: %s", exc)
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
