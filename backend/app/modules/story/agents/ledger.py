"""结构化因果账本回写子 Agent（LedgerUpdaterAgent）：

在每回合正文生成后（或预生成命中提交后），从叙事文本中结构化抽取：
- 时间线节点（when 时间标记 + 简明事件描述）
- 已确证客观事实（facts）与明文因果（cause_effect）
- 不可逆状态标签增减（added_tags / removed_tags，复用 StoryValidatorAgent 状态提取逻辑）
- 新出场或关系演化的配角记录（new_characters）与主角已表现行为（protagonist_behavior）
"""

from __future__ import annotations

import inspect
import logging
import re
from typing import Any

from app.modules.story.models import PersonRecord
from app.modules.story.agents.base import DynamicLLMAgent
from app.modules.story.agents.schemas import LedgerDelta, ProtagonistPrototype, RawPostItem
from app.modules.story.agents.validator import extract_delta_tags
from app.common.text_utils import (
    is_likely_personal_name,
    is_placeholder_character_name,
    pick_character_name,
)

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
_FEMALE_CHAR_CUE_RE = re.compile(r"(?:她|女|姐|妹|妈|母|妻|嫂|姑|姨|娘|阿婆|老妇|闺蜜|女友|太太|婆婆)")
_MALE_CHAR_CUE_RE = re.compile(r"(?:他|男|哥|弟|兄|叔|伯|爸|父|夫|爷|大叔|大爷|男友|老公|老头|老翁|小伙)")
_TRAIT_KEYWORDS = ("冷静", "苛刻", "温和", "犹豫", "警惕", "热心", "强势", "务实", "焦躁", "坦诚", "神秘")
_GENERIC_PRONOUN_ALIASES = frozenset({"你", "我", "他", "她", "它", "我们", "你们", "他们", "她们", "对方", "自己", "主角"})
_PROTAG_SELF_NAMES = frozenset({"你", "我", "我们", "你们", "主角", "自己"})


def _infer_char_gender_token(hint: str) -> str:
    text = str(hint or "").strip()
    if not text:
        return ""
    has_f = bool(_FEMALE_CHAR_CUE_RE.search(text))
    has_m = bool(_MALE_CHAR_CUE_RE.search(text))
    if has_f and not has_m:
        return "女"
    if has_m and not has_f:
        return "男"
    return ""


_BACKGROUND_NOISE_CTX_RE = re.compile(
    r"(?:老板娘在|在里屋看电视|邻居家空调|隔壁邻居|楼下有人|窗外|大街上|路边小摊|店里电视|外机滴水)"
)
_PARENT_INTERACTION_SPECS: tuple[tuple[tuple[str, ...], str, str, str], ...] = (
    (("你妈", "妈妈", "母亲"), "女", "主角母亲", "母子/母女关系"),
    (("你爸", "爸爸", "父亲"), "男", "主角父亲", "父子/父女关系"),
)


def _clean_sentence(text: str, limit: int = 68) -> str:
    s = re.sub(r"\s+", " ", (text or "").strip()).strip("「」\"' ")
    return s[:limit]


def _clean_behavior_snippet(text: str, limit: int = 50) -> str:
    s = re.sub(r"\s+", " ", (text or "").strip())
    s = s.strip("。，,;；、：:「」\"' ")
    return s[:limit]


