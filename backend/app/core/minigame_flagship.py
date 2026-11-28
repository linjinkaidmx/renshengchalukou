"""6 款高质感 Steam / 4399 旗舰过场小游戏适配器。

包含：
1. `evidence_desk`（证物核查台 —— Steam《Papers, Please》桌面交叉审阅盖章）
2. `dino_runner`（极速小恐龙快跑 —— Chrome 小恐龙 × 4399 横版跑酷）
3. `bullet_dodge`（狭路弹幕突围 —— 《Undertale》战斗框 + 4399《坚持 20 秒》）
4. `gold_grapple`（限时打捞 —— 4399《黄金矿工》摆钩寻证）
5. `stealth_slide`（暗影冰面潜行 —— 《冰面滑行》+《潜行大师》）
6. `rhythm_lanes`（四轨心跳音游 —— 4399《劲舞团》+《Muse Dash》）
"""
from __future__ import annotations

from collections import deque
from dataclasses import dataclass
import math
import secrets
from typing import Any

from .minigame_games import MiniGameChallenge, MiniGameValidationError, _parse_float, _parse_int

_REJECT_FORGED_KEYS = frozenset({"passed", "score", "win", "won", "success", "victory"})


def _ensure_no_forged_flags(answer: dict[str, Any]) -> None:
    if any(key in _REJECT_FORGED_KEYS for key in answer):
        raise MiniGameValidationError("answer 不允许提交 passed 或 score 等结果伪造字段")


# ---------------------------------------------------------------------------
# 1. 证物核查台 (evidence_desk) —— 多卷交叉比对 + 5 类隐蔽破绽找茬
# ---------------------------------------------------------------------------

_LOOKALIKE_CHAR_MAP: dict[str, str] = {
    "许": "徐", "徐": "许",
    "衍": "行", "行": "衍",
    "则": "泽", "泽": "则",
    "知": "智", "智": "知",
    "沉": "沈", "沈": "沉",
    "晚": "挽", "挽": "晚",
    "默": "墨", "墨": "默",
    "晴": "睛", "睛": "晴",
    "林": "森", "森": "林",
    "顾": "雇", "陈": "阵",
    "苏": "芦", "陆": "阵",
    "清": "青", "宇": "宁",
    "明": "朋", "远": "运",
    "夏": "复", "秋": "愁",
}


def _make_lookalike_name(name: str) -> str:
    chars = list(name.strip())
    for idx in range(len(chars) - 1, -1, -1):
        ch = chars[idx]
        if ch in _LOOKALIKE_CHAR_MAP:
            chars[idx] = _LOOKALIKE_CHAR_MAP[ch]
            return "".join(chars)
    if len(chars) >= 2:
        return "".join([*chars[:-2], chars[-1], chars[-2]]) if chars[-1] != chars[-2] else f"{''.join(chars[:-1])}徐"
    return f"{name}某"


def _swap_code_chars(code: str) -> str:
    digit_idxs = [i for i, ch in enumerate(code) if ch.isdigit()]
    for pos in range(len(digit_idxs) - 1):
        i, j = digit_idxs[pos], digit_idxs[pos + 1]
        if code[i] != code[j]:
            chars = list(code)
            chars[i], chars[j] = chars[j], chars[i]
            return "".join(chars)
    alpha_idxs = [i for i, ch in enumerate(code) if ch.isalpha()]
    if len(alpha_idxs) >= 2 and code[alpha_idxs[0]] != code[alpha_idxs[1]]:
        chars = list(code)
        a, b = alpha_idxs[0], alpha_idxs[1]
        chars[a], chars[b] = chars[b], chars[a]
        return "".join(chars)
    return code + "0"


