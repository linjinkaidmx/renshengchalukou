"""Catch 转折点子 Agent（TurningPointCatcherAgent）：

支持两种工作模式：
1. estimate 模式（素材收集阶段）：统计当前 collected_posts 的有效叙事字数与独立可分叉转折点数量，供故事完整性判断使用；
2. extract 模式（改写润色完成后）：从完整主干故事中精抽有序分支点清单（BranchPoint），
   每个分支点严格定义三要素：「之前发生了什么」「背景是什么」「什么情况下要做出这个选择」。
"""

from __future__ import annotations

import re
from uuid import uuid4

from app.modules.story.models import Intent
from app.modules.story.agents.base import DynamicLLMAgent
from app.modules.story.agents.schemas import (
    BranchPoint,
    ProtagonistPrototype,
    RawPostItem,
    TurningPointEstimate,
)
from app.infrastructure.llm import LLMCallError

_TIME_PROGRESS_RE = re.compile(
    r"(?:第二天|次日|后来|然后|不久|几周后|几个月后|半年后|一年后|月底|年底|转眼|到了|那天|当晚|随后|接下来)"
)
_TURN_SIGNAL_RE = re.compile(
    r"(?:结果|没想到|然而|但是|却|突然|直到|反而|偏偏|卡在|闹翻|崩了|决定|摊牌|拒绝|答应|发现|收到)"
)
_PREACHY_LINE_RE = re.compile(r"(?:首先你要|其次|具体如下|建议大家|总结一下|希望你|记住这几条)")


def _strip_noise_chars(posts: list[RawPostItem]) -> tuple[int, list[str]]:
    paragraphs: list[str] = []
    effective_chars = 0
    for p in posts:
        raw_paras = [ln.strip() for ln in re.split(r"\n+", p.content_text or "") if ln.strip()]
        if len(raw_paras) <= 1 and (p.content_text or "").strip():
            # 无换行长段按句拆组
            sents = [s.strip() for s in re.split(r"(?<=[。！？!?])", p.content_text.strip()) if len(s.strip()) >= 8]
            buf = ""
            for s in sents:
                buf += s
                if len(buf) >= 110:
                    raw_paras.append(buf)
                    buf = ""
            if buf:
                raw_paras.append(buf)
        for para in raw_paras:
            if _PREACHY_LINE_RE.search(para) and len(para) < 120:
                continue
            paragraphs.append(para)
            effective_chars += len(para)
    return effective_chars, paragraphs


