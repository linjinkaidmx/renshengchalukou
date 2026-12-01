# -*- coding: utf-8 -*-
"""立绘去重 + 画风族约束回归测试（2026-11-29）。

覆盖：
1. family_for 题材/文风 -> 画风族映射；
2. match(exclude=...) 排除已占用立绘，故事内不撞脸；
3. 画风族强加分（阶段一）优先同族；严格模式（阶段二）异族不进候选；
4. 已定妆 library_file 跨章复用；
5. StoryRun.portrait_assignments 字段落库兼容；
6. 定制生图 prompt 注入画风锚点、PORTRAIT_STYLE 要求透明底。
"""
import asyncio
import os
import sys
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

# 补图 Agent 并发往真实库写图，测试用隔离快照避免数量波动；未设置时退回真实库。
SHIPPED = Path(os.environ.get("PORTRAIT_TEST_LIB", str(BACKEND_DIR / "resources" / "portraits")))

from app.modules.media.image.entry import (  # noqa: E402
    PORTRAIT_STYLE,
    STYLE_ANCHORS,
    CharacterProfile,
    StoryAssetGenerator,
)
from app.modules.media.image.portrait_library import PortraitLibrary  # noqa: E402
from app.modules.media.image.utils import (  # noqa: E402
    ANIME_CEL,
    INK_WASH,
    PHOTO_CINEMATIC,
    family_for,
)
from app.modules.story.models import StoryRun  # noqa: E402


class _FakeStore:
    """最小缓存store桩，记录写入的 prompt。"""

    def __init__(self):
        self.reqs = {}

    def get(self, key):
        return self.reqs.get(key)

    def set(self, key, value):
        self.reqs[key] = value


class _FakeProvider:
    def __init__(self, assets_dir):
        self.assets_dir = str(assets_dir)

    async def generate(self, req):
        class R:
            image_url = "placeholder://fake"
        return R()


class _FakeService:
    def __init__(self, tmp_path):
        self.provider = _FakeProvider(tmp_path)
        self.store = _FakeStore()
        self.prompts = []

    async def ensure(self, key, req):
        self.prompts.append(req.prompt)
        class R:
            image_url = "placeholder://fake"
        return R(), None


def test_family_for_genres_and_writing_style() -> None:
    assert family_for("fantasy") == INK_WASH
    assert family_for("realistic") == PHOTO_CINEMATIC
    assert family_for("horror") == PHOTO_CINEMATIC
    assert family_for("romance", "light_novel") == ANIME_CEL
    assert family_for("", "") == PHOTO_CINEMATIC  # 默认写实


def test_match_exclude_prevents_duplicate() -> None:
    """同一故事里第二个角色排除第一个已用立绘，不撞脸。"""
    lib = PortraitLibrary(str(SHIPPED))
    kw = dict(gender="男", age=24, genre="realistic", personality="认真 踏实")
    first = lib.match(**kw, exclude=set())
    assert first is not None
    second = lib.match(**kw, exclude={first.filename})
    assert second is not None
    assert second.filename != first.filename, "exclude 未生效：两个角色撞同一张图"


def test_match_exclude_all_returns_none() -> None:
    """所有候选都被占用时返回 None，让调用方走定制生图。"""
    lib = PortraitLibrary(str(SHIPPED))
    all_male = {e.filename for e in lib.entries if e.gender == "男"}
    assert lib.match(gender="男", age=24, genre="realistic", exclude=all_male) is None


def test_shipped_tags_all_have_art_family() -> None:
    """所有已标注的立绘（含补图 Agent 新入库的）必须有合法画风族。

    注意：补图 Agent 可能正在往库里放尚无标签的新图，这类图不计入本断言
    （它们会因无标签被 match 跳过，属安全降级）。
    """
    import json
    data = json.loads((SHIPPED / "tags.json").read_text(encoding="utf-8"))
    tagged = data["tags"]
    assert tagged, "tags.json 不应为空"
    assert all(t.get("art_family") in {ANIME_CEL, INK_WASH, PHOTO_CINEMATIC}
               for t in tagged.values())


def test_art_family_strict_is_default_on() -> None:
    """阶段二（2026-11-29 起）：硬门槛默认开启，画风与背景锁死。"""
    assert PortraitLibrary.ART_FAMILY_STRICT is True