_DESK_CASE_SPECS: tuple[dict[str, Any], ...] = (
    {
        "doc_type": "内部保密核验单",
        "title": "项目资料调阅与费用核准联",
        "stamp_code": "DOC-407B",
        "person_label": "签发责任人",
        "code_label": "工牌与案卷号",
        "badge_valid": "B-0381",
        "math_label": "核算与合计",
        "unit_price": 1250,
        "qty": 4,
        "math_bad": 5400,
        "schedule_label": "核准日期与时段",
        "valid_window_ref": "2026-10-10 ~ 2026-10-18 · 09:00-22:30",
        "valid_schedule": "2026-10-14 · 20:15-21:40",
        "bad_schedule_choices": ["2026-10-21 · 20:15-21:40", "2026-10-14 · 22:40-21:55"],
        "auth_label": "授权区域与签批",
        "auth_zone_suffix": "A/B区",
        "valid_auth_suffix": "A区 · 单人复核",
        "overreach_zone": "核心机密C库 · 单人复核",
    },
    {
        "doc_type": "夜间值班交接单",
        "title": "库房出入登记与器材清点联",
        "stamp_code": "SEC-119A",
        "person_label": "值班登记人",
        "code_label": "备案工牌编号",
        "badge_valid": "SEC-2749",
        "math_label": "清点明细与估值",
        "unit_price": 1600,
        "qty": 3,
        "math_bad": 4500,
        "schedule_label": "登记日期与进出",
        "valid_window_ref": "2026-10-12 ~ 2026-10-20 · 18:00-23:00",
        "valid_schedule": "2026-10-16 · 21:10-22:25",
        "bad_schedule_choices": ["2026-10-23 · 21:10-22:25", "2026-10-16 · 22:35-21:50"],
        "auth_label": "核准库房与权限",
        "auth_zone_suffix": "东翼资料室",
        "valid_auth_suffix": "东翼资料室 · 常规权限",
        "overreach_zone": "顶层财务金库 · 越级开启",
    },
    {
        "doc_type": "紧急差旅结算单",
        "title": "专票报销与行程复核凭证",
        "stamp_code": "FIN-8824",
        "person_label": "报销申报人",
        "code_label": "财务备案编码",
        "badge_valid": "FIN-8824",
        "math_label": "单日标准与总计",
        "unit_price": 850,
        "qty": 6,
        "math_bad": 5300,
        "schedule_label": "行程日期与班次",
        "valid_window_ref": "2026-10-08 ~ 2026-10-19 · 06:00-22:00",
        "valid_schedule": "2026-10-15 · 14:20-16:05",
        "bad_schedule_choices": ["2026-10-24 · 14:20-16:05", "2026-10-15 · 19:40-18:10"],
        "auth_label": "审批区域与额度",
        "auth_zone_suffix": "华东驻点",
        "valid_auth_suffix": "华东驻点 · 专票已核",
        "overreach_zone": "跨境特批通道 · 无主管联签",
    },
    {
        "doc_type": "实训借用留档单",
        "title": "晚间设备调拨与归还回执",
        "stamp_code": "LAB-3519",
        "person_label": "借用负责人",
        "code_label": "登记借用编号",
        "badge_valid": "LAB-3519",
        "math_label": "器材数量与押金",
        "unit_price": 900,
        "qty": 5,
        "math_bad": 4800,
        "schedule_label": "借用日期与归还",
        "valid_window_ref": "2026-10-09 ~ 2026-10-22 · 08:30-22:30",
        "valid_schedule": "2026-10-17 · 19:00-21:15",
        "bad_schedule_choices": ["2026-10-27 · 19:00-21:15", "2026-10-17 · 21:50-20:40"],
        "auth_label": "借用场所与审批",
        "auth_zone_suffix": "三号实验楼",
        "valid_auth_suffix": "三号实验楼 · 导师已核",
        "overreach_zone": "封存特区实验室 · 越权领用",
    },
)


