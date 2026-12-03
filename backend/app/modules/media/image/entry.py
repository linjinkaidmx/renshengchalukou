# -*- coding: utf-8 -*-
"""
业务入口 entry.py
ensure_portrait / ensure_scene + 分层资产契约
"""
from dataclasses import dataclass, field
import hashlib
from .provider import GenRequest
from .service import AssetService


@dataclass
class CharacterProfile:
    """V2-A 的人物档案"""
    character_id: str
    name: str
    gender: str
    appearance: str          # 外貌描述，用于 prompt
    style_version: int = 1
    seed: int | None = None  # 定妆固定种子，同角色跨章同一张脸
    age: int | None = None   # 年龄（用于人物库匹配）
    genre: str = ""          # 故事题材 id（用于人物库题材匹配）
    style: str = ""          # 视觉风格：ancient / modern（古风故事优先古风立绘）
    personality: str = ""    # 人设性格/身份（用于人物库气质匹配）
    art_family: str = ""     # 画风族：photo-cinematic / ink-wash / anime-cel，与背景统一
    library_file: str = ""   # 定妆锁定的库图文件名；非空时直接复用，不再重新匹配
    exclude_files: set[str] = field(default_factory=set)  # 本故事其他角色已占用的库图，去重用


@dataclass
class Portrait:
    character_id: str
    url: str
    slot: str               # left / right
    state: str              # speaking / idle


@dataclass
class LayeredAsset:
    """分层资产契约（交付给 V2-D 渲染）"""
    node_id: str
    style_version: int
    background: dict                      # { url, fit, focus }
    portraits: list[Portrait] = field(default_factory=list)
    # 注意：text 不在资产里，由前端从 node.narrative 渲染


# 构图规范：固化半身/朝向/留白/光照，保证立绘能稳定叠在背景上。
# 2026-11-25：线上实锤 Seedream 在 transparent 模式下仍会画水墨场景进立绘，
# 必须 prompt 级强禁场景元素 + style_version 升位重生成（见 api.py）。
# 2026-11-29：原句「背景必须是纯白色底」与 transparent=True 直接矛盾，改为
# 明确要求透明 alpha 底；白底会让立绘叠到背景上出现白色方块。
PORTRAIT_STYLE = (
    "人物立绘特写，胸部以上半身像，人物正中居中且巨大，"
    "头部到肩膀占满画面高度，人物主体宽度至少占画面 80%，"
    "背景必须是纯透明底（alpha 通道）：绝对禁止山水、云雾、建筑、天空、地面、"
    "投影、飞溅墨点、粒子光效等任何场景元素，画面中只允许出现角色本体。"
)

# 面部差异变量池（2026-11-29）：原 prompt 写死「正面朝向镜头，统一正面光」，
# 加上同一句画风锚点拼在 100 张补图前面，模型收到的订单除衣服外一字不差，
# 收敛到同一张「平均脸」（写实族 91~148 实锤）。改法：按 character_id 确定性
# 派生一组五官/光线/角度描述，同角色跨章稳定、不同角色必然不同。
# 注意：朝向仍以正面/微侧为限（立绘要叠在固定的左侧位置），只放开到 3/4 侧脸。
_FACE_POOLS = {
    "脸型": ("鹅蛋脸", "方圆脸", "瘦长脸", "圆脸", "瓜子脸", "菱形脸"),
    "眉眼": ("浓眉大眼", "细眉细眼", "剑眉锐眼", "弯眉圆眼", "平眉长眼", "淡眉垂眼"),
    "鼻唇": ("高鼻梁薄唇", "塌鼻梁厚唇", "直鼻梁嘴角上扬", "宽鼻翼唇形分明", "小巧鼻饱满唇"),
    "肤色": ("冷白皮", "暖黄皮", "小麦色", "偏苍白", "健康红润"),
    "发质": ("黑直发", "微卷发", "蓬松发", "服帖短发", "粗硬发丝"),
    "年龄纹理": ("光滑紧致", "眼角细纹", "法令纹明显", "轻微松弛", "皮肤细腻"),
}
_YOUNG_AGE_TEXTURES = ("光滑紧致", "皮肤细腻", "肤质清透")
# 题材内调色：让悬疑/治愈/恐怖即使同为写实族也能一眼分辨，不破坏画风族统一。
_GENRE_LIGHTING = {
    "suspense": "冷蓝灰色调，硬光，面部半明半暗",
    "horror": "灰绿色调，顶光，眼下阴影明显",
    "angst": "低饱和冷调，阴天散射光",
    "romance": "暖粉米色调，柔和逆光",
    "healing": "暖黄色调，窗边柔光",
    "uplift": "明亮中性色调，正面自然光",
    "realistic": "自然光，柔和侧光",
    "fantasy": "青灰色调，淡墨柔光",
}


