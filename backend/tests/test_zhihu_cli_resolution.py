# -*- coding: utf-8 -*-
"""zhihu-cli 定位顺序测试。

真实事故：看山工作台把 CLI 装在 ~/.box-agent-kanshan/cli/zhihu/current，
而检索代码只认识 ZHIHU_CLI / PATH / %LOCALAPPDATA%\\ZhihuCLI，导致实时检索
静默降级到本地语料。这里锁住顺序，避免再退化。
"""

from __future__ import annotations

import os
import shutil
from pathlib import Path

import pytest

import retrieve
from app.core import search_agent


@pytest.fixture
def clean_env(tmp_path, monkeypatch):
    """隔离外部环境：无 ZHIHU_CLI、无 PATH 命中，home 指向临时目录。"""
    monkeypatch.delenv("ZHIHU_CLI", raising=False)
    monkeypatch.delenv("ZHIHU_CLI_PATH", raising=False)
    monkeypatch.delenv("LOCALAPPDATA", raising=False)
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: tmp_path))
    monkeypatch.setattr(shutil, "which", lambda *args, **kwargs: None)
    return tmp_path


def _touch_exe(path: Path) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("", encoding="utf-8")
    return path


def _both_resolvers() -> list:
    return [search_agent.resolve_zhihu_cli, retrieve.resolve_zhihu_cli]


def test_resolves_kanshan_workbench_current(clean_env):
    exe = _touch_exe(
        clean_env / ".box-agent-kanshan" / "cli" / "zhihu" / "current" / "zhihu-cli.exe"
    )
    for resolver in _both_resolvers():
        assert resolver() == str(exe)


def test_resolves_newest_version_when_current_missing(clean_env):
    versions = clean_env / ".box-agent-kanshan" / "cli" / "zhihu" / "versions"
    older = _touch_exe(versions / "0.5.0" / "zhihu-cli.exe")
    newer = _touch_exe(versions / "0.6.3" / "zhihu-cli.exe")
    os.utime(older, (1_000_000, 1_000_000))
    os.utime(newer, (2_000_000, 2_000_000))

    for resolver in _both_resolvers():
        assert resolver() == str(newer)


def test_env_var_wins_over_install_dir(clean_env, monkeypatch):
    _touch_exe(
        clean_env / ".box-agent-kanshan" / "cli" / "zhihu" / "current" / "zhihu-cli.exe"
    )
    custom = _touch_exe(clean_env / "custom" / "zhihu-cli.exe")
    monkeypatch.setenv("ZHIHU_CLI", str(custom))

    for resolver in _both_resolvers():
        assert resolver() == str(custom)


def test_local_app_data_install_dir(clean_env, monkeypatch):
    local = clean_env / "AppData" / "Local"
    monkeypatch.setenv("LOCALAPPDATA", str(local))
    exe = _touch_exe(local / "ZhihuCLI" / "current" / "zhihu-cli.exe")

    for resolver in _both_resolvers():
        assert resolver() == str(exe)


def test_returns_none_when_nothing_installed(clean_env):
    for resolver in _both_resolvers():
        assert resolver() is None


def test_extended_paths_keep_env_and_path_ahead_of_install_dirs(clean_env, monkeypatch):
    """PATH 命中优先于安装目录兜底。"""
    install = _touch_exe(
        clean_env / ".box-agent-kanshan" / "cli" / "zhihu" / "current" / "zhihu-cli.exe"
    )
    monkeypatch.setattr(shutil, "which", lambda *args, **kwargs: r"C:\path\zhihu-cli.exe")

    for resolver in _both_resolvers():
        assert resolver() == r"C:\path\zhihu-cli.exe"
    assert install.exists()


def test_legacy_zhihu_cli_path_env_supported_below_zhihu_cli(clean_env, monkeypatch):
    legacy = _touch_exe(clean_env / "legacy" / "zhihu-cli.exe")
    primary = _touch_exe(clean_env / "primary" / "zhihu-cli.exe")

    monkeypatch.setenv("ZHIHU_CLI_PATH", str(legacy))
    for resolver in _both_resolvers():
        assert resolver() == str(legacy)

    monkeypatch.setenv("ZHIHU_CLI", str(primary))
    for resolver in _both_resolvers():
        assert resolver() == str(primary)
