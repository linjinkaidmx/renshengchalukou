"""续写与分支选项生成子 Agent（ContinuationWriterAgent）：

串联以下关键能力：
1. 根据当前 BranchPoint（之前发生了什么 / 背景是什么 / 什么情况下要做出这个选择）+ 原型 + 题材轴生成 3 个选项；
2. 每次输出选项前强制通过 StoryValidatorAgent（时间线与上下文逻辑校验闭环），冲突即重写/替换；
3. 根据读者选择续写 8~10 页正文直至下一个分支点（严格守住主人公原型不 OOC + 适配玩家偏离主干后的新因果）；
4. 走完全部分支点后生成 8~10 页因果收束大结局。
"""

from __future__ import annotations

import re
import time
import logging
from typing import Any
from uuid import uuid4

from app.modules.story.agents.compose import (
    _GENRE_ACTION_POOLS,
    _GENRE_HEURISTIC_SCENES,
    _TAG_BODY_OPEN,
    _TAG_PLAN_OPEN,
    _best_excerpt,
    _de_ai,
    completed_stream_pages,
    extract_stream_body,
    _parse_model_output,
    _split_pages,
    _to_second_person,
)
from app.modules.guide.prompts import GenrePack, build_system_prompt, select_genre, stage_guidance
from app.modules.story.models import Choice, Intent, SourceDigest, TensionType
from app.common.text_utils import (
    looks_like_planning_outline,
    normalize_narration_second_person,
    sanitize_story_prose,
)
from app.modules.story.agents.base import DynamicLLMAgent
from app.modules.story.agents.compose import _prefer_deepseek_kwargs, build_protagonist_gender_rule
from app.modules.story.agents.schemas import (
    BranchPoint,
    CandidateChoiceSpec,
    ContinuityContext,
    ProtagonistPrototype,
    RawPostItem,
    ValidationReport,
)
from app.modules.story.agents.validator import StoryValidatorAgent
from app.infrastructure.llm import LLMCallError, LLMGateway, normalize_narrative_paragraphs

_DYNAMIC_NEXT_BP_TRIGGERS: dict[str, list[tuple[str, str]]] = {
    "realistic": [
        ("核查过现实账单并迈出上一步后，对方突然发来一个附带苛刻期限的新条件", "时间期限和金钱缺口同时摆在面前，必须立刻给出态度"),
        ("原本指望的那条退路临时生变，一位熟人又意外抛出了另一个截然不同的方案", "两边的机会窗口明天上午就会关闭，你得当场二选一或另寻出路"),
    ],
    "romance": [
        ("那句试探落地之后，对方的态度比预想的更近半步，却又突然提起了一个现实顾虑", "聊天框亮着，对方在等你的明确回应，往前一步或退后一步在此刻分明"),
        ("一次意外的小插曲让两个人的距离突然拉近，但旧误会也在同时露出了角", "夜色已深，对方站在路灯下停住脚步看着你，现在是开口还是藏好心事的时刻"),
    ],
    "healing": [
        ("那件不起眼的小事过后，压在彼此中间多年的隔阂终于松了一点缝", "饭桌安静下来，对方低头盛汤没看你，这是很难得的开口时机"),
        ("收拾旧物时翻出了一件当年留下的小物件，电话刚好在这时响了起来", "留下多陪两天还是照原计划启程，取决于你此刻愿不愿意松口"),
    ],
    "angst": [
        ("上一步选择的代价比预想来得更快，眼下两边的诉求同时逼到了你手里", "手机屏幕接连震动，无论怎么选都要亏欠其中一方，时间只剩最后半小时"),
        ("对方没有催你，反而平静地说「你今天怎么选我都认」", "越是体谅越让你肩上的石头沉得挪不动，必须给出一个无法两全的回答"),
    ],
    "uplift": [
        ("你的上一步反击打乱了对方的阵脚，但对方转头就联系了另一拨人企图反扑", "对面敲着桌面等你妥协签字，你手里还攥着留好的另一份硬证据"),
        ("关键拍板人约你十分钟后单独碰头，另一边老对手又临时递来了妥协条件", "正面亮牌彻底掀桌，还是借力置换更大利益，就在这一步之间"),
    ],
    "suspense": [
        ("顺着刚才的行动追下去，你又拿到了一条跟此前证词对不上的关键时间线索", "走廊尽头的旧门锁扣动过，而刚提供线索的人突然失联，必须决定先查哪一头"),
        ("所有时间线差一点就能拼拢，唯独最关键的知情人正在收拾行李准备离开", "直接上去当面对质，还是暗中跟踪备份证据，时间已经不多"),
    ],
    "horror": [
        ("刚才那步之后屋里表面安静下来，但墙角传出的异响比刚才更近了一步", "楼道声控灯灭了，手机震出一声无署名提醒，你得决定下一个保命动作"),
        ("旧门框和老住户嘴里的只言片语隐约串成了一条规律，可天黑得比平时更快", "留在亮处死守规矩，还是趁夜色彻底沉下来前去查明源头，必须立刻拍板"),
    ],
    "fantasy": [
        ("规则响应了你的上一步选择，但代价清单上的数字比你预估的多跳了一格", "面前出现了用最后一次额度改写眼下困境的机会，代价却落到重要关系上"),
        ("另一位察觉异常的陌生人拦住了你，递来一张与你手里规律矛盾的记录单", "继续按原规则试探边界，还是绕开能力用普通办法破局，全看此刻判断"),
    ],
}

# 全局结构使命（主 Agent 按 BudgetPlan.structure_role_for_depth 派发，反转硬性 ≤2 次）
# 按题材分流：只有 suspense/horror 才走线索探案/惊悚异常模板；
# 言情/治愈/现实/虐心/逆袭/奇幻各自走符合题材本体的推进、转折与收束使命，防止把恋爱剧写成密室悬疑。
_SUSPENSE_STRUCTURE_PROMPTS: dict[str, str] = {
    "hook": (
        "\n【本章结构使命·开局强钩子】第一句直接落在事件、异常或反常对话上，"
        "严禁任何背景铺垫式开场（「那是个普通的下午」「认识三年了」式开头一律禁止）；"
        "前 100 字内必须出现至少一个让读者想往下看的钩子：反常细节、一句没说完的话、"
        "不该出现的东西、或与当前局面冲突的举动。\n"
    ),
    "build": (
        "\n【本章结构使命·蓄力】正常推进剧情：埋新伏笔或加深已有线索，"
        "让表象往读者预期的方向再压实一层，不要在本章强行翻案。\n"
    ),
    "twist": (
        "\n【本章结构使命·反转（全篇唯一一次中段反转）】本章必须完成一次反转："
        "必须回收【未回收伏笔】中的一根来支撑反转，禁止凭空翻案；"
        "翻的是『解读』不是『事实』——已确证事实不能推翻，但要给出让前文旧细节全部产生新含义的真相。"
        "写法：先让读者以为的方向再坐实一层，然后翻，翻完后旧细节要能重新读通。\n"
    ),
    "double_twist": (
        "\n【本章结构使命·结局二次反转】大结局章：先按读者预期的方向收出第一层真相，"
        "再翻出第二层更深的真相（同样必须能在前文伏笔中找到依据，已确证事实只能重新解读、不能推翻），"
        "最后落地到情感收束，不悬置。\n"
    ),
    "settle": (
        "\n【本章结构使命·收束】回收所有未回收伏笔，把当年抉择的因果写清楚，"
        "落地到情感结局；不再引入新反转、不开新线。\n"
    ),
}

