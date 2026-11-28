#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""把仓库内静态图片库从 PNG 转成 WebP（保持原分辨率，不降采样）。

用途：
    python backend/scripts/png_to_webp.py              # 正式转换并删除原 PNG
    python backend/scripts/png_to_webp.py --dry-run    # 只统计，不写文件
    python backend/scripts/png_to_webp.py --keep-png   # 转换后保留原 PNG

设计约束（2026-11-28）：
- 背景 1536×948 RGB，场景图同尺寸；立绘 1024×1536 RGBA 透明底。
- 一律保持原始像素尺寸，只换编码；q90 实测背景 PSNR≈42dB、立绘可见区
  PSNR≈36dB，桌面端全屏铺开也看不出差别。
- 立绘透明通道逐像素校验必须与源图完全一致（WebP 的 alpha 在 q90 下无损），
  任一校验失败则保留源 PNG 并报错，绝不产出半坏文件。
- 原图可从 git 历史恢复；仓库外另有一份人工备份。
"""
from __future__ import annotations

import argparse
import io
from pathlib import Path

import numpy as np
from PIL import Image

ROOT = Path(__file__).resolve().parents[2]
TARGETS = (
    ROOT / "frontend" / "public" / "bg-fallback",
    ROOT / "backend" / "portrait_library",
)
QUALITY = 90


def convert_one(src: Path, quality: int, dry_run: bool, keep_png: bool) -> tuple[int, int, bool]:
    """返回 (原字节数, 新字节数, 是否成功)。"""
    original = src.stat().st_size

    with Image.open(src) as raw:
        has_alpha = "A" in raw.getbands()
        im = raw.convert("RGBA" if has_alpha else "RGB")
        expected_size = im.size
        expected_alpha = np.asarray(im)[:, :, 3].copy() if has_alpha else None

        buf = io.BytesIO()
        im.save(buf, format="WEBP", quality=quality, method=6)
        data = buf.getvalue()

        # 校验：能解码、尺寸一致、alpha 通道逐像素一致
        with Image.open(io.BytesIO(data)) as check:
            if check.size != expected_size:
                raise ValueError(f"{src.name}: WebP 尺寸不一致 {check.size} != {expected_size}")
            out = np.asarray(check.convert("RGBA" if has_alpha else "RGB"))
        if has_alpha:
            got_alpha = out[:, :, 3]
            if not np.array_equal(got_alpha, expected_alpha):
                raise ValueError(f"{src.name}: WebP alpha 通道与源图不一致")

    if not dry_run:
        dst = src.with_suffix(".webp")
        dst.write_bytes(data)
        if not keep_png:
            src.unlink()
    return original, len(data), True


def main() -> None:
    parser = argparse.ArgumentParser(description="PNG 静态图库转 WebP（保持分辨率）")
    parser.add_argument("--dry-run", action="store_true", help="只统计，不写文件")
    parser.add_argument("--keep-png", action="store_true", help="转换后保留原 PNG")
    parser.add_argument("--quality", type=int, default=QUALITY, help=f"WebP 质量（默认 {QUALITY}）")
    args = parser.parse_args()

    total_old = total_new = count = 0
    for directory in TARGETS:
        if not directory.is_dir():
            print(f"[skip] 目录不存在: {directory}")
            continue
        pngs = sorted(directory.rglob("*.png"))
        print(f"[dir] {directory.relative_to(ROOT)}: {len(pngs)} 张")
        for src in pngs:
            old, new, ok = convert_one(src, args.quality, args.dry_run, args.keep_png)
            if ok:
                total_old += old
                total_new += new
                count += 1
        print(f"  小计: {sum(p.stat().st_size for p in directory.rglob('*.png')):,} B PNG -> "
              f"{sum(p.stat().st_size for p in directory.rglob('*.webp')):,} B WebP")

    if args.dry_run:
        print(f"[dry-run] {count} 张，预计 {total_old:,} B -> {total_new:,} B "
              f"({total_new / total_old:.1%})")
    else:
        print(f"[done] {count} 张，{total_old:,} B -> {total_new:,} B "
              f"({total_new / total_old:.1%}，省 {total_old - total_new:,} B)")


if __name__ == "__main__":
    main()
