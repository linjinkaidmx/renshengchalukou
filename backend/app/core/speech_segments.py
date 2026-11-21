"""把故事分页正文转为安全的旁白/人物语音片段。"""
from __future__ import annotations

import re

from .models import Ledger, PersonRecord, SpeechSegment


_QUOTED_TEXT = re.compile(r"[“「『\"]([^”」』\"]{1,500})[”」』\"]")
_SPEECH_VERB = r"(?:轻声|低声|笑着|冷冷地|认真地|突然|小声|大声)?(?:说|问|回答|喊道|开口|嘟囔|提醒|解释|反问|追问|叫道|说道)"


def _visible_people(ledger: Ledger, path_id: str) -> list[PersonRecord]:
    people = [
        person
        for person in ledger.persons
        if ledger.scope_matches(person.path_scope, path_id)
        or any(ledger.scope_matches(scope, path_id) for scope in person.path_scopes)
    ]
    return sorted(people, key=lambda person: len(person.name or ""), reverse=True)


def _resolve_speaker(
    before: str, after: str, people: list[PersonRecord]
) -> PersonRecord | None:
    before_tail = before[-72:]
    after_head = after[:72]
    for person in people:
        names = [person.name, *person.aliases]
        for raw_name in names:
            name = str(raw_name or "").strip()
            if len(name) < 2:
                continue
            escaped = re.escape(name)
            before_pattern = rf"{escaped}[^，。！？；\n]{{0,10}}{_SPEECH_VERB}\s*[：:]?$"
            after_pattern = rf"^[，。！？；\s]*{escaped}[^，。！？；\n]{{0,10}}{_SPEECH_VERB}"
            if re.search(before_pattern, before_tail) or re.search(after_pattern, after_head):
                return person
    return None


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
        for match in _QUOTED_TEXT.finditer(page_text):
            before = page_text[: match.start()]
            after = page_text[match.end() :]
            speaker = _resolve_speaker(before, after, people)
            if page_text[cursor : match.start()].strip():
                pieces.append((page_text[cursor : match.start()].strip(), None))
            quote_text = match.group(1).strip()
            if quote_text:
                pieces.append((quote_text, speaker.person_id if speaker else None))
            cursor = match.end()

        if page_text[cursor:].strip():
            pieces.append((page_text[cursor:].strip(), None))
        if not pieces and page_text.strip():
            pieces.append((page_text.strip(), None))

        # 合并相邻旁白片段，避免每个标点都变成一次 TTS 调用。
        merged: list[tuple[str, str | None]] = []
        for text, character_id in pieces:
            if merged and character_id is None and merged[-1][1] is None:
                merged[-1] = (merged[-1][0] + text, None)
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