_ROMANCE_STRUCTURE_PROMPTS: dict[str, str] = {
    "hook": (
        "\n【本章结构使命·关系强开场（言情）】第一句直接落在两人具体互动、交锋或带潜台词的对话上，"
        "严禁铺垫式开场；前 100 字内立住两人之间的拉扯感或心动火花（如狭路相逢、口是心非、被迫搭档、"
        "不经意的偏爱细节），禁止硬塞「贵重物品神秘失踪」「深夜黑影」「门缝纸条」等悬疑惊悚套路。\n"
    ),
    "build": (
        "\n【本章结构使命·推拉升温（言情）】围绕两人关系推进：每回合写实共同相处中的小摩擦、嘴硬软化、"
        "试探与现实顾虑（如旧误会、去向分歧、各自顾及的自尊），通过小动作与对话潜台词拉近或推开距离；"
        "严禁把剧情写成匿名威胁、跟踪潜伏、盗号或查案。\n"
    ),
    "twist": (
        "\n【本章结构使命·情感认知反转（全篇唯一一次中段反转）】本章必须完成一次「情感与认知层面」的反转："
        "必须回收【未回收伏笔】中的一根情感/日常细节，翻的是对「对方真正心意或当年某句话」的解读"
        "（例如看似挑刺实则托底、表面退让实则在意，或现实顾虑突然摊在台面上），绝不翻案既定事实，"
        "也不得靠黑手布局/悬疑诡计硬制造反转。\n"
    ),
    "double_twist": (
        "\n【本章结构使命·结局双重情感兑现】大结局章：先按眼前的顾虑与推拉拆解开第一层误会/心结，"
        "再翻出更深一层的双向奔赴或早就悄悄留好的温柔伏笔（必须有前文细节可循），"
        "最后落在两人面对面把话说透的真实相处画面或坦诚告别上，不靠悬疑把戏收尾。\n"
    ),
    "settle": (
        "\n【本章结构使命·情感收束】回收前文埋下的心动细节、约定或误会伏笔，写清一路试探与取舍"
        "如何让两人走到此刻的关系落点；落到具体日常互动与对话，不开悬疑新线。\n"
    ),
}

_NON_THRILLER_GROUP_PROMPTS: dict[str, dict[str, str]] = {
    "romance": _ROMANCE_STRUCTURE_PROMPTS,
    "healing": {
        "hook": (
            "\n【本章结构使命·日常温度切入（治愈）】直接落在一个有烟火气的生活动作或家常对话上，"
            "前 100 字通过一句没说透的关心、一件旧物或细微反常的情绪带出主角心结，不用悬疑恐吓。\n"
        ),
        "build": (
            "\n【本章结构使命·日常蓄力（治愈）】用一顿饭、一通电话、一起处理一件生活小事推进关系松动，"
            "让温柔与磕绊都落到普通人的动作细节里，避免悬疑阴谋套路。\n"
        ),
        "twist": (
            "\n【本章结构使命·理解反转（治愈）】回收一条前期埋下的生活伏笔，揭开某段长久误解或沉默背后的"
            "隐忍苦衷，让前文那些别扭或疏离一下子读出新的温度。\n"
        ),
        "double_twist": (
            "\n【本章结构使命·双向体谅收束（治愈）】大结局章：先解开表面一层隔阂，再带出前文伏笔里"
            "早已悄悄为对方留着的那份善意或等待，落地到平实而温暖的日常。\n"
        ),
        "settle": _SUSPENSE_STRUCTURE_PROMPTS["settle"],
    },
    "angst": {
        "hook": (
            "\n【本章结构使命·现实压强切入（虐心）】开场直击无法回避的情感拉扯或现实期限，"
            "前 100 字用具体两难处境和停顿动作抓住读者，靠情绪张力而非惊悚吓人。\n"
        ),
        "build": (
            "\n【本章结构使命·两难加压（虐心）】每一回合叠加一层彼此都有苦衷的现实限制或代价，"
            "同时留出微小善意缝隙，不要编造反派陷害或匿名跟踪。\n"
        ),
        "twist": (
            "\n【本章结构使命·代价反转（虐心）】回收一条前文伏笔，揭开对方退缩/强硬背后真正的不得已，"
            "或让之前以为能兼顾的退路彻底失效，迫使人物直面取舍。\n"
        ),
        "double_twist": (
            "\n【本章结构使命·双重余震收束（虐心）】大结局章：先呈现当前选择带来的直接结果，"
            "再翻出另一方当时未说出口的成全或隐忍代价（呼应前文伏笔），诚实落定。\n"
        ),
        "settle": _SUSPENSE_STRUCTURE_PROMPTS["settle"],
    },
    "uplift": {
        "hook": (
            "\n【本章结构使命·憋屈破局切入（逆袭）】开场直落不公平刁难、利益受损或对峙现场，"
            "前 100 字立住压迫感与手中暗藏底牌，立刻拉起反击期待。\n"
        ),
        "build": (
            "\n【本章结构使命·暗中蓄力（逆袭）】一边应对现实打压一边攒证据、找盟友、稳现金流，"
            "每个小进步都有现实逻辑支撑。\n"
        ),
        "twist": (
            "\n【本章结构使命·亮牌反转（逆袭）】回收前期埋下的底牌、单据或人脉伏笔，"
            "在对手以为胜券在握时完成一次有力反制或规则破局。\n"
        ),
        "double_twist": (
            "\n【本章结构使命·终局翻盘（逆袭）】大结局章：先破掉表面障碍，再兑现前文铺垫好的关键后手，"
            "完成彻底翻盘并交清这一路的真实代价。\n"
        ),
        "settle": _SUSPENSE_STRUCTURE_PROMPTS["settle"],
    },
    "fantasy": {
        "hook": (
            "\n【本章结构使命·规则异变切入（奇幻）】第一句直接落在普通困境被超现实规则打断的瞬间，"
            "前 100 字立住异常规则与使用诱惑。\n"
        ),
        "build": (
            "\n【本章结构使命·规则与代价推进（奇幻）】在真实生活细节里继续试探设定边界与累积代价，"
            "保持设定前后自洽。\n"
        ),
        "twist": (
            "\n【本章结构使命·规则真相反转（奇幻）】回收前期埋下的规则异常伏笔，揭示规则另一面或隐藏代价。\n"
        ),
        "double_twist": (
            "\n【本章结构使命·双层闭环收束（奇幻）】大结局章：先收表层危机，再揭示前文伏笔对应的规则终极因果，"
            "让超现实抉择稳稳落回主角真实人生。\n"
        ),
        "settle": _SUSPENSE_STRUCTURE_PROMPTS["settle"],
    },
    "realistic": {
        "hook": (
            "\n【本章结构使命·现实切面钩子（写实）】第一句直接落在具体的生活压力、对话僵局或突发决定上，"
            "严禁闲笔铺垫；前 100 字抛出必须面对的真实利益、时间或关系冲突，不靠离奇失踪或惊悚噱头。\n"
        ),
        "build": (
            "\n【本章结构使命·现实推进（写实）】围绕工作、钱、家庭或人际取舍往前推演，用具体数字、对话"
            "和真实约束累积压力，保持日常烟火气，不写侦探追凶戏码。\n"
        ),
        "twist": (
            "\n【本章结构使命·现实处境反转（写实）】本章必须完成一次基于【未回收伏笔】的反转："
            "翻的是『解读』与局势判断而不是已确证事实，写出出乎意料却合乎人情与现实利益的立场翻转，让前文细节显现新含义。\n"
        ),
        "double_twist": (
            "\n【本章结构使命·结局二次反转（写实）】大结局章：先交代当年选择最直接的现实结果，"
            "再呼应前文未回收伏笔翻出第二层人情或代价真相（只重新解读已确证事实、不推翻），最终落回具体日常生活画面。\n"
        ),
        "settle": _SUSPENSE_STRUCTURE_PROMPTS["settle"],
    },
}

