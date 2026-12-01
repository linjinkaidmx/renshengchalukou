"""小游戏领域模型。"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Literal

from pydantic import BaseModel, Field


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


class MiniGameConfig(BaseModel):
    """附着在故事选项上的小游戏配置；没有配置时沿用原选择流程。"""

    type: str
    title: str = "过场挑战"
    config: dict[str, Any] = Field(default_factory=dict)
    failure_choice_id: str


class MiniGameSession(BaseModel):
    """小游戏服务端会话。expected_answer 与提交指纹只保存在 StoryRun 内部。"""

    session_id: str
    run_id: str
    node_id: str
    choice_id: str
    game_type: str
    title: str
    status: Literal["pending", "passed", "failed", "committed", "expired", "invalidated"] = "pending"
    challenge_payload: dict[str, Any] = Field(default_factory=dict)
    expected_answer: dict[str, Any] = Field(default_factory=dict)
    failure_choice_id: str
    result: Literal["passed", "failed"] | None = None
    resolved_choice_id: str | None = None
    next_node_id: str | None = None
    client_request_id: str
    submitted_answer_hash: str | None = None
    display_deadline: datetime | None = None
    expires_at: datetime
    created_at: datetime = Field(default_factory=_utc_now)
    completed_at: datetime | None = None

    def public_dump(self) -> dict[str, Any]:
        """仅返回前端恢复挑战所需的数据，不暴露答案和幂等指纹。"""
        data = self.model_dump(
            mode="json",
            exclude={"expected_answer", "submitted_answer_hash", "client_request_id"},
        )
        if self.status == "pending" and self.display_deadline is not None:
            deadline = (
                self.display_deadline
                if self.display_deadline.tzinfo is not None
                else self.display_deadline.replace(tzinfo=timezone.utc)
            )
            if _utc_now() >= deadline and isinstance(data.get("challenge_payload"), dict):
                payload = dict(data["challenge_payload"])
                if "sequence" in payload:
                    payload.pop("sequence", None)
                    payload["reveal_expired"] = True
                data["challenge_payload"] = payload
        return data
