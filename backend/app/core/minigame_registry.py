"""可插拔小游戏注册表、目录预设与内置记忆序列适配器。"""
from __future__ import annotations

from collections.abc import Collection
from copy import deepcopy
import secrets
from typing import Any

from .minigame_games import (
    ClueLockGame,
    CrossroadRouteGame,
    MinefieldScanGame,
    MiniGameAdapter,
    MiniGameChallenge,
    MiniGameNotFound,
    MiniGameValidationError,
    StroopCalmGame,
    TimingStrikeGame,
)

__all__ = [
    "ClueLockGame",
    "CrossroadRouteGame",
    "DEFAULT_MINIGAME_REGISTRY",
    "MINIGAME_PRESETS",
    "MemorySequenceGame",
    "MinefieldScanGame",
    "MiniGameAdapter",
    "MiniGameChallenge",
    "MiniGameNotFound",
    "MiniGameRegistry",
    "MiniGameValidationError",
    "StroopCalmGame",
    "TimingStrikeGame",
    "get_minigame_preset",
    "list_minigame_catalog",
]


class MemorySequenceGame:
    """短时记忆挑战：记住服务端生成的符号顺序，再按顺序复现。"""

    game_type = "memory_sequence"
    _SYMBOLS = ("A", "B", "C", "D", "E", "F")

    def create_challenge(self, config: dict[str, Any]) -> MiniGameChallenge:
        try:
            sequence_length = int(config.get("sequence_length", 4))
            display_ms = int(config.get("display_ms", 2200))
            attempts = int(config.get("attempts", 1))
        except (TypeError, ValueError) as exc:
            raise MiniGameValidationError("记忆序列配置必须使用整数") from exc

        raw_symbols = config.get("symbols")
        if raw_symbols is None:
            symbols = list(self._SYMBOLS)
        else:
            if not isinstance(raw_symbols, (list, tuple)):
                raise MiniGameValidationError("symbols 必须是字符串列表")
            symbols = []
            seen: set[str] = set()
            for item in raw_symbols:
                if not isinstance(item, str):
                    raise MiniGameValidationError("symbols 只能包含非空字符串")
                cleaned = item.strip()
                if not cleaned or len(cleaned) > 12:
                    raise MiniGameValidationError("symbols 每项长度必须在 1~12 之间")
                if cleaned in seen:
                    raise MiniGameValidationError("symbols 不能包含重复项")
                seen.add(cleaned)
                symbols.append(cleaned)
            if not 3 <= len(symbols) <= 8:
                raise MiniGameValidationError("symbols 数量必须在 3~8 之间")

        if not 3 <= sequence_length <= len(symbols):
            raise MiniGameValidationError(f"sequence_length 必须在 3~{len(symbols)} 之间")
        if not 500 <= display_ms <= 3000:
            raise MiniGameValidationError("display_ms 必须在 500~3000 之间")
        if attempts != 1:
            raise MiniGameValidationError("首版记忆序列只允许一次提交")

        mode = str(config.get("mode") or "forward").strip()
        if mode not in {"forward", "reverse"}:
            raise MiniGameValidationError("mode 必须是 forward 或 reverse")
        prompt_hint = str(config.get("prompt_hint") or "").strip()[:80]

        sequence = secrets.SystemRandom().sample(symbols, sequence_length)
        expected_sequence = list(reversed(sequence)) if mode == "reverse" else sequence
        payload: dict[str, Any] = {
            "sequence": sequence,
            "display_ms": display_ms,
            "options": symbols,
            "sequence_length": sequence_length,
            "mode": mode,
        }
        if prompt_hint:
            payload["prompt_hint"] = prompt_hint
        return MiniGameChallenge(
            challenge_payload=payload,
            expected_answer={"sequence": expected_sequence},
        )

    def validate_answer(
        self, answer: dict[str, Any], expected_answer: dict[str, Any]
    ) -> bool:
        if not isinstance(answer, dict):
            raise MiniGameValidationError("answer 必须是对象")
        if set(answer) != {"sequence"}:
            raise MiniGameValidationError("answer 只允许包含 sequence，不能提交 passed 或 score")
        sequence = answer.get("sequence")
        if not isinstance(sequence, list):
            raise MiniGameValidationError("answer.sequence 必须是数组")
        if not all(isinstance(item, str) for item in sequence):
            raise MiniGameValidationError("answer.sequence 只能包含字符串")
        # 空数组用于“跳过挑战”，按失败分支处理。
        return sequence == expected_answer.get("sequence")


