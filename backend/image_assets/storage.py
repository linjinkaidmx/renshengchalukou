# -*- coding: utf-8 -*-
"""
资产持久化 storage.py
SQLite 缓存 + 元数据索引（prompt 快照 / 版本 / 耗时），便于回溯与清理
"""
import sqlite3
import json
import time
from dataclasses import asdict
from .provider import GenResult


class CacheStore:
    def __init__(self, db_path: str = "assets_cache.db"):
        self.conn = sqlite3.connect(db_path, check_same_thread=False)
        self.conn.execute("""
            CREATE TABLE IF NOT EXISTS assets (
                key TEXT PRIMARY KEY,
                result TEXT,
                prompt TEXT,
                style_version INTEGER,
                cost_ms INTEGER,
                created_at INTEGER
            )
        """)
        self.conn.commit()

    def get(self, key: str) -> GenResult | None:
        row = self.conn.execute(
            "SELECT result FROM assets WHERE key=?", (key,)
        ).fetchone()
        if not row:
            return None
        d = json.loads(row[0])
        return GenResult(**d)

    def set(self, key: str, result: GenResult, prompt: str = "", style_version: int = 1):
        self.conn.execute(
            "INSERT OR REPLACE INTO assets VALUES (?,?,?,?,?,?)",
            (key, json.dumps(asdict(result)), prompt, style_version,
             result.cost_ms, int(time.time())),
        )
        self.conn.commit()

    def count(self) -> int:
        return self.conn.execute("SELECT COUNT(*) FROM assets").fetchone()[0]

    def close(self):
        self.conn.close()