_NON_THRILLER_GENRES = frozenset(_NON_THRILLER_GROUP_PROMPTS.keys())


def structure_prompt_block(role: str, *, genre_id: str = "realistic", tone: str = "") -> str:
    """按结构使命与题材返回章节写作指令；非悬疑/恐怖题材走各自对应的叙事节拍。"""
    norm_genre = (genre_id or "realistic").strip().lower()
    if norm_genre in ("suspense", "horror"):
        return _SUSPENSE_STRUCTURE_PROMPTS.get(role, _SUSPENSE_STRUCTURE_PROMPTS["build"])
    # 若基调/补充描述明确走悬疑，仅在不属于纯感情/治愈基调时允许略增悬念，否则严格走本题材模板
    group = _NON_THRILLER_GROUP_PROMPTS.get(norm_genre, _NON_THRILLER_GROUP_PROMPTS["realistic"])
    base = group.get(role, group["build"])
    if tone and norm_genre == "romance" and any(w in tone for w in ("欢喜冤家", "甜", "暗恋", "破镜")):
        base += f"（当前指定风味为「{tone}」，请把对话拌嘴、心理落差与情感拉扯写足。）\n"
    return base


def _genre_discipline_guard(pack: GenrePack, tone: str = "") -> str:
    """非悬疑/恐怖题材的防偏航纪律：阻止模型惯性滑向密室查案/跟踪恐吓。"""
    if pack.genre_id not in _NON_THRILLER_GENRES:
        return ""
    flavor = f"（风味：{tone}）" if tone else ""
    return (
        f"\n【题材纪律铁律（当前题材：{pack.label}{flavor}）】"
        "剧情冲突必须紧扣本题材的情感、人际与现实抉择本身；严禁自发编造匿名威胁纸条、"
        "盗号冒充发消息、门把手放头发测闯入、深夜黑影潜伏跟踪、翻查登记簿查案等悬疑惊悚套路，"
        "也不要用「故意设局考验对方」把温柔/欢喜关系写成猜疑刑侦剧。\n"
    )


