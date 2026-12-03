"""游玩期分支动态二次检索子 Agent（BranchRetrievalAgent）：

结合「提前拼接（定基文原型+分支点规划）」与「边玩边搜（按当前分支再检索知乎真实经历）」：
1. 在玩家选中某个预设分支或提交自由文本自定义分支时，以上文梗概 + 分支梗概生成精准检索词；
2. 调用知乎/站外/本地检索（不重复已用原帖）；
3. 严格评估搜到的原帖是否适合融合进当前主线行文（话题相关性、真实度、无严重OOC与时间线抵触）；
4. 适合 -> 交由 ContinuationWriterAgent 融入该真实原帖续写；不适合或没搜到 -> 优雅回退 ContinuationWriterAgent 直接续写。
"""

from __future__ import annotations

import asyncio
import logging
import re
from typing import Any, Literal

from app.common.text_utils import compact_borrowed_detail, zhihu_post_url

from app.modules.guide.prompts import select_genre
from app.modules.story.models import Intent
from app.modules.story.agents.base import DynamicLLMAgent
from app.modules.story.agents.schemas import (
    BranchRetrievalDecision,
    ContinuityContext,
    NarrativeGap,
    ProtagonistPrototype,
    RawPostItem,
)
from app.modules.retrieval.service import _STOP_TOKENS, _TOPIC_ALIASES, infer_topic, search_sequel_posts

_NON_THRILLER_GENRES = {"romance", "healing", "realistic", "angst", "uplift"}

logger = logging.getLogger("app.core.pipeline.branch_retrieval")

_FILLER_BRANCH_TOKENS = {
    "选择", "决定", "干脆", "直接", "继续", "试着", "一下", "一点", "目前", "现在",
    "自己", "彼此", "眼前", "事情", "情况", "方面", "再说", "之后", "然后", "还是",
}
_VALID_SOURCES = {"live_cli", "live_api", "live_web", "local_corpus"}


def _extract_tokens(text: str) -> list[str]:
    seen: list[str] = []
    for tok in re.findall(r"[\u4e00-\u9fa5A-Za-z0-9]{2,8}", text or ""):
        if tok in _STOP_TOKENS or tok in _FILLER_BRANCH_TOKENS:
            continue
        if tok not in seen:
            seen.append(tok)
    return seen


_BRANCH_GAP_TYPES: dict[str, tuple[str, ...]] = {
    "cost": ("代价", "失去", "后果", "房租", "被拒", "失信", "还债", "后悔", "赔"),
    "relationship": ("关系", "父母", "家人", "朋友", "伴侣", "对象", "同事", "恋人"),
    "turn": ("转折", "反转", "意外", "突然", "变故", "分歧", "摊牌"),
    "info": ("真相", "发现", "得知", "查到", "原因", "秘密"),
}


def derive_branch_gap(
    chosen_label: str,
    context_before: ContinuityContext,
    queries: list[str],
) -> NarrativeGap:
    """用户选择后重写叙事缺口：吃现成的 ContinuityContext，零新增 LLM 调用。"""
    ending = context_before.phase_score >= 0.75
    facts = "；".join(context_before.established_facts[-4:])
    what = (context_before.current_narrative or "")[-200:].replace("\n", " ").strip()
    source_text = f"{chosen_label} {what}"

    if ending:
        gap_type = "ending"
        missing = "故事进入收束，缺一个能回应前面选择代价的真实落点"
    else:
        gap_type = "motivation"
        for candidate, words in _BRANCH_GAP_TYPES.items():
            if any(w in source_text for w in words):
                gap_type = candidate
                break
        missing = f"刚选择「{chosen_label[:60]}」，接下来缺这件事带来的真实后果与转折"

    return NarrativeGap(
        phase="ending" if ending else "branch",
        current_state=facts[:200],
        what_happened=what[:200],
        missing=missing,
        gap_type=gap_type,  # type: ignore[arg-type]
        retrieval_hints=[q.strip() for q in queries if q and q.strip()][:5],
        must_have=_extract_tokens(chosen_label)[:6],
        must_not=_extract_tokens(facts)[:6],
        source="branch_agent",
    )


