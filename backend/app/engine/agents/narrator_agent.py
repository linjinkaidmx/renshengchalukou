"""
NarratorAgent（沉浸式执笔作家 & 刘看山）：
1. 跨步主角身份硬约束：每步叙事强制注入 ProtagonistProfile，只借知乎切片的真实情节与细节，绝不借答主身份。
2. 彻底解除正文 JSON 束缚，植入「去 AI 味违禁词黑名单 + 70% 原帖细节留存铁律」，以知乎高赞真人故事体写出 600~900 字有对话、有数字、有烟火气的连贯小说章节。
3. 提供第 1 步实景衔接 (compose_opening_stage_bridge) 与终局因果长篇收束 (generate_ending)。
"""

from __future__ import annotations

import re
from typing import AsyncIterator

from app.engine.agents.base_agent import BaseAgent, LLMCallError, normalize_narrative_paragraphs
from app.engine.blackboard.slice_pool import SlicePoolManager
from app.engine.protocols import ProtagonistProfile, StoryIntent
from app.engine.schemas.blackboard_state import EpisodicStep, StorySnapshot
from app.engine.schemas.slice_capsule import BodySliceCapsule

_NARRATOR_STEP_SYSTEM = """你是《人生岔路口》的主笔作家，文风锁定为「知乎高赞真实经历匿名回答」——克制、白描、烟火气、有血有肉。

【去 AI 味违禁词黑名单（出现任何一个即算失败）】：
严禁出现：“微凉的空气”、“冷白的光”、“命运的齿轮”、“粗粝的横截面”、“五味杂陈”、“深吸一口气”、“嘴角苦笑”、“眼神变得坚定”、“心中暗暗发誓”、“翻开了新的一页”、“这不仅……更是……”、“生活露出了……”。

【写实三铁律】：
1. 身份绝对固定：全程用第二人称「你」叙事，必须贴合给定的主角档案（姓名/年龄/背景），绝对不准把参考素材里原帖答主的名字、网名或冲突婚姻/学历抄进来。
2. 原帖血肉保留 70%+：把给定「知乎原帖片段」里真实发生的事件、小物件、具体金额/分数/时间推进（如啃面包、算房租、借住、被压薪等）原汁原味融进去，禁止用空洞的概括句洗稿！
3. 必须有“具体场景 + 至少 2 句真人说话原话 + 现实数字”：不要写“你感到非常焦虑”，要写具体动作和对话（比如 HR 在对面翻简历怎么问你、房东微信怎么催租、自己怎么在备忘录划掉开销）。

【篇幅与输出格式（严禁使用 JSON）】：
- 必须写够 600~900 字，分成 4~6 个自然段（段间空一行），把这段日子演完，最后自然停在新的现实麻烦浮现、又要做下一个决定的一刻（不要写“接下来你会怎么选”这类旁白，也不要剧透选项）。
- 正文写完后，另起一行写 `---KANSHAN---`，再换行写 1 句 35~60 字接地气的刘看山旁白（像老朋友聊天，不要说教）。"""

_STAGE1_BRIDGE_SYSTEM = """你是《人生岔路口》的主笔作家，文风锁定为「知乎高赞真实经历回答」，严禁 AI 抒情套话（禁用“微凉的空气、冷白的光、命运齿轮、粗粝、五味杂陈、深吸一口气”）。
请承接开局的夜晚，写第二天或紧接着发生的第一场真实日常冲突（450~650 字，分成 4~5 个自然段，段间空一行）：
1. 必须有具体时间地点、1~2 句来自同事/导师/合伙人/家人的真实口语对话，把主角逼到马上要做出第一个选择；
2. 严格保持主角档案一致，末尾自然停在即将落子的临界点。
输出格式：先写正文，另起一行写 `---KANSHAN---`，再写一句 35~55 字刘看山旁白（不用 JSON）。"""

_ENDING_SYSTEM = """你是《人生岔路口》的结局主笔，文风为「知乎高赞长文里的多年后平实回望」，严禁鸡汤和 AI 抒情套话。
要求：
1. 严格沿用给定主角档案，根据主角这一路做出的全部真实抉择轨迹，写 650~900 字因果结局正文（分成 4~6 个自然段，段间空一行）。
2. 写出「因为当时在那几个岔路口分别那样选了，后来才一步步过成今天这样的日子」——落到具体的工位、房间、存折余额、饭桌对话或生活习惯上，不要喊口号。
输出格式：先写正文，另起一行写 `---KANSHAN---`，再写 50~85 字刘看山结语（提示用户下方可查看每段对应的知乎真实答主原帖）。"""