class ContinuationWriterAgent(DynamicLLMAgent):
    """分支选项生成 + 续写至下一分支点 + 逻辑校验集成 Agent。"""

    role_name = "ContinuationWriterAgent"

    def __init__(
        self,
        llm: LLMGateway | None = None,
        validator: StoryValidatorAgent | None = None,
    ) -> None:
        super().__init__(llm)
        self.validator = validator or StoryValidatorAgent(llm)

    @staticmethod
    def _build_heuristic_choices(
        *,
        branch_point: BranchPoint,
        intent: Intent,
        pack: GenrePack,
        step_index: int,
    ) -> list[CandidateChoiceSpec]:
        genre_pool = _GENRE_ACTION_POOLS.get(pack.genre_id, _GENRE_ACTION_POOLS["realistic"])
        tensions: tuple[TensionType, ...] = ("bold", "steady", "twist")
        specs: list[CandidateChoiceSpec] = []
        for idx, tension in enumerate(tensions):
            pool = genre_pool.get(tension) or _GENRE_ACTION_POOLS["realistic"][tension]
            label = pool[(step_index + idx) % len(pool)]
            axis = pack.choice_axes[idx] if idx < len(pack.choice_axes) else None
            hint = axis.desc if axis else "顺着该方向推进剧情"
            specs.append(
                CandidateChoiceSpec(
                    choice_id=f"c{idx + 1}",
                    label=label,
                    hint=hint[:28],
                    tension=tension,
                )
            )
        return specs

    async def _generate_raw_choices_via_llm(
        self,
        *,
        branch_point: BranchPoint,
        prototype: ProtagonistPrototype,
        intent: Intent,
        pack: GenrePack,
        context: ContinuityContext,
        conflict_feedback: str = "",
    ) -> list[CandidateChoiceSpec]:
        axes_desc = "\n".join(
            f"- {ax.tension} ({ax.name}): {ax.desc}" for ax in pack.choice_axes
        )
        history_summary = "\n".join(
            f"- 第{ev.step_index}步选了「{ev.chosen_action}」" for ev in context.past_events[-6:]
        ) or "（刚到达第 1 个分支点）"
        fb_block = f"\n【严重警告：上轮选项触发了时间线/逻辑冲突，请务必规避】：\n{conflict_feedback}\n" if conflict_feedback else ""
        genre_guard = (
            f"当前故事题材是「{pack.label}」，选项必须推动人物关系或现实核心矛盾，严禁出现查案跟踪、盗号、匿名威胁纸条等悬疑惊悚套路；\n"
            if pack.genre_id in _NON_THRILLER_GENRES
            else ""
        )
        user_prompt = (
            f"主题：{intent.theme}｜题材：{pack.label}\n"
            f"主角原型：{prototype.name}（{prototype.gender}，{prototype.age}，{prototype.identity}），性格：{'、'.join(prototype.personality_traits)}\n"
            f"OOC 红线：{prototype.ooc_redlines}\n"
            f"已经发生的故事轨迹：\n{history_summary}\n"
            f"刚发生的关键正文末尾：\n{context.current_narrative[-480:]}\n\n"
            f"=== 当前分支点三要素 ===\n"
            f"- 之前发生了什么：{branch_point.what_happened_before}\n"
            f"- 背景是什么：{branch_point.background}\n"
            f"- 什么情况下做出选择：{branch_point.decision_trigger}\n"
            f"{fb_block}\n"
            f"请生成 2 到 3 个紧贴此刻处境、互不雷同且完全符合前文时间线逻辑的选择："
            f"此刻若只有一个明显分岔就给 2 个，有多个方向就给 3 个，由你按剧情决定。可选张力轴：\n{axes_desc}\n"
            f"{genre_guard}"
            "要求：每条 label 12~28 字，以具体动作动词开头，绝不剧透结局，绝不重复前文已经发生过的动作，绝不违背主角性格。\n"
            '严格输出 JSON：{"choices":[{"choice_id":"c1","tension":"bold","label":"...","hint":"8~18字后果暗示"},{"choice_id":"c2","tension":"steady","label":"...","hint":"..."}]}（需要第 3 个时再加 c3）'
        )
        data = await self.llm.chat_json(
            "你是《人生岔路口》的分支抉择设计师，生成的选项必须严谨衔接前文时间线且贴合主角人设。",
            user_prompt,
            temperature=0.55,
            max_tokens=700,
            **_prefer_deepseek_kwargs(self.llm.chat_json),
        )
        if not isinstance(data, dict) or not isinstance(data.get("choices"), list):
            return []
        specs: list[CandidateChoiceSpec] = []
        tensions: tuple[TensionType, ...] = ("bold", "steady", "twist")
        for idx, item in enumerate(data["choices"][:3]):
            if not isinstance(item, dict) or not str(item.get("label") or "").strip():
                continue
            raw_t = str(item.get("tension") or tensions[idx])
            t: TensionType = raw_t if raw_t in ("bold", "steady", "twist") else tensions[idx]  # type: ignore[assignment]
            specs.append(
                CandidateChoiceSpec(
                    choice_id=f"c{len(specs) + 1}",
                    label=str(item["label"]).strip()[:34],
                    hint=str(item.get("hint") or "").strip()[:24],
                    tension=t,
                )
            )
        return specs

    async def generate_validated_choices(
        self,
        *,
        branch_point: BranchPoint,
        prototype: ProtagonistPrototype,
        intent: Intent,
        context: ContinuityContext,
        step_index: int,
    ) -> tuple[list[Choice], ValidationReport]:
        """生成 3 个选项并强制经过 StoryValidatorAgent 时间线与上下文逻辑校验闭环。"""
        pack = select_genre(intent)
        if self.llm.strict_required:
            self.llm.ensure_live()
            specs = await self._generate_raw_choices_via_llm(
                branch_point=branch_point,
                prototype=prototype,
                intent=intent,
                pack=pack,
                context=context,
            )
            if len(specs) < 2:
                raise LLMCallError("ContinuationWriterAgent 未能从 LLM 生成足够 2 个分支选项")
        else:
            specs = self._build_heuristic_choices(
                branch_point=branch_point,
                intent=intent,
                pack=pack,
                step_index=step_index,
            )

        async def _rewrite_on_conflict(
            report: ValidationReport, current_specs: list[CandidateChoiceSpec]
        ) -> list[CandidateChoiceSpec]:
            if not self.llm.strict_required:
                return current_specs
            fb = "\n".join(
                f"- 选项「{i.choice_label}」冲突({i.conflict_type})：证据={i.evidence_from_story} | 原因={i.reason}"
                for i in report.issues
                if i.severity == "critical"
            )
            regenerated = await self._generate_raw_choices_via_llm(
                branch_point=branch_point,
                prototype=prototype,
                intent=intent,
                pack=pack,
                context=context,
                conflict_feedback=fb,
            )
            if len(regenerated) == len(current_specs):
                bad_ids = {i.choice_id for i in report.issues if i.severity == "critical"}
                merged: list[CandidateChoiceSpec] = []
                for idx, old in enumerate(current_specs):
                    merged.append(regenerated[idx] if old.choice_id in bad_ids else old)
                return merged
            return current_specs

        clean_specs, val_report = await self.validator.audit_and_repair_choices(
            context,
            specs,
            rewrite_callback=_rewrite_on_conflict if self.llm.strict_required else None,
            max_rounds=2,
        )
        choices = [
            Choice(
                choice_id=s.choice_id,
                label=s.label,
                hint=s.hint,
                tension=s.tension,
                search_hint=f"{s.label} 真实经历",
                source_id=prototype.source_post_id,
            )
            for s in clean_specs
        ]
        return choices, val_report

    async def _stream_chapter(
        self, system: str, prompt: str, pack: GenrePack,
        pages_range: tuple[int, int], page_chars: tuple[int, int],
        max_tokens: int, draft: dict[str, Any] | None,
    ) -> tuple[list[str], str]:
        work = draft if draft is not None else {}
        if work.get("body_complete"):
            pages = list(work["pages"])
            return pages, "\n\n".join(pages)
        prefix = list(work.get("pages") or [])
        plan = str(work.get("plan") or "")
        base_system = system + (
            "\n【人称与人物账本铁律】引号外叙述、心理、动作描写必须 100% 使用第二人称「你」「你的」「你们」，"
            "严禁在引号外漏出第一人称「我」「我的」或用第三人称称呼主角；"
            "凡与「你」对话或互动的已知人物，必须严格沿用人物账本中登记的唯一姓名，严禁中途改名，"
            "严禁照抄参考素材里的原帖人名。"
        )
        base_prompt = prompt
        planned_system = base_system + (
            "\n允许使用 <<<PLAN>>> 与 <<<BODY>>> 私有规划标记；<<<BODY>>> 仅在规划结束、正文开始前出现一次，"
            "严禁在正文末尾重复或闭合 <<<BODY>>>；正文仍按原有完整分页、篇幅及逻辑要求生成。若是结局，计划因果收束而不是新选项。"
        )
        if prefix:
            prefix_tail = (
                "\n【已完成、不可改写的正文】\n" + "\n---PAGE---\n".join(prefix)
                + "\n【已定计划】" + plan
                + f"\n从最后一页之后继续，只写余下约 {max(1, pages_range[0]-len(prefix))}"
                  f"~{max(1, pages_range[1]-len(prefix))} 页，绝对不要重复已完成正文，沿用原计划。"
            )
            planned_prompt = base_prompt + prefix_tail
            retry_prefix_prompt = base_prompt + (
                "\n【已完成、不可改写的正文】\n" + "\n---PAGE---\n".join(prefix)
                + f"\n从最后一页之后继续，只写余下约 {max(1, pages_range[0]-len(prefix))}"
                  f"~{max(1, pages_range[1]-len(prefix))} 页，绝对不要重复已完成正文。"
            )
        else:
            planned_prompt = base_prompt + (
                "\n先用 <<<PLAN>>> 开始输出简洁的私有章节计划：事件因果、关键线索/伏笔、"
                "最终悬停点及三条可行抉择；再输出一次 <<<BODY>>>，随后只写面向玩家的正文（严禁在文末重复输出 <<<BODY>>>），"
                "各完整页以 ---PAGE--- 分隔。计划不要出现在正文。"
            )
            retry_prefix_prompt = base_prompt
        work["stage"] = "writing"
        started = time.perf_counter()
        stream = getattr(self.llm, "stream_text", None)
        logger = logging.getLogger(__name__)
        pages: list[str] = []
        retry_reason = ""
        for attempt in range(2):
            if attempt == 0:
                cur_system = planned_system
                cur_prompt = planned_prompt
            else:
                work["pages"] = list(prefix)
                if retry_reason in ("short", "empty"):
                    cur_system = base_system + (
                        f"\n\n【重要纠偏】必须完整写出 {pages_range[0]}~{pages_range[1]} 页小说正文，"
                        "并以 ---PAGE--- 分页，严禁过短、留空或只写标题/计划。"
                        "严禁输出任何尖括号标记、选项分隔符、旁白分隔符或 Markdown # 标题。"
                    )
                    cur_prompt = retry_prefix_prompt + (
                        f"\n\n【重要纠偏】上一轮未输出有效完整正文。"
                        f"请直接从第二人称故事正文第一句开始续写 {pages_range[0]}~{pages_range[1]} 页（每页 {page_chars[0]}~{page_chars[1]} 字），"
                        "用 ---PAGE--- 分隔；严禁输出任何尖括号规划标记、选项列表、创作大纲或 # 标题！"
                    )
                else:
                    cur_system = base_system + (
                        "\n\n【重要纠偏】严禁输出创作方案、章节定位、大纲分析、Markdown标题（#）、写作思考过程，"
                        "以及任何尖括号规划标记、选项或旁白分隔符。"
                    )
                    cur_prompt = retry_prefix_prompt + (
                        "\n\n【重要纠偏】上一轮输出了非正文的策划/思考文本或未闭合标记。"
                        "请直接从第二人称故事正文第一句开始续写，用 ---PAGE--- 分页，"
                        "严禁输出任何尖括号标记、# 标题或大纲列表！"
                    )
            raw = ""
            first_token = False
            aborted_outline = False
            released = False
            if stream is None:
                # Compatibility for injected legacy/mock gateways, not a live-path fallback.
                raw = await self.llm.chat_text(
                    cur_system, cur_prompt, temperature=pack.temperature, max_tokens=max_tokens,
                    disable_thinking=True,
                    **_prefer_deepseek_kwargs(self.llm.chat_text),
                ) or ""
            else:
                async for chunk in stream(
                    cur_system, cur_prompt, temperature=pack.temperature, max_tokens=max_tokens,
                    disable_thinking=True, require_complete=True,
                    **_prefer_deepseek_kwargs(stream),
                ):
                    if not chunk:
                        continue
                    if not first_token:
                        first_token = True
                        work["ttft_ms"] = (time.perf_counter() - started) * 1000
                    raw += chunk
                    plan_m = _TAG_PLAN_OPEN.search(raw)
                    body_m = _TAG_BODY_OPEN.search(raw)
                    if plan_m and body_m and body_m.start() > plan_m.end():
                        work["plan"] = raw[plan_m.end():body_m.start()].strip()
                    body_so_far = extract_stream_body(raw) if (plan_m or body_m) else raw
                    in_private_plan = bool(plan_m and not body_m)
                    if not released:
                        if not in_private_plan and looks_like_planning_outline(body_so_far):
                            aborted_outline = True
                            retry_reason = "outline"
                            break
                        if not in_private_plan and (
                            len(body_so_far) >= 180 or "---PAGE---" in body_so_far or bool(body_m)
                        ):
                            released = True
                        else:
                            continue
                    new_pages = [
                        normalize_narration_second_person(p)
                        for p in completed_stream_pages(raw, pack, max(1, pages_range[1] - len(prefix)))
                    ]
                    if new_pages:
                        work["pages"] = [*prefix, *new_pages]
                        work.setdefault("first_page_ms", (time.perf_counter() - started) * 1000)

            def _log_diag(reason: str, cand: str = "", p_pages: list[str] | None = None) -> None:
                p_cnt = len(p_pages) if p_pages is not None else 0
                p_chars = sum(len(p) for p in p_pages) if p_pages else 0
                logger.warning(
                    "continuation_agent %s attempt=%d raw_len=%d clean_len=%d parsed_pages=%d parsed_chars=%d "
                    "markers(plan=%d,body=%d,page=%d,choices=%d,kanshan=%d) head=%r tail=%r",
                    reason, attempt, len(raw), len(cand), p_cnt, p_chars,
                    len(_TAG_PLAN_OPEN.findall(raw)), len(_TAG_BODY_OPEN.findall(raw)),
                    raw.count("---PAGE---"), raw.count("CHOICES"), raw.count("KANSHAN"),
                    raw[:120], raw[-120:] if len(raw) > 120 else "",
                )

            if aborted_outline:
                _log_diag("detected planning outline in stream head; retrying cleanly")
                work["pages"] = list(prefix)
                continue
            if _TAG_PLAN_OPEN.search(raw) and not _TAG_BODY_OPEN.search(raw):
                _log_diag("incomplete plan without body marker")
                if attempt == 0:
                    retry_reason = "incomplete_plan"
                    work["pages"] = list(prefix)
                    continue
                raise LLMCallError("章节规划未完成，未获得有效正文")

            candidate_body = extract_stream_body(raw)
            if looks_like_planning_outline(candidate_body):
                _log_diag("output looked like planning outline", candidate_body)
                if attempt == 0:
                    retry_reason = "outline"
                    work["pages"] = list(prefix)
                    continue
                raise LLMCallError("续写模型返回了创作大纲而非故事正文，未提交无效内容")

            clean_candidate = sanitize_story_prose(candidate_body)
            explicit = "---PAGE---" in clean_candidate
            if explicit:
                parsed_pages = [
                    normalize_narration_second_person(p)
                    for p in completed_stream_pages(
                        clean_candidate, pack, max(1, pages_range[1] - len(prefix)), final=True
                    )
                ]
            else:
                parsed_pages, _, _ = _parse_model_output(
                    clean_candidate, pack=pack,
                    pages_range=(max(1, pages_range[0] - len(prefix)), max(1, pages_range[1] - len(prefix))),
                    page_chars=page_chars,
                )
                parsed_pages = [normalize_narration_second_person(p) for p in parsed_pages]
            parsed_pages = [p for p in parsed_pages if p.strip()]
            parsed_chars = sum(len(p) for p in parsed_pages)

            if not parsed_pages:
                _log_diag("parsed pages empty", clean_candidate, parsed_pages)
                if attempt == 0:
                    retry_reason = "empty"
                    work["pages"] = list(prefix)
                    continue
                if not prefix:
                    raise LLMCallError("续写正文为空")
                raise LLMCallError("ContinuationWriterAgent 未获取有效完整正文")

            min_chars = 30 if prefix else (80 if explicit and len(parsed_pages) >= 2 else 160)
            if parsed_chars < min_chars:
                _log_diag("parsed pages too short", clean_candidate, parsed_pages)
                if attempt == 0:
                    retry_reason = "short"
                    work["pages"] = list(prefix)
                    continue
                raise LLMCallError("ContinuationWriterAgent 未获取有效完整正文")

            if (
                attempt == 0
                and not prefix
                and getattr(self.llm, "strict_required", False)
                and not explicit
                and parsed_chars < 220
            ):
                _log_diag("output too short/unpaged", clean_candidate, parsed_pages)
                retry_reason = "short"
                work["pages"] = list(prefix)
                continue

            pages = [*prefix, *parsed_pages]
            break
        else:
            raise LLMCallError("续写模型连续返回创作大纲而非故事正文，未提交无效内容")

        if not pages:
            raise LLMCallError("续写正文为空")
        work["pages"] = pages
        work["body_complete"] = True
        work["writing_ms"] = (time.perf_counter() - started) * 1000
        work["stage"] = "validating_choices"
        logger.info(
            "narrative_stream ttft_ms=%s first_page_ms=%s writing_ms=%.1f pages=%s",
            work.get("ttft_ms"), work.get("first_page_ms"), work["writing_ms"], len(pages),
        )
        return pages, "\n\n".join(pages)

    async def continue_to_next_branch(
        self,
        *,
        chosen_label: str,
        current_branch_point: BranchPoint | None,
        next_planned_bp: BranchPoint | None,
        prototype: ProtagonistPrototype,
        intent: Intent,
        context_before: ContinuityContext,
        step_index: int,
        total_rounds: int,
        pages_per_node: tuple[int, int] = (5, 6),
        page_chars: tuple[int, int] = (150, 220),
        branch_material: RawPostItem | None = None,
        extra_materials: list[RawPostItem] | None = None,
        source_digest: SourceDigest | None = None,
        is_custom_choice: bool = False,
        continuity_guard_note: str = "",
        gap: Any | None = None,
        foreshadow_slice: dict[str, list[str]] | None = None,
        structure_role: str = "build",
        draft: dict[str, Any] | None = None,
    ) -> tuple[list[str], str, BranchPoint, list[Choice], ValidationReport]:
        """根据玩家选择续写 8~10 页正文直至下一分支点，并产出经过逻辑校验的新 3 个选项。"""
        pack = select_genre(intent)
        lo, hi = pages_per_node

        if self.llm.strict_required:
            self.llm.ensure_live()
            system = build_system_prompt(
                pack,
                "step",
                pages=pages_per_node,
                page_chars=page_chars,
                include_choices=False,
                writing_style=str(getattr(intent, "writing_style", "") or ""),
            )
            pacing = stage_guidance(pack, self._stage_kind(step_index, total_rounds), step_index, total_rounds)
            plan_hint = (
                f"原主干后续参考节点（若与玩家新选择无冲突可顺势融入，若已冲突则以玩家选择为准自然转向）：\n"
                f"{next_planned_bp.segment_text[:450]}"
                if next_planned_bp
                else "当前已进入玩家自主推动的新支线，请严格顺着玩家刚做的选择继续写。"
            )
            if source_digest is not None:
                # 拼接 Agent 消费搜索 Agent 的拆分稿：只喂大纲/人物/因果/可改写点与少量原文锚点，不喂整篇原文。
                anchor_text = "；".join(
                    f"第{a.paragraph_index}段：{a.quote[:80]}"
                    for a in source_digest.quote_anchors[:4] if a.quote
                )
                title = branch_material.title if branch_material is not None else "真实经历"
                material_block = (
                    f"\n【本分支真实原帖的拆分稿（据此融入主角原型「{prototype.name}」续写，不要照抄原文）】：\n"
                    f"来源：《{title}》\n"
                    f"【梗概】{source_digest.summary}\n"
                    f"【段落大纲】{source_digest.outline}\n"
                    f"【人物】{source_digest.characters}\n"
                    f"【时间线与因果】{source_digest.timeline}\n"
                    f"【可改写素材点】{source_digest.rewrite_points}\n"
                    + (f"【可引用原文细节】{anchor_text}\n" if anchor_text else "")
                )
            elif branch_material is not None:
                material_block = (
                    f"\n【动态补充检索到的真实知乎原帖素材（请将核心细节以第二人称与主角原型「{prototype.name}」自然融合，不要照抄第一人称「我」）】：\n"
                    f"标题：《{branch_material.title}》（作者：{branch_material.author_name or '匿名'}）\n"
                    f"正文参考：{branch_material.content_text[:1100]}\n"
                )
            else:
                material_block = "\n【动态检索结果】：未找到高匹配新原帖，请直接以续写 Agent 结合原型与因果账本推演下段剧情。\n"
            # 为什么要拼补充素材：每章原来只喂 1 篇原帖，真实细节太稀；第二篇经过
            # 与主帖同样的适配判定才放进来，因此不会把跑题内容硬塞给写手。
            if extra_materials:
                extra_lines = "\n".join(
                    f"《{(p.title or '真实经历').strip()[:30]}》："
                    f"{(p.content_text or '')[:420].replace(chr(13), ' ').replace(chr(10), ' ')}"
                    for p in extra_materials[:2]
                    if (p.content_text or "").strip()
                )
                if extra_lines:
                    material_block += (
                        "\n【同主题补充原帖（同样只取细节，不要照抄原文）】：\n" + extra_lines + "\n"
                    )
            guard_block = (
                f"\n【时间线与防吃书红线提醒】：{continuity_guard_note}\n"
                if continuity_guard_note
                else ""
            )
            history_lines = "\n".join(
                f"- 第{e.step_index}步「{e.chosen_action}」：{e.narrative_excerpt[:100]}"
                for e in context_before.past_events[-5:]
            ) or "开局刚做第一个选择"
            facts_line = "；".join(context_before.established_facts[-12:]) or "暂无"
            # 衔接禁令（吸收旧链路）：只给停在哪，严禁复述场景天气道具动作，不许"你想起"倒叙
            continuity_ban = (
                "\n【衔接铁律】上一段只给『停在哪』：换新时间点、新事、新对话往前推；"
                "严禁把已写过的场景/天气/道具/动作重描一遍，严禁用『你想起』把镜头倒回往事。"
                "伏笔要有因果铺垫，后期回收必须呼应前期埋下的东西。\n"
            )
            gap_block = (
                f"\n【本分支缺口（主 Agent 读故事后判定，供检索与续写参考）】{gap.missing}\n"
                if gap is not None and getattr(gap, "missing", "")
                else ""
            )
            fs = foreshadow_slice or {}
            fs_open = "；".join((fs.get("open") or [])[:6])
            fs_block = (
                f"\n【未回收伏笔（本章择机呼应/回收）】{fs_open}\n"
                if fs_open else ""
            )
            structure_block = structure_prompt_block(
                structure_role, genre_id=pack.genre_id, tone=intent.tone
            )
            discipline_block = _genre_discipline_guard(pack, intent.tone)
            gender_rule = build_protagonist_gender_rule(intent, gender_override=prototype.gender)
            gender_block = f"{gender_rule}\n" if gender_rule else ""
            user_prompt = (
                f"固定主角原型（全程严禁 OOC）：{prototype.name}，{prototype.gender}，{prototype.age}，{prototype.identity}\n"
                f"{gender_block}"
                f"性格特征：{'、'.join(prototype.personality_traits)}｜决策风格：{prototype.decision_style}\n"
                f"OOC 红线：{prototype.ooc_redlines}\n"
                f"{pacing}\n"
                f"已发生时间线：\n{history_lines}\n"
                f"已确证事实：{facts_line}\n"
                f"{fs_block}"
                f"{gap_block}"
                f"{structure_block}"
                f"{discipline_block}"
                f"上一段停在：{context_before.current_narrative[-360:]}\n"
                f"{continuity_ban}"
                f"【玩家刚刚{'自由输入自定义' if is_custom_choice else '真实做出的'}选择】：{chosen_label}\n"
                f"{guard_block}"
                f"{material_block}"
                f"{plan_hint}\n\n"
                f"写 {lo}~{hi} 页，每页严格控制在 {page_chars[1]} 字以内（硬性上限，超过即违规；目标 {page_chars[0]}~{page_chars[1]} 字，一到两个自然段，宁可多分一页），"
                "先写出玩家选择后的直接行动与真实代价，再推向下一个必须拍板的岔路口并悬停，禁止提前替主角做下一步决定。"
                "以 `---PAGE---` 分页。"
            )
            pages, narrative = await self._stream_chapter(
                system, user_prompt, pack, pages_per_node, page_chars,
                16384,  # 正文顶拉满模型级上限：反转章任务重，防止写满旧顶(4K)被截断拒收
                draft,
            )
            drifted, drift_hits = self.validator.check_narrative_genre_drift(
                narrative, genre_id=pack.genre_id, theme=intent.theme
            )
            if drifted and not (draft or {}).get("drift_retried"):
                logging.getLogger(__name__).warning(
                    "narrative_genre_drift_detected genre=%s hits=%s -> rewriting chapter",
                    pack.genre_id,
                    drift_hits,
                )
                if draft is not None:
                    draft["drift_retried"] = True
                corrective_prompt = (
                    user_prompt
                    + f"\n\n【严重偏航纠偏】上一稿误入了「{'、'.join(drift_hits)}」等悬疑惊悚套路，"
                      f"已严重偏离当前「{pack.label}」题材！请彻底删掉匿名纸条、跟踪潜伏、盗号消息或侦探查案桥段，"
                      "围绕主角人设与真实情感/现实生活矛盾重写这一章，仍严格按 `---PAGE---` 分页。\n"
                )
                pages, narrative = await self._stream_chapter(
                    system, corrective_prompt, pack, pages_per_node, page_chars,
                    16384, {"drift_retried": True},
                )
        else:
            pages, narrative = self._heuristic_continue_pages(
                chosen_label=chosen_label,
                next_planned_bp=next_planned_bp,
                prototype=prototype,
                intent=intent,
                pack=pack,
                step_index=step_index,
                pages_per_node=pages_per_node,
                page_chars=page_chars,
                branch_material=branch_material,
                continuity_guard_note=continuity_guard_note,
            )

        if draft is not None:
            draft["pages"] = pages
            draft["body_complete"] = True
            draft["stage"] = "validating_choices"
        choices_started = time.perf_counter()
        # 生成下一分支点的结构化三要素（若无预设或玩家选了偏离主干的路线则动态演化）
        next_bp = await self._build_next_branch_point(
            chosen_label=chosen_label,
            just_written_narrative=narrative,
            next_planned_bp=next_planned_bp,
            prototype=prototype,
            intent=intent,
            pack=pack,
            step_index=step_index,
        )

        # 更新上下文后立即生成并强制校验即将给出的 3 个选项
        updated_context = context_before.model_copy(
            update={
                "step_index": step_index + 1,
                "past_choices": [*context_before.past_choices, chosen_label],
                "current_narrative": narrative,
            }
        )
        choices, val_report = await self.generate_validated_choices(
            branch_point=next_bp,
            prototype=prototype,
            intent=intent,
            context=updated_context,
            step_index=step_index + 1,
        )
        if draft is not None:
            draft["choices_ms"] = (time.perf_counter() - choices_started) * 1000
            draft["stage"] = "ledger"
        return pages, narrative, next_bp, choices, val_report

    async def write_final_ending(
        self,
        *,
        chosen_label: str,
        prototype: ProtagonistPrototype,
        intent: Intent,
        context_before: ContinuityContext,
        pages_per_node: tuple[int, int] = (5, 6),
        page_chars: tuple[int, int] = (150, 220),
        foreshadow_slice: dict[str, list[str]] | None = None,
        structure_role: str = "settle",
        draft: dict[str, Any] | None = None,
    ) -> tuple[list[str], str]:
        """走完全部分支点后，写出因果收束大结局。"""
        pack = select_genre(intent)
        if self.llm.strict_required:
            self.llm.ensure_live()
            system = build_system_prompt(
                pack,
                "ending",
                pages=pages_per_node,
                page_chars=page_chars,
                include_choices=False,
                writing_style=str(getattr(intent, "writing_style", "") or ""),
            )
            trail = "\n".join(
                f"- 第{e.step_index}步 选择「{e.chosen_action}」：{e.narrative_excerpt[:100]}"
                for e in context_before.past_events
            )
            fs = foreshadow_slice or {}
            fs_open = "；".join((fs.get("open") or [])[:8])
            fs_block = (
                f"\n【必须回收的伏笔（结局前逐一交代，不许留悬案）】{fs_open}\n"
                if fs_open else ""
            )
            facts_line = "；".join(context_before.established_facts[-12:]) or "暂无"
            gender_rule = build_protagonist_gender_rule(intent, gender_override=prototype.gender)
            gender_block = f"{gender_rule}\n" if gender_rule else ""
            user_prompt = (
                f"固定主角：{prototype.name}，{prototype.gender}，{prototype.age}，{prototype.identity}\n"
                f"{gender_block}"
                f"主题：{intent.theme}｜题材：{pack.label}\n"
                f"一路走过的全部真实选择：\n{trail}\n"
                f"已确证事实（结局只能重新解读，不能推翻）：{facts_line}\n"
                f"{fs_block}"
                f"- 最终决定：{chosen_label}\n\n"
                f"写 {pages_per_node[0]}~{pages_per_node[1]} 页因果大结局（每页严格控制在 {page_chars[1]} 字以内，超过即违规；完整自然段优先），写清当年那些抉择如何把主角带到今天，"
                "以 `---PAGE---` 分页。"
                + structure_prompt_block(structure_role, genre_id=pack.genre_id, tone=intent.tone)
                + _genre_discipline_guard(pack, intent.tone)
            )
            return await self._stream_chapter(
                system, user_prompt, pack, pages_per_node, page_chars,
                16384,  # 同上：结局章也拉满，收束+伏笔回收余量充足
                draft,
            )

        cfg = _GENRE_HEURISTIC_SCENES.get(pack.genre_id, _GENRE_HEURISTIC_SCENES["realistic"])
        raw_pages = [p.format(name=prototype.name) for p in cfg["ending_pages"]]
        chosen_trail = "、".join(f"「{c}」" for c in [*context_before.past_choices[-3:], chosen_label] if c)
        raw_pages[1] = f"你一路做出{chosen_trail or '自己的取舍'}后，{raw_pages[1]}"
        pages = _split_pages("\n---PAGE---\n".join(raw_pages), pages_per_node, page_chars)
        pages = [normalize_narrative_paragraphs(_de_ai(p, pack)) for p in pages if p.strip()]
        narrative = "\n\n".join(pages)
        return pages, narrative

    def _heuristic_continue_pages(
        self,
        *,
        chosen_label: str,
        next_planned_bp: BranchPoint | None,
        prototype: ProtagonistPrototype,
        intent: Intent,
        pack: GenrePack,
        step_index: int,
        pages_per_node: tuple[int, int],
        page_chars: tuple[int, int],
        branch_material: RawPostItem | None = None,
        continuity_guard_note: str = "",
    ) -> tuple[list[str], str]:
        cfg = _GENRE_HEURISTIC_SCENES.get(pack.genre_id, _GENRE_HEURISTIC_SCENES["realistic"])
        openers: list[str] = cfg["openers"]
        hooks: list[str] = cfg["hooks"]

        guard_prefix = (
            f"在既有事实约束下（{continuity_guard_note.split('：', 1)[-1][:46]}），你没有推翻先前发生的一切，而是换了一种现实做法切入。"
            if continuity_guard_note
            else ""
        )
        p1 = f"你做出了选择：「{chosen_label}」。{guard_prefix}\n\n{openers[step_index % len(openers)]}"
        if branch_material is not None and branch_material.content_text.strip():
            raw_sec = _de_ai(_to_second_person(branch_material.content_text), pack)
            excerpt_1 = _best_excerpt(raw_sec, limit=190)
            remainder = raw_sec[len(excerpt_1) :].strip() if len(raw_sec) > len(excerpt_1) + 40 else ""
            excerpt_2 = _best_excerpt(remainder, limit=180) if remainder else cfg["middle"]
            p2 = (
                f"按照{prototype.name}一贯的脾气，你先把眼前的直接后果一一落到实处。"
                f"{excerpt_1 or f'沿着「{chosen_label}」往下走，局势很快显出新的纹理。'}"
            )
            p3 = excerpt_2 or cfg["middle"]
        elif next_planned_bp and next_planned_bp.segment_text.strip():
            # 取预设主干片段的真实事件细节，同时保持与玩家选择自然衔接
            seg = next_planned_bp.segment_text.strip()
            paras = [x.strip() for x in re.split(r"\n\n+", seg) if x.strip()]
            p2 = f"按照{prototype.name}一贯的脾气，你先把眼前的直接后果一一落到实处。{paras[0]}"
            p3 = paras[1] if len(paras) > 1 else cfg["middle"]
        else:
            p2 = (
                f"{prototype.name}沿着「{chosen_label}」往下推进时，现实反馈比预想来得更快。"
                f"围绕「{intent.theme[:24]}」牵扯到的人和账目立刻有了新动静，几句话就把原本模棱两可的局面摊亮了。"
            )
            p3 = cfg["middle"]

        trig_pair = _DYNAMIC_NEXT_BP_TRIGGERS.get(
            pack.genre_id, _DYNAMIC_NEXT_BP_TRIGGERS["realistic"]
        )[step_index % 2]
        p4 = f"眼看着局面又起了一层变化：{trig_pair[0]}。你把退路和底线在心里重新过了一遍。"
        p5 = hooks[step_index % len(hooks)]

        raw_body = "\n---PAGE---\n".join([p1, p2, p3, p4, p5])
        pages = _split_pages(raw_body, pages_per_node, page_chars)
        pages = [normalize_narrative_paragraphs(_de_ai(p, pack)) for p in pages if p.strip()]
        narrative = "\n\n".join(pages)
        return pages, narrative

    async def _build_next_branch_point(
        self,
        *,
        chosen_label: str,
        just_written_narrative: str,
        next_planned_bp: BranchPoint | None,
        prototype: ProtagonistPrototype,
        intent: Intent,
        pack: GenrePack,
        step_index: int,
    ) -> BranchPoint:
        sents = [s.strip() for s in re.split(r"(?<=[。！？!?])", just_written_narrative.strip()) if s.strip()]
        anchor = sents[-1] if sents else just_written_narrative[-70:]
        if next_planned_bp is not None:
            return BranchPoint(
                branch_id=next_planned_bp.branch_id,
                order=step_index + 1,
                segment_text=just_written_narrative,
                anchor_excerpt=anchor,
                what_happened_before=f"主角执行了「{chosen_label}」，随后局势演进为：{just_written_narrative[:110].replace(chr(10), ' ')}",
                background=next_planned_bp.background,
                decision_trigger=f"画面停在「{anchor[:68]}」，必须立刻决定下一步怎么走",
                canonical_direction=next_planned_bp.canonical_direction,
            )

        return BranchPoint(
            branch_id=f"bp_dyn_{step_index + 1}_{uuid4().hex[:6]}",
            order=step_index + 1,
            segment_text=just_written_narrative,
            anchor_excerpt=anchor,
            what_happened_before=f"主角选择了「{chosen_label}」，引发后续事件：{just_written_narrative[:110].replace(chr(10), ' ')}",
            background=f"主角{prototype.name}（{prototype.identity}）当前处于「{intent.theme[:28]}」的新进展阶段",
            decision_trigger=f"刚发生「{anchor[:68]}」，需要当场做出下一步抉择",
            canonical_direction="顺着新因果继续探索",
        )

    @staticmethod
    def _stage_kind(step_index: int, total_rounds: int) -> str:
        ratio = step_index / max(1, total_rounds)
        if ratio < 0.25:
            return "intro"
        if ratio < 0.6:
            return "development"
        if ratio < 0.85:
            return "turn"
        return "climax"
