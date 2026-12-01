# -*- coding: utf-8 -*-
"""
登记表批量导入 sheet_import.py

实际工作流（2026-11-27 与库管理员确认）：
队友只负责挑歌 + 填《BGM 收歌登记表.xlsx》；管理员审核登记表后，
把 Excel + 歌曲文件交给执行者，由本模块一次性批量入库——**直接转正**，
不走"先候选再审核"的接口流（那条 API 通道保留，作为零散补歌用）。

输入：
- --sheet     队友填好的登记表 xlsx（列：序号/歌名/作者/基调/使用时机/节奏/来源网站/来源网址）
- --audio-dir 歌曲文件所在文件夹（文件名包含歌名即可匹配，扩展名 mp3/m4a/ogg/wav/flac）
- --library   曲库根目录（默认 backend/music_library）

行为：
- 逐行校验：必填项齐全、节奏 ∈ {慢,中,快}、来源网站归一化到 {Pixabay,FMA,incompetech}、网址非空；
- 按歌名在 audio-dir 里模糊匹配音频文件，复制进 approved/，文件名规范「基调-时机-歌名.mp3」；
- 档案卡直接写 status=approved 进 tracks.json（原子合并，不清掉已有条目）；
- 每个基调如果还没有默认曲，自动把该基调编号最小的一首标为默认曲（保证"有曲库就有音乐"）；
- 重复歌（歌名+基调已存在）跳过并报告；失败的行不影响其他行；
- 没找到音频文件的行只报告不入库——补齐文件后重跑即可，已入库的歌不会重复。

所有告警只打印进报告，绝不中断整个批次。
"""
from __future__ import annotations

import os
import re
import shutil
from dataclasses import dataclass, field

from .storage import VALID_RHYTHM, VALID_SOURCE_SITES, MusicLibraryStore, TrackCard

AUDIO_EXTS = (".mp3", ".m4a", ".ogg", ".wav", ".flac")

# 登记表列名 → 档案卡字段（表头要求完全一致，见《BGM 收歌登记表》）
COLUMN_ALIASES = {
    "歌名": "title",
    "作者": "artist",
    "基调": "mood",
    "使用时机": "timing",
    "节奏": "rhythm",
    "来源网站": "source_site",
    "来源网址": "source_url",
}

_SITE_NORMALIZE: list[tuple[str, str]] = [
    ("free music archive", "FMA"),
    ("fma", "FMA"),
    ("pixabay", "Pixabay"),
    ("incompetech", "incompetech"),
]

_LICENSE_BY_SITE = {
    "Pixabay": "Pixabay Content License",
    "FMA": "FMA（具体协议见来源页）",
    "incompetech": "CC BY 4.0（Kevin MacLeod）",
}

_ILLEGAL_FS_CHARS = re.compile(r'[\\/:*?"<>|\r\n\t]')


def _norm_site(raw: str) -> str:
    low = (raw or "").strip().lower()
    for needle, site in _SITE_NORMALIZE:
        if needle in low:
            return site
    return (raw or "").strip()


def _norm_rhythm(raw: str) -> str:
    low = (raw or "").strip()
    for r in VALID_RHYTHM:
        if r in low:
            return r
    return ""


def _safe_name(text: str) -> str:
    return _ILLEGAL_FS_CHARS.sub("_", text).strip() or "未命名"


def _find_audio(audio_dir: str, title: str) -> str | None:
    """在 audio_dir 里找文件名包含歌名的音频文件（忽略空格/下划线/连字符差异）。"""
    if not os.path.isdir(audio_dir):
        return None
    want = _squash(title)
    for name in sorted(os.listdir(audio_dir)):
        stem, ext = os.path.splitext(name)
        if ext.lower() not in AUDIO_EXTS:
            continue
        if want and want in _squash(stem):
            return name
    return None


def _squash(text: str) -> str:
    base = text.strip().lower()
    return base.replace(" ", "").replace("_", "").replace("-", "")


@dataclass
class ImportReport:
    """导入结果报告。"""

    total_rows: int = 0
    imported: list[str] = field(default_factory=list)
    skipped: list[str] = field(default_factory=list)        # 重复歌等原因跳过
    missing_audio: list[str] = field(default_factory=list)  # 登记了但没找到文件
    defaults_assigned: list[str] = field(default_factory=list)