def _normalize_gender_label(raw: Any) -> str:
    val = str(raw or "").strip().lower()
    if val in {"女", "女性", "女生", "女声", "female", "f", "woman", "girl"}:
        return "女"
    if val in {"男", "男性", "男生", "男声", "male", "m", "man", "boy"}:
        return "男"
    return ""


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

        if getattr(self.llm, "is_live", False) and callable(getattr(self.llm, "chat_json", None)):
            try:
                existing_summary = [
                    {
                        "name": p.name,
                        "aliases": p.aliases[:4],
                        "role": "主角" if PersonRecord.normalized_role(p.role) == "protagonist" else "配角",
                        "gender": p.gender or "",
                        "age": p.age or "",
                        "identity": p.identity or p.identity_hint or "",
                        "traits": p.traits[:4],
                    }
                    for p in existing_persons
                ]
                excerpt = (narrative or "").strip()[:4000]
                user_prompt = (
                    f"主角：{prototype.name}（{prototype.gender or '未知'}，{prototype.age or ''}，{prototype.identity or ''}）\n"
                    f"已有登场人物档案：{existing_summary}\n"
                    f"本步玩家选择：{chosen_label or '开局'}\n"
                    f"本步完整叙事正文：\n{excerpt}\n\n"
                    "请仔细核对全文中真正出场并产生对白或直接互动的人物数量、姓名、称谓、性别、年龄、身份、性格特征与本步关键举动（严禁遗漏也严禁编造）：\n"
                    "【重要筛选规则】\n"
                    "1. 严禁把纯粹背景/环境描写里一笔带过、未与主角交互的路人写进 new_characters（例如“小卖部老板娘在里屋看电视”“隔壁邻居家空调外机滴水”“楼下有人喊孩子回家吃饭”属于环境描写，绝不入表）！\n"
                    "2. 严禁把「你」「我」「我们」「你们」「主角」作为配角写进 new_characters。\n"
                    "3. 凡是在正文里有说话、发消息、互动或核心剧情作用的配角（包括有真名的朋友如「江叙」，以及「你妈/妈妈/你爸/前同事」等亲属/关联人）必须全部列出，一个都不能漏。\n"
                    "4. 凡是正文里已经明确出现真实姓名的人物（例如正文称呼「江叙」），name **必须严格使用正文里的真实姓名**，严禁另起其他名字（如「苏晚」）；如果某配角已在「已有登场人物档案」中出现，需要补全其性别/年龄/性格特征或本步新举动时也可输出同名条目更新；仅当原文完全没起名只写了称谓（如「你妈/老板/前同事」）时，才为其起一个贴合年龄与性别的2~3字自然中文姓名。\n"
                    "5. aliases 只允许填写正文真实出现的称谓或昵称（如 [\"你妈\", \"妈\", \"妈妈\"]），严禁把「他」「她」「你」「我」「对方」等通用代词放进 aliases。\n"
                    "6. gender 必须根据称谓、她/他代词、亲属关系严格填写 \"女\" 或 \"男\"（确无任何线索才留空 \"\"）；traits 必须结合正文表现提炼 2~4 个性格特征词；behavior 必须写成10~28字精炼完整的动作/交互概括（严禁截取带半截标点或引号的正文碎片）。\n"
                    '严格输出 JSON：{"time_marker":"故事内时间点","timeline_summary":"15~38字时间线摘要",'
                    '"facts":["客观事实1","客观事实2"],"cause_effect":"因A故B的一句话因果",'
                    '"protagonist_behavior":"主角本步表现出的行动风格",'
                    '"new_characters":[{"name":"具体中文姓名","aliases":["原文称谓"],"role":"配角","gender":"女/男","age":"年龄或年龄段如18岁/45岁左右","identity":"身份职业或关系",'
                    '"relationship":"与主角关系","traits":["性格特征1","性格特征2"],"behavior":"本步精炼关键举动"}]}'
                )
                chat_fn = self.llm.chat_json
                chat_sig = inspect.signature(chat_fn)
                supports_varkw = any(p.kind == inspect.Parameter.VAR_KEYWORD for p in chat_sig.parameters.values())
                supports_thinking_flag = supports_varkw or "enable_thinking" in chat_sig.parameters
                supports_disable_flag = supports_varkw or "disable_thinking" in chat_sig.parameters
                call_kwargs: dict[str, Any] = {
                    "temperature": 0.1,
                    "max_tokens": (
                        1500
                        if (supports_thinking_flag or supports_disable_flag)
                        else 900
                    ),
                }
                if supports_thinking_flag:
                    call_kwargs["enable_thinking"] = False
                if supports_disable_flag:
                    call_kwargs["disable_thinking"] = True
                if supports_varkw or "prefer_providers" in chat_sig.parameters:
                    call_kwargs["prefer_providers"] = ("deepseek",)
                if supports_varkw or "read_timeout" in chat_sig.parameters:
                    call_kwargs["read_timeout"] = 35.0
                data = await chat_fn(
                    "你是《人生岔路口》的因果账本与人物档案总监。请严谨核对正文中真实出场人物的个数、真实姓名/称谓映射、性别、年龄、性格特征与关键行为，直接输出严格合法 JSON。",
                    user_prompt,
                    **call_kwargs,
                )
                if isinstance(data, dict):
                    facts = [
                        _clean_sentence(str(x), 75)
                        for x in (data.get("facts") or [])
                        if str(x).strip()
                    ][:3]
                    used_names = {prototype.name, *(p.name for p in existing_persons if p.name)}
                    existing_name_set = {p.name.strip() for p in existing_persons if (p.name or "").strip()}
                    narrative_text = narrative or ""
                    raw_chars: list[dict[str, Any]] = []
                    llm_has_char_list = isinstance(data.get("new_characters"), list)
                    for item in (data.get("new_characters") or []):
                        if not isinstance(item, dict):
                            continue
                        raw_name = str(item.get("name") or "").strip()
                        if (
                            not raw_name
                            or raw_name in _PROTAG_SELF_NAMES
                            or (prototype.name and raw_name == prototype.name.strip())
                        ):
                            continue
                        item_copy = dict(item)
                        aliases = list(
                            dict.fromkeys(
                                str(a).strip()
                                for a in (item_copy.get("aliases") or [])
                                if str(a).strip() and str(a).strip() not in _GENERIC_PRONOUN_ALIASES
                            )
                        )
                        if (
                            narrative_text
                            and raw_name not in narrative_text
                            and raw_name not in existing_name_set
                        ):
                            matched_real = next(
                                (
                                    al
                                    for al in aliases
                                    if is_likely_personal_name(al)
                                    and (not prototype.name or al != prototype.name.strip())
                                    and al in narrative_text
                                ),
                                None,
                            )
                            if matched_real:
                                raw_name = matched_real
                                aliases = [al for al in aliases if al != matched_real]
                                item_copy["name"] = matched_real
                        norm_gender = _normalize_gender_label(item_copy.get("gender"))
                        if not norm_gender:
                            norm_gender = _infer_char_gender_token(
                                " ".join(
                                    [
                                        raw_name,
                                        *aliases,
                                        str(item_copy.get("identity") or ""),
                                        str(item_copy.get("relationship") or ""),
                                    ]
                                )
                            )
                        if is_placeholder_character_name(raw_name):
                            hint = " ".join(
                                [
                                    norm_gender,
                                    raw_name,
                                    *aliases,
                                    str(item_copy.get("identity") or ""),
                                    str(item_copy.get("relationship") or ""),
                                ]
                            )
                            real_name = pick_character_name(
                                seed=f"{prototype.name}:{raw_name}",
                                gender_hint=hint,
                                existing_names=used_names,
                            )
                            used_names.add(real_name)
                            if raw_name not in aliases:
                                aliases.append(raw_name)
                            if not str(item_copy.get("identity") or "").strip():
                                item_copy["identity"] = raw_name
                            item_copy["name"] = real_name
                        else:
                            used_names.add(raw_name)
                        item_copy["aliases"] = aliases
                        item_copy["gender"] = norm_gender
                        item_copy["age"] = str(item_copy.get("age") or "").strip()[:16]
                        item_copy["traits"] = list(
                            dict.fromkeys(str(t).strip() for t in (item_copy.get("traits") or []) if str(t).strip())
                        )[:4]
                        clean_beh = _clean_behavior_snippet(str(item_copy.get("behavior") or ""), 60)
                        if clean_beh:
                            item_copy["behavior"] = clean_beh
                        else:
                            item_copy.pop("behavior", None)
                        raw_chars.append(item_copy)
                        if len(raw_chars) >= 6:
                            break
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
                        new_characters=raw_chars if llm_has_char_list else det_delta.new_characters,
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
                    "gender": _infer_char_gender_token(f"{cname} {ctx_window}"),
                    "identity": cname,
                    "relationship": "当前交涉对象",
                    "traits": traits,
                    "behavior": _clean_behavior_snippet(ctx_window, 50),
                }
            )

        seen_names = {prototype.name, *(p.name for p in existing_persons if p.name and not is_placeholder_character_name(p.name))}
        narr_text = narrative or ""
        for tokens, p_gender, p_identity, p_rel in _PARENT_INTERACTION_SPECS:
            hit_tok = next(
                (
                    tok
                    for tok in tokens
                    if re.search(rf"(?:^|[\n。！？…\s]){re.escape(tok)}(?:把|夹|拿|端|点|停|起身|走|递|问|说|叹)", narr_text)
                ),
                None,
            )
            if not hit_tok:
                continue
            existing_parent = next(
                (
                    p
                    for p in existing_persons
                    if any(tok in (p.name or "") or tok in (p.identity or "") or tok in (p.aliases or []) for tok in tokens)
                ),
                None,
            )
            assigned_parent = (
                existing_parent.name
                if existing_parent is not None
                else pick_character_name(
                    seed=f"{prototype.name}:{p_identity}",
                    gender_hint=f"{p_gender} {p_identity}",
                    existing_names=seen_names,
                )
            )
            seen_names.add(assigned_parent)
            p_idx = narr_text.find(hit_tok)
            p_ctx = narr_text[max(0, p_idx - 10) : min(len(narr_text), p_idx + 40)]
            new_characters.append(
                {
                    "name": assigned_parent,
                    "aliases": list(tokens),
                    "role": "配角" if existing_parent is None else "已有配角演化",
                    "gender": p_gender,
                    "identity": p_identity,
                    "relationship": p_rel,
                    "traits": [t for t in _TRAIT_KEYWORDS if t in p_ctx],
                    "behavior": _clean_behavior_snippet(p_ctx, 50),
                }
            )

        for keyword, role_label, relation in _ROLE_SPECS:
            idx = narr_text.find(keyword)
            if idx < 0:
                continue
            # 跳过纯环境/背景描写中一笔带过的“老板娘在里屋看电视 / 邻居家空调”等非互动路人
            sent_left = max(narr_text.rfind(sep, 0, idx) for sep in ("。", "\n", "！", "？")) + 1
            sent_right_cands = [narr_text.find(sep, idx) for sep in ("。", "\n", "！", "？") if narr_text.find(sep, idx) >= 0]
            sent_right = min(sent_right_cands) if sent_right_cands else len(narr_text)
            local_sent = narr_text[sent_left:sent_right].strip()
            if _BACKGROUND_NOISE_CTX_RE.search(local_sent):
                continue
            existing_match = next(
                (
                    p
                    for p in existing_persons
                    if p.name == role_label
                    or role_label in p.aliases
                    or keyword in p.aliases
                    or p.identity == keyword
                ),
                None,
            )
            if existing_match is not None:
                assigned_name = existing_match.name
                if is_placeholder_character_name(assigned_name):
                    assigned_name = pick_character_name(
                        seed=f"{prototype.name}:{role_label}",
                        gender_hint=f"{existing_match.gender} {keyword} {relation}",
                        existing_names=seen_names,
                    )
            else:
                if any(role_label in n for n in seen_names):
                    continue
                assigned_name = pick_character_name(
                    seed=f"{prototype.name}:{role_label}",
                    gender_hint=f"{keyword} {relation}",
                    existing_names=seen_names,
                )
            seen_names.add(assigned_name)
            ctx_window = narr_text[max(0, idx - 22) : min(len(narr_text), idx + 45)]
            traits = [t for t in _TRAIT_KEYWORDS if t in ctx_window]
            exists_already = existing_match is not None
            aliases = list(dict.fromkeys([role_label, keyword]))
            inferred_gender = _infer_char_gender_token(f"{existing_match.gender if existing_match else ''} {keyword} {relation} {ctx_window}")
            new_characters.append(
                {
                    "name": assigned_name,
                    "aliases": aliases,
                    "role": "配角" if not exists_already else "已有配角演化",
                    "gender": inferred_gender,
                    "identity": keyword,
                    "relationship": relation,
                    "traits": traits,
                    "behavior": _clean_behavior_snippet(ctx_window, 50),
                }
            )
            if len(new_characters) >= 4:
                break

        return LedgerDelta(
            time_marker=time_marker,
            timeline_summary=timeline_summary,
            facts=facts,
            cause_effect=cause_effect,
            added_tags=added_tags,
            removed_tags=removed_tags,
            protagonist_behavior=protag_behavior,
            new_characters=new_characters[:5],
        )
