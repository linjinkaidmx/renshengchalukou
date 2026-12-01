# -*- coding: utf-8 -*-
"""
文生图适配层 provider.py
ImageProvider 统一接口 + Mock 实现（无 key 可跑）+ 真实实现骨架
"""
from dataclasses import dataclass
import asyncio
import hashlib
import os
from pathlib import Path

from app.core.config import ASSETS_CACHE_DIR


@dataclass
class GenRequest:
    prompt: str
    negative_prompt: str = ""
    aspect: str = "3:4"        # 立绘 3:4，场景 16:9
    seed: int | None = None
    transparent: bool = False  # 立绘 true，场景 false
    key: str = ""              # 缓存键（由上层资产服务填）
    image: str | None = None   # 参考图（本地路径 或 data URI），图生图保持一致性


@dataclass
class GenResult:
    image_url: str
    seed: int
    provider: str
    cost_ms: int
    status: str = "ok"         # ok | placeholder


class ImageProvider:
    """所有文生图厂商都实现这一个接口"""
    async def generate(self, req: GenRequest) -> GenResult:
        raise NotImplementedError


class MockProvider(ImageProvider):
    """本地返回占位图，无 API key 也能跑 CI / 前端联调。

    delay 模拟生成耗时，fail=True 模拟 API 失败，calls 用于验证去重。
    """
    def __init__(self, delay: float = 0.05, fail: bool = False):
        self.delay = delay
        self.fail = fail
        self.calls = 0

    async def generate(self, req: GenRequest) -> GenResult:
        self.calls += 1
        await asyncio.sleep(self.delay)
        if self.fail:
            raise RuntimeError("mock 生成失败")
        h = hashlib.md5(req.prompt.encode()).hexdigest()[:8]
        return GenResult(
            image_url=f"mock://assets/{req.key or h}.png",
            seed=req.seed or 42,
            provider="mock",
            cost_ms=int(self.delay * 1000),
        )


class LibraryOnlyProvider(ImageProvider):
    """纯本地静态库模式：不调用任何外部文生图 API，仅承载 assets_dir 供静态库拷贝。

    未命中静态库时不发起网络请求，直接返回 placeholder 结果由上层过滤。
    """

    def __init__(self, assets_dir: str | None = None):
        self.assets_dir = assets_dir
        self.calls = 0

    async def generate(self, req: GenRequest) -> GenResult:
        self.calls += 1
        key = req.key or hashlib.md5(req.prompt.encode()).hexdigest()[:8]
        return GenResult(
            image_url=f"placeholder://library/{key}",
            seed=req.seed or 0,
            provider="library-only",
            cost_ms=0,
            status="placeholder",
        )


def resolve_image_roles(zhipu_key: str, ark_key: str) -> tuple[str, str | None] | None:
    """按 key 组合决定 (立绘供应商, 场景供应商) 选型；两者皆无时返回 None。

    - 方舟在位：立绘走方舟原生 RGBA（透明底直出），场景配了智谱就走省钱线。
    - 只有智谱：立绘用免费模型 cogview-3-flash 顶上（无透明底，白底凑合），
      场景走 cogview-4。
    2026-11-26：方舟 key 撤除后，生图链路不再强依赖方舟——只配智谱也能全量出图。
    """
    zhipu_key, ark_key = zhipu_key.strip(), ark_key.strip()
    if not zhipu_key and not ark_key:
        return None
    portrait = "ark" if ark_key else "zhipu-free"
    scene = "zhipu" if zhipu_key else None
    return portrait, scene


class SceneRoutingProvider(ImageProvider):
    """按用途路由：场景图（16:9 不透明）走便宜供应商，立绘（3:4 透明）走方舟原生 RGBA。

    便宜供应商失败时回落方舟，保证出图链路不中断。
    """
    def __init__(self, portrait_provider: ImageProvider,
                 scene_provider: ImageProvider | None = None):
        self.portrait_provider = portrait_provider
        self.scene_provider = scene_provider

    @property
    def assets_dir(self):
        """立绘走 portrait_provider（Ark），参考图（图生图）的 assets_dir 从其代理。"""
        return getattr(self.portrait_provider, "assets_dir", None)

    async def generate(self, req: GenRequest) -> GenResult:
        if self.scene_provider and req.aspect == "16:9" and not req.transparent:
            try:
                return await self.scene_provider.generate(req)
            except Exception:  # noqa: BLE001 - 便宜供应商挂了回落方舟
                return await self.portrait_provider.generate(req)
        return await self.portrait_provider.generate(req)