class BranchRetrievalAgent(DynamicLLMAgent):
    """游玩期基于「上文 + 分支梗概」的动态知乎二次检索与适配判定 Agent。"""

    role_name = "BranchRetrievalAgent"

    @staticmethod
    def _fallback_borrowed_detail(post: RawPostItem) -> str:
        raw = re.sub(r"\s+", " ", str(getattr(post, "content_text", "") or "")).strip()
        for seg in re.split(r"[。！？\n]+", raw):
            s = seg.strip()
            if len(s) >= 12:
                return compact_borrowed_detail(s, limit=48)
        return compact_borrowed_detail(raw or getattr(post, "title", ""), limit=48)

    def _record_suitability_detail(self, content_id: str, detail: str) -> None:
        store = getattr(self, "_suitability_details", None)
        if not isinstance(store, dict):
            store = {}
            self._suitability_details = store
        cleaned = compact_borrowed_detail(detail, limit=72)
        if content_id and cleaned:
            store[content_id] = cleaned

    def _get_suitability_detail(self, post: RawPostItem) -> str:
        store = getattr(self, "_suitability_details", None)
        if isinstance(store, dict):
            val = store.get(post.content_id)
            if val:
                return val
        return self._fallback_borrowed_detail(post)

    @staticmethod
    def _sanitize_query_tokens(tokens: list[str], prototype: ProtagonistPrototype | None) -> list[str]:
        """剔除虚构主角姓名等过窄专名，保留可跨帖匹配的通用处境与动作实词。"""
        name = (getattr(prototype, "name", "") or "").strip()
        return [t for t in tokens if t and (not name or name not in t)]

    async def build_branch_queries(
        self,
        chosen_label: str,
        context_before: ContinuityContext,
        intent: Intent,
        *,
        is_custom: bool = False,
        prototype: ProtagonistPrototype | None = None,
    ) -> list[str]:
        """根据上文梗概与当前选择/自定义分支梗概生成 2~3 条抽象后的真实经历检索词。"""
        pack = select_genre(intent)
        recent_steps = "\n".join(
            f"- 第{ev.step_index}步「{ev.chosen_action}」：{ev.narrative_excerpt[-90:]}"
            for ev in context_before.past_events[-3:]
            if ev.chosen_action or ev.narrative_excerpt
        )
        facts_line = "；".join(context_before.established_facts[-4:])
        tail_excerpt = context_before.current_narrative[-180:].replace("\n", " ").strip()
        p_name = (getattr(prototype, "name", "") or "").strip()

        if self.llm.is_live and callable(getattr(self.llm, "chat_json", None)):
            try:
                user_prompt = (
                    f"故事主题：{intent.theme}（题材：{pack.label}｜基调：{intent.tone or pack.tone_hint}）\n"
                    f"已发生上文轨迹：\n{recent_steps or '（开局阶段）'}\n"
                    f"已确证事实：{facts_line or '暂无'}\n"
                    f"刚发生的情节停在：{tail_excerpt}\n"
                    f"【主角即将执行的{'自由自定义' if is_custom else '分支'}抉择】：{chosen_label}\n\n"
                    "请生成 2~3 条适合在知乎搜索【做了这类决定之后真实经历会怎么发展】的口语化中文搜索词（每条 6~22 字）。\n"
                    "重要抽象要求：\n"
                    f"1. 严禁把本文虚构人名（如「{p_name or '主角名'}」）或超具体小道具/场景名词（如某张卡、设备间、钥匙单、门缝纸片等）直接写进搜索词；\n"
                    "2. 请把此刻行为抽象成普通人在该题材里共同的真实处境与关系冲突（例如「欢喜冤家 熬夜合作 心动」「怀疑喜欢的人隐瞒心事 怎么摊牌 经历」）；\n"
                    f"3. 必须紧扣「{pack.label}」题材与「{intent.tone or pack.tone_hint}」基调，不得跑偏到无关题材。\n"
                    '严格输出 JSON：{"queries": ["搜索词1", "搜索词2"]}'
                )
                data = await self.llm.chat_json(
                    "你是《人生岔路口》的游玩期动态检索词设计师，擅长把具体情节抽象成可命中知乎真实经历的通用搜索词。",
                    user_prompt,
                    temperature=0.3,
                    max_tokens=320,
                )
                if isinstance(data, dict) and isinstance(data.get("queries"), list):
                    llm_qs = [
                        str(q).strip()
                        for q in data["queries"]
                        if isinstance(q, str)
                        and len(str(q).strip()) >= 4
                        and (not p_name or p_name not in str(q))
                    ][:3]
                    if llm_qs:
                        return llm_qs
            except Exception as exc:  # noqa: BLE001
                logger.debug("BranchRetrievalAgent LLM 造词回退确定性路径: %s", exc)

        # 确定性构造：题材锚点 + 抽象行为词 + 真实经历后缀（过滤主角人名等过窄词）
        branch_tokens = self._sanitize_query_tokens(_extract_tokens(chosen_label), prototype)
        branch_core = " ".join(branch_tokens[:3]) or chosen_label[:16].strip()

        ctx_blob = f"{intent.theme} {' '.join(intent.keywords)} {' '.join(pack.retrieval_words)}"
        ctx_tokens = self._sanitize_query_tokens(_extract_tokens(ctx_blob), prototype)
        ctx_core = " ".join(ctx_tokens[:2])

        queries: list[str] = []
        if ctx_core and branch_core:
            queries.append(f"{ctx_core} {branch_core} 真实经历".strip())
        elif branch_core:
            queries.append(f"{branch_core} 真实经历".strip())
        # 同题材生活/情感经历兜底词，防止微观动作过窄导致后续全军脱靶
        genre_anchor = " ".join(pack.retrieval_words[:2]).strip() or intent.theme[:12].strip()
        if genre_anchor:
            q_genre = f"{genre_anchor} {intent.tone[:8].strip()} 后来怎么样".strip()
            if q_genre not in queries:
                queries.append(q_genre)
        if branch_core:
            q3 = f"{branch_core} 后来怎么样".strip()
            if q3 not in queries:
                queries.append(q3)
        if not queries:
            queries = [f"{intent.theme[:16]} 后来怎么样 经历"]
        return queries[:3]

    async def evaluate_suitability(
        self,
        post: RawPostItem,
        chosen_label: str,
        context_before: ContinuityContext,
        prototype: ProtagonistPrototype,
        intent: Intent,
        *,
        is_custom: bool = False,
        topic_hint: str | None = None,
    ) -> tuple[bool, float, str]:
        """评估搜到的原帖是否适合作为当前分支后续的「情感/处境事件节拍」素材。"""
        text = (post.content_text or "").strip()
        if len(text) < 160:
            return False, 0.1, "原帖有效篇幅过短（不足 160 字），改由续写 Agent 直接推演"
        if post.story_signal < 0.35:
            return False, 0.15, "原帖真实叙事信号不足，改由续写 Agent 直接推演"

        pack = select_genre(intent)
        topic_source = f"{intent.theme} {' '.join(intent.keywords)} {' '.join(pack.retrieval_words)}".strip()
        # 开局锁定的主题优先：不能用某一章的分支文字临时改写整局题材，
        # 否则修仙局里一个"现实抉择"分支就会把考研帖判成同题材。
        intent_topic = topic_hint or infer_topic(topic_source, intent.theme)
        branch_topic = infer_topic(chosen_label, chosen_label)
        raw_topic = infer_topic(f"{post.title} {text[:600]}", post.title)

        # 非悬疑/恐怖题材防混入恐怖悬疑原帖（除非开局主题本身就是悬疑/恐怖）
        if (
            pack.genre_id in _NON_THRILLER_GENRES
            and raw_topic in ("horror", "suspense")
            and intent_topic not in ("horror", "suspense")
        ):
            return (
                False,
                0.14,
                f"原帖偏向「{raw_topic}」，会带偏当前「{pack.label}」主线基调，拒绝引入",
            )

        # 话题硬防线：防止恐怖/言情等主线误混进毫不相干的帖子，但允许玩家自定义/转向新话题命中对应帖子
        if (
            intent_topic is not None
            and raw_topic is not None
            and raw_topic != intent_topic
            and raw_topic != branch_topic
        ):
            return (
                False,
                0.18,
                f"原帖话题（{raw_topic}）与当前故事主线或分支方向偏离，拒绝强行拼接",
            )

        post_theme = (getattr(post, "theme", "") or "").strip()
        alias_themes = _TOPIC_ALIASES.get(intent_topic or "", set()) | _TOPIC_ALIASES.get(pack.genre_id, set())
        same_topic_or_theme = bool(
            (intent_topic is not None and raw_topic in {intent_topic, branch_topic})
            or (raw_topic is not None and raw_topic == pack.genre_id)
            or (post_theme and post_theme in alias_themes)
        )

        branch_tokens = self._sanitize_query_tokens(_extract_tokens(chosen_label), prototype)
        # 加入 2 字切分增强中文短动作与原帖正文的重合度判定（如“开咖啡馆”能匹配“咖啡”）
        expanded_branch = list(branch_tokens)
        for tok in branch_tokens:
            if len(tok) >= 4:
                for i in range(0, len(tok) - 1):
                    sub = tok[i : i + 2]
                    if sub not in _STOP_TOKENS and sub not in expanded_branch:
                        expanded_branch.append(sub)

        ctx_tokens = self._sanitize_query_tokens(
            _extract_tokens(
                f"{intent.theme} {' '.join(intent.keywords)} {' '.join(pack.retrieval_words)} "
                f"{' '.join(context_before.established_facts[-2:])}"
            ),
            prototype,
        )
        post_blob = f"{post.title} {text[:1000]}"

        branch_hits = sum(1 for tok in expanded_branch if tok in post_blob)
        ctx_hits = sum(1 for tok in ctx_tokens if tok in post_blob)

        branch_ratio = min(1.0, branch_hits / max(1, min(len(expanded_branch), 3)))
        ctx_ratio = min(1.0, ctx_hits / max(1, min(len(ctx_tokens), 5)))
        topic_bonus = 0.28 if same_topic_or_theme else 0.0
        signal_bonus = min(0.2, post.story_signal * 0.2)
        score = round(min(1.0, 0.15 + branch_ratio * 0.34 + ctx_ratio * 0.23 + topic_bonus + signal_bonus), 3)

        # 如果明确未命中分支关键动作也没有同题材支撑，不能凑数硬用
        if is_custom and branch_hits == 0 and not same_topic_or_theme:
            return (
                False,
                min(score, 0.35),
                "搜到的原帖未能覆盖你的自定义分支核心设定，由续写 Agent 按自由意图承接",
            )

        # 同题材且具备完整亲历叙事信号的原帖，允许「借关系节拍/情绪转折」嫁接，
        # 不苛求原帖也出现虚构道具名。
        deterministic_ok = (score >= 0.42 and (branch_hits >= 1 or same_topic_or_theme or ctx_hits >= 2)) or (
            same_topic_or_theme and score >= 0.38 and post.story_signal >= 0.45
        )
        if not deterministic_ok:
            return (
                False,
                score,
                f"候选原帖与当前分支上下文重合度不足（score={score}），交由续写 Agent 推进",
            )

        if self.llm.is_live and callable(getattr(self.llm, "chat_json", None)):
            try:
                user_prompt = (
                    f"故事题材与基调：{pack.label}（{intent.tone or pack.tone_hint}）\n"
                    f"主角：{prototype.name}（{prototype.identity}），OOC 红线：{prototype.ooc_redlines}\n"
                    f"已发生事实：{context_before.established_facts[-4:]}\n"
                    f"当前选择：「{chosen_label}」\n"
                    f"搜到的知乎原帖《{post.title}》前段内容：\n{text[:600]}\n\n"
                    "请从「事件节拍与关系转折嫁接」角度评估：\n"
                    "1. 原帖无需出现当前故事的具体物件名或地名；只要里面的关系变化、心理挣扎或现实阻力能自然嫁接到主角上述选择之后（不推翻已发生事实与人设），即可判 suitable: true；\n"
                    f"2. 若原帖明显与题材「{pack.label}」背道而驰（如恐怖悬疑/说教攻略混入言情局），或彻底无关无法嫁接，则判 suitable: false。\n"
                    '严格输出 JSON：{"suitable": true, "score": 0.78, "reason": "简短说明", "borrowed_detail": "一句话说明可借用的原帖具体经历细节（15-40字，写清具体场景、动作或冲突）"}'
                )
                llm_res = await self.llm.chat_json(
                    "你是严谨的互动叙事编辑，负责判定补充检索到的真实原帖是否适合作为事件节拍嫁接到当前剧情分叉。",
                    user_prompt,
                    temperature=0.1,
                    max_tokens=260,
                )
                if isinstance(llm_res, dict) and "suitable" in llm_res:
                    llm_ok = bool(llm_res.get("suitable"))
                    llm_score = float(llm_res.get("score") or score)
                    llm_reason = str(llm_res.get("reason") or "").strip() or (
                        "原帖情绪/事件节拍可自然嫁接" if llm_ok else "原帖与当前题材或语境存在偏差"
                    )
                    llm_detail = str(llm_res.get("borrowed_detail") or "").strip()
                    if llm_ok:
                        self._record_suitability_detail(
                            post.content_id,
                            llm_detail or self._fallback_borrowed_detail(post),
                        )
                    return llm_ok, round(max(0.0, min(1.0, llm_score)), 3), llm_reason
            except Exception as exc:  # noqa: BLE001
                logger.debug("BranchRetrievalAgent LLM 适配复核回退确定性判定: %s", exc)

        self._record_suitability_detail(post.content_id, self._fallback_borrowed_detail(post))
        return (
            True,
            score,
            f"命中适配原帖《{post.title[:22] or post.content_id}》（适配分 {score}），融合真实经历续写",
        )

    async def _evaluate_candidates(
        self,
        candidates: list[RawPostItem],
        chosen_label: str,
        context_before: ContinuityContext,
        prototype: ProtagonistPrototype,
        intent: Intent,
        *,
        is_custom: bool,
        topic_hint: str | None,
    ) -> list[tuple[RawPostItem, bool, float, str]]:
        if not candidates:
            return []
        tasks = [
            self.evaluate_suitability(
                cand,
                chosen_label,
                context_before,
                prototype,
                intent,
                is_custom=is_custom,
                topic_hint=topic_hint,
            )
            for cand in candidates
        ]
        results = await asyncio.gather(*tasks)
        return [
            (cand, ok, score, reason)
            for cand, (ok, score, reason) in zip(candidates, results)
        ]

    @staticmethod
    def _prioritize_zhihu_candidates(candidates: list[RawPostItem]) -> list[RawPostItem]:
        """同一检索结果中，优先把带有效知乎直达链接的帖子排在前面评估。"""
        with_url: list[RawPostItem] = []
        without_url: list[RawPostItem] = []
        for item in candidates:
            if zhihu_post_url(getattr(item, "url", "")):
                with_url.append(item)
            else:
                without_url.append(item)
        return with_url + without_url

    async def retrieve_suitable_post(
        self,
        chosen_label: str,
        context_before: ContinuityContext,
        prototype: ProtagonistPrototype,
        intent: Intent,
        *,
        exclude_content_ids: set[str],
        is_custom: bool = False,
        gap_override: Any | None = None,
        topic_hint: str | None = None,
    ) -> BranchRetrievalDecision:
        """执行「上文+分支梗概抽象造词 -> 站内/素材库搜 Top3 -> 节拍嫁接评估 -> 宽泛回捞」。

        `topic_hint` 是开局锁定的主题，检索与适配两处都用它，保证整局一把尺子。
        """
        p_name = (getattr(prototype, "name", "") or "").strip()
        hints = list(dict.fromkeys(
            q.strip() for q in (getattr(gap_override, "retrieval_hints", []) or [])
            if isinstance(q, str) and 6 <= len(q.strip()) <= 22
            and any(word in q for word in ("经历", "后来", "怎么办", "真实", "故事", "怎么样"))
            and (not p_name or p_name not in q)
        ))
        if not is_custom and getattr(gap_override, "source", "") == "branch_gap_llm" and len(hints) >= 2:
            queries = hints[:3]
        else:
            queries = await self.build_branch_queries(
                chosen_label, context_before, intent, is_custom=is_custom, prototype=prototype
            )
        # 主 Agent 读故事后派生的本选项缺口优先；否则规则派生
        gap = gap_override if gap_override is not None else derive_branch_gap(chosen_label, context_before, queries)
        if gap is not None and not getattr(gap, "retrieval_hints", None):
            gap.retrieval_hints = [q.strip() for q in queries if q and q.strip()][:5]

        posts, _meta = await search_sequel_posts(
            intent,
            queries,
            exclude_content_ids=exclude_content_ids,
            gap=gap,
            topic_hint=topic_hint,
            top_n=3,
        )
        prioritized = self._prioritize_zhihu_candidates(list(posts or []))[:3]
        assessed = await self._evaluate_candidates(
            prioritized,
            chosen_label,
            context_before,
            prototype,
            intent,
            is_custom=is_custom,
            topic_hint=topic_hint,
        )
        evaluated_ids = set(exclude_content_ids) | {cand.content_id for cand, *_ in assessed if cand.content_id}
        suitable: list[tuple[RawPostItem, float, str]] = [
            (cand, score, reason) for cand, ok, score, reason in assessed if ok
        ]
        has_verified_zhihu = any(bool(zhihu_post_url(cand.url)) for cand, _, _ in suitable)

        # 第一轮未命中带有效知乎直达链接的原帖时，追加 1 轮宽泛亲历词回捞，提高分支知乎命中率。
        if not has_verified_zhihu:
            pack = select_genre(intent)
            theme_core = re.sub(r"\s+", " ", str(intent.theme or pack.label)).strip()[:16]
            branch_tokens = self._sanitize_query_tokens(_extract_tokens(chosen_label), prototype)
            branch_brief = " ".join(branch_tokens[:2]).strip()
            broad_queries = [
                q
                for q in dict.fromkeys([
                    f"{theme_core} 真实经历 后来怎么样".strip(),
                    f"{pack.label} {branch_brief} 亲身经历".strip() if branch_brief else f"{pack.label} 亲身经历",
                ])
                if q and q not in queries
            ]
            if broad_queries:
                extra_raw, _extra_meta = await search_sequel_posts(
                    intent,
                    broad_queries,
                    exclude_content_ids=evaluated_ids,
                    gap=gap,
                    topic_hint=topic_hint,
                    top_n=3,
                )
                extra_candidates = self._prioritize_zhihu_candidates(
                    [p for p in (extra_raw or []) if p.content_id and p.content_id not in evaluated_ids]
                )[:2]
                if extra_candidates:
                    extra_assessed = await self._evaluate_candidates(
                        extra_candidates,
                        chosen_label,
                        context_before,
                        prototype,
                        intent,
                        is_custom=is_custom,
                        topic_hint=topic_hint,
                    )
                    assessed.extend(extra_assessed)
                    suitable.extend(
                        (cand, score, reason) for cand, ok, score, reason in extra_assessed if ok
                    )

        if not suitable:
            if not assessed:
                return BranchRetrievalDecision(
                    queries=queries,
                    matched=False,
                    source="none",
                    post=None,
                    suitability_score=0.0,
                    reason="未在知乎或素材库检索到不重复的适配原帖，启用续写 Agent 直推下段",
                    mode="llm_continuation_fallback",
                    gap=gap,
                )
            _, _, score, reason = assessed[0]
            return BranchRetrievalDecision(
                queries=queries,
                matched=False,
                source="none",
                post=None,
                suitability_score=score,
                reason=reason,
                mode="llm_continuation_fallback",
                gap=gap,
            )

        suitable.sort(
            key=lambda item: (1 if zhihu_post_url(item[0].url) else 0, item[1]),
            reverse=True,
        )
        post, score, reason = suitable[0]
        extra_posts = [p for p, _, _ in suitable[1:]]
        raw_src = post.retrieval_source if post.retrieval_source in _VALID_SOURCES else "local_corpus"
        src: Literal["live_cli", "live_api", "live_web", "local_corpus", "none"] = raw_src  # type: ignore[assignment]
        borrowed_detail = self._get_suitability_detail(post)
        return BranchRetrievalDecision(
            queries=queries,
            matched=True,
            source=src,
            post=post,
            extra_posts=extra_posts,
            suitability_score=score,
            reason=reason,
            borrowed_detail=borrowed_detail,
            mode="zhihu_matched_blend",
            gap=gap,
        )
