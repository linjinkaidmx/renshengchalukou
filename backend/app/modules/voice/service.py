"""云端 TTS 语音合成服务：配置 BREEZE_API_KEY 时优先 Breeze Blue（支持人设提示词与智能选音色），异常或未配置时自动降级免密钥 edge-tts，也可显式切换智谱 GLM-TTS。

核心职责：
1. 从台词文本中剥离所有 `【动作/神态】` 舞台提示，确保仅朗读人物说话正文，并将神态动作提炼为 Breeze 表演提示词（`instructions`）。
2. 基于人物人设（性别、年龄、身份、性格）从 Breeze 官方普通话音色库匹配契合声线；未指定音色时按性别稳定分配。
3. 通过轻量并发锁适配免费档并发限制，并复用本地磁盘音频缓存降低重复请求开销。
"""
from __future__ import annotations

import asyncio
from collections.abc import Collection
from contextlib import asynccontextmanager
from dataclasses import dataclass
import hashlib
import logging
import os
from pathlib import Path
import re
import time
from typing import Any, AsyncIterator, Awaitable, Callable, Literal
import uuid
from weakref import WeakKeyDictionary
from app.core.config import ASSETS_CACHE_DIR

import httpx

logger = logging.getLogger(__name__)

GenderHint = Literal["female", "male", "neutral"]
VoiceAgeGroup = Literal["old", "middle_aged", "young"]
VoiceArchetype = Literal[
    "old_male",
    "old_female",
    "middle_male",
    "middle_female",
    "young_male",
    "young_female",
]
TTSProviderKind = Literal["edge", "breeze", "zhipu", "none"]

_STAGE_CUE_RE = re.compile(r"【([^】]*)】")
_LEADING_PUNCT_RE = re.compile(r"^[\s，,、:：;；。]+")
_HAS_SPEECH_CHARS_RE = re.compile(r"[\w\u4e00-\u9fff]")

_ZH_DIGIT_TRANS = str.maketrans("0123456789", "零一二三四五六七八九")
_DOORPLATE_MEASURE_UNIT_LOOKAHEAD = (
    r"(?!(?:元|块|毛|角|分|万|千|百|亿|米|厘米|毫米|公里|千米|里|尺|寸|斤|两|公斤|克|千克|吨|"
    r"岁|年|月|日|天|周|小时|分钟|秒|个|名|位|人|只|条|件|次|遍|回|页|字|句|段|章|本|张|份|套|"
    r"辆|架|艘|棵|朵|颗|粒|滴|杯|碗|瓶|盒|箱|袋|包|倍|成|折|度|%|％))"
)
_DOORPLATE_EXPLICIT_PREFIX_RE = re.compile(
    r"((?:门牌号|门牌|房号|房间号|室号|病房号|宿舍号|寝室号|包间号|门号|床号|柜号|工位号|座位号|车厢号|"
    r"房间|病房|宿舍|寝室|包间|套房|客房|会议室|办公室|诊室|实验室|教室|公寓)"
    r"(?:\s*(?:是|为|叫|写着|印着|贴着|刻着))?[\s:：#\-“\"「『【（(]*)"
    r"(\d{2,5})(?![\d.])" + _DOORPLATE_MEASURE_UNIT_LOOKAHEAD
)
_DOORPLATE_BUILDING_PREFIX_RE = re.compile(
    r"((?:单元|栋|幢|座|楼|层)[\s:：#\-“\"「『【（(]*)"
    r"(\d{3,5})(?![\d.])" + _DOORPLATE_MEASURE_UNIT_LOOKAHEAD
)
_DOORPLATE_SUFFIX_RE = re.compile(
    r"(?<![\d.])(0\d|\d{3,5})(?=(?:室|号房|号室|房间|号门牌|号门|门牌|病房|宿舍|寝室|包间|客房|公寓|"
    r"门口|门前|门外|门内|门里|门后|的门|那扇门|这扇门|房门|房(?!子)))"
)
_DOORPLATE_HAO_SUFFIX_RE = re.compile(r"(?<![\d.年月])(\d{3,5})(?=号(?!码))")
_DOORPLATE_STANDALONE_X0X_RE = re.compile(
    r"(?<![\d.])([1-9]0[1-9])(?![\d.])" + _DOORPLATE_MEASURE_UNIT_LOOKAHEAD
)
_DOORPLATE_NON_ROOM_CTX_RE = re.compile(
    r"(?:第|约|大概|大约|超过|不到|将近|一共|总共|共|满|差|赚了|花了|欠了|赔了|付了|借了|存了|给了|收了|"
    r"重|长|宽|高|深|距|离|海拔|公元|前|负|±|\+|￥|¥|\$|年|月)$"
)


def _digits_to_zh(digits: str) -> str:
    return digits.translate(_ZH_DIGIT_TRANS)


def normalize_spoken_doorplate_numbers(text: str | None) -> str:
    """将朗读文本中的门牌号/房间号（如 702）归一化为逐位中文读法（七零二），避免 TTS 读成七百零二。"""
    src = str(text or "")
    if not src or not any(ch.isdigit() for ch in src):
        return src

    out = _DOORPLATE_EXPLICIT_PREFIX_RE.sub(lambda m: f"{m.group(1)}{_digits_to_zh(m.group(2))}", src)
    out = _DOORPLATE_BUILDING_PREFIX_RE.sub(lambda m: f"{m.group(1)}{_digits_to_zh(m.group(2))}", out)
    out = _DOORPLATE_SUFFIX_RE.sub(lambda m: _digits_to_zh(m.group(1)), out)
    out = _DOORPLATE_HAO_SUFFIX_RE.sub(lambda m: _digits_to_zh(m.group(1)), out)

    def _replace_x0x(match: re.Match[str]) -> str:
        prefix_compact = re.sub(r"\s+", "", out[: match.start()])[-6:]
        if prefix_compact and _DOORPLATE_NON_ROOM_CTX_RE.search(prefix_compact):
            return match.group(0)
        return _digits_to_zh(match.group(1))

    return _DOORPLATE_STANDALONE_X0X_RE.sub(_replace_x0x, out)

_FEMALE_GENDER_RE = re.compile(
    r"(?:女|female|woman|girl|她|少女|女声|女士|女高音|女中音|奶奶|外婆|姥姥|阿婆|老妇|老太太|婆婆|大妈|大娘|阿姨|姐姐|妹妹|表姐|表妹|母亲|妈妈|学姐|学妹|师姐|师妹|女孩|姑娘|小姐|嫂子|姑姑|闺女|闺蜜|女友|老婆|妻子|媳妇|太太)",
    re.IGNORECASE,
)
_MALE_GENDER_RE = re.compile(
    r"(?:男|male|man|boy|他|少年|男声|先生|男高音|男中音|男低音|绅士|爷爷|外公|姥爷|阿公|老汉|大爷|大叔|叔叔|大伯|哥哥|弟弟|表哥|表弟|父亲|爸爸|学长|学弟|师兄|师弟|男孩|小伙|男友|老公|丈夫|老头|老翁|伯伯|舅舅|胡须|胡子)",
    re.IGNORECASE,
)
_FANTASY_OR_VILLAIN_RE = re.compile(
    r"(?:猫娘|二次元|鬼怪|幽灵|怪物|怪兽|反派|boss|癫狂|疯狂|恐怖|奇幻|魔法|玄幻|仙侠|末世|地牢|系统|ai|机器人|司仪)",
    re.IGNORECASE,
)
_NOVELTY_VOICE_RE = re.compile(
    r"(?:猫娘|怪兽|癫狂|恐怖童谣|反派\s*BOSS|反派角色|动画角色|迷糊|机灵|幼童|电台|诡异|非人|空洞回响|假面|枯骨)",
    re.IGNORECASE,
)

_PERSONA_TONE_RULES: tuple[tuple[tuple[str, ...], tuple[str, ...]], ...] = (
    (("清冷", "克制", "冷静", "理智", "高冷", "疏离", "严肃", "严谨", "条理", "精确", "内敛", "学术", "医生", "法医", "档案", "记者", "律师", "研究"), ("calm", "precise", "refined", "measured", "articulate")),
    (("温柔", "温暖", "温和", "善良", "体贴", "细腻", "治愈", "柔和", "关怀", "亲切", "邻家", "耐心", "贴心"), ("warm", "gentle", "compassionate", "sincere", "friendly")),
    (("活泼", "开朗", "俏皮", "阳光", "元气", "明朗", "直爽", "幽默", "机灵", "少年", "少女", "热情"), ("bright", "energetic", "playful", "friendly")),
    (("沉稳", "稳重", "成熟", "可靠", "老练", "坚定", "威严", "领导", "前辈", "老师", "教授", "主管", "老板", "父亲", "母亲"), ("steady", "authoritative", "measured", "calm", "sincere")),
    (("疲惫", "沧桑", "忧郁", "敏感", "脆弱", "悲观", "内向", "迷茫", "怀旧", "文艺", "深思", "孤僻"), ("weary", "reflective", "gentle", "calm")),
    (("急切", "焦躁", "紧张", "激动", "果断", "干练", "果敢", "冲动"), ("passionate", "energetic", "urgent", "articulate")),
)

_BREEZE_LOOP_SEMAPHORES: WeakKeyDictionary[asyncio.AbstractEventLoop, dict[str, asyncio.Semaphore]] = WeakKeyDictionary()
_REAL_HTTPX_ASYNC_CLIENT = httpx.AsyncClient
_KEEPALIVE_CLIENTS: WeakKeyDictionary[asyncio.AbstractEventLoop, httpx.AsyncClient] = WeakKeyDictionary()
_BREEZE_KEY_COOLDOWNS: dict[str, float] = {}
_BREEZE_KEY_CURSOR: int = 0
_BREEZE_RETRYABLE_STATUS_CODES: frozenset[int] = frozenset({408, 409, 425, 429})


def _split_api_keys(value: str | Collection[str] | None) -> tuple[str, ...]:
    """切分并保序去重多个逗号/分号/换行分隔的 API Key。"""
    if value is None:
        return ()
    raw_items = [value] if isinstance(value, str) else [str(v or "") for v in value]
    keys: list[str] = []
    seen: set[str] = set()
    for item in raw_items:
        for part in re.split(r"[;,\r\n]+", item):
            token = part.strip()
            if token and token not in seen:
                seen.add(token)
                keys.append(token)
    return tuple(keys)