class ZhipuProvider(ImageProvider):
    """智谱 CogView 文生图 Provider（cogview-4 ¥0.06/张，cogview-3-flash 免费）。

    OpenAI 风格接口，但 size 只支持官方尺寸集（无自定义宽高），
    横图最大 1344x768；前端 object-fit: cover 全屏铺满，够用。

    智谱全系模型强制带"AI生成"水印（watermark:false 参数不生效，2026-11-26 实测），
    所以生成后必须本地后处理：
    - 场景（16:9）：裁掉底部水印条带即可（object-fit: cover 无损感知）。
    - 立绘（transparent=True）：裁水印条带 -> rembg(u2netp) 本地 AI 抠图 -> 连通域
      清理孤立杂块，输出真透明 PNG。rembg 模型文件随仓库分发
      （image_assets/models/u2netp.onnx，4.5MB），服务器部署无需联网下载。
    """

    BASE = "https://open.bigmodel.cn/api/paas/v4"
    ASPECT_SIZE = {"3:4": "864x1152", "16:9": "1344x768", "1:1": "1024x1024"}
    # 智谱水印固定在右下角（约 y∈[91%,100%], x∈[74%,100%]），裁掉底部 10% 即物理去除
    WATERMARK_CROP_H = 0.90
    WATERMARK_CROP_W = 0.97
    # 免费模型场景图只有 1344x768（裁后 1303x691），2560 宽屏全屏要放大 2 倍会糊。
    # 本地 Lanczos 放大 + 轻度锐化到 2048 宽，零 API 成本，观感明显提升。
    SCENE_TARGET_W = 2048
    _matting_session = None  # 类级共享，首次抠图时惰性加载

    def __init__(self, api_key: str | None = None,
                 model: str = "cogview-4",
                 base_url: str = BASE,
                 assets_dir: str | Path | None = None):
        self.api_key = api_key or os.environ.get("ZHIPU_API_KEY")
        self.model = model
        self.base_url = base_url
        self.assets_dir = Path(assets_dir) if assets_dir is not None else ASSETS_CACHE_DIR
        self.url_prefix = "/assets"

    async def generate(self, req: GenRequest) -> GenResult:
        if not self.api_key:
            raise RuntimeError("未配置智谱 API key")

        import httpx
        import hashlib

        payload = {
            "model": self.model,
            "prompt": req.prompt,
            "size": self.ASPECT_SIZE.get(req.aspect, "1024x1024"),
        }
        headers = {"Authorization": f"Bearer {self.api_key}"}

        async with httpx.AsyncClient(timeout=180) as client:
            r = await client.post(
                f"{self.base_url}/images/generations", json=payload, headers=headers
            )
            r.raise_for_status()
            data = r.json()
            url = data["data"][0]["url"]

            # 下载保存（智谱 URL 也是时效链接），文件名 = 内容哈希，天然去重
            img_bytes = (await client.get(url)).content
            processed = await asyncio.to_thread(
                self._postprocess, img_bytes, req.transparent
            )
            h = hashlib.md5(processed).hexdigest()[:16]
            filename = f"{h}.png"
            self.assets_dir.mkdir(parents=True, exist_ok=True)
            with open(self.assets_dir / filename, "wb") as f:
                f.write(processed)

            return GenResult(
                image_url=f"{self.url_prefix}/{filename}", seed=req.seed or 0,
                provider="zhipu", cost_ms=0,
            )

    # ---------- 本地后处理（去水印 / 抠透明） ----------

    def _postprocess(self, img_bytes: bytes, transparent: bool) -> bytes:
        import io

        from PIL import Image

        img = Image.open(io.BytesIO(img_bytes)).convert("RGBA")
        w, h = img.size
        # 1) 物理裁掉底部水印条带
        img = img.crop((0, 0, int(w * self.WATERMARK_CROP_W),
                        int(h * self.WATERMARK_CROP_H)))

        if transparent:
            # 2) rembg 本地 AI 抠图（白底立绘 -> 真透明）
            out = self._remove_background(img)
            # 3) 裁掉抠图后的大片透明留白：实测模型常把人物挤在画面右侧 50%，
            #    object-fit: contain 会把留白一起缩放，人物显得又小又糊。
            out = self._tighten_portrait(out)
        else:
            out = self._upscale_scene(img)

        buf = io.BytesIO()
        out.save(buf, format="PNG")
        return buf.getvalue()

    @staticmethod
    def _tighten_portrait(img):
        """按 alpha 主体包围盒裁掉透明留白，四周留 3% 呼吸边距。"""
        import numpy as np

        arr = np.array(img)
        alpha = arr[..., 3]
        ys, xs = np.where(alpha > 24)
        if xs.size == 0:
            return img
        x0, x1 = int(xs.min()), int(xs.max())
        y0, y1 = int(ys.min()), int(ys.max())
        pad_x = max(4, int((x1 - x0) * 0.03))
        pad_y = max(4, int((y1 - y0) * 0.03))
        w, h = img.size
        box = (
            max(0, x0 - pad_x), max(0, y0 - pad_y),
            min(w, x1 + pad_x + 1), min(h, y1 + pad_y + 1),
        )
        return img.crop(box)

    @classmethod
    def _upscale_scene(cls, img):
        """本地 Lanczos 放大 + 轻度锐化，补免费模型分辨率不足（不调 API、不花钱）。"""
        from PIL import Image, ImageFilter

        if img.width >= cls.SCENE_TARGET_W:
            return img
        scale = cls.SCENE_TARGET_W / img.width
        out = img.resize(
            (cls.SCENE_TARGET_W, round(img.height * scale)),
            Image.Resampling.LANCZOS,
        )
        return out.filter(ImageFilter.UnsharpMask(radius=1.4, percent=65, threshold=3))

    @classmethod
    def _remove_background(cls, img):
        import numpy as np
        from scipy import ndimage

        session = cls._matting_session
        if session is None:
            session = cls._matting_session = cls._load_matting_session()

        from rembg import remove

        raw = np.array(remove(img, session=session))
        # 3) 连通域清理：只保留最大主体，清掉孤立水印残块/漂浮杂点
        mask = raw[..., 3] > 0
        labels, n = ndimage.label(mask)
        if n > 1:
            sizes = ndimage.sum(mask, labels, range(1, n + 1))
            keep = int(np.argmax(sizes)) + 1
            for i in range(1, n + 1):
                if i != keep:
                    raw[labels == i, 3] = 0
        # 4) 边缘白边清理（2026-11-29）：智谱白底人像抠图后，头发/肩膀外圈会残留
        # 一圈半透明浅色像素，叠到背景上就是明显白框。做法：alpha 先腐蚀 1 像素
        # 吃掉浅色边，再对主体外缘 2px 做羽化衰减，避免硬切边。
        alpha = raw[..., 3]
        eroded = ndimage.grey_erosion(alpha, size=(3, 3))
        inner = ndimage.binary_erosion(alpha > 128, iterations=2)
        # 主体内部保留原 alpha，外缘用腐蚀值压低，彻底去掉浅色半透明边
        alpha = np.where(inner, alpha, np.minimum(alpha, eroded))
        alpha[alpha < 24] = 0  # 极淡残影直接抹掉
        raw[..., 3] = alpha
        from PIL import Image as _Image

        return _Image.fromarray(raw)

    @staticmethod
    def _load_matting_session():
        """用仓库自带 u2netp 模型（离线部署，不依赖服务器联网下载）。

        rembg 通过 U2NET_HOME 环境变量定位模型目录（pooch 校验 md5 一致即直接复用，
        不会重新下载）；目录不存在时回退 rembg 默认行为（首次自动下载到 ~/.u2net）。
        """
        bundled_dir = Path(__file__).resolve().parent / "models"
        if (bundled_dir / "u2netp.onnx").exists():
            os.environ.setdefault("U2NET_HOME", str(bundled_dir))
        from rembg import new_session

        return new_session("u2netp")


