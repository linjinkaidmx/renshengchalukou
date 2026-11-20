"""结构化因果账本回写子 Agent（LedgerUpdaterAgent）：

在每回合正文生成后（或预生成命中提交后），从叙事文本中结构化抽取：
- 时间线节点（when 时间标记 + 简明事件描述）
- 已确证客观事实（facts）与明文因果（cause_effect）
- 不可逆状态标签增减（added_tags / removed_tags，复用 StoryValidatorAgent 状态提取逻辑）
- 新出场或关系演化的配角记录（new_characters）与主角已表现行为（protagonist_behavior）
"""

from __future__ import annotations

import logging
import re
from typing import Any

from app.core.models import PersonRecord
from app.core.pipeline._base import DynamicLLMAgent
from app.core.pipeline.schemas import LedgerDelta, ProtagonistPrototype, RawPostItem
from app.core.pipeline.story_validator_agent import extract_delta_tags

logger = logging.getLogger("app.core.pipeline.ledger_updater")

_TIME_MARKER_RE = re.compile(
    r"(?:当天上午|当天下午|当天晚上|当天夜里|当晚|次日一早|次日|第二天|第三天|"
    r"两天后|三天后|几天后|一周后|两周后|半个月后|一个月后|两个月后|三个月后|"
    r"半年后|一年后|周末|周五晚上|周一早上|月底|深夜|凌晨两点|凌晨)"
)

_ROLE_SPECS: tuple[tuple[str, str, str], ...] = (
    ("房东", "房东", "租赁关系"),
    ("部门主管", "主管", "直属上司"),
    ("主管", "主管", "直属上司"),
    ("老板", "老板", "雇主/负责人"),
    ("合伙人", "合伙人", "合作合伙人"),
    ("HR", "HR", "公司人事"),
    ("人事", "HR", "公司人事"),
    ("前同事", "前同事", "原公司同事"),
    ("前任", "前任", "情感前任"),
    ("对象", "对象", "亲密关系对象"),
    ("老同学", "老同学", "同窗好友"),
    ("闺蜜", "闺蜜", "密友"),
    ("老保安", "老保安", "知情守夜人"),
    ("老住户", "老住户", "知情邻里"),
    ("邻居", "邻居", "近邻"),
    ("物业", "物业", "物业人员"),
    ("民警", "民警", "警方人员"),
    ("辅导员", "辅导员", "校方老师"),
    ("客户", "客户", "业务往来方"),
)
_NAMED_SURNAME_RE = re.compile(
    r"([张王李赵刘陈杨黄周吴徐孙朱马胡郭林高何罗](?:总|姐|哥|叔|姨|经理|老师|医生|师兄|师姐))"
)
_TRAIT_KEYWORDS = ("冷静", "苛刻", "温和", "犹豫", "警惕", "热心", "强势", "务实", "焦躁", "坦诚", "神秘")


def _clean_sentence(text: str, limit: int = 68) -> str:
    s = re.sub(r"\s+", " ", (text or "").strip()).strip("「」\"' ")
    return s[:limit]


