# -*- coding: utf-8 -*-
"""后端 pytest 公共隔离夹具：防止单测读写或清空本地真实数据库与素材文件。"""

from __future__ import annotations

from pathlib import Path

import pytest


@pytest.fixture(autouse=True)
def isolate_test_storage(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """将对局库、素材库与增量 JSONL 隔离到每个用例独享的 tmp_path。"""
    monkeypatch.setenv("STORY_RUNS_DB_PATH", str(tmp_path / "story_runs.db"))
    monkeypatch.setenv("MATERIAL_DB_PATH", str(tmp_path / "materials.db"))
    monkeypatch.setenv("MATERIAL_JSONL_PATH", str(tmp_path / "corpus_pool.jsonl"))
    monkeypatch.setenv("PERSIST_SEARCH_MATERIALS", "false")
    monkeypatch.setenv("ZHIHU_ACCESS_SECRET", "")
    # 用例自行选择配音服务，隔离本机密钥和启用的音色。
    monkeypatch.setenv("TTS_PROVIDER", "auto")
    monkeypatch.setenv("BREEZE_API_KEY", "")
    monkeypatch.setenv("BREEZE_API_KEYS", "")
    for name in (
        "ZHIHU_ACCESS_SECRETS",
        "ZHIDA_BASE_URL",
        "ZHIDA_MODEL",
        "LLM_PROVIDER_ORDER",
        "ARK_API_KEY",
        "ARK_API_KEYS",
        "ARK_BASE_URL",
        "ARK_MODEL",
        "DEEPSEEK_API_KEY",
        "DEEPSEEK_API_KEYS",
        "DEEPSEEK_BASE_URL",
        "DEEPSEEK_MODEL",
        "AI_PROVIDER",
        "AI_API_KEY",
        "AI_BASE_URL",
        "AI_MODEL",
        "LLM_MODEL",
    ):
        monkeypatch.delenv(name, raising=False)

    from app.common import deps as core_api
    from app.modules.retrieval import service as search_agent

    def _reset_caches() -> None:
        search_agent._RAW_CACHE = None
        search_agent._BOOTSTRAPPED_DB_PATHS.clear()
        core_api._RUNS._cache.clear()
        core_api._RUNS._ready_paths.clear()

    _reset_caches()
    try:
        yield
    finally:
        _reset_caches()
