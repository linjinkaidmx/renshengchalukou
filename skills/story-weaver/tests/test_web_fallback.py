# -*- coding: utf-8 -*-
"""站外搜索兜底与审核开关的 Skill 侧测试（不联网）。

CI 用 `python -m unittest discover` 收集此目录，容器里没有 pytest，
所以这里只能用标准库，不能用 pytest fixture。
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


def test_trim_boilerplate_matches_halfwidth_title_against_fullwidth_body():
    content = (
        "百度一下百度首页登录搜索复制"
        "聊聊｜裸辞不上班的半年"
        "好姑娘黄黄啊\n裸辞不上班已经有六个月了，今天来聊聊这段时间的想法。"
    )
    title = "聊聊|裸辞不上班的半年"

    trimmed = WEB._trim_boilerplate(content, title)

    assert trimmed.startswith("裸辞不上班已经有六个月了")
    assert "好姑娘黄黄啊" not in trimmed


def test_looks_like_prose_rejects_wechat_inline_javascript():
    js = "===this.type?this.percentageRange():\"\"===this.type" * 30
    assert WEB._looks_like_prose(js) is False
    prose = "去年我辞职以后，先是休息了两个月，后来才发现存款只够撑到年底。" * 10
    assert WEB._looks_like_prose(prose) is True


def test_build_local_candidates_returns_full_text_candidates():
    candidates = STORY.build_local_candidates(["裸辞 真实经历"], 3)

    if not candidates:
        raise unittest.SkipTest("本地语料文件不在当前工作树")
    assert len(candidates) <= 3
    for item in candidates:
        assert item["full_text_status"] == "full"
        assert len(item["full_text"]) >= 200
        assert item["source_type"] == "local_corpus"
        assert item["source_verified"] is True


def test_review_relaxed_follows_env_flag():
    original = os.environ.pop(DYNAMIC.RELAX_REVIEW_ENV, None)
    try:
        assert DYNAMIC.review_relaxed() is False
        os.environ[DYNAMIC.RELAX_REVIEW_ENV] = "1"
        assert DYNAMIC.review_relaxed() is True
        os.environ[DYNAMIC.RELAX_REVIEW_ENV] = "off"
        assert DYNAMIC.review_relaxed() is False
    finally:
        if original is None:
            os.environ.pop(DYNAMIC.RELAX_REVIEW_ENV, None)
        else:
            os.environ[DYNAMIC.RELAX_REVIEW_ENV] = original
