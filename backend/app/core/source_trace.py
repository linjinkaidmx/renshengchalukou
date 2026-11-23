"""Source attribution for generated story scenes.

A Zhihu-shaped link is an attributable source URL, not proof that its
contents were fetched online in this session. AI continuations never get
a synthetic Zhihu link or a verified-post label.
"""
from __future__ import annotations

import re
from typing import Any
from urllib.parse import urlsplit

_AI_KINDS = {"llm_generated", "llm_heuristic_fallback", "agent_knowledge"}
_QA_PATH = re.compile(r"^/question/\d+/answer/\d+/?$")
_ARTICLE_PATH = re.compile(r"^/p/\d+/?$")


def zhihu_post_url(value: str) -> str:
    """Only return an HTTPS canonical question-answer or article URL."""
    value = str(value or "").strip()
    try:
        parsed = urlsplit(value)
        if parsed.scheme != "https" or parsed.username or parsed.password:
            return ""
        if parsed.port not in (None, 443):
            return ""
        host = (parsed.hostname or "").lower()
        if host in {"www.zhihu.com", "zhihu.com"} and (
            _QA_PATH.fullmatch(parsed.path) or _ARTICLE_PATH.fullmatch(parsed.path)
        ):
            return value
        if host == "zhuanlan.zhihu.com" and _ARTICLE_PATH.fullmatch(parsed.path):
            return value
    except ValueError:
        return ""
    return ""


def source_card(post: Any) -> dict[str, Any]:
    """Convert existing RawPostItem / MaterialPack to a safe public citation."""
    sid = str(getattr(post, "content_id", "") or "")
    retrieval_source = str(getattr(post, "retrieval_source", "") or "")
    is_ai = retrieval_source in _AI_KINDS or sid.startswith("llm-")
    url = "" if is_ai else zhihu_post_url(str(getattr(post, "url", "") or ""))
    kind = "ai_prediction" if is_ai else ("zhihu_post" if url else "unverified")
    return {
        "source_id": sid,
        "title": str(getattr(post, "title", "") or ""),
        "author_name": str(getattr(post, "author_name", "") or ""),
        "url": url,
        "retrieval_source": retrieval_source,
        "origin_kind": kind,
    }


def unverified_source(sid: str) -> dict[str, Any]:
    return {
        "source_id": sid,
        "title": "",
        "author_name": "",
        "url": "",
        "retrieval_source": "",
        "origin_kind": "unverified",
    }
