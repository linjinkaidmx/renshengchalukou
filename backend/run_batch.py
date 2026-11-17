# -*- coding: utf-8 -*-
"""批量跑 6 个主题：3 真实 + 3 虚幻"""
import subprocess
import sys

THEMES = [
    ("创业", "real"),
    ("分手", "real"),
    ("考研", "real"),
    ("恐怖", "horror"),
    ("灵异", "horror"),
    ("悬疑", "horror"),
]

for theme, mode in THEMES:
    print(f"\n{'=' * 60}\n主题：{theme}（{mode}）\n{'=' * 60}", flush=True)
    subprocess.run([sys.executable, "retrieve.py", theme, "--mode", mode], check=False)

print("\n全部 6 个主题跑完。", flush=True)
