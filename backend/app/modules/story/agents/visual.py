"""画风 Agent：开局按题材定一次整局美术风格，锁定后跨章不变。

为什么要单独做：
- 风格不锁，第一章写实、第二章动漫，玩家看着像两个游戏拼起来。
- 只在开局问一次大模型，结果落进 StoryRun.visual_bible；后续每章出图都读它，
  既不重复调用拖慢开局，也不会中途换风格。
- 失败永远有预设模板兜底：按世界观取一套固定画风，出图链路不依赖大模型可用性。
"""

from __future__ import annotations

import logging
import hashlib
import re
from typing import Any

from app.infrastructure.llm import LLMGateway
from app.modules.story.models import (
    AppearanceProfile,
    Beat,
    CharacterVisual,
    Intent,
    Ledger,
    SceneSpec,
    SpeechSegment,
    VisualBible,
    VisualPlan,
)
from app.modules.story.agents.base import DynamicLLMAgent

logger = logging.getLogger("app.core.pipeline.visual_bible")

_SYSTEM = (
    "你是互动叙事游戏的美术总监。读玩家选的题材与基调，定一套贯穿全篇的绘画风格，"
    "让每一页的背景和立绘出自同一位画师之手。背景需要单独用于 16:9 纯空景文生图，"
    "因此 scene_style 与 scene_composition 只能描写建筑、自然环境、空气质感、光影和满屏构图，"
    "严禁出现任何人物、五官、皮肤、衣料、站位、白边或画框。只输出严格合法的 JSON 对象，不要 Markdown、不要解释。"
)

# 大模型不可用/返回非法时的预设风格：按世界观分两套，保证任何情况下都有画风可用。
_FALLBACK = {
    "surreal": VisualBible(
        art_style="细腻数字绘画，略带幻想色彩，柔和质感",
        scene_style="细腻数字环境插画，略带幻想色彩与柔和空气透视，建筑材质与自然光影层次分明",
        palette="低饱和蓝紫与冷青为主，琥珀暖光点缀",
        lighting="柔和漫射侧逆光，冷暖对比克制，避免硬阴影与过曝",
        composition="人物主体居右，画面左侧留开阔背景给立绘",
        scene_composition="16:9 满幅宽屏远中景平视视角，建筑与景深自然延展，无边框无白边",
        negative_prompt="文字，水印，签名，多余人物，路人，人影，畸形手，低清晰度，边框，白边",
        style_version=1,
        locked=True,
    ),
    "realistic": VisualBible(
        art_style="电影感写实，低饱和，轻胶片颗粒",
        scene_style="电影感写实环境剧照插画，轻胶片颗粒与自然空气感，建筑器物肌理真实细腻",
        palette="冷灰蓝与暖米白为主，克制低饱和暖色点缀",
        lighting="自然环境漫射光与侧逆光，光影过渡柔和，避免过曝与死黑",
        composition="主体偏右，画面左侧留开阔背景给立绘",
        scene_composition="16:9 满幅宽屏平视远中景，空间纵深与景物比例真实自然，无边框无白边",
        negative_prompt="文字，水印，签名，多余人物，路人，人影，畸形手，低清晰度，边框，白边",
        style_version=1,
        locked=True,
    ),
}


