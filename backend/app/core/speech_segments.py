"""把故事分页正文转为安全的旁白/人物语音片段。"""
from __future__ import annotations

import re

from .models import Ledger, PersonRecord, SpeechSegment


_QUOTED_TEXT = re.compile(
    r"“([^”]{1,500})”|「([^」]{1,500})」|『([^』]{1,500})』|\"([^\"\n]{1,500})\""
)
_SPEECH_VERB = (
    r"(?:轻声|低声|笑着|冷冷地|认真地|突然|小声|大声|无奈地|平静地|压低声音|又|接着|继续)?"
    r"(?:叹了口气|发来消息|发消息|回答|"
    r"(?:说|问|答|回|开口|喊|叫|笑|叹|提醒|解释|反问|追问|打断|补充|安慰|催促|嘟囔|嘀咕|呢喃|回复|喃喃|感叹|低语|质问|轻笑|冷笑)道?)"
)
_OBJECT_PREP_RE = re.compile(r"(?:对着?|向着?|朝着?|跟着?|看着|望着|盯着|问|替|给|帮|为)$")
_CONTINUATION_GAP_RE = re.compile(
    rf"^[，,]?\s*(?:[他她]|又|接着|继续)[^。！？；\n]{{0,12}}{_SPEECH_VERB}\s*[：:，,]?$"
)


def _extract_quote_text(match: re.Match[str]) -> str:
    for group in match.groups():
        if group is not None:
            return group.strip()
    return ""


def _visible_people(ledger: Ledger, path_id: str) -> list[PersonRecord]:
    people = [
        person
        for person in ledger.persons
        if ledger.scope_matches(person.path_scope, path_id)
        or any(ledger.scope_matches(scope, path_id) for scope in person.path_scopes)
    ]
    return sorted(people, key=lambda person: len(person.name or ""), reverse=True)


def _candidate_names(person: PersonRecord) -> list[str]:
    names = [person.name, *person.aliases]
    is_protagonist = PersonRecord.normalized_role(person.role) == "protagonist"
    if is_protagonist and "你" not in names:
        names.append("你")
    out: list[str] = []
    seen: set[str] = set()
    for raw_name in names:
        name = str(raw_name or "").strip()
        if not name:
            continue
        if len(name) < 2 and not (is_protagonist and name == "你"):
            continue
        if name not in seen:
            seen.add(name)
            out.append(name)
    return out


def _resolve_speaker(
    before: str,
    after: str,
    people: list[PersonRecord],
    last_speaker: PersonRecord | None = None,
    gap_since_last_quote: str | None = None,
    quote_text: str = "",
) -> PersonRecord | None:
    before_tail = before[-72:]
    after_head = after[:72]

    # 1. 前置引导语/直引冒号优先；多个候选命中时取距引号最近者（name_start 最大）
    before_hits: list[tuple[int, int, PersonRecord]] = []
    for person in people:
        for name in _candidate_names(person):
            escaped = re.escape(name)
            guard = r"(?![的们俩])" if name == "你" else ""
            before_verb_pattern = (
                rf"({escaped}){guard}(?:[^，。！？；\n]{{0,12}}(?:，[^，。！？；\n]{{0,12}})?)?"
                rf"{_SPEECH_VERB}\s*[：:，,]?$"
            )
            before_colon_pattern = rf"(?:^|[，。！？；\s”」』\"])({escaped}){guard}\s*[：:]$"
            for pattern in (before_verb_pattern, before_colon_pattern):
                for match in re.finditer(pattern, before_tail):
                    name_start = match.start(1)
                    prefix = before_tail[:name_start]
                    if _OBJECT_PREP_RE.search(prefix):
                        continue
                    before_hits.append((name_start, len(name), person))

    if before_hits:
        before_hits.sort(key=lambda item: (item[0], item[1]), reverse=True)
        return before_hits[0][2]

    # 2. 后置说话人（如“……，”小林说）；取距引号最近者（name_start 最小）
    after_hits: list[tuple[int, int, PersonRecord]] = []
    for person in people:
        for name in _candidate_names(person):
            escaped = re.escape(name)
            guard = r"(?![的们俩])" if name == "你" else ""
            after_pattern = (
                rf"^[，。！？；\s]*({escaped}){guard}"
                rf"(?:[^，。！？；\n]{{0,12}}(?:，[^，。！？；\n]{{0,12}})?)?{_SPEECH_VERB}"
            )
            match = re.search(after_pattern, after_head)
            if match:
                # 若当前句以句终标点结束，且后文紧接“某人说：“下一句””，则该引导语属于下一句而非当前句
                if quote_text.endswith(("。", "！", "？", "!", "?")) and re.match(
                    r"^\s*[：:]\s*[“「『\"]", after_head[match.end() :]
                ):
                    continue
                name_start = match.start(1)
                prefix = after_head[:name_start]
                if not _OBJECT_PREP_RE.search(prefix):
                    after_hits.append((name_start, -len(name), person))

    if after_hits:
        after_hits.sort(key=lambda item: (item[0], item[1]))
        return after_hits[0][2]

    # 3. 同一段内短夹注延续上一句说话人（如“……，”他接着说：“……”）
    if last_speaker is not None and gap_since_last_quote is not None:
        if _CONTINUATION_GAP_RE.search(gap_since_last_quote):
            return last_speaker

    return None


