# -*- coding: utf-8 -*-
"""素材库同步工具（方案二：SQLite <-> Git 友好的增量分片 JSONL 导入/导出）。

常用命令：
    python sync_materials.py stats                  # 查看当前 SQLite 素材库统计
    python sync_materials.py export                 # 仅导出新增帖子到独立分片 contrib_<用户名>_<时间>.jsonl（多人零冲突）
    python sync_materials.py export --full          # 全量导出到 backend/material/corpus_pool.jsonl
    python sync_materials.py compact                # 定期把所有 contrib_*.jsonl 合并归档到 corpus_pool.jsonl
    python sync_materials.py import                 # 导入 corpus_pool.jsonl / contrib_*.jsonl / _retrieve_*.json 到 SQLite
    python sync_materials.py import a.json b.jsonl  # 导入指定文件到 SQLite
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
from pathlib import Path

_BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(_BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(_BACKEND_DIR))

from app.core.config import CORPUS_DIR
from app.modules.retrieval.repository import MaterialStore
from app.modules.retrieval.service import _candidate_corpus_files, _load_records_from_file, _normalize_raw


def _default_import_files() -> list[Path]:
    files: list[Path] = []
    material_dir = CORPUS_DIR
    if material_dir.is_dir():
        files.extend(sorted(material_dir.glob("*.jsonl")))
        files.extend(sorted(material_dir.glob("*.json")))
    return files


def _existing_repo_ids() -> set[str]:
    """收集仓库静态 .json / .jsonl 中已存在的所有帖子 id，用于增量 diff 导出。"""
    ids: set[str] = set()
    for file in _candidate_corpus_files():
        if file.name.startswith("_"):
            continue
        for raw in _load_records_from_file(file):
            norm = _normalize_raw(raw)
            if norm:
                ids.add(norm["id"])
    return ids


def _detect_author_tag() -> str:
    try:
        res = subprocess.run(
            ["git", "config", "user.name"],
            capture_output=True,
            text=True,
            timeout=3,
        )
        name = (res.stdout or "").strip()
        if name:
            return name
    except Exception:
        pass
    return os.getenv("USERNAME") or os.getenv("USER") or "dev"


def main() -> None:
    parser = argparse.ArgumentParser(description="《人生岔路口》SQLite 素材库与 JSONL 同步工具")
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_import = sub.add_parser("import", help="导入 JSON / JSONL / _retrieve_*.json 到 SQLite")
    p_import.add_argument("files", nargs="*", help="可选：指定要导入的文件路径")

    p_export = sub.add_parser("export", help="默认增量导出为独立分片 contrib_*.jsonl（多人提交零冲突）")
    p_export.add_argument("--full", action="store_true", help="全量导出到 corpus_pool.jsonl")
    p_export.add_argument("--author", default="", help="可选：自定义分片文件前缀（默认读取 git user.name）")
    p_export.add_argument("--out", default="", help="可选：配合 --full 指定输出文件路径")

    p_compact = sub.add_parser("compact", help="将所有 contrib_*.jsonl 合并归档到 corpus_pool.jsonl 并清理分片")
    p_compact.add_argument("--keep", action="store_true", help="归档后保留原 contrib_*.jsonl 文件不删除")

    sub.add_parser("stats", help="查看素材库统计")

    args = parser.parse_args()
    store = MaterialStore()

    if args.cmd == "import":
        targets = [Path(p) for p in args.files] if args.files else _default_import_files()
        total = 0
        for path in targets:
            count = store.import_file(path, source="cli_import")
            print(f"[import] {path.name}: +{count} 条")
            total += count
        print(f"导入完成，累计写入/更新 {total} 条。当前库总量：{store.stats()['total']}")
    elif args.cmd == "export":
        if args.full:
            out_path = Path(args.out) if args.out else None
            target, count = store.export_jsonl(out_path)
            print(f"已全量导出 {count} 条素材到: {target}")
        else:
            existing = _existing_repo_ids()
            tag = args.author.strip() or _detect_author_tag()
            target, count = store.export_incremental_jsonl(existing, author_tag=tag)
            if target is None:
                print("没有新增帖子需要导出（本地 SQLite 与仓库静态素材已一致）。")
            else:
                print(f"已增量导出 {count} 条新增素材到分片文件: {target}")
    elif args.cmd == "compact":
        target, total, removed = store.compact_jsonl(remove_contribs=not args.keep)
        print(f"已归档 {total} 条素材到 {target}，清理了 {removed} 个分片文件。")
    elif args.cmd == "stats":
        print(json.dumps(store.stats(), ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