def _breeze_retry_cooldown(exc: Exception) -> float:
    """判断 Breeze 请求异常是否应当切换下一个 Key 重试，并返回对应冷却秒数（0 表示不重试）。"""
    if isinstance(exc, httpx.HTTPStatusError):
        resp = getattr(exc, "response", None)
        status = getattr(resp, "status_code", None)
        if status in (401, 402, 403):
            return 300.0
        if status is None or status in _BREEZE_RETRYABLE_STATUS_CODES or status >= 500:
            return 60.0
        return 0.0
    if isinstance(exc, (httpx.TimeoutException, httpx.RequestError)):
        return 60.0
    return 0.0


def _mark_breeze_key_cooldown(api_key: str, cooldown_seconds: float) -> None:
    if api_key and cooldown_seconds > 0:
        _BREEZE_KEY_COOLDOWNS[api_key] = time.monotonic() + cooldown_seconds


@dataclass
class _BreezePriorityState:
    sem: asyncio.Semaphore
    live_waiters: int = 0
    live_idle: asyncio.Event | None = None

    def get_idle_event(self) -> asyncio.Event:
        if self.live_idle is None:
            self.live_idle = asyncio.Event()
            self.live_idle.set()
        return self.live_idle


_BREEZE_PRIORITY_STATES: WeakKeyDictionary[asyncio.AbstractEventLoop, dict[str, _BreezePriorityState]] = WeakKeyDictionary()

_STREAM_TICKET_TTL_SECONDS = 600.0
_MAX_STREAM_TICKETS = 256


@dataclass
class PreparedTTS:
    """流式预准备结果：命中缓存直接返回字节，未命中则返回流式票据 ID。"""

    cached_audio: bytes | None
    media_type: str
    ticket_id: str | None = None


@dataclass
class _TTSStreamTicket:
    provider: TTSProviderKind
    tts_provider_mode: str
    spoken: str
    voice_id: str
    speed: float
    instructions: str
    cache_path: Path
    gender: str | None
    character_id: str | None
    persona: dict[str, Any] | None
    created_at: float


_STREAM_TICKETS: dict[str, _TTSStreamTicket] = {}


def _prune_stream_tickets() -> None:
    now = time.monotonic()
    expired = [tid for tid, t in _STREAM_TICKETS.items() if (now - t.created_at) >= _STREAM_TICKET_TTL_SECONDS]
    for tid in expired:
        _STREAM_TICKETS.pop(tid, None)
    while len(_STREAM_TICKETS) > _MAX_STREAM_TICKETS:
        oldest_id = min(_STREAM_TICKETS, key=lambda k: _STREAM_TICKETS[k].created_at)
        _STREAM_TICKETS.pop(oldest_id, None)


def _get_breeze_semaphore(key_slot: str = "__default__") -> asyncio.Semaphore:
    loop = asyncio.get_running_loop()
    slot = key_slot or "__default__"
    sems = _BREEZE_LOOP_SEMAPHORES.get(loop)
    if sems is None:
        sems = {}
        _BREEZE_LOOP_SEMAPHORES[loop] = sems
    sem = sems.get(slot)
    if sem is None:
        sem = asyncio.Semaphore(1)
        sems[slot] = sem
    return sem


def _get_breeze_priority_state(key_slot: str = "__default__") -> _BreezePriorityState:
    loop = asyncio.get_running_loop()
    slot = key_slot or "__default__"
    sem = _get_breeze_semaphore(slot)
    states = _BREEZE_PRIORITY_STATES.get(loop)
    if states is None:
        states = {}
        _BREEZE_PRIORITY_STATES[loop] = states
    state = states.get(slot)
    if state is None:
        state = _BreezePriorityState(sem=sem)
        states[slot] = state
    elif state.sem is not sem:
        state.sem = sem
    return state


@asynccontextmanager
async def _acquire_breeze_slot(
    *,
    low_priority: bool = False,
    is_disconnected: Callable[[], Awaitable[bool]] | None = None,
    key_slot: str = "__default__",
) -> AsyncIterator[bool]:
    """协调实时播放（高优）与后台预热（低优）的 Breeze 并发槽位，确保实时请求优先插队。"""
    state = _get_breeze_priority_state(key_slot)
    idle_event = state.get_idle_event()

    if not low_priority:
        state.live_waiters += 1
        idle_event.clear()
        acquired = False
        try:
            if is_disconnected is not None and await is_disconnected():
                yield False
                return
            await state.sem.acquire()
            acquired = True
            if is_disconnected is not None and await is_disconnected():
                yield False
                return
            yield True
        finally:
            if acquired:
                state.sem.release()
            state.live_waiters = max(0, state.live_waiters - 1)
            if state.live_waiters == 0:
                idle_event.set()
        return

    while True:
        if is_disconnected is not None and await is_disconnected():
            yield False
            return
        if state.live_waiters > 0:
            await idle_event.wait()
            continue
        await state.sem.acquire()
        if is_disconnected is not None and await is_disconnected():
            state.sem.release()
            yield False
            return
        if state.live_waiters > 0:
            state.sem.release()
            continue
        try:
            yield True
        finally:
            state.sem.release()
        return


@asynccontextmanager
async def _borrow_httpx_client(timeout: float) -> AsyncIterator[httpx.AsyncClient]:
    """真实环境下按事件循环复用 HTTPS Keep-Alive 连接池；单测 monkeypatch 时退回即时客户端。"""
    if httpx.AsyncClient is not _REAL_HTTPX_ASYNC_CLIENT:
        async with httpx.AsyncClient(timeout=timeout) as mocked_client:
            yield mocked_client
        return
    loop = asyncio.get_running_loop()
    client = _KEEPALIVE_CLIENTS.get(loop)
    if client is None or client.is_closed:
        client = _REAL_HTTPX_ASYNC_CLIENT(
            timeout=timeout,
            limits=httpx.Limits(max_keepalive_connections=8, max_connections=16, keepalive_expiry=120.0),
        )
        _KEEPALIVE_CLIENTS[loop] = client
    yield client


async def close_keepalive_tts_client() -> None:
    """服务关闭时关闭当前事件循环关联的持久 HTTP 客户端。"""
    try:
        loop = asyncio.get_running_loop()
    except RuntimeError:
        return
    client = _KEEPALIVE_CLIENTS.pop(loop, None)
    if client is not None and not client.is_closed:
        await client.aclose()


async def warmup_tts_service() -> None:
    """后台预热 Breeze 音色目录与 Keep-Alive TLS 连接，消除首句冷启动握手延迟。"""
    svc = TTSService()
    if svc.active_provider != "breeze":
        return
    try:
        await svc.list_voices()
    except Exception as exc:  # noqa: BLE001
        logger.debug("TTS 启动预热跳过: %s", exc)

EDGE_VOICES: tuple[dict[str, str], ...] = (
    {"voice_id": "zh-CN-XiaoxiaoNeural", "name": "晓晓（温暖自然女声）", "lang": "zh-CN", "gender": "female", "provider": "edge"},
    {"voice_id": "zh-CN-XiaoyiNeural", "name": "晓伊（灵动少女声）", "lang": "zh-CN", "gender": "female", "provider": "edge"},
    {"voice_id": "zh-TW-HsiaoYuNeural", "name": "晓雨（台配温润成熟女声）", "lang": "zh-TW", "gender": "female", "provider": "edge"},
    {"voice_id": "zh-TW-HsiaoChenNeural", "name": "晓臻（台配亲切自然女声）", "lang": "zh-TW", "gender": "female", "provider": "edge"},
    {"voice_id": "zh-CN-YunxiNeural", "name": "云希（阳光青年男声）", "lang": "zh-CN", "gender": "male", "provider": "edge"},
    {"voice_id": "zh-CN-YunjianNeural", "name": "云健（沉稳磁性男声）", "lang": "zh-CN", "gender": "male", "provider": "edge"},
    {"voice_id": "zh-CN-YunyangNeural", "name": "云扬（干练播音男声）", "lang": "zh-CN", "gender": "male", "provider": "edge"},
    {"voice_id": "zh-CN-YunxiaNeural", "name": "云夏（清朗少年音）", "lang": "zh-CN", "gender": "male", "provider": "edge"},
    {"voice_id": "zh-TW-YunJheNeural", "name": "云哲（台配沉稳男声）", "lang": "zh-TW", "gender": "male", "provider": "edge"},
)
_EDGE_VOICE_IDS: frozenset[str] = frozenset(v["voice_id"] for v in EDGE_VOICES)

