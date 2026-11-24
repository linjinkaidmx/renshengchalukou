"""游玩期分支动态二次检索子 Agent（BranchRetrievalAgent）：

结合「提前拼接（定基文原型+分支点规划）」与「边玩边搜（按当前分支再检索知乎真实经历）」：
1. 在玩家选中某个预设分支或提交自由文本自定义分支时，以上文梗概 + 分支梗概生成精准检索词；
2. 调用知乎/站外/本地检索（不重复已用原帖）；
3. 严格评估搜到的原帖是否适合融合进当前主线行文（话题相关性、真实度、无严重OOC与时间线抵触）；
4. 适合 -> 交由 ContinuationWriterAgent 融入该真实原帖续写；不适合或没搜到 -> 优雅回退 ContinuationWriterAgent 直接续写。
"""

from __future__ import annotations

import logging
import re
from typing import Any, Literal

from app.core.models import Intent
from app.core.pipeline._base import DynamicLLMAgent
from app.core.pipeline.schemas import (
    BranchRetrievalDecision,
    ContinuityContext,
    NarrativeGap,
    ProtagonistPrototype,
    RawPostItem,
)
from app.core.search_agent import _STOP_TOKENS, infer_topic, search_sequel_posts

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

    async def build_branch_queries(
        self,
        chosen_label: str,
        context_before: ContinuityContext,
        intent: Intent,
        *,
        is_custom: bool = False,
    ) -> list[str]:
        """根据上文梗概与当前选择/自定义分支梗概生成 2~3 条知乎检索词。"""
        recent_steps = "\n".join(
            f"- 第{ev.step_index}步「{ev.chosen_action}」：{ev.narrative_excerpt[-90:]}"
            for ev in context_before.past_events[-3:]
            if ev.chosen_action or ev.narrative_excerpt
        )
        facts_line = "；".join(context_before.established_facts[-4:])
        tail_excerpt = context_before.current_narrative[-180:].replace("\n", " ").strip()

        if self.llm.is_live and callable(getattr(self.llm, "chat_json", None)):
            try:
                user_prompt = (
                    f"故事主题：{intent.theme}（题材：{context_before.genre}）\n"
                    f"已发生上文轨迹：\n{recent_steps or '（开局阶段）'}\n"
                    f"已确证事实：{facts_line or '暂无'}\n"
                    f"刚发生的情节停在：{tail_excerpt}\n"
                    f"【主角即将执行的{'自由自定义' if is_custom else '分支'}抉择】：{chosen_label}\n\n"
                    "请生成 2~3 条适合在知乎搜索【做了这个决定之后真实经历会怎么发展】的口语化中文搜索词（每条 6~22 字）。\n"
                    '严格输出 JSON：{"queries": ["搜索词1", "搜索词2"]}'
                )
                data = await self.llm.chat_json(
                    "你是《人生岔路口》的游玩期动态检索词设计师，擅长把上文梗概与当前抉择转成真实知乎经历搜索词。",
                    user_prompt,
                    temperature=0.3,
                    max_tokens=320,
                )
                if isinstance(data, dict) and isinstance(data.get("queries"), list):
                    llm_qs = [
                        str(q).strip()
                        for q in data["queries"]
                        if isinstance(q, str) and len(str(q).strip()) >= 4
                    ][:3]
                    if llm_qs:
                        return llm_qs
            except Exception as exc:  # noqa: BLE001
                logger.debug("BranchRetrievalAgent LLM 造词回退确定性路径: %s", exc)

        # 确定性构造：上文核心锚点词 + 当前分支实词 + 知乎亲历后缀
        branch_tokens = _extract_tokens(chosen_label)
        branch_core = " ".join(branch_tokens[:3]) or chosen_label[:16].strip()

        ctx_blob = f"{intent.theme} {' '.join(intent.keywords)} {' '.join(context_before.established_facts[-2:])} {tail_excerpt[:100]}"
        ctx_tokens = _extract_tokens(ctx_blob)
        ctx_core = " ".join(ctx_tokens[:2])

        queries: list[str] = []
        if branch_core:
            queries.append(f"{branch_core} 真实经历".strip())
        if ctx_core and branch_core:
            q2 = f"{ctx_core} {branch_core} 后来怎么样".strip()
            if q2 not in queries:
                queries.append(q2)
        if chosen_label.strip():
            q3 = f"{chosen_label.strip()[:18]} 经历"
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
        """评估搜到的原帖是否适合作为当前分支后续的行文素材。"""
        text = (post.content_text or "").strip()
        if len(text) < 160:
            return False, 0.1, "原帖有效篇幅过短（不足 160 字），改由续写 Agent 直接推演"
        if post.story_signal < 0.35:
            return False, 0.15, "原帖真实叙事信号不足，改由续写 Agent 直接推演"

        topic_source = f"{intent.theme} {' '.join(intent.keywords)}".strip()
        # 开局锁定的主题优先：不能用某一章的分支文字临时改写整局题材，
        # 否则修仙局里一个"现实抉择"分支就会把考研帖判成同题材。
        intent_topic = topic_hint or infer_topic(topic_source, intent.theme)
        branch_topic = infer_topic(chosen_label, chosen_label)
        raw_topic = infer_topic(f"{post.title} {text[:600]}", post.title)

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

        branch_tokens = _extract_tokens(chosen_label)
        # 加入 2 字切分增强中文短动作与原帖正文的重合度判定（如“开咖啡馆”能匹配“咖啡”）
        expanded_branch = list(branch_tokens)
        for tok in branch_tokens:
            if len(tok) >= 4:
                for i in range(0, len(tok) - 1):
                    sub = tok[i : i + 2]
                    if sub not in _STOP_TOKENS and sub not in expanded_branch:
                        expanded_branch.append(sub)

        ctx_tokens = _extract_tokens(
            f"{intent.theme} {' '.join(intent.keywords)} {' '.join(context_before.established_facts[-3:])} {context_before.current_narrative[-180:]}"
        )
        post_blob = f"{post.title} {text[:1000]}"

        branch_hits = sum(1 for tok in expanded_branch if tok in post_blob)
        ctx_hits = sum(1 for tok in ctx_tokens if tok in post_blob)

        branch_ratio = min(1.0, branch_hits / max(1, min(len(expanded_branch), 3)))
        ctx_ratio = min(1.0, ctx_hits / max(1, min(len(ctx_tokens), 5)))
        topic_bonus = (
            0.2
            if (raw_topic is not None and raw_topic in {intent_topic, branch_topic})
            else 0.0
        )
        signal_bonus = min(0.2, post.story_signal * 0.2)
        score = round(min(1.0, 0.15 + branch_ratio * 0.38 + ctx_ratio * 0.25 + topic_bonus + signal_bonus), 3)

        # 如果明确未命中分支关键动作也没有上文/同话题支撑，不能凑数硬用
        if is_custom and branch_hits == 0 and raw_topic != branch_topic:
            return (
                False,
                min(score, 0.35),
                "搜到的原帖未能覆盖你的自定义分支核心设定，由续写 Agent 按自由意图承接",
            )

        deterministic_ok = score >= 0.42 and (
            branch_hits >= 1
            or (raw_topic is not None and raw_topic in {intent_topic, branch_topic})
            or ctx_hits >= 2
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
                    f"主角：{prototype.name}（{prototype.identity}），OOC 红线：{prototype.ooc_redlines}\n"
                    f"已发生事实：{context_before.established_facts[-4:]}\n"
                    f"当前选择：「{chosen_label}」\n"
                    f"搜到的知乎原帖《{post.title}》前段内容：\n{text[:600]}\n\n"
                    "判断这条原帖的剧情走向能否顺理成章融合到「你」做了上述选择后的下一段故事里，且不推翻已发生事实或主角人设。\n"
                    '严格输出 JSON：{"suitable": true, "score": 0.78, "reason": "简短说明"}'
                )
                llm_res = await self.llm.chat_json(
                    "你是严谨的互动叙事编辑，负责判定补充检索到的真实原帖是否适配当前剧情分叉。",
                    user_prompt,
                    temperature=0.1,
                    max_tokens=220,
                )
                if isinstance(llm_res, dict) and "suitable" in llm_res:
                    llm_ok = bool(llm_res.get("suitable"))
                    llm_score = float(llm_res.get("score") or score)
                    llm_reason = str(llm_res.get("reason") or "").strip() or (
                        "原帖与当前分叉方向契合" if llm_ok else "原帖与前文语境存在偏差"
                    )
                    return llm_ok, round(max(0.0, min(1.0, llm_score)), 3), llm_reason
            except Exception as exc:  # noqa: BLE001
                logger.debug("BranchRetrievalAgent LLM 适配复核回退确定性判定: %s", exc)

        return (
            True,
            score,
            f"命中适配原帖《{post.title[:22] or post.content_id}》（适配分 {score}），融合真实经历续写",
        )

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
        """执行「上文+分支梗概造词 -> 站内/素材库搜 Top1 -> 适配评估 -> 给出融合或回退决策」。

        `topic_hint` 是开局锁定的主题，检索与适配两处都用它，保证整局一把尺子。
        """
        # A live per-choice gap already knows the narrative and the concrete choice.
        # Reuse only qualified story-oriented search terms, otherwise retain the old planner.
        hints = list(dict.fromkeys(
            q.strip() for q in (getattr(gap_override, "retrieval_hints", []) or [])
            if isinstance(q, str) and 6 <= len(q.strip()) <= 22
            and any(word in q for word in ("经历", "后来", "怎么办", "真实", "故事", "怎么样"))
        ))
        if not is_custom and getattr(gap_override, "source", "") == "branch_gap_llm" and len(hints) >= 2:
            queries = hints[:3]
        else:
            queries = await self.build_branch_queries(
                chosen_label, context_before, intent, is_custom=is_custom
            )
        # 主 Agent 读故事后派生的本选项缺口优先；否则规则派生
        gap = gap_override if gap_override is not None else derive_branch_gap(chosen_label, context_before, queries)
        if gap is not None and not getattr(gap, "retrieval_hints", None):
            gap.retrieval_hints = [q.strip() for q in queries if q and q.strip()][:5]
        # 一次检索取回 2 篇（原来只取 1 篇），fetch_count 交给配置控制；
        # 两篇都过同一套适配评估，不适配的一律不喂给写手。
        posts, _meta = await search_sequel_posts(
            intent,
            queries,
            exclude_content_ids=exclude_content_ids,
            gap=gap,
            topic_hint=topic_hint,
            top_n=2,
        )
        if not posts:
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

        suitable: list[tuple[RawPostItem, float, str]] = []
        assessed: list[tuple[RawPostItem, bool, float, str]] = []
        for candidate in posts:
            ok, score, reason = await self.evaluate_suitability(
                candidate,
                chosen_label,
                context_before,
                prototype,
                intent,
                is_custom=is_custom,
                topic_hint=topic_hint,
            )
            assessed.append((candidate, ok, score, reason))
            if ok:
                suitable.append((candidate, score, reason))
        if not suitable:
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

        post, score, reason = suitable[0]
        extra_posts = [p for p, _, _ in suitable[1:]]
        raw_src = post.retrieval_source if post.retrieval_source in _VALID_SOURCES else "local_corpus"
        src: Literal["live_cli", "live_api", "live_web", "local_corpus", "none"] = raw_src  # type: ignore[assignment]
        return BranchRetrievalDecision(
            queries=queries,
            matched=True,
            source=src,
            post=post,
            extra_posts=extra_posts,
            suitability_score=score,
            reason=reason,
            mode="zhihu_matched_blend",
            gap=gap,
        )
