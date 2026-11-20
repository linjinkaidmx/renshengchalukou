# -*- coding: utf-8 -*-
"""站外搜索兜底与审核开关的 Skill 侧测试（不联网）。

CI 用 `python -m unittest discover` 收集此目录，容器里没有 pytest，
所以这里只能用标准库 unittest.TestCase，不能用 pytest fixture。
"""

from __future__ import annotations

import importlib.util
import os
import unittest
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"


def _load(name: str, filename: str):
    spec = importlib.util.spec_from_file_location(name, SCRIPTS / filename)
    module = importlib.util.module_from_spec(spec)
    assert spec and spec.loader
    spec.loader.exec_module(module)
    return module


WEB = _load("sw_web_fallback_test", "web_search_fallback.py")
STORY = _load("sw_story_weaver_test", "story_weaver.py")
DYNAMIC = _load("sw_dynamic_test", "dynamic_story_weaver.py")


class WebFallbackTests(unittest.TestCase):
    def test_trim_boilerplate_matches_halfwidth_title_against_fullwidth_body(self):
        content = (
            "百度一下百度首页登录搜索复制"
            "聊聊｜裸辞不上班的半年"
            "好姑娘黄黄啊\n裸辞不上班已经有六个月了，今天来聊聊这段时间的想法。"
        )
        title = "聊聊|裸辞不上班的半年"

        trimmed = WEB._trim_boilerplate(content, title)

        self.assertTrue(trimmed.startswith("裸辞不上班已经有六个月了"))
        self.assertNotIn("好姑娘黄黄啊", trimmed)

    def test_looks_like_prose_rejects_wechat_inline_javascript(self):
        js = "===this.type?this.percentageRange():\"\"===this.type" * 30
        self.assertFalse(WEB._looks_like_prose(js))
        prose = "去年我辞职以后，先是休息了两个月，后来才发现存款只够撑到年底。" * 10
        self.assertTrue(WEB._looks_like_prose(prose))

    def test_extract_article_text_supports_div_container_fallback(self):
        html = (
            '<div class="article-content">'
            "去年十月离开原来那家公司以后，我原本打算只休息两周。"
            "<br/>结果投了一个月简历都没有下文，那段时间每天看着账单发愁。"
            "</div>"
        )
        text = WEB._extract_article_text(html)
        self.assertIn("去年十月离开原来那家公司", text)
        self.assertIn("看着账单发愁", text)

    def test_build_local_candidates_returns_full_text_candidates(self):
        candidates = STORY.build_local_candidates(["裸辞 真实经历"], 3)

        if not candidates:
            self.skipTest("本地语料文件不在当前工作树")
        self.assertLessEqual(len(candidates), 3)
        for item in candidates:
            self.assertEqual(item["full_text_status"], "full")
            self.assertGreaterEqual(len(item["full_text"]), 200)
            self.assertEqual(item["source_type"], "local_corpus")
            self.assertTrue(item["source_verified"])

    def test_review_relaxed_follows_env_flag(self):
        original = os.environ.pop(DYNAMIC.RELAX_REVIEW_ENV, None)
        try:
            self.assertFalse(DYNAMIC.review_relaxed())
            os.environ[DYNAMIC.RELAX_REVIEW_ENV] = "1"
            self.assertTrue(DYNAMIC.review_relaxed())
            os.environ[DYNAMIC.RELAX_REVIEW_ENV] = "off"
            self.assertFalse(DYNAMIC.review_relaxed())
        finally:
            if original is None:
                os.environ.pop(DYNAMIC.RELAX_REVIEW_ENV, None)
            else:
                os.environ[DYNAMIC.RELAX_REVIEW_ENV] = original


if __name__ == "__main__":
    unittest.main()
