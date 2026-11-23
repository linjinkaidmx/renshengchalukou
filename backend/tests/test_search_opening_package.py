"""开局搜索新产物测试：Top1 原文 + 叙述式拆分 + 备用池。"""

from __future__ import annotations

import pytest

from app.core import main_agent as ma
from app.core import search_agent as sa
from app.core.models import Intent
from app.core.pipeline.schemas import NarrativeGap, RawPostItem


def _post(pid: str, title: str, text: str) -> RawPostItem:
    return RawPostItem(
        content_id=pid,
        title=title,
        author_name="匿名",
        url=f"https://www.zhihu.com/question/1/answer/{pid}",
        content_text=text,
        vote_up_count=10,
        comment_count=2,
        story_signal=0.8,
        retrieval_source="live_api",
        theme="职场转型",
    )


def _fixture_posts() -> list[RawPostItem]:
    texts = [
        "那天我把工牌交回去。\n\n卡里只剩三万二。\n\n房东催我交房租。\n\n我开始算后面的出路。",
        "离职那天天气很好。\n\n我先睡了三天。\n\n然后更新简历。\n\n面试让我很疲惫。",
        "我做了五年运营。\n\n老板说再想想。\n\n同事提醒我别冲动。\n\n我还是递了辞呈。",
        "回家路上我买了两瓶水。\n\n母亲打电话来。\n\n她问我钱够不够。\n\n我说够。",
        "空窗第二个月。\n\n我去见了一个老朋友。\n\n他劝我先歇一歇。\n\n我点头。",
    ]
    return [_post(f"p{i+1}", f"真实经历{i+1}", text) for i, text in enumerate(texts)]


@pytest.mark.asyncio
async def test_search_opening_package_returns_top1_digest_and_backup(monkeypatch: pytest.MonkeyPatch) -> None:
    posts = _fixture_posts()

    async def fake_search(*_args, **_kwargs):
        return posts, posts[:3], {"queries": ["裸辞"], "breakdown": {"live_api": 5}}

    monkeypatch.setattr(sa, "search_initial_top3_posts", fake_search)

    class FakeLLM:
        is_live = True

        async def chat_json(self, *_args, **_kwargs):
            return {
                "summary": "一个裸辞后算账的人",
                "outline": "交工牌 → 算存款 → 被催租 → 想出路",
                "characters": "我、房东、老板、母亲",
                "timeline": "先离职，再算账，最后重新出发",
                "rewrite_points": "交工牌、接房东电话、是否向母亲说实话",
                "quote_anchors": [
                    {"paragraph_index": 2, "quote": "卡里只剩三万二", "why": "出处"}
                ],
            }

    gap = NarrativeGap(
        phase="opening",
        current_state="刚离开公司",
        what_happened="递了辞呈",
        missing="下一步靠什么撑住生活",
        gap_type="motivation",
        retrieval_hints=["裸辞 存款"],
        must_not=["鸡汤"],
    )
    tables = {
        "user_facts": {"story_wish": "裸辞后的选择", "tone": "冷静", "avoid": "说教"},
        "derived": {"genre": "realistic", "retrieval_queries": ["裸辞", "存款"]},
        "locks": {"immutable": ["第二人称"], "anchored": {"protagonist_snapshot": {"age": "28岁"}}},
    }

    package = await sa.search_opening_package(
        Intent(theme="裸辞后的选择", tone="冷静", genre="realistic"),
        gap=gap,
        llm=FakeLLM(),
        blueprint_tables=tables,
    )

    assert package.top1 is not None
    assert package.top1.content_id == "p1"
    assert [p.content_id for p in package.backup] == ["p2", "p3", "p4", "p5"]
    assert package.digest is not None
    assert package.digest.mode == "llm"
    assert package.digest.summary == "一个裸辞后算账的人"
    assert package.digest.quote_anchors[0].quote == "卡里只剩三万二"
    assert package.meta["digest_mode"] == "llm"
    assert package.meta["backup_count"] == 4
    assert package.meta["top1_content_id"] == "p1"


@pytest.mark.asyncio
async def test_search_opening_package_falls_back_to_rule_digest(monkeypatch: pytest.MonkeyPatch) -> None:
    posts = _fixture_posts()

    async def fake_search(*_args, **_kwargs):
        return posts, posts[:3], {"queries": ["裸辞"], "breakdown": {"local_corpus": 5}}

    monkeypatch.setattr(sa, "search_initial_top3_posts", fake_search)

    class DeadLLM:
        is_live = False

        async def chat_json(self, *_args, **_kwargs):
            raise AssertionError("非 live LLM 不应被调用")

    package = await sa.search_opening_package(
        Intent(theme="裸辞后的选择", genre="realistic"),
        llm=DeadLLM(),
    )

    assert package.top1 is not None
    assert package.digest is not None
    assert package.digest.mode == "rule_based"
    assert all([
        package.digest.summary,
        package.digest.outline,
        package.digest.characters,
        package.digest.timeline,
        package.digest.rewrite_points,
    ])
    assert package.meta["digest_mode"] == "rule_based"


@pytest.mark.asyncio
async def test_quick_open_stream_uses_search_package_digest(monkeypatch: pytest.MonkeyPatch) -> None:
    posts = _fixture_posts()
    digest = sa.SourceDigest(
        summary="裸辞后的第一笔账",
        outline="交工牌 → 算存款 → 被催租",
        characters="我、房东、母亲",
        timeline="离职后开始算账",
        rewrite_points="是否继续投简历",
        mode="llm",
    )
    package = sa.OpeningSearchPackage(
        top1=posts[0],
        digest=digest,
        backup=posts[1:],
        meta={"breakdown": {"live_api": 1}, "digest_mode": "llm", "backup_count": 4},
    )

    async def fake_package(*_args, **_kwargs):
        return package

    monkeypatch.setattr(ma, "search_opening_package", fake_package)

    captured: dict[str, str] = {}

    class FakeStreamLLM:
        async def stream_text(self, system: str, user: str, **_kwargs):
            captured["system"] = system
            captured["user"] = user
            for chunk in (
                "你在出租屋里算着账。\n\n"
                "窗外的天亮了。\n\n"
                "你决定先给母亲回电话。"
                "掌心的纸条被捏皱。"
                "<<<CHOICES>>>\n"
                "先回电话｜把家里的担心先接住\n"
                "先投简历｜用行动压住慌张\n"
                "先算清账｜把底线摆到桌面上"
            ):
                yield chunk

    agent = ma.MainAgent(llm=FakeStreamLLM(), enable_prefetch=False)
    run = agent.create_run(Intent(theme="裸辞后的选择", genre="realistic", duration_estimate="short"))

    events = [event async for event in agent.quick_open_stream(run)]

    assert run.opening_search is package
    assert run.tree.root_id
    node = run.tree.nodes[run.tree.root_id]
    assert node is not None
    assert node.source_ids == ["p1"]
    assert all(c.source_id == "p1" for c in node.choices)
    assert "裸辞后的第一笔账" in captured["user"]
    assert "交工牌 → 算存款 → 被催租" in captured["user"]
    assert any(e.get("event") == "done" for e in events)
