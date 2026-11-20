"""站外搜索兜底：知乎 CLI 不可用或额度用尽时，从公开搜索里取真实经历长文。

单源复用策略：
- 直接加载同仓库 `skills/story-weaver/scripts/web_search_fallback.py`（纯标准库单源实现），
  消除主服务与 Skill 之间的双份逻辑漂移。
- 对外保持 `search_web_stories`（补齐 vote/comment 字段）以及测试使用的解析/清洗函数接口。
- 若独立部署后端且缺少 `skills/` 目录，则记录警告并安全返回空列表，不阻断主流程。
"""

from __future__ import annotations

import importlib.util
import logging
import sys
from pathlib import Path
from typing import Any

from ..config import REPO_ROOT

logger = logging.getLogger("app.core.web_fallback")

_SKILL_FALLBACK_PATH = REPO_ROOT / "skills" / "story-weaver" / "scripts" / "web_search_fallback.py"
_SKILL_MOD: Any = None
_SKILL_LOAD_WARNED = False


def _load_skill_module() -> Any:
    global _SKILL_MOD, _SKILL_LOAD_WARNED
    if _SKILL_MOD is not None:
        return _SKILL_MOD
    if not _SKILL_FALLBACK_PATH.is_file():
        if not _SKILL_LOAD_WARNED:
            logger.warning("未找到 Skill 站外搜索单源模块: %s", _SKILL_FALLBACK_PATH)
            _SKILL_LOAD_WARNED = True
        return None
    mod_name = "story_weaver_web_search_fallback_shared"
    if mod_name in sys.modules:
        _SKILL_MOD = sys.modules[mod_name]
        return _SKILL_MOD
    spec = importlib.util.spec_from_file_location(mod_name, _SKILL_FALLBACK_PATH)
    if spec is None or spec.loader is None:
        return None
    module = importlib.util.module_from_spec(spec)
    sys.modules[mod_name] = module
    spec.loader.exec_module(module)
    _SKILL_MOD = module
    return module


def _parse_results(html: str) -> list[dict[str, str]]:
    mod = _load_skill_module()
    if mod is None:
        return []
    return mod._parse_results(html)


def _trim_boilerplate(content: str, title: str) -> str:
    mod = _load_skill_module()
    if mod is None:
        return (content or "").strip()
    return mod._trim_boilerplate(content, title)


def _extract_article_text(html: str) -> str:
    mod = _load_skill_module()
    if mod is None:
        return ""
    return mod._extract_article_text(html)


def _looks_like_prose(text: str) -> bool:
    mod = _load_skill_module()
    if mod is None:
        return False
    return mod._looks_like_prose(text)


def search_web_stories(
    queries: list[str],
    count: int,
    *,
    per_query: int = 6,
    min_length: int = 200,
) -> list[dict[str, Any]]:
    """按检索词取站外长文（复用 Skill 单源实现），失败返回空列表。"""
    if count <= 0 or not queries:
        return []
    mod = _load_skill_module()
    if mod is None:
        return []
    stories = mod.search_web_fallback(
        queries,
        count,
        per_query=per_query,
        min_length=min_length,
    )
    return [
        {
            **item,
            "vote": int(item.get("vote") or 0),
            "comment": int(item.get("comment") or 0),
        }
        for item in stories
    ]
