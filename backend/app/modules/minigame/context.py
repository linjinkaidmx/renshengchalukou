"""从剧情前文、账本与当前选择中提取记忆线索词，并构建贴合上下文的小游戏配置。"""
from __future__ import annotations

from collections import Counter
import re
import secrets
from typing import Any

from app.modules.story.models import Choice, StoryNode, StoryRun

_CN_STOP_CHARS = frozenset(
    "的了着过在是把被和与及跟从向给让按并或还也都很太更最就才又再只已"
    "呢吧吗啊呀啦哇哦嗯个些种这那哪谁几你我他她它们"
)

_STOPWORDS = frozenset(
    {
        "我们",
        "你们",
        "他们",
        "她们",
        "它们",
        "自己",
        "对方",
        "别人",
        "大家",
        "主角",
        "旁白",
        "故事",
        "这里",
        "那里",
        "现在",
        "刚才",
        "当时",
        "突然",
        "其实",
        "已经",
        "如果",
        "因为",
        "所以",
        "但是",
        "然后",
        "接着",
        "时候",
        "什么",
        "为什么",
        "怎么样",
        "这样",
        "那样",
        "还是",
        "或者",
        "并且",
        "而且",
        "于是",
        "似乎",
        "好像",
        "开始",
        "继续",
        "决定",
        "选择",
        "情况",
        "问题",
        "事情",
        "线索",
        "关键",
        "重要",
        "一些",
        "一个",
        "一次",
        "一种",
        "一样",
        "没有",
        "不是",
        "不能",
        "不要",
        "需要",
        "可以",
        "应该",
        "可能",
        "一定",
        "必须",
        "立刻",
        "马上",
        "当场",
        "先等等",
        "先观察",
        "再考虑",
        "先观望",
        "桌上",
        "桌面",
        "桌下",
        "里面",
        "外面",
        "上面",
        "下面",
        "前面",
        "后面",
        "旁边",
        "文件夹",
    }
)

# 跨题材常见高辨识度线索词典（优先用于从前文与选择文本中命中真实具体名词）
_COMMON_CLUE_LEXICON: tuple[str, ...] = tuple(
    sorted(
        {
            "股权协议",
            "劳动合同",
            "竞业协议",
            "财务报表",
            "体检报告",
            "聊天记录",
            "通话记录",
            "行车记录",
            "监控录像",
            "加班记录",
            "会议纪要",
            "实验数据",
            "停电通知",
            "未接来电",
            "撤回消息",
            "离职证明",
            "租房合同",
            "流水账单",
            "转账记录",
            "对账单",
            "报销单",
            "报价单",
            "工资条",
            "推荐信",
            "介绍信",
            "授权书",
            "邀请函",
            "通行证",
            "登机牌",
            "身份证",
            "户口本",
            "毕业证",
            "成绩单",
            "病历本",
            "快递单",
            "明信片",
            "手写信",
            "告别信",
            "匿名信",
            "举报信",
            "笔记本",
            "日记本",
            "备忘录",
            "录音笔",
            "保险柜",
            "门禁卡",
            "权限卡",
            "手电筒",
            "行李箱",
            "旧照片",
            "老照片",
            "帆布包",
            "咖啡杯",
            "钥匙扣",
            "档案馆",
            "档案室",
            "会议室",
            "急诊室",
            "实验室",
            "派出所",
            "地铁站",
            "高铁站",
            "列车表",
            "航线图",
            "合同",
            "协议",
            "报表",
            "标书",
            "底牌",
            "名片",
            "公章",
            "违约金",
            "押金",
            "账单",
            "账本",
            "欠条",
            "借条",
            "发票",
            "收据",
            "期权",
            "分红",
            "奖金",
            "专利",
            "工牌",
            "门禁",
            "考勤",
            "周报",
            "工位",
            "邮件",
            "录音",
            "监控",
            "指纹",
            "密文",
            "密钥",
            "密码",
            "钥匙",
            "U盘",
            "硬盘",
            "芯片",
            "晶片",
            "星图",
            "怀表",
            "封印",
            "信标",
            "徽章",
            "契约",
            "车票",
            "机票",
            "船票",
            "电影票",
            "护照",
            "处方",
            "血清",
            "样本",
            "便签",
            "合照",
            "合影",
            "戒指",
            "项链",
            "围巾",
            "书签",
            "热茶",
            "雨伞",
            "伞柄",
            "定位",
            "微信",
            "朋友圈",
            "手机",
            "电脑",
            "档案",
            "证据",
            "天台",
            "电梯",
            "走廊",
            "阁楼",
            "老宅",
            "后门",
            "暗格",
            "符纸",
            "铃声",
            "脚印",
            "镜子",
            "铁门",
            "Offer",
            "PPT",
            "摊牌",
            "对质",
            "签约",
            "复试",
            "转岗",
            "退学",
        },
        key=lambda w: (-len(w), w),
    )
)

