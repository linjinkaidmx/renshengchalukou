"""语音与台词分镜领域模型。"""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel


class SpeechSegment(BaseModel):
    """一段可播放文本；人物声音只通过稳定 character_id 关联 Ledger。"""

    segment_id: str
    page_index: int = 0
    order: int = 0
    speaker_type: Literal["narrator", "character"] = "narrator"
    character_id: str | None = None
    speaker_name: str | None = None
    beat_type: Literal["dialogue", "action", "expression", "inner", "environment", "narration"] | None = None
    speaker_gender: Literal["female", "male", "neutral"] | None = None
    speaker_age: str | None = None
    voice_id: str | None = None
    text: str
