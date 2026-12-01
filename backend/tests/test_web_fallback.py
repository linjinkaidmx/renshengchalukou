# -*- coding: utf-8 -*-
"""站外搜索兜底的纯函数测试（不联网）。"""

from __future__ import annotations

from app.infrastructure import zhihu_client as wf


def test_parse_results_keeps_real_urls_and_skips_baidu_redirects():
    html = """
    <div class="result" mu="https://www.163.com/dy/article/a.html"><h3><a>裸辞半年真实经历</a></h3></div>
    <div class="result" mu="https://www.baidu.com/link?url=abc"><h3><a>跳转页</a></h3></div>
    <div class="result" mu="https://www.jianshu.com/p/xyz"><h3><a>裸辞一年我收获了什么</a></h3></div>
    """
    results = wf._parse_results(html)

    assert [item["url"] for item in results] == [
        "https://www.163.com/dy/article/a.html",
        "https://www.jianshu.com/p/xyz",
    ]
    assert results[0]["title"] == "裸辞半年真实经历"


def test_trim_boilerplate_removes_nav_title_and_author():
    content = (
        "百度一下百度首页登录搜索复制"
        "不要冲动选择裸辞，表姐月薪六千上半年贸然离职"
        "人间冷暖故事\n那天晚上表姐给我打电话，响了两声就挂了。"
    )
    title = "不要冲动选择裸辞,表姐月薪六千上半年贸然离职"

    trimmed = wf._trim_boilerplate(content, title)

    assert trimmed.startswith("那天晚上表姐给我打电话")
    assert "百度一下" not in trimmed
    assert "人间冷暖故事" not in trimmed


def test_extract_article_text_drops_inline_scripts():
    html = (
        "<script>var tracker = function(){ return this.a; };</script>"
        "<p>去年我辞职以后，先是休息了两个月，后来才发现存款只够撑到年底。</p>"
        "<p>那段时间我每天算账，最后还是决定先找一份能交社保的工作。</p>"
    )

    text = wf._extract_article_text(html)

    assert "tracker" not in text
    assert "去年我辞职以后" in text


def test_looks_like_prose_rejects_javascript_and_ads():
    prose = "去年我辞职以后，先是休息了两个月，后来才发现存款只够撑到年底。" * 10
    assert len(prose) > 200
    assert wf._looks_like_prose(prose) is True
    assert wf._looks_like_prose("function(a){return a=>a}" * 20) is False
    assert wf._looks_like_prose(
        "河南周鸿律师团队，为您提供专业法律咨询，联系电话：13600000000，"
        "免费咨询，加微信了解详情。" * 8
    ) is False


def test_search_web_stories_returns_empty_without_queries():
    assert wf.search_web_stories([], 3) == []
    assert wf.search_web_stories(["裸辞"], 0) == []
