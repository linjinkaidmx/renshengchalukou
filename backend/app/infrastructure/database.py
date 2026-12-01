"""SQLite 连接初始化公共辅助函数。"""

from __future__ import annotations

import sqlite3
from pathlib import Path


def open_sqlite(
    path: Path,
    *,
    timeout: float = 30.0,
    row_factory: bool = True,
    wal: bool = False,
) -> sqlite3.Connection:
    """确保父目录存在并建立带合理 PRAGMA 的 SQLite 连接。"""
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(path), timeout=timeout, check_same_thread=False)
    if row_factory:
        conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA temp_store=MEMORY;")
    if wal:
        conn.execute("PRAGMA journal_mode=WAL;")
        conn.execute("PRAGMA synchronous=NORMAL;")
    return conn