def read_sheet_rows(sheet_path: str) -> list[dict]:
    """读登记表 → [{title, artist, mood, timing, rhythm, source_site, source_url}]。

    表头定位：扫描前 10 行，找到含「歌名」的行作为表头行；其下非空行都是数据。
    示例行（歌名含"示例"/"example"）自动跳过。
    """
    try:
        from openpyxl import load_workbook
    except ImportError as exc:  # pragma: no cover
        raise SystemExit("缺少依赖 openpyxl，请先 pip install openpyxl") from exc

    wb = load_workbook(sheet_path, read_only=True, data_only=True)
    ws = wb.active
    rows = [[("" if c is None else str(c).strip()) for c in row] for row in ws.iter_rows(values_only=True)]
    wb.close()

    header_row_idx = -1
    for i, row in enumerate(rows[:10]):
        if "歌名" in row:
            header_row_idx = i
            break
    if header_row_idx < 0:
        raise ValueError("登记表里找不到表头行（应包含「歌名」列）")

    header = rows[header_row_idx]
    col_map: dict[int, str] = {}
    for j, name in enumerate(header):
        field_name = COLUMN_ALIASES.get(name.strip())
        if field_name:
            col_map[j] = field_name

    out: list[dict] = []
    for row in rows[header_row_idx + 1:]:
        values = {f: (row[j] if j < len(row) else "").strip() for j, f in col_map.items()}
        if not values.get("title"):
            continue
        if "示例" in values["title"].lower() or "example" in values["title"].lower():
            continue  # 示例行
        out.append(values)
    return out


def import_from_sheet(sheet_path: str, audio_dir: str, library_dir: str) -> ImportReport:
    """把登记表批量入库（直接转正）。library_dir 下自动创建 tracks.json 与 approved/。"""
    rows = read_sheet_rows(sheet_path)
    report = ImportReport(total_rows=len(rows))

    manifest = os.path.join(library_dir, "tracks.json")
    approved_dir = os.path.join(library_dir, "approved")
    store = MusicLibraryStore(manifest_path=manifest, approved_dir=approved_dir)

    for row in rows:
        title = row.get("title", "")
        mood = row.get("mood", "")
        timing = row.get("timing", "")
        rhythm = _norm_rhythm(row.get("rhythm", ""))
        site = _norm_site(row.get("source_site", ""))
        url = row.get("source_url", "")

        if not mood or not timing or not url or site not in VALID_SOURCE_SITES:
            report.skipped.append(
                f"《{title}》({mood or '基调缺失'}/{timing or '时机缺失'})："
                f"必填项不全或来源网站无法识别（{site or '空'}），请检查登记表"
            )
            continue

        dup = any(c.title == title and c.mood == mood and c.status != "disabled"
                  for c in store.list())
        if dup:
            report.skipped.append(f"《{title}》({mood}) 已在曲库中，跳过")
            continue

        audio_name = _find_audio(audio_dir, title)
        if audio_name is None:
            report.missing_audio.append(f"《{title}》({mood})：{audio_dir} 里没有匹配的音频文件")
            continue

        # 文件按规范重命名复制进 approved/：基调-时机-歌名.mp3
        _, ext = os.path.splitext(audio_name)
        lib_filename = f"{_safe_name(mood)}-{_safe_name(timing)}-{_safe_name(title)}{ext.lower()}"
        dest = os.path.join(approved_dir, lib_filename)
        os.makedirs(approved_dir, exist_ok=True)
        if os.path.abspath(os.path.join(audio_dir, audio_name)) != os.path.abspath(dest):
            shutil.copy2(os.path.join(audio_dir, audio_name), dest)

        card = store.add(
            TrackCard(
                track_id=store.next_track_id(),
                title=title,
                artist=row.get("artist", ""),
                mood=mood,
                timing=timing,
                rhythm=rhythm if rhythm in VALID_RHYTHM else "中",
                source_url=url,
                source_site=site,
                license=_LICENSE_BY_SITE.get(site, ""),
                filename=lib_filename,
                status="approved",
                note="登记表批量导入",
            )
        )
        report.imported.append(f"{card.track_id} 《{title}》({mood}/{timing}/{rhythm}) ← {audio_name}")

    # 默认曲补齐：每个基调如果还没有默认曲，用该基调编号最小的一首顶上
    for mood in sorted({c.mood for c in store.approved_tracks() if c.mood}):
        if store.default_for_mood(mood) is None:
            first = sorted((c for c in store.approved_tracks() if c.mood == mood),
                           key=lambda c: c.track_id)[0]
            first.is_default = True
            report.defaults_assigned.append(f"{first.track_id} 《{first.title}》({mood})")

    store.save()
    return report


def format_report(report: ImportReport) -> str:
    lines = [
        f"登记表共 {report.total_rows} 行数据",
        f"✅ 成功入库 {len(report.imported)} 首：",
        *[f"   {line}" for line in report.imported],
    ]
    if report.skipped:
        lines.append(f"⏭️ 跳过 {len(report.skipped)} 条：")
        lines += [f"   {line}" for line in report.skipped]
    if report.missing_audio:
        lines.append(f"❌ 缺音频文件 {len(report.missing_audio)} 条（补齐文件后重跑即可，不会重复入库）：")
        lines += [f"   {line}" for line in report.missing_audio]
    if report.defaults_assigned:
        lines.append("📌 自动设为默认曲：")
        lines += [f"   {line}" for line in report.defaults_assigned]
    return "\n".join(lines)