class MiniGameRegistry:
    """通过 game_type 注册适配器，故事引擎不依赖具体小游戏实现。"""

    def __init__(self, adapters: tuple[MiniGameAdapter, ...] = ()) -> None:
        self._adapters: dict[str, MiniGameAdapter] = {}
        for adapter in adapters:
            self.register(adapter)

    def register(self, adapter: MiniGameAdapter) -> None:
        game_type = str(adapter.game_type).strip()
        if not game_type:
            raise ValueError("小游戏适配器必须声明 game_type")
        if game_type in self._adapters:
            raise ValueError(f"小游戏类型重复注册: {game_type}")
        self._adapters[game_type] = adapter

    def get(self, game_type: str) -> MiniGameAdapter:
        adapter = self._adapters.get(game_type)
        if adapter is None:
            raise MiniGameNotFound(f"不支持的小游戏类型: {game_type}")
        return adapter

    def list_types(self) -> tuple[str, ...]:
        return tuple(sorted(self._adapters))


MINIGAME_PRESETS: tuple[dict[str, Any], ...] = (
    {
        "type": "memory_sequence",
        "title": "记住这组线索",
        "category": "记忆",
        "summary": "在倒计时内记住 4 个关键线索词的顺序，再按原顺序复现。",
        "estimated_seconds": 12,
        "config": {
            "sequence_length": 4,
            "display_ms": 2200,
            "attempts": 1,
            "symbols": ["门禁", "车票", "密钥", "便签", "录音", "工牌"],
        },
    },
    {
        "type": "timing_strike",
        "title": "把握关键时机",
        "category": "反应",
        "summary": "共 3 轮节拍摆动，在游标落入绿色最佳窗口时点击拍板（命中 2 轮即过关）。",
        "estimated_seconds": 12,
        "config": {
            "rounds": 3,
            "required_hits": 2,
            "window_widths": [0.24, 0.20, 0.17],
            "speeds_ms": [1500, 1250, 1050],
        },
    },
    {
        "type": "minefield_scan",
        "title": "识破隐匿雷区",
        "category": "推理",
        "summary": "根据盘面上已翻开的数字推算出唯一隐患位置，一次标出全部 3 处暗雷。",
        "estimated_seconds": 18,
        "config": {
            "rows": 4,
            "cols": 4,
            "mines": 3,
            "hidden_safe_count": 3,
        },
    },
    {
        "type": "stroop_calm",
        "title": "高压之下稳住心态",
        "category": "专注",
        "summary": "连续 5 轮文字与颜色相互干扰，看清每轮指令后迅速作答（答对 4 轮过关）。",
        "estimated_seconds": 15,
        "config": {
            "rounds": 5,
            "required_correct": 4,
            "round_ms": 2800,
        },
    },
    {
        "type": "clue_lock",
        "title": "解开线索密码锁",
        "category": "逻辑",
        "summary": "综合几条已知验证提示，推理并拨出唯一的 3 位数字密码。",
        "estimated_seconds": 22,
        "config": {
            "digits": 3,
        },
    },
    {
        "type": "crossroad_route",
        "title": "打通眼前的岔路",
        "category": "空间",
        "summary": "点击旋转棋盘上的路段，将左上「现状」与右下「破局」彻底连通。",
        "estimated_seconds": 16,
        "config": {
            "size": 3,
        },
    },
)

_PRESETS_BY_TYPE: dict[str, dict[str, Any]] = {
    preset["type"]: preset for preset in MINIGAME_PRESETS
}


def get_minigame_preset(
    game_type: str | None = None,
    *,
    exclude_types: Collection[str] = (),
) -> dict[str, Any]:
    """按类型获取小游戏预设；未指定时随机挑选一款，优先避开同局已出现过的类型。"""
    if game_type is None:
        excluded = set(exclude_types)
        pool = [preset for preset in MINIGAME_PRESETS if preset["type"] not in excluded]
        preset = secrets.choice(pool or MINIGAME_PRESETS)
    else:
        preset = _PRESETS_BY_TYPE.get(game_type)
        if preset is None:
            raise MiniGameNotFound(f"不支持的小游戏类型: {game_type}")
    return deepcopy(preset)


def list_minigame_catalog() -> list[dict[str, Any]]:
    """返回前端实验室页面与故事系统共用的小游戏目录。"""
    return [
        {
            "type": preset["type"],
            "title": preset["title"],
            "category": preset["category"],
            "summary": preset["summary"],
            "estimated_seconds": preset["estimated_seconds"],
        }
        for preset in MINIGAME_PRESETS
    ]


DEFAULT_MINIGAME_REGISTRY = MiniGameRegistry(
    (
        MemorySequenceGame(),
        TimingStrikeGame(),
        MinefieldScanGame(),
        StroopCalmGame(),
        ClueLockGame(),
        CrossroadRouteGame(),
    )
)