def test_art_family_strict_filters_other_family(tmp_path) -> None:
    """严格模式：异族立绘一律不进候选池。

    用临时单族库精确控制库存，不依赖真实库内容（真实库已扩到 150 张、三族混装）。
    """
    import json
    stem = "T1_青年_男24岁_上班族"
    (tmp_path / "tags.json").write_text(json.dumps({
        "tags": {stem: {"art_family": ANIME_CEL, "genres": ["realistic"],
                        "styles": ["modern"], "vibe": ["沉稳"], "traits": [],
                        "roles": [], "keywords": []}},
    }, ensure_ascii=False), encoding="utf-8")
    (tmp_path / f"{stem}.webp").write_bytes(b"fake")

    lib = PortraitLibrary(str(tmp_path))
    lib.ART_FAMILY_STRICT = True
    try:
        # 请求写实族：库里只有 anime-cel，异族被硬门槛排除 -> 落空走定制生图
        assert lib.match(gender="男", age=24, genre="realistic",
                         art_family=PHOTO_CINEMATIC) is None
        # 请求同族：正常命中
        assert lib.match(gender="男", age=24, genre="realistic",
                         art_family=ANIME_CEL) is not None
    finally:
        lib.ART_FAMILY_STRICT = False


def test_shipped_every_genre_matches_same_family() -> None:
    """真实库端到端：每个背景题材在硬门槛下都能匹配到同族立绘，不落空。"""
    lib = PortraitLibrary(str(SHIPPED))
    cases = {
        "realistic": PHOTO_CINEMATIC, "romance": PHOTO_CINEMATIC,
        "healing": PHOTO_CINEMATIC, "angst": PHOTO_CINEMATIC,
        "uplift": PHOTO_CINEMATIC, "suspense": PHOTO_CINEMATIC,
        "horror": PHOTO_CINEMATIC, "fantasy": INK_WASH,
    }
    for genre, fam in cases.items():
        for gender in ("男", "女"):
            hit = lib.match(gender=gender, age=30, genre=genre, art_family=fam)
            assert hit is not None, f"{genre}/{gender} 硬门槛下无同族立绘"
            assert hit.tags.get("art_family") == fam, \
                f"{genre}/{gender} 命中异族：{hit.tags.get('art_family')}"


def test_get_by_filename() -> None:
    lib = PortraitLibrary(str(SHIPPED))
    e = lib.entries[0]
    assert lib.get_by_filename(e.filename).filename == e.filename
    assert lib.get_by_filename("不存在.webp") is None


def test_story_run_portrait_assignments_defaults_empty() -> None:
    run = StoryRun(run_id="test")
    assert run.portrait_assignments == {}
    run.portrait_assignments["c1"] = "24_青年_男24岁_职场新人.webp"
    assert StoryRun.model_validate(run.model_dump()).portrait_assignments["c1"] == \
        "24_青年_男24岁_职场新人.webp"


def test_custom_prompt_injects_style_anchor_and_transparent(tmp_path) -> None:
    """库未命中时走定制生图，prompt 必须含画风锚点与透明底要求。"""
    lib = PortraitLibrary(str(SHIPPED))
    svc = _FakeService(tmp_path)
    gen = StoryAssetGenerator(svc, style_version=5, portrait_library=lib)

    profile = CharacterProfile(
        character_id="c1", name="甲", gender="男", appearance="短发 西装",
        age=24, genre="realistic", art_family=PHOTO_CINEMATIC,
        # 让库匹配失败：排除所有男立绘
        exclude_files={e.filename for e in lib.entries if e.gender == "男"},
    )
    asyncio.run(gen.ensure_portrait(profile))

    assert svc.prompts, "未走定制生图"
    prompt = svc.prompts[0]
    assert STYLE_ANCHORS[PHOTO_CINEMATIC] in prompt, "未注入画风锚点"
    assert "透明" in PORTRAIT_STYLE and "白底" not in PORTRAIT_STYLE
    assert "短发 西装" in prompt


def test_speaking_reuses_library_portrait_without_calling_provider(tmp_path) -> None:
    """命中立绘库的角色在 speaking 表情下直接复用库图，绝不触发外网图生图覆盖。"""
    lib = PortraitLibrary(str(SHIPPED))
    svc = _FakeService(tmp_path)
    gen = StoryAssetGenerator(svc, style_version=7, portrait_library=lib)

    profile = CharacterProfile(
        character_id="c_lib", name="林微", gender="女", appearance="黑长直",
        age=23, genre="romance", art_family=PHOTO_CINEMATIC,
    )
    idle = asyncio.run(gen.ensure_portrait(profile, "idle"))
    speaking = asyncio.run(gen.ensure_portrait(profile, "speaking"))

    assert idle.url.startswith("/assets/")
    assert speaking.url == idle.url
    assert not svc.prompts, "命中立绘库后 speaking 不应再调生图模型"
