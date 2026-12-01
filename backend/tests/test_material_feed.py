"""素材投喂回归测试：备用帖要真递到写手眼前，配置里的数量要真生效。

用例锁住的是这次修复的两个根因，防止以后重构又把备用帖"捞回来扔抽屉里"。
"""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from app.modules.retrieval import service as sa
from app.modules.story.models import Intent, SourceDigest
from app.modules.retrieval import branch_retrieval as bra
from app.modules.story.agents.schemas import NarrativeGap, RawPostItem
from app.modules.story.agents.compose import _digest_text


def _post(pid: str, title: str, text: str) -> RawPostItem:
    return RawPostItem(
        content_id=pid, title=title, author_name="匿名",
        url=f"https://example.invalid/{pid}", content_text=text,
        vote_up_count=10, story_signal=0.8, retrieval_source="local_corpus",
    )


def test_body_is_story_rescues_late_first_person_but_blocks_promo() -> None:
    """放宽到全篇找"我"，但软文/观点标题不能借机混进候选池。"""
    late_first_person = "那天的会议开到很晚，走廊的灯一盏盏灭了。" * 16 + (
        "后来我走出大楼，终于松了一口气。"
    )
    assert "我" not in late_first_person[:300]
    assert sa.body_is_story(late_first_person, "real", "那天的会议") is True
    # 标题是观点/营销话术的，不能用"放宽"把它放进来
    assert sa.body_is_story(late_first_person, "real", "十大离职经验推荐") is False
    # 正文带采集标记的软文也不行
    assert sa.body_is_story("来源：网易新闻 " + late_first_person, "real", "那天的会议") is False
    # 原本前 300 字就有"我"的老故事，行为完全不变
    assert sa.body_is_story("我后来找到了工作，" * 40, "real", "随便什么标题？") is True


def test_digest_text_shows_backup_posts_to_writer() -> None:
    """有拆分稿时也不能忽略其余素材，否则备用帖等于白捞。"""
    digest = SourceDigest(
        summary="主帖梗概", outline="主帖大纲", characters="主帖人物",
        timeline="主帖时间线", rewrite_points="主帖改写点",
    )
    posts = [
        _post("top1", "主帖", "主帖原文细节"),
        _post("b1", "备用一", "备用一的独特细节"),
        _post("b2", "备用二", "备用二的独特细节"),
    ]
    text = _digest_text(digest, posts)
    assert "主帖梗概" in text
    assert "同主题补充素材2" in text and "备用一的独特细节" in text
    assert "同主题补充素材3" in text and "备用二的独特细节" in text


@pytest.mark.asyncio
async def test_branch_retrieval_keeps_second_suitable_post(monkeypatch: pytest.MonkeyPatch) -> None:
    """每章取 2 篇，只有两篇都适配时才把第二篇交给续写 Agent。"""
    p1 = _post("n1", "第一篇", "第一篇正文")
    p2 = _post("n2", "第二篇", "第二篇正文")

    async def fake_search(*_args, **_kwargs):
        return [p1, p2], {"breakdown": {"local_corpus": 2}}

    monkeypatch.setattr(bra, "search_sequel_posts", fake_search)

    class AlwaysFitAgent(bra.BranchRetrievalAgent):
        async def evaluate_suitability(self, *_args, **_kwargs):
            return True, 0.8, "适配"

    agent = AlwaysFitAgent()
    context = SimpleNamespace(
        past_events=[], established_facts=[], current_narrative="", genre="realistic"
    )
    prototype = SimpleNamespace(name="我", identity="修行者")
    gap = NarrativeGap(
        phase="branch", current_state="", what_happened="", missing="后续怎么走",
        gap_type="turn", retrieval_hints=[], source="branch_agent",
    )
    decision = await agent.retrieve_suitable_post(
        "继续往前走", context, prototype,
        Intent(theme="修仙", world="surreal", keywords=["宗门"]),
        exclude_content_ids=set(), topic_hint="fantasy", gap_override=gap,
    )
    assert decision.matched is True
    assert decision.post is not None and decision.post.content_id == "n1"
    assert [p.content_id for p in decision.extra_posts] == ["n2"]


@pytest.mark.asyncio
async def test_dynamic_refetch_count_config_is_used(monkeypatch: pytest.MonkeyPatch) -> None:
    """DYNAMIC_REFETCH_COUNT 以前是死配置，现在检索默认真的读它。"""
    counts: list[int] = []

    async def fake_api(_queries, count):
        counts.append(count)
        return []

    monkeypatch.setattr(
        sa, "get_settings",
        lambda: SimpleNamespace(
            enable_zhihu_cli=False, enable_web_fallback=False,
            persist_search_materials=False, has_zhihu_api=False,
            zhihu_api_keys=(), dynamic_refetch_count=3,
        ),
    )
    monkeypatch.setattr(sa, "_search_open_api", fake_api)
    monkeypatch.setattr(sa, "load_local_corpus", lambda: [])

    await sa.search_sequel_top1_post(
        Intent(theme="修仙", keywords=["宗门"]), ["宗门 后来怎么样了"],
        exclude_content_ids=set(),
    )
    assert counts == [3]
