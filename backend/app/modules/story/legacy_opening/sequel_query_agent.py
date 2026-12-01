"""续集搜索词生成子 Agent（SequelQueryAgent）：

当故事完整性评估未通过（转折点数字不足或故事起承转合不完整）时，
根据已收集故事的尾部停驻点与缺口，生成以“搜索这篇帖子接下来可能发生的事”为目的的知乎搜索词。
"""

from __future__ import annotations

import re

from app.modules.story.models import Intent
from app.modules.story.agents.base import DynamicLLMAgent
from app.modules.story.agents.schemas import CompletenessVerdict, RawPostItem
from app.infrastructure.llm import LLMCallError

_STAGE_QUERY_BANK: dict[str, list[list[str]]] = {
    "gaokao": [
        ["高考后的暑假 填报志愿 亲身经历", "高考完 暑假打工 录取纠结 经历"],
        ["大一新生 入学后 现实落差 经历", "大学第一年 转专业 社团迷茫 故事"],
        ["大学毕业 实习 转折 真实经历", "大二大三 找实习 人生分岔 经历"],
    ],
    "resign": [
        ["裸辞后 第二个月 空窗期 找工作 经历", "离职后 房租压力 面试被压薪 真实经历"],
        ["空窗期 接外包 副业 过渡 经历", "求职碰壁 降低预期 小公司入职 后来怎么样"],
        ["裸辞半年 重新上班 真实感受 后来"],
    ],
    "kaoyan": [
        ["二战考研 备考崩溃 坚持 经历", "考研初试前 模拟失利 挣扎 故事"],
        ["考研出分 调剂 还是 秋招保底 经历", "考研失败后 找工作 真实经历"],
        ["考研复试 上岸 还是 二战 后来怎么样"],
    ],
    "startup": [
        ["小成本创业 现金流见底 合伙人分歧 经历", "开店第二个月 亏钱 房东涨租 经历"],
        ["创业撑不下去 止损转让 还是 硬扛 经历", "摆摊开店 转型 扭亏 真实经历"],
        ["创业失败后 负债 重新打工 后来怎么样"],
    ],
    "romance": [
        ["恋爱 异地恋 吵架 冷战 真实经历", "暗恋 摊牌 之后 怎么样了"],
        ["分手后 拉黑 搬家 重新生活 经历", "感情出现现实阻碍 父母反对 怎么办 经历"],
        ["分手一年后 重逢 还是 彻底放下 经历"],
    ],
    "horror": [
        ["老房子 诡异经历 打听老住户 后来", "租房 灵异怪事 查监控 真实经历"],
        ["深夜异响 搬走 之后 还有怪事 经历", "民俗怪谈 亲身脱险 真实经历"],
        ["离开那栋楼 半年后 灵异 后续 经历"],
    ],
}


class SequelQueryAgent(DynamicLLMAgent):
    """续集搜索词生成子 Agent。"""

    role_name = "SequelQueryAgent"

    async def generate_sequel_queries(
        self,
        collected_posts: list[RawPostItem],
        verdict: CompletenessVerdict,
        intent: Intent,
        *,
        previous_queries: list[str] | None = None,
        round_index: int = 1,
    ) -> list[str]:
        prev_set = {q.strip() for q in (previous_queries or []) if q and q.strip()}
        last_post = collected_posts[-1] if collected_posts else None

        if self.llm.strict_required and last_post is not None:
            self.llm.ensure_live()
            user_prompt = (
                f"用户原始主题：{intent.theme}\n"
                f"当前是第 {round_index} 轮续集补搜。\n"
                f"最近一篇帖子《{last_post.title}》的结尾片段：\n{last_post.content_text[-450:]}\n\n"
                f"完整性评估诊断：\n"
                f"- 当前停驻点：{verdict.current_stop_point}\n"
                f"- 缺失阶段：{verdict.missing_stages}\n"
                f"- 建议续集推进方向：{verdict.sequel_direction}\n"
                f"- 之前已搜过的词（禁止重复）：{sorted(prev_set)}\n\n"
                "请生成 2~3 条适合在知乎站内搜索【这篇帖子接下来可能发生什么后续故事】的口语化真实经历搜索词。\n"
                "严格输出 JSON："
                '{"reasoning": "一句说明为什么接着搜这个阶段", "queries": ["搜索词1", "搜索词2", "搜索词3"]}'
            )
            data = await self.llm.chat_json(
                "你是《人生岔路口》的续集搜索词生成 Agent，擅长根据当前故事停驻点推断下一阶段人生经历搜索词。",
                user_prompt,
                temperature=0.35,
                max_tokens=500,
            )
            if not isinstance(data, dict) or not isinstance(data.get("queries"), list):
                raise LLMCallError("SequelQueryAgent 未能从 LLM 获取合法搜索词 JSON")
            raw_qs = [str(q).strip() for q in data["queries"] if str(q).strip()]
            fresh = [q for q in raw_qs if q not in prev_set][:3]
            if fresh:
                return fresh

        # 确定性续集词生成：识别主题阶段推进词库 + 结合末帖实词，确保每轮不重复
        all_text = " ".join(
            [
                intent.theme,
                " ".join(intent.keywords),
                verdict.current_stop_point,
                verdict.sequel_direction,
                last_post.title if last_post else "",
            ]
        )
        bucket_key = ""
        if any(k in all_text for k in ("高考", "高中", "志愿", "大学", "大一")):
            bucket_key = "gaokao"
        elif any(k in all_text for k in ("裸辞", "辞职", "离职", "大厂", "加班", "空窗")):
            bucket_key = "resign"
        elif any(k in all_text for k in ("考研", "二战", "复试", "调剂")):
            bucket_key = "kaoyan"
        elif any(k in all_text for k in ("创业", "开店", "合伙", "摆摊")):
            bucket_key = "startup"
        elif any(k in all_text for k in ("恋爱", "分手", "暗恋", "异地", "感情")):
            bucket_key = "romance"
        elif any(k in all_text for k in ("恐怖", "灵异", "老屋", "弹珠", "诡异", "鬼")):
            bucket_key = "horror"

        candidates: list[str] = []
        if bucket_key:
            rounds_list = _STAGE_QUERY_BANK[bucket_key]
            for offset in range(len(rounds_list)):
                idx = (round_index - 1 + offset) % len(rounds_list)
                candidates.extend(rounds_list[idx])

        kw_base = " ".join(intent.keywords[:2]) or re.sub(r"[^\u4e00-\u9fa5A-Za-z0-9]+", " ", intent.theme)[:12].strip()
        if verdict.sequel_direction:
            candidates.append(f"{kw_base} {verdict.sequel_direction[:14]} 真实经历".strip())
        candidates.append(f"{kw_base} 后来怎么样了 第{round_index + 1}阶段 经历".strip())
        candidates.append(f"{kw_base} 转折 后果 亲身经历".strip())

        out: list[str] = []
        for q in candidates:
            norm = " ".join(q.split())
            if norm and norm not in prev_set and norm not in out:
                out.append(norm)
            if len(out) >= 3:
                break
        return out or [f"{kw_base} 后续真实经历 第{round_index}轮"]