class VisualBibleAgent(DynamicLLMAgent):
    """开局定一次画风；失败返回预设模板，绝不卡住开局。"""

    role_name = "VisualBibleAgent"

    def __init__(self, llm: LLMGateway | None = None) -> None:
        super().__init__(llm)

    def fallback(self, intent: Intent) -> VisualBible:
        world = intent.world if intent.world in _FALLBACK else "realistic"
        return _FALLBACK[world].model_copy(deep=True)

    async def derive(self, intent: Intent) -> VisualBible:
        if self.llm is None or not getattr(self.llm, "is_live", False):
            return self.fallback(intent)
        user_prompt = (
            f"故事主题：{intent.theme or '人生抉择'}\n"
            f"世界观：{intent.world or '现实'}\n"
            f"题材：{intent.genre or '生活'}\n"
            f"基调：{intent.tone or '克制'}\n"
            f"想传达的感受：{intent.takeaway or '真实抉择'}\n\n"
            "请输出 JSON：\n"
            "{\n"
            '  "art_style": "整局画风与媒介质感，如电影感写实/水彩/日系插画",\n'
            '  "scene_style": "纯空景背景画风与材质（严禁写人物/五官/皮肤/服饰/立绘）",\n'
            '  "palette": "整体环境主色、辅色、强调色（不绑定人物部位）",\n'
            '  "lighting": "统一环境光线与阴影方向（不写人物发丝或面部光）",\n'
            '  "composition": "人物与前景构图留白规则，说明给立绘留哪一侧",\n'
            '  "scene_composition": "16:9纯空景满幅景别与透视（严禁写人物/双人/白边/画框/留白或偏左偏右排版词）",\n'
            '  "negative_prompt": "全局负面词，含文字/水印/多余人物/人影/白边/边框/畸形手"\n'
            "}\n"
            "要求：风格要贴合题材基调，描述具体可执行，避免空泛形容词；scene_style 与 scene_composition 必须保持纯空景可用。"
        )
        try:
            data: Any = await self.llm.chat_json(
                _SYSTEM, user_prompt, temperature=0.3, max_tokens=560,
                required_keys=("art_style", "palette", "negative_prompt"),
            )
        except Exception as exc:  # noqa: BLE001 - 定画风失败必须走预设，不能挡开局
            logger.warning("画风推导失败，使用预设模板: %s", exc)
            return self.fallback(intent)
        if not isinstance(data, dict) or not str(data.get("art_style") or "").strip():
            logger.info("画风推导返回无效值，使用预设模板")
            return self.fallback(intent)

        def field(key: str, default: str) -> str:
            value = data.get(key)
            return str(value).strip()[:200] if isinstance(value, str) and value.strip() else default

        base = self.fallback(intent)
        return VisualBible(
            art_style=field("art_style", base.art_style),
            scene_style=field("scene_style", base.scene_style),
            palette=field("palette", base.palette),
            lighting=field("lighting", base.lighting),
            composition=field("composition", base.composition),
            scene_composition=field("scene_composition", base.scene_composition),
            negative_prompt=field("negative_prompt", base.negative_prompt),
            style_version=1,
            locked=True,
        )


# ---------------------------------------------------------------------------
# 视觉分镜与立绘规划 Agent（原 visual_plan_agent.py）
# ---------------------------------------------------------------------------

# 场景标记：写作 prompt 里规定的机器标记，读取后从正文剥离，玩家不可见。
_SCENE_MARK = re.compile(r"^\s*---SCENE:([^\-\n]{1,40})---\s*$", re.MULTILINE)

# 人物/立绘/边框/排版留白污染词：避免 VisualBible 中的角色特写、服饰、白边或构图留白描写混进背景文生图。
_SCENE_CONTAMINANT_RE = re.compile(
    r"(人物|人像|路人|双人|单人|前景人物|立绘|主角|角色|人物主体|五官|面部|脸部|皮肤|毛孔|"
    r"瞳孔|眼神|发丝|发绳|头发|肩线|手指|手部|手臂|衣料|衣物|校服|衬衫|裙摆|外套|半身|"
    r"视线|正对镜头|纸白边|白边|留白边|边框|画框|对话框|特写|留白|偏右|偏左|主体偏|构图留白)"
)

