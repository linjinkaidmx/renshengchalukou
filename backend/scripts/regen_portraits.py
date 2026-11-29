#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""按「面部变量池」重生成写实族撞脸立绘（91~114 + 145~148）。

背景（2026-11-29）：补图 100 张时每张都拼同一句画风锚点 + 写死的
「正面朝向镜头，统一正面光」，模型收到的订单除衣服外一字不差，写实族
91~148 收敛成同一张脸换衣服。现在按 character_id（这里用文件名）确定性
派生五官/朝向/题材光线，重新出图替换。

设计约束：
- 只替换写实族 91~114 + 145~148 共 32 张；水墨族有男女老幼差异不重生。
- 文件名与 tags.json 标签不动（身份语义不变，只换脸）。
- 生成失败/尺寸不符/透明通道缺失时保留原图，绝不写半坏文件。
- 用免费 cogview-3-flash，零 API 成本；智谱强制水印，本地裁掉底部 9%
  再 rembg 抠图（复用 image_assets.provider.ZhipuProvider 的后处理）。
- 输出 1024×1536 WebP RGBA，与库内其余图规格一致。

用法：
    python backend/scripts/regen_portraits.py --dry-run          # 只打印 prompt
    python backend/scripts/regen_portraits.py                    # 全部 32 张
    python backend/scripts/regen_portraits.py --only 91,103,145  # 指定编号
    python backend/scripts/regen_portraits.py --concurrency 2    # 并发（默认 2）