class EvidenceDeskGame:
    """证物核查台：50 秒内交叉比对系统备案底档与 3 份案卷，识破 5 类隐蔽伪造并盖章裁决。"""

    game_type = "evidence_desk"

    def create_challenge(self, config: dict[str, Any]) -> MiniGameChallenge:
        rng = secrets.SystemRandom()
        time_limit_ms = _parse_int(config.get("time_limit_ms"), 50000, "time_limit_ms")
        if not 15000 <= time_limit_ms <= 120000:
            raise MiniGameValidationError("time_limit_ms 必须在 15000~120000 之间")

        custom_docs = config.get("docs")
        if isinstance(custom_docs, list) and len(custom_docs) >= 2:
            docs_payload: list[dict[str, Any]] = []
            expected_verdicts: list[dict[str, Any]] = []
            for idx, item in enumerate(custom_docs):
                if not isinstance(item, dict):
                    raise MiniGameValidationError("evidence_desk docs 项必须是对象")
                verdict = str(item.get("verdict") or "approve").strip()
                if verdict not in {"approve", "reject"}:
                    raise MiniGameValidationError("verdict 必须是 approve 或 reject")
                flaw_key = item.get("flaw_key")
                if verdict == "reject" and not flaw_key:
                    raise MiniGameValidationError("reject 文档必须提供 flaw_key")
                docs_payload.append(
                    {
                        "doc_id": str(item.get("doc_id") or f"doc-{idx + 1}"),
                        "doc_type": str(item.get("doc_type") or "核查档案"),
                        "title": str(item.get("title") or f"第 {idx + 1} 份待核证物"),
                        "stamp_code": str(item.get("stamp_code") or f"EVD-{101 + idx}"),
                        "reference": list(item.get("reference") or []),
                        "fields": list(item.get("fields") or []),
                        "rules": list(item.get("rules") or []),
                    }
                )
                expected_verdicts.append(
                    {
                        "verdict": verdict,
                        "flaw_key": str(flaw_key) if verdict == "reject" else None,
                    }
                )
            return MiniGameChallenge(
                challenge_payload={
                    "docs": docs_payload,
                    "time_limit_ms": time_limit_ms,
                    "context_note": str(config.get("context_note") or ""),
                },
                expected_answer={"verdicts": expected_verdicts},
            )

        actor_name = str(config.get("actor_name") or "").strip() or "温知许"
        other_name = str(config.get("other_name") or "").strip() or "陆则衍"
        third_name = str(config.get("third_name") or "").strip() or "林晚"
        place_name = str(config.get("place_name") or "").strip() or "三层档案室"
        topic_hint = str(config.get("context_note") or "").strip()

        specs = rng.sample(list(_DESK_CASE_SPECS), 3)
        flaw_modes = rng.sample(
            ["lookalike_name", "code_swap", "math_mismatch", "date_window", "privilege_overreach"],
            2,
        )
        outcomes: list[str | None] = [flaw_modes[0], flaw_modes[1], None]
        rng.shuffle(outcomes)

        names = [actor_name, other_name, third_name]
        docs_payload = []
        expected_verdicts = []

        for idx, (spec, flaw_mode) in enumerate(zip(specs, outcomes)):
            person_ref = names[idx % len(names)]
            code_ref = spec["badge_valid"]
            unit_p = int(spec["unit_price"])
            qty = int(spec["qty"])
            valid_total = unit_p * qty
            zone_ref = f"{place_name} · {spec['auth_zone_suffix']}"

            person_val = person_ref
            code_val = code_ref
            math_val = f"¥{unit_p:,} × {qty}项 = 合计 ¥{valid_total:,}"
            schedule_val = spec["valid_schedule"]
            auth_val = f"{place_name} · {spec['valid_auth_suffix']}"

            flaw_key: str | None = None
            if flaw_mode == "lookalike_name":
                person_val = _make_lookalike_name(person_ref)
                flaw_key = "person"
            elif flaw_mode == "code_swap":
                code_val = _swap_code_chars(code_ref)
                flaw_key = "code"
            elif flaw_mode == "math_mismatch":
                bad_total = int(spec["math_bad"])
                math_val = f"¥{unit_p:,} × {qty}项 = 合计 ¥{bad_total:,}"
                flaw_key = "math"
            elif flaw_mode == "date_window":
                schedule_val = rng.choice(spec["bad_schedule_choices"])
                flaw_key = "schedule"
            elif flaw_mode == "privilege_overreach":
                auth_val = f"{place_name} · {spec['overreach_zone']}"
                flaw_key = "auth"

            reference = [
                {"label": "备案责任人", "value": person_ref},
                {"label": "备案编码", "value": code_ref},
                {"label": "核准窗口", "value": spec["valid_window_ref"]},
                {"label": "授权范围", "value": zone_ref},
            ]
            fields = [
                {"key": "person", "label": spec["person_label"], "value": person_val},
                {"key": "code", "label": spec["code_label"], "value": code_val},
                {"key": "math", "label": spec["math_label"], "value": math_val},
                {"key": "schedule", "label": spec["schedule_label"], "value": schedule_val},
                {"key": "auth", "label": spec["auth_label"], "value": auth_val},
            ]
            rules = [
                "签发/责任人姓名及工牌编码须与右侧「系统备案底档」逐字完全一致（谨防形近字与错位数字）",
                "须核对单价×数量与合计金额是否算术相符，且日期时段在核准窗口内并遵循先后顺序",
                "授权场所与审批权限不得超出系统备案范围；全部相符才可放行",
            ]

            docs_payload.append(
                {
                    "doc_id": f"doc-{idx + 1}",
                    "doc_type": spec["doc_type"],
                    "title": spec["title"],
                    "stamp_code": spec["stamp_code"],
                    "reference": reference,
                    "fields": fields,
                    "rules": rules,
                }
            )
            expected_verdicts.append(
                {
                    "verdict": "reject" if flaw_key else "approve",
                    "flaw_key": flaw_key,
                }
            )

        return MiniGameChallenge(
            challenge_payload={
                "docs": docs_payload,
                "time_limit_ms": time_limit_ms,
                "context_note": topic_hint,
            },
            expected_answer={"verdicts": expected_verdicts},
        )

    def validate_answer(
        self, answer: dict[str, Any], expected_answer: dict[str, Any]
    ) -> bool:
        if not isinstance(answer, dict):
            raise MiniGameValidationError("answer 必须是对象")
        _ensure_no_forged_flags(answer)
        if set(answer) != {"decisions"}:
            raise MiniGameValidationError("evidence_desk answer 只允许包含 decisions")
        decisions = answer.get("decisions")
        if not isinstance(decisions, list):
            raise MiniGameValidationError("answer.decisions 必须是数组")
        if not decisions:
            return False

        expected_verdicts = expected_answer.get("verdicts") or []
        if len(decisions) != len(expected_verdicts):
            return False

        for got, exp in zip(decisions, expected_verdicts):
            if not isinstance(got, dict):
                raise MiniGameValidationError("decisions 每项必须是对象")
            verdict = got.get("verdict")
            if verdict not in {"approve", "reject"}:
                raise MiniGameValidationError("verdict 必须是 approve 或 reject")
            if verdict != exp["verdict"]:
                return False
            if exp["verdict"] == "reject" and got.get("flaw_key") != exp["flaw_key"]:
                return False
        return True