class LedgerUpdaterAgent(DynamicLLMAgent):
    """每步叙事结束后抽取结构化账本增量（不阻塞主流程）。"""

    role_name = "LedgerUpdaterAgent"

    async def extract_delta(
        self,
        *,
        chosen_label: str,
        narrative: str,
        prototype: ProtagonistPrototype,
        existing_persons: list[PersonRecord],
        step_index: int,
        prior_active_tags: set[str] | None = None,
        branch_post: RawPostItem | None = None,
    ) -> LedgerDelta:
        """从新生成的叙事中抽取出时间线、事实、因果、状态标签与配角人物更新。"""
        det_delta = self._deterministic_extract(
            chosen_label=chosen_label,
            narrative=narrative,
            prototype=prototype,
            existing_persons=existing_persons,
            step_index=step_index,
            prior_active_tags=prior_active_tags,
            branch_post=branch_post,
        )

        if self.llm.is_live and callable(getattr(self.llm, "chat_json", None)):
            try:
                existing_names = [p.name for p in existing_persons]
                user_prompt = (
                    f"主角：{prototype.name}（{prototype.identity}）\n"
                    f"已有登场人物：{existing_names}\n"
                    f"本步玩家选择：{chosen_label or '开局'}\n"
                    f"本步叙事正文：\n{narrative[-1200:]}\n\n"
                    "请严格抽取本步新发生的结构化因果账本增量（不可编造正文中未写的内容）：\n"
                    '严格输出 JSON：{"time_marker":"故事内时间点","timeline_summary":"15~38字时间线摘要",'
                    '"facts":["客观事实1","客观事实2"],"cause_effect":"因A故B的一句话因果",'
                    '"protagonist_behavior":"主角本步表现出的行动风格",'
                    '"new_characters":[{"name":"人物称谓/姓名","role":"配角","identity":"身份",'
                    '"relationship":"与主角关系","traits":["特征"],"behavior":"本步举动"}]}'
                )
                data = await self.llm.chat_json(
                    "你是《人生岔路口》的因果账本记录员，负责准确记录人物关系、时间线与客观事实。",
                    user_prompt,
                    temperature=0.1,
                    max_tokens=550,
                )
                if isinstance(data, dict):
                    facts = [
                        _clean_sentence(str(x), 75)
                        for x in (data.get("facts") or [])
                        if str(x).strip()
                    ][:3]
                    raw_chars = [
                        item
                        for item in (data.get("new_characters") or [])
                        if isinstance(item, dict) and str(item.get("name") or "").strip()
                    ][:4]
                    return LedgerDelta(
                        time_marker=str(data.get("time_marker") or det_delta.time_marker).strip()[:20],
                        timeline_summary=_clean_sentence(
                            str(data.get("timeline_summary") or det_delta.timeline_summary), 80
                        ),
                        facts=facts or det_delta.facts,
                        cause_effect=_clean_sentence(
                            str(data.get("cause_effect") or det_delta.cause_effect), 90
                        ),
                        added_tags=det_delta.added_tags,
                        removed_tags=det_delta.removed_tags,
                        protagonist_behavior=_clean_sentence(
                            str(data.get("protagonist_behavior") or det_delta.protagonist_behavior), 50
                        ),
                        new_characters=raw_chars or det_delta.new_characters,
                    )
            except Exception as exc:  # noqa: BLE001
                logger.debug("LedgerUpdaterAgent LLM 抽取失败，回退确定性账本抽取: %s", exc)

        return det_delta

    def _deterministic_extract(
        self,
        *,
        chosen_label: str,
        narrative: str,
        prototype: ProtagonistPrototype,
        existing_persons: list[PersonRecord],
        step_index: int,
        prior_active_tags: set[str] | None,
        branch_post: RawPostItem | None,
    ) -> LedgerDelta:
        added_tags, removed_tags = extract_delta_tags(
            narrative, chosen_label, prior_active_tags
        )

        tm = _TIME_MARKER_RE.search(narrative or "")
        time_marker = tm.group(0) if tm else ("开局" if step_index == 0 else f"第{step_index + 1}阶段")

        sents = [
            s.strip()
            for s in re.split(r"(?<=[。！？!?])", (narrative or "").replace("\n", ""))
            if len(s.strip()) >= 12
        ]
        # 优先挑选带动作/结果动词的句子作事实条目
        action_sents = [
            s
            for s in sents
            if re.search(r"(?:交|发|签|打|去|找|说|告诉|决定|买|卖|搬|关|开|查|约|收到|发现|拒绝|答应)", s)
        ]
        picked_sents = action_sents[:2] if action_sents else sents[:2]
        facts = [_clean_sentence(s, 72) for s in picked_sents if s.strip()]
        if not facts and narrative.strip():
            facts = [_clean_sentence(narrative[-70:], 72)]

        if chosen_label.strip():
            lead_fact = facts[0] if facts else _clean_sentence(narrative[:48], 48)
            timeline_summary = _clean_sentence(f"选择「{chosen_label}」后，{lead_fact}", 80)
            cause_effect = _clean_sentence(f"因选择「{chosen_label}」，导致{lead_fact}", 90)
        else:
            lead_fact = facts[0] if facts else _clean_sentence(narrative[:48], 48)
            timeline_summary = _clean_sentence(f"开局立足：{lead_fact}", 80)
            cause_effect = _clean_sentence(f"定基开局锚定当前处境：{lead_fact}", 90)

        if branch_post is not None:
            cause_effect = _clean_sentence(
                f"{cause_effect}（融合分支补搜《{branch_post.title[:16] or branch_post.content_id}》）",
                100,
            )

        protag_behavior = (
            _clean_sentence(chosen_label, 48)
            if chosen_label.strip()
            else _clean_sentence(prototype.decision_style or "冷静评估眼下局势", 48)
        )

        new_characters: list[dict[str, Any]] = []
        seen_names = {prototype.name}
        for match in _NAMED_SURNAME_RE.finditer(narrative or ""):
            cname = match.group(1)
            if cname in seen_names:
                continue
            seen_names.add(cname)
            ctx_window = (narrative or "")[max(0, match.start() - 25) : min(len(narrative or ""), match.end() + 45)]
            traits = [t for t in _TRAIT_KEYWORDS if t in ctx_window]
            new_characters.append(
                {
                    "name": cname,
                    "role": "关键人物",
                    "identity": cname,
                    "relationship": "当前交涉对象",
                    "traits": traits,
                    "behavior": _clean_sentence(ctx_window, 50),
                }
            )

        for keyword, role_label, relation in _ROLE_SPECS:
            if keyword not in (narrative or ""):
                continue
            if role_label in seen_names or any(role_label in n for n in seen_names):
                continue
            seen_names.add(role_label)
            idx = (narrative or "").find(keyword)
            ctx_window = (narrative or "")[max(0, idx - 22) : min(len(narrative or ""), idx + 45)]
            traits = [t for t in _TRAIT_KEYWORDS if t in ctx_window]
            # 即使角色已存在，也可记录其新行为以支持人物演化回写
            exists_already = any(p.name == role_label for p in existing_persons)
            new_characters.append(
                {
                    "name": role_label,
                    "role": "配角" if not exists_already else "已有配角演化",
                    "identity": keyword,
                    "relationship": relation,
                    "traits": traits,
                    "behavior": _clean_sentence(ctx_window, 50),
                }
            )
            if len(new_characters) >= 3:
                break

        return LedgerDelta(
            time_marker=time_marker,
            timeline_summary=timeline_summary,
            facts=facts,
            cause_effect=cause_effect,
            added_tags=added_tags,
            removed_tags=removed_tags,
            protagonist_behavior=protag_behavior,
            new_characters=new_characters[:3],
        )
