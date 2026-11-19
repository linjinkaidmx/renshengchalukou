"""
OpeningAgent（开局悬念师）：
1. Tool O1: 从 HEAD 开头池筛选与用户 Prompt / StoryIntent 最契合且悬念最高的开局片段
2. Tool O2: 固化不可变的主角锚点 ProtagonistProfile 与初始水位 (current_phase = 0.10)
3. 流式生成极具悬念感的开局正文、标题与刘看山开场白（支持 regenerate 重摇文案但绝对锁死主角档案）
"""

from __future__ import annotations

import re
from typing import AsyncIterator

from app.engine.agents.base_agent import BaseAgent, LLMCallError, normalize_narrative_paragraphs
from app.engine.blackboard.slice_pool import SlicePoolManager
from app.engine.protocols import ProtagonistProfile, StoryIntent
from app.engine.schemas.blackboard_state import StorySnapshot
from app.engine.schemas.slice_capsule import HeadSlice

_OPENING_SYSTEM = """你是《人生岔路口》的开局悬念师 OpeningAgent，用知乎高赞匿名故事答主的克制白描口吻写开局。

【去 AI 味铁律（违者重写）】：
1. 严禁出现以下 AI 套话：“微凉的空气”、“冷白的光”、“命运的齿轮”、“粗粝的横截面”、“五味杂陈”、“深吸一口气”、“嘴角露出一丝苦笑”、“眼神变得坚定”、“心里暗暗发誓”、“这不仅……更是……”。
2. 不要写空洞的心理总结（比如“你感到非常焦虑和迷茫”），必须写成具体的动作、人物原话对话、以及真实的账本/时间/地点数字（如几点几分、账户余额、房租金额、聊天记录）。
3. 必须严格沿用给定的主角档案（姓名、年龄、背景），全篇统一用第二人称「你」叙事；只借用知乎参考素材里的处境和真实生活细节，绝不能抄原帖答主的名字或网名。
4. 开局正文必须写够 450~650 字，分 4~5 个自然段，把主角推到“明天一早或今晚必须拍板”的具体困境边缘，停在做出第一个动作之前。

请严格按以下分隔符格式输出纯文本（不要 JSON，不要 markdown 代码块）：
===TITLE===
10~18字有烟火气的标题
===KANSHAN===
35~60字刘看山开场白（像懂行的老朋友，不要念诗）
===STORY===
450~650字开局正文（分4~5自然段，段间空一行）"""


