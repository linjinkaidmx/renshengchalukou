"""ZhipuProvider 本地后处理测试：裁水印 + rembg 抠透明 + 连通域清理。

智谱全系模型强制带水印（watermark:false 不生效），生成后必须本地后处理。
测试不依赖 rembg 模型文件：立绘路径用 monkeypatch 替换 _remove_background。
"""
from __future__ import annotations

import io

import numpy as np
from PIL import Image
import pytest

from app.modules.media.image.provider import ZhipuProvider


def _white_bg_with_watermark(w: int = 320, h: int = 400) -> bytes:
    """构造模拟图：纯白底 + 中央深色圆（主体）+ 右下角灰色水印条带。"""
    arr = np.full((h, w, 4), 255, dtype=np.uint8)
    yy, xx = np.mgrid[0:h, 0:w]
    body = (xx - w // 2) ** 2 + (yy - h // 2) ** 2 < (w // 4) ** 2
    arr[body] = (60, 40, 50, 255)
    wm = (yy > int(h * 0.92)) & (xx > int(w * 0.80)) & (xx < int(w * 0.98))
    arr[wm] = (180, 180, 180, 255)
    buf = io.BytesIO()
    Image.fromarray(arr).save(buf, format="PNG")
    return buf.getvalue()


def test_scene_crops_watermark_strip(monkeypatch: pytest.MonkeyPatch) -> None:
    """场景（不透明）：底部水印条带被物理裁掉，尺寸按 0.90/0.97 缩短。"""
    monkeypatch.setattr(ZhipuProvider, "SCENE_TARGET_W", 100)  # 小于裁后宽度，关掉放大
    z = ZhipuProvider(api_key="k")
    out = z._postprocess(_white_bg_with_watermark(320, 400), transparent=False)
    img = Image.open(io.BytesIO(out))
    assert img.size == (int(320 * 0.97), int(400 * 0.90))
    arr = np.array(img)
    # 原水印区域已随条带消失，该处全白且不透明
    strip = arr[-5:, -20:]
    assert strip.min() == 255


def test_scene_upscaled_to_target_width() -> None:
    """场景放大：免费模型 1344 宽 → 本地 Lanczos 放大到 2048，零 API 成本。"""
    z = ZhipuProvider(api_key="k")
    out = z._postprocess(_white_bg_with_watermark(320, 400), transparent=False)
    img = Image.open(io.BytesIO(out))
    assert img.size[0] == 2048
    assert img.size[1] > 400  # 按比例放大


def test_portrait_tighten_crops_transparent_padding() -> None:
    """立绘裁留白：主体右侧偏小时，透明留白被裁掉、主体占比显著提升。"""
    z = ZhipuProvider(api_key="k")

    real = ZhipuProvider._remove_background

    def _fake_remove_background(cls, img):
        """模拟抠图结果：主体只占右侧 30% 宽，其余全透明。"""
        arr = np.array(img)
        h, w = arr.shape[:2]
        arr[..., 3] = 0
        arr[int(h * 0.2):int(h * 0.8), int(w * 0.7):, 3] = 255
        return Image.fromarray(arr)

    ZhipuProvider._remove_background = classmethod(_fake_remove_background)
    try:
        out = z._postprocess(_white_bg_with_watermark(320, 400), transparent=True)
    finally:
        ZhipuProvider._remove_background = real

    img = Image.open(io.BytesIO(out))
    arr = np.array(img)
    assert img.width < 320 * 0.6  # 左侧 70% 透明留白被裁掉
    ys, xs = np.where(arr[..., 3] > 24)
    subject_w_ratio = (xs.max() - xs.min()) / img.width
    assert subject_w_ratio > 0.85  # 主体几乎占满裁后宽度


def test_portrait_becomes_transparent_and_drops_watermark() -> None:
    """立绘：裁水印 -> 抠透明 -> 只留最大连通域，水印区无残留。"""
    z = ZhipuProvider(api_key="k")

    real = ZhipuProvider._remove_background

    def _fake_remove_background(cls, img):
        """模拟 rembg + 连通域清理：只保留中央圆形主体为不透明。"""
        arr = np.array(img)
        h, w = arr.shape[:2]
        yy, xx = np.mgrid[0:h, 0:w]
        body = (xx - w // 2) ** 2 + (yy - int(h * 0.55)) ** 2 < (w // 4) ** 2
        out = arr.copy()
        out[..., 3] = np.where(body, 255, 0)
        return Image.fromarray(out)

    ZhipuProvider._remove_background = classmethod(_fake_remove_background)
    try:
        out = z._postprocess(_white_bg_with_watermark(320, 400), transparent=True)
    finally:
        ZhipuProvider._remove_background = real

    arr = np.array(Image.open(io.BytesIO(out)))
    assert arr.shape[2] == 4
    # 主体保留
    assert int((arr[..., 3] > 0).sum()) > 100
    # 右下水印区完全透明
    h, w = arr.shape[:2]
    zone = arr[int(h * 0.92):, int(w * 0.80):, 3]
    assert int((zone > 0).sum()) == 0


def test_bundled_model_present() -> None:
    """u2netp 模型随仓库分发，部署无需联网下载。"""
    import app.modules.media.image.provider as prov_mod
    from pathlib import Path

    model = Path(prov_mod.__file__).parent / "models" / "u2netp.onnx"
    assert model.exists() and model.stat().st_size > 1_000_000
