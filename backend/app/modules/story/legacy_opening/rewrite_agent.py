"""防 OOC 多帖融合改写子 Agent（RewriteAgent）：

严格遵循两条铁律：
1. 主人公必须以【定基文】抽出的 ProtagonistPrototype 为唯一原型；
2. 主人公性格、身份、行为、资源边界完全符合定基文，严禁发生 OOC；
   所有续集原帖只取其真实事件、冲突与生活数字细节，彻底剥离续集原答主身份，拼接为连贯长故事。
"""

from __future__ import annotations

import re

from app.modules.story.agents.compose import _de_ai, _to_second_person
from app.modules.guide.prompts import NOVEL_PARAGRAPH_GUIDANCE, select_genre
from app.modules.story.models import Intent
from app.modules.story.agents.base import DynamicLLMAgent
from app.modules.story.agents.schemas import ProtagonistPrototype, RawPostItem
from app.infrastructure.llm import LLMCallError, normalize_narrative_paragraphs


class RewriteAgent(DynamicLLMAgent):
    """基于定基文主人公原型融合多篇知乎原帖进行防 OOC 改写。"""

    role_name = "RewriteAgent"

    async def rewrite_story(
        self,
        collected_posts: list[RawPostItem],
        prototype: ProtagonistPrototype,
        intent: Intent,
        *,
        target_branch_count: int = 5,
        needs_llm_bridge: bool = False,
    ) -> str:
        pack = select_genre(intent)
        if not collected_posts:
            return f"这几天，{prototype.name}一直把「{intent.theme}」放在心上反复盘算，终于决定往前迈出第一步。"

        if self.llm.strict_required:
            self.llm.ensure_live()
            proto_block = (
                f"姓名：{prototype.name}｜性别：{prototype.gender}｜年龄：{prototype.age}｜身份：{prototype.identity}\n"
                f"背景：{prototype.background}\n"
                f"性格特征：{'、'.join(prototype.personality_traits)}\n"
                f"决策风格：{prototype.decision_style}\n"
                f"说话口吻：{prototype.speech_style}\n"
                f"现实资源约束：{'；'.join(prototype.resource_constraints)}\n"
                f"关键锚点细节：{'；'.join(prototype.anchor_details)}\n"
                f"【防 OOC 绝对红线】：\n" + "\n".join(f"- {r}" for r in prototype.ooc_redlines)
            )
            posts_block = "\n\n".join(
                f"【{'定基文' if idx == 0 else f'续集素材 {idx}'}：《{post.title}》】\n{post.content_text[:1800]}"
                for idx, post in enumerate(collected_posts)
            )[:7500]
            min_paras = max(target_branch_count, 5)
            user_prompt = (
                f"故事主题：{intent.theme}｜目标题材：{pack.label}\n\n"
                f"=== 定基文主人公原型圣经（唯一主角，严禁更改或 OOC） ===\n{proto_block}\n\n"
                f"=== 已收集故事原帖（第1篇为定基文，后续为续集事件素材） ===\n{posts_block}\n\n"
                "改写硬性要求：\n"
                "1. 全程使用第二人称「你」（可自然点出主角名字，但不得换人或换身份）；\n"
                "2. 主人公的性格、行事方式、金钱与时间约束必须100%符合定基文原型，绝不能发生 OOC；\n"
                "3. 彻底剥离续集素材中原作者的姓名、网名、性别、毕业年份或家庭背景，只把他们经历的冲突事件、对话与具体数字无缝嫁接到同一个「你」身上；\n"
                "4. 在不同阶段之间补上自然的时间线过渡与因果衔接"
                + ("（素材偏短，请合理补全承转过渡使其成为首尾完整故事）" if needs_llm_bridge else "")
                + f"；\n5. 输出至少 {min_paras} 个结构清晰的自然段（段间空一行），围绕清晰事件自然推进，不要为凑段数切句，不要写标题或选项。"
            )
            system = (
                "你是《人生岔路口》的主力改写作家 RewriteAgent。"
                "你的首要职责是守住定基文主人公原型不 OOC，把多篇真实经历融合成同一人从头走到尾的连贯长故事。"
                + NOVEL_PARAGRAPH_GUIDANCE
            )
            raw = await self.llm.chat_text(
                system, user_prompt, temperature=0.65, max_tokens=4000
            )
            if not raw or len(raw.strip()) < 220:
                raise LLMCallError("RewriteAgent 未能从 LLM 获取有效改写正文")
            return normalize_narrative_paragraphs(_de_ai(raw, pack))

        # 确定性融合改写：以定基文为主轴，注入主角原型，按顺序融合后续原帖为第二人称自然段
        paragraphs: list[str] = []
        intro_line = (
            f"你叫{prototype.name}，{prototype.age}，是{prototype.identity or '一个普通亲历者'}。"
            f"{prototype.background}"
        )
        paragraphs.append(intro_line)

        transitions = [
            "紧接着几天，情况顺着你最担心的方向往下滚了一截。",
            "又过了几周，前面埋下的那笔现实代价开始摆上台面。",
            "到了下一道关口，事情已经容不得再靠拖延含糊过去。",
            "时间往前推了几个月，局势突然横生出一场意料之外的变化。",
            "走到后半程时，之前积累下的所有线索和压力几乎同时撞到了一起。",
        ]

        for idx, post in enumerate(collected_posts):
            adapted = _to_second_person(post.content_text).strip()
            # 去掉可能残留的答主自我介绍前缀
            adapted = re.sub(r"^(?:先说下背景|介绍一下自己|我今年[^，。]+[，。])[^。\n]*[。]?", "", adapted)
            chunks = [c.strip() for c in re.split(r"\n+", adapted) if len(c.strip()) >= 20]
            if len(chunks) <= 1 and adapted:
                sents = [s.strip() for s in re.split(r"(?<=[。！？!?])", adapted) if s.strip()]
                chunks = []
                buf = ""
                for s in sents:
                    buf += s
                    if len(buf) >= 140:
                        chunks.append(buf)
                        buf = ""
                if buf:
                    chunks.append(buf)

            if idx > 0 and chunks:
                trans = transitions[(idx - 1) % len(transitions)]
                chunks[0] = f"{trans}{chunks[0]}"
            paragraphs.extend(chunks[:6])

        if needs_llm_bridge and len(paragraphs) < max(target_branch_count, 5):
            paragraphs.append(
                f"面对「{intent.theme[:28]}」一再加码的现实约束，{prototype.name}没有违背自己「{prototype.decision_style}」的底线，"
                "而是咬牙把眼前每一笔账重新核了一遍，准备做出最后几次关键取舍。"
            )

        cleaned = [_de_ai(p, pack) for p in paragraphs if p and p.strip()]
        return normalize_narrative_paragraphs("\n\n".join(p for p in cleaned if p))
