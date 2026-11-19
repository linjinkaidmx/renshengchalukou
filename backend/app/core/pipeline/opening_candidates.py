"""OpeningSelectorAgent：从 Top 3 原帖各自提炼/生成 1 个第二人称开场候选（不切片）。"""

from __future__ import annotations

import asyncio
import re
from typing import Any

from app.core.compose_agent import _GENRE_HEURISTIC_SCENES, _best_excerpt, _de_ai
from app.core.genre_prompts import build_system_prompt, select_genre
from app.core.models import Intent
from app.core.pipeline._base import DynamicLLMAgent
from app.core.pipeline.schemas import OpeningCandidate, RawPostItem
from app.engine.agents.base_agent import LLMCallError, LLMGateway, normalize_narrative_paragraphs


class OpeningSelectorAgent(DynamicLLMAgent):
    """基于首次检索筛选出的 Top 3 原帖，为每篇独立生成 1 个开场候选。"""

    role_name = "OpeningSelectorAgent"

    @staticmethod
    def _post_to_source_ref(post: RawPostItem) -> dict[str, Any]:
        return {
            "source_id": f"zhihu:{post.content_id}" if post.content_id else "zhihu:synthetic",
            "source_type": "zhihu",
            "content_id": post.content_id,
            "title": post.title,
            "author_name": post.author_name,
            "url": post.url,
            "excerpt": post.content_text[:220],
            "retrieval_source": post.retrieval_source,
        }

    async def generate_three_openings(
        self,
        top3_posts: list[RawPostItem],
        intent: Intent,
    ) -> list[OpeningCandidate]:
        if not top3_posts:
            return []

        pack = select_genre(intent)
        targets = top3_posts[:3]

        async def _build_one(idx: int, post: RawPostItem) -> OpeningCandidate:
            opening_id = f"open_{idx + 1}_{post.content_id[:12]}"
            excerpt = post.content_text[:520]
            if self.llm.strict_required:
                self.llm.ensure_live()
                system = build_system_prompt(
                    pack,
                    "opening",
                    pages=(1, 2),
                    page_chars=(180, 260),
                    include_choices=False,
                )
                user_prompt = (
                    f"用户主题：{intent.theme}\n"
                    f"期望基调：{intent.tone or pack.tone_hint}｜想看清的事：{intent.takeaway or '体验真实抉择'}\n"
                    f"参考知乎原帖标题：《{post.title}》\n"
                    f"原帖开局参考片段：\n{excerpt}\n\n"
                    "要求：严格采用第二人称「你」，绝对不抄原帖答主网名或身份ID；"
                    "写一个 260~420 字的独立故事开头，保留原帖的具体场景、人物与生活数字细节，"
                    "不要写 `---PAGE---` 或选择列表，直接输出标题和开场正文，格式：\n"
                    "===TITLE===\n10~18字有烟火气的标题\n===OPENING===\n开场正文"
                )
                for _attempt in range(2):
                    raw = await self.llm.chat_text(
                        system, user_prompt, temperature=pack.temperature, max_tokens=1200
                    )
                    if raw and "===OPENING===" in raw:
                        m_title = re.search(r"===TITLE===\s*(.*?)\s*===OPENING===", raw, re.DOTALL)
                        m_body = re.search(r"===OPENING===\s*(.*)$", raw, re.DOTALL)
                        title = (m_title.group(1).strip()[:24] if m_title else "") or post.title[:22] or "岔路口开篇"
                        body = _de_ai(m_body.group(1).strip() if m_body else raw, pack)
                        body = normalize_narrative_paragraphs(body)
                        if len(body) >= 100:
                            return OpeningCandidate(
                                opening_id=opening_id,
                                source_post_id=post.content_id,
                                title=title,
                                subtitle=f"取材自《{post.title[:24]}》" if post.title else intent.theme[:32],
                                opening_text=body,
                                hook_tension=round(min(0.98, max(0.3, post.story_signal or 0.65)), 2),
                                source_ref=self._post_to_source_ref(post),
                            )
                raise LLMCallError(f"OpeningSelectorAgent 未能为《{post.title[:16]}》生成有效开头")

            # 确定性高保真开头：融合题材开场与原帖首段细节，严格第二人称并去 AI 味
            cfg = _GENRE_HEURISTIC_SCENES.get(pack.genre_id, _GENRE_HEURISTIC_SCENES["realistic"])
            openers: list[str] = cfg["openers"]
            scene_line = openers[idx % len(openers)]
            adapted = _best_excerpt(post.content_text, 220)
            if not adapted:
                adapted = (
                    post.content_text[:220]
                    .replace("我们", "你们")
                    .replace("我", "你")
                    .strip()
                )
            body = normalize_narrative_paragraphs(
                _de_ai(
                    f"{scene_line}\n\n{adapted}\n\n"
                    f"围绕「{intent.theme[:36] or post.title[:20]}」这件事，摆在眼前的局势已经到了必须自己拿主意的时候。",
                    pack,
                )
            )
            clean_title = re.sub(r"\s*[-—]\s*知乎$", "", post.title or "").strip()[:22]
            if not clean_title:
                clean_title = f"开局路线 {idx + 1}"
            return OpeningCandidate(
                opening_id=opening_id,
                source_post_id=post.content_id,
                title=clean_title,
                subtitle=f"候选开头 {idx + 1} · {pack.label}",
                opening_text=body,
                hook_tension=round(min(0.98, max(0.3, post.story_signal or 0.65)), 2),
                source_ref=self._post_to_source_ref(post),
            )

        return list(await asyncio.gather(*(_build_one(i, p) for i, p in enumerate(targets))))


async def generate_three_openings(
    top3_posts: list[RawPostItem],
    intent: Intent,
    *,
    llm: LLMGateway | None = None,
) -> list[OpeningCandidate]:
    agent = OpeningSelectorAgent(llm)
    return await agent.generate_three_openings(top3_posts, intent)