def face_variation(
    character_id: str,
    genre: str = "",
    art_family: str = "",
    *,
    allow_older: bool = False,
) -> str:
    """按 character_id 确定性派生五官描述 + 题材调色，打破「一张脸换衣服」。

    同一 id 每次得到同一组值（跨章换脸会破坏定妆），不同 id 哈希不同必然分叉。
    水墨族保留写意感，只派生脸型/眉眼，不叠加写实类的肤色/年龄纹理；
    非明确要求中老年时不注入法令纹/细纹/松弛等显老纹理。
    """
    h = hashlib.sha256((character_id or "anonymous").encode("utf-8")).digest()
    if art_family == "ink-wash":
        pools = {
            "脸型": _FACE_POOLS["脸型"],
            "眉眼": _FACE_POOLS["眉眼"],
            "鼻唇": ("鼻梁挺直", "鼻头圆润", "唇形清淡"),
        }
    elif allow_older:
        pools = _FACE_POOLS
    else:
        pools = {**_FACE_POOLS, "年龄纹理": _YOUNG_AGE_TEXTURES}
    parts = []
    for i, (_key, values) in enumerate(pools.items()):
        parts.append(values[h[i] % len(values)])
    if art_family != "ink-wash":
        # 朝向/光线也按角色分叉，避免清一色正面正面光
        parts.append(("正面朝向镜头" if h[6] % 2 == 0 else "四分之三侧脸朝向镜头"))
        parts.append(_GENRE_LIGHTING.get(genre, _GENRE_LIGHTING["realistic"]))
    return "，".join(parts)

# 画风锚点：与背景库共用的三族风格。定制生图时前置注入，保证人物与背景
# 出自「同一画师」。现有 50 张库图均为 anime-cel，补图 100 张覆盖另两族。
STYLE_ANCHORS = {
    "photo-cinematic": (
        "写实厚涂数字绘画，电影感自然光，真实皮肤与布料质感，"
        "低饱和克制配色，细腻笔触，与现实照片级场景自然融合，成人向写实比例，"
        "五官特征鲜明、轮廓分明、个体辨识度高，画面干净通透"
    ),
    "ink-wash": (
        "新中式水墨淡彩插画，工笔线条勾勒，宣纸质感，青绿山水配色（青灰、黛绿、米白、淡金点缀），"
        "柔和留白，淡墨晕染，古风雅致，人物五官精致内敛，衣纹流畅飘逸，与水墨仙山背景画风统一"
    ),
    "anime-cel": (
        "日漫赛璐璐厚涂，干净线稿，平涂阴影，动漫五官，人物五官清透明亮"
    ),
}

# 背景画风锚点：与 STYLE_ANCHORS 同族同源，但只留场景/画风表述，
# 去掉五官、衣纹、皮肤等人物词——背景 prompt 里出现人物词会诱导模型画人。
BACKGROUND_STYLE_ANCHORS = {
    "photo-cinematic": (
        "写实厚涂数字绘画，电影感自然光，柔和侧光，真实材质细节，"
        "低饱和克制配色，细腻笔触，与现实照片级场景自然融合，画面干净通透"
    ),
    "ink-wash": (
        "新中式水墨淡彩插画，工笔线条勾勒，宣纸质感，青绿山水配色（青灰、黛绿、米白、淡金点缀），"
        "柔和留白，淡墨晕染，古风雅致，与水墨仙山背景画风统一"
    ),
    "anime-cel": (
        "日漫赛璐璐厚涂，干净线稿，平涂阴影，清透明亮配色，动漫场景质感"
    ),
}

# 智谱 CogView 的 /images/generations 只收 model/prompt/size，不支持 negative_prompt
# 字段（官方接口文档确认），负向约束只能写进 prompt 文本。用正向陈述避免"不要画X"
# 反而把 X 的语义带强：强调"只有场景/建筑/自然元素"。
BG_NEGATIVE_PROMPT = "画面中只有场景与环境，干净整洁，无人物、无文字、无水印、无畸形元素"

# 表情差分：同一角色不同状态（图生图，用基准立绘做参考图保持脸一致）
EXPRESSIONS = {
    "idle": "表情平静自然",
    "speaking": "表情专注，正在说话",
    "happy": "表情微笑开心",
    "sad": "表情忧伤低落",
    "serious": "表情严肃认真",
    "surprised": "表情惊讶",
}