ZHIPU_VOICES: tuple[dict[str, str], ...] = (
    {"voice_id": "tongtong", "name": "彤彤（温暖女声）", "lang": "zh-CN", "gender": "female", "provider": "zhipu"},
    {"voice_id": "jam", "name": "嘉姆（清亮女声）", "lang": "zh-CN", "gender": "female", "provider": "zhipu"},
    {"voice_id": "xiaochen", "name": "小陈（自然男声）", "lang": "zh-CN", "gender": "male", "provider": "zhipu"},
    {"voice_id": "chuichui", "name": "锤锤（沉稳男声）", "lang": "zh-CN", "gender": "male", "provider": "zhipu"},
    {"voice_id": "kazi", "name": "卡兹（青年男声）", "lang": "zh-CN", "gender": "male", "provider": "zhipu"},
    {"voice_id": "luodo", "name": "洛多（磁性男声）", "lang": "zh-CN", "gender": "male", "provider": "zhipu"},
    {"voice_id": "douji", "name": "豆吉（轻快中性）", "lang": "zh-CN", "gender": "neutral", "provider": "zhipu"},
)
_ZHIPU_VOICE_IDS: frozenset[str] = frozenset(v["voice_id"] for v in ZHIPU_VOICES)
_STATIC_VOICE_GENDERS: dict[str, GenderHint] = {
    v["voice_id"]: v["gender"]  # type: ignore[misc]
    for v in (*EDGE_VOICES, *ZHIPU_VOICES)
    if v.get("gender") in ("female", "male", "neutral")
}
_STATIC_VOICE_AGE_GROUPS: dict[str, VoiceAgeGroup] = {
    "zh-CN-XiaoyiNeural": "young",
    "zh-TW-HsiaoChenNeural": "young",
    "zh-CN-YunxiNeural": "young",
    "zh-CN-YunxiaNeural": "young",
    "zh-CN-XiaoxiaoNeural": "middle_aged",
    "zh-TW-HsiaoYuNeural": "middle_aged",
    "zh-CN-YunjianNeural": "middle_aged",
    "zh-CN-YunyangNeural": "middle_aged",
    "zh-TW-YunJheNeural": "middle_aged",
    "tongtong": "young",
    "jam": "middle_aged",
    "xiaochen": "young",
    "kazi": "young",
    "chuichui": "middle_aged",
    "luodo": "middle_aged",
    "douji": "young",
}
_EDGE_ARCHETYPE_POOLS: dict[VoiceArchetype, list[str]] = {
    "old_male": ["zh-CN-YunjianNeural", "zh-CN-YunyangNeural", "zh-TW-YunJheNeural"],
    "old_female": ["zh-TW-HsiaoYuNeural", "zh-CN-XiaoxiaoNeural", "zh-TW-HsiaoChenNeural"],
    "middle_male": ["zh-CN-YunjianNeural", "zh-TW-YunJheNeural", "zh-CN-YunyangNeural", "zh-CN-YunxiNeural"],
    "middle_female": ["zh-CN-XiaoxiaoNeural", "zh-TW-HsiaoYuNeural", "zh-TW-HsiaoChenNeural"],
    "young_male": ["zh-CN-YunxiNeural", "zh-CN-YunxiaNeural", "zh-TW-YunJheNeural"],
    "young_female": ["zh-CN-XiaoxiaoNeural", "zh-TW-HsiaoChenNeural", "zh-TW-HsiaoYuNeural", "zh-CN-XiaoyiNeural"],
}
_ZHIPU_ARCHETYPE_POOLS: dict[VoiceArchetype, list[str]] = {
    "old_male": ["chuichui", "luodo"],
    "old_female": ["tongtong", "jam"],
    "middle_male": ["chuichui", "luodo", "xiaochen"],
    "middle_female": ["jam", "tongtong"],
    "young_male": ["xiaochen", "kazi"],
    "young_female": ["tongtong", "jam"],
}
_BREEZE_PREFERRED_ARCHETYPE_VOICES: dict[VoiceArchetype, tuple[str, ...]] = {
    "old_female": (
        "voc_v3gem9vgcu27",  # 岁月留声机：标准普通话、细碎轻柔带岁月感与克制颤音
        "voc_bep9kqd3enwb",  # 旷野守望者：标准普通话、厚实沉稳磁性女中低音
        "voc_rp4d97swre6u",  # 暖心医护向导：标准普通话、清亮亲和稳重
        "voc_7b3r8k2tdmjs",  # 晨曦领唱人：标准普通话、圆润亲和耐心
    ),
    "middle_female": (
        "voc_rp4d97swre6u",  # 暖心医护向导：标准普通话、亲和清晰
        "voc_88a7brnfb4tb",  # 敏之组长：标准普通话、知性干练
        "voc_4sbruew3tg84",  # 律政辩护者：标准普通话、清亮理智
        "voc_arfcjgb3qc92",  # 清风引路人：标准普通话、职场知性
        "voc_7b3r8k2tdmjs",  # 晨曦领唱人：标准普通话、圆润亲和
        "voc_v3gem9vgcu27",  # 岁月留声机：标准普通话、温润沉静
    ),
    "young_female": (
        "voc_p36dbdewwvae",  # 邻家暖心：亲切自然、语气松弛富有生活气息
        "voc_enjt9va5bdr5",  # 率真生活家：自然生活化、充满真实人间烟火气
        "voc_wkzpcy2xxwch",  # 寒蝉余音：现代都市广播剧、细腻自然中低音
        "voc_6m5afwkrttwr",  # 海边寄信人：清亮自然语调起伏、青春感
        "voc_rkwasr46ty2k",  # 雨夜知己：柔和舒缓、停顿自然
        "voc_qeqmd4f7e5mh",  # 幽谷医者：温婉柔和、自然有层次
        "voc_kwje43kewnst",  # 傲气学姐：明亮清晰、自信自然
        "voc_4fcdc882gyps",  # 冷面铁捕：中低音扎实利落、自然有质感
    ),
}
_DISFAVORED_MALE_VOICE_IDS: frozenset[str] = frozenset(
    {
        "voc_gqbgz3s6g9z7",  # 荒漠信使 - 西北口音
        "voc_zgudh3ddrwvj",  # 乡土医者 - 乡土口音
        "voc_nk4jvcz7ryw3",  # 严师古墨 - 戏曲念白腔
        "voc_xj739jp9htm8",  # 墨林说书人 - 戏曲念白腔
    }
)
_ACCENTED_VOICE_RE = re.compile(
    r"(?:东北|陕西|西北|四川|川渝|粤语|广东|河南|山东|湖南|湖北|闽南|吴语|京腔|京味|北京话|天津|上海话|乡土|方言|地方口音|口音|戏曲念白|外语腔)",
    re.IGNORECASE,
)
_BREEZE_DISFAVORED_VOICE_IDS: frozenset[str] = frozenset(
    {
        "zh-CN-liaoning-XiaobeiNeural",  # 东北口音
        "zh-CN-shaanxi-XiaoniNeural",   # 陕西口音
        "voc_d7fhsuhdaptx",  # 大肥鱼（破晓版）- 动画童声
        "voc_rn489h83rcvs",  # 大肥鱼（偶像版）- 虚拟偶像电子感
        "voc_8yud7hz7c9q2",  # 大肥鱼（迷糊版）- 少女奶气
        "voc_u3nxkd5578wc",  # 大肥鱼（机灵版）- 少女甜软
        "voc_rh6e8hdbraz6",  # 哈基米娘 - 猫娘
        "voc_b86bfwct4cjn",  # 香农小姐 - 清冷合成感
        "voc_rc894j8q2auu",  # 知绘小姐 - 早期合成感
        "voc_jgkfvjryu84b",  # 清雅引路人 - 智能客服/虚拟助手
        "voc_5cemd59kz4cz",  # 冰下弦音 - 空灵回响电子感
        "voc_gwm7kudgccrq",  # 静心向导 - 冥想助眠气声
        "voc_88m33quvddn7",  # 静雨引导者 - 冥想助眠
        "voc_g7u6amptef56",  # 柔光疗愈师 - 冥想气声
        "voc_s39b3dxx49cu",  # 入梦引路人 - 助眠电台
        "voc_489858zqxwvx",  # 晨曦引者 - 冥想助眠
        "voc_uejhdugavcdu",  # 灵动雨珠 - 动画玻璃童声
        "voc_kcb2gbgwh6xw",  # 干练安全官 - AI 客服配音
        "voc_522jzr944zs4",  # 古木假面 - 诡异非人
        "voc_58h2py5d6hn6",  # 暮光守望者 - 史诗/译制腔老者女
        "voc_nxgv55wsyysv",  # 荒原吟游者 - 奇幻史诗腔老者女
        "voc_3yswmr2mgy45",  # 市井辣老板娘 - 民俗泼辣方言感
        *_DISFAVORED_MALE_VOICE_IDS,
    }
)

_VOICE_CATALOG_CACHE: dict[tuple[str, str], tuple[float, list[dict[str, Any]]]] = {}
_CATALOG_TTL_SECONDS = 600.0


class TTSNotConfiguredError(RuntimeError):
    """未开启 TTS 或缺少可用的云端 TTS 密钥。"""


def extract_stage_cues(raw_text: str | None) -> list[str]:
    """提取台词中所有【动作/神态】标注文本（去重保序），用于驱动语音表情提示词。"""
    cues: list[str] = []
    seen: set[str] = set()
    for match in _STAGE_CUE_RE.findall(str(raw_text or "")):
        cleaned = re.sub(r"\s+", " ", str(match or "")).strip(" \t\n\r，,、。")
        if cleaned and cleaned not in seen:
            seen.add(cleaned)
            cues.append(cleaned)
    return cues


def extract_spoken_dialogue_text(raw_text: str | None) -> str:
    """剥离所有【动作/神态】标注与前导连接符号，并对门牌号做逐位中文读法归一化，仅保留真正需要朗读的台词内容。"""
    text = _STAGE_CUE_RE.sub(" ", str(raw_text or ""))
    text = re.sub(r"\s+", " ", text).strip()
    text = _LEADING_PUNCT_RE.sub("", text).strip()
    if not text or not _HAS_SPEECH_CHARS_RE.search(text):
        return ""
    return normalize_spoken_doorplate_numbers(text)


def _extract_numeric_age(raw_age: str | None, fallback_text: str = "") -> int | None:
    """从显式年龄或描述文本中提取数字年龄（1~120）；支持区间如 `20-24岁`。"""
    raw = str(raw_age or "").strip()
    if raw:
        range_match = re.search(r"(\d{1,3})\s*[-~～到至]\s*(\d{1,3})", raw)
        if range_match:
            low, high = int(range_match.group(1)), int(range_match.group(2))
            if 1 <= low <= high <= 120:
                return (low + high) // 2
        if raw.isdigit():
            years = int(raw)
            if 1 <= years <= 120:
                return years
        explicit_match = re.search(r"(\d{1,3})\s*岁?", raw)
        if explicit_match and any(ch.isdigit() for ch in raw):
            years = int(explicit_match.group(1))
            if 1 <= years <= 120:
                return years

    if fallback_text:
        age_match = re.search(r"(\d{1,3})\s*岁", fallback_text)
        if age_match:
            years = int(age_match.group(1))
            if 1 <= years <= 120:
                return years
    return None


def _normalize_age_bucket(raw_age: str | None, fallback_text: str = "") -> str:
    raw = (raw_age or "").strip().lower()
    if raw in {"child", "young", "middle_aged", "old"}:
        return raw

    # 显式数字年龄最优先（例如 "68岁"、"68"、"10岁"），避免被职业称谓如"教授"拉偏到中年
    years = _extract_numeric_age(raw_age, fallback_text)
    if years is not None:
        if 1 <= years <= 12:
            return "child"
        if 13 <= years < 35:
            return "young"
        if 35 <= years < 60:
            return "middle_aged"
        if 60 <= years <= 120:
            return "old"

    text = f"{raw_age or ''} {fallback_text}".strip()
    if not text:
        return ""
    if re.search(r"(?:儿童|小孩|幼童|孩童|男童|女童|小学生|幼儿园|稚嫩|奶声|十岁以内|几岁)", text):
        return "child"
    if re.search(
        r"(?:老年|老人|年迈|年长|长者|老者|老先生|老太太|老奶奶|老爷爷|老婆婆|老头|老翁|奶奶|爷爷|外婆|外公|姥姥|姥爷|大爷|大妈|退休|白发|银发|花白|满头白发|白胡子|皱纹|拐杖|耄耋|古稀|花甲|六旬|七旬|八旬|六十|七十|八十|九十)",
        text,
    ):
        return "old"
    if re.search(
        r"(?:中年|大叔|阿姨|叔叔|伯伯|婶婶|舅舅|姑姑|父亲|母亲|爸爸|妈妈|老板|主管|总监|主任|馆长|导师|教授|院长|资深|老练|四十|五十|四旬|五旬|半百|鬓角微白|沧桑)",
        text,
    ):
        return "middle_aged"
    if re.search(
        r"(?:青年|年轻|少女|少年|高中生|初中生|大学生|研究生|博士生|毕业生|实习生|学姐|学长|学妹|学弟|同桌|室友|校服|双马尾|青春|二十|廿|十几岁|十几)",
        text,
    ):
        return "young"
    return ""


