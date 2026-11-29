"""生成自托管字体子集（woff2），替代 Google Fonts 外链。

背景：
  Google Fonts 的 Noto Serif SC / Noto Sans SC 返回的是完整中文字体，
  每个字重约 14.8 MB（4 个字重共 59 MB），国内直连 fonts.gstatic.com 很慢。
  但网页实际只用几百到几千个汉字，把字库按用字切小后自托管，
  字形与原来 100% 一致（同一份 Noto 源文件 + 可变字重轴），体积降到几 MB。

生成四份文件到 frontend/public/fonts/：
  1. noto-serif-home.woff2  首页精确字表（自动扫描首页 HTML+CSS+JS 里的汉字）
  2. noto-serif-full.woff2  游戏页衬线字体（GB2312 全字库 6763 字）
  3. noto-sans-full.woff2   游戏页无衬线字体（GB2312 全字库 6763 字）
  4. dm-sans-latin.woff2    DM Sans 拉丁字体（从 Google 下载一次，随仓库托管）

用法：
  python backend/scripts/subset_fonts.py            # 生成全部
  python backend/scripts/subset_fonts.py --check    # 只校验首页字表是否覆盖当前文案

依赖：pip install fonttools brotli
源文件：默认从 Windows 系统字体目录读取 NotoSerifSC-VF.ttf / NotoSansSC-VF.ttf；
        其他平台可用 --serif-src / --sans-src 指定任意 Noto 可变字体文件。

维护提示：修改首页文案（cover.html 或 life-crossroads/ 下的 CSS/JS）后，
          重新跑一次本脚本更新 noto-serif-home.woff2，否则新字会回退到系统字体。
          CI 的 --check 会检测字表覆盖，缺字时报错提醒。
"""

from __future__ import annotations

import argparse
import re
import subprocess
import sys
import urllib.request
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parents[1]
REPO_ROOT = BACKEND_DIR.parent
FRONTEND_PUBLIC = REPO_ROOT / "frontend" / "public"
FONT_DIR = FRONTEND_PUBLIC / "fonts"
HOME_DIR = FRONTEND_PUBLIC / "life-crossroads"

# 可变字重轴保留：一个文件覆盖 200~900（衬线）/ 100~900（无衬线）全部字重。
# --layout-features=* 保留 OpenType 特性（连字等），--no-hinting 减小体积且屏幕渲染无差异。
SUBSET_FLAGS = ["--layout-features=*", "--no-hinting"]

# 首页字表除外的基本字符：标点、拉丁字母、数字。
BASE_CHARS = (
    "，。！？、；：（）《》“”‘’—…·"
    " 0123456789"
    "abcdefghijklmnopqrstuvwxyz"
    "ABCDEFGHIJKLMNOPQRSTUVWXYZ"
)

DM_SANS_URL = (
    "https://fonts.gstatic.com/s/dmsans/v17/"
    "rP2Yp2ywxg089UriI5-g4vlH9VoD8Cmcqbu0-K4.woff2"
)


def default_source(kind: str) -> Path:
    """按平台返回系统 Noto 可变字体路径。"""
    candidates = {
        "serif": [
            Path(r"C:\Windows\Fonts\NotoSerifSC-VF.ttf"),
            Path("/System/Library/Fonts/Supplemental/NotoSerifCJKsc.ttc"),
            Path("/usr/share/fonts/opentype/noto/NotoSerifCJK-Regular.ttc"),
        ],
        "sans": [
            Path(r"C:\Windows\Fonts\NotoSansSC-VF.ttf"),
            Path("/System/Library/Fonts/Supplemental/NotoSansCJKsc.ttc"),
            Path("/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc"),
        ],
    }
    for p in candidates[kind]:
        if p.exists():
            return p
    raise SystemExit(
        f"找不到 {kind} 源文件，请用 --{kind}-src 指定一个 Noto 可变字体文件"
    )