# ---------------------------------------------------------------------------
# 2. 极速小恐龙快跑 (dino_runner) —— Chrome 经典小恐龙 × 4399 横版酷跑
# ---------------------------------------------------------------------------

class DinoRunnerGame:
    """极速小恐龙快跑：操控小恐龙跳跃路障、下蹲躲飞鸟，冲刺抵达目标里程。"""

    game_type = "dino_runner"

    def create_challenge(self, config: dict[str, Any]) -> MiniGameChallenge:
        duration_ms = _parse_int(config.get("duration_ms"), 18000, "duration_ms")
        target_distance = _parse_int(config.get("target_distance"), 420, "target_distance")
        max_hits = _parse_int(config.get("max_hits"), 1, "max_hits")
        min_jumps = _parse_int(config.get("min_jumps"), 3, "min_jumps")
        if not 6000 <= duration_ms <= 45000:
            raise MiniGameValidationError("duration_ms 必须在 6000~45000 之间")
        if not 120 <= target_distance <= 2000:
            raise MiniGameValidationError("target_distance 必须在 120~2000 之间")
        if not 0 <= max_hits <= 3:
            raise MiniGameValidationError("max_hits 必须在 0~3 之间")

        seed = secrets.randbelow(899999) + 100000
        theme_label = str(config.get("theme_label") or "").strip()[:32] or "全力冲刺"

        return MiniGameChallenge(
            challenge_payload={
                "seed": seed,
                "duration_ms": duration_ms,
                "target_distance": target_distance,
                "max_hits": max_hits,
                "shield_total": max_hits + 1,
                "min_jumps": min_jumps,
                "theme_label": theme_label,
            },
            expected_answer={
                "seed": seed,
                "duration_ms": duration_ms,
                "target_distance": target_distance,
                "max_hits": max_hits,
                "min_jumps": min_jumps,
            },
        )

    def validate_answer(
        self, answer: dict[str, Any], expected_answer: dict[str, Any]
    ) -> bool:
        if not isinstance(answer, dict):
            raise MiniGameValidationError("answer 必须是对象")
        _ensure_no_forged_flags(answer)
        required = {"distance", "survived_ms", "hits", "jumps", "ducks", "events"}
        if set(answer) != required:
            raise MiniGameValidationError("dino_runner answer 字段集合不合法")

        events = answer.get("events")
        if not isinstance(events, list):
            raise MiniGameValidationError("events 必须是数组")
        if not events:
            return False

        distance = _parse_int(answer.get("distance"), -1, "distance")
        survived_ms = _parse_int(answer.get("survived_ms"), -1, "survived_ms")
        hits = _parse_int(answer.get("hits"), -1, "hits")
        jumps = _parse_int(answer.get("jumps"), -1, "jumps")
        ducks = _parse_int(answer.get("ducks"), -1, "ducks")
        if min(distance, survived_ms, hits, jumps, ducks) < 0:
            raise MiniGameValidationError("跑酷统计指标不能为负数")

        prev_t = -1.0
        first_t: float | None = None
        last_t = 0.0
        for ev in events:
            if not isinstance(ev, (list, tuple)) or len(ev) != 2:
                raise MiniGameValidationError("events 每项必须为 [t_ms, kind]")
            t = _parse_float(ev[0], "t_ms")
            if t < prev_t or not isinstance(ev[1], str):
                return False
            if first_t is None:
                first_t = t
            prev_t = t
            last_t = t

        duration_ms = int(expected_answer["duration_ms"])
        target_distance = int(expected_answer["target_distance"])
        max_hits = int(expected_answer["max_hits"])
        min_jumps = int(expected_answer["min_jumps"])

        if len(events) < 3 or first_t is None or (last_t - first_t) < duration_ms * 0.45:
            return False
        if hits > max_hits or jumps < min_jumps:
            return False
        return distance >= target_distance or survived_ms >= duration_ms


# ---------------------------------------------------------------------------
# 3. 狭路弹幕突围 (bullet_dodge)
# ---------------------------------------------------------------------------

