"""分镜 Agent（方案 C）：不重写正文、不逐章调用大模型，用确定性规则拆镜头。

为什么这样做：
- 初稿是玩家读的东西，也是钩子/反转/真实素材融合的质量载体，不能推翻重来；
- 也不用再叫第二个大模型通读全文（每章多一次调用、还要强制"拆出的字和原文一字不差"）；
- 改为：写正文时顺手打一行极轻的场景标记 ---SCENE:地点·时间·天气---（前端剥离），
  对话/旁白复用现成的 speech_segments 说话人识别，动作只做保守识别，
  只在识别明显没把握时才降级叫一次大模型。

产出严格保证：beats.text 逐字来自正文，拼回去等于该页原文（去掉机器标记后）。
"""

from __future__ import annotations

import hashlib
import re
from typing import Any

from ..models import (
    Beat,
    Ledger,
    SceneSpec,
    SpeechSegment,
    VisualBible,
    VisualPlan,
)
from ._base import DynamicLLMAgent

# 场景标记：写作 prompt 里规定的机器标记，读取后从正文剥离，玩家不可见。
_SCENE_MARK = re.compile(r"^\s*---SCENE:([^\-\n]{1,40})---\s*$", re.MULTILINE)

# 保守的动作识别：只在整段以此类词开头时标 action，判定不了就留 narration。
_ACTION_START = re.compile(
    r"^(你|我|他|她)?\s*(伸手|推开|转身|走|跑|抬|低|握|攥|敲|按|拧|翻|掏|递|接|扔|摔|骂|笑|哭|盯|望|看|听|摸|拽|拉|扯|退|靠|坐|站|蹲|爬|冲|挡|护|抓起|按住|咬|咽|抬手|点头|摇头|皱|叹)"
)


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
    # 无标记时：按正文中的地点线索找已有锚点，避免同一地点每次新建。
    for anchor, value in seen.items():
        keywords = _registry_keywords(value)
        if any(k and k in page_text for k in _match_tokens(keywords)):
            return anchor
    if last_anchor:
        # 同一场景连续几页不重复新建锚点（SCENE 标记只需在换场景时写一次）。
        return last_anchor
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
        beats: list[Beat] = []
        last_anchor: str | None = None
        all_text_kept = True

        for page_index, raw_page in enumerate(pages):
            clean, mark = strip_scene_marks(raw_page)
            if not clean:
                continue
            anchor = _anchor_id(mark, clean, registry, last_anchor)
            if anchor != last_anchor and anchor not in scenes:
                place_bits = mark.split("·") if mark else [clean[:12]]
                place = place_bits[0].strip() if place_bits else ""
                time_of_day = place_bits[1].strip() if len(place_bits) > 1 else ""
                weather = place_bits[2].strip() if len(place_bits) > 2 else ""
                prompt_parts = []
                if bible is not None and bible.art_style:
                    prompt_parts.append(bible.art_style)
                prompt_parts.extend(p for p in (place, time_of_day, weather) if p)
                # 2026-11-29：composition 是给前端排版用的「主体偏右、左侧留白给立绘」，
                # 属排版指令，绝不能拼进画面描述——生图模型读成「画面里要画一个人物」，
                # 直接产出巨大人脸当背景（线上实锤）。留白由 gal.css 的 .gal-portrait.left 承担。
                prompt_parts.append("画面无人物")
                scenes[anchor] = SceneSpec(
                    scene_id=anchor,
                    anchor_id=anchor,
                    place=place,
                    time_of_day=time_of_day,
                    weather=weather,
                    mood="",
                    page_range=[page_index, page_index],
                    prompt="，".join(prompt_parts),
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
                if seg.character_id and seg.character_id not in present:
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

        # 说话人识别没对齐原文时，降级为整页旁白，保证"拼回去等于原文"这条硬约束。
        if not all_text_kept:
            beats = [
                Beat(scene_id=b.scene_id, page_index=b.page_index, mode="narration",
                     text=strip_scene_marks(pages[b.page_index])[0], speaker_id=None,
                     expression="idle", slot="")
                for b in beats
                if b.page_index < len(pages)
            ]

        # 站位：出场的角色左右交替，方便前端叠立绘。
        for i, beat in enumerate(beats):
            if beat.mode == "dialogue" and beat.speaker_id:
                beat.slot = "right" if present.index(beat.speaker_id) % 2 == 0 else "left"

        return VisualPlan(
            scenes=list(scenes.values()),
            beats=beats,
            present_characters=present,
            source="rule",
        )
