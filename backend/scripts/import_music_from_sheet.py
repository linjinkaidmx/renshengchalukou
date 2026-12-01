# -*- coding: utf-8 -*-
"""命令行入口：登记表 + 歌曲文件夹 → 批量入库。

用法：
    python scripts/import_music_from_sheet.py --sheet 收歌登记表.xlsx --audio-dir ./ songs

执行成功后打印报告（入库/跳过/缺文件/默认曲分配），管理员核对报告即可。
"""
from __future__ import annotations

import argparse
import os
import sys

_BACKEND_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _BACKEND_DIR not in sys.path:
    sys.path.insert(0, _BACKEND_DIR)

from app.modules.media.music.sheet_import import format_report, import_from_sheet  # noqa: E402


def main() -> int:
    parser = argparse.ArgumentParser(description="BGM 收歌登记表批量入库")
    parser.add_argument("--sheet", required=True, help="队友填好的登记表 xlsx 路径")
    parser.add_argument("--audio-dir", required=True, help="歌曲文件所在文件夹")
    parser.add_argument("--library", default=os.path.join(_BACKEND_DIR, "resources", "music"),
                        help="曲库根目录（默认 backend/resources/music）")
    args = parser.parse_args()

    report = import_from_sheet(args.sheet, args.audio_dir, args.library)
    print(format_report(report))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
