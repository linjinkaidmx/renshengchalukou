"""统一的 zhihu-cli 路径解析工具。

查找顺序：
1. ZHIHU_CLI / ZHIHU_CLI_PATH 环境变量
2. PATH 中的 zhihu-cli / zhihu-cli.exe
3. 本机默认安装目录（%LOCALAPPDATA%\\ZhihuCLI\\current、看山工作台 ~/.box-agent-kanshan/cli/zhihu）
"""

from __future__ import annotations

import os
import re
import shutil
from pathlib import Path


def _version_key(path: Path) -> tuple[int, ...]:
    """按版本号排序，避免依赖文件时间（不同文件系统精度不同）。"""
    parts = re.findall(r"\d+", path.name)
    return tuple(int(part) for part in parts) if parts else (0,)


def _candidate_cli_paths() -> list[Path]:
    """本机可能的安装位置，按优先级排列（环境变量与 PATH 之外的兜底）。"""
    candidates: list[Path] = []

    local_app_data = os.environ.get("LOCALAPPDATA", "").strip()
    if local_app_data:
        candidates.append(Path(local_app_data) / "ZhihuCLI" / "current" / "zhihu-cli.exe")
    candidates.append(Path.home() / "AppData" / "Local" / "ZhihuCLI" / "current" / "zhihu-cli.exe")

    # 看山工作台（WorkBuddy 客户端）自带的 CLI：~/.box-agent-kanshan/cli/zhihu
    box_cli_dir = Path.home() / ".box-agent-kanshan" / "cli" / "zhihu"
    candidates.append(box_cli_dir / "current" / "zhihu-cli.exe")
    versions_dir = box_cli_dir / "versions"
    if versions_dir.is_dir():
        try:
            newest_first = sorted(versions_dir.iterdir(), key=_version_key, reverse=True)
        except OSError:
            newest_first = []
        for version_dir in newest_first:
            exe = version_dir / "zhihu-cli.exe"
            if exe.exists():
                candidates.append(exe)
                break

    return candidates


def resolve_zhihu_cli() -> str | None:
    """按约定顺序查找 zhihu-cli：ZHIHU_CLI / ZHIHU_CLI_PATH -> PATH -> 本机安装目录。"""
    for env_name in ("ZHIHU_CLI", "ZHIHU_CLI_PATH"):
        env_path = os.environ.get(env_name, "").strip()
        if env_path and (Path(env_path).exists() or shutil.which(env_path)):
            return env_path

    for name in ("zhihu-cli", "zhihu-cli.exe"):
        in_path = shutil.which(name)
        if in_path:
            return in_path

    for cand in _candidate_cli_paths():
        if cand.exists():
            return str(cand)
    return None