class OpeningAgent(BaseAgent):
    role_name = "OpeningAgent"

    def tool_fetch_best_hooks(
        self,
        slice_pool: SlicePoolManager,
        intent: StoryIntent,
        top_k: int = 3,
    ) -> list[HeadSlice]:
        """Tool O1：从 HEAD 开头池检索最契合用户意图且悬念张力最高的片段。"""
        heads = slice_pool.head_slices
        if not heads:
            return []

        keywords = [k for k in [intent.situation, *intent.extra_keywords] if k]
        kw_tokens = set(re.findall(r"[\u4e00-\u9fa5A-Za-z0-9]{2,}", " ".join(keywords)))

        def score(h: HeadSlice) -> float:
            text = f"{h.title} {h.opening_scene}"
            hit = sum(1 for tok in kw_tokens if tok in text)
            return h.hook_tension + hit * 0.18

        return sorted(heads, key=score, reverse=True)[:top_k]

    def tool_init_story_state(
        self,
        intent: StoryIntent,
        best_hook: HeadSlice | None,
        existing_protagonist: ProtagonistProfile | None = None,
    ) -> tuple[ProtagonistProfile, StorySnapshot]:
        """
        Tool O2：固化不可变主角档案与初始状态黑板 (phase=0.10)。
        如果 existing_protagonist 已存在（如重摇开局 regenerate=True），强制沿用，绝不重抽！
        """
        if existing_protagonist is not None:
            protagonist = existing_protagonist
        else:
            protagonist = self._derive_protagonist(intent)

        init_tags: set[str] = {"刚站在岔路口"}
        if best_hook:
            init_tags.update(best_hook.initial_tags)

        text_all = f"{intent.situation} {' '.join(intent.extra_keywords)}"
        if any(k in text_all for k in ("辞职", "裸辞", "加班", "工作", "大厂", "裁员")):
            init_tags.add("面临职场抉择")
        elif any(k in text_all for k in ("创业", "副业", "开店", "校园", "摆摊")):
            init_tags.add("酝酿创业起步")
        elif any(k in text_all for k in ("考研", "二战", "上岸", "保研", "毕业")):
            init_tags.add("面临升学与就业分岔")

        snapshot = StorySnapshot(
            current_phase=0.10,
            active_tags=init_tags,
            summary_so_far=f"主角背景：{protagonist.name}，{protagonist.age}，{protagonist.background}。当前处境：{intent.situation}",
            recent_emotions=[-0.2],
            step_count=0,
            genre=self._infer_genre_id(intent),
            tone=intent.tone,
            takeaway=intent.takeaway,
        )
        return protagonist, snapshot

    @staticmethod
    def _infer_genre_id(intent: StoryIntent) -> str:
        from app.core.genre_prompts import select_genre
        from app.core.models import Intent as CoreIntent

        core_intent = CoreIntent(
            theme=intent.situation,
            tone=intent.tone,
            takeaway=intent.takeaway,
            keywords=list(intent.extra_keywords),
        )
        return select_genre(core_intent).genre_id

    def _derive_protagonist(self, intent: StoryIntent) -> ProtagonistProfile:
        hint = (intent.persona_hint or "").strip()
        text = f"{hint} {intent.situation}"

        age = "26岁"
        m_age = re.search(r"(\d{2})\s*岁", text)
        if m_age:
            age = f"{m_age.group(1)}岁"
        elif any(k in text for k in ("考研", "大三", "大四", "毕业", "校招")):
            age = "22岁"
        elif any(k in text for k in ("大二", "宿舍", "20岁")):
            age = "20岁"

        if any(k in text for k in ("女", "姑娘", "她", "大龄未婚")):
            gender = "女"
            name = "苏晚"
        else:
            gender = "男"
            name = "林舟"

        if any(k in text for k in ("创业", "开店", "校园", "外卖")):
            background = hint or "攒了一笔启动资金、在校园与城市边缘寻找机会的年轻行动派"
            if name == "林舟":
                name = "陈默"
        elif any(k in text for k in ("考研", "二战", "复习", "保研")):
            background = hint or "成绩中游、站在秋招与二战十字路口的大四毕业生"
        else:
            background = hint or "在一线城市写了三年方案、存款不多却被高压消耗殆尽的互联网从业者"

        return ProtagonistProfile(name=name, gender=gender, age=age, background=background)

    async def generate_opening(
        self,
        intent: StoryIntent,
        slice_pool: SlicePoolManager,
        *,
        existing_protagonist: ProtagonistProfile | None = None,
        regenerate_index: int = 0,
    ) -> tuple[ProtagonistProfile, StorySnapshot, str, str, str]:
        """生成（或重摇）开局：{protagonist, snapshot, title, opening_text, kan_shan_greeting}。"""
        hooks = self.tool_fetch_best_hooks(slice_pool, intent, top_k=5)
        # 重摇时轮换不同的高悬念 HEAD 片段，保证每次换一换都有新开局质感
        best_hook = hooks[regenerate_index % len(hooks)] if hooks else None
        protagonist, snapshot = self.tool_init_story_state(
            intent, best_hook, existing_protagonist=existing_protagonist
        )

        if self.llm.strict_required:
            self.llm.ensure_live()
            hook_ctx = (
                f"参考知乎真实开局细节（来自《{best_hook.title}》，请保留其中的生活细节和处境，不要抄答主名字）：\n"
                f"{best_hook.raw_excerpt or best_hook.opening_scene}"
                if best_hook
                else "自由结合用户处境写实开局"
            )
            user_prompt = (
                f"用户诉求：{intent.situation}\n"
                f"期望基调：{intent.tone}｜想看清的事：{intent.takeaway}\n"
                f"固化主角档案（不可更改）：{protagonist.name}，{protagonist.gender}，{protagonist.age}，{protagonist.background}\n"
                f"{hook_ctx}\n"
                f"这是第 {regenerate_index + 1} 次开局构思，请用知乎高赞真人故事的口吻写 450~650 字开局。"
            )
            for _attempt in range(2):
                raw_text = await self.llm.chat_text(_OPENING_SYSTEM, user_prompt, temperature=0.85, max_tokens=1800)
                if raw_text and "===STORY===" in raw_text:
                    title, greeting, opening_text = self._parse_delimited_opening(raw_text, intent)
                    if len(opening_text) >= 120:
                        snapshot.summary_so_far = (
                            f"{protagonist.name}({protagonist.age},{protagonist.background})。"
                            f"开局处境：{opening_text[:180]}"
                        )
                        return protagonist, snapshot, title, opening_text, greeting
            raise LLMCallError("OpeningAgent 未能从 LLM 获取符合格式的开局正文")

        # 高保真启发式开局（融合真实知乎 HEAD 片段与固定主角锚点）
        title, opening_text, greeting = self._build_heuristic_opening(
            intent, protagonist, best_hook, regenerate_index
        )
        snapshot.summary_so_far = (
            f"{protagonist.name}({protagonist.age},{protagonist.background})。"
            f"开局处境：{opening_text[:180]}"
        )
        return protagonist, snapshot, title, opening_text, greeting

    @staticmethod
    def _parse_delimited_opening(raw_text: str, intent: StoryIntent) -> tuple[str, str, str]:
        title = intent.situation[:18].strip() or "未命名岔路口"
        greeting = "夜还没深，先把账算清、把顾虑摊在桌面上，再决定往哪一步迈。"
        story = raw_text.strip()

        m_title = re.search(r"===TITLE===\s*(.*?)\s*===KANSHAN===", raw_text, re.DOTALL)
        m_ks = re.search(r"===KANSHAN===\s*(.*?)\s*===STORY===", raw_text, re.DOTALL)
        m_story = re.search(r"===STORY===\s*(.*)$", raw_text, re.DOTALL)
        if m_title:
            title = m_title.group(1).strip()[:18] or title
        if m_ks:
            greeting = m_ks.group(1).strip()[:120] or greeting
        if m_story:
            story = m_story.group(1).strip()
        return title, greeting, normalize_narrative_paragraphs(story)

    def _build_heuristic_opening(
        self,
        intent: StoryIntent,
        protagonist: ProtagonistProfile,
        hook: HeadSlice | None,
        regenerate_index: int,
    ) -> tuple[str, str, str]:
        sit = intent.situation.strip()
        titles = [
            f"卡在半路上的{sit[:7]}" if len(sit) >= 4 else "下个月房租到期前",
            "草稿箱里那封没发出去的信",
            "发工资前夜的算账本",
            "周日晚上的最后一次犹豫",
            "站在边界线上的这一周",
        ]
        title = titles[regenerate_index % len(titles)][:18]

        raw_hook = (hook.raw_excerpt or hook.opening_scene) if hook else ""
        adapted_hook = raw_hook.replace("我们", "你们").replace("我", "你") if raw_hook else (
            "下班挤地铁回到出租屋时已经十点半，外卖软件滑了两页最后还是选了十五块钱的蛋炒饭。"
            "桌角笔记本上记着这个月的固定开销：房租、水电、社保代缴和给家里打的生活费，每一笔都在提醒你别轻易冲动。"
        )
        opening_text = (
            f"你叫{protagonist.name}，今年{protagonist.age}，{protagonist.background}。\n\n"
            f"最近这半个月，你的日常几乎全部卡在同一个死结上——「{sit}」。"
            f"每次跟身边的人提起这事，对方要么劝你“先忍忍别折腾”，要么只丢下一句“现在大环境就这样，谁都不容易”。\n\n"
            f"真正把你逼到墙角的，是那些具体到不能再具体的日常细节：{adapted_hook}\n\n"
            f"刚才你打开手机银行把余额又看了一遍，在备忘录里写下几个数字又全部删掉。"
            f"明天一早闹钟响之前，你得给自己一个准信：这件事，到底还要不要照原样熬下去？"
        )
        greeting = (
            f"你好，{protagonist.name}。这一页里的处境来自知乎上真实走过相似路口的过来人。"
            f"不急着喊口号，先顺着日子往下过，看看每一步决定会把你带到哪。"
        )
        return title, normalize_narrative_paragraphs(opening_text), greeting

    @staticmethod
    async def iter_text_chunks(text: str, chunk_size: int = 18) -> AsyncIterator[str]:
        for i in range(0, len(text), chunk_size):
            yield text[i : i + chunk_size]
