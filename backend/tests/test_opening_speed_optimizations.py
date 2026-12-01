"""第一幕提速优化契约测试：分级深度思考、账本直出与原帖拆解缓存。"""
from __future__ import annotations

import asyncio
import json

from app.modules.story.models import Intent, Ledger, PersonRecord, SpeechSegment
from app.modules.story.agents.schemas import RawPostItem
from app.modules.retrieval.service import build_source_digest
from app.modules.voice.speech_parser import attribute_speech_segments_with_llm


def test_attribute_speech_segments_tiered_thinking_for_multi_speaker_complex_batch() -> None:
    """3+ 人同场（>=2 名非主角）且同批 >=4 句对白时触发深度思考并细拆为 <=10 张/批；
    而 2 人简单场景走 disable_thinking=True 极速直出。"""
    calls: list[dict] = []

    class _SpyTierLLM:
        is_live = True

        async def chat_json(self, system: str, user: str, **kwargs):
            payload = json.loads(user)
            cards = payload["cards"]
            calls.append(
                {
                    "count": len(cards),
                    "enable_thinking": kwargs.get("enable_thinking"),
                    "disable_thinking": kwargs.get("disable_thinking"),
                    "max_tokens": kwargs.get("max_tokens"),
                }
            )
            return {
                "cards": [
                    {
                        "idx": c["idx"],
                        "beat_type": c["hint_type"],
                        "speaker": "林晚" if c["hint_type"] == "dialogue" else "",
                        "gender": "female" if c["hint_type"] == "dialogue" else "neutral",
                    }
                    for c in cards
                ]
            }

    # 1) 复杂多人场景：主角 + 2 名配角，共 15 张同页卡且含 6 句对白 -> 启用思考并拆为 <=10 张/批
    complex_ledger = Ledger(
        persons=[
            PersonRecord(person_id="p_pro", name="陈屿", role="protagonist", gender="男", locked=True),
            PersonRecord(person_id="p_a", name="林晚", role="配角", gender="女"),
            PersonRecord(person_id="p_b", name="周予安", role="配角", gender="男"),
        ]
    )
    complex_segs = [
        SpeechSegment(
            segment_id=f"seg-{i}",
            page_index=0,
            order=i + 1,
            speaker_type="character" if i < 6 else "narrator",
            character_id="p_a" if i < 6 else None,
            speaker_name="林晚" if i < 6 else None,
            beat_type="dialogue" if i < 6 else "narration",
            text=f"第 {i} 句内容",
        )
        for i in range(15)
    ]
    asyncio.run(
        attribute_speech_segments_with_llm(
            _SpyTierLLM(),
            pages=["走廊里三个人同时开口说话。"],
            segments=complex_segs,
            ledger=complex_ledger,
            path_id="root",
        )
    )
    assert len(calls) == 2
    assert all(c["enable_thinking"] is True for c in calls)
    assert all(c["count"] <= 10 for c in calls)
    assert all(c["max_tokens"] >= 6144 for c in calls)

    # 2) 常规双人场景：主角 + 1 名配角 -> 关闭思考并显式传 disable_thinking=True
    calls.clear()
    simple_ledger = Ledger(
        persons=[
            PersonRecord(person_id="p_pro", name="陈屿", role="protagonist", gender="男", locked=True),
            PersonRecord(person_id="p_a", name="林晚", role="配角", gender="女"),
        ]
    )
    simple_segs = [
        SpeechSegment(
            segment_id=f"s-{i}",
            page_index=0,
            order=i + 1,
            speaker_type="character",
            character_id="p_a",
            speaker_name="林晚",
            beat_type="dialogue",
            text=f"对白 {i}",
        )
        for i in range(6)
    ]
    asyncio.run(
        attribute_speech_segments_with_llm(
            _SpyTierLLM(),
            pages=["两人并肩走着。"],
            segments=simple_segs,
            ledger=simple_ledger,
            path_id="root",
        )
    )
    assert len(calls) == 1
    assert calls[0]["enable_thinking"] is False
    assert calls[0]["disable_thinking"] is True
    assert calls[0]["max_tokens"] == 2000


def test_build_source_digest_sqlite_cache_hits_and_invalidates(tmp_path) -> None:
    """build_source_digest 命中 SQLite 缓存时不再重复调用 LLM；原文变化后自动重新拆解。"""
    db_path = tmp_path / "digest_cache.db"

    class _CountingLLM:
        is_live = True
        calls = 0

        async def chat_json(self, system: str, user: str, **kwargs):
            self.calls += 1
            return {
                "summary": f"梗概-{self.calls}",
                "outline": "1. 主角遇到转折",
                "characters": "主角与同事",
                "timeline": "当天夜里做出决定",
                "rewrite_points": "保留现场对话细节",
                "quote_anchors": [],
            }

    llm = _CountingLLM()
    intent = Intent(theme="职场", genre="realistic")
    post_v1 = RawPostItem(
        content_id="post-cache-001",
        title="加班到凌晨决定递交辞呈",
        content_text="第一段：凌晨两点收到消息。\n\n第二段：决定第二天提出离职。",
    )
    d1 = asyncio.run(build_source_digest(post_v1, intent=intent, llm=llm, cache_db_path=db_path))
    assert d1.mode == "llm"
    assert d1.summary == "梗概-1"
    assert llm.calls == 1

    # 同 content_id + 同正文 -> 直接命中 SQLite 缓存，LLM 调用次数不增加
    d2 = asyncio.run(build_source_digest(post_v1, intent=intent, llm=llm, cache_db_path=db_path))
    assert d2.mode == "llm"
    assert d2.summary == "梗概-1"
    assert llm.calls == 1

    # 正文变化后哈希变化 -> 重新触发一次 LLM 拆解
    post_v2 = RawPostItem(
        content_id="post-cache-001",
        title="加班到凌晨决定递交辞呈",
        content_text="第一段：全新的修订版本正文，内容完全不同。\n\n第二段：决定留下来先稳住。",
    )
    d3 = asyncio.run(build_source_digest(post_v2, intent=intent, llm=llm, cache_db_path=db_path))
    assert d3.mode == "llm"
    assert d3.summary == "梗概-2"
    assert llm.calls == 2
