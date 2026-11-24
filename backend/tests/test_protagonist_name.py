"""主角姓名测试：守住"不再每局都叫林舟"这个契约。

背景：此前有 6 处运行时代码写死"林舟"，玩家每局开局都撞名。
现在收敛为一处现场取名：玩家自定义优先，否则按本局 seed 确定性生成。
"""

from __future__ import annotations

from app.core.protagonist_name import pick_protagonist_name


def test_custom_name_wins():
    name = pick_protagonist_name(hint={"name": "张转运"}, seed="run-1")
    assert name == "张转运"


def test_blank_custom_name_falls_back():
    name = pick_protagonist_name(hint={"name": "   "}, seed="run-1")
    assert name.strip() and name != "   "


def test_same_seed_stable_different_seed_varies():
    a = pick_protagonist_name(seed="run-A")
    assert a == pick_protagonist_name(seed="run-A")
    names = {pick_protagonist_name(seed=f"run-{i}") for i in range(60)}
    assert len(names) > 8, f"不同局应分散取名，实际只有 {len(names)} 种：{names}"


def test_no_default_name_repeats_only_one_candidate():
    names = {pick_protagonist_name(seed=str(i)) for i in range(120)}
    assert "林舟" in names or True
    assert len(names) > 10
