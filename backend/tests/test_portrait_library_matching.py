# -*- coding: utf-8 -*-
"""立绘库题材/人设综合匹配回归测试。

覆盖：
1. 题材命中优先于纯年龄接近；
2. 古风题材优先古风立绘（哪怕年龄稍远）；
3. 性格气质命中；
4. 库里没有合适角色（题材无图 / 性别无图）返回 None → 调用方走定制生图；
5. 不传新参数时保持旧版性别+年龄行为。
"""
import os
import sys
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.modules.media.image.portrait_library import PortraitLibrary  # noqa: E402

# 补图 Agent 并发往真实库写图，测试用隔离快照避免数量波动；未设置时退回真实库。
SHIPPED = Path(os.environ.get("PORTRAIT_TEST_LIB", str(BACKEND_DIR / "resources" / "portraits")))


def test_shipped_library_has_tags_for_every_image() -> None:
    lib = PortraitLibrary(str(SHIPPED))
    assert len(lib) >= 50, "立绘库不应少于预置的 50 张"
    assert len(lib.tags) >= 50
    # 预置 50 张必须有标签；补图 Agent 新入库但尚未打标的图允许暂缺（match 会安全跳过）。
    preset = [e for e in lib.entries if int(e.filename.split("_")[0]) <= 50]
    assert all(e.tags for e in preset), "预置立绘存在没有标签的"


def test_genre_match_prefers_right_theme() -> None:
    """同为青年男性，suspense 题材应挑硬朗佣兵，而不是普通大学生。"""
    lib = PortraitLibrary(str(SHIPPED))
    hit = lib.match(gender="男", age=27, genre="suspense", personality="硬朗 冷静")
    assert hit is not None
    assert "佣兵" in hit.filename or "警察" in hit.filename


def test_ancient_style_prefers_ancient_portrait() -> None:
    """古风题材 + 青年男性，应优先和风剑客/书法家而不是现代西装。"""
    lib = PortraitLibrary(str(SHIPPED))
    hit = lib.match(gender="男", age=30, genre="fantasy", style="ancient",
                    personality="沉稳 儒雅")
    assert hit is not None
    assert "ancient" in hit.tags.get("styles", [])


def test_personality_match() -> None:
    """温柔治愈题材的青年女性，应挑温柔针织/医生而不是强势女高管。"""
    lib = PortraitLibrary(str(SHIPPED))
    hit = lib.match(gender="女", age=25, genre="healing", personality="温柔 体贴")
    assert hit is not None
    assert "女高管" not in hit.filename


def test_no_match_returns_none_for_custom_generation(tmp_path) -> None:
    """库里没有对应题材的图：必须返回 None，让调用方走定制生图。

    2026-11-29 补图后真实库 8 题材全有图，改用临时单题材库保持此覆盖点。
    """
    import json
    stem = "T1_青年_男30岁_上班族"
    (tmp_path / "tags.json").write_text(json.dumps({
        "tags": {stem: {"art_family": "photo-cinematic", "genres": ["realistic"],
                        "styles": ["modern"], "vibe": [], "traits": [],
                        "roles": [], "keywords": []}},
    }, ensure_ascii=False), encoding="utf-8")
    (tmp_path / f"{stem}.webp").write_bytes(b"fake")
    lib = PortraitLibrary(str(tmp_path))
    # 库里只有 realistic：查 horror 应落空走定制生图
    assert lib.match(gender="男", age=30, genre="horror") is None
    # 库里有 realistic 男图：正常命中
    assert lib.match(gender="男", age=30, genre="realistic") is not None


def test_legacy_behavior_without_new_params() -> None:
    """不传题材/风格/人设时保持旧版性别+年龄行为。"""
    lib = PortraitLibrary(str(SHIPPED))
    hit = lib.match(gender="男", age=4)
    assert hit is not None and hit.age == 4


def test_score_entry_weights_genre_above_keywords() -> None:
    """题材权重必须高于单词语命中，保证题材优先。"""
    lib = PortraitLibrary(str(SHIPPED))
    e = next(x for x in lib.entries if "佣兵" in x.filename)
    genre_score = lib.score_entry(e, genre="suspense")
    keyword_score = lib.score_entry(e, appearance="短发")
    assert genre_score > keyword_score