class HTTPProvider(ImageProvider):
    """豆包 / 火山方舟 Ark 文生图 Provider（OpenAI 兼容接口）

    支持透明背景直出（background=transparent → RGBA），无需 rembg 抠图。
    生成的图 URL 有 24 小时时效，故下载保存到本地 public/assets。
    """
    ARK_BASE = "https://ark.cn-beijing.volces.com/api/v3"
    # 场景图：优先 2048x1280（16:10，贴合 2560x1600 全屏），可用环境变量覆盖。
    # 若 API 拒绝该尺寸，自动回落旧尺寸 1365x768，保证出图不中断。
    SCENE_SIZE = os.environ.get("IMAGE_SCENE_SIZE", "2048x1280")
    SCENE_SIZE_FALLBACK = "1365x768"
    ASPECT_SIZE = {"3:4": "1024x1365", "16:9": SCENE_SIZE, "1:1": "1024x1024"}

    def __init__(self, api_key: str | None = None,
                 model: str = "doubao-seedream-5-5-261028",
                 base_url: str = ARK_BASE,
                 assets_dir: str | Path | None = None):
        # key 从参数或环境变量 ARK_API_KEY 读，不硬编码
        self.api_key = api_key or os.environ.get("ARK_API_KEY")
        self.model = model
        self.base_url = base_url
        # 图片落盘目录：可传绝对路径，避免依赖 uvicorn 的启动 cwd。
        # 默认仍是相对路径 public/assets，保持旧调用行为。
        self.assets_dir = Path(assets_dir) if assets_dir is not None else ASSETS_CACHE_DIR
        # 静态挂载点是 /assets -> backend/public/assets，所以 URL 用 /assets 前缀。
        self.url_prefix = "/assets"

    async def generate(self, req: GenRequest) -> GenResult:
        if not self.api_key:
            raise RuntimeError("未配置 API key")

        import httpx
        import hashlib
        import os

        size = self.ASPECT_SIZE.get(req.aspect, "1024x1024")

        def _payload(s: str) -> dict:
            payload = {
                "model": self.model,
                "prompt": req.prompt,
                "size": s,
                # 立绘透明背景直出，场景不透明
                "background": "transparent" if req.transparent else "opaque",
                "watermark": False,
            }
            if req.seed is not None:
                payload["seed"] = req.seed
            # 图生图：传参考图保持角色一致性（表情差分等）
            if req.image:
                payload["image"] = self._encode_image(req.image)
            return payload

        headers = {"Authorization": f"Bearer {self.api_key}"}

        async with httpx.AsyncClient(timeout=180) as client:
            try:
                r = await client.post(
                    f"{self.base_url}/images/generations", json=_payload(size), headers=headers
                )
                r.raise_for_status()
            except httpx.HTTPStatusError as e:
                # 新场景尺寸被 API 拒绝时回落旧尺寸重试一次（仅场景 16:9）
                if (req.aspect == "16:9" and size != self.SCENE_SIZE_FALLBACK
                        and e.response.status_code < 500 and "size" in e.response.text.lower()):
                    r = await client.post(
                        f"{self.base_url}/images/generations",
                        json=_payload(self.SCENE_SIZE_FALLBACK), headers=headers,
                    )
                    r.raise_for_status()
                else:
                    raise
            data = r.json()
            url = data["data"][0]["url"]

            # 下载保存（URL 有时效），文件名 = 内容哈希，天然去重
            img_bytes = (await client.get(url)).content
            h = hashlib.md5(img_bytes).hexdigest()[:16]
            fmt = data["data"][0].get("output_format", "png")
            filename = f"{h}.{fmt}"
            self.assets_dir.mkdir(parents=True, exist_ok=True)
            with open(self.assets_dir / filename, "wb") as f:
                f.write(img_bytes)

            return GenResult(
                image_url=f"{self.url_prefix}/{filename}", seed=req.seed or 0,
                provider="ark", cost_ms=0,
            )

    @staticmethod
    def _encode_image(image: str) -> str:
        """把参考图转成 data URI（本地路径读文件转 base64；已是 data URI 则原样返回）"""
        if image.startswith("data:"):
            return image
        import base64
        with open(image, "rb") as f:
            b64 = base64.b64encode(f.read()).decode()
        ext = image.rsplit(".", 1)[-1].lower() or "png"
        return f"data:image/{ext};base64,{b64}"
