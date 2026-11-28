# -*- coding: utf-8 -*-
"""立绘库静态资源从 PNG 转 WebP 后的解析回归测试。"""
import sys
from pathlib import Path

import pytest

# 与线上一致：portrait_library 目录以 backend_dir 为根裸导入
BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from image_assets.portrait_library import PortraitLibrary  # noqa: E402


def test_library_parses_webp_and_still_accepts_png(tmp_path: Path) -> None:
    names = [
        "01_幼儿_男4岁_雨衣.webp",
        "02_幼儿_女5岁_双马尾.png",   # 旧格式兼容
        "03_儿童_男10岁_足球少年.jpg",  # 非图片资源应忽略
    ]
    for name in names:
        (tmp_path / name).write_bytes(b"stub")

    lib = PortraitLibrary(str(tmp_path))
    assert len(lib) == 2
    filenames = {e.filename for e in lib.entries}
    assert filenames == {names[0], names[1]}

    webp_entry = lib.match(gender="男", age=4)
    assert webp_entry is not None
    assert webp_entry.filename.endswith(".webp")
    assert webp_entry.age_group == "幼儿"
    assert webp_entry.age == 4

    png_entry = lib.match(gender="女", age=5)
    assert png_entry is not None
    assert png_entry.filename.endswith(".png")


def test_shipped_library_is_fully_webp() -> None:
    """仓库内 50 张立绘必须全部是 WebP，避免漏转导致后端走生图 API。"""
    library_dir = BACKEND_DIR / "portrait_library"
    assert list(library_dir.glob("*.png")) == [], "仍有未转换的 PNG 立绘"
    entries = PortraitLibrary(str(library_dir))
    assert len(entries) == 50
    assert all(e.filename.endswith(".webp") for e in entries.entries)