def _adapt_detail_to_second_person(text: str) -> str:
    """将知乎第一人称真实切片素材平滑转为第二人称沉浸细节，剔除明显作者签名并保留段落分隔。"""
    cleaned = re.sub(r"大家好[！!，,]?我是[^。！？\n]+[。！？]?", "", text)
    cleaned = cleaned.replace("我们", "你们").replace("我", "你")
    return re.sub(r"[ \t\r]+", " ", cleaned).strip()


def _split_story_and_kanshan(raw: str, default_comment: str) -> tuple[str, str]:
    if "---KANSHAN---" in raw:
        left, right = raw.split("---KANSHAN---", 1)
        story = normalize_narrative_paragraphs(left)
        comment = right.strip().splitlines()[0] if right.strip() else default_comment
        return story, comment
    return normalize_narrative_paragraphs(raw), default_comment


class NarratorAgent(BaseAgent):
    role_name = "NarratorAgent"

    async def compose_opening_stage_bridge(
        self,
        protagonist: ProtagonistProfile,
        intent: StoryIntent,
        opening_text: str,
        slice_pool: SlicePoolManager,
    ) -> tuple[str, str]:
        """第 1 步不再用 70 字敷衍过场，而是直接切入真实生活第一场摩擦戏。"""
        top_head = slice_pool.head_slices[0] if slice_pool.head_slices else None
        if self.llm.strict_required:
            self.llm.ensure_live()
            ref_hint = (
                f"参考知乎开局氛围：《{top_head.title}》——{top_head.raw_excerpt[:260]}"
                if top_head
                else ""
            )
            user = (
                f"固定主角：{protagonist.name}，{protagonist.gender}，{protagonist.age}，{protagonist.background}\n"
                f"核心处境：{intent.situation}\n"
                f"开局前文摘要：{opening_text[-300:]}\n"
                f"{ref_hint}\n"
                f"请写第 1 步（450~650 字），把第一场真实对话与冲突摆到台面上。"
            )
            for _attempt in range(2):
                raw = await self.llm.chat_text(_STAGE1_BRIDGE_SYSTEM, user, temperature=0.82, max_tokens=1500)
                if raw and len(raw.strip()) >= 160:
                    return _split_story_and_kanshan(
                        raw, "这是第一道正经岔路口，先把面前的摊子看清，再决定往哪脚踩。"
                    )
            raise LLMCallError("NarratorAgent 未能从 LLM 获取第 1 步开场正文")

        # 高保真启发式第 1 步冲突场景
        ref_line = (
            _adapt_detail_to_second_person(top_head.raw_excerpt[:180])
            if top_head and top_head.raw_excerpt
            else "桌面上摊着上个月的账单和记满待办的便签纸，手机里还有两条昨晚没回的微信。"
        )
        text = (
            f"第二天早上八点半，{protagonist.name}把包挂在椅背上，刚坐下没两分钟，工位隔板旁边就有人敲了敲桌子。\n\n"
            f"对方把一叠刚打印出来的资料往桌角一放，语气不急不慢地开口：“昨晚发你的东西看了吗？"
            f"这周的排期必须再往前赶两天，实在不行周末大家一起在群里把版本过一遍，别拖到下礼拜。”\n\n"
            f"你嗯了一声把材料接过来，目光却顺着页边落在了昨晚刚算了一半的那笔账上。{ref_line}\n\n"
            f"中午去楼下买饭的时候，手机震了一下，是家里发来的消息问“最近忙不忙，工作还顺心吧”。"
            f"你站在电梯口打了一行字又删掉，最后只回了个“挺好的，刚准备吃饭”。"
            f"回到座位上把电脑唤醒，这事不能再往后拖了——趁着下午茶水间还没人，你得先拿个主意出来。"
        )
        comment = "所有大决定真正落地前，往往都是被这么几句不起眼的日常对话推了一把。选一个你此刻最想试试的动作吧。"
        return text, comment

    async def compose_step_narrative(
        self,
        protagonist: ProtagonistProfile,
        snapshot_before: StorySnapshot,
        choice_label: str,
        slice_capsule: BodySliceCapsule | None,
        *,
        is_custom: bool = False,
    ) -> tuple[str, str]:
        """将选中切片编织成 600~900 字承上启下的连贯知乎体小说章节 + 看山点评。"""
        if self.llm.strict_required:
            self.llm.ensure_live()
            if slice_capsule and slice_capsule.source_kind == "agent_knowledge":
                slice_info = (
                    f"顺着已发生剧情自主推演的延伸分叉（所属阶段：{slice_capsule.stage_type}，进程水位 {slice_capsule.phase_score}）：\n"
                    f"核心转折：{slice_capsule.turning_point}\n"
                    f"关键场景、对话与数字线索（请展开为有烟火气的 600~900 字真实生活章节）：\n"
                    f"{slice_capsule.vivid_details}"
                )
            elif slice_capsule:
                slice_info = (
                    f"借用知乎真实亲历切片（所属阶段：{slice_capsule.stage_type}，进程水位 {slice_capsule.phase_score}）：\n"
                    f"核心转折：{slice_capsule.turning_point}\n"
                    f"原帖未删减高光细节（请保留 70% 以上的具体事件、口语对话和数字细节，只改人称和缝合主角设定，严禁缩水或抄答主ID）：\n"
                    f"{slice_capsule.vivid_details}"
                )
            else:
                slice_info = "无特定切片，顺着玩家自由输入合理延展真实日常反馈、具体数字与人物对话"
            user = (
                f"固定主角锚点（全程唯一，严禁更改）：{protagonist.name}，{protagonist.gender}，{protagonist.age}，{protagonist.background}\n"
                f"当前已推进第 {snapshot_before.step_count + 1} 步｜前情因果：{snapshot_before.summary_so_far[-650:]}\n"
                f"主角当前客观状态标签：{sorted(snapshot_before.active_tags)}\n"
                f"玩家刚刚做出的选择{'（自主自由输入）' if is_custom else ''}：{choice_label}\n\n"
                f"{slice_info}\n\n"
                f"请严格按 600~900 字、4~6 个自然段写出这一步的完整经过与现实反馈，禁用 AI 套话。"
            )
            for _attempt in range(2):
                raw = await self.llm.chat_text(_NARRATOR_STEP_SYSTEM, user, temperature=0.84, max_tokens=2000)
                if raw and len(raw.strip()) >= 200:
                    return _split_story_and_kanshan(
                        raw, "这一步迈出去，账本上和关系里的代价都开始算数了。"
                    )
            raise LLMCallError("NarratorAgent 未能从 LLM 获取有效的阶段正文")

        return self._compose_heuristic_step(
            protagonist, snapshot_before, choice_label, slice_capsule, is_custom
        )

    def _compose_heuristic_step(
        self,
        protagonist: ProtagonistProfile,
        snapshot_before: StorySnapshot,
        choice_label: str,
        slice_capsule: BodySliceCapsule | None,
        is_custom: bool,
    ) -> tuple[str, str]:
        step_num = snapshot_before.step_count + 1
        lead = (
            f"你没有走常规选项，而是按照自己的主意直接去做了——「{choice_label}」。消息传出去那天晚上，手机安静了好几个小时，反倒让你把接下来几天要花的每一笔钱都重新摁着计算器算了一遍。"
            if is_custom
            else f"拍板决定「{choice_label}」之后的头几天，{protagonist.name}原以为自己会先松一口气，真正过起日子来才发现，所有事先没算进计划里的零碎麻烦是一茬接一茬冒出来的。"
        )
        if slice_capsule:
            adapted_detail = _adapt_detail_to_second_person(slice_capsule.vivid_details)
            adapted_turn = _adapt_detail_to_second_person(slice_capsule.turning_point)
            body_p1 = adapted_turn if len(adapted_turn) >= 40 else adapted_detail[:180]
            body_p2 = adapted_detail if len(adapted_detail) >= 120 else (
                f"{adapted_detail} 中午在路边摊端着碗吃面的时候，旁边桌两个年轻人正压着嗓子聊跳槽和房租，"
                f"你听了一耳朵，默默把手机里的几个备忘录往后翻了翻，算了算兜里还能兜住几次试错。"
            )
            if slice_capsule.emotional_polarity >= 0.15:
                closing = (
                    "到了这周末的晚上，微信上终于弹出了一条正经的回复——对方把条件和时间列在消息里，"
                    "不算十全十美，至少比前阵子干耗着强了不少。你把聊天记录截了个图存进相册，知道接下来还得顺着这根线再往前摸一截。"
                )
                comment = f"第 {step_num} 步终于啃出了一点真动静。现实里的转机往往不体面也不轰动，就藏在某条不起眼的回复里。"
            else:
                closing = (
                    "月底结账那天夜里，对面的人在电话里把话挑明了：“情况就是这么个情况，你自己看着办，下周一之前给我答复。”"
                    "挂完电话后屋里一下安静下来，你把桌上的水杯往里推了推，知道这事已经没法再绕过去了。"
                )
                if slice_capsule.source_kind == "agent_knowledge":
                    comment = f"走到第 {step_num} 步，顺着你前面铺下的线索，新的两难已经摆上桌面了。"
                else:
                    comment = f"走到第 {step_num} 步，真金白银和时间的账单开始摊在桌上了。知乎上好多过来人当年就是在这道坎上咬牙调头的。"
        else:
            body_p1 = (
                "头两个星期你把每天的时间排得很满，早上七点半出门，晚上十点才拎着打折面包回出租屋，"
                "中间遇到过一次临时改方案的扯皮，对方负责人当面丢下一句“你自己考虑清楚再报上来”。"
            )
            body_p2 = (
                "月底翻开记账软件，房租水电加上几趟来回奔波的交通餐饮，数字比原先预算高出了一千多。"
                "室友半夜端着水杯经过客厅，顺口问了一句“下个月还这么干吗”，你一时没接上话。"
            )
            closing = "眼看着下周就要交新一轮的答复，你坐在桌前把几条退路在纸上划拉了两遍，得选一个去落实了。"
            comment = "哪怕脱离了现成的剧本，你依然在用最真实的行动去碰现实的边界。"

        narrative = normalize_narrative_paragraphs(f"{lead}\n\n{body_p1}\n\n{body_p2}\n\n{closing}")
        return narrative, comment

    async def generate_ending(
        self,
        protagonist: ProtagonistProfile,
        intent: StoryIntent,
        episodic_log: list[EpisodicStep],
        termination_reason: str | None = None,
    ) -> tuple[str, str]:
        """生成 650~900 字因果结局正文与刘看山结语。"""
        trail_text = "\n".join(
            f"- 第{s.step_index}步 选择「{s.chosen_label}」｜片段摘要：{s.narrative_text[:110].replace(chr(10), ' ')}"
            for s in episodic_log
        )
        if self.llm.strict_required:
            self.llm.ensure_live()
            user = (
                f"固定主角：{protagonist.name}，{protagonist.gender}，{protagonist.age}，{protagonist.background}\n"
                f"开局处境：{intent.situation}（基调：{intent.tone}）\n"
                f"收束节点原因：{termination_reason or '多步因果已自然合拢'}\n"
                f"主角一路走过的全部真实选择：\n{trail_text}\n\n"
                f"请写出 650~900 字接地气、有具体生活画面、无 AI 套话的因果大结局。"
            )
            for _attempt in range(2):
                raw = await self.llm.chat_text(_ENDING_SYSTEM, user, temperature=0.82, max_tokens=2200)
                if raw and len(raw.strip()) >= 220:
                    return _split_story_and_kanshan(
                        raw, "这一程陪你走到这里。往下翻，看看那些在知乎上替你提前踩过这些坑、走过这些路的人吧。"
                    )
            raise LLMCallError("NarratorAgent 未能从 LLM 获取有效的因果大结局")

        choices_summary = "、".join(f"「{s.chosen_label}」" for s in episodic_log[-4:]) or "自己的直觉"
        ending_text = (
            f"大概一年之后的某个周五傍晚，{protagonist.name}下班路上顺手在小区门口买了半斤草莓，提着塑料袋往楼道走的时候，"
            f"手机里刚好弹出一年前今天写下的那条备忘录提醒。\n\n"
            f"那时候你还在为「{intent.situation}」整宿整宿地算账，后来硬着头皮接连做了{choices_summary}这几个决定。"
            f"中间有两次差点因为钱不够、面试被压薪或者周围人的冷言冷语打退堂鼓，好在每回卡住的时候还是咬牙扛了过来。\n\n"
            f"前几天同组一个新来的小伙子偷偷问你：“哥/姐，如果现在让我直接裸着跳出去或者换一条路，你觉得值不值得？”"
            f"你没有立刻给他讲大道理，只是把当年自己在地铁上改方案、借住朋友家点两个披萨凑合晚饭的事当笑话一样提了两句。\n\n"
            f"回到屋里换上拖鞋烧水做饭，窗外万家灯火一盏盏亮起来。"
            f"当年的问题其实未必有一个标准满分的答案，但正是你当初那几脚实打实地踩下去，"
            f"才换来了今天晚上手里端得稳、心里不用再发虚的这份踏实日子。"
        )
        kan_shan_closing = (
            f"{protagonist.name}，这一局走完了。你在这些岔路口体验过的每次动摇、算账和咬牙转弯，"
            f"都来自知乎上几位真实答主当年写下的亲历故事——往下翻，看看现实里的他们最后怎么样了。"
        )
        return ending_text, kan_shan_closing

    @staticmethod
    async def iter_text_chunks(text: str, chunk_size: int = 24) -> AsyncIterator[str]:
        for i in range(0, len(text), chunk_size):
            yield text[i : i + chunk_size]
