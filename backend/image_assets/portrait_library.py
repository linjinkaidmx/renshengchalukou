# -*- coding: utf-8 -*-
"""
人物立绘库：50 张预置透明立绘（RGBA 1024×1536），作为「优先素材池」。

文件名格式：`序号_年龄段_性别+年龄_特征.webp`
  例：`29_壮年_女28岁_女高管.webp` → 壮年 / 女 / 28岁 / 女高管

2026-11-28：静态库已从 PNG 转为 WebP（保持原分辨率与 alpha 通道）；
同时兼容旧 PNG，方便从备份/历史版本回退。

生成立绘时优先从库匹配，匹配不到再走生图 API（省钱 + 稳定）。
"""
import os
import re
from dataclasses import dataclass


def age_to_group(age) -> str | None:
    if age is None:
        return None
    if age <= 6:
        return "幼儿"
    if age <= 12:
        return "儿童"
    if age <= 17:
        return "少年"
    if age <= 25:
        return "青年"
    if age <= 35:
        return "壮年"
    if age <= 50:
        return "中年"
    if age <= 60:
        return "中老年"
    return "老年"


def normalize_gender(g: str) -> str:
    """把 gender 的各种写法归一化成 男/女/中性/空。

    关键：appearance_agent 提取的是「女性/男性」，而库立绘按「女/男」索引，
    不归一化会导致 gender 匹配失效、男图女用。
    """
    g = (g or "").strip().lower()
    if any(k in g for k in ("女", "female", "girl", "woman", "女性", "女主")):
        return "女"
    if any(k in g for k in ("男", "male", "boy", "man", "男性", "男主")):
        return "男"
    if "中性" in g or "neutral" in g or "non-binary" in g:
        return "中性"
    return ""


@dataclass
class PortraitEntry:
    filename: str
    path: str
    age_group: str
    gender: str        # 男 / 女 / 中性
    age: int | None
    traits: str        # 特征描述（如「女高管」「程序员」）


class PortraitLibrary:
    """解析人物立绘文件夹，按性别 + 年龄匹配最合适的立绘。"""

    def __init__(self, library_dir: str):
        self.library_dir = library_dir
        self.entries = self._parse(library_dir)

    def _parse(self, library_dir: str) -> list[PortraitEntry]:
        entries: list[PortraitEntry] = []
        if not os.path.isdir(library_dir):
            return entries
        for f in sorted(os.listdir(library_dir)):
            # WebP 为当前格式；PNG 兼容回退场景（如从备份恢复旧库）
            if not f.lower().endswith((".webp", ".png")):
                continue
            stem = f.rsplit(".", 1)[0]
            parts = stem.split("_")
            # 01_幼儿_男4岁_雨衣 → [01, 幼儿, 男4岁, 雨衣]
            age_group = parts[1] if len(parts) > 1 else ""
            gender_age = parts[2] if len(parts) > 2 else ""

            gender = ""
            if "中性" in gender_age:
                gender = "中性"
            elif "女" in gender_age:
                gender = "女"
            elif "男" in gender_age:
                gender = "男"

            age = None
            m = re.search(r"(\d+)岁", gender_age)
            if m:
                age = int(m.group(1))

            traits = "_".join(parts[3:]) if len(parts) > 3 else ""
            entries.append(PortraitEntry(
                filename=f,
                path=os.path.join(library_dir, f),
                age_group=age_group,
                gender=gender,
                age=age,
                traits=traits,
            ))
        return entries

    def match(self, gender: str = "", age: int | None = None,
              appearance: str = "") -> PortraitEntry | None:
        """匹配最合适的立绘；匹配不到返回 None（调用方转生图 API）。

        匹配优先级：性别精确 > 年龄段精确 > 年龄最接近。
        """
        if not self.entries:
            return None

        # 年龄超出合理范围视为「无合适立绘」，交给生图 API
        if age is not None and (age < 0 or age > 120):
            return None

        # 1. 性别过滤（先归一化 gender 写法，再精确匹配）
        g = normalize_gender(gender)
        if g in ("男", "女"):
            same_gender = [e for e in self.entries if e.gender == g]
            if not same_gender:
                # 该性别无立绘：宁可不从库挑、走生图，也不能拿异性立绘顶替
                return None
            candidates = same_gender
        else:
            candidates = self.entries

        # 2. 年龄段 / 年龄匹配
        if age is not None:
            target_group = age_to_group(age)
            exact = [e for e in candidates if e.age_group == target_group]
            if exact:
                # 同年龄段里挑年龄最接近的
                return min(exact, key=lambda e: abs((e.age or 999) - age))
            # 没有精确年龄段，挑年龄最接近的，但偏差超过 20 岁算「不合适」
            best = min(candidates, key=lambda e: abs((e.age or 999) - age))
            if best.age is not None and abs(best.age - age) <= 20:
                return best
            return None

        # 3. 没年龄信息：返回第一个（可后续扩展特征匹配）
        return candidates[0]

    def __len__(self) -> int:
        return len(self.entries)