GENRE_CLUE_POOLS: dict[str, tuple[str, ...]] = {
    "realistic": ("合同", "工牌", "考勤", "聊天记录", "报销单", "周报", "工位", "录音", "转账", "押金"),
    "romance": ("电影票", "手写信", "伞柄", "旧合照", "玫瑰", "定位", "机票", "备忘录", "咖啡杯", "围巾"),
    "healing": ("明信片", "书签", "热茶", "窗台", "日记本", "帆布包", "列车表", "旧照片", "风铃", "钥匙扣"),
    "angst": ("撤回消息", "行李箱", "戒指", "病历本", "账单", "机票", "未接来电", "钥匙", "告别信", "合照"),
    "uplift": ("股权协议", "底牌", "财报", "标书", "报价单", "名片", "会议室", "授权书", "邀请函", "公章"),
    "suspense": ("门禁卡", "监控", "指纹", "行车记录", "密文", "通话记录", "U盘", "账本", "车票", "便签"),
    "horror": ("手电筒", "符纸", "停电通知", "老照片", "阁楼门", "铃声", "脚印", "日记页", "镜子", "铁门"),
    "fantasy": ("星图", "怀表", "封印", "信标", "晶片", "权限卡", "航线图", "徽章", "契约", "核心"),
}

_PREVIEW_SCENE_LABELS: dict[str, str] = {
    "realistic": "职场抉择",
    "romance": "心意试探",
    "healing": "日常微光",
    "angst": "关系拉扯",
    "uplift": "破局翻盘",
    "suspense": "暗流查证",
    "horror": "深夜异响",
    "fantasy": "异界契机",
}

_DEFAULT_FALLBACK_POOL: tuple[str, ...] = (
    "门禁",
    "车票",
    "密钥",
    "便签",
    "录音",
    "工牌",
    "信封",
    "底片",
)

_STRIP_CHARS = " \t\r\n\"'“”‘’「」『』《》【】()[].,;:!?，。；：、！？·—-"
_FORBIDDEN_INNER_RE = re.compile(r"[，。？！；：、\n\r\t\"'“”‘’「」『』《》【】()\[\]]")
_QUOTE_RE = re.compile(r"[「『《“]([^」』》”\n]{2,8})[」』》”]")
_SPLIT_PHRASE_RE = re.compile(r"[，。？！；：、\s/|·—\-]+|的|了|着|在|把|被|和|与|跟|向|从|去|来|然后|并且|或者")
_CN_RUN_RE = re.compile(r"[\u4e00-\u9fff]{2,8}")


def _clean_clue_token(raw: str, *, preserve_exact: bool = False) -> str | None:
    text = str(raw or "").strip(_STRIP_CHARS)
    if not text or _FORBIDDEN_INNER_RE.search(text):
        return None
    if not preserve_exact:
        # 剥离首尾常见单个虚词（如 "把合同" -> "合同"，"签下的" -> "签下"）
        while len(text) > 2 and text[0] in _CN_STOP_CHARS:
            text = text[1:]
        while len(text) > 2 and text[-1] in _CN_STOP_CHARS:
            text = text[:-1]
    if not 2 <= len(text) <= 6:
        return None
    if text.isdigit():
        return None
    if text in _STOPWORDS:
        return None
    if all(ch in _CN_STOP_CHARS for ch in text):
        return None
    return text


def _can_add_clue(candidate: str, existing: list[str]) -> bool:
    cand_lower = candidate.lower()
    for item in existing:
        item_lower = item.lower()
        if cand_lower == item_lower or cand_lower in item_lower or item_lower in cand_lower:
            return False
    return True


def _push_clue(
    candidate: str, out: list[str], limit: int, *, preserve_exact: bool = False
) -> bool:
    if len(out) >= limit:
        return False
    cleaned = _clean_clue_token(candidate, preserve_exact=preserve_exact)
    if cleaned is None:
        return False
    if not _can_add_clue(cleaned, out):
        return False
    out.append(cleaned)
    return True


