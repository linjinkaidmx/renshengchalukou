"""主题识别与检索门禁测试：修仙/恐怖局不能再抽到考研帖。

这些用例锁住的是"为什么会串味"的根因，方便以后调词表或放宽规则时
一眼看出有没有把主题硬门禁改坏。
"""

from __future__ import annotations

import asyncio
from types import SimpleNamespace

import pytest

from app.modules.retrieval import service as sa
from app.modules.story.models import Intent
from app.modules.story.agents.schemas import RawPostItem
from app.modules.story.agents.gap import TopicInferAgent


def _raw(pid: str, title: str, content: str, theme: str, vote: int = 10) -> dict:
    return {
        "id": pid,
        "title": title,
        "author": "匿名",
        "url": f"https://example.invalid/{pid}",
        "content": content,
        "vote": vote,
        "comment": 0,
        "theme": theme,
    }


_FANTASY = _raw(
    "f1", "宗门渡劫那晚",
    "我在宗门修行三年，每天天没亮就起来打坐，师兄说我根骨还算可以。"
    "后来渡劫那天雷劈下来，我咬牙撑住，掌心全是汗，衣服都被烧破了几个洞。"
    "那一瞬间我想过放弃，也想起师父说的话，人这一辈子总得有一次不回头。"
    "山下的村子被雷光照得雪亮，有孩子哭着喊娘，我听见了却不能分神。"
    "终于飞升的时候，我回头看那三年，苦是苦，可一步都没白走。",
    "fantasy", 50,
)
_KAOYAN = _raw(
    "k1", "二战考研上岸",
    "我考研两年，第一年差了十分，第二年把自己关在出租屋里猛攻专业课。"
    "后来复试过了，终于上岸，导师说我的基础还算扎实。"
    "那两年我几乎没回过家，每天清晨六点起床背英语一，晚上继续刷数二真题。"
    "出租屋的墙皮掉了好几块，我用透明胶带贴上，贴在床头的那张写着上岸。"
    "回头看那两年，苦是苦，可一步都没白走，研友都说我运气好。",
    "kaoyan", 99999,
)


def test_infer_topic_recognizes_fantasy_words() -> None:
    """词表必须认得玩家真实会说的"修仙/宗门/渡劫"，否则主题落空就会全库按热度捞。"""
    assert sa.infer_topic("我在宗门修行，后来渡劫飞升", "") == "fantasy"
    assert sa.infer_topic("我考研上岸，复试终于过了", "") == "kaoyan"


def test_strict_topic_never_returns_off_topic_candidates() -> None:
    """硬门禁：考研帖赞再高，也不能从备用池冒进修仙局。"""
    scored = sa._score_raw_candidates(
        [(_KAOYAN, "local_corpus"), (_FANTASY, "local_corpus")],
        Intent(theme="修仙", world="surreal", keywords=["宗门"]),
        ["宗门 后来怎么样了"],
        min_chars=120,
        allow_off_topic=False,
        min_results=3,
        topic_hint="fantasy",
        strict_topic=True,
    )
    assert [raw["id"] for _, raw, _, _ in scored] == ["f1"]


def test_non_strict_mode_still_keeps_backup_pool() -> None:
    """非开局路径保持旧行为，避免这次修复波及原有的兜底逻辑。"""
    scored = sa._score_raw_candidates(
        [(_KAOYAN, "local_corpus"), (_FANTASY, "local_corpus")],
        Intent(theme="修仙", world="surreal", keywords=["宗门"]),
        ["宗门 后来怎么样了"],
        min_chars=120,
        allow_off_topic=True,
        min_results=3,
    )
    assert len(scored) == 2


class _FakeLLM:
    def __init__(self, result: object | None = None, *, fail: bool = False) -> None:
        self.result = result
        self.fail = fail
        self.is_live = True

    async def chat_json(self, *_args, **_kwargs):
        if self.fail:
            raise RuntimeError("供应商挂了")
        return self.result


@pytest.mark.asyncio
async def test_topic_agent_falls_back_on_bad_or_failed_llm() -> None:
    """大模型不可用或返回乱值时必须返回 None，让关键词表接手，绝不阻塞开局。"""
    intent = Intent(theme="修仙", world="surreal", keywords=["宗门"])
    assert await TopicInferAgent(_FakeLLM(fail=True)).infer(intent) is None
    assert await TopicInferAgent(_FakeLLM({"topic": "not-a-topic"})).infer(intent) is None
    assert await TopicInferAgent(_FakeLLM({"topic": "fantasy"})).infer(intent) == "fantasy"


@pytest.mark.asyncio
async def test_opening_search_uses_llm_topic_even_without_keywords(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """关键词一个都不命中时，开局 LLM 判出的主题也要能挡住高赞考研帖。"""
    monkeypatch.setattr(
        sa, "get_settings",
        lambda: SimpleNamespace(
            enable_zhihu_cli=False, enable_web_fallback=False,
            persist_search_materials=False, has_zhihu_api=False,
            zhihu_api_keys=(),
        ),
    )

    async def no_api(*_args, **_kwargs):
        return []

    monkeypatch.setattr(sa, "_search_open_api", no_api)
    monkeypatch.setattr(sa, "load_local_corpus", lambda: [_FANTASY, _KAOYAN])

    async def done_topic() -> str:
        return "fantasy"

    fetched, top, meta = await search_initial(
        sa,
        Intent(theme="一扇门后的世界", world="surreal", keywords=["门"]),
        topic_task=asyncio.create_task(done_topic()),
    )
    assert meta["resolved_topic"] == "fantasy"
    assert [p.content_id for p in top] == ["f1"]
    assert all(p.content_id != "k1" for p in fetched)


async def search_initial(agent, intent, *, topic_task):
    """薄封装：固定开局检索的数量参数，测试只关心主题门禁。"""
    return await agent.search_initial_top3_posts(
        intent, fetch_count=5, top_k=3, topic_task=topic_task,
    )