_QUOTED_TEXT_RE = re.compile(r"「[^」]*」|『[^』]*』|“[^”]*”|\"[^\"]*\"")
_BRACKET_CUE_RE = re.compile(r"【[^】]{1,28}】")
_PLACE_NOUNS = (
    "教室|办公室|会议室|天台|走廊|楼道|出租屋|宿舍|客厅|卧室|厨房|阳台|老屋|破庙|"
    "医院|病房|咖啡馆|便利店|书店|地铁站|地铁|车站|街道|巷口|雨巷|公园|海边|操场|"
    "演武场|茶馆|酒馆|餐馆|食堂|实验室|图书馆|电梯|车厢|工位|大厅|广场|山道|林间|"
    "江边|河畔|码头|机场|庭院|书房|仓库|地下室|小巷|店里|窗边|阳台上|屋里"
)
_PLACE_PHRASE_RE = re.compile(
    rf"([一-龥A-Za-z0-9]{{0,6}}(?:{_PLACE_NOUNS}))"
)
_LEAD_ACTION_TRIM_RE = re.compile(
    r"^(?:在|从|到|去|回|进|出|往|向|朝|穿过|离开|走进|走出|回到|来到|站在|坐在|躺在|靠在|望向|推开|关上|这间|那间|这座|那座|这处|那个|这个)+"
)
_PERSON_OR_SPEECH_RE = re.compile(
    r"(你|我|他|她|它|咱|谁|说道|问道|笑道|喊道|叹道|答道|低声|轻声|心里|暗想|想着|觉得|开口|回答)"
)
_ENV_HINT_RE = re.compile(
    r"(清晨|早晨|上午|中午|晌午|午后|下午|傍晚|黄昏|日落|夜里|夜晚|深夜|凌晨|半夜|"
    r"大雨|暴雨|小雨|细雨|雨夜|雨天|落雪|大雪|雪夜|大雾|雾气|阴天|晴天|烈日|微风|狂风)"
)
_PAREN_CONTAMINANT_RE = re.compile(
    r"[（(][^）)]*(?:人物|人像|路人|双人|单人|立绘|主角|角色|五官|面部|脸部|皮肤|毛孔|"
    r"瞳孔|眼神|发丝|发绳|头发|肩线|手指|手部|手臂|衣料|衣物|校服|衬衫|裙摆|外套|半身|"
    r"视线|白边|边框|画框|对话框|特写|留白|偏右|偏左|主体偏)[^）)]*[）)]"
)
_LIGHT_HINT_RE = re.compile(
    r"(清晨日光|午后阳光|斜阳余晖|柔和晨光|温暖阳光|微弱灯光|暖黄灯光|冷白荧光|"
    r"阳光|日光|晨光|夕阳|余晖|暮色|月光|路灯|台灯|吊灯|日光灯|荧光灯|霓虹灯|霓虹|烛光|壁灯|窗光|灯影|树影)"
)

# 保守的动作识别：只在整段以此类词开头时标 action，判定不了就留 narration。
_ACTION_START = re.compile(
    r"^(你|我|他|她)?\s*(伸手|推开|转身|走|跑|抬|低|握|攥|敲|按|拧|翻|掏|递|接|扔|摔|骂|笑|哭|盯|望|看|听|摸|拽|拉|扯|退|靠|坐|站|蹲|爬|冲|挡|护|抓起|按住|咬|咽|抬手|点头|摇头|皱|叹)"
)


def sanitize_scene_clause(text: str, *, max_len: int = 0) -> str:
    """剔除人物五官/服饰/站位/白边等污染描写，只保留纯环境与画面风格。"""
    raw = _PAREN_CONTAMINANT_RE.sub("", str(text or "")).strip()
    if not raw:
        return ""
    if len(raw) <= 20 and not _SCENE_CONTAMINANT_RE.search(raw):
        return raw[:max_len].rstrip("，,；; ") if max_len and len(raw) > max_len else raw

    kept: list[str] = []
    for major in re.split(r"[；;。\n]+", raw):
        part = major.strip()
        if not part:
            continue
        if len(part) > 24 and re.search(r"[，,]", part):
            sub_parts = [s.strip() for s in re.split(r"[，,]+", part) if s.strip()]
            for sub in sub_parts:
                if not _SCENE_CONTAMINANT_RE.search(sub):
                    kept.append(sub)
        elif not _SCENE_CONTAMINANT_RE.search(part):
            kept.append(part)

    cleaned = "，".join(kept).strip("，,；;。 ")
    if max_len > 0 and len(cleaned) > max_len:
        cut = cleaned[:max_len]
        for sep in ("，", ",", "、", " "):
            idx = cut.rfind(sep)
            if idx >= max_len // 2:
                cut = cut[:idx]
                break
        cleaned = cut.strip("，,；;。 ")
    return cleaned


def _strip_dialogue_and_cues(clean: str) -> str:
    """去掉台词引号与动作括号，避免台词或角色引导语污染地点/道具抽取。"""
    text = _QUOTED_TEXT_RE.sub(" ", clean or "")
    text = _BRACKET_CUE_RE.sub(" ", text)
    text = re.sub(r"\s+", " ", text).strip()
    return text


def _extract_place_from_text(clean: str) -> str:
    """从非对白叙述文本中保守抽取场景地点短语；抽不到则返回空字符串。"""
    narr = _strip_dialogue_and_cues(clean)
    if not narr:
        return ""
    for m in _PLACE_PHRASE_RE.finditer(narr):
        cand = _LEAD_ACTION_TRIM_RE.sub("", m.group(1)).strip()
        if cand and not _PERSON_OR_SPEECH_RE.search(cand):
            return cand[:18]
    return ""