"""
from __future__ import annotations

import argparse
import asyncio
import io
import json
import os
import re
import sys
from pathlib import Path

import httpx
from PIL import Image

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT / "backend") not in sys.path:
    sys.path.insert(0, str(ROOT / "backend"))

from image_assets.entry import (  # noqa: E402
    STYLE_ANCHORS, PORTRAIT_STYLE, face_variation, _FACE_POOLS,
)
from image_assets.provider import ZhipuProvider  # noqa: E402

LIB = ROOT / "backend" / "portrait_library"
TAGS = LIB / "tags.json"
MODEL = "cogview-3-flash"           # 免费模型，用户明确不换模型
API = "https://open.bigmodel.cn/api/paas/v4/images/generations"
TARGET_SIZE = (1024, 1536)

# 撞脸最严重的写实族编号：悬疑 91~102 + 恐怖 103~114 + 中性 145~148
TARGET_IDS = set(range(91, 115)) | {145, 146, 147, 148}


def _load_key() -> str:
    """从 .env 读 key（不写进命令行，不回显）。"""
    env_key = os.environ.get("ZHIPU_API_KEY", "").strip()
    if env_key:
        return env_key
    env_file = ROOT / ".env"
    if env_file.exists():
        for line in env_file.read_text(encoding="utf-8").splitlines():
            if line.strip().startswith("ZHIPU_API_KEY"):
                return line.split("=", 1)[1].strip().strip('"').strip("'")
    return ""


def _prompt_for(filename: str, tag: dict) -> str:
    """拼完整 prompt：画风锚点 + 构图 + 面部变量 + 人物描述 + 负向词。"""
    num = int(filename.split("_", 1)[0])
    genre = (tag.get("genres") or ["realistic"])[0]
    # 用文件名当 character_id，与线上 story 的 face_variation 同一套哈希规则
    variation = face_variation(filename, genre, "photo-cinematic")
    keywords = "，".join(tag.get("keywords") or [])
    vibe = "，".join(tag.get("vibe") or [])
    role_part = "_".join(filename.split("_")[1:])  # 年龄段_性别年龄_特征
    desc = f"{role_part}，{keywords}，{vibe}"
    negative = (
        "画面干净无文字、无水印、无边框、无多余人物、无畸形手、无五官扭曲、"
        "无卡通大眼、无日漫赛璐璐平涂、无场景背景"
    )
    return "，".join(p for p in (
        STYLE_ANCHORS["photo-cinematic"], PORTRAIT_STYLE,
        variation, desc, negative,
    ) if p)


async def generate_one(client: httpx.AsyncClient, key: str, filename: str,
                       prompt: str, sem: asyncio.Semaphore) -> Path | None:
    """生成一张，成功后返回新图路径；失败返回 None（保留原图）。"""
    async with sem:
        try:
            url = ""
            for attempt in range(4):
                try:
                    r = await client.post(
                        API,
                        json={"model": MODEL, "prompt": prompt, "size": "864x1152"},
                        headers={"Authorization": f"Bearer {key}"},
                        timeout=180,
                    )
                    r.raise_for_status()
                    url = r.json()["data"][0]["url"]
                    break
                except httpx.HTTPStatusError as e:
                    if e.response.status_code == 429 and attempt < 3:
                        # 智谱免费模型限流：指数退避 4/8/16 秒后重试
                        await asyncio.sleep(4 * (2 ** attempt))
                        continue
                    raise
            if not url:
                raise RuntimeError("未取得图片 URL")
            img_bytes = (await client.get(url, timeout=60)).content

            # 复用 ZhipuProvider 的后处理：裁水印 -> rembg 抠图 -> 收紧主体
            provider = ZhipuProvider(api_key=key, model=MODEL)
            png_bytes = await asyncio.to_thread(
                provider._postprocess, img_bytes, True
            )
            im = Image.open(io.BytesIO(png_bytes)).convert("RGBA")
            if "A" not in im.getbands():
                raise ValueError("无 alpha 通道")
            alpha_min, alpha_max = im.getchannel("A").getextrema()
            if alpha_max < 200:
                raise ValueError(f"alpha 全透明或极淡 {alpha_min}~{alpha_max}")

            im = im.resize(TARGET_SIZE, Image.Resampling.LANCZOS)
            buf = io.BytesIO()
            im.save(buf, format="WEBP", quality=90, method=6)

            # 校验写出的 WebP alpha 不丢
            check = Image.open(io.BytesIO(buf.getvalue()))
            if check.size != TARGET_SIZE or "A" not in check.getbands():
                raise ValueError("WebP 校验失败")

            return buf.getvalue()
        except Exception as e:  # noqa: BLE001 - 单张失败不中断整批
            print(f"  [FAIL] {filename}: {type(e).__name__}: {str(e)[:120]}", flush=True)
            return None


async def main() -> None:
    ap = argparse.ArgumentParser(description="重生成写实族撞脸立绘")
    ap.add_argument("--dry-run", action="store_true", help="只打印 prompt，不出图")
    ap.add_argument("--only", default="", help="只处理指定编号，逗号分隔")
    ap.add_argument("--concurrency", type=int, default=2, help="并发数（默认 2）")
    args = ap.parse_args()

    tags = json.loads(TAGS.read_text(encoding="utf-8"))["tags"]
    targets = sorted(
        (k for k in tags if int(k.split("_", 1)[0]) in TARGET_IDS),
        key=lambda k: int(k.split("_", 1)[0]),
    )
    if args.only:
        ids = {int(x) for x in args.only.split(",") if x.strip()}
        targets = [k for k in targets if int(k.split("_", 1)[0]) in ids]

    print(f"[info] 目标 {len(targets)} 张：{targets[0]} ~ {targets[-1]}", flush=True)

    if args.dry_run:
        for name in targets[:3]:
            print(f"\n--- {name} ---\n{_prompt_for(name, tags[name])}", flush=True)
        print(f"\n[dry-run] 共 {len(targets)} 张，未出图", flush=True)
        return

    key = _load_key()
    if not key:
        raise SystemExit("未找到 ZHIPU_API_KEY（环境变量或 .env）")

    sem = asyncio.Semaphore(args.concurrency)
    ok = fail = 0
    async with httpx.AsyncClient() as client:
        # 分批并发，避免一次 32 张全压 API
        for start in range(0, len(targets), args.concurrency):
            batch = targets[start:start + args.concurrency]
            results = await asyncio.gather(*[
                generate_one(client, key, name, _prompt_for(name, tags[name]), sem)
                for name in batch
            ])
            for name, data in zip(batch, results):
                if data is None:
                    fail += 1
                    continue
                dst = LIB / f"{name}.webp"
                dst.write_bytes(data)
                ok += 1
                print(f"  [ OK ] {name} -> {dst.stat().st_size:,} B", flush=True)

    print(f"\n[done] 成功 {ok}，失败 {fail}（失败的图保留原样）", flush=True)


if __name__ == "__main__":
    asyncio.run(main())