def resolve_voice_age_group(
    age: str | None = None,
    *,
    persona: dict[str, Any] | None = None,
    default: VoiceAgeGroup = "young",
) -> VoiceAgeGroup:
    """将角色年龄收敛为 3 档：60+ 才允许 old，35~59 为 middle_aged，<35 或未知默认 young。"""
    p = persona or {}
    raw_age = (age or str(p.get("age") or p.get("age_range") or "")).strip()
    self_text = _persona_self_text(p)

    # 硬阈值：只要存在明确数字年龄，< 60 绝不允许进入 old，哪怕文本里含“白发/退休”
    years = _extract_numeric_age(raw_age, self_text)
    if years is not None:
        if years >= 60:
            return "old"
        if years >= 35:
            return "middle_aged"
        return "young"

    bucket = _normalize_age_bucket(raw_age, self_text)
    if bucket == "old":
        return "old"
    if bucket == "middle_aged":
        return "middle_aged"
    if bucket in ("young", "child"):
        return "young"
    return default


def classify_voice_archetype(
    gender: str | None = None,
    age: str | None = None,
    *,
    persona: dict[str, Any] | None = None,
    voice_id: str | None = None,
) -> tuple[GenderHint, VoiceAgeGroup, VoiceArchetype | None]:
    """按「性别 × 年龄段」直接归类到 6 种固定音色原型之一。"""
    p = persona or {}
    target_gender = _infer_persona_gender(gender, p, voice_id)
    target_age = resolve_voice_age_group(age, persona=p, default="young")
    if target_gender == "neutral":
        return target_gender, target_age, None
    age_prefix = "old" if target_age == "old" else ("middle" if target_age == "middle_aged" else "young")
    archetype: VoiceArchetype = f"{age_prefix}_{target_gender}"  # type: ignore[assignment]
    return target_gender, target_age, archetype


def _infer_breeze_gender(raw_gender: str | None, name: str = "", description: str = "") -> GenderHint:
    if raw_gender:
        hint = normalize_gender_hint(raw_gender)
        if hint != "neutral":
            return hint
    combined = f"{name} {description}"
    has_female = bool(_FEMALE_GENDER_RE.search(combined))
    has_male = bool(_MALE_GENDER_RE.search(combined))
    if has_female and not has_male:
        return "female"
    if has_male and not has_female:
        return "male"
    return "neutral"


def _persona_self_text(persona: dict[str, Any] | None) -> str:
    """汇总描述角色自身年龄/性别/身份/外貌的特征文本（刻意排除可能含他人称谓的 relationships）。"""
    if not persona:
        return ""
    parts: list[str] = []
    for key in ("name", "gender", "age", "age_range", "identity", "identity_hint", "background", "user_description"):
        val = persona.get(key)
        if isinstance(val, str) and val.strip():
            parts.append(val.strip())
    for key in ("traits", "temperament", "features"):
        val = persona.get(key)
        if isinstance(val, list):
            parts.extend(str(x).strip() for x in val if str(x).strip())
        elif isinstance(val, str) and val.strip():
            parts.append(val.strip())
    return " ".join(parts)


def _extract_persona_age(persona: dict[str, Any] | None) -> tuple[str, str]:
    p = persona or {}
    raw_age = str(p.get("age") or p.get("age_range") or "").strip()
    self_text = _persona_self_text(p)
    age_bucket = _normalize_age_bucket(raw_age, self_text)
    if raw_age and len(raw_age) <= 8:
        return age_bucket, raw_age
    label_map = {
        "old": "老年",
        "middle_aged": "中年",
        "young": "青年",
        "child": "儿童",
    }
    return age_bucket, label_map.get(age_bucket, "")


def _infer_persona_gender(
    gender: str | None = None,
    persona: dict[str, Any] | None = None,
    voice_id: str | None = None,
) -> GenderHint:
    p = persona or {}
    explicit = normalize_gender_hint(gender or str(p.get("gender") or "") or None, voice_id)
    if explicit != "neutral":
        return explicit
    self_text = _persona_self_text(p)
    if not self_text:
        return "neutral"
    has_female = bool(_FEMALE_GENDER_RE.search(self_text))
    has_male = bool(_MALE_GENDER_RE.search(self_text))
    if has_female and not has_male:
        return "female"
    if has_male and not has_female:
        return "male"
    return "neutral"


def build_breeze_instructions(
    *,
    persona: dict[str, Any] | None = None,
    gender: str | None = None,
    stage_cues: list[str] | None = None,
    custom_instructions: str | None = None,
) -> str:
    """根据角色全量特征与动作神态，生成严格约束声龄与性别的 Breeze 中文表演提示词（<= 280 字）。"""
    if custom_instructions:
        cleaned = re.sub(r"\s+", " ", custom_instructions).strip()
        if cleaned:
            return cleaned[:280]

    p = persona or {}
    age_bucket, age_detail = _extract_persona_age(p)
    resolved_gender = _infer_persona_gender(gender, p)

    constraint_clause = ""
    detail_suffix = f"（{age_detail}）" if age_detail else ""
    if age_bucket == "old":
        if resolved_gender == "male":
            constraint_clause = (
                f"严格限定为老年男性声线{detail_suffix}，声音低沉略带苍老沙哑与岁月感，语速偏缓，绝不使用年轻或少年男声"
            )
        elif resolved_gender == "female":
            constraint_clause = (
                f"严格限定为老年女性声线{detail_suffix}，嗓音温厚略带岁月沧桑与沉稳气声，语速偏缓，绝不使用少女或年轻女声"
            )
        else:
            constraint_clause = (
                f"严格限定为老年声线{detail_suffix}，嗓音带明显岁月感与沉稳苍老质感，语速偏缓，绝不使用年轻或少年声线"
            )
    elif age_bucket == "middle_aged":
        if resolved_gender == "male":
            constraint_clause = f"严格限定为中年男性声线{detail_suffix}，音色成熟稳重有阅历感，绝不使用少年男声"
        elif resolved_gender == "female":
            constraint_clause = f"严格限定为中年女性声线{detail_suffix}，音色温润成熟知性，绝不使用幼嫩少女音"
        else:
            constraint_clause = f"严格限定为中年声线{detail_suffix}，音色成熟稳重，绝不使用少年少女音"
    elif age_bucket == "young":
        if resolved_gender == "male":
            constraint_clause = f"严格限定为青年男性声线{detail_suffix}，音色年轻清朗自然，不显老态"
        elif resolved_gender == "female":
            constraint_clause = f"严格限定为青年女性声线{detail_suffix}，音色清亮柔和年轻，不显老态"
        else:
            constraint_clause = f"严格限定为青年声线{detail_suffix}，音色年轻清朗自然，不显老态"
    elif age_bucket == "child":
        if resolved_gender == "male":
            constraint_clause = f"严格限定为儿童男童声线{detail_suffix}，音色稚嫩清脆、语调轻快，绝不使用成人低沉嗓音"
        elif resolved_gender == "female":
            constraint_clause = f"严格限定为儿童女童声线{detail_suffix}，音色稚嫩清脆、语调轻快，绝不使用成人低沉嗓音"
        else:
            constraint_clause = f"严格限定为儿童声线{detail_suffix}，音色稚嫩清脆、语调轻快，绝不使用成人低沉嗓音"
    elif resolved_gender == "female":
        constraint_clause = "严格限定为女性声线，音色清晰自然，绝不使用男声"
    elif resolved_gender == "male":
        constraint_clause = "严格限定为男性声线，音色清晰自然，绝不使用女声"

    identity = str(p.get("identity") or p.get("identity_hint") or "").strip()
    if identity.lower() in {"supporting", "protagonist", "配角", "主角"}:
        identity = ""

    raw_traits: list[str] = []
    for key in ("traits", "temperament"):
        val = p.get(key)
        if isinstance(val, list):
            raw_traits.extend(str(x).strip() for x in val if str(x).strip())
        elif isinstance(val, str) and val.strip():
            raw_traits.extend(seg.strip() for seg in re.split(r"[、,，/]+", val) if seg.strip())
    dedup_traits = list(dict.fromkeys(raw_traits))[:4]

    clauses: list[str] = []
    if constraint_clause:
        clauses.append(constraint_clause)
    if identity:
        clauses.append(f"身份：{identity}")

    if dedup_traits:
        clauses.append(f"性格{'、'.join(dedup_traits)}")
    else:
        user_desc = re.sub(r"\s+", " ", str(p.get("user_description") or p.get("background") or "")).strip()
        if user_desc:
            clauses.append(user_desc[:28])

    clean_cues = [c.strip() for c in (stage_cues or []) if c and c.strip()][:2]
    if clean_cues:
        cue_str = "，".join(clean_cues)[:44]
        clauses.append(f"当前说话时带有“{cue_str}”的状态与神情")

    clauses.append("自然口语化对白，吐字清晰贴合情境，不要播音腔")
    joined = "；".join(clauses)
    if len(joined) > 279:
        joined = joined[:279].rstrip("；，、 ")
    return joined + "。"


def _persona_text(persona: dict[str, Any] | None) -> str:
    if not persona:
        return ""
    parts: list[str] = [_persona_self_text(persona)]
    for key in ("role", "relationships"):
        val = persona.get(key)
        if isinstance(val, list):
            parts.extend(str(x).strip() for x in val if str(x).strip())
        elif isinstance(val, str) and val.strip():
            parts.append(val.strip())
    return " ".join(part for part in parts if part)