def _extract_visual_clues(pages_text: list[str]) -> tuple[list[str], str, str]:
    """从同场景多页非对白叙述中提取静物线索、光线线索、时间/天气线索。"""
    props: list[str] = []
    light = ""
    env_hint = ""
    for raw_page in pages_text:
        narr = _strip_dialogue_and_cues(raw_page)
        if not narr:
            continue
        if not env_hint:
            m_env = _ENV_HINT_RE.search(narr)
            if m_env:
                env_hint = m_env.group(1)
        if not light:
            m_light = _LIGHT_HINT_RE.search(narr)
            if m_light:
                cand_light = m_light.group(1).strip()
                if not _PERSON_OR_SPEECH_RE.search(cand_light):
                    light = cand_light
        for clause in re.split(r"[，,。；;！？!?\n]+", narr):
            c = clause.strip()
            if not (4 <= len(c) <= 18):
                continue
            if _PERSON_OR_SPEECH_RE.search(c) or _SCENE_CONTAMINANT_RE.search(c):
                continue
            if c not in props and re.search(
                r"(桌|椅|窗|门|灯|书|纸|墙|树|雨|雪|雾|云|夜|楼|车|杯|伞|黑板|走廊|地板|柜|床|招牌|霓虹|轨道|台阶)",
                c,
            ):
                props.append(c)
                if len(props) >= 2:
                    break
        if len(props) >= 2 and light and env_hint:
            break
    return props, light, env_hint


def compose_scene_prompt(scene: SceneSpec, bible: VisualBible | None) -> str:
    """将场景元素与 VisualBible 净空景规范拼成结构精炼、无人物污染的文生图 Prompt。"""
    parts: list[str] = ["16:9宽画幅满屏环境插画，无边框无白边"]

    if bible is not None:
        raw_style = bible.scene_style or bible.art_style
        style = sanitize_scene_clause(raw_style, max_len=70)
        if not style and bible.art_style and not _SCENE_CONTAMINANT_RE.search(bible.art_style):
            style = bible.art_style.strip()[:70]
        if style:
            parts.append(style)

    core_bits = [p.strip() for p in (scene.place, scene.time_of_day, scene.weather) if p and p.strip()]
    if core_bits:
        parts.append("，".join(core_bits))

    detail_bits: list[str] = []
    for prop in (scene.props or [])[:3]:
        clean_prop = sanitize_scene_clause(prop, max_len=36)
        if clean_prop:
            detail_bits.append(clean_prop)
    if scene.light and scene.light.strip():
        clean_light = sanitize_scene_clause(scene.light, max_len=28)
        if clean_light and not any(clean_light in d for d in detail_bits):
            detail_bits.append(clean_light)
    if scene.mood and scene.mood.strip():
        clean_mood = sanitize_scene_clause(scene.mood, max_len=20)
        if clean_mood:
            detail_bits.append(f"{clean_mood}氛围")
    if detail_bits:
        parts.append("，".join(detail_bits))

    if bible is not None:
        palette = sanitize_scene_clause(bible.palette, max_len=45)
        lighting = sanitize_scene_clause(bible.lighting, max_len=45)
        if palette:
            parts.append(f"色调：{palette}")
        if lighting:
            parts.append(f"光线：{lighting}")
    # 2026-11-29(#116)：绝不向背景 Prompt 注入任何留白/偏右/构图排版指令，
    # 否则文生图模型易误读成“要在留白一侧画人物”，直接产出巨大人脸；留白交由前端 CSS 承担。
    parts.append("远中景环境空镜，画面无人物，空无一人，无人影，无文字水印")
    prompt = "，".join(p.strip("，, ") for p in parts if p and p.strip("，, "))
    if len(prompt) > 280:
        # 优先保住头尾硬约束与场景核心，适当收短细节与风格修饰
        tail = "远中景环境空镜，画面无人物，空无一人，无人影，无文字水印"
        body = prompt.removesuffix(f"，{tail}").strip("，, ")
        budget = 280 - len(tail) - 1
        prompt = f"{body[:budget].rstrip('，,：: ')}，{tail}"
    return prompt


def strip_scene_marks(page: str) -> tuple[str, str | None]:
    """返回（去掉场景标记的正文, 标记内容）；无标记时标记为 None。"""
    match = _SCENE_MARK.search(page)
    if not match:
        return page.strip(), None
    clean = _SCENE_MARK.sub("", page).strip()
    return clean, match.group(1).strip()