class TurningPointCatcherAgent(DynamicLLMAgent):
    """Catch 转折点子 Agent：估算转折点数 & 精抽结构化分支选择点。"""

    role_name = "TurningPointCatcherAgent"

    async def estimate_turning_points(
        self,
        posts: list[RawPostItem],
        intent: Intent,
    ) -> TurningPointEstimate:
        """estimate 模式：判断已收集的故事帖子一共包含多少可分叉的转折点。"""
        effective_chars, paragraphs = _strip_noise_chars(posts)
        combined = "\n".join(paragraphs)
        has_timeline = len(_TIME_PROGRESS_RE.findall(combined)) >= 2 or len(posts) >= 2

        if self.llm.strict_required and posts:
            self.llm.ensure_live()
            posts_digest = "\n\n".join(
                f"【帖子 {i + 1}：《{p.title}》】\n{p.content_text[:1200]}"
                for i, p in enumerate(posts)
            )[:5500]
            user_prompt = (
                f"故事主题：{intent.theme}\n"
                f"已收集帖子数：{len(posts)}｜有效字数：{effective_chars}\n"
                f"{posts_digest}\n\n"
                "请统计上述故事素材中一共包含多少个【可以产生不同人生选择或局势拐点的独立转折点】（不含纯抒情和说教）。\n"
                "严格输出 JSON："
                '{"turning_point_count": 整数, "has_timeline_progression": true/false, "summaries": ["15字内转折点1", "..."]}'
            )
            data = await self.llm.chat_json(
                "你是《人生岔路口》的 Catch 转折点子 Agent，客观统计可分叉的转折节点数。",
                user_prompt,
                temperature=0.15,
                max_tokens=700,
                required_keys=("turning_point_count",),
            )
            if not isinstance(data, dict):
                raise LLMCallError("TurningPointCatcherAgent (estimate) 未能从 LLM 获取合法 JSON")
            summaries = [str(s).strip() for s in (data.get("summaries") or []) if str(s).strip()]
            raw_count = int(data.get("turning_point_count") or len(summaries))
            return TurningPointEstimate(
                count=max(1 if posts else 0, raw_count),
                turning_point_summaries=summaries,
                effective_chars=effective_chars,
                has_timeline_progression=bool(data.get("has_timeline_progression", has_timeline)),
                checked_by="llm",
            )

        # 确定性估算：按存在真实转折/时间推进的段落计数（单篇短帖 ~350 字通常计 1~2 个，不会虚高）
        summaries: list[str] = []
        for para in paragraphs:
            if len(para) < 35:
                continue
            has_signal = bool(_TURN_SIGNAL_RE.search(para) or _TIME_PROGRESS_RE.search(para))
            if has_signal or len(para) >= 160:
                summaries.append(para[:34].strip("，。； "))

        if posts and not summaries:
            summaries = [p.title[:28] or "初步局面出现变化" for p in posts]

        # 同时受有效字数约束：每 ~220 字至多支撑 1 个实质转折点（防止小段落虚标大量转折点）
        char_cap = max(1, effective_chars // 220) if posts else 0
        est_count = min(len(summaries), max(len(posts), char_cap)) if posts else 0
        return TurningPointEstimate(
            count=est_count,
            turning_point_summaries=summaries[:est_count],
            effective_chars=effective_chars,
            has_timeline_progression=has_timeline,
            checked_by="deterministic",
        )

    async def extract_branch_points(
        self,
        polished_story: str,
        target_count: int,
        intent: Intent,
        prototype: ProtagonistPrototype,
    ) -> list[BranchPoint]:
        """extract 模式：将改写润色后的长故事切分为有序分支点清单，完整记录三要素。"""
        target_n = max(1, target_count)
        segments = self._split_story_into_n_segments(polished_story, target_n)

        if self.llm.strict_required and polished_story.strip():
            self.llm.ensure_live()
            seg_preview = "\n\n".join(
                f"[片段 {i + 1}]\n{seg[:550]}" for i, seg in enumerate(segments)
            )[:6500]
            user_prompt = (
                f"主题：{intent.theme}｜主角：{prototype.name}（{prototype.identity or prototype.background}）\n"
                f"需要提取的有序分支点数量：{len(segments)}\n"
                f"已切分的润色故事段落：\n{seg_preview}\n\n"
                "请为每个片段末尾的岔路口抽取分支点定义（严格按顺序对应 1..N），每条必须完整回答三件事：\n"
                "1. what_happened_before: 之前发生了什么（紧邻该选择前的因果事件链）\n"
                "2. background: 背景是什么（当前时空、主角处境、人际/资金/现实约束）\n"
                "3. decision_trigger: 什么情况下要做出这个选择（此刻迫使主角拍板的直接导火索）\n"
                "4. canonical_direction: 原文接下来原本是怎么选的（简述 1 句）\n"
                "严格输出 JSON："
                '{"branch_points":[{"order":1,"what_happened_before":"...","background":"...","decision_trigger":"...","canonical_direction":"..."}]}'
            )
            data = await self.llm.chat_json(
                "你是 Catch 转折点子 Agent，精确提炼每个分支点的前提因果、背景与抉择触发情境。",
                user_prompt,
                temperature=0.2,
                max_tokens=2400,
            )
            if not isinstance(data, dict) or not isinstance(data.get("branch_points"), list):
                raise LLMCallError("TurningPointCatcherAgent (extract) 未能从 LLM 获取合法 JSON")

            raw_bps = {
                int(item.get("order") or (idx + 1)): item
                for idx, item in enumerate(data["branch_points"])
                if isinstance(item, dict)
            }
            out: list[BranchPoint] = []
            for idx, seg in enumerate(segments, start=1):
                item = raw_bps.get(idx) or {}
                anchor = self._last_sentence(seg)
                out.append(
                    BranchPoint(
                        branch_id=f"bp_{idx}_{uuid4().hex[:6]}",
                        order=idx,
                        segment_text=seg,
                        anchor_excerpt=anchor,
                        what_happened_before=str(item.get("what_happened_before") or self._default_before(segments, idx - 1)).strip(),
                        background=str(item.get("background") or self._default_background(prototype, intent)).strip(),
                        decision_trigger=str(item.get("decision_trigger") or anchor).strip(),
                        canonical_direction=str(item.get("canonical_direction") or "顺着当前压力做出取舍").strip(),
                    )
                )
            return out

        out = []
        for idx, seg in enumerate(segments):
            anchor = self._last_sentence(seg)
            next_seg_hint = segments[idx + 1][:60].strip() if idx + 1 < len(segments) else "步入最终结果收束"
            out.append(
                BranchPoint(
                    branch_id=f"bp_{idx + 1}_{uuid4().hex[:6]}",
                    order=idx + 1,
                    segment_text=seg,
                    anchor_excerpt=anchor,
                    what_happened_before=self._default_before(segments, idx),
                    background=self._default_background(prototype, intent),
                    decision_trigger=f"局面停在「{anchor[:68]}」，必须立刻给出明确反应",
                    canonical_direction=f"原脉络倾向顺着「{next_seg_hint}」推进",
                )
            )
        return out

    @staticmethod
    def _last_sentence(text: str) -> str:
        sents = [s.strip() for s in re.split(r"(?<=[。！？!?])", (text or "").strip()) if s.strip()]
        return (sents[-1] if sents else text[-80:]).strip()

    @staticmethod
    def _default_before(segments: list[str], idx: int) -> str:
        if idx <= 0:
            cur = segments[0] if segments else ""
            return f"开篇铺陈：{(cur[:90] or '主角刚陷入当前困境').replace(chr(10), ' ')}"
        prev_tail = segments[idx - 1][-70:].replace("\n", " ")
        cur_head = segments[idx][:80].replace("\n", " ")
        return f"承接前情「{prev_tail}」，随后发生了「{cur_head}」"

    @staticmethod
    def _default_background(prototype: ProtagonistPrototype, intent: Intent) -> str:
        constraints = "、".join(prototype.resource_constraints[:2]) or prototype.background or "现实资源受限"
        traits = "、".join(prototype.personality_traits[:2]) or "谨慎权衡"
        return f"主角{prototype.name}（{prototype.age}，性格{traits}），处境约束：{constraints}；主线围绕「{intent.theme[:36]}」展开。"

    @staticmethod
    def _split_story_into_n_segments(text: str, n: int) -> list[str]:
        paras = [p.strip() for p in re.split(r"\n\n+", (text or "").strip()) if p.strip()]
        if not paras:
            paras = ["你站在灯下理了理手头的近况，觉得不能再把眼前的决定往后拖了。"]

        # 如果段落少于 n，先按句拆分成更细单元
        if len(paras) < n:
            expanded: list[str] = []
            for p in paras:
                sents = [s.strip() for s in re.split(r"(?<=[。！？!?])", p) if s.strip()]
                if len(sents) >= 2:
                    expanded.extend(sents)
                else:
                    expanded.append(p)
            paras = expanded

        # 若仍少于 n，用平滑递进占位补充以确保分支点数量完整
        while len(paras) < n:
            paras.append(f"局势又往前挪了一步，摆在桌面上的线索与代价逼着你继续做出回应（第 {len(paras) + 1} 幕）。")

        if len(paras) == n:
            return paras

        # 均匀打包成 n 段
        segments: list[str] = []
        total = len(paras)
        for i in range(n):
            start = round(i * total / n)
            end = round((i + 1) * total / n)
            chunk = paras[start:end]
            if chunk:
                segments.append("\n\n".join(chunk))
        return segments or paras[:n]