def _score_breeze_voice_for_persona(
    voice: dict[str, Any],
    *,
    persona: dict[str, Any] | None,
    target_gender: GenderHint,
) -> int:
    score = 0
    v_gender = str(voice.get("gender") or "neutral")
    if target_gender in ("female", "male"):
        if v_gender == target_gender:
            score += 6
        elif v_gender == "neutral":
            score += 1
        else:
            score -= 50

    ptext = _persona_text(persona)
    if not ptext:
        return score

    v_name = str(voice.get("name") or "")
    v_desc = str(voice.get("description") or "")
    v_text = f"{v_name} {v_desc}"
    if not _FANTASY_OR_VILLAIN_RE.search(ptext) and _NOVELTY_VOICE_RE.search(v_text):
        score -= 4

    p_age, _ = _extract_persona_age(persona)
    v_age = _normalize_age_bucket(str(voice.get("age") or ""), v_desc)
    if p_age and v_age:
        if p_age == v_age:
            score += 8
        elif {p_age, v_age} in ({"young", "middle_aged"}, {"middle_aged", "old"}, {"child", "young"}):
            score += 1
        else:
            # 严禁跨代龄混配（如老人用青年音，或幼童用中年/老年音）
            score -= 50

    v_tones = {str(t).strip().lower() for t in (voice.get("tone") or []) if str(t).strip()}
    desired_tones: set[str] = set()
    for keywords, tones in _PERSONA_TONE_RULES:
        if any(kw in ptext for kw in keywords):
            desired_tones.update(tones)
    if desired_tones and v_tones:
        score += 3 * len(desired_tones & v_tones)

    desc_hits = 0
    for token in set(re.findall(r"[\u4e00-\u9fff]{2}", _persona_self_text(persona))):
        if token in {"配角", "主角", "性别", "人物"}:
            continue
        if token in v_text:
            desc_hits += 1
    score += min(6, desc_hits * 2)
    return score


def normalize_gender_hint(gender: str | None = None, voice_id: str | None = None) -> GenderHint:
    """将角色性别描述或 `auto:female` / `auto:male` 令牌归一化为 female / male / neutral。"""
    vid = (voice_id or "").strip().lower()
    if vid == "auto:female":
        return "female"
    if vid == "auto:male":
        return "male"
    if vid == "auto:neutral":
        return "neutral"

    g = (gender or "").strip()
    if not g:
        return "neutral"
    lowered = g.lower()
    if lowered == "f" or _FEMALE_GENDER_RE.search(g):
        if lowered == "m":
            return "male"
        return "female"
    if lowered == "m" or _MALE_GENDER_RE.search(g):
        return "male"
    return "neutral"


def _deterministic_pick(pool: list[str], seed: str | None, fallback_seed: str) -> str:
    if not pool:
        return ""
    if not seed:
        return pool[0]
    digest = hashlib.sha256(f"{fallback_seed}:{seed}".encode("utf-8")).digest()
    idx = int.from_bytes(digest[:8], "big") % len(pool)
    return pool[idx]