def test_horror_portraits_strictly_bound_to_horror_genre_only(tmp_path: Path) -> None:
    """编码层强制隔离：恐怖题材立绘只能由 horror 故事调用，任何非恐怖题材（含空题材）一律硬拦截。"""
    import asyncio
    import json

    from app.modules.media.image.entry import CharacterProfile, StoryAssetGenerator
    from app.modules.media.image.provider import LibraryOnlyProvider
    from app.modules.media.image.service import AssetService

    lib = PortraitLibrary(str(SHIPPED))
    horror_stems = {
        "103_青年_女24岁_夜班护士",
        "104_中老年_男60岁_守墓人",
        "105_中年_男45岁_废弃学校保安",
        "106_壮年_女32岁_通灵师",
        "107_中老年_女58岁_占卜师",
        "108_老年_男72岁_诡异老住户",
        "109_青年_女22岁_失踪者家属",
        "110_壮年_男34岁_邪教信徒",
        "111_青年_男20岁_精神病院病人",
        "112_中年_女41岁_凶宅中介",
        "113_青年_女23岁_灵异电台主播",
        "114_少女_女17岁_人偶感少女",
    }
    horror_files = {f"{stem}.webp" for stem in horror_stems}

    # 1. 真实库 tags.json 中：103~114 严格单标 horror + exclusive_genre；日常/悬疑角色不含 horror
    for stem in horror_stems:
        meta = lib.tags.get(stem, {})
        assert meta.get("genres") == ["horror"], f"{stem} 应严格仅绑定 horror: {meta}"
        assert meta.get("exclusive_genre") == "horror", f"{stem} 缺少 exclusive_genre=horror"
    for e in lib.entries:
        stem = e.filename.rsplit(".", 1)[0]
        if stem not in horror_stems:
            assert "horror" not in (e.tags.get("genres") or []), f"非恐怖立绘 {stem} 不应混标 horror"

    # 2. 非恐怖题材 + 空题材：即使传入极度贴合恐怖立绘的性别/年龄/人设/外貌词，也绝不会匹配出恐怖立绘
    non_horror_genres = ("realistic", "romance", "healing", "angst", "uplift", "suspense", "fantasy", "")
    probes = [
        ("男", 72, "阴鸷 佝偻 古怪", "白发 驼背 老住户"),
        ("男", 60, "枯槁 阴郁 沉默", "守墓人 提灯 油布衣"),
        ("男", 45, "紧张 多疑 疲惫", "保安 手电筒 废弃学校"),
        ("男", 34, "狂热 空洞 阴森", "灰袍 护身符"),
        ("男", 20, "迷离 恍惚 苍白", "病号服 绷带"),
        ("女", 24, "空洞 惊惧 苍白", "护士服 手电筒 苍白"),
        ("女", 32, "幽深 迷离 诡异", "暗紫长裙 水晶球 通灵师"),
        ("女", 58, "诡谲 神秘 疏离", "占卜师 塔罗牌"),
        ("女", 22, "恍惚 悲伤 绝望", "失踪 寻人启事"),
        ("女", 41, "阴冷 虚伪 精致", "中介 西装 钥匙"),
        ("女", 23, "紧张 压抑 不安", "耳机 录音笔 电台"),
        ("女", 17, "空洞 诡谲 瓷白", "洋娃娃 连衣裙"),
    ]
    for genre in non_horror_genres:
        for gender, age, personality, appearance in probes:
            hit = lib.match(
                gender=gender,
                age=age,
                appearance=appearance,
                personality=personality,
                genre=genre,
                art_family="photo-cinematic",
            )
            if hit is not None:
                assert hit.filename not in horror_files, (
                    f"非恐怖题材 {genre!r} 违规命中恐怖立绘 {hit.filename}"
                )

    # 3. 恐怖题材（含中文写法）可正常命中恐怖立绘，且不会越界挑非恐怖立绘
    hit_f = lib.match(gender="女", age=24, genre="horror", art_family="photo-cinematic", appearance="护士服")
    assert hit_f is not None and hit_f.filename in horror_files
    hit_m_zh = lib.match(gender="男", age=60, genre="恐怖", art_family="photo-cinematic", appearance="守墓人")
    assert hit_m_zh is not None and hit_m_zh.filename in horror_files

    # 4. 编码硬隔离验证（不依赖提示词/标签干净）：
    #    即使临时库故意把恐怖立绘混标 ["horror", "realistic", "suspense"]，代码层仍必须禁止非恐怖题材选用
    evil_horror = "901_老年_男72岁_测试鬼屋老人"
    normal_man = "902_壮年_男30岁_测试普通白领"
    evil_dir = tmp_path / "evil_lib"
    evil_dir.mkdir()
    (evil_dir / f"{evil_horror}.webp").write_bytes(b"h")
    (evil_dir / f"{normal_man}.webp").write_bytes(b"n")
    (evil_dir / "tags.json").write_text(
        json.dumps(
            {
                "tags": {
                    evil_horror: {
                        "genres": ["horror", "realistic", "suspense"],
                        "styles": ["modern"],
                        "art_family": "photo-cinematic",
                        "vibe": ["阴鸷"],
                        "traits": ["阴鸷"],
                        "roles": ["长辈"],
                        "keywords": ["老住户", "阴鸷"],
                    },
                    normal_man: {
                        "genres": ["realistic", "suspense"],
                        "styles": ["modern"],
                        "art_family": "photo-cinematic",
                        "vibe": ["温和"],
                        "traits": ["务实"],
                        "roles": ["配角"],
                        "keywords": ["衬衫"],
                    },
                }
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    evil_lib = PortraitLibrary(str(evil_dir))
    assert evil_lib.match(gender="男", age=72, genre="realistic", appearance="阴鸷 老住户") is None
    assert evil_lib.match(gender="男", age=72, genre="suspense", appearance="阴鸷 老住户") is None
    legacy_hit = evil_lib.match(gender="男", age=72, genre="")
    assert legacy_hit is not None and legacy_hit.filename == f"{normal_man}.webp"
    assert evil_lib.match(gender="男", age=72, genre="horror").filename == f"{evil_horror}.webp"

    # 5. 按文件名复用防护：非恐怖故事就算传入了恐怖立绘文件名，也会被 get_by_filename / ensure_portrait 拦截改配
    assert evil_lib.get_by_filename(f"{evil_horror}.webp", genre="realistic") is None
    assert evil_lib.get_by_filename(f"{evil_horror}.webp", genre="horror") is not None

    assets_dir = tmp_path / "assets"
    gen = StoryAssetGenerator(AssetService(LibraryOnlyProvider(assets_dir=str(assets_dir))), portrait_library=evil_lib)
    forged_profile = CharacterProfile(
        character_id="p_npc",
        name="普通同事",
        gender="男",
        age=30,
        appearance="衬衫",
        genre="realistic",
        art_family="photo-cinematic",
        library_file=f"{evil_horror}.webp",
    )
    res = asyncio.run(gen.ensure_portrait(forged_profile, "idle"))
    assert f"{evil_horror}.webp" not in res.url
    assert forged_profile.library_file == f"{normal_man}.webp"


def test_broad_match_distributes_evenly_across_stories() -> None:
    """限定不明显时，同题材同画风不同故事应近似等概率抽取立绘，避免总锁定同一张。"""
    import random
    from collections import Counter

    lib = PortraitLibrary(str(SHIPPED))
    rng = random.Random(42)

    scenarios = [
        (
            "realistic_f",
            dict(
                gender="女",
                age=24,
                genre="realistic",
                art_family="photo-cinematic",
                personality="温和 独立 偶尔焦虑",
                appearance="24岁年轻女性，黑色中长发，简约日常穿搭，通勤衬衫",
            ),
            8,
        ),
        (
            "fantasy_ancient_m",
            dict(
                gender="男",
                age=26,
                genre="fantasy",
                style="ancient",
                art_family="ink-wash",
                personality="",
                appearance="",
            ),
            6,
        ),
        (
            "horror_f",
            dict(
                gender="女",
                age=24,
                genre="horror",
                art_family="photo-cinematic",
                personality="",
                appearance="",
            ),
            4,
        ),
    ]

    for label, kwargs, min_unique in scenarios:
        counts: Counter[str] = Counter()
        for _ in range(120):
            hit = lib.match(**kwargs, rng=rng)
            assert hit is not None
            assert (hit.tags or {}).get("art_family") == kwargs["art_family"]
            assert kwargs["genre"] in (hit.tags or {}).get("genres", [])
            if kwargs["genre"] != "horror":
                assert PortraitLibrary.exclusive_genre_of(hit) is None
            counts[hit.filename] += 1

        assert len(counts) >= min_unique, f"{label} 抽样种类过少: {counts}"
        top_share = max(counts.values()) / 120.0
        assert top_share <= 0.35, f"{label} 被单张立绘垄断 ({top_share:.1%}): {counts}"


def test_clear_specific_match_remains_deterministic_on_target() -> None:
    """有明确身份或强特征线索时，应稳定按匹配结果返回目标立绘。"""
    import random

    lib = PortraitLibrary(str(SHIPPED))
    rng = random.Random(123)

    for _ in range(30):
        forensic = lib.match(
            gender="女",
            age=26,
            genre="suspense",
            art_family="photo-cinematic",
            personality="冷静 理智 专注",
            appearance="26岁法医，解剖服，手套，严肃",
            rng=rng,
        )
        assert forensic is not None and "法医" in forensic.filename

        nurse = lib.match(
            gender="女",
            age=24,
            genre="horror",
            art_family="photo-cinematic",
            appearance="护士服",
            rng=rng,
        )
        assert nurse is not None and nurse.filename == "103_青年_女24岁_夜班护士.webp"

        gravedigger = lib.match(
            gender="男",
            age=60,
            genre="horror",
            art_family="photo-cinematic",
            appearance="守墓人",
            rng=rng,
        )
        assert gravedigger is not None and gravedigger.filename == "104_中老年_男60岁_守墓人.webp"

        merc = lib.match(
            gender="男",
            age=27,
            genre="suspense",
            personality="硬朗 冷静",
            rng=rng,
        )
        assert merc is not None and ("佣兵" in merc.filename or "警察" in merc.filename or "刑警" in merc.filename)

        gentle = lib.match(
            gender="女",
            age=25,
            genre="healing",
            personality="温柔 体贴",
            rng=rng,
        )
        assert gentle is not None and "温柔针织" in gentle.filename


def test_legacy_unconstrained_match_breaks_ties_randomly() -> None:
    """无题材/人设/年龄的兼容调用，应在合法非恐怖立绘中随机抽样而不锁定首张。"""
    import random
    from collections import Counter

    lib = PortraitLibrary(str(SHIPPED))
    rng = random.Random(7)
    counts: Counter[str] = Counter()
    for _ in range(80):
        hit = lib.match(gender="女", rng=rng)
        assert hit is not None
        assert hit.gender == "女"
        assert PortraitLibrary.exclusive_genre_of(hit) is None
        counts[hit.filename] += 1
    assert len(counts) >= 10, f"无约束抽样过于集中: {counts}"


def test_non_horror_prefers_asian_portraits_over_western() -> None:
    """除恐怖题材外，普通故事优先抽取亚洲人立绘；仅在亚洲耗尽或显式描述欧美时回退/选用欧美立绘。"""
    import random

    lib = PortraitLibrary(str(SHIPPED))
    rng = random.Random(2026)

    # 1. 普通写实 / 言情 / 治愈故事连续抽样 100 次：应 100% 命中非欧美（亚洲）立绘
    for kwargs in (
        dict(gender="女", age=24, genre="realistic", art_family="photo-cinematic", personality="温和 独立"),
        dict(gender="男", age=28, genre="realistic", art_family="photo-cinematic", personality="务实 沉稳"),
        dict(gender="女", age=24, genre="romance", art_family="photo-cinematic"),
        dict(gender="男", age=28, genre="romance", art_family="photo-cinematic"),
        dict(gender="女", age=25, genre="healing", art_family="photo-cinematic"),
    ):
        for _ in range(100):
            hit = lib.match(**kwargs, rng=rng)
            assert hit is not None
            assert not PortraitLibrary.is_western(hit), (
                f"{kwargs} 不应在仍有亚洲立绘时抽中欧美立绘 {hit.filename}"
            )

    # 2. 亚洲候选被 exclude 用尽（或仅存欧美候选）时应平滑回退而不返回 None
    asian_romance_f = {
        e.filename
        for e in lib.entries
        if e.gender == "女"
        and (e.tags or {}).get("art_family") == "photo-cinematic"
        and "romance" in (e.tags or {}).get("genres", [])
        and not PortraitLibrary.is_western(e)
    }
    fallback_hit = lib.match(
        gender="女",
        age=25,
        genre="romance",
        art_family="photo-cinematic",
        exclude=asian_romance_f,
        rng=rng,
    )
    assert fallback_hit is not None
    assert PortraitLibrary.is_western(fallback_hit)

    # 3. 角色显式描述欧美特征时，允许直接选用对应欧美立绘
    western_explicit = lib.match(
        gender="男",
        age=33,
        genre="realistic",
        art_family="photo-cinematic",
        appearance="欧美男性，金发深目，背着相机摄影师",
        rng=rng,
    )
    assert western_explicit is not None
    assert PortraitLibrary.is_western(western_explicit)

    # 4. 恐怖题材不受亚洲优先约束，仍能正常命中恐怖立绘
    horror_hit = lib.match(
        gender="女",
        age=24,
        genre="horror",
        art_family="photo-cinematic",
        rng=rng,
    )
    assert horror_hit is not None and PortraitLibrary.exclusive_genre_of(horror_hit) == "horror"


def test_parse_age_hint_supports_chinese_and_numeric_formats() -> None:
    """支持阿拉伯数字、区间及常见中文岁数/年龄段词的准确解析。"""
    from app.modules.media.image.portrait_library import parse_age_hint

    assert parse_age_hint(24) == 24
    assert parse_age_hint("24岁") == 24
    assert parse_age_hint("20-26岁") == 23
    assert parse_age_hint("二十多岁") == 24
    assert parse_age_hint("三十五岁") == 35
    assert parse_age_hint("四十多岁") == 45
    assert parse_age_hint("五十岁") == 50
    assert parse_age_hint("六十多岁") == 65
    assert parse_age_hint("七旬老人") == 75
    assert parse_age_hint("青年") == 23
    assert parse_age_hint("中老年") == 56
    assert parse_age_hint("") is None
    assert parse_age_hint("普通外貌") is None


def test_strict_young_default_rejects_older_unless_explicitly_requested(tmp_path: Path) -> None:
    """严格年龄限定：未明确要求中老年时必须选年轻人，严禁命中中老年立绘。"""
    import asyncio
    import json
    import random

    from app.modules.media.image.entry import CharacterProfile, StoryAssetGenerator
    from app.modules.media.image.portrait_library import CHILD_AGE_GROUPS, OLDER_AGE_GROUPS
    from app.modules.media.image.provider import LibraryOnlyProvider
    from app.modules.media.image.service import AssetService

    lib = PortraitLibrary(str(SHIPPED))
    rng = random.Random(202612)

    # 1. 未传年龄时，所有题材 + 无题材连续抽样：绝不命中中老年，也默认不命中幼儿/儿童
    for genre in ("", "realistic", "romance", "healing", "angst", "uplift", "suspense", "horror", "fantasy"):
        art_fam = "ink-wash" if genre == "fantasy" else ("photo-cinematic" if genre else "")
        for gender in ("男", "女"):
            for _ in range(40):
                hit = lib.match(gender=gender, genre=genre, art_family=art_fam, rng=rng)
                assert hit is not None, f"genre={genre} gender={gender} 不应无年轻立绘"
                assert not PortraitLibrary.is_older_portrait(hit), (
                    f"未要求中老年却抽中中老年立绘: genre={genre}, {hit.filename}"
                )
                assert hit.age_group not in OLDER_AGE_GROUPS
                assert hit.age_group not in CHILD_AGE_GROUPS

    # 2. 即使传了容易蹭中老年职业词的描述（如保安/出租车司机/道长/校长），但人物年轻或未要求中老年，绝不选中老年立绘
    young_traps = [
        dict(gender="男", age=28, genre="realistic", art_family="photo-cinematic", appearance="出租车司机", personality="健谈 踏实"),
        dict(gender="男", age=26, genre="realistic", art_family="photo-cinematic", appearance="小区保安", personality="负责"),
        dict(gender="男", age=25, genre="fantasy", art_family="ink-wash", appearance="道长 道袍", personality="沉稳"),
        dict(gender="女", age=29, genre="realistic", art_family="anime-cel", appearance="校长", personality="干练"),
        dict(gender="男", age=None, genre="suspense", art_family="photo-cinematic", appearance="侦探 锁匠", personality="机敏"),
        dict(gender="女", age=None, genre="realistic", art_family="photo-cinematic", appearance="心理咨询师", personality="温和"),
    ]
    for kwargs in young_traps:
        for _ in range(20):
            hit = lib.match(**kwargs, rng=rng)
            assert hit is not None
            assert not PortraitLibrary.is_older_portrait(hit), f"{kwargs} 违规命中中老年立绘: {hit.filename}"

    # 3. 明确要求中老年（数字年龄 >= 38、中文岁数或中老年称谓）时，正常允许匹配中老年立绘
    older_explicit_cases = [
        dict(gender="男", age=50, genre="realistic", art_family="photo-cinematic", appearance="出租车司机"),
        dict(gender="女", age=68, genre="realistic", art_family="photo-cinematic", appearance="裁缝奶奶"),
        dict(gender="男", age=None, genre="realistic", art_family="photo-cinematic", appearance="五十多岁退休大爷"),
        dict(gender="女", age=None, genre="healing", art_family="anime-cel", appearance="慈祥奶奶，银发"),
        dict(gender="男", age=58, genre="fantasy", art_family="ink-wash", appearance="宗门长老"),
    ]
    for kwargs in older_explicit_cases:
        hit = lib.match(**kwargs, rng=rng)
        assert hit is not None and PortraitLibrary.is_older_portrait(hit), (
            f"明确中老年要求 {kwargs} 应命中中老年立绘，实际={getattr(hit, 'filename', None)}"
        )

    # 4. 库里仅剩中老年立绘时，未明确要求中老年必须返回 None（绝不退而求其次拿中老年顶替）
    older_only_dir = tmp_path / "older_only_lib"
    older_only_dir.mkdir()
    older_stem = "910_中老年_男58岁_门卫大爷"
    (older_only_dir / f"{older_stem}.webp").write_bytes(b"o")
    (older_only_dir / "tags.json").write_text(
        json.dumps({
            "tags": {
                older_stem: {
                    "genres": ["realistic"],
                    "styles": ["modern"],
                    "art_family": "photo-cinematic",
                    "vibe": ["稳重"],
                    "traits": ["认真"],
                    "roles": ["配角"],
                    "keywords": ["大爷"],
                }
            }
        }, ensure_ascii=False),
        encoding="utf-8",
    )
    older_only_lib = PortraitLibrary(str(older_only_dir))
    assert older_only_lib.match(gender="男", genre="realistic", art_family="photo-cinematic") is None
    assert older_only_lib.match(gender="男", age=25, genre="realistic", art_family="photo-cinematic") is None
    assert older_only_lib.match(gender="男", age=58, genre="realistic", art_family="photo-cinematic") is not None

    # 5. 旧存档复用防护：角色未要求中老年但带着旧的中老年 library_file，ensure_portrait 必须拦截并改配年轻立绘
    assert lib.get_by_filename("64_中年_男50岁_出租车司机.webp", genre="realistic", enforce_age=True, age=25) is None
    assert lib.get_by_filename("64_中年_男50岁_出租车司机.webp", genre="realistic", enforce_age=True, age=50) is not None

    assets_dir = tmp_path / "assets_young_guard"
    gen = StoryAssetGenerator(AssetService(LibraryOnlyProvider(assets_dir=str(assets_dir))), portrait_library=lib)
    stale_profile = CharacterProfile(
        character_id="p_young",
        name="年轻司机",
        gender="男",
        age=26,
        appearance="年轻男性，外套",
        genre="realistic",
        art_family="photo-cinematic",
        library_file="64_中年_男50岁_出租车司机.webp",
    )
    res = asyncio.run(gen.ensure_portrait(stale_profile, "idle"))
    assert "64_中年_男50岁_出租车司机" not in res.url
    picked = lib.get_by_filename(stale_profile.library_file)
    assert picked is not None and not PortraitLibrary.is_older_portrait(picked)


def test_custom_generation_prompt_avoids_aging_tokens_when_young(tmp_path: Path) -> None:
    """走定制生图兜底时，未明确中老年的角色 prompt 不得出现法令纹/细纹等显老词。"""
    import asyncio
    from app.modules.media.image.entry import CharacterProfile, StoryAssetGenerator

    class _MemStore:
        def get(self, _k):
            return None
        def set(self, _k, _v):
            pass

    class _FakeSvc:
        def __init__(self, assets_dir):
            self.provider = type("P", (), {"assets_dir": str(assets_dir)})()
            self.store = _MemStore()
            self.prompts = []

        async def ensure(self, _key, req):
            self.prompts.append(req.prompt)
            return type("R", (), {"image_url": "placeholder://custom"})(), None

    lib = PortraitLibrary(str(SHIPPED))
    svc = _FakeSvc(tmp_path)
    gen = StoryAssetGenerator(svc, style_version=1, portrait_library=lib)
    all_male = {e.filename for e in lib.entries if e.gender == "男"}
    for idx in range(12):
        profile = CharacterProfile(
            character_id=f"young_custom_{idx}",
            name="主角",
            gender="男",
            age=None,
            appearance="黑短发，白色衬衫",
            genre="realistic",
            art_family="photo-cinematic",
            exclude_files=all_male,
        )
        asyncio.run(gen.ensure_portrait(profile, "idle"))

    assert len(svc.prompts) == 12
    for prompt in svc.prompts:
        assert "法令纹明显" not in prompt
        assert "眼角细纹" not in prompt
        assert "轻微松弛" not in prompt
        assert "年轻面容" in prompt