def _registry_keywords(value: Any) -> str:
    """registry 值兼容：main_agent 写入的是 dict（place/time_of_day/weather），
    旧数据/测试里也有纯字符串形态。统一拼成 `词_词_词` 供匹配。"""
    if isinstance(value, dict):
        parts = [str(value.get(k) or "").strip() for k in ("place", "time_of_day", "weather")]
        return "_".join(p for p in parts if p)
    return str(value or "")


def _match_tokens(keywords: str) -> list[str]:
    """地名匹配词：整词之外，长地名（>4 字）补 2 字滑窗子词。
    正文很少念全称（如"青云宗外门演武场"），多说"演武场"，需要子词命中。"""
    tokens = [k for k in keywords.split("_") if k]
    extra: list[str] = []
    for t in tokens:
        if len(t) > 4:
            extra.extend(t[i:i + 2] for i in range(len(t) - 1))
    return tokens + extra


def _anchor_id(
    mark: str | None,
    page_text: str,
    seen: dict[str, Any],
    last_anchor: str | None = None,
) -> str:
    """场景锚点：标记优先；无标记按地点线索归到已有锚点；再退则沿用上一场景。

    修复记录（2026-11-25 线上实锤）：
    - registry 值是 dict 时 `keywords.split()` 直接 AttributeError，导致
      第二节点的分镜全部失败退回纯文字（只剩一张兜底图）；
    - 无标记页退化为页哈希 → 每页一张全新图，跨节点永不复用，
      一局图量爆炸。现在无标记页默认沿用 last_anchor，
      只有节点开头才允许新建哈希锚点。
    """
    if mark:
        parts = [p.strip() for p in re.split(r"[·・/|]", mark) if p.strip()]
        key = "_".join(parts[:3]) or "未名场景"
        return key
    if last_anchor:
        # 同节点内本页没打新 SCENE 标记时优先沿用当前场景，避免正文提到旧地点导致回忆串场。
        return last_anchor
    # 节点首页无标记时：按正文中的地点线索找已有锚点实现跨章复用。
    for anchor, value in seen.items():
        keywords = _registry_keywords(value)
        if any(k and k in page_text for k in _match_tokens(keywords)):
            return anchor
    digest = hashlib.sha256(page_text[:40].encode("utf-8")).hexdigest()[:6]
    return f"场景_{digest}"


def _body_fragments_in_order(body: str, clean_source: str) -> bool:
    if body in clean_source:
        return True
    parts = [p.strip() for p in re.split(r"[，,；;。！？!?]+", body) if p.strip()]
    if len(parts) < 2:
        return False
    pos = 0
    for part in parts:
        found = clean_source.find(part, pos)
        if found == -1:
            return False
        pos = found + len(part)
    return True


def _segment_matches_source(seg_text: str, clean_source: str) -> bool:
    t = seg_text.strip()
    if not t or t in clean_source:
        return True
    if "【" in clean_source and t in clean_source.replace("【", "").replace("】", ""):
        return True
    cue_match = re.match(r"^【([^】]{1,28})】[，,]?(.+)$", t, re.DOTALL)
    if cue_match:
        cue = cue_match.group(1).strip()
        body = cue_match.group(2).strip()
        if cue in clean_source and _body_fragments_in_order(body, clean_source):
            return True
    return _body_fragments_in_order(t, clean_source)