class StoryAssetGenerator:
    def __init__(self, service: AssetService, style_version: int = 1,
                 portrait_library=None, scene_library=None):
        self.service = service
        self.style_version = style_version
        self.portrait_library = portrait_library  # PortraitLibrary | None
        # 背景场景库（SceneLibrary | None，2026-11-29 起）：库优先、AI 生图兜底。
        self.scene_library = scene_library

    @property
    def is_library_only(self) -> bool:
        """当前是否运行在纯本地静态库模式（不触发任何外部生图 API）。"""
        provider = getattr(self.service, "provider", None)
        return type(provider).__name__ == "LibraryOnlyProvider"

    def _portrait_key(self, character_id: str) -> str:
        return f"char:{character_id}:v{self.style_version}"

    def _scene_key(self, anchor_id: str, style_key: str = "", art_family: str = "") -> str:
        scope = ":".join(p for p in ((style_key or "").strip(), (art_family or "").strip()) if p)
        if scope:
            return f"scene:{scope}:{anchor_id}:v{self.style_version}"
        return f"scene:{anchor_id}:v{self.style_version}"

    def _from_library(self, entry) -> str | None:
        """把人物库立绘复制到 assets 目录，返回 /assets/xxx.webp；失败返回 None。

        立绘库当前为 WebP（旧 PNG 亦兼容），后缀直接沿用 entry.filename。
        """
        provider = getattr(self.service, "provider", None)
        assets_dir = getattr(provider, "assets_dir", None)
        if not assets_dir:
            return None
        from pathlib import Path
        import shutil
        dest = Path(assets_dir) / entry.filename
        try:
            if not dest.exists():
                shutil.copy2(entry.path, dest)
        except OSError:
            return None
        return f"/assets/{entry.filename}"

    def _resolve_library_portrait(self, profile: CharacterProfile) -> str | None:
        """优先从立绘库命中并锁定文件名，避免 speaking 表情差分再次调文生图模型覆盖库图。"""
        if self.portrait_library is None:
            return None
        entry = None
        if profile.library_file:
            from .portrait_library import resolve_allowed_portrait_by_filename

            entry = resolve_allowed_portrait_by_filename(
                self.portrait_library,
                profile.library_file,
                profile.genre,
                enforce_age=True,
                age=profile.age,
                appearance=profile.appearance,
                personality=profile.personality,
            )
            if entry is None:
                profile.library_file = ""
        if entry is None:
            entry = self.portrait_library.match(
                profile.gender, profile.age, profile.appearance,
                genre=profile.genre, style=profile.style,
                personality=profile.personality,
                art_family=profile.art_family,
                exclude=profile.exclude_files or None,
            )
            if entry is not None and not profile.library_file:
                profile.library_file = entry.filename
        if entry is None:
            return None
        return self._from_library(entry)

    async def ensure_portrait(self, profile: CharacterProfile, expression: str = "idle") -> Portrait:
        """生成角色立绘；命中立绘库时全部表情统一复用库图，未命中再走实时生成与图生图差分。"""
        expr = expression if expression in EXPRESSIONS else "idle"

        # 只要命中立绘库，无论 idle 还是 speaking 均直接返回库图，不再被实时文生图覆盖。
        lib_url = self._resolve_library_portrait(profile)
        if lib_url:
            return Portrait(
                character_id=profile.character_id,
                url=lib_url,
                slot="right",
                state=expr,
            )

        from .portrait_library import PortraitLibrary

        allow_older = PortraitLibrary.wants_older(
            age=profile.age,
            appearance=profile.appearance,
            personality=profile.personality,
        )
        allow_child = PortraitLibrary.wants_child(
            age=profile.age,
            appearance=profile.appearance,
            personality=profile.personality,
        )
        young_anchor = ""
        if not allow_older and not allow_child:
            app_text = profile.appearance or ""
            if not any(tok in app_text for tok in ("年轻", "青年", "少年", "少女", "十多岁", "二十", "20", "1")):
                young_anchor = "年轻面容，二十多岁青年形象"

        if expr == "idle":
            # 库里没有合适的（或画风族不匹配）：走文生图定制，注入画风锚点
            key = self._portrait_key(profile.character_id)
            anchor = STYLE_ANCHORS.get(profile.art_family, "")
            variation = face_variation(
                profile.character_id, profile.genre, profile.art_family, allow_older=allow_older
            )
            prompt_parts = [anchor, PORTRAIT_STYLE, variation, young_anchor, profile.appearance]
            req = GenRequest(
                prompt="，".join(p for p in prompt_parts if p),
                aspect="3:4", transparent=True, key=key,
                seed=profile.seed,
            )
        else:
            # 表情差分：先确保基准立绘，再用它做参考图图生图（保持同一张脸）
            base = await self.ensure_portrait(profile, "idle")
            # 基准图 URL 是 /assets/x.png 或 /assets/x.webp，本地文件实际在 provider.assets_dir 下；
            # 用文件名 + 目录拼回绝对路径，避免依赖启动 cwd。
            base_name = base.url.rsplit("/", 1)[-1]
            provider = getattr(self.service, "provider", None)
            assets_dir = getattr(provider, "assets_dir", None)
            if assets_dir is not None:
                from pathlib import Path
                base_path = str(Path(assets_dir) / base_name)
            else:
                from app.core.config import ASSETS_CACHE_DIR
                base_path = str(ASSETS_CACHE_DIR / base_name)
            key = f"char:{profile.character_id}:{expr}:v{self.style_version}"
            # 2026-11-29：原 speaking prompt 没有透明底/构图约束，智谱画成白底人像，
            # 本地抠图在头发/肩膀边缘留一圈白边（线上实锤的白框）。补齐与 idle 同样的
            # 构图规范，并把"保持长相不变"放在前面（负向语义避免语义漂移）。
            expr_anchor = STYLE_ANCHORS.get(profile.art_family, "")
            variation = face_variation(
                profile.character_id, profile.genre, profile.art_family, allow_older=allow_older
            )
            req = GenRequest(
                prompt="，".join(p for p in (
                    expr_anchor,
                    PORTRAIT_STYLE,
                    variation,
                    young_anchor,
                    f"同一个角色，保持长相、发型、服装完全不变，{profile.appearance}，"
                    f"表情改为{EXPRESSIONS[expr]}",
                ) if p),
                aspect="3:4", transparent=True, key=key,
                image=base_path,   # 参考图，图生图保持一致性
                seed=profile.seed,
            )

        result, _ = await self.service.ensure(key, req)
        return Portrait(
            character_id=profile.character_id,
            url=result.image_url,
            slot="right",
            state=expr,
        )

    def _scene_prompt(self, scene_desc: str, art_family: str = "") -> str:
        """拼背景 prompt：画风锚点前置 + 场景描述 + 负向词内嵌。

        composition（主体偏右、左侧留白给立绘）绝不进这里——那是排版指令，
        生图模型会读成"画面里画一个人物"，直接产出巨大人脸当背景（线上实锤）。
        留白交给前端 gal.css 的 .gal-portrait.left 定位。
        """
        clean_desc = (scene_desc or "").strip().strip("，, ")
        if "无人物" in clean_desc or "空无一人" in clean_desc:
            mid = f"场景背景，{clean_desc}" if clean_desc else "场景背景"
        else:
            mid = f"场景背景，{clean_desc}，无人物" if clean_desc else "场景背景，无人物"
        parts = [
            BACKGROUND_STYLE_ANCHORS.get(art_family, ""),
            mid,
            BG_NEGATIVE_PROMPT,
        ]
        return "，".join(p for p in parts if p)

    def _scene_from_library(self, entry) -> str | None:
        """解析场景库图片可访问 URL：若源带前端静态路径直出，否则复制到 /assets 目录。"""
        url_path = str(getattr(entry, "url_path", "") or getattr(entry, "url", "") or "").strip()
        if url_path:
            return url_path
        provider = getattr(self.service, "provider", None)
        assets_dir = getattr(provider, "assets_dir", None)
        if not assets_dir:
            return None
        from pathlib import Path
        import shutil
        prefix = hashlib.md5(str(getattr(entry, "scene_key", entry.filename)).encode("utf-8")).hexdigest()[:8]
        dest_name = f"scene_{prefix}_{entry.filename}"
        dest = Path(assets_dir) / dest_name
        try:
            dest.parent.mkdir(parents=True, exist_ok=True)
            if not dest.exists():
                shutil.copy2(entry.path, dest)
        except OSError:
            return None
        return f"/assets/{dest_name}"

    def _resolve_library_scene(
        self,
        *,
        anchor_id: str = "",
        library_key: str = "",
        place: str = "",
        time_of_day: str = "",
        weather: str = "",
        scene_desc: str = "",
        genre: str = "",
        art_family: str = "",
        exclude_scenes: set[str] | None = None,
    ) -> tuple[dict, str] | None:
        if self.scene_library is None:
            return None
        entry = None
        if library_key:
            entry = self.scene_library.get_by_key(library_key)
        if entry is None:
            prompt_text = scene_desc if place else (f"{anchor_id}，{scene_desc}" if anchor_id and scene_desc else (scene_desc or anchor_id))
            try:
                entry = self.scene_library.match(
                    place=place,
                    time_of_day=time_of_day,
                    weather=weather,
                    prompt=prompt_text,
                    genre=genre,
                    art_family=art_family,
                    exclude=exclude_scenes,
                    allow_fallback=self.is_library_only,
                )
            except TypeError:
                entry = self.scene_library.match(
                    prompt_text, genre=genre, art_family=art_family, exclude=exclude_scenes,
                )
        if entry is None:
            return None
        url = self._scene_from_library(entry)
        if not url:
            return None
        return {"url": url, "fit": "cover", "focus": "center"}, str(getattr(entry, "scene_key", "") or url)

    async def ensure_scene(
        self,
        anchor_id: str,
        scene_desc: str,
        art_family: str = "",
        *,
        style_key: str = "",
        negative_prompt: str = "",
        library_key: str = "",
        place: str = "",
        time_of_day: str = "",
        weather: str = "",
        genre: str = "",
        exclude_scenes: set[str] | None = None,
    ) -> dict:
        # 1) 库优先：命中场景库直接秒回同源 URL（零 API 调用、零成本、零等待）
        hit = self._resolve_library_scene(
            anchor_id=anchor_id,
            library_key=library_key,
            place=place,
            time_of_day=time_of_day,
            weather=weather,
            scene_desc=scene_desc,
            genre=genre,
            art_family=art_family,
            exclude_scenes=exclude_scenes,
        )
        if hit is not None:
            return hit[0]
        # 2) 兜底：文生图（AI 生图已是背景链路的最后一环）
        key = self._scene_key(anchor_id, style_key=style_key, art_family=art_family)
        req = GenRequest(
            prompt=self._scene_prompt(scene_desc, art_family),
            negative_prompt=negative_prompt,
            aspect="16:9",
            transparent=False,         # 背景不透明
            key=key,
        )
        result, _ = await self.service.ensure(key, req)
        return {"url": result.image_url, "fit": "cover", "focus": "center"}

    async def ensure_scenes(
        self,
        scenes: list[tuple[str, str]],
        art_family: str = "",
        *,
        style_key: str = "",
        negative_prompt: str = "",
        genre: str = "",
        scene_metas: list[dict] | None = None,
    ) -> list[dict]:
        """批量并行出背景图：库优先，未命中的场景再走生图兜底并支持批内去重。"""
        results: list[dict | None] = [None] * len(scenes)
        batch_used: set[str] = set()
        pending_idx: list[int] = []
        for i, (anchor_id, scene_desc) in enumerate(scenes):
            meta = scene_metas[i] if scene_metas and i < len(scene_metas) and isinstance(scene_metas[i], dict) else {}
            ex = set(meta.get("exclude_scenes") or ()) | batch_used
            hit = self._resolve_library_scene(
                anchor_id=anchor_id,
                library_key=str(meta.get("library_key") or ""),
                place=str(meta.get("place") or ""),
                time_of_day=str(meta.get("time_of_day") or ""),
                weather=str(meta.get("weather") or ""),
                scene_desc=scene_desc,
                genre=str(meta.get("genre") or genre or ""),
                art_family=art_family,
                exclude_scenes=ex or None,
            )
            if hit is not None:
                bg_dict, used_key = hit
                batch_used.add(used_key)
                if bg_dict.get("url"):
                    batch_used.add(bg_dict["url"])
                results[i] = bg_dict
            else:
                pending_idx.append(i)

        if pending_idx:
            pairs: list[tuple[str, GenRequest]] = []
            for i in pending_idx:
                anchor_id, scene_desc = scenes[i]
                key = self._scene_key(anchor_id, style_key=style_key, art_family=art_family)
                pairs.append((key, GenRequest(
                    prompt=self._scene_prompt(scene_desc, art_family),
                    negative_prompt=negative_prompt,
                    aspect="16:9",
                    transparent=False,
                    key=key,
                )))
            generated = await self.service.ensure_batch(pairs)
            for i, r in zip(pending_idx, generated):
                results[i] = {"url": r.image_url, "fit": "cover", "focus": "center"}
        return [r or {"url": "", "fit": "cover", "focus": "center"} for r in results]

    async def compose(self, node_id: str, background_anchor: str, scene_desc: str,
                      portraits: list[CharacterProfile]) -> LayeredAsset:
        """组装一屏的分层资产"""
        bg = await self.ensure_scene(background_anchor, scene_desc)
        ps = []
        for i, p in enumerate(portraits):
            portrait = await self.ensure_portrait(p)
            portrait.slot = "left" if i % 2 else "right"
            ps.append(portrait)
        return LayeredAsset(
            node_id=node_id,
            style_version=self.style_version,
            background=bg,
            portraits=ps,
        )
