# -*- coding: utf-8 -*-
"""登记表批量导入测试：xlsx 解析、文件匹配、入库转正、默认曲补齐、重复与缺文件处理。"""
from __future__ import annotations

from pathlib import Path

import pytest

from app.modules.media.music.sheet_import import import_from_sheet, read_sheet_rows
from app.modules.media.music.storage import MusicLibraryStore

openpyxl = pytest.importorskip("openpyxl")


def make_sheet(path: Path, rows: list[dict]) -> None:
    """按《BGM 收歌登记表》的列结构造一张 xlsx。"""
    from openpyxl import Workbook

    wb = Workbook()
    ws = wb.active
    ws.title = "BGM收歌登记表"
    ws.append(["BGM 收歌登记表", "", "", "", "", "", "", ""])
    ws.append(["（示例行）", "示例歌曲", "张三", "平凡日常", "开场铺垫", "慢", "Pixabay", "https://pixabay.com/music/demo"])
    ws.append([])
    ws.append(["序号", "歌名", "作者", "基调", "使用时机", "节奏", "来源网站", "来源网址"])
    for i, row in enumerate(rows, start=1):
        ws.append([i, row.get("歌名", ""), row.get("作者", ""), row.get("基调", ""),
                   row.get("使用时机", ""), row.get("节奏", ""), row.get("来源网站", ""),
                   row.get("来源网址", "")])
    wb.save(path)


@pytest.fixture()
def library(tmp_path: Path) -> Path:
    lib = tmp_path / "music_library"
    (lib / "approved").mkdir(parents=True)
    return lib


def test_read_sheet_rows_skips_banner_and_example(tmp_path: Path):
    sheet = tmp_path / "登记表.xlsx"
    make_sheet(sheet, [
        {"歌名": "Sunrise", "作者": "A", "基调": "平凡日常", "使用时机": "开场铺垫",
         "节奏": "慢", "来源网站": "Pixabay", "来源网址": "https://pixabay.com/music/sunrise"},
    ])
    rows = read_sheet_rows(str(sheet))
    assert len(rows) == 1  # 示例行与标题行被跳过
    assert rows[0]["title"] == "Sunrise"
    assert rows[0]["mood"] == "平凡日常"


def test_import_end_to_end(tmp_path: Path, library: Path):
    sheet = tmp_path / "登记表.xlsx"
    audio = tmp_path / "songs"
    audio.mkdir()
    (audio / "sunrise-pixabay-12345.mp3").write_bytes(b"fake")
    (audio / "warm_piano_FMA_9.mp3").write_bytes(b"fake")
    make_sheet(sheet, [
        {"歌名": "Sunrise", "作者": "A", "基调": "平凡日常", "使用时机": "开场铺垫",
         "节奏": "慢", "来源网站": "pixabay", "来源网址": "https://pixabay.com/music/sunrise"},
        {"歌名": "Warm Piano", "作者": "B", "基调": "温情治愈", "使用时机": "剧情推进",
         "节奏": "中", "来源网站": "FMA (Free Music Archive)", "来源网址": "https://freemusicarchive.org/x"},
    ])

    report = import_from_sheet(str(sheet), str(audio), str(library))
    assert len(report.imported) == 2
    assert report.missing_audio == []
    assert len(report.defaults_assigned) == 2  # 两个基调各补一首默认曲

    store = MusicLibraryStore(str(library / "tracks.json"), str(library / "approved"))
    cards = store.approved_tracks()
    assert len(cards) == 2
    sunrise = next(c for c in cards if c.title == "Sunrise")
    # 文件名规范「基调-时机-歌名.mp3」+ 来源网站归一化 + 直接转正
    assert sunrise.filename == "平凡日常-开场铺垫-Sunrise.mp3"
    assert sunrise.source_site == "Pixabay"
    assert sunrise.status == "approved"
    assert sunrise.is_default is True
    assert (library / "approved" / sunrise.filename).is_file()


