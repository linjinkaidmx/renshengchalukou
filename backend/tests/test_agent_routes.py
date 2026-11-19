"""验证统一到根目录 backend 后，/api/v1/agent/* 路由正常可用。"""

from __future__ import annotations

from fastapi.testclient import TestClient

from app.main import create_app
from app.story_weaver_agent.agent_runtime import ZhidaGuidedAgentRuntime


def test_unified_backend_agent_status() -> None:
    app = create_app()
    client = TestClient(app)
    resp = client.get("/api/v1/agent/status")
    assert resp.status_code == 200
    data = resp.json()
    assert "provider" in data


def test_unified_backend_guided_conversation_turn_stream(monkeypatch) -> None:
    def fake_run_guided_turn(self, payload):
        self._emit("final", reply="好的，我们开始。", ready=False)
        return {"reply": "好的，我们开始。", "ready": False}

    monkeypatch.setattr(ZhidaGuidedAgentRuntime, "run_guided_turn", fake_run_guided_turn)

    app = create_app()
    client = TestClient(app)
    resp = client.post(
        "/api/v1/agent/conversation/turn/stream",
        json={"messages": [{"role": "user", "content": "我想体验裸辞创业"}]},
    )
    assert resp.status_code == 200
    assert "text/event-stream" in resp.headers.get("content-type", "")
    assert "event: status" in resp.text
    assert "event: final" in resp.text
    assert "好的，我们开始。" in resp.text