class BulletDodgeGame:
    """狭路弹幕突围：15 秒实时闪避压迫弹幕与探照光束，守住心志护盾。"""

    game_type = "bullet_dodge"

    def create_challenge(self, config: dict[str, Any]) -> MiniGameChallenge:
        duration_ms = _parse_int(config.get("duration_ms"), 15000, "duration_ms")
        max_hits = _parse_int(config.get("max_hits"), 2, "max_hits")
        if not 5000 <= duration_ms <= 30000:
            raise MiniGameValidationError("duration_ms 必须在 5000~30000 之间")
        if not 0 <= max_hits <= 4:
            raise MiniGameValidationError("max_hits 必须在 0~4 之间")

        seed = secrets.randbelow(899999) + 100000
        raw_labels = config.get("hazard_labels")
        if isinstance(raw_labels, list) and all(isinstance(x, str) and x.strip() for x in raw_labels):
            hazard_labels = [x.strip()[:10] for x in raw_labels[:6]]
        else:
            hazard_labels = ["最后期限", "流言暗箭", "追光锁定", "高压质询"]

        min_samples = 12
        return MiniGameChallenge(
            challenge_payload={
                "seed": seed,
                "duration_ms": duration_ms,
                "max_hits": max_hits,
                "shield_total": max_hits + 1,
                "min_samples": min_samples,
                "hazard_labels": hazard_labels,
            },
            expected_answer={
                "seed": seed,
                "duration_ms": duration_ms,
                "max_hits": max_hits,
                "min_samples": min_samples,
            },
        )

    def validate_answer(
        self, answer: dict[str, Any], expected_answer: dict[str, Any]
    ) -> bool:
        if not isinstance(answer, dict):
            raise MiniGameValidationError("answer 必须是对象")
        _ensure_no_forged_flags(answer)
        required_keys = {"survived_ms", "hits", "grazes", "shards", "trajectory"}
        if set(answer) != required_keys:
            raise MiniGameValidationError("bullet_dodge answer 字段集合不合法")

        trajectory = answer.get("trajectory")
        if not isinstance(trajectory, list):
            raise MiniGameValidationError("trajectory 必须是数组")
        if not trajectory:
            return False

        survived_ms = _parse_int(answer.get("survived_ms"), -1, "survived_ms")
        hits = _parse_int(answer.get("hits"), -1, "hits")
        grazes = _parse_int(answer.get("grazes"), -1, "grazes")
        shards = _parse_int(answer.get("shards"), -1, "shards")
        if hits < 0 or grazes < 0 or shards < 0 or survived_ms < 0:
            raise MiniGameValidationError("统计计数不能为负数")

        duration_ms = int(expected_answer["duration_ms"])
        max_hits = int(expected_answer["max_hits"])
        min_samples = int(expected_answer["min_samples"])

        if len(trajectory) < min_samples:
            return False
        prev_t = -1.0
        first_t: float | None = None
        last_t = 0.0
        for pt in trajectory:
            if not isinstance(pt, (list, tuple)) or len(pt) != 3:
                raise MiniGameValidationError("trajectory 点格式必须为 [t, x, y]")
            t = _parse_float(pt[0], "t")
            x = _parse_float(pt[1], "x")
            y = _parse_float(pt[2], "y")
            if t < prev_t or not 0.0 <= x <= 1.0 or not 0.0 <= y <= 1.0:
                return False
            if first_t is None:
                first_t = t
            prev_t = t
            last_t = t

        if first_t is None or (last_t - first_t) < duration_ms * 0.75:
            return False
        return survived_ms >= duration_ms and hits <= max_hits


# ---------------------------------------------------------------------------
# 4. 限时打捞 / 黄金抓手 (gold_grapple)
# ---------------------------------------------------------------------------

_GRAPPLE_ITEM_CATALOG: tuple[dict[str, Any], ...] = (
    {"kind": "gem", "label": "密钥微光", "value": 340, "weight": 1.15, "radius": 0.036},
    {"kind": "relic", "label": "机密档案箱", "value": 240, "weight": 1.75, "radius": 0.052},
    {"kind": "relic", "label": "旧怀表证物", "value": 210, "weight": 1.55, "radius": 0.048},
    {"kind": "clue", "label": "泛黄便签", "value": 140, "weight": 1.15, "radius": 0.04},
    {"kind": "clue", "label": "录音磁带", "value": 160, "weight": 1.25, "radius": 0.042},
    {"kind": "stone", "label": "沉重废铁", "value": 45, "weight": 3.0, "radius": 0.062},
)


