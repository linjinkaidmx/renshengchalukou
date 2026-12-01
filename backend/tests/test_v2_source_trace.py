"""Attribution: link-safe Zhihu posts vs AI prediction and degraded retrieval."""
from __future__ import annotations

import pytest

from app.modules.story.service import MainAgent
from app.modules.story.models import Intent, StoryNode, StoryTree
from app.modules.story.agents.schemas import RawPostItem, StoryBlueprint
from app.common.text_utils import source_card, zhihu_post_url


def _post(sid: str, *, kind: str, url: str) -> RawPostItem:
    return RawPostItem(
        content_id=sid,
        title="转行后发生的一件事",
        author_name="真实答主" if kind != "llm_generated" else "AI 预测生成",
        url=url,
        content_text=("去年我离职以后先做了一个月准备。后来遇到了新的项目，"
                      "经历一次失败，最终确定下一步方向。") * 15,
        story_signal=0.92,
        retrieval_source=kind,
    )


def test_zhihu_url_validation_and_ai_never_claims_original_post():
    answer = "https://www.zhihu.com/question/123/answer/456"
    article = "https://zhuanlan.zhihu.com/p/456"
    assert zhihu_post_url(answer) == answer
    assert zhihu_post_url(article) == article
    assert not zhihu_post_url("https://www.zhihu.com.evil.invalid/question/1/answer/2")
    assert not zhihu_post_url("https://www.zhihu.com/question/123")
    assert not zhihu_post_url("javascript:alert(1)")
    assert not zhihu_post_url("http://www.zhihu.com/question/123/answer/456")
    assert not zhihu_post_url("https://evil.invalid/p/123")

    live = source_card(_post("post-live", kind="live_api", url=answer))
    assert live["origin_kind"] == "zhihu_post"
    assert live["url"] == answer
    ai = source_card(_post("llm-pred-001", kind="llm_generated", url=answer))
    assert ai["origin_kind"] == "ai_prediction"
    assert ai["url"] == ""
    unknown = source_card(_post("local-no-link", kind="local_corpus", url=""))
    assert unknown["origin_kind"] == "unverified"
    assert unknown["url"] == ""


def test_played_path_collects_only_safe_real_links_and_marks_ai():
    agent = MainAgent(enable_prefetch=False)
    run = agent.create_run(Intent(theme="毕业后转行"))
    real = _post(
        "original-1", kind="live_api",
        url="https://www.zhihu.com/question/123/answer/456",
    )
    ai = _post("llm-pred-2", kind="llm_generated", url="")
    invalid = _post("no-direct-post", kind="local_corpus", url="https://zhihu.com/question/999")
    root = StoryNode(
        node_id="root", run_id=run.run_id, path_id="root",
        source_ids=[real.content_id, ai.content_id, invalid.content_id],
        source_refs=[source_card(p) for p in (real, ai, invalid)],
    )
    run.tree = StoryTree(run_id=run.run_id, root_id=root.node_id, current_node_id=root.node_id)
    run.tree.add(root)
    run.blueprint = StoryBlueprint(
        base_post=real, collected_posts=[real, ai, invalid],
    )
    refs = agent.collect_sources(run)
    by_id = {r["source_id"]: r for r in refs}
    assert len(by_id) == 3
    assert by_id["original-1"]["origin_kind"] == "zhihu_post"
    assert by_id["original-1"]["url"].startswith("https://www.zhihu.com")
    assert by_id["llm-pred-2"]["origin_kind"] == "ai_prediction"
    assert not by_id["llm-pred-2"]["url"]
    assert by_id["no-direct-post"]["origin_kind"] == "unverified"
    assert not by_id["no-direct-post"]["url"]


@pytest.mark.asyncio
@pytest.mark.parametrize("succeeds", [True, False], ids=["online-retrieval-success-mocked", "search-failure-fallback"])
async def test_opening_retrieval_success_and_failure_keep_provenance(monkeypatch, succeeds):
    monkeypatch.setenv("STRICT_LLM", "false")
    monkeypatch.setenv("DEEPSEEK_API_KEY", "")
    monkeypatch.setenv("ARK_API_KEY", "")
    monkeypatch.setenv("ENABLE_ZHIHU_CLI", "false")
    monkeypatch.setenv("ENABLE_WEB_FALLBACK", "false")
    agent = MainAgent(enable_prefetch=False)
    run = agent.create_run(Intent(theme="转行真实经历", duration_estimate="5分钟"))
    answer = "https://www.zhihu.com/question/123/answer/456"
    posts = [_post(f"live-{n}", kind="live_api", url=answer.replace("456", str(n+456))) for n in range(3)]

    async def fake_search(*_args, **_kwargs):
        if succeeds:
            return posts, posts, {"breakdown": {"live_api": 3}, "degraded": False}
        return [], [], {"breakdown": {}, "degraded": True}

    monkeypatch.setattr("app.modules.story.service.search_initial_top3_posts", fake_search)
    openings = await agent.prepare_openings(run)
    assert len(openings) == 3
    assert run.blueprint is not None
    if succeeds:
        cards = [source_card(p) for p in run.blueprint.candidate_posts.values()]
        assert any(c["origin_kind"] == "zhihu_post" and c["url"] for c in cards)
        assert all(c["origin_kind"] == "zhihu_post" for c in cards)
    else:
        cards = [source_card(p) for p in run.blueprint.candidate_posts.values()]
        assert cards and all(c["origin_kind"] == "ai_prediction" for c in cards)
        assert all(c["url"] == "" for c in cards)
        assert run.blueprint.retrieval_diagnostics[0]["degraded"] is True
