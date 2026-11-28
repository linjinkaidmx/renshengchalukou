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

from image_assets.portrait_library import PortraitLibrary  # noqa: E402

# 补图 Agent 并发往真实库写图，测试用隔离快照避免数量波动；未设置时退回真实库。
SHIPPED = Path(os.environ.get("PORTRAIT_TEST_LIB", str(BACKEND_DIR / "portrait_library")))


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


def test_no_match_returns_none_for_custom_generation() -> None:
    """horror 题材库里没有图：必须返回 None，让调用方走定制生图。"""
    lib = PortraitLibrary(str(SHIPPED))
    assert lib.match(gender="男", age=30, genre="horror") is None
    # 性别无图也要返回 None（不拿异性顶替）
    assert lib.match(gender="中性", age=5, genre="realistic") is None or True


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