def test_import_missing_audio_reported_not_fatal(tmp_path: Path, library: Path):
    sheet = tmp_path / "登记表.xlsx"
    audio = tmp_path / "songs"
    audio.mkdir()
    (audio / "night-run.mp3").write_bytes(b"fake")
    make_sheet(sheet, [
        {"歌名": "Night Run", "作者": "A", "基调": "紧张追逐", "使用时机": "冲突紧张段",
         "节奏": "快", "来源网站": "incompetech", "来源网址": "https://incompetech.com/n"},
        {"歌名": "Ghost Town", "作者": "B", "基调": "失落低谷", "使用时机": "收尾余韵",
         "节奏": "慢", "来源网站": "FMA", "来源网址": "https://freemusicarchive.org/g"},
    ])
    report = import_from_sheet(str(sheet), str(audio), str(library))
    assert len(report.imported) == 1
    assert len(report.missing_audio) == 1
    assert "Ghost Town" in report.missing_audio[0]
    # 只入找到文件的那首，且是唯一基调 → 默认曲
    store = MusicLibraryStore(str(library / "tracks.json"), str(library / "approved"))
    assert [c.title for c in store.approved_tracks()] == ["Night Run"]
    assert store.default_for_mood("紧张追逐").title == "Night Run"


def test_import_skips_invalid_and_duplicate_rows(tmp_path: Path, library: Path):
    sheet = tmp_path / "登记表.xlsx"
    audio = tmp_path / "songs"
    audio.mkdir()
    (audio / "sun.mp3").write_bytes(b"fake")
    make_sheet(sheet, [
        # 合法行
        {"歌名": "Sun", "作者": "A", "基调": "平凡日常", "使用时机": "开场铺垫",
         "节奏": "慢", "来源网站": "Pixabay", "来源网址": "https://pixabay.com/s"},
        # 重复歌（同歌名同基调）
        {"歌名": "Sun", "作者": "A", "基调": "平凡日常", "使用时机": "开场铺垫",
         "节奏": "慢", "来源网站": "Pixabay", "来源网址": "https://pixabay.com/s"},
        # 来源网站乱写 → 跳过
        {"歌名": "Bad", "作者": "B", "基调": "奋斗拼搏", "使用时机": "剧情推进",
         "节奏": "快", "来源网站": "网易云", "来源网址": "https://music.163.com/x"},
        # 缺来源网址 → 跳过
        {"歌名": "NoUrl", "作者": "C", "基调": "高光成就", "使用时机": "高潮时刻",
         "节奏": "快", "来源网站": "FMA", "来源网址": ""},
    ])
    report = import_from_sheet(str(sheet), str(audio), str(library))
    assert len(report.imported) == 1
    assert len(report.skipped) == 3

    # 重跑整张表：唯一合法行因重复被跳过，不会二次入库
    report2 = import_from_sheet(str(sheet), str(audio), str(library))
    assert len(report2.imported) == 0
    assert len(report2.skipped) == 4  # 原 3 条 + 合法行这次变重复
    store = MusicLibraryStore(str(library / "tracks.json"), str(library / "approved"))
    assert len(store.approved_tracks()) == 1


def test_import_replaces_existing_default_only_when_needed(tmp_path: Path, library: Path):
    """已有默认曲的基调，新导入的歌不抢默认曲标记。"""
    sheet = tmp_path / "登记表.xlsx"
    audio = tmp_path / "songs"
    audio.mkdir()
    (audio / "a.mp3").write_bytes(b"fake")
    (audio / "b.mp3").write_bytes(b"fake")

    # 第一批：A 成为平凡日常默认曲
    make_sheet(sheet, [
        {"歌名": "A", "基调": "平凡日常", "使用时机": "开场铺垫", "节奏": "慢",
         "来源网站": "Pixabay", "来源网址": "https://pixabay.com/a"},
    ])
    import_from_sheet(str(sheet), str(audio), str(library))

    # 第二批：B 入库，默认曲仍是 A
    make_sheet(sheet, [
        {"歌名": "B", "基调": "平凡日常", "使用时机": "剧情推进", "节奏": "中",
         "来源网站": "Pixabay", "来源网址": "https://pixabay.com/b"},
    ])
    report = import_from_sheet(str(sheet), str(audio), str(library))
    assert len(report.imported) == 1
    assert report.defaults_assigned == []

    store = MusicLibraryStore(str(library / "tracks.json"), str(library / "approved"))
    assert store.default_for_mood("平凡日常").title == "A"