def _scan_lexicon_hits(text: str) -> list[str]:
    """按词频优先、长词优先遮蔽（防短子词反杀复合词）扫描真实具体名词线索。"""
    if not text:
        return []
    hits: list[tuple[int, int, str]] = []
    # _COMMON_CLUE_LEXICON 已按 (-len(w), w) 降序排列，先匹配并遮蔽长词
    masked = text.lower()
    for word in _COMMON_CLUE_LEXICON:
        word_low = word.lower()
        first_idx = masked.find(word_low)
        if first_idx == -1:
            continue
        count = masked.count(word_low)
        masked = masked.replace(word_low, "\x00" * len(word_low))
        hits.append((-count, first_idx, word))
    hits.sort(key=lambda item: (item[0], -len(item[2]), item[1]))
    return [item[2] for item in hits]


def _extract_repeated_cn_terms(text: str) -> list[str]:
    """兜底扫描正文中重复出现（>=2 次）的 2~3 字纯中文实词，抓取特定人地物名。"""
    if not text:
        return []
    counts: Counter[str] = Counter()
    for run in _CN_RUN_RE.findall(text):
        length = len(run)
        for n in (3, 2):
            for idx in range(0, length - n + 1):
                gram = run[idx : idx + n]
                if len(set(gram)) == 1:
                    continue
                if any(ch in _CN_STOP_CHARS for ch in gram):
                    continue
                if gram in _STOPWORDS:
                    continue
                counts[gram] += 1
    repeated = [(freq, -len(word), word) for word, freq in counts.items() if freq >= 2]
    repeated.sort(key=lambda item: (-item[0], item[1], item[2]))
    return [item[2] for item in repeated]


def extract_story_clue_symbols(
    node: StoryNode,
    target_choice: Choice,
    run: StoryRun | None = None,
    *,
    limit: int = 6,
) -> list[str]:
    """结合选项、账本实体、前文正文与题材，零延迟抽取一组不重复线索词。"""
    clues: list[str] = []

    # 第 1 层：直接关联当前选择的线索词
    choice_texts = [
        target_choice.search_hint or "",
        target_choice.label or "",
        target_choice.hint or "",
    ]
    combined_choice = " ".join(part for part in choice_texts if part)
    for quoted in _QUOTE_RE.findall(combined_choice):
        _push_clue(quoted, clues, limit)
    for lex in _scan_lexicon_hits(combined_choice):
        _push_clue(lex, clues, limit, preserve_exact=True)
    if target_choice.search_hint:
        for seg in _SPLIT_PHRASE_RE.split(target_choice.search_hint):
            _push_clue(seg, clues, limit)
    # 若选项词仍偏少，拆解选项动作/宾语里的 2~4 字实词片段（最多借此层推到 3 个）
    for src_text in (target_choice.label, target_choice.hint):
        if len(clues) >= min(3, limit):
            break
        for seg in _SPLIT_PHRASE_RE.split(src_text or ""):
            if len(clues) >= min(3, limit):
                break
            if 2 <= len(seg) <= 4:
                _push_clue(seg, clues, limit)

    # 第 2 层：结构化前文与账本（出场配角、标签、开放伏笔、检索主题词）
    if len(clues) < limit:
        person_added = 0
        for card in node.character_cards:
            if person_added >= 2 or len(clues) >= limit:
                break
            if _push_clue(card.name, clues, limit, preserve_exact=True):
                person_added += 1
        if run is not None:
            for person in run.ledger.persons:
                if person_added >= 2 or len(clues) >= limit:
                    break
                if person.normalized_role(person.role) == "protagonist":
                    continue
                if not run.ledger.person_scope_matches(person, node.path_id):
                    continue
                if _push_clue(person.name, clues, limit, preserve_exact=True):
                    person_added += 1

        # 账本标签 & 事件新标签
        tag_candidates: list[str] = []
        if isinstance(node.ledger_delta, dict):
            raw_tags = node.ledger_delta.get("added_tags")
            if isinstance(raw_tags, list):
                tag_candidates.extend(str(t) for t in raw_tags)
        if run is not None:
            for evt in run.ledger.events[-3:]:
                if run.ledger.scope_matches(evt.path_scope, node.path_id):
                    tag_candidates.extend(evt.added_tags)
        tag_added = 0
        for tag in tag_candidates:
            if tag_added >= 2 or len(clues) >= limit:
                break
            if _push_clue(tag, clues, limit):
                tag_added += 1

        # 开放伏笔关键词
        if run is not None and len(clues) < limit:
            open_hooks = run.ledger.foreshadow_snapshot(node.path_id).get("open", [])
            hook_text = " ".join(open_hooks[-3:])
            hook_added = 0
            for lex in _scan_lexicon_hits(hook_text):
                if hook_added >= 2 or len(clues) >= limit:
                    break
                if _push_clue(lex, clues, limit, preserve_exact=True):
                    hook_added += 1

        # 蓝图检索词兜底补充
        if run is not None and isinstance(run.blueprint_tables, dict) and len(clues) < limit:
            derived = run.blueprint_tables.get("derived")
            if isinstance(derived, dict):
                queries = derived.get("retrieval_queries") or []
                q_added = 0
                for q in queries:
                    if q_added >= 2 or len(clues) >= limit:
                        break
                    for seg in _SPLIT_PHRASE_RE.split(str(q)):
                        if _push_clue(seg, clues, limit):
                            q_added += 1
                            break

    # 第 3 层：当前节点正文 + 父节点前文正文扫描
    if len(clues) < limit:
        narrative_parts: list[str] = []
        if node.narrative:
            narrative_parts.append(node.narrative)
        if run is not None and node.parent_id:
            parent = run.tree.nodes.get(node.parent_id)
            if parent is not None and parent.narrative:
                narrative_parts.append(parent.narrative)
        combined_narrative = "\n".join(narrative_parts)

        for quoted in _QUOTE_RE.findall(combined_narrative):
            if len(clues) >= limit:
                break
            _push_clue(quoted, clues, limit)

        for lex in _scan_lexicon_hits(combined_narrative):
            if len(clues) >= limit:
                break
            _push_clue(lex, clues, limit, preserve_exact=True)

        if len(clues) < limit:
            for term in _extract_repeated_cn_terms(combined_narrative):
                if len(clues) >= limit:
                    break
                _push_clue(term, clues, limit)

    # 第 4 层：按题材词库与通用词库随机补足到 limit 个
    rng = secrets.SystemRandom()
    genre_id = (
        node.genre
        or (run.intent.genre if run is not None and run.intent is not None else "")
        or ""
    ).strip()
    genre_pool = list(GENRE_CLUE_POOLS.get(genre_id, ()))
    rng.shuffle(genre_pool)
    for word in genre_pool:
        if len(clues) >= limit:
            break
        _push_clue(word, clues, limit)

    if len(clues) < limit:
        fallback_pool = list(_DEFAULT_FALLBACK_POOL)
        rng.shuffle(fallback_pool)
        for word in fallback_pool:
            if len(clues) >= limit:
                break
            _push_clue(word, clues, limit)

    # 极端兜底：如果子串去重导致仍不足 6 个，退化允许直接去重补齐
    if len(clues) < limit:
        for word in _DEFAULT_FALLBACK_POOL:
            if len(clues) >= limit:
                break
            if word not in clues:
                clues.append(word)

    return clues[:limit]


