"""OpeningSelectorAgent：从 Top 3 原帖各自提炼/生成 1 个第二人称开场候选（不切片）。"""

from __future__ import annotations

import asyncio
import re
from typing import Any
from uuid import uuid4

from app.modules.story.agents.compose import _GENRE_HEURISTIC_SCENES, _best_excerpt, _de_ai
from app.modules.guide.prompts import build_system_prompt, select_genre
from app.infrastructure.llm import LLMCallError, LLMGateway, normalize_narrative_paragraphs
from app.modules.story.models import Intent
from app.modules.story.agents.base import DynamicLLMAgent
from app.modules.story.agents.schemas import OpeningCandidate, RawPostItem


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
                    page_chars=(100, 160),
                    include_choices=False,
                    writing_style=str(getattr(intent, "writing_style", "") or ""),
                )
                user_prompt = (
                    f"用户主题：{intent.theme}\n"
                    f"期望基调：{intent.tone or pack.tone_hint}｜想看清的事：{intent.takeaway or '体验真实抉择'}\n"
                    f"参考知乎原帖标题：《{post.title}》\n"
                    f"原帖开局参考片段：\n{excerpt}\n\n"
                    "要求：严格采用第二人称「你」，绝对不抄原帖答主网名或身份ID；"
                    "写一个 260~420 字的独立故事开头，保留原帖的具体场景、人物与生活数字细节，"
                    "不要写 `---PAGE---` 或选择列表，直接输出标题和开场正文，格式：\n"
                    "===TITLE===\n10~18字有烟火气的标题（从具体人物、地点、物件或悬念里挑意象命名，"
                    "像短篇小说的名字，具体有张力；严禁题材名/类型词、不复述用户主题、不剧透、"
                    "不加书名号、避免「我的XX」式平铺开头）\n===OPENING===\n开场正文"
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

    async def generate_llm_predicted_openings(
        self,
        intent: Intent,
        *,
        count: int = 3,
    ) -> tuple[list[OpeningCandidate], list[RawPostItem]]:
        """当全部检索来源均未命中有效帖子时，直接调用 LLM 基于用户意图预测生成开头与基准故事脉络。"""
        pack = select_genre(intent)
        target_count = max(1, count)
        angles = [
            "正面破局：从最紧迫的现实约束与当下必须做出的第一道决定切入",
            "暗流推进：从人际牵绊、潜藏分歧与细微反常征兆切入",
            "意外转向：从一个打破日常惯性的突发变量或偶然消息切入",
        ]
        theme_label = intent.theme.strip() or "一段人生岔路口"
        kw_line = "、".join(intent.keywords) if intent.keywords else "无额外关键词"

        async def _predict_one(idx: int) -> tuple[OpeningCandidate, RawPostItem]:
            angle = angles[idx % len(angles)]
            if self.llm.strict_required:
                self.llm.ensure_live()
                system = build_system_prompt(
                    pack,
                    "opening",
                    pages=(1, 2),
                    page_chars=(100, 160),
                    include_choices=False,
                    writing_style=str(getattr(intent, "writing_style", "") or ""),
                )
                user_prompt = (
                    f"当前未检索到与主题直接匹配的外部真实长帖，请结合用户设定直接预测并创作一个完整故事开局与后续脉络。\n"
                    f"用户主题：{theme_label}\n"
                    f"世界观：{'超现实变革' if intent.world == 'surreal' else '现实本格'}\n"
                    f"期望基调：{intent.tone or pack.tone_hint}｜关键词：{kw_line}｜想带走：{intent.takeaway or '体验真实抉择'}\n"
                    f"切入视角（第 {idx + 1} 路）：{angle}\n\n"
                    "要求：严格使用第二人称「你」，给出具体时间、地点、收支/数字或物件细节，避免空洞说教；"
                    "请输出标题、开场正文（260~420字）以及一段可供后续续写演化的核心背景与后续预测走向（300~500字），格式严格如下：\n"
                    "===TITLE===\n10~18字有画面感的标题（从具体人物、地点、物件或悬念里挑意象命名，"
                    "像短篇小说的名字，具体有张力；严禁题材名/类型词、不复述用户主题、不剧透、"
                    "不加书名号、避免「我的XX」式平铺开头）\n"
                    "===OPENING===\n260~420字第二人称开场正文\n"
                    "===STORYLINE===\n300~500字人物处境与后续潜在冲突预测"
                )
                for _attempt in range(2):
                    raw = await self.llm.chat_text(
                        system, user_prompt, temperature=pack.temperature, max_tokens=1600
                    )
                    if raw and "===OPENING===" in raw:
                        m_title = re.search(r"===TITLE===\s*(.*?)\s*===OPENING===", raw, re.DOTALL)
                        m_open = re.search(
                            r"===OPENING===\s*(.*?)(?:\s*===STORYLINE===|$)", raw, re.DOTALL
                        )
                        m_story = re.search(r"===STORYLINE===\s*(.*)$", raw, re.DOTALL)
                        title = (m_title.group(1).strip()[:24] if m_title else "") or f"{theme_label[:16]}·路线{idx + 1}"
                        body = _de_ai(m_open.group(1).strip() if m_open else raw, pack)
                        body = normalize_narrative_paragraphs(body)
                        storyline = _de_ai(m_story.group(1).strip() if m_story else "", pack)
                        storyline = normalize_narrative_paragraphs(storyline) if storyline else ""
                        if len(body) >= 100:
                            cid = f"llm-pred-{idx + 1}-{uuid4().hex[:8]}"
                            opening_id = f"open_{idx + 1}_{cid[:12]}"
                            full_text = f"{body}\n\n{storyline}".strip() if storyline else body
                            post = RawPostItem(
                                content_id=cid,
                                title=title,
                                author_name="AI 预测生成",
                                url="",
                                content_text=full_text,
                                story_signal=0.75,
                                retrieval_source="llm_generated",
                                theme=intent.theme,
                            )
                            cand = OpeningCandidate(
                                opening_id=opening_id,
                                source_post_id=cid,
                                title=title,
                                subtitle=f"AI 预测开篇 {idx + 1} · {pack.label}",
                                opening_text=body,
                                hook_tension=0.75,
                                source_ref={
                                    "source_id": f"llm:{cid}",
                                    "source_type": "llm_generated",
                                    "content_id": cid,
                                    "title": title,
                                    "author_name": "AI 预测生成",
                                    "url": "",
                                    "excerpt": body[:220],
                                    "retrieval_source": "llm_generated",
                                    "predicted_by_llm": True,
                                },
                            )
                            return cand, post
                raise LLMCallError(
                    f"全部检索源未命中有效帖子，且 LLM 未能为「{theme_label[:16]}」生成有效预测开局"
                )

            # 仅非 strict 且无 key（离线/启发式单测模式）走到此处，显式标注 llm_heuristic_fallback
            cfg = _GENRE_HEURISTIC_SCENES.get(pack.genre_id, _GENRE_HEURISTIC_SCENES["realistic"])
            openers: list[str] = cfg["openers"]
            scene_line = openers[idx % len(openers)]
            hooks: list[str] = cfg.get("hooks") or [cfg.get("middle", "")]
            hook_line = hooks[idx % len(hooks)]
            body = normalize_narrative_paragraphs(
                _de_ai(
                    f"{scene_line}\n\n"
                    f"围绕「{theme_label[:36]}」（切入：{angle.split('：', 1)[0]}），"
                    f"你把眼前的人手、预算与时间重新理了一遍，发现每退半步都会压缩后面的余地。\n\n"
                    f"{hook_line}",
                    pack,
                )
            )
            cid = f"llm-heuristic-{idx + 1}-{uuid4().hex[:8]}"
            opening_id = f"open_{idx + 1}_{cid[:12]}"
            title = f"{theme_label[:14]}·方向{idx + 1}"
            post = RawPostItem(
                content_id=cid,
                title=title,
                author_name="AI 启发式预测",
                url="",
                content_text=f"{body}\n\n{cfg.get('middle', '')}".strip(),
                story_signal=0.65,
                retrieval_source="llm_heuristic_fallback",
                theme=intent.theme,
            )
            cand = OpeningCandidate(
                opening_id=opening_id,
                source_post_id=cid,
                title=title,
                subtitle=f"AI 预测开篇 {idx + 1} · {pack.label}",
                opening_text=body,
                hook_tension=0.65,
                source_ref={
                    "source_id": f"llm:{cid}",
                    "source_type": "llm_heuristic_fallback",
                    "content_id": cid,
                    "title": title,
                    "author_name": "AI 启发式预测",
                    "url": "",
                    "excerpt": body[:220],
                    "retrieval_source": "llm_heuristic_fallback",
                    "predicted_by_llm": True,
                },
            )
            return cand, post

        pairs = list(await asyncio.gather(*(_predict_one(i) for i in range(target_count))))
        return [p[0] for p in pairs], [p[1] for p in pairs]


async def generate_three_openings(
    top3_posts: list[RawPostItem],
    intent: Intent,
    *,
    llm: LLMGateway | None = None,
) -> list[OpeningCandidate]:
    agent = OpeningSelectorAgent(llm)
    return await agent.generate_three_openings(top3_posts, intent)