class GoldGrappleGame:
    """限时打捞：看准机械绞盘摆钩角度抓取关键证物，避开沉重杂物。"""

    game_type = "gold_grapple"

    def create_challenge(self, config: dict[str, Any]) -> MiniGameChallenge:
        duration_ms = _parse_int(config.get("duration_ms"), 28000, "duration_ms")
        target_score = _parse_int(config.get("target_score"), 720, "target_score")
        if not 10000 <= duration_ms <= 60000:
            raise MiniGameValidationError("duration_ms 必须在 10000~60000 之间")
        if not 200 <= target_score <= 2000:
            raise MiniGameValidationError("target_score 必须在 200~2000 之间")

        rng = secrets.SystemRandom()
        blueprint_kinds = [
            "gem", "gem",
            "relic", "relic", "relic",
            "clue", "clue", "clue",
            "stone", "stone",
        ]
        items: list[dict[str, Any]] = []
        item_values: dict[str, int] = {}

        for idx, kind in enumerate(blueprint_kinds):
            specs = [entry for entry in _GRAPPLE_ITEM_CATALOG if entry["kind"] == kind]
            spec = rng.choice(specs)
            radius = float(spec["radius"])
            chosen_x, chosen_y = 0.2 + (idx % 5) * 0.15, 0.44 + (idx // 5) * 0.28
            for _ in range(40):
                cand_x = round(0.11 + rng.random() * 0.78, 3)
                cand_y = round(0.36 + rng.random() * 0.50, 3)
                if all(math.hypot(cand_x - other["x"], cand_y - other["y"]) >= (radius + other["radius"] + 0.05) for other in items):
                    chosen_x, chosen_y = cand_x, cand_y
                    break

            item_id = f"itm-{idx}"
            items.append(
                {
                    "id": item_id,
                    "kind": spec["kind"],
                    "label": spec["label"],
                    "x": chosen_x,
                    "y": chosen_y,
                    "radius": radius,
                    "value": int(spec["value"]),
                    "weight": float(spec["weight"]),
                }
            )
            item_values[item_id] = int(spec["value"])

        return MiniGameChallenge(
            challenge_payload={
                "duration_ms": duration_ms,
                "target_score": target_score,
                "items": items,
            },
            expected_answer={
                "item_values": item_values,
                "target_score": target_score,
                "duration_ms": duration_ms,
            },
        )

    def validate_answer(
        self, answer: dict[str, Any], expected_answer: dict[str, Any]
    ) -> bool:
        return self.judge_with_score(answer, expected_answer)[0]

    def judge_with_score(
        self, answer: dict[str, Any], expected_answer: dict[str, Any]
    ) -> tuple[bool, int | None]:
        if not isinstance(answer, dict):
            raise MiniGameValidationError("answer 必须是对象")
        _ensure_no_forged_flags(answer)
        if set(answer) != {"caught_ids", "elapsed_ms"}:
            raise MiniGameValidationError("gold_grapple answer 只允许包含 caught_ids 与 elapsed_ms")

        caught_ids = answer.get("caught_ids")
        if not isinstance(caught_ids, list) or not all(isinstance(x, str) for x in caught_ids):
            raise MiniGameValidationError("caught_ids 必须是字符串数组")
        if not caught_ids:
            return False, 0

        elapsed_ms = _parse_int(answer.get("elapsed_ms"), -1, "elapsed_ms")
        duration_ms = int(expected_answer["duration_ms"])
        if not 0 <= elapsed_ms <= duration_ms + 3500:
            return False, None

        item_values: dict[str, int] = expected_answer["item_values"]
        if len(set(caught_ids)) != len(caught_ids):
            raise MiniGameValidationError("caught_ids 不能重复")
        if not all(item_id in item_values for item_id in caught_ids):
            raise MiniGameValidationError("caught_ids 包含非本局物品 id")

        total = sum(int(item_values[item_id]) for item_id in caught_ids)
        return total >= int(expected_answer["target_score"]), total


# ---------------------------------------------------------------------------
# 5. 暗影冰面潜行 (stealth_slide)
# ---------------------------------------------------------------------------

_SLIDE_DIRS: dict[str, tuple[int, int]] = {
    "U": (-1, 0),
    "D": (1, 0),
    "L": (0, -1),
    "R": (0, 1),
}

_PRESET_STEALTH_BOARDS: tuple[dict[str, Any], ...] = (
    {
        "size": 7,
        "start": [6, 0],
        "key_pos": [1, 5],
        "exit_pos": [0, 2],
        "walls": [[0, 6], [2, 1], [2, 5], [3, 3], [4, 0], [5, 4], [1, 1]],
        "sensors": [[2, 3], [4, 4]],
    },
    {
        "size": 7,
        "start": [6, 6],
        "key_pos": [1, 1],
        "exit_pos": [0, 5],
        "walls": [[0, 0], [1, 4], [2, 1], [3, 5], [4, 2], [5, 0], [5, 5]],
        "sensors": [[2, 4], [4, 3]],
    },
    {
        "size": 7,
        "start": [5, 1],
        "key_pos": [0, 4],
        "exit_pos": [6, 5],
        "walls": [[0, 1], [1, 5], [2, 2], [3, 0], [4, 5], [5, 3], [2, 6]],
        "sensors": [[3, 3], [1, 2]],
    },
)


def _step_slide(
    size: int,
    walls: set[tuple[int, int]],
    pos: tuple[int, int],
    direction: str,
    key_pos: tuple[int, int],
    exit_pos: tuple[int, int],
    has_key: bool,
) -> tuple[tuple[int, int], bool, bool]:
    dr, dc = _SLIDE_DIRS[direction]
    r, c = pos
    cur_key = has_key
    reached_exit = cur_key and pos == exit_pos
    while True:
        nr, nc = r + dr, c + dc
        if not (0 <= nr < size and 0 <= nc < size) or (nr, nc) in walls:
            break
        r, c = nr, nc
        if (r, c) == key_pos:
            cur_key = True
        if cur_key and (r, c) == exit_pos:
            reached_exit = True
    return (r, c), cur_key, reached_exit


def _shortest_stealth_steps(
    size: int,
    walls: set[tuple[int, int]],
    start: tuple[int, int],
    key_pos: tuple[int, int],
    exit_pos: tuple[int, int],
) -> int | None:
    init_key = start == key_pos
    queue: deque[tuple[tuple[int, int], bool, int]] = deque([(start, init_key, 0)])
    visited: set[tuple[tuple[int, int], bool]] = {(start, init_key)}
    while queue:
        pos, has_key, dist = queue.popleft()
        for direction in ("U", "D", "L", "R"):
            nxt_pos, nxt_key, reached_exit = _step_slide(
                size, walls, pos, direction, key_pos, exit_pos, has_key
            )
            if reached_exit:
                return dist + 1
            state = (nxt_pos, nxt_key)
            if state not in visited:
                visited.add(state)
                queue.append((nxt_pos, nxt_key, dist + 1))
    return None


class StealthSlideGame:
    """暗影冰面潜行：7×7 暗夜走廊一滑到底，拾取门禁卡后潜往撤离出口。"""

    game_type = "stealth_slide"

    def create_challenge(self, config: dict[str, Any]) -> MiniGameChallenge:
        size = _parse_int(config.get("size"), 7, "size")
        if not 5 <= size <= 9:
            raise MiniGameValidationError("size 必须在 5~9 之间")

        rng = secrets.SystemRandom()
        chosen: dict[str, Any] | None = None
        best_shortest: int | None = None

        if size == 7:
            all_cells = [(r, c) for r in range(size) for c in range(size)]
            for _ in range(36):
                picked = rng.sample(all_cells, 11)
                start, key_pos, exit_pos = picked[0], picked[1], picked[2]
                walls = set(picked[3:11])
                shortest = _shortest_stealth_steps(size, walls, start, key_pos, exit_pos)
                if shortest is not None and 5 <= shortest <= 9:
                    occupied = {start, key_pos, exit_pos} | walls
                    free_cells = [cell for cell in all_cells if cell not in occupied]
                    sensors = [list(c) for c in rng.sample(free_cells, min(2, len(free_cells)))]
                    chosen = {
                        "size": size,
                        "start": list(start),
                        "key_pos": list(key_pos),
                        "exit_pos": list(exit_pos),
                        "walls": [list(w) for w in sorted(walls)],
                        "sensors": sensors,
                    }
                    best_shortest = shortest
                    break

        if chosen is None or best_shortest is None:
            preset = rng.choice(_PRESET_STEALTH_BOARDS)
            size = int(preset["size"])
            walls_set = {(int(w[0]), int(w[1])) for w in preset["walls"]}
            start = (int(preset["start"][0]), int(preset["start"][1]))
            key_pos = (int(preset["key_pos"][0]), int(preset["key_pos"][1]))
            exit_pos = (int(preset["exit_pos"][0]), int(preset["exit_pos"][1]))
            best_shortest = _shortest_stealth_steps(size, walls_set, start, key_pos, exit_pos) or 8
            chosen = {
                "size": size,
                "start": list(start),
                "key_pos": list(key_pos),
                "exit_pos": list(exit_pos),
                "walls": [list(w) for w in preset["walls"]],
                "sensors": list(preset["sensors"]),
            }

        max_steps = best_shortest + 4
        return MiniGameChallenge(
            challenge_payload={
                **chosen,
                "max_steps": max_steps,
                "par_steps": best_shortest,
            },
            expected_answer={
                "size": size,
                "start": chosen["start"],
                "key_pos": chosen["key_pos"],
                "exit_pos": chosen["exit_pos"],
                "walls": chosen["walls"],
                "max_steps": max_steps,
            },
        )

    def validate_answer(
        self, answer: dict[str, Any], expected_answer: dict[str, Any]
    ) -> bool:
        if not isinstance(answer, dict):
            raise MiniGameValidationError("answer 必须是对象")
        _ensure_no_forged_flags(answer)
        if set(answer) != {"moves"}:
            raise MiniGameValidationError("stealth_slide answer 只允许包含 moves")
        moves = answer.get("moves")
        if not isinstance(moves, list) or not all(isinstance(m, str) for m in moves):
            raise MiniGameValidationError("moves 必须是方向字符数组")
        if not moves:
            return False

        max_steps = int(expected_answer["max_steps"])
        if len(moves) > max_steps:
            return False

        size = int(expected_answer["size"])
        walls = {(int(w[0]), int(w[1])) for w in expected_answer["walls"]}
        pos = (int(expected_answer["start"][0]), int(expected_answer["start"][1]))
        key_pos = (int(expected_answer["key_pos"][0]), int(expected_answer["key_pos"][1]))
        exit_pos = (int(expected_answer["exit_pos"][0]), int(expected_answer["exit_pos"][1]))
        has_key = pos == key_pos

        for step in moves:
            if step not in _SLIDE_DIRS:
                raise MiniGameValidationError("moves 只能包含 U/D/L/R")
            pos, has_key, reached_exit = _step_slide(
                size, walls, pos, step, key_pos, exit_pos, has_key
            )
            if reached_exit:
                return True
        return False


# ---------------------------------------------------------------------------
# 6. 四轨心跳音游 (rhythm_lanes)
# ---------------------------------------------------------------------------

class RhythmLanesGame:
    """四轨心跳音游：120 BPM 下落式 4 轨音符判定，打出连击冲高能量槽。"""

    game_type = "rhythm_lanes"

    def create_challenge(self, config: dict[str, Any]) -> MiniGameChallenge:
        bpm = _parse_int(config.get("bpm"), 120, "bpm")
        if not 80 <= bpm <= 160:
            raise MiniGameValidationError("bpm 必须在 80~160 之间")

        rng = secrets.SystemRandom()
        beat_ms = round(60000 / bpm)
        # 24 个富有律动感的谱面时间槽（以半拍/一拍混合排布，避开冷场和鬼畜堆积）
        beat_offsets = [
            2.0, 3.0, 4.0, 5.0,
            6.0, 6.5, 7.0, 8.0,
            9.0, 9.5, 10.5, 11.5,
            12.5, 13.0, 14.0, 14.5,
            15.5, 16.5, 17.5, 18.0,
            19.0, 20.0, 20.5, 21.5,
        ]
        lead_in_ms = 1400
        notes_payload: list[dict[str, Any]] = []
        notes_expected: dict[str, dict[str, int]] = {}
        last_lane = rng.randrange(4)
        for idx, b_off in enumerate(beat_offsets):
            # 鼓励阶梯流动感，不连续在同一轨连砸超过两次
            candidates = [l for l in range(4) if l != last_lane]
            lane = rng.choice(candidates)
            last_lane = lane
            time_ms = lead_in_ms + round(b_off * beat_ms)
            note_id = f"n-{idx}"
            notes_payload.append({"id": note_id, "lane": lane, "time_ms": time_ms})
            notes_expected[note_id] = {"lane": lane, "time_ms": time_ms}

        perfect_ms = 105
        good_ms = 200
        required_score = 1380
        duration_ms = notes_payload[-1]["time_ms"] + 1600

        return MiniGameChallenge(
            challenge_payload={
                "bpm": bpm,
                "lanes": 4,
                "key_labels": ["D", "F", "J", "K"],
                "lead_in_ms": lead_in_ms,
                "duration_ms": duration_ms,
                "perfect_ms": perfect_ms,
                "good_ms": good_ms,
                "required_score": required_score,
                "notes": notes_payload,
            },
            expected_answer={
                "notes": notes_expected,
                "perfect_ms": perfect_ms,
                "good_ms": good_ms,
                "required_score": required_score,
            },
        )

    def validate_answer(
        self, answer: dict[str, Any], expected_answer: dict[str, Any]
    ) -> bool:
        return self.judge_with_score(answer, expected_answer)[0]

    def judge_with_score(
        self, answer: dict[str, Any], expected_answer: dict[str, Any]
    ) -> tuple[bool, int]:
        if not isinstance(answer, dict):
            raise MiniGameValidationError("answer 必须是对象")
        _ensure_no_forged_flags(answer)
        if set(answer) != {"hits"}:
            raise MiniGameValidationError("rhythm_lanes answer 只允许包含 hits")
        hits = answer.get("hits")
        if not isinstance(hits, list):
            raise MiniGameValidationError("answer.hits 必须是数组")
        if not hits:
            return False, 0

        expected_notes: dict[str, dict[str, int]] = expected_answer["notes"]
        perfect_ms = int(expected_answer["perfect_ms"])
        good_ms = int(expected_answer["good_ms"])
        required_score = int(expected_answer["required_score"])

        seen_ids: set[str] = set()
        score = 0
        for item in hits:
            if not isinstance(item, dict):
                raise MiniGameValidationError("hits 每项必须是对象")
            note_id = item.get("note_id")
            if not isinstance(note_id, str) or note_id not in expected_notes:
                raise MiniGameValidationError("hits 包含非法 note_id")
            if note_id in seen_ids:
                raise MiniGameValidationError("hits 不允许对同一音符重复计分")
            seen_ids.add(note_id)
            lane = _parse_int(item.get("lane"), -1, "lane")
            hit_ms = _parse_int(item.get("hit_ms"), -1, "hit_ms")
            target = expected_notes[note_id]
            if lane != int(target["lane"]):
                continue
            delta = abs(hit_ms - int(target["time_ms"]))
            if delta <= perfect_ms:
                score += 100
            elif delta <= good_ms:
                score += 65
        return score >= required_score, score