def build_memory_sequence_config(
    node: StoryNode,
    target_choice: Choice,
    run: StoryRun | None = None,
    *,
    base_config: dict[str, Any] | None = None,
    mode: str | None = None,
) -> tuple[str, dict[str, Any]]:
    """构造结合前文与当前选择的 memory_sequence 标题与配置（含正序/倒序题型）。"""
    rng = secrets.SystemRandom()
    chosen_mode = mode if mode in {"forward", "reverse"} else ("reverse" if rng.randrange(20) < 7 else "forward")
    symbols = extract_story_clue_symbols(node, target_choice, run, limit=6)
    seq_len = min(4, len(symbols))

    raw_label = re.sub(r"\s+", "", target_choice.label or "").strip()
    short_label = raw_label[:12] + ("…" if len(raw_label) > 12 else "")

    if chosen_mode == "reverse":
        title = "倒序复盘关键线索"
        prompt_hint = (
            f"围绕「{short_label}」，记住这 {seq_len} 个剧情线索，再从最后一个倒着选出。"
            if short_label
            else f"记住这 {seq_len} 个剧情线索，再按出现顺序的倒序选出。"
        )
    else:
        title = "记住眼前线索"
        prompt_hint = (
            f"围绕「{short_label}」，按顺序记住前文浮现的 {seq_len} 个线索。"
            if short_label
            else f"按出现顺序记住前文浮现的 {seq_len} 个线索。"
        )

    config: dict[str, Any] = dict(base_config or {})
    config.update(
        {
            "sequence_length": seq_len,
            "display_ms": int(config.get("display_ms") or 2400),
            "attempts": 1,
            "symbols": symbols,
            "mode": chosen_mode,
            "prompt_hint": prompt_hint,
        }
    )
    return title, config