class VisualPlanAgent(DynamicLLMAgent):
    """确定性拆镜头；不逐章调大模型，失败兜底也是纯规则。"""

    role_name = "VisualPlanAgent"

    def build_plan(
        self,
        *,
        node_id: str,
        pages: list[str],
        speech_segments: list[SpeechSegment],
        bible: VisualBible | None,
        scene_registry: dict[str, Any] | None,
        ledger: Ledger,
        path_id: str,
    ) -> VisualPlan:
        registry = scene_registry or {}
        present: list[str] = []
        scenes: dict[str, SceneSpec] = {}
        scene_pages_text: dict[str, list[str]] = {}
        beats: list[Beat] = []
        last_anchor: str | None = None
        all_text_kept = True

        for page_index, raw_page in enumerate(pages):
            clean, mark = strip_scene_marks(raw_page)
            if not clean:
                continue
            anchor = _anchor_id(mark, clean, registry, last_anchor)
            scene_pages_text.setdefault(anchor, []).append(clean)
            if anchor != last_anchor and anchor not in scenes:
                if mark:
                    place_bits = [b.strip() for b in re.split(r"[·・/|]", mark) if b.strip()]
                    place = place_bits[0] if place_bits else ""
                    time_of_day = place_bits[1] if len(place_bits) > 1 else ""
                    weather = place_bits[2] if len(place_bits) > 2 else ""
                else:
                    place = _extract_place_from_text(clean)
                    time_of_day = ""
                    weather = ""
                scenes[anchor] = SceneSpec(
                    scene_id=anchor,
                    anchor_id=anchor,
                    place=place,
                    time_of_day=time_of_day,
                    weather=weather,
                    mood="",
                    page_range=[page_index, page_index],
                    prompt="",
                )
            elif anchor in scenes:
                rng = scenes[anchor].page_range
                if len(rng) < 2:
                    rng.append(page_index)
                else:
                    rng[1] = page_index
            last_anchor = anchor

            # 用现成的说话人识别结果归类，text 逐字来自正文。
            segs = [s for s in speech_segments if s.page_index == page_index]
            # 原文保真：每段 text 必须是这一页原文里连续出现的字串（从 ---SCENE:--- 提炼的环境卡除外）。
            # 注意 speech_segments 只取引号内的对话，会丢弃"他说"这类引导语，
            # 所以不能用"拼接等于原文"来校验，否则永远判失败。
            for seg in segs:
                if seg.beat_type == "environment" and seg.text not in clean:
                    continue
                if not _segment_matches_source(seg.text, clean):
                    all_text_kept = False
                    break

            for seg in segs:
                is_dialogue = bool(seg.character_id)
                is_action = (not is_dialogue) and (
                    seg.beat_type == "action" or bool(_ACTION_START.match(seg.text.strip()))
                )
                mode = "dialogue" if is_dialogue else ("action" if is_action else "narration")
                if seg.character_id and seg.character_id != "__unknown__" and seg.character_id not in present:
                    present.append(seg.character_id)
                beats.append(
                    Beat(
                        scene_id=anchor,
                        page_index=page_index,
                        mode=mode,
                        text=seg.text,
                        speaker_id=seg.character_id if is_dialogue else None,
                        expression="speaking" if is_dialogue else "idle",
                        slot="",
                    )
                )

        # 说话人识别没对齐原文时，按 page_index 去重降级为每页 1 条整页旁白，
        # 既保证"拼回去等于原文"，也避免同一页随台词数量被复制成数百份导致载荷膨胀。
        if not all_text_kept:
            fallback_beats: list[Beat] = []
            seen_pages: set[int] = set()
            for b in beats:
                if b.page_index >= len(pages) or b.page_index in seen_pages:
                    continue
                seen_pages.add(b.page_index)
                fallback_beats.append(
                    Beat(
                        scene_id=b.scene_id,
                        page_index=b.page_index,
                        mode="narration",
                        text=strip_scene_marks(pages[b.page_index])[0],
                        speaker_id=None,
                        expression="idle",
                        slot="",
                    )
                )
            beats = fallback_beats

        # 站位：出场的角色左右交替，方便前端叠立绘。
        for i, beat in enumerate(beats):
            if beat.mode == "dialogue" and beat.speaker_id:
                beat.slot = "right" if present.index(beat.speaker_id) % 2 == 0 else "left"

        # 补全每个场景的环境静物/光线/时段线索并生成结构化纯空景 Prompt
        for anchor, scene in scenes.items():
            texts = scene_pages_text.get(anchor, [])
            if not scene.place:
                for t in texts:
                    extracted = _extract_place_from_text(t)
                    if extracted:
                        scene.place = extracted
                        break
            props, light, env_hint = _extract_visual_clues(texts)
            if props and not scene.props:
                scene.props = props
            if light and not scene.light:
                scene.light = light
            if env_hint and not scene.time_of_day and not scene.weather:
                if any(k in env_hint for k in ("雨", "雪", "雾", "阴", "晴", "风", "烈日")):
                    scene.weather = env_hint
                else:
                    scene.time_of_day = env_hint
            if not scene.place and not scene.props:
                reg_entry = registry.get(anchor)
                reg_place = reg_entry.get("place", "") if isinstance(reg_entry, dict) else ""
                if reg_place and not _PERSON_OR_SPEECH_RE.search(reg_place):
                    scene.place = str(reg_place).strip()[:18]
            scene.prompt = compose_scene_prompt(scene, bible)

        return VisualPlan(
            scenes=list(scenes.values()),
            beats=beats,
            present_characters=present,
            source="rule",
        )