def _join_narrator_text(left: str, right: str) -> str:
    if not left:
        return right
    if not right:
        return left
    if left[-1].isascii() and left[-1].isalnum() and right[0].isascii() and right[0].isalnum():
        return f"{left} {right}"
    return left + right


def build_speech_segments(
    *,
    node_id: str,
    pages: list[str],
    narrative: str,
    ledger: Ledger,
    path_id: str,
) -> list[SpeechSegment]:
    """明确匹配到当前路径人物时才使用人物音色；其余文本全部归旁白。"""
    page_texts = [str(page) for page in pages if str(page).strip()]
    if not page_texts and narrative.strip():
        page_texts = [narrative]

    people = _visible_people(ledger, path_id)
    result: list[SpeechSegment] = []

    for page_index, page_text in enumerate(page_texts):
        pieces: list[tuple[str, str | None]] = []
        cursor = 0
        last_speaker: PersonRecord | None = None
        last_quote_end: int | None = None
        for match in _QUOTED_TEXT.finditer(page_text):
            before = page_text[: match.start()]
            after = page_text[match.end() :]
            gap = page_text[last_quote_end : match.start()] if last_quote_end is not None else None
            quote_text = _extract_quote_text(match)
            speaker = _resolve_speaker(
                before,
                after,
                people,
                last_speaker=last_speaker,
                gap_since_last_quote=gap,
                quote_text=quote_text,
            )
            if page_text[cursor : match.start()].strip():
                pieces.append((page_text[cursor : match.start()].strip(), None))
            if quote_text:
                pieces.append((quote_text, speaker.person_id if speaker else None))
                last_speaker = speaker
                last_quote_end = match.end()
            cursor = match.end()

        if page_text[cursor:].strip():
            pieces.append((page_text[cursor:].strip(), None))
        if not pieces and page_text.strip():
            pieces.append((page_text.strip(), None))

        # 合并相邻旁白片段，避免每个标点都变成一次 TTS 调用。
        merged: list[tuple[str, str | None]] = []
        for text, character_id in pieces:
            if merged and character_id is None and merged[-1][1] is None:
                merged[-1] = (_join_narrator_text(merged[-1][0], text), None)
            else:
                merged.append((text, character_id))

        for order, (text, character_id) in enumerate(merged, start=1):
            result.append(
                SpeechSegment(
                    segment_id=f"{node_id}:p{page_index}:s{order}",
                    page_index=page_index,
                    order=order,
                    speaker_type="character" if character_id else "narrator",
                    character_id=character_id,
                    text=text,
                )
            )

    return result
