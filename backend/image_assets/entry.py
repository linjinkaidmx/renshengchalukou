# -*- coding: utf-8 -*-
"""
业务入口 entry.py
ensure_portrait / ensure_scene + 分层资产契约
"""
from dataclasses import dataclass, field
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
    "正面朝向镜头，统一正面光。"
    "背景必须是纯透明底（alpha 通道）：绝对禁止山水、云雾、建筑、天空、地面、"
    "投影、飞溅墨点、粒子光效等任何场景元素，画面中只允许出现角色本体。"
)

# 画风锚点：与背景库共用的三族风格。定制生图时前置注入，保证人物与背景
# 出自「同一画师」。现有 50 张库图均为 anime-cel，补图 100 张覆盖另两族。
STYLE_ANCHORS = {
    "photo-cinematic": (
        "写实厚涂数字绘画，电影感自然光，柔和侧光，真实皮肤与布料质感，"
        "低饱和克制配色，细腻笔触，与现实照片级场景自然融合，成人向写实比例，"
        "五官自然不夸张，画面干净通透"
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
                 portrait_library=None):
        self.service = service
        self.style_version = style_version
        self.portrait_library = portrait_library  # PortraitLibrary | None

    def _portrait_key(self, character_id: str) -> str:
        return f"char:{character_id}:v{self.style_version}"

    def _scene_key(self, anchor_id: str) -> str:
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

    async def ensure_portrait(self, profile: CharacterProfile, expression: str = "idle") -> Portrait:
        """生成角色立绘；expression 非 idle 时用图生图做表情差分，保持脸一致"""
        expr = expression if expression in EXPRESSIONS else "idle"

        if expr == "idle":
            # 1) 已定妆的库图：直接复用同一张，跨章不换脸；这是去重的落地点。
            entry = None
            if profile.library_file and self.portrait_library is not None:
                entry = self.portrait_library.get_by_filename(profile.library_file)
            # 2) 未定妆：从人物库挑立绘，排除本故事其他角色已占用的（省钱 + 稳定 + 不撞脸）
            if entry is None and self.portrait_library is not None:
                entry = self.portrait_library.match(
                    profile.gender, profile.age, profile.appearance,
                    genre=profile.genre, style=profile.style,
                    personality=profile.personality,
                    art_family=profile.art_family,
                    exclude=profile.exclude_files or None,
                )
            if entry is not None:
                url = self._from_library(entry)
                if url:
                    return Portrait(
                        character_id=profile.character_id,
                        url=url, slot="right", state="idle",
                    )
            # 3) 库里没有合适的（或画风族不匹配）：走文生图定制，注入画风锚点
            key = self._portrait_key(profile.character_id)
            anchor = STYLE_ANCHORS.get(profile.art_family, "")
            prompt_parts = [anchor, PORTRAIT_STYLE, profile.appearance]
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
                base_path = f"public/assets/{base_name}"
            key = f"char:{profile.character_id}:{expr}:v{self.style_version}"
            # 2026-11-29：原 speaking prompt 没有透明底/构图约束，智谱画成白底人像，
            # 本地抠图在头发/肩膀边缘留一圈白边（线上实锤的白框）。补齐与 idle 同样的
            # 构图规范，并把"保持长相不变"放在前面（负向语义避免语义漂移）。
            expr_anchor = STYLE_ANCHORS.get(profile.art_family, "")
            req = GenRequest(
                prompt="，".join(p for p in (
                    expr_anchor,
                    PORTRAIT_STYLE,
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
        parts = [
            BACKGROUND_STYLE_ANCHORS.get(art_family, ""),
            f"场景背景，{scene_desc}，无人物",
            BG_NEGATIVE_PROMPT,
        ]
        return "，".join(p for p in parts if p)

    async def ensure_scene(self, anchor_id: str, scene_desc: str,
                           art_family: str = "") -> dict:
        key = self._scene_key(anchor_id)
        req = GenRequest(
            prompt=self._scene_prompt(scene_desc, art_family),
            aspect="16:9",
            transparent=False,         # 背景不透明
            key=key,
        )
        result, _ = await self.service.ensure(key, req)
        return {"url": result.image_url, "fit": "cover", "focus": "center"}

    async def ensure_scenes(self, scenes: list[tuple[str, str]],
                            art_family: str = "") -> list[dict]:
        """批量并行出背景图。

        为什么不循环串行调 ensure_scene：一个节点 8 个场景串行要 8×(10~30s)，
        node.visual 十几分钟才回写，前端轮询 60s 早停了，玩家全程看不到图
        （2026-11-25 线上实测 15 分钟）。走 ensure_batch 复用服务层 3 并发限流，
        全批约 1~2 分钟完成。
        """
        pairs: list[tuple[str, GenRequest]] = []
        for anchor_id, scene_desc in scenes:
            key = self._scene_key(anchor_id)
            pairs.append((key, GenRequest(
                prompt=self._scene_prompt(scene_desc, art_family),
                aspect="16:9",
                transparent=False,
                key=key,
            )))
        results = await self.service.ensure_batch(pairs)
        return [{"url": r.image_url, "fit": "cover", "focus": "center"} for r in results]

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
