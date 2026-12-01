"""语言润色子 Agent（PolishAgent）：

结合用户主题对应的题材写作规范（genre_prompts.py 8 套 GenrePack）：
1. 判断改写后的故事是否符合应有的题材基调（tone_alignment_score）
2. 保留既定事件事实、时间线与主角性格不变，按题材文风进行语言润色与去 AI 套话清洗
"""

from __future__ import annotations

from app.modules.story.agents.compose import _de_ai
from app.modules.guide.prompts import NOVEL_PARAGRAPH_GUIDANCE, select_genre
from app.modules.story.models import Intent
from app.modules.story.agents.base import DynamicLLMAgent
from app.modules.story.agents.schemas import ProtagonistPrototype
from app.infrastructure.llm import LLMCallError, normalize_narrative_paragraphs


class PolishAgent(DynamicLLMAgent):
    """基调检验与题材语言润色子 Agent。"""

    role_name = "PolishAgent"

    async def polish_story(
        self,
        rewritten_story: str,
        intent: Intent,
        prototype: ProtagonistPrototype,
    ) -> tuple[str, float, str]:
        pack = select_genre(intent)
        banned_str = "、".join(f"「{w}」" for w in pack.all_banned())

        if self.llm.strict_required and rewritten_story.strip():
            self.llm.ensure_live()
            eval_prompt = (
                f"目标题材：{pack.label}（期望基调：{intent.tone or pack.tone_hint}）\n"
                f"题材文风要求：{pack.voice}\n"
                f"待评估故事稿（节选）：\n{rewritten_story[:2400]}\n\n"
                "请评估这段改写稿与目标题材基调的契合度，并指出需要润色的地方。\n"
                '严格输出 JSON：{"tone_alignment_score": 0.0到1.0之间数字, "needs_polish": true/false, "notes": "30字内润色重点"}'
            )
            eval_res = await self.llm.chat_json(
                "你是题材风格主编 PolishAgent，负责校准文本语感与主题基调。",
                eval_prompt,
                temperature=0.15,
                max_tokens=300,
            )
            score = 0.8
            notes = f"已对照「{pack.label}」规范完成基调评估"
            if isinstance(eval_res, dict):
                try:
                    score = float(min(1.0, max(0.0, eval_res.get("tone_alignment_score", 0.8))))
                except (TypeError, ValueError):
                    score = 0.8
                notes = str(eval_res.get("notes") or notes).strip()

            craft_rules = "\n".join(f"- {r}" for r in pack.craft_rules)
            polish_prompt = (
                f"目标题材：{pack.label}（基调：{intent.tone or pack.tone_hint}）\n"
                f"主角锚点（不得修改）：{prototype.name}，{prototype.identity}，红线：{prototype.ooc_redlines}\n"
                f"题材写作规范：\n{craft_rules}\n"
                f"文风要求：{pack.voice}\n{NOVEL_PARAGRAPH_GUIDANCE}\n"
                f"润色重点：{notes}\n"
                f"严禁出现的 AI 禁用套话：{banned_str}\n\n"
                f"原文如下（请保留全部已发生事件顺序、具体数字、人设与第二人称「你」，不要删减关键转折，只做题材化文风润色与分段优化）：\n"
                f"{rewritten_story[:5200]}"
            )
            polished = await self.llm.chat_text(
                f"{pack.persona}\n你正在执行最终润色：绝对忠实于原文已发生的因果和时间线，不得改变主角性格或编造结局。",
                polish_prompt,
                temperature=min(0.85, pack.temperature),
                max_tokens=4000,
            )
            if not polished or len(polished.strip()) < 160:
                raise LLMCallError("PolishAgent 未能从 LLM 获取有效润色稿")
            clean_polished = normalize_narrative_paragraphs(_de_ai(polished, pack))
            return clean_polished, round(score, 2), notes

        # 确定性润色：严格按对应题材的禁用词表清洗 AI 味，规范自然段并检查题材调性关键词
        clean_polished = normalize_narrative_paragraphs(_de_ai(rewritten_story, pack))
        trigger_hits = sum(1 for w in pack.triggers if w in clean_polished)
        score = round(min(0.95, 0.72 + trigger_hits * 0.04), 2)
        notes = f"已按「{pack.label}」禁用词表完成去 AI 味清洗与自然段对齐（基调契合度 {score:.2f}）"
        return clean_polished, score, notes
