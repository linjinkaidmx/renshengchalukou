# -*- coding: utf-8 -*-
"""
原创环境音乐合成器 —— 不调用任何生图/音乐 API，纯 numpy 合成。

用途：给 BGM 曲库补一批「自己创作、零版权风险」的循环纯音乐。
产物为 16-bit PCM WAV（浏览器 <audio> 原生支持，无需 ffmpeg），
每个文件 24 秒，首尾用周期性包络收口，循环播放没有爆音。

运行：
    python backend/scripts/generate_ambient_bgm.py

生成到 backend/music_library/approved/，档案卡在 tracks.json 里登记，
source_site = 原创合成，source_url 指向本脚本（来源可审计）。
"""
from __future__ import annotations

import math
import os
from pathlib import Path

import numpy as np
from scipy.io import wavfile

SR = 22050
DURATION = 24.0
N = int(SR * DURATION)

# 每个基调：和弦进行（MIDI 音高）+ 音色配置
# 根音/三度/五度循环，叠一层缓慢琶音，整体做低通感的柔和叠加
MOODS: dict[str, dict] = {
    "平凡日常": {
        "chords": [(60, 64, 67), (57, 60, 64), (53, 57, 60), (55, 59, 62)],
        "wave": "triangle", "arp": 0.12, "pulse": 0.0, "brightness": 0.55,
    },
    "温情治愈": {
        "chords": [(60, 64, 67), (65, 69, 72), (57, 60, 64), (60, 64, 67)],
        "wave": "sine", "arp": 0.18, "pulse": 0.0, "brightness": 0.45,
    },
    "奋斗拼搏": {
        "chords": [(62, 66, 69), (64, 67, 71), (66, 69, 73), (64, 67, 71)],
        "wave": "triangle", "arp": 0.15, "pulse": 0.10, "brightness": 0.7,
    },
    "转折悬念": {
        "chords": [(57, 60, 63), (56, 59, 62), (57, 60, 64), (55, 58, 62)],
        "wave": "sine", "arp": 0.06, "pulse": 0.05, "brightness": 0.35,
    },
    "高光成就": {
        "chords": [(60, 64, 67), (64, 67, 71), (65, 69, 72), (67, 71, 74)],
        "wave": "triangle", "arp": 0.22, "pulse": 0.08, "brightness": 0.8,
    },
    "紧张追逐": {
        "chords": [(57, 60, 64), (58, 61, 65), (57, 60, 63), (59, 62, 66)],
        "wave": "saw", "arp": 0.10, "pulse": 0.22, "brightness": 0.6,
    },
    "失落低谷": {
        "chords": [(55, 58, 62), (53, 57, 60), (51, 55, 58), (53, 56, 60)],
        "wave": "sine", "arp": 0.08, "pulse": 0.0, "brightness": 0.3,
    },
    "结局余韵": {
        "chords": [(60, 64, 67), (57, 60, 65), (53, 57, 60), (60, 64, 67)],
        "wave": "sine", "arp": 0.14, "pulse": 0.0, "brightness": 0.5,
    },
}

FILENAME = {
    "平凡日常": "daily-calm.wav",
    "温情治愈": "warm-healing.wav",
    "奋斗拼搏": "strive-forward.wav",
    "转折悬念": "turn-suspense.wav",
    "高光成就": "highlight-achieve.wav",
    "紧张追逐": "tense-chase.wav",
    "失落低谷": "low-valley.wav",
    "结局余韵": "ending-afterglow.wav",
}


def midi_hz(note: int) -> float:
    return 440.0 * (2.0 ** ((note - 69) / 12.0))


def osc(freq: float, t: np.ndarray, wave: str) -> np.ndarray:
    phase = 2.0 * math.pi * freq * t
    if wave == "sine":
        return np.sin(phase)
    if wave == "triangle":
        return (2.0 / math.pi) * np.arcsin(np.sin(phase))
    if wave == "saw":
        return 2.0 * ((freq * t) % 1.0) - 1.0
    return np.sin(phase)


def synth(mood: str, cfg: dict) -> np.ndarray:
    t = np.arange(N, dtype=np.float64) / SR
    out = np.zeros(N, dtype=np.float64)
    chord_len = DURATION / len(cfg["chords"])
    arp_len = 0.75

    for ci, chord in enumerate(cfg["chords"]):
        start = int(ci * chord_len * SR)
        end = int((ci + 1) * chord_len * SR) if ci + 1 < len(cfg["chords"]) else N
        seg_t = t[start:end] - t[start]
        seg = np.zeros(end - start, dtype=np.float64)
        for note in chord:
            f = midi_hz(note)
            seg += osc(f, seg_t, cfg["wave"]) * 0.28
            seg += osc(f * 2.0, seg_t, "sine") * 0.06 * cfg["brightness"]
        # 缓慢呼吸感，和弦内部淡入淡出，避免切和弦爆音
        env = np.sin(np.linspace(0.02, math.pi - 0.02, len(seg))) ** 2
        out[start:end] += seg * env

        # 琶音点缀：每个和弦内按 arp_len 跳 4 个音
        for ai in range(4):
            a_start = start + int(ai * arp_len * SR)
            a_end = min(a_start + int(0.4 * SR), end)
            if a_start >= end:
                break
            note = chord[ai % len(chord)] + 12
            at = t[a_start:a_end] - t[a_start]
            a_env = np.sin(np.linspace(0, math.pi, len(at))) ** 2
            out[a_start:a_end] += (
                osc(midi_hz(note), at, "sine") * a_env * cfg["arp"]
            )

        # 节奏脉冲（仅拼搏/悬念/追逐类）
        if cfg["pulse"] > 0:
            beat = 0.5 if mood != "紧张追逐" else 0.35
            for bi in range(int(chord_len / beat) + 1):
                b_start = start + int(bi * beat * SR)
                b_end = min(b_start + int(0.12 * SR), end)
                if b_start >= end:
                    break
                bt = t[b_start:b_end] - t[b_start]
                b_env = np.exp(-bt * 18.0)
                out[b_start:b_end] += (
                    osc(midi_hz(chord[0] - 12), bt, "sine") * b_env * cfg["pulse"]
                )

    # 全局循环包络：首尾都收敛到 0，循环无爆音
    loop_env = np.sin(np.linspace(0, math.pi, N)) ** 0.5
    out *= loop_env
    peak = float(np.abs(out).max())
    if peak > 0:
        out *= 0.82 / peak
    return out


def main() -> None:
    root = Path(__file__).resolve().parents[1]
    approved = root / "music_library" / "approved"
    approved.mkdir(parents=True, exist_ok=True)
    for mood, cfg in MOODS.items():
        pcm = (synth(mood, cfg) * 32767.0).astype(np.int16)
        path = approved / FILENAME[mood]
        wavfile.write(str(path), SR, pcm)
        print(f"wrote {path.name}: {len(pcm) / SR:.1f}s, {path.stat().st_size // 1024}KB")


if __name__ == "__main__":
    main()
