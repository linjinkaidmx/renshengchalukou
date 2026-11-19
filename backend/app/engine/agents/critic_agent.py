"""
CriticAgent（逻辑与时序督导 · 承载 Self-Improvement 自我反思优化能力）：
专门与 DirectorAgent 唱反调，拿三把硬尺子审查 Top 3 提案：
1. 防早熟跳步尺（绝不允许故事刚开头就选出近似结尾的切片或终局表述）
2. 防吃书冲突尺（检查切片是否与当前 active_tags 互斥或同一路径重复使用）
3. 防同质化尺（确保 3 个选项之间有真实张力区分，且不为空/保留 ID）
"""

from __future__ import annotations

import re

from app.engine.agents.base_agent import BaseAgent, LLMCallError
from app.engine.agents.director_agent import SliceProposal
from app.engine.schemas.blackboard_state import CriticVerdict, StorySnapshot

_PREMATURE_LABEL_RE = re.compile(r"大结局|终于上岸|尘埃落定|彻底结束|几年后")


class CriticAgent(BaseAgent):
    role_name = "CriticAgent"

    async def review_proposals(
        self,
        snapshot: StorySnapshot,
        proposals: list[SliceProposal],
    ) -> CriticVerdict:
        if not proposals:
            return CriticVerdict(approved=True)

        issues: list[str] = []
        rejected_ids: list[str] = []

        # 1. 确定性三尺审查
        seen_labels: set[str] = set()
        seen_slices: set[str] = set()
        for prop in proposals:
            cap = prop.slice_capsule

            # 尺子 1：防早熟跳步（早期水位禁止高压/高水位结尾型切片）
            if snapshot.current_phase < 0.28 and cap.phase_score >= 0.68:
                issues.append(
                    f"切片 {cap.slice_id} 水位过高 ({cap.phase_score})，当前仅处于初期 ({snapshot.current_phase})，存在明显跳步"
                )
                rejected_ids.append(cap.slice_id)
                continue

            if snapshot.current_phase < 0.45 and _PREMATURE_LABEL_RE.search(prop.choice_label):
                issues.append(f"选项「{prop.choice_label}」带有过早完结感，不符合当前进程")
                rejected_ids.append(cap.slice_id)
                continue

            # 尺子 2：防吃书冲突 & 防重复消费
            if cap.slice_id in snapshot.path_slice_ids or cap.slice_id in seen_slices:
                issues.append(f"切片 {cap.slice_id} 在当前分支路径上已出现过")
                rejected_ids.append(cap.slice_id)
                continue

            conflict_tags = [t for t in cap.incompatible_tags if t in snapshot.active_tags]
            if conflict_tags:
                issues.append(
                    f"切片 {cap.slice_id} 存在逻辑冲突：与当前状态 {conflict_tags} 互斥"
                )
                rejected_ids.append(cap.slice_id)
                continue

            # 尺子 3：防同质化与保留字检查
            if prop.choice_id == "custom" or not prop.choice_label.strip():
                issues.append("选项格式非法（禁止为空或保留ID custom）")
                rejected_ids.append(cap.slice_id)
                continue

            norm_label = re.sub(r"[\W_]+", "", prop.choice_label)
            if norm_label in seen_labels:
                issues.append(f"选项「{prop.choice_label}」与同层其它选项过于雷同")
                rejected_ids.append(cap.slice_id)
                continue

            seen_labels.add(norm_label)
            seen_slices.add(cap.slice_id)

        if rejected_ids:
            return CriticVerdict(
                approved=False,
                issues=issues,
                rejected_slice_ids=list(dict.fromkeys(rejected_ids)),
                replacement_suggestions="请剔除违背水位或状态互斥的切片，并确保 3 个选项走向形成明显分化",
            )

        # 2. 强制 LLM / Live LLM 模式下，执行语义连贯性抽查
        if self.llm.strict_required and len(proposals) >= 2:
            self.llm.ensure_live()
            summary = "\n".join(
                f"- {p.slice_capsule.slice_id}: {p.choice_label} -> {p.slice_capsule.turning_point[:60]}"
                for p in proposals
            )
            prompt = (
                f"当前水位={snapshot.current_phase}，已知标签={sorted(snapshot.active_tags)}\n"
                f"前情：{snapshot.summary_so_far[-300:]}\n"
                f"候选提案：\n{summary}\n"
                f"请严格检查是否存在明显逻辑悖论或过早结局感，返回 JSON："
                f'{{"approved": true/false, "rejected_slice_ids": [], "reason": "..."}}'
            )
            res = await self.llm.chat_json(
                "你是严苛的剧情逻辑督导 CriticAgent，只在发现严重跳步或逻辑硬伤时驳回。",
                prompt,
                temperature=0.1,
                max_tokens=400,
            )
            if not isinstance(res, dict):
                raise LLMCallError("CriticAgent 语义审查未能从 LLM 获取合法 JSON")
            if res.get("approved") is False:
                bad = [str(x) for x in (res.get("rejected_slice_ids") or [])]
                if bad:
                    return CriticVerdict(
                        approved=False,
                        issues=[str(res.get("reason") or "语义连贯性审查未通过")],
                        rejected_slice_ids=bad,
                        replacement_suggestions=str(res.get("reason") or ""),
                    )

        return CriticVerdict(approved=True)
