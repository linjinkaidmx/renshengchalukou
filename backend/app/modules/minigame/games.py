"""可插拔小游戏协议与内置 5 款新增小游戏适配器。"""
from __future__ import annotations

from collections import deque
from dataclasses import dataclass
import itertools
import math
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


def _parse_int(value: Any, default: int, field_name: str) -> int:
    raw = default if value is None else value
    if isinstance(raw, bool):
        raise MiniGameValidationError(f"{field_name} 必须是整数")
    try:
        return int(raw)
    except (TypeError, ValueError) as exc:
        raise MiniGameValidationError(f"{field_name} 必须是整数") from exc


def _parse_float(value: Any, field_name: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise MiniGameValidationError(f"{field_name} 必须是有效数字")
    num = float(value)
    if not math.isfinite(num):
        raise MiniGameValidationError(f"{field_name} 不能为 NaN 或无穷大")
    return num


class TimingStrikeGame:
    """关键时机挑战：游标往返摆动时，在高亮最佳窗口内完成拍板。"""

    game_type = "timing_strike"
    _DEFAULT_WIDTHS = (0.24, 0.20, 0.17)
    _DEFAULT_SPEEDS_MS = (1500, 1250, 1050)

    def create_challenge(self, config: dict[str, Any]) -> MiniGameChallenge:
        rounds = _parse_int(config.get("rounds"), 3, "rounds")
        if not 2 <= rounds <= 5:
            raise MiniGameValidationError("rounds 必须在 2~5 之间")
        required_hits = _parse_int(config.get("required_hits"), 2, "required_hits")
        if not 1 <= required_hits <= rounds:
            raise MiniGameValidationError(f"required_hits 必须在 1~{rounds} 之间")

        raw_widths = config.get("window_widths")
        if raw_widths is None:
            widths = [
                self._DEFAULT_WIDTHS[min(i, len(self._DEFAULT_WIDTHS) - 1)]
                for i in range(rounds)
            ]
        else:
            if not isinstance(raw_widths, (list, tuple)) or len(raw_widths) < rounds:
                raise MiniGameValidationError("window_widths 必须是长度不少于 rounds 的数组")
            widths = []
            for idx in range(rounds):
                width = _parse_float(raw_widths[idx], f"window_widths[{idx}]")
                if not 0.08 <= width <= 0.50:
                    raise MiniGameValidationError("window_widths 每项必须在 0.08~0.50 之间")
                widths.append(width)

        raw_speeds = config.get("speeds_ms")
        if raw_speeds is None:
            speeds = [
                self._DEFAULT_SPEEDS_MS[min(i, len(self._DEFAULT_SPEEDS_MS) - 1)]
                for i in range(rounds)
            ]
        else:
            if not isinstance(raw_speeds, (list, tuple)) or len(raw_speeds) < rounds:
                raise MiniGameValidationError("speeds_ms 必须是长度不少于 rounds 的数组")
            speeds = []
            for idx in range(rounds):
                speed = _parse_int(raw_speeds[idx], 1250, f"speeds_ms[{idx}]")
                if not 400 <= speed <= 4000:
                    raise MiniGameValidationError("speeds_ms 每项必须在 400~4000 之间")
                speeds.append(speed)

        rng = secrets.SystemRandom()
        round_payloads: list[dict[str, Any]] = []
        expected_windows: list[list[float]] = []

        for idx in range(rounds):
            width = widths[idx]
            min_start = 0.18
            max_start = max(min_start, 0.82 - width)
            start = round(min_start + rng.random() * (max_start - min_start), 4)
            end = round(start + width, 4)
            phase_offset = round(rng.random(), 4)
            round_payloads.append(
                {
                    "index": idx,
                    "window_start": start,
                    "window_end": end,
                    "half_period_ms": speeds[idx],
                    "phase_offset": phase_offset,
                }
            )
            expected_windows.append([start, end])

        return MiniGameChallenge(
            challenge_payload={
                "rounds": round_payloads,
                "required_hits": required_hits,
            },
            expected_answer={
                "windows": expected_windows,
                "required_hits": required_hits,
            },
        )

    def validate_answer(
        self, answer: dict[str, Any], expected_answer: dict[str, Any]
    ) -> bool:
        if not isinstance(answer, dict):
            raise MiniGameValidationError("answer 必须是对象")
        if set(answer) != {"positions"}:
            raise MiniGameValidationError("answer 只允许包含 positions，不能提交 passed 或 score")
        positions = answer.get("positions")
        if not isinstance(positions, list):
            raise MiniGameValidationError("answer.positions 必须是数组")
        # 空数组用于“跳过挑战”，按失败分支处理。
        if not positions:
            return False

        windows = expected_answer.get("windows") or []
        required_hits = int(expected_answer.get("required_hits", 1))
        if len(positions) != len(windows):
            raise MiniGameValidationError(f"positions 数量必须为 {len(windows)}")

        hits = 0
        for idx, raw_pos in enumerate(positions):
            pos = _parse_float(raw_pos, f"positions[{idx}]")
            if not 0.0 <= pos <= 1.0:
                raise MiniGameValidationError("positions 每项必须在 0~1 之间")
            start, end = float(windows[idx][0]), float(windows[idx][1])
            if start - 1e-4 <= pos <= end + 1e-4:
                hits += 1
        return hits >= required_hits


def _neighbors(r: int, c: int, rows: int, cols: int) -> list[tuple[int, int]]:
    out: list[tuple[int, int]] = []
    for dr in (-1, 0, 1):
        for dc in (-1, 0, 1):
            if dr == 0 and dc == 0:
                continue
            nr, nc = r + dr, c + dc
            if 0 <= nr < rows and 0 <= nc < cols:
                out.append((nr, nc))
    return out


def _d4_transform(
    pts: set[tuple[int, int]], size: int, flip_h: bool, flip_v: bool, transpose: bool
) -> set[tuple[int, int]]:
    out: set[tuple[int, int]] = set()
    for r, c in pts:
        nr = (size - 1 - r) if flip_v else r
        nc = (size - 1 - c) if flip_h else c
        if transpose:
            nr, nc = nc, nr
        out.add((nr, nc))
    return out


class MinefieldScanGame:
    """避开雷区（方案 A 残局标雷）：根据已翻开数字推理出唯一雷区并全部标出。"""

    game_type = "minefield_scan"

    # 默认 4x4 (3 雷 + 3 隐藏安全格) 确定性唯一解母版（经旋转/镜像变换复用）
    _FALLBACK_MINES = {(0, 0), (1, 3), (3, 1)}
    _FALLBACK_HIDDEN_SAFE = {(0, 2), (2, 1), (3, 3)}

    @staticmethod
    def _compute_clues(
        rows: int, cols: int, mines_set: set[tuple[int, int]]
    ) -> dict[tuple[int, int], int]:
        clues: dict[tuple[int, int], int] = {}
        for r in range(rows):
            for c in range(cols):
                if (r, c) in mines_set:
                    continue
                clues[(r, c)] = sum(
                    1 for nb in _neighbors(r, c, rows, cols) if nb in mines_set
                )
        return clues

    @staticmethod
    def _count_unique_solutions(
        rows: int,
        cols: int,
        revealed_clues: dict[tuple[int, int], int],
        unknown_cells: list[tuple[int, int]],
        mine_count: int,
    ) -> int:
        if len(unknown_cells) < mine_count:
            return 0
        # 仅保留邻域内存在未知格的数字格作为约束，加速求解
        constraints: list[tuple[tuple[tuple[int, int], ...], int]] = []
        unknown_set = set(unknown_cells)
        for cell, clue in revealed_clues.items():
            adj_unknown = tuple(nb for nb in _neighbors(cell[0], cell[1], rows, cols) if nb in unknown_set)
            if adj_unknown:
                constraints.append((adj_unknown, clue))

        solutions = 0
        for combo in itertools.combinations(unknown_cells, mine_count):
            candidate = set(combo)
            if all(sum(1 for cell in adj if cell in candidate) == need for adj, need in constraints):
                solutions += 1
                if solutions > 1:
                    return solutions
        return solutions

    def _build_unique_board(
        self, rows: int, cols: int, mine_count: int, hidden_safe_count: int
    ) -> tuple[int, int, set[tuple[int, int]], set[tuple[int, int]], dict[tuple[int, int], int]]:
        rng = secrets.SystemRandom()
        all_cells = [(r, c) for r in range(rows) for c in range(cols)]

        # 阶段 1：随机采样直接命中唯一解
        for _ in range(90):
            mines_list = rng.sample(all_cells, mine_count)
            mines_set = set(mines_list)
            safe_cells = [cell for cell in all_cells if cell not in mines_set]
            hidden_safe = set(rng.sample(safe_cells, hidden_safe_count))
            revealed_cells = {cell for cell in safe_cells if cell not in hidden_safe}
            clues = self._compute_clues(rows, cols, mines_set)
            revealed_clues = {cell: clues[cell] for cell in revealed_cells}
            unknown_cells = sorted(mines_set | hidden_safe)
            if self._count_unique_solutions(rows, cols, revealed_clues, unknown_cells, mine_count) == 1:
                return rows, cols, mines_set, revealed_cells, clues

        # 阶段 2：从全翻开安全格逐步挑出保持唯一解的隐藏安全格
        for _ in range(24):
            mines_set = set(rng.sample(all_cells, mine_count))
            clues = self._compute_clues(rows, cols, mines_set)
            safe_cells = [cell for cell in all_cells if cell not in mines_set]
            rng.shuffle(safe_cells)
            hidden_safe: set[tuple[int, int]] = set()
            revealed_cells = set(safe_cells)
            for candidate_hide in safe_cells:
                if len(hidden_safe) >= hidden_safe_count:
                    break
                trial_hidden = hidden_safe | {candidate_hide}
                trial_revealed = revealed_cells - {candidate_hide}
                revealed_clues = {cell: clues[cell] for cell in trial_revealed}
                unknown_cells = sorted(mines_set | trial_hidden)
                if self._count_unique_solutions(rows, cols, revealed_clues, unknown_cells, mine_count) == 1:
                    hidden_safe = trial_hidden
                    revealed_cells = trial_revealed
            if len(hidden_safe) == hidden_safe_count:
                return rows, cols, mines_set, revealed_cells, clues

        # 阶段 3：默认 4x4 确定性唯一解母版随机对称变换
        flip_h = bool(rng.randrange(2))
        flip_v = bool(rng.randrange(2))
        transpose = bool(rng.randrange(2))
        mines_set = _d4_transform(self._FALLBACK_MINES, 4, flip_h, flip_v, transpose)
        hidden_safe = _d4_transform(self._FALLBACK_HIDDEN_SAFE, 4, flip_h, flip_v, transpose)
        all_4x4 = {(r, c) for r in range(4) for c in range(4)}
        revealed_cells = all_4x4 - mines_set - hidden_safe
        clues = self._compute_clues(4, 4, mines_set)
        return 4, 4, mines_set, revealed_cells, clues

    def create_challenge(self, config: dict[str, Any]) -> MiniGameChallenge:
        rows = _parse_int(config.get("rows"), 4, "rows")
        cols = _parse_int(config.get("cols"), 4, "cols")
        mines = _parse_int(config.get("mines"), 3, "mines")
        hidden_safe_count = _parse_int(config.get("hidden_safe_count"), 3, "hidden_safe_count")

        if not 4 <= rows <= 5 or not 4 <= cols <= 5:
            raise MiniGameValidationError("rows 和 cols 必须在 4~5 之间")
        if not 2 <= mines <= 5:
            raise MiniGameValidationError("mines 必须在 2~5 之间")
        if not 2 <= hidden_safe_count <= 5:
            raise MiniGameValidationError("hidden_safe_count 必须在 2~5 之间")
        max_unknown = min(rows * cols - 4, 10)
        if mines + hidden_safe_count > max_unknown:
            raise MiniGameValidationError(f"mines + hidden_safe_count 不能超过 {max_unknown}")

        actual_rows, actual_cols, mines_set, revealed_cells, clues = self._build_unique_board(
            rows, cols, mines, hidden_safe_count
        )
        cells_payload: list[dict[str, Any]] = []
        for r in range(actual_rows):
            for c in range(actual_cols):
                is_revealed = (r, c) in revealed_cells
                cells_payload.append(
                    {
                        "r": r,
                        "c": c,
                        "revealed": is_revealed,
                        "clue": clues[(r, c)] if is_revealed else None,
                    }
                )

        expected_mines = sorted(f"{r},{c}" for r, c in mines_set)
        return MiniGameChallenge(
            challenge_payload={
                "rows": actual_rows,
                "cols": actual_cols,
                "mine_count": len(expected_mines),
                "cells": cells_payload,
            },
            expected_answer={"mines": expected_mines},
        )

    def validate_answer(
        self, answer: dict[str, Any], expected_answer: dict[str, Any]
    ) -> bool:
        if not isinstance(answer, dict):
            raise MiniGameValidationError("answer 必须是对象")
        if set(answer) != {"flagged"}:
            raise MiniGameValidationError("answer 只允许包含 flagged，不能提交 passed 或 score")
        flagged = answer.get("flagged")
        if not isinstance(flagged, list):
            raise MiniGameValidationError("answer.flagged 必须是数组")
        if not all(isinstance(item, str) for item in flagged):
            raise MiniGameValidationError("answer.flagged 只能包含坐标字符串")
        # 空数组用于“跳过挑战”，按失败分支处理。
        if not flagged:
            return False

        cleaned = [item.strip() for item in flagged]
        if any(not item for item in cleaned):
            raise MiniGameValidationError("answer.flagged 不能包含空坐标")
        if len(set(cleaned)) != len(cleaned):
            raise MiniGameValidationError("answer.flagged 不能包含重复坐标")

        expected_mines = sorted(str(x) for x in (expected_answer.get("mines") or []))
        return sorted(cleaned) == expected_mines


class StroopCalmGame:
    """稳住心态（Stroop 抗干扰快选）：按每轮提示忽略字义或颜色干扰并快选。"""

    game_type = "stroop_calm"
    _COLORS: tuple[tuple[str, str, str], ...] = (
        ("blue", "蓝", "#2563eb"),
        ("red", "红", "#dc2626"),
        ("green", "绿", "#059669"),
        ("amber", "黄", "#d97706"),
    )

    def create_challenge(self, config: dict[str, Any]) -> MiniGameChallenge:
        rounds = _parse_int(config.get("rounds"), 5, "rounds")
        if not 3 <= rounds <= 8:
            raise MiniGameValidationError("rounds 必须在 3~8 之间")
        required_correct = _parse_int(
            config.get("required_correct"), max(1, rounds - 1), "required_correct"
        )
        if not 1 <= required_correct <= rounds:
            raise MiniGameValidationError(f"required_correct 必须在 1~{rounds} 之间")
        round_ms = _parse_int(config.get("round_ms"), 2800, "round_ms")
        if not 1200 <= round_ms <= 5000:
            raise MiniGameValidationError("round_ms 必须在 1200~5000 之间")

        rng = secrets.SystemRandom()
        # 构建同时包含“按颜色”和“按字义”的混排规则列表，避免单调同规则
        ink_count = rounds // 2 + (1 if rounds % 2 and rng.randrange(2) else 0)
        ink_count = max(1, min(rounds - 1, ink_count))
        rules = ["ink"] * ink_count + ["word"] * (rounds - ink_count)
        rng.shuffle(rules)

        round_payloads: list[dict[str, Any]] = []
        expected_answers: list[str] = []
        for idx, rule in enumerate(rules):
            word_item = rng.choice(self._COLORS)
            ink_candidates = [item for item in self._COLORS if item[0] != word_item[0]]
            ink_item = rng.choice(ink_candidates)
            round_payloads.append(
                {
                    "index": idx,
                    "rule": rule,
                    "word_label": word_item[1],
                    "ink_color": ink_item[2],
                }
            )
            expected_answers.append(ink_item[0] if rule == "ink" else word_item[0])

        return MiniGameChallenge(
            challenge_payload={
                "rounds": round_payloads,
                "options": [
                    {"key": key, "label": label, "color": color}
                    for key, label, color in self._COLORS
                ],
                "required_correct": required_correct,
                "round_ms": round_ms,
            },
            expected_answer={
                "answers": expected_answers,
                "required_correct": required_correct,
            },
        )

    def validate_answer(
        self, answer: dict[str, Any], expected_answer: dict[str, Any]
    ) -> bool:
        if not isinstance(answer, dict):
            raise MiniGameValidationError("answer 必须是对象")
        if set(answer) != {"answers"}:
            raise MiniGameValidationError("answer 只允许包含 answers，不能提交 passed 或 score")
        answers = answer.get("answers")
        if not isinstance(answers, list):
            raise MiniGameValidationError("answer.answers 必须是数组")
        if not all(isinstance(item, str) for item in answers):
            raise MiniGameValidationError("answer.answers 只能包含字符串")
        # 空数组用于“跳过挑战”，按失败分支处理。
        if not answers:
            return False

        expected = expected_answer.get("answers") or []
        required_correct = int(expected_answer.get("required_correct", len(expected)))
        if len(answers) != len(expected):
            raise MiniGameValidationError(f"answers 数量必须为 {len(expected)}")

        correct = sum(
            1
            for given, target in zip(answers, expected)
            if given.strip() == str(target)
        )
        return correct >= required_correct


def _score_clue_code(guess: str, secret: str) -> tuple[int, int]:
    exact = sum(1 for g, s in zip(guess, secret) if g == s)
    misplaced = len(set(guess) & set(secret)) - exact
    return exact, misplaced


_ALL_3_CODES: tuple[str, ...] = tuple(
    "".join(str(d) for d in perm) for perm in itertools.permutations(range(10), 3)
)


class ClueLockGame:
    """线索密码锁：根据几条结构化数字推理线索解出唯一的 3 位密码。"""

    game_type = "clue_lock"
    # 经典 4 线索唯一解（042），用于极小概率随机抽样未收敛时进行 0~9 双射置换兜底
    _FALLBACK_SECRET = "042"
    _FALLBACK_CLUES = ("682", "614", "206", "738", "780")

    @classmethod
    def _matching_candidates(cls, clues: list[tuple[str, int, int]]) -> list[str]:
        return [
            code
            for code in _ALL_3_CODES
            if all(_score_clue_code(guess, code) == (ex, mis) for guess, ex, mis in clues)
        ]

    def create_challenge(self, config: dict[str, Any]) -> MiniGameChallenge:
        digits = _parse_int(config.get("digits"), 3, "digits")
        if digits != 3:
            raise MiniGameValidationError("ClueLockGame 仅支持 3 位数字密码")

        rng = secrets.SystemRandom()
        for _ in range(30):
            secret = rng.choice(_ALL_3_CODES)
            candidates = list(_ALL_3_CODES)
            clues: list[tuple[str, int, int]] = []
            used_guesses: set[str] = {secret}

            for _step in range(5):
                if len(candidates) == 1 and len(clues) >= 3:
                    break
                # 随机抽样候选线索，选择最能缩小解空间且不包含 exact==3 的猜测
                pool = rng.sample(_ALL_3_CODES, 48)
                best_guess: str | None = None
                best_next: list[str] | None = None
                best_score: tuple[int, int, int] | None = None
                for guess in pool:
                    if guess in used_guesses:
                        continue
                    ex, mis = _score_clue_code(guess, secret)
                    if ex == 3:
                        continue
                    # 尽量在第一条线索避免直接全 0，后续鼓励多种信息混合
                    if len(clues) == 0 and ex == 0 and mis == 0:
                        continue
                    next_candidates = [
                        cand for cand in candidates if _score_clue_code(guess, cand) == (ex, mis)
                    ]
                    if len(next_candidates) >= len(candidates):
                        continue
                    # 如果还剩最后一步，避免只剩 1 格前不够 3 条线索导致太枯燥；优先保留中等信息量
                    diversity_bonus = 1 if (ex > 0 or mis > 0) else 0
                    score = (len(next_candidates), -diversity_bonus, rng.randrange(100))
                    if best_score is None or score < best_score:
                        best_score = score
                        best_guess = guess
                        best_next = next_candidates
                if best_guess is None or best_next is None:
                    break
                ex, mis = _score_clue_code(best_guess, secret)
                clues.append((best_guess, ex, mis))
                used_guesses.add(best_guess)
                candidates = best_next
                if len(candidates) == 1 and len(clues) >= 3:
                    break

            if 3 <= len(clues) <= 5 and candidates == [secret]:
                rng.shuffle(clues)
                return MiniGameChallenge(
                    challenge_payload={
                        "digits": 3,
                        "clues": [
                            {"code": g, "exact": ex, "misplaced": mis}
                            for g, ex, mis in clues
                        ],
                    },
                    expected_answer={"code": secret},
                )

        # 确定性双射置换兜底，确保 100% 唯一解且无 exact==3
        perm = [str(d) for d in range(10)]
        rng.shuffle(perm)
        digit_map = {str(i): perm[i] for i in range(10)}
        secret = "".join(digit_map[ch] for ch in self._FALLBACK_SECRET)
        fallback_clues: list[dict[str, Any]] = []
        for raw_guess in self._FALLBACK_CLUES:
            mapped_guess = "".join(digit_map[ch] for ch in raw_guess)
            ex, mis = _score_clue_code(mapped_guess, secret)
            fallback_clues.append({"code": mapped_guess, "exact": ex, "misplaced": mis})
        rng.shuffle(fallback_clues)
        return MiniGameChallenge(
            challenge_payload={"digits": 3, "clues": fallback_clues},
            expected_answer={"code": secret},
        )

    def validate_answer(
        self, answer: dict[str, Any], expected_answer: dict[str, Any]
    ) -> bool:
        if not isinstance(answer, dict):
            raise MiniGameValidationError("answer 必须是对象")
        if set(answer) != {"code"}:
            raise MiniGameValidationError("answer 只允许包含 code，不能提交 passed 或 score")
        code = answer.get("code")
        if not isinstance(code, str):
            raise MiniGameValidationError("answer.code 必须是字符串")
        cleaned = code.strip()
        # 空串用于“跳过挑战”，按失败分支处理。
        if not cleaned:
            return False
        return cleaned == str(expected_answer.get("code", ""))


# 方向编码：0=N, 1=E, 2=S, 3=W
_DIR_DELTAS: tuple[tuple[int, int], ...] = ((-1, 0), (0, 1), (1, 0), (0, -1))
_TILE_BASE_PORTS: dict[str, tuple[int, ...]] = {
    "straight": (0, 2),
    "corner": (0, 1),
    "tee": (0, 1, 2),
    "cross": (0, 1, 2, 3),
}


def rotated_ports(kind: str, rotation: int) -> frozenset[int]:
    base = _TILE_BASE_PORTS.get(kind)
    if base is None:
        raise MiniGameValidationError(f"不支持的路块类型: {kind}")
    rot = rotation % 4
    return frozenset((d + rot) % 4 for d in base)


def is_route_connected(size: int, kinds: list[str], rotations: list[int]) -> bool:
    """判断网格从 (0,0) 西口到 (size-1, size-1) 东口是否连通。"""
    if len(kinds) != size * size or len(rotations) != size * size:
        return False
    ports_grid = [rotated_ports(kinds[i], rotations[i]) for i in range(size * size)]
    # 入口必须开放西侧 (3)
    if 3 not in ports_grid[0]:
        return False

    target_idx = size * size - 1
    visited = [False] * (size * size)
    visited[0] = True
    queue: deque[int] = deque([0])

    while queue:
        idx = queue.popleft()
        if idx == target_idx and 1 in ports_grid[idx]:
            return True
        r, c = divmod(idx, size)
        for d in ports_grid[idx]:
            dr, dc = _DIR_DELTAS[d]
            nr, nc = r + dr, c + dc
            if not (0 <= nr < size and 0 <= nc < size):
                continue
            n_idx = nr * size + nc
            if visited[n_idx]:
                continue
            if ((d + 2) % 4) in ports_grid[n_idx]:
                visited[n_idx] = True
                queue.append(n_idx)

    return visited[target_idx] and 1 in ports_grid[target_idx]


class CrossroadRouteGame:
    """打通岔路：点击旋转道路瓦片，打通左上「现状」到右下「破局」的通路。"""

    game_type = "crossroad_route"

    @staticmethod
    def _direction(src: tuple[int, int], dst: tuple[int, int]) -> int:
        dr, dc = dst[0] - src[0], dst[1] - src[1]
        for idx, delta in enumerate(_DIR_DELTAS):
            if delta == (dr, dc):
                return idx
        raise ValueError(f"非相邻格: {src} -> {dst}")

    @classmethod
    def _find_random_path(cls, size: int, rng: secrets.SystemRandom) -> list[tuple[int, int]]:
        min_len = size + 2
        target = (size - 1, size - 1)

        for _ in range(40):
            path: list[tuple[int, int]] = [(0, 0)]
            visited = {(0, 0)}

            def dfs(cur: tuple[int, int]) -> bool:
                if cur == target:
                    return len(path) >= min_len
                r, c = cur
                neighbors: list[tuple[int, int]] = []
                for dr, dc in _DIR_DELTAS:
                    nr, nc = r + dr, c + dc
                    if 0 <= nr < size and 0 <= nc < size and (nr, nc) not in visited:
                        neighbors.append((nr, nc))
                rng.shuffle(neighbors)
                for nxt in neighbors:
                    visited.add(nxt)
                    path.append(nxt)
                    if dfs(nxt):
                        return True
                    path.pop()
                    visited.remove(nxt)
                return False

            if dfs((0, 0)):
                return path

        # 确定性 S 形兜底路径（覆盖 3x3 与 4x4）
        if size == 3:
            return [(0, 0), (0, 1), (1, 1), (1, 2), (2, 2)]
        return [(0, 0), (0, 1), (1, 1), (2, 1), (2, 2), (3, 2), (3, 3)]

    @staticmethod
    def _pick_tile_and_rotation(
        in_dir: int, out_dir: int, rng: secrets.SystemRandom
    ) -> tuple[str, int]:
        needed = {in_dir, out_dir}
        is_straight = (in_dir + 2) % 4 == out_dir
        if is_straight:
            candidates: list[tuple[str, int]] = [
                (kind, rot)
                for kind in ("straight", "tee")
                for rot in range(4)
                if needed.issubset(rotated_ports(kind, rot))
            ]
            # 偏重 straight 与少量 tee
            weighted = [c for c in candidates if c[0] == "straight"] * 3 + candidates
            return rng.choice(weighted)

        candidates = [
            (kind, rot)
            for kind in ("corner", "tee")
            for rot in range(4)
            if needed.issubset(rotated_ports(kind, rot))
        ]
        weighted = [c for c in candidates if c[0] == "corner"] * 3 + candidates
        return rng.choice(weighted)

    def create_challenge(self, config: dict[str, Any]) -> MiniGameChallenge:
        size = _parse_int(config.get("size"), 3, "size")
        if not 3 <= size <= 4:
            raise MiniGameValidationError("size 必须在 3~4 之间")

        rng = secrets.SystemRandom()
        path = self._find_random_path(size, rng)

        kinds = [""] * (size * size)
        solved_rotations = [0] * (size * size)
        path_indices: list[int] = []

        for idx, cell in enumerate(path):
            in_dir = 3 if idx == 0 else self._direction(cell, path[idx - 1])
            out_dir = 1 if idx == len(path) - 1 else self._direction(cell, path[idx + 1])
            kind, rot = self._pick_tile_and_rotation(in_dir, out_dir, rng)
            flat = cell[0] * size + cell[1]
            kinds[flat] = kind
            solved_rotations[flat] = rot
            path_indices.append(flat)

        distractor_kinds = ("straight", "corner", "tee")
        for flat in range(size * size):
            if not kinds[flat]:
                kinds[flat] = rng.choice(distractor_kinds)
                solved_rotations[flat] = rng.randrange(4)

        # 扰动路径格角度，保证初始盘面未连通且至少需旋转 3 格
        initial_rotations = list(solved_rotations)
        for _ in range(40):
            initial_rotations = list(solved_rotations)
            scramble_count = min(len(path_indices), max(3, len(path_indices) - 1))
            chosen = rng.sample(path_indices, scramble_count)
            for flat in chosen:
                if kinds[flat] == "straight":
                    delta = rng.choice((1, 3))
                else:
                    delta = rng.choice((1, 2, 3))
                initial_rotations[flat] = (solved_rotations[flat] + delta) % 4
            if not is_route_connected(size, kinds, initial_rotations):
                break
        else:
            # 强制断掉起终点关键格
            for flat in path_indices:
                delta = 1 if kinds[flat] == "straight" else rng.choice((1, 2, 3))
                initial_rotations[flat] = (solved_rotations[flat] + delta) % 4

        tiles_payload = [
            {
                "r": idx // size,
                "c": idx % size,
                "kind": kinds[idx],
                "rotation": initial_rotations[idx],
            }
            for idx in range(size * size)
        ]

        return MiniGameChallenge(
            challenge_payload={
                "size": size,
                "tiles": tiles_payload,
            },
            expected_answer={
                "size": size,
                "kinds": kinds,
                "initial_rotations": initial_rotations,
            },
        )

    def validate_answer(
        self, answer: dict[str, Any], expected_answer: dict[str, Any]
    ) -> bool:
        if not isinstance(answer, dict):
            raise MiniGameValidationError("answer 必须是对象")
        if set(answer) != {"rotations"}:
            raise MiniGameValidationError("answer 只允许包含 rotations，不能提交 passed 或 score")
        rotations_raw = answer.get("rotations")
        if not isinstance(rotations_raw, list):
            raise MiniGameValidationError("answer.rotations 必须是数组")
        # 空数组用于“跳过挑战”，按失败分支处理。
        if not rotations_raw:
            return False

        size = int(expected_answer.get("size", 3))
        kinds = [str(item) for item in (expected_answer.get("kinds") or [])]
        if len(rotations_raw) != size * size:
            raise MiniGameValidationError(f"rotations 数量必须为 {size * size}")

        rotations: list[int] = []
        for idx, item in enumerate(rotations_raw):
            if isinstance(item, bool) or not isinstance(item, int):
                raise MiniGameValidationError(f"rotations[{idx}] 必须是整数")
            if not 0 <= item <= 3:
                raise MiniGameValidationError(f"rotations[{idx}] 必须在 0~3 之间")
            rotations.append(item)

        return is_route_connected(size, kinds, rotations)
