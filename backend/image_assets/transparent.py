# -*- coding: utf-8 -*-
"""
透明背景处理 transparent.py
立绘需要透明底，主流文生图模型不直接输出 alpha → 用 rembg 抠图。
rembg 未安装 / 失败时降级返回原图并标记 non_transparent，前端可用遮罩兜底。
"""
from dataclasses import dataclass


@dataclass
class TransparentResult:
    image_bytes: bytes
    is_transparent: bool   # 是否真的抠出了透明底
    reason: str            # ok / no_rembg / failed


async def make_transparent(image_bytes: bytes) -> TransparentResult:
    """把纯色底立绘抠成透明底。异步包装，便于在 provider 里 await。"""
    try:
        from rembg import remove
    except ImportError:
        # rembg 未安装：降级，返回原图，前端用 CSS 遮罩兜底
        return TransparentResult(image_bytes, False, "no_rembg")

    try:
        from PIL import Image
        import io
        img = Image.open(io.BytesIO(image_bytes))
        out = remove(img)          # 返回带 alpha 通道的 PIL Image
        buf = io.BytesIO()
        out.save(buf, format="PNG")
        return TransparentResult(buf.getvalue(), True, "ok")
    except Exception as e:
        return TransparentResult(image_bytes, False, f"failed:{e}")