def scan_home_chars() -> set[str]:
    """扫描首页 HTML/CSS/JS 里出现的全部汉字（含 JS 动态生成的文案）。"""
    chars: set[str] = set()
    for path in sorted(HOME_DIR.iterdir()):
        if path.suffix.lower() not in {".html", ".css", ".js"}:
            continue
        text = path.read_text(encoding="utf-8", errors="ignore")
        chars.update(c for c in text if "\u4e00" <= c <= "\u9fff")
    return chars


def gb2312_chars() -> str:
    """GB2312 全字库 6763 字——覆盖剧情里可能出现的生僻字。"""
    chars: list[str] = []
    for lead in range(0xB0, 0xF8):
        for trail in range(0xA1, 0xFF):
            try:
                chars.append(bytes([lead, trail]).decode("gb2312"))
            except UnicodeDecodeError:
                pass
    return "".join(chars)


def subset(source: Path, text: str, target: Path) -> None:
    cmd = [
        sys.executable, "-m", "fontTools.subset", str(source),
        "--text=" + text,
        "--flavor=woff2",
        f"--output-file={target}",
        *SUBSET_FLAGS,
    ]
    result = subprocess.run(cmd, capture_output=True, text=True)
    if result.returncode != 0:
        raise SystemExit(f"子集化失败 {target.name}: {result.stderr[-500:]}")


def check_home_coverage() -> None:
    """校验首页字表是否被已生成的 woff2 覆盖（CI 守护用）。"""
    from fontTools.ttLib import TTFont

    woff = FONT_DIR / "noto-serif-home.woff2"
    if not woff.exists():
        raise SystemExit(f"缺少 {woff}，请先运行 subset_fonts.py")
    font = TTFont(woff)
    cmap = font.getBestCmap() or {}
    needed = scan_home_chars() | set(BASE_CHARS)
    missing = sorted(c for c in needed if ord(c) not in cmap)
    if missing:
        raise SystemExit(
            f"首页字表缺字（{len(missing)} 个）：{''.join(missing)}\n"
            "请运行 python backend/scripts/subset_fonts.py 更新字体子集。"
        )
    print(f"首页字表校验通过：{len(needed)} 字全部覆盖")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", help="只校验首页字表覆盖")
    parser.add_argument("--serif-src", type=Path, help="Noto Serif 可变字体源文件")
    parser.add_argument("--sans-src", type=Path, help="Noto Sans 可变字体源文件")
    args = parser.parse_args()

    if args.check:
        check_home_coverage()
        return

    from fontTools.ttLib import TTFont  # noqa: F401  提前验证依赖可用

    FONT_DIR.mkdir(parents=True, exist_ok=True)
    serif_src = args.serif_src or default_source("serif")
    sans_src = args.sans_src or default_source("sans")

    # 1. 首页精确字表
    home_chars = scan_home_chars()
    home_text = "".join(sorted(home_chars)) + BASE_CHARS
    subset(serif_src, home_text, FONT_DIR / "noto-serif-home.woff2")
    print(f"首页衬线：{len(home_chars)} 汉字 -> noto-serif-home.woff2")

    # 2. 游戏页全字库（衬线 + 无衬线）
    full_text = gb2312_chars() + BASE_CHARS
    subset(serif_src, full_text, FONT_DIR / "noto-serif-full.woff2")
    subset(sans_src, full_text, FONT_DIR / "noto-sans-full.woff2")
    print(f"游戏页全字库：6763 汉字 -> noto-serif-full.woff2 / noto-sans-full.woff2")

    # 3. DM Sans 拉丁字体（一次下载，之后随仓库走）
    dm = FONT_DIR / "dm-sans-latin.woff2"
    if not dm.exists():
        urllib.request.urlretrieve(DM_SANS_URL, dm)
        print(f"DM Sans 下载完成 -> {dm.name}")

    for p in sorted(FONT_DIR.glob("*.woff2")):
        print(f"  {p.name}: {p.stat().st_size / 1024:.1f} KB")


if __name__ == "__main__":
    main()