def build_preview_memory_sequence_config() -> tuple[str, dict[str, Any]]:
    """实验室试玩专用：从 8 大题材场景词库随机抽样，支持正序与倒序题型切换。"""
    rng = secrets.SystemRandom()
    genre_id = rng.choice(tuple(GENRE_CLUE_POOLS.keys()))
    pool = list(GENRE_CLUE_POOLS[genre_id])
    rng.shuffle(pool)
    symbols = pool[:6]
    scene_name = _PREVIEW_SCENE_LABELS.get(genre_id, "关键时刻")
    chosen_mode = "reverse" if rng.randrange(2) == 1 else "forward"

    if chosen_mode == "reverse":
        title = f"倒序复盘线索 · {scene_name}"
        prompt_hint = f"「{scene_name}」情境：记住以下 4 个线索词，然后从后往前倒序点选。"
    else:
        title = f"记住这组线索 · {scene_name}"
        prompt_hint = f"「{scene_name}」情境：按出现顺序记住这 4 个场景线索词。"

    return title, {
        "sequence_length": 4,
        "display_ms": 2400,
        "attempts": 1,
        "symbols": symbols,
        "mode": chosen_mode,
        "prompt_hint": prompt_hint,
    }


def _pick_story_actors_and_place(
    node: StoryNode,
    target_choice: Choice,
    run: StoryRun | None = None,
) -> tuple[str, str, str]:
    """从当前幕节点与故事账本中提取主角/配角称呼及代表地点，增强旗舰小游戏代入感。"""
    actor = "林晚"
    other = "陈默"
    candidates: list[str] = []
    for card in node.character_cards:
        if card.name and card.name.strip():
            candidates.append(card.name.strip())
    if run is not None:
        for person in run.ledger.persons:
            if person.normalized_role(person.role) == "protagonist":
                continue
            if run.ledger.person_scope_matches(person, node.path_id) and person.name.strip():
                if person.name.strip() not in candidates:
                    candidates.append(person.name.strip())
    if candidates:
        actor = candidates[0]
        if len(candidates) > 1:
            other = candidates[1]

    clues = extract_story_clue_symbols(node, target_choice, run, limit=4)
    place = next((c for c in clues if len(c) >= 2 and c not in candidates), "三层档案室")
    return actor, other, place


def build_evidence_desk_config(
    node: StoryNode,
    target_choice: Choice,
    run: StoryRun | None = None,
    *,
    base_config: dict[str, Any] | None = None,
) -> tuple[str, dict[str, Any]]:
    """构造结合剧情人物与地点的文件核对配置。"""
    actor, other, place = _pick_story_actors_and_place(node, target_choice, run)
    raw_label = re.sub(r"\s+", "", target_choice.label or "").strip()
    short_label = raw_label[:14] + ("…" if len(raw_label) > 14 else "")
    title = "文件核对"
    config = dict(base_config or {})
    config.update(
        {
            "actor_name": actor,
            "other_name": other,
            "place_name": place,
            "context_note": f"围绕「{short_label}」核对 3 份文件与正确记录" if short_label else "对照右侧正确记录，检查 3 份文件。",
        }
    )
    return title, config


def build_preview_evidence_desk_config() -> tuple[str, dict[str, Any]]:
    """等待小游戏专用配置：不读取故事题材、标题、人物或剧情上下文。"""
    rng = secrets.SystemRandom()
    samples = [
        ("温知许", "陆则衍", "东区档案室"),
        ("顾沉", "苏晴", "城西车站"),
        ("沈知", "林晚", "三号实验楼"),
    ]
    actor, other, place = rng.choice(samples)
    return "文件核对", {
        "actor_name": actor,
        "other_name": other,
        "place_name": place,
        "context_note": "限时 50 秒核对 3 份文件。发现错误，先点选错误项再驳回；全部一致，就选择通过。",
    }


def build_dino_runner_config(
    node: StoryNode,
    target_choice: Choice,
    run: StoryRun | None = None,
    *,
    base_config: dict[str, Any] | None = None,
) -> tuple[str, dict[str, Any]]:
    """构造结合当前抉择语境的小恐龙极速跑酷配置。"""
    _actor, _other, place = _pick_story_actors_and_place(node, target_choice, run)
    raw_label = re.sub(r"\s+", "", target_choice.label or "").strip()
    short_label = raw_label[:12] + ("…" if len(raw_label) > 12 else "")
    config = dict(base_config or {})
    config["theme_label"] = f"冲向{place}" if not short_label else f"{short_label} · 极速突围"
    return "极速小恐龙快跑", config


def build_preview_dino_runner_config() -> tuple[str, dict[str, Any]]:
    """实验室试玩专用小恐龙快跑配置。"""
    rng = secrets.SystemRandom()
    theme_label = rng.choice(["雨夜狂奔 · 赶在锁门前", "街头突围 · 跨越封锁线", "冲刺终点 · 夺回主动权"])
    return "极速小恐龙快跑 · 横版试玩", {
        "theme_label": theme_label,
    }