class TTSService:
    """云端 TTS 统一适配层：Breeze Blue（有密钥时）/ edge-tts（默认免密钥）+ 智谱 GLM-TTS 可选 + 本地文件缓存。"""

    def __init__(
        self,
        *,
        enable_tts: bool | None = None,
        tts_provider: str | None = None,
        edge_default_female_voice: str | None = None,
        edge_default_male_voice: str | None = None,
        breeze_api_key: str | None = None,
        breeze_api_keys: str | Collection[str] | None = None,
        breeze_base_url: str | None = None,
        breeze_model: str | None = None,
        breeze_default_female_voice: str | None = None,
        breeze_default_male_voice: str | None = None,
        zhipu_api_key: str | None = None,
        zhipu_tts_url: str | None = None,
        zhipu_tts_model: str | None = None,
        timeout: float | None = None,
        cache_dir: Path | str | None = None,
    ) -> None:
        self.enable_tts = (
            enable_tts
            if enable_tts is not None
            else os.getenv("ENABLE_TTS", "true").strip().lower() not in ("0", "false", "no")
        )
        self.tts_provider = (
            tts_provider if tts_provider is not None else os.getenv("TTS_PROVIDER", "auto")
        ).strip().lower() or "auto"
        self.edge_default_female_voice = (
            edge_default_female_voice
            if edge_default_female_voice is not None
            else os.getenv("EDGE_TTS_DEFAULT_FEMALE_VOICE", "")
        ).strip()
        self.edge_default_male_voice = (
            edge_default_male_voice
            if edge_default_male_voice is not None
            else os.getenv("EDGE_TTS_DEFAULT_MALE_VOICE", "")
        ).strip()
        if breeze_api_key is None and breeze_api_keys is None:
            self.breeze_api_keys = _split_api_keys(
                [os.getenv("BREEZE_API_KEY", ""), os.getenv("BREEZE_API_KEYS", "")]
            )
        elif breeze_api_keys is None:
            self.breeze_api_keys = _split_api_keys(breeze_api_key)
        else:
            merged_breeze_keys = list(_split_api_keys(breeze_api_key)) + list(_split_api_keys(breeze_api_keys))
            self.breeze_api_keys = _split_api_keys(merged_breeze_keys)
        self.breeze_api_key = self.breeze_api_keys[0] if self.breeze_api_keys else ""
        self.breeze_base_url = (
            breeze_base_url if breeze_base_url is not None else os.getenv("BREEZE_BASE_URL", "https://api.breeze.blue/v1")
        ).strip().rstrip("/") or "https://api.breeze.blue/v1"
        self.breeze_model = (
            breeze_model if breeze_model is not None else os.getenv("BREEZE_MODEL", "")
        ).strip()
        self.breeze_default_female_voice = (
            breeze_default_female_voice
            if breeze_default_female_voice is not None
            else os.getenv("BREEZE_DEFAULT_FEMALE_VOICE", "")
        ).strip()
        self.breeze_default_male_voice = (
            breeze_default_male_voice
            if breeze_default_male_voice is not None
            else os.getenv("BREEZE_DEFAULT_MALE_VOICE", "")
        ).strip()
        self.zhipu_api_key = (
            zhipu_api_key if zhipu_api_key is not None else os.getenv("ZHIPU_API_KEY", "")
        ).strip()
        self.zhipu_tts_url = (
            zhipu_tts_url
            if zhipu_tts_url is not None
            else os.getenv("ZHIPU_TTS_URL", "https://open.bigmodel.cn/api/paas/v4/audio/speech")
        ).strip() or "https://open.bigmodel.cn/api/paas/v4/audio/speech"
        self.zhipu_tts_model = (
            zhipu_tts_model if zhipu_tts_model is not None else os.getenv("ZHIPU_TTS_MODEL", "glm-tts")
        ).strip() or "glm-tts"
        self.timeout = (
            timeout if timeout is not None else float(os.getenv("TTS_TIMEOUT_SECONDS", "30") or "30")
        )
        default_cache = ASSETS_CACHE_DIR / "tts"
        self.cache_dir = Path(cache_dir) if cache_dir is not None else default_cache

    @property
    def active_provider(self) -> TTSProviderKind:
        if not self.enable_tts:
            return "none"
        if self.tts_provider == "edge":
            return "edge"
        if self.tts_provider == "breeze":
            return "breeze" if self.breeze_api_key else "none"
        if self.tts_provider == "zhipu":
            return "zhipu" if self.zhipu_api_key else "none"
        if self.breeze_api_key:
            return "breeze"
        return "edge"

    def _ordered_breeze_keys(self) -> list[str]:
        """按健康状态与轮询游标排列 Breeze API Key：健康 Key 轮询均衡，冷却中 Key 置后兜底。"""
        global _BREEZE_KEY_CURSOR
        keys = list(self.breeze_api_keys)
        if not keys:
            return []
        now = time.monotonic()
        healthy = [k for k in keys if _BREEZE_KEY_COOLDOWNS.get(k, 0.0) <= now]
        cooling = sorted(
            (k for k in keys if _BREEZE_KEY_COOLDOWNS.get(k, 0.0) > now),
            key=lambda k: _BREEZE_KEY_COOLDOWNS.get(k, 0.0),
        )
        if healthy:
            start = _BREEZE_KEY_CURSOR % len(healthy)
            _BREEZE_KEY_CURSOR += 1
            healthy = healthy[start:] + healthy[:start]
        return healthy + cooling

    @property
    def is_enabled(self) -> bool:
        return self.active_provider != "none"

    def get_cached_voices(self) -> list[dict[str, Any]]:
        """非阻塞获取当前 provider 的已知/缓存音色列表。"""
        provider = self.active_provider
        if provider == "none":
            return []
        if provider == "edge":
            return [dict(item) for item in EDGE_VOICES]
        if provider == "zhipu":
            return [dict(item) for item in ZHIPU_VOICES]
        cache_key = (self.breeze_base_url, self.breeze_api_keys)
        cached = _VOICE_CATALOG_CACHE.get(cache_key)
        if cached and cached[1]:
            return [dict(item) for item in cached[1]]
        return []

    async def fetch_voices_safe(self) -> list[dict[str, Any]]:
        """安全获取可用音色目录；请求异常时回退本地缓存，绝不阻断剧情流程。"""
        if not self.is_enabled:
            return []
        try:
            voices = await self.list_voices()
            if voices:
                return voices
        except Exception as exc:  # noqa: BLE001
            logger.debug("拉取 TTS 音色目录失败，改用缓存: %s", exc)
        return self.get_cached_voices()

    def get_voice_gender(
        self,
        voice_id: str | None,
        *,
        voices: list[dict[str, Any]] | None = None,
    ) -> GenderHint | None:
        """查询具体 voice_id 的已知声线性别。"""
        vid = (voice_id or "").strip()
        if not vid:
            return None
        static_g = _STATIC_VOICE_GENDERS.get(vid)
        if static_g in ("female", "male", "neutral"):
            return static_g
        for catalog in (voices, self.get_cached_voices()):
            if not catalog:
                continue
            for item in catalog:
                if str(item.get("voice_id") or "").strip() == vid:
                    g = item.get("gender")
                    if g in ("female", "male", "neutral"):
                        return g
        return None

    def get_voice_age_group(
        self,
        voice_id: str | None,
        *,
        voices: list[dict[str, Any]] | None = None,
    ) -> VoiceAgeGroup | None:
        """查询具体 voice_id 所属年龄段（old / middle_aged / young）。"""
        vid = (voice_id or "").strip()
        if not vid:
            return None
        for catalog in (voices, self.get_cached_voices()):
            if not catalog:
                continue
            for item in catalog:
                if str(item.get("voice_id") or "").strip() == vid:
                    desc = str(item.get("description") or "")
                    bucket = _normalize_age_bucket(str(item.get("age") or ""), desc)
                    if bucket == "old":
                        return "old"
                    if bucket == "middle_aged":
                        return "middle_aged"
                    if bucket in ("young", "child"):
                        return "young"
        return _STATIC_VOICE_AGE_GROUPS.get(vid)

    def is_voice_compatible(
        self,
        voice_id: str | None,
        *,
        provider_override: TTSProviderKind | None = None,
        voices: list[dict[str, Any]] | None = None,
    ) -> bool:
        """校验 voice_id 是否为当前 provider 可用的具体音色（排除 auto:* / browser:* 与跨 provider ID）。"""
        vid = (voice_id or "").strip()
        if not vid or vid.startswith(("auto", "browser:")):
            return False
        provider = provider_override or self.active_provider
        if provider == "none":
            return False
        if provider == "edge":
            return (vid in _EDGE_VOICE_IDS or vid.endswith("Neural")) and not self.is_disfavored_voice(vid)
        if provider == "zhipu":
            return vid in _ZHIPU_VOICE_IDS
        if vid in _EDGE_VOICE_IDS or vid.endswith("Neural") or vid in _ZHIPU_VOICE_IDS:
            return False
        catalog = voices if voices is not None else self.get_cached_voices()
        if catalog:
            known_ids = {str(v.get("voice_id") or "").strip() for v in catalog if v.get("voice_id")}
            if known_ids:
                return vid in known_ids
        return True

    def is_disfavored_voice(self, voice_id: str | None) -> bool:
        """判断音色是否属于偏机械/电子/虚拟偶像/助眠客服等需被自然人声替代的条目。"""
        return (voice_id or "").strip() in _BREEZE_DISFAVORED_VOICE_IDS

    async def list_voices(self) -> list[dict[str, Any]]:
        provider = self.active_provider
        if provider == "none":
            return []
        if provider == "edge":
            return [dict(item) for item in EDGE_VOICES]
        if provider == "zhipu":
            return [dict(item) for item in ZHIPU_VOICES]

        cache_key = (self.breeze_base_url, self.breeze_api_keys)
        cached = _VOICE_CATALOG_CACHE.get(cache_key)
        if cached and (time.monotonic() - cached[0]) < _CATALOG_TTL_SECONDS:
            return [dict(item) for item in cached[1]]

        voices = await self._fetch_breeze_voices()
        if voices:
            _VOICE_CATALOG_CACHE[cache_key] = (time.monotonic(), voices)
        return [dict(item) for item in voices]

    async def _fetch_breeze_voices(self) -> list[dict[str, Any]]:
        url = f"{self.breeze_base_url}/voices"
        keys = self._ordered_breeze_keys()
        if not keys:
            return []
        raw_items: Any = []
        last_exc: Exception | None = None
        for idx, api_key in enumerate(keys):
            headers = {"xi-api-key": api_key}
            try:
                async with _borrow_httpx_client(self.timeout) as client:
                    resp = await client.get(
                        url,
                        headers=headers,
                        params={"language_code": "zh", "accent_mode": "unmarked", "page_size": 100},
                    )
                    if resp.status_code != 200:
                        resp.raise_for_status()
                    raw_items = self._extract_breeze_voice_items(resp.json())
                    if not raw_items:
                        resp = await client.get(
                            url,
                            headers=headers,
                            params={"language_code": "zh", "page_size": 100},
                        )
                        if resp.status_code != 200:
                            resp.raise_for_status()
                        raw_items = self._extract_breeze_voice_items(resp.json())
                _BREEZE_KEY_COOLDOWNS.pop(api_key, None)
                last_exc = None
                break
            except Exception as exc:
                last_exc = exc
                cooldown = _breeze_retry_cooldown(exc)
                if cooldown > 0 and idx + 1 < len(keys):
                    _mark_breeze_key_cooldown(api_key, cooldown)
                    logger.warning("Breeze 拉取音色目录 Key #%d 异常 (%s)，切换下一 Key 重试", idx + 1, exc)
                    continue
                raise
        if last_exc is not None:
            raise last_exc

        out: list[dict[str, Any]] = []
        for item in raw_items:
            if not isinstance(item, dict):
                continue
            vid = str(item.get("voice_id") or item.get("id") or "").strip()
            if not vid:
                continue
            name = str(item.get("name") or vid).strip()
            description = str(item.get("description") or "").strip()
            raw_tones = item.get("tone")
            tones = (
                [str(t).strip().lower() for t in raw_tones if str(t).strip()]
                if isinstance(raw_tones, list)
                else []
            )
            out.append(
                {
                    "voice_id": vid,
                    "name": name,
                    "lang": "zh-CN",
                    "gender": _infer_breeze_gender(item.get("gender"), name, description),
                    "age": _normalize_age_bucket(item.get("age"), description),
                    "tone": tones,
                    "description": description,
                    "provider": "breeze",
                }
            )
        return out

    @staticmethod
    def _extract_breeze_voice_items(payload: Any) -> list[Any]:
        if isinstance(payload, list):
            return payload
        if isinstance(payload, dict):
            voices = payload.get("voices")
            if isinstance(voices, list):
                return voices
            data = payload.get("data")
            if isinstance(data, list):
                return data
        return []

    def resolve_voice_id(
        self,
        requested_voice_id: str | None,
        *,
        gender: str | None = None,
        age: str | None = None,
        character_id: str | None = None,
        voices: list[dict[str, Any]] | None = None,
        persona: dict[str, Any] | None = None,
        provider_override: TTSProviderKind | None = None,
        exclude_voice_ids: Collection[str] | None = None,
    ) -> str:
        req = (requested_voice_id or "").strip()
        target_gender, target_age_group, archetype = classify_voice_archetype(
            gender,
            age,
            persona=persona,
            voice_id=req,
        )
        provider = provider_override or self.active_provider
        excluded = {str(v).strip() for v in (exclude_voice_ids or ()) if str(v).strip()}

        def _prefer_unused(pool: list[str]) -> list[str]:
            if not excluded:
                return pool
            unused = [v for v in pool if v not in excluded]
            return unused or pool

        if provider == "edge":
            req_is_disfavored = self.is_disfavored_voice(req)
            if req_is_disfavored and target_gender == "neutral":
                target_gender = "male" if req in _DISFAVORED_MALE_VOICE_IDS else "female"
                age_prefix = "old" if target_age_group == "old" else ("middle" if target_age_group == "middle_aged" else "young")
                archetype = f"{age_prefix}_{target_gender}"  # type: ignore[assignment]
            if req and not req_is_disfavored and (req in _EDGE_VOICE_IDS or req.endswith("Neural")):
                return req
            if target_gender == "female":
                if (
                    self.edge_default_female_voice
                    and not self.is_disfavored_voice(self.edge_default_female_voice)
                    and not character_id
                    and not (age or (persona or {}).get("age") or (persona or {}).get("age_range"))
                    and self.edge_default_female_voice not in excluded
                ):
                    return self.edge_default_female_voice
                all_female = [
                    "zh-CN-XiaoxiaoNeural",
                    "zh-TW-HsiaoChenNeural",
                    "zh-TW-HsiaoYuNeural",
                    "zh-CN-XiaoyiNeural",
                ]
                arch_pool = _EDGE_ARCHETYPE_POOLS.get(archetype, all_female) if archetype else all_female
                unused_arch = [v for v in arch_pool if v not in excluded] if excluded else arch_pool
                pool = unused_arch or _prefer_unused(all_female)
            elif target_gender == "male":
                if (
                    self.edge_default_male_voice
                    and not self.is_disfavored_voice(self.edge_default_male_voice)
                    and not character_id
                    and not (age or (persona or {}).get("age") or (persona or {}).get("age_range"))
                    and self.edge_default_male_voice not in excluded
                ):
                    return self.edge_default_male_voice
                all_male = [
                    "zh-CN-YunxiNeural",
                    "zh-CN-YunjianNeural",
                    "zh-TW-YunJheNeural",
                    "zh-CN-YunyangNeural",
                    "zh-CN-YunxiaNeural",
                ]
                arch_pool = _EDGE_ARCHETYPE_POOLS.get(archetype, all_male) if archetype else all_male
                unused_arch = [v for v in arch_pool if v not in excluded] if excluded else arch_pool
                pool = unused_arch or _prefer_unused(all_male)
            else:
                pool = _prefer_unused([
                    "zh-CN-XiaoxiaoNeural",
                    "zh-CN-YunxiNeural",
                    "zh-TW-HsiaoChenNeural",
                    "zh-CN-YunjianNeural",
                ])
            return _deterministic_pick(pool, character_id, archetype or target_gender)

        if provider == "breeze":
            req_is_disfavored = self.is_disfavored_voice(req)
            if req_is_disfavored and target_gender == "neutral":
                target_gender = "male" if req in _DISFAVORED_MALE_VOICE_IDS else "female"
                age_prefix = "old" if target_age_group == "old" else ("middle" if target_age_group == "middle_aged" else "young")
                archetype = f"{age_prefix}_{target_gender}"  # type: ignore[assignment]
            if (
                req
                and not req_is_disfavored
                and not req.startswith(("browser:", "auto"))
                and req not in _EDGE_VOICE_IDS
                and not req.endswith("Neural")
                and req not in _ZHIPU_VOICE_IDS
            ):
                return req
            has_age_hint = bool((age or "").strip() or (persona or {}).get("age") or (persona or {}).get("age_range"))
            if (
                target_gender == "female"
                and self.breeze_default_female_voice
                and not self.is_disfavored_voice(self.breeze_default_female_voice)
                and not character_id
                and not persona
                and not has_age_hint
                and self.breeze_default_female_voice not in excluded
            ):
                return self.breeze_default_female_voice
            if (
                target_gender == "male"
                and self.breeze_default_male_voice
                and not character_id
                and not persona
                and not has_age_hint
                and self.breeze_default_male_voice not in excluded
            ):
                return self.breeze_default_male_voice

            catalog = voices or []
            gender_pool = [v for v in catalog if v.get("gender") == target_gender and v.get("voice_id")]
            if not gender_pool:
                if (
                    target_gender == "female"
                    and self.breeze_default_female_voice
                    and not self.is_disfavored_voice(self.breeze_default_female_voice)
                    and self.breeze_default_female_voice not in excluded
                ):
                    return self.breeze_default_female_voice
                if target_gender == "male" and self.breeze_default_male_voice and self.breeze_default_male_voice not in excluded:
                    return self.breeze_default_male_voice
                gender_pool = [v for v in catalog if v.get("voice_id")]
            if gender_pool:
                preferred_order = _BREEZE_PREFERRED_ARCHETYPE_VOICES.get(archetype) if archetype else None
                if preferred_order:
                    gender_ids = {str(v.get("voice_id") or "").strip() for v in gender_pool}
                    available_preferred = [vid for vid in preferred_order if vid in gender_ids]
                    if available_preferred:
                        preferred_unused = [vid for vid in available_preferred if vid not in excluded]
                        if preferred_unused:
                            return _deterministic_pick(preferred_unused, character_id, archetype or target_gender)

                def _voice_age_group(item: dict[str, Any]) -> VoiceAgeGroup:
                    desc = str(item.get("description") or "")
                    b = _normalize_age_bucket(str(item.get("age") or ""), desc)
                    if b == "old":
                        return "old"
                    if b == "middle_aged":
                        return "middle_aged"
                    return "young"

                def _is_novelty(item: dict[str, Any]) -> bool:
                    return bool(_NOVELTY_VOICE_RE.search(f"{item.get('name') or ''} {item.get('description') or ''}"))

                def _is_accented(item: dict[str, Any]) -> bool:
                    return bool(_ACCENTED_VOICE_RE.search(f"{item.get('name') or ''} {item.get('description') or ''}"))

                non_disfavored_pool = [
                    v
                    for v in gender_pool
                    if not self.is_disfavored_voice(str(v.get("voice_id") or "")) and not _is_accented(v)
                ]
                candidate_gender_pool = non_disfavored_pool or gender_pool
                if target_age_group != "old":
                    non_child_pool = [
                        v for v in candidate_gender_pool if str(v.get("age") or "").strip().lower() != "child"
                    ]
                    if non_child_pool:
                        candidate_gender_pool = non_child_pool

                normal_pool = [v for v in candidate_gender_pool if not _is_novelty(v)]
                base_pool = normal_pool or candidate_gender_pool

                if target_age_group == "old":
                    bucket_order: tuple[VoiceAgeGroup, ...] = ("old", "middle_aged", "young")
                    strict_allow_old = True
                elif target_age_group == "middle_aged":
                    bucket_order = ("middle_aged", "young")
                    strict_allow_old = False
                else:
                    bucket_order = ("young", "middle_aged")
                    strict_allow_old = False

                chosen_ids: list[str] = []
                # 先从未占用的常规真人声线里按六类优先级直选
                for bucket in bucket_order:
                    matched = [
                        str(v["voice_id"])
                        for v in base_pool
                        if _voice_age_group(v) == bucket and str(v["voice_id"]) not in excluded
                    ]
                    if matched:
                        chosen_ids = matched
                        break

                # 若常规声线全被占用且未找到未占用项，先检查目标性别全集里不含老者限制的同龄/次级可用项
                if not chosen_ids:
                    for bucket in bucket_order:
                        matched = [
                            str(v["voice_id"])
                            for v in base_pool
                            if _voice_age_group(v) == bucket
                        ]
                        if matched:
                            chosen_ids = matched
                            break

                # 若常规池里没有任何符合非老者限制的声线（例如测试夹具只给了老者或新奇声线），依次从 gender_pool 过滤非老者；
                # 严禁 <60 岁或未知年龄跨入 old 音色，除非整个同性别目录全都是 old
                if not chosen_ids and not strict_allow_old:
                    non_old_unused = [
                        str(v["voice_id"])
                        for v in gender_pool
                        if _voice_age_group(v) != "old" and str(v["voice_id"]) not in excluded
                    ]
                    non_old_all = [str(v["voice_id"]) for v in gender_pool if _voice_age_group(v) != "old"]
                    chosen_ids = non_old_unused or non_old_all

                if not chosen_ids:
                    unused_all = [str(v["voice_id"]) for v in base_pool if str(v["voice_id"]) not in excluded]
                    chosen_ids = unused_all or [str(v["voice_id"]) for v in base_pool]

                return _deterministic_pick(chosen_ids, character_id, archetype or target_gender)
            raise RuntimeError("BREEZE_NO_VOICE_AVAILABLE")

        if req and req in _ZHIPU_VOICE_IDS:
            return req

        if target_gender == "female":
            all_female = ["tongtong", "jam"]
            arch_pool = _ZHIPU_ARCHETYPE_POOLS.get(archetype, all_female) if archetype else all_female
            unused_arch = [v for v in arch_pool if v not in excluded] if excluded else arch_pool
            pool = unused_arch or _prefer_unused(all_female)
        elif target_gender == "male":
            all_male = ["xiaochen", "chuichui", "kazi", "luodo"]
            arch_pool = _ZHIPU_ARCHETYPE_POOLS.get(archetype, all_male) if archetype else all_male
            unused_arch = [v for v in arch_pool if v not in excluded] if excluded else arch_pool
            pool = unused_arch or _prefer_unused(all_male)
        else:
            pool = _prefer_unused(["tongtong", "xiaochen", "douji"])
        return _deterministic_pick(pool, character_id, archetype or target_gender)

    async def synthesize(
        self,
        raw_text: str,
        *,
        voice_id: str | None = None,
        gender: str | None = None,
        age: str | None = None,
        character_id: str | None = None,
        speed: float = 1.0,
        persona: dict[str, Any] | None = None,
        instructions: str | None = None,
        stage_cue: str | None = None,
        is_disconnected: Callable[[], Awaitable[bool]] | None = None,
        low_priority: bool = False,
    ) -> tuple[bytes, str] | None:
        spoken = extract_spoken_dialogue_text(raw_text)
        if not spoken:
            return None

        if is_disconnected is not None and await is_disconnected():
            return None

        provider = self.active_provider
        if provider == "none":
            raise TTSNotConfiguredError("TTS provider not configured")

        try:
            clamped_speed = round(min(2.0, max(0.5, float(speed or 1.0))), 2)
        except (TypeError, ValueError):
            clamped_speed = 1.0

        req = (voice_id or "").strip()
        needs_resolution = (
            not req
            or req.startswith("browser:")
            or req.startswith("auto")
            or self.is_disfavored_voice(req)
        )

        if provider == "breeze":
            try:
                voices = await self.list_voices() if needs_resolution else None
                target_voice = self.resolve_voice_id(
                    voice_id,
                    gender=gender,
                    age=age,
                    character_id=character_id,
                    voices=voices,
                    persona=persona,
                    provider_override="breeze",
                )
                digest = hashlib.sha256(
                    f"breeze:{target_voice}:{clamped_speed:.2f}:{spoken}".encode("utf-8")
                ).hexdigest()
                self.cache_dir.mkdir(parents=True, exist_ok=True)
                cache_path = self.cache_dir / f"{digest}.mp3"
                if cache_path.exists() and cache_path.stat().st_size > 0:
                    return cache_path.read_bytes(), "audio/mpeg"

                audio_bytes = await self._call_breeze_synthesize(
                    spoken,
                    target_voice,
                    speed=clamped_speed,
                    is_disconnected=is_disconnected,
                    low_priority=low_priority,
                )
                if not audio_bytes and is_disconnected is not None and await is_disconnected():
                    return None
                if is_disconnected is not None and await is_disconnected():
                    return None
                tmp_path = self.cache_dir / f"{digest}.mp3.tmp.{os.getpid()}"
                tmp_path.write_bytes(audio_bytes)
                os.replace(tmp_path, cache_path)
                return audio_bytes, "audio/mpeg"
            except Exception as exc:
                if is_disconnected is not None and await is_disconnected():
                    return None
                if self.tts_provider != "auto":
                    raise
                logger.warning("Breeze TTS 合成失败，自动平滑降级为 edge-tts：%s", exc)
                provider = "edge"

        target_voice = self.resolve_voice_id(
            voice_id,
            gender=gender,
            age=age,
            character_id=character_id,
            voices=None,
            persona=persona,
            provider_override=provider,
        )

        ext, media_type = ("mp3", "audio/mpeg") if provider == "edge" else ("wav", "audio/wav")
        digest = hashlib.sha256(
            f"{provider}:{target_voice}:{clamped_speed:.2f}:{spoken}".encode("utf-8")
        ).hexdigest()
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        cache_path = self.cache_dir / f"{digest}.{ext}"
        if cache_path.exists() and cache_path.stat().st_size > 0:
            return cache_path.read_bytes(), media_type

        if provider == "edge":
            audio_bytes = await self._call_edge_synthesize(spoken, target_voice, clamped_speed)
        else:
            audio_bytes = await self._call_zhipu_synthesize(spoken, target_voice, clamped_speed)

        tmp_path = self.cache_dir / f"{digest}.{ext}.tmp.{os.getpid()}"
        tmp_path.write_bytes(audio_bytes)
        os.replace(tmp_path, cache_path)
        return audio_bytes, media_type

    async def _call_edge_synthesize(self, spoken: str, voice_id: str, speed: float) -> bytes:
        try:
            import edge_tts
        except ImportError as exc:
            raise RuntimeError("EDGE_TTS_NOT_INSTALLED") from exc

        rate_pct = max(-50, min(100, round((speed - 1.0) * 100)))
        rate_str = f"{rate_pct:+d}%"

        async def _collect() -> bytes:
            comm = edge_tts.Communicate(text=spoken, voice=voice_id, rate=rate_str)
            chunks: list[bytes] = []
            async for chunk in comm.stream():
                if isinstance(chunk, dict) and chunk.get("type") == "audio":
                    data = chunk.get("data")
                    if data:
                        chunks.append(bytes(data))
            return b"".join(chunks)

        audio_bytes = await asyncio.wait_for(_collect(), timeout=self.timeout)
        if not audio_bytes:
            raise RuntimeError("EDGE_TTS_EMPTY_AUDIO")
        return audio_bytes

    async def _call_breeze_synthesize(
        self,
        spoken: str,
        voice_id: str,
        *,
        speed: float = 1.0,
        instructions: str = "",
        is_disconnected: Callable[[], Awaitable[bool]] | None = None,
        low_priority: bool = False,
    ) -> bytes:
        url = f"{self.breeze_base_url}/text-to-speech/{voice_id}"
        payload = self._build_breeze_payload(spoken, speed=speed)
        keys = self._ordered_breeze_keys()
        if not keys:
            raise TTSNotConfiguredError("Breeze API key not configured")

        last_exc: Exception | None = None
        for idx, api_key in enumerate(keys):
            headers = {
                "xi-api-key": api_key,
                "Content-Type": "application/json",
            }
            try:
                async with _acquire_breeze_slot(
                    low_priority=low_priority,
                    is_disconnected=is_disconnected,
                    key_slot=api_key,
                ) as granted:
                    if not granted:
                        return b""
                    async with _borrow_httpx_client(self.timeout) as client:
                        resp = await client.post(
                            url,
                            params={"output_format": "mp3"},
                            headers=headers,
                            json=payload,
                        )
                        if resp.status_code != 200:
                            resp.raise_for_status()
                        _BREEZE_KEY_COOLDOWNS.pop(api_key, None)
                        return resp.content
            except Exception as exc:
                last_exc = exc
                cooldown = _breeze_retry_cooldown(exc)
                if cooldown > 0 and idx + 1 < len(keys):
                    _mark_breeze_key_cooldown(api_key, cooldown)
                    logger.warning("Breeze 合成 Key #%d 异常 (%s)，切换下一 Key 重试", idx + 1, exc)
                    continue
                raise
        assert last_exc is not None
        raise last_exc

    def _build_breeze_payload(
        self,
        spoken: str,
        *,
        speed: float = 1.0,
        instructions: str = "",
    ) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "text": spoken,
            "language_code": "zh",
        }
        if self.breeze_model:
            payload["model_id"] = self.breeze_model
        payload["voice_settings"] = {"speed": speed}
        return payload

    def has_stream_ticket(self, ticket_id: str) -> bool:
        _prune_stream_tickets()
        return ticket_id in _STREAM_TICKETS

    async def prepare_stream(
        self,
        raw_text: str,
        *,
        voice_id: str | None = None,
        gender: str | None = None,
        age: str | None = None,
        character_id: str | None = None,
        speed: float = 1.0,
        persona: dict[str, Any] | None = None,
        instructions: str | None = None,
        stage_cue: str | None = None,
    ) -> PreparedTTS | None:
        """为台词准备流式播放：命中本地磁盘缓存直接返回音频，未命中则立即签发流式票据。"""
        spoken = extract_spoken_dialogue_text(raw_text)
        if not spoken:
            return None

        provider = self.active_provider
        if provider == "none":
            raise TTSNotConfiguredError("TTS provider not configured")
        if provider == "zhipu":
            res = await self.synthesize(
                raw_text,
                voice_id=voice_id,
                gender=gender,
                age=age,
                character_id=character_id,
                speed=speed,
                persona=persona,
            )
            if res is None:
                return None
            return PreparedTTS(cached_audio=res[0], media_type=res[1], ticket_id=None)

        try:
            clamped_speed = round(min(2.0, max(0.5, float(speed or 1.0))), 2)
        except (TypeError, ValueError):
            clamped_speed = 1.0

        req = (voice_id or "").strip()
        needs_resolution = (
            not req
            or req.startswith("browser:")
            or req.startswith("auto")
            or self.is_disfavored_voice(req)
        )
        breeze_instructions = ""
        target_voice = ""
        if provider == "breeze":
            try:
                voices = await self.list_voices() if needs_resolution else None
                target_voice = self.resolve_voice_id(
                    voice_id,
                    gender=gender,
                    age=age,
                    character_id=character_id,
                    voices=voices,
                    persona=persona,
                    provider_override="breeze",
                )
                digest = hashlib.sha256(
                    f"breeze:{target_voice}:{clamped_speed:.2f}:{spoken}".encode("utf-8")
                ).hexdigest()
            except Exception as exc:
                if self.tts_provider != "auto":
                    raise
                logger.warning("Breeze 目录准备失败，流式链路降级为 edge-tts：%s", exc)
                provider = "edge"

        if provider == "edge":
            target_voice = self.resolve_voice_id(
                voice_id,
                gender=gender,
                age=age,
                character_id=character_id,
                voices=None,
                persona=persona,
                provider_override="edge",
            )
            digest = hashlib.sha256(
                f"edge:{target_voice}:{clamped_speed:.2f}:{spoken}".encode("utf-8")
            ).hexdigest()

        self.cache_dir.mkdir(parents=True, exist_ok=True)
        cache_path = self.cache_dir / f"{digest}.mp3"
        if cache_path.exists() and cache_path.stat().st_size > 0:
            return PreparedTTS(cached_audio=cache_path.read_bytes(), media_type="audio/mpeg", ticket_id=None)

        _prune_stream_tickets()
        ticket_id = uuid.uuid4().hex
        _STREAM_TICKETS[ticket_id] = _TTSStreamTicket(
            provider=provider,
            tts_provider_mode=self.tts_provider,
            spoken=spoken,
            voice_id=target_voice,
            speed=clamped_speed,
            instructions=breeze_instructions,
            cache_path=cache_path,
            gender=gender,
            character_id=character_id,
            persona=persona,
            created_at=time.monotonic(),
        )
        return PreparedTTS(cached_audio=None, media_type="audio/mpeg", ticket_id=ticket_id)

    async def stream_by_ticket(
        self,
        ticket_id: str,
        *,
        is_disconnected: Callable[[], Awaitable[bool]] | None = None,
    ) -> AsyncIterator[bytes]:
        """按票据流式产出 MP3 分片，并在结束后原子写入本地磁盘缓存；客户端断开时立刻中止释放并发锁。"""
        _prune_stream_tickets()
        ticket = _STREAM_TICKETS.get(ticket_id)
        if ticket is None:
            raise KeyError(ticket_id)

        if ticket.cache_path.exists() and ticket.cache_path.stat().st_size > 0:
            data = ticket.cache_path.read_bytes()
            for pos in range(0, len(data), 32768):
                if is_disconnected is not None and await is_disconnected():
                    return
                yield data[pos : pos + 32768]
            return

        if ticket.provider == "breeze":
            url = f"{self.breeze_base_url}/text-to-speech/{ticket.voice_id}/stream"
            payload = self._build_breeze_payload(
                ticket.spoken,
                speed=ticket.speed,
                instructions=ticket.instructions,
            )
            keys = self._ordered_breeze_keys()
            yielded_any = False
            try:
                if not keys:
                    raise TTSNotConfiguredError("Breeze API key not configured")
                last_exc: Exception | None = None
                for idx, api_key in enumerate(keys):
                    headers = {
                        "xi-api-key": api_key,
                        "Content-Type": "application/json",
                    }
                    buf = bytearray()
                    try:
                        async with _acquire_breeze_slot(
                            low_priority=False,
                            is_disconnected=is_disconnected,
                            key_slot=api_key,
                        ) as granted:
                            if not granted:
                                return
                            async with _borrow_httpx_client(self.timeout) as client:
                                async with client.stream(
                                    "POST",
                                    url,
                                    params={"output_format": "mp3"},
                                    headers=headers,
                                    json=payload,
                                ) as resp:
                                    if resp.status_code != 200:
                                        resp.raise_for_status()
                                    async for chunk in resp.aiter_bytes(chunk_size=4096):
                                        if is_disconnected is not None and await is_disconnected():
                                            return
                                        if chunk:
                                            yielded_any = True
                                            buf.extend(chunk)
                                            yield chunk
                        _BREEZE_KEY_COOLDOWNS.pop(api_key, None)
                        if buf:
                            ticket.cache_path.parent.mkdir(parents=True, exist_ok=True)
                            tmp_path = ticket.cache_path.with_name(f"{ticket.cache_path.name}.tmp.{os.getpid()}")
                            tmp_path.write_bytes(bytes(buf))
                            os.replace(tmp_path, ticket.cache_path)
                        return
                    except Exception as exc:
                        last_exc = exc
                        if is_disconnected is not None and await is_disconnected():
                            return
                        cooldown = _breeze_retry_cooldown(exc)
                        if not yielded_any and cooldown > 0 and idx + 1 < len(keys):
                            _mark_breeze_key_cooldown(api_key, cooldown)
                            logger.warning("Breeze 流式 Key #%d 异常 (%s)，切换下一 Key 重试", idx + 1, exc)
                            continue
                        raise
                if last_exc is not None:
                    raise last_exc
                return
            except Exception as exc:
                if is_disconnected is not None and await is_disconnected():
                    return
                if yielded_any or ticket.tts_provider_mode != "auto":
                    raise
                logger.warning("Breeze 流式合成失败，无缝切换 edge-tts 流：%s", exc)
                fallback_voice = self.resolve_voice_id(
                    ticket.voice_id,
                    gender=ticket.gender,
                    character_id=ticket.character_id,
                    voices=None,
                    persona=ticket.persona,
                    provider_override="edge",
                )
                ticket = _TTSStreamTicket(
                    provider="edge",
                    tts_provider_mode=ticket.tts_provider_mode,
                    spoken=ticket.spoken,
                    voice_id=fallback_voice,
                    speed=ticket.speed,
                    instructions="",
                    cache_path=self.cache_dir
                    / f"{hashlib.sha256(f'edge:{fallback_voice}:{ticket.speed:.2f}:{ticket.spoken}'.encode('utf-8')).hexdigest()}.mp3",
                    gender=ticket.gender,
                    character_id=ticket.character_id,
                    persona=ticket.persona,
                    created_at=ticket.created_at,
                )

        # edge-tts 流式输出
        if is_disconnected is not None and await is_disconnected():
            return
        try:
            import edge_tts
        except ImportError as exc:
            raise RuntimeError("EDGE_TTS_NOT_INSTALLED") from exc

        rate_pct = max(-50, min(100, round((ticket.speed - 1.0) * 100)))
        rate_str = f"{rate_pct:+d}%"
        comm = edge_tts.Communicate(text=ticket.spoken, voice=ticket.voice_id, rate=rate_str)
        edge_buf = bytearray()
        async for chunk in comm.stream():
            if is_disconnected is not None and await is_disconnected():
                return
            if isinstance(chunk, dict) and chunk.get("type") == "audio":
                data = chunk.get("data")
                if data:
                    raw = bytes(data)
                    edge_buf.extend(raw)
                    yield raw
        if edge_buf:
            ticket.cache_path.parent.mkdir(parents=True, exist_ok=True)
            tmp_path = ticket.cache_path.with_name(f"{ticket.cache_path.name}.tmp.{os.getpid()}")
            tmp_path.write_bytes(bytes(edge_buf))
            os.replace(tmp_path, ticket.cache_path)

    async def _call_zhipu_synthesize(self, spoken: str, voice_id: str, speed: float) -> bytes:
        headers = {
            "Authorization": f"Bearer {self.zhipu_api_key}",
            "Content-Type": "application/json",
        }
        payload: dict[str, Any] = {
            "model": self.zhipu_tts_model,
            "input": spoken,
            "voice": voice_id,
            "response_format": "wav",
            "speed": speed,
            "stream": False,
        }
        async with _borrow_httpx_client(self.timeout) as client:
            resp = await client.post(self.zhipu_tts_url, headers=headers, json=payload)
            if resp.status_code != 200:
                resp.raise_for_status()
            return resp.content
