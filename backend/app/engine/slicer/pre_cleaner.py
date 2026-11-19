"""
规则预清洗器 (PreCleaner)：
在进入 SlicerAgent 之前，先用确定性规则剥离知乎长文中的目录规划、纯说教方法论和序号清单噪音 (NOISE)，
保留真正带有时间推进和个人亲历感的自然段。
"""

from __future__ import annotations

import re

from app.engine.protocols import ZhihuPostRef

# 纯说教/干货清单开头正则
_NOISE_PREFIX_RE = re.compile(
    r"^\s*(?:"
    r"[一二三四五六七八九十]+、|"
    r"（[一二三四五六七八九十]+）|"
    r"\([一二三四五六七八九十]+\)|"
    r"[1-9]\d*[、\.）\)]|"
    r"(?:首先|其次|再次|最后|综上|总结如下|第一|第二|第三|建议如下|核心看|具体的内容规划如下)[，,：:]"
    r")"
)

# 广告/引流/教程推销特征
_AD_RE = re.compile(r"(?:关注公众号|私信我|扫码|加群|总群\d+|只送不卖|SaaS\s*系统|教程.*免费)")

# 亲历叙事词（仅保留强第一人称与时间跃迁词，避免"自己的经验"等说教词汇误命中）
_EXPERIENCE_HINT_RE = re.compile(
    r"(?:我|当时|那年|那天|那会儿|第二天|头两周|第[一二三四五六七八九十]个月|半年后|后来|结果|没想到|终于|突然)"
)
_TUTORIAL_TONE_RE = re.compile(r"(?:你要学会|你应该|建议如下|注意|梳理|规划如下|方法论|核心在于)")


def clean_and_split_paragraphs(post: ZhihuPostRef) -> list[str]:
    """
    将知乎帖子正文拆分为干净的亲历叙事段落列表：
    1. 过滤纯说教清单 (NOISE) 与引流广告段；
    2. 合并过短的碎句，确保每段保留足量叙事上下文。
    """
    raw_lines = [line.strip() for line in post.content_text.splitlines() if line.strip()]
    kept: list[str] = []

    for para in raw_lines:
        if _AD_RE.search(para) and len(para) < 160:
            continue

        # 命中清单/方法论标题，或出现明显说教口吻且缺乏个人亲历叙事信号 -> 视为 NOISE 剔除
        is_list_heading = bool(_NOISE_PREFIX_RE.match(para))
        has_story_signal = bool(_EXPERIENCE_HINT_RE.search(para))
        if (is_list_heading or _TUTORIAL_TONE_RE.search(para)) and not has_story_signal and len(para) < 150:
            continue

        # 若整段是纯粹“第X点建议/方法论”且全段无人称/事件进展 -> 剔除
        if is_list_heading and para.count("应该") + para.count("建议") + para.count("需要") >= 2 and "我" not in para:
            continue

        if kept and len(kept[-1]) < 30:
            kept[-1] = f"{kept[-1]}\n{para}"
        else:
            kept.append(para)

    # 如果过滤后过少，回退保留非广告原始段落，防止把整篇帖删空
    if not kept and raw_lines:
        kept = [p for p in raw_lines if not _AD_RE.search(p)][:8]

    return kept
