"""可插拔小游戏注册表与首版记忆序列适配器。"""
from __future__ import annotations

from dataclasses import dataclass
import secrets
from typing import Any, Protocol


@dataclass(frozen=True)
class MiniGameChallenge:
    """安全展示数据与仅服务端持有的标准答案。"""

    challenge_payload: dict[str, Any]
    expected_answer: dict[str, Any]


class MiniGameAdapter(Protocol):
    game_type: str

    def create_challenge(self, config: dict[str, Any]) -> MiniGameChallenge: ...

    def validate_answer(
        self, answer: dict[str, Any], expected_answer: dict[str, Any]
    ) -> bool: ...


class MiniGameNotFound(LookupError):
    """没有注册对应小游戏。"""


class MiniGameValidationError(ValueError):
    """小游戏配置或提交格式不符合契约。"""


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

        sequence = secrets.SystemRandom().sample(symbols, sequence_length)
        return MiniGameChallenge(
            challenge_payload={
                "sequence": sequence,
                "display_ms": display_ms,
                "options": symbols,
                "sequence_length": sequence_length,
            },
            expected_answer={"sequence": sequence},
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


DEFAULT_MINIGAME_REGISTRY = MiniGameRegistry((MemorySequenceGame(),))
