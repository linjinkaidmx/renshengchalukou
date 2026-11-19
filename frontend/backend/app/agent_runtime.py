from __future__ import annotations

import json
import os
import time
import uuid
from pathlib import Path
from typing import Any, Callable

import httpx

from .tool_router import StoryWeaverToolRouter


ZHIHU_ZHIDA_URL = "https://developer.zhihu.com/v1/chat/completions"
ZHIHU_QUOTA_URL = "https://developer.zhihu.com/api/v1/quota"
ARK_DEFAULT_BASE_URL = "https://ark.cn-beijing.volces.com/api/v3"
SUPPORTED_MODELS = {"zhida-fast-1p5", "zhida-thinking-1p5", "zhida-agent"}


def configured_provider() -> str:
    raw = os.environ.get("AI_PROVIDER", "zhida").strip().lower()
    if raw in {"zhihu", "zhida"}:
        return "zhida"
    if raw in {"volcengine", "volcengine_ark", "ark"}:
        return "ark"
    if raw in {"openai", "openai-compatible", "openai_compatible", "custom"}:
        return "openai_compatible"
    return raw or "zhida"


# 入口「开始游戏」只是一句开场指令，不是用户的真实偏好。
# 模型曾把它整句抄成 story_wish，于是「还没有任何故事方向」被判成「已有锚点」，
# 首轮就直接开搜、搜索失败后把技术报错当成第一个问题抛给用户。
START_MESSAGE_MARKERS = ("开始游戏", "开始体验", "开始吧", "帮我开始")


def _looks_like_start_message(text: str) -> bool:
    compact = "".join(str(text or "").split())
    if not compact:
        return False
    return any(marker in compact for marker in START_MESSAGE_MARKERS)


def _clone(value: Any) -> Any:
    return json.loads(json.dumps(value, ensure_ascii=False, default=str))


def _drop_start_artifacts(candidate_tables: dict[str, Any]) -> dict[str, Any]:
    """把模型从「开始游戏」抄来的伪偏好清掉，避免其冒充检索锚点。"""
    user_collection = candidate_tables.get("user_collection")
    if not isinstance(user_collection, dict):
        return candidate_tables
    wish = user_collection.get("story_wish")
    if isinstance(wish, str) and _looks_like_start_message(wish):
        user_collection["story_wish"] = None
        field_meta = user_collection.get("field_meta")
        if isinstance(field_meta, dict):
            field_meta.pop("story_wish", None)
    return candidate_tables


def _restore_question_ledger(candidate_tables: dict[str, Any], previous_tables: dict[str, Any]) -> dict[str, Any]:
    """提问台账只认系统真正问过的问题。

    模型会在同一轮里先编一个问题、再把它写进 collection_meta，随后真正提问时
    被自己绊住判成「重复」，问题被丢掉、流程直接跳到检索。这里用上一轮的
    服务端台账覆盖回来，重复判定才只看用户真的见过的提问。
    """
    previous_user = previous_tables.get("user_collection") if isinstance(previous_tables, dict) else None
    previous_meta = previous_user.get("collection_meta") if isinstance(previous_user, dict) else None
    if not isinstance(previous_meta, dict):
        return candidate_tables
    user_collection = candidate_tables.get("user_collection")
    if not isinstance(user_collection, dict):
        return candidate_tables
    meta = user_collection.get("collection_meta")
    if not isinstance(meta, dict):
        meta = {}
    for key in ("asked_questions", "question_log", "question_count"):
        meta[key] = _clone(previous_meta.get(key, [] if key != "question_count" else 0))
    user_collection["collection_meta"] = meta
    return candidate_tables


class AgentRuntimeError(RuntimeError):
    def __init__(
        self,
        message: str,
        *,
        status_code: int = 503,
        error_code: str = "ZHIHU_ZHIDA_UNAVAILABLE",
        details: dict[str, Any] | None = None,
        provider: str = "zhida",
    ):
        super().__init__(message)
        self.status_code = status_code
        self.error_code = error_code
        self.details = details or {}
        self.provider = provider


class ZhidaAgentRuntime:
    """Configurable Chat Completions agent loop backed by Story Weaver tools.

    Zhida keeps its timestamp header and quota endpoint. Other providers use
    the OpenAI-compatible Chat Completions contract with a configurable base
    URL, API key and model. The model emits a constrained JSON action; Python
    executes the registered Story Weaver function and returns the real result.
    """

    REQUIRED_TOOLS = (
        "get_intent_cards",
        "validate_intent",
        "search_story_materials",
        "build_story_openings",
    )
    ALLOWED_TOOLS = frozenset((*REQUIRED_TOOLS, "start_story", "get_story_state"))

    def __init__(
        self,
        tool_router: StoryWeaverToolRouter,
        *,
        access_secret: str | None = None,
        api_key: str | None = None,
        provider: str | None = None,
        base_url: str | None = None,
        model: str | None = None,
        timeout_seconds: int | None = None,
        max_turns: int | None = None,
        http_client: httpx.Client | None = None,
        trace_path: str | Path | None = None,
        event_callback: Callable[[dict[str, Any]], None] | None = None,
    ) -> None:
        self.tool_router = tool_router
        self.provider = configured_provider() if provider is None else provider.strip().lower()
        if self.provider in {"zhihu", "zhida"}:
            self.provider = "zhida"
            self.access_secret = (
                access_secret if access_secret is not None
                else os.environ.get("ZHIHU_ACCESS_SECRET", "")
            ).strip()
            self.api_key = self.access_secret
            self.base_url = "https://developer.zhihu.com/v1"
            self.chat_url = ZHIHU_ZHIDA_URL
            self.model = (model or os.environ.get("ZHIHU_ZHIDA_MODEL") or "zhida-fast-1p5").strip()
            if self.model not in SUPPORTED_MODELS:
                raise AgentRuntimeError(
                    f"不支持的知乎直答模型：{self.model}",
                    status_code=500,
                    error_code="ZHIHU_ZHIDA_MODEL_INVALID",
                    details={"supported_models": sorted(SUPPORTED_MODELS)},
                )
        else:
            if self.provider in {"volcengine", "volcengine_ark"}:
                self.provider = "ark"
            if self.provider in {"openai", "openai-compatible", "custom"}:
                self.provider = "openai_compatible"
            protocol = os.environ.get("AI_PROTOCOL", "openai").strip().lower()
            if protocol not in {"openai", "openai_compatible", "chat_completions"}:
                raise AgentRuntimeError(
                    f"当前 AI_PROTOCOL={protocol} 尚未接入；目前支持 OpenAI Chat Completions 兼容协议。",
                    status_code=500,
                    error_code="AI_PROTOCOL_UNSUPPORTED",
                    provider=self.provider,
                )
            self.base_url = (
                base_url
                or os.environ.get("AI_BASE_URL", "").strip()
                or (ARK_DEFAULT_BASE_URL if self.provider == "ark" else "")
            ).rstrip("/")
            self.chat_url = f"{self.base_url}/chat/completions" if self.base_url else ""
            self.api_key = (
                api_key
                or access_secret
                or os.environ.get("AI_API_KEY", "")
                or (os.environ.get("ARK_API_KEY", "") if self.provider == "ark" else "")
            ).strip()
            # Keep this alias for the existing error-stream redaction path.
            self.access_secret = self.api_key
            self.model = (
                model
                or os.environ.get("AI_MODEL", "")
                or (os.environ.get("ARK_MODEL", "") if self.provider == "ark" else "")
            ).strip()
        self.timeout_seconds = timeout_seconds or int(
            os.environ.get("AI_TIMEOUT_SECONDS")
            or os.environ.get("ZHIHU_ZHIDA_TIMEOUT_SECONDS", "120")
        )
        self.max_turns = max_turns or int(
            os.environ.get("AI_MAX_TURNS")
            or os.environ.get("ZHIHU_ZHIDA_MAX_TURNS", "10")
        )
        self._owns_client = http_client is None
        self.client = http_client or httpx.Client(timeout=httpx.Timeout(self.timeout_seconds))
        self.trace_path = Path(
            trace_path or Path(__file__).resolve().parents[1] / "logs" / "ai-agent-runtime.jsonl"
        )
        self.trace_path.parent.mkdir(parents=True, exist_ok=True)
        self.request_trace: list[dict[str, Any]] = []
        self.tool_trace: list[dict[str, Any]] = []
        self.event_callback = event_callback

    def _emit(self, event: str, **payload: Any) -> None:
        if self.event_callback is not None:
            self.event_callback({"event": event, **payload})

    @staticmethod
    def provider_status() -> dict[str, Any]:
        provider = configured_provider()
        if provider == "zhida":
            secret_present = bool(os.environ.get("ZHIHU_ACCESS_SECRET", "").strip())
            model = os.environ.get("ZHIHU_ZHIDA_MODEL", "zhida-fast-1p5").strip()
            return {
                "provider": "zhida",
                "protocol": "zhihu_zhida",
                "configured": secret_present,
                "secret_present": secret_present,
                "model": model,
                "base_url": "https://developer.zhihu.com/v1",
                "endpoint": ZHIHU_ZHIDA_URL,
            }
        if provider in {"volcengine", "volcengine_ark"}:
            provider = "ark"
        if provider in {"openai", "openai-compatible", "custom"}:
            provider = "openai_compatible"
        base_url = (
            os.environ.get("AI_BASE_URL", "").strip()
            or (ARK_DEFAULT_BASE_URL if provider == "ark" else "")
        ).rstrip("/")
        secret_present = bool(
            os.environ.get("AI_API_KEY", "").strip()
            or (os.environ.get("ARK_API_KEY", "").strip() if provider == "ark" else "")
        )
        model = (
            os.environ.get("AI_MODEL", "").strip()
            or (os.environ.get("ARK_MODEL", "").strip() if provider == "ark" else "")
        )
        return {
            "provider": provider,
            "protocol": "openai_compatible",
            "configured": bool(secret_present and base_url and model),
            "secret_present": secret_present,
            "model": model,
            "base_url": base_url,
            "endpoint": f"{base_url}/chat/completions" if base_url else None,
        }

    def _headers(self) -> dict[str, str]:
        if not self.api_key:
            if self.provider == "zhida":
                raise AgentRuntimeError(
                    "后端尚未配置 ZHIHU_ACCESS_SECRET。请在知乎数据开放平台创建 Access Secret，并配置到运行 FastAPI 的后端环境变量。",
                    status_code=503,
                    error_code="ZHIHU_ACCESS_SECRET_MISSING",
                    provider=self.provider,
                )
            raise AgentRuntimeError(
                "后端尚未配置 AI_API_KEY。请在对应模型供应商创建 API Key，并配置到运行 FastAPI 的后端环境变量。",
                status_code=503,
                error_code="AI_API_KEY_MISSING",
                provider=self.provider,
            )
        headers = {
            "Authorization": f"Bearer {self.api_key}",
            "Content-Type": "application/json",
            "Accept": "application/json",
        }
        if self.provider == "zhida":
            headers["X-Request-Timestamp"] = str(int(time.time()))
        return headers

    def _response_error(self, response: httpx.Response) -> AgentRuntimeError:
        return AgentRuntimeError(
            f"{self.provider} 模型 API 请求失败。",
            status_code=502,
            error_code="AI_PROVIDER_HTTP_ERROR",
            details={"http_status": response.status_code, "provider": self.provider},
            provider=self.provider,
        )

    def _chat(self, messages: list[dict[str, str]]) -> dict[str, Any]:
        headers = self._headers()
        started = time.perf_counter()
        if not self.chat_url or not self.model:
            raise AgentRuntimeError(
                "AI_BASE_URL 或 AI_MODEL 尚未配置。",
                status_code=503,
                error_code="AI_PROVIDER_CONFIG_MISSING",
                provider=self.provider,
            )
        request_id = f"{self.provider}-" + uuid.uuid4().hex
        try:
            response = self.client.post(
                self.chat_url,
                headers=headers,
                json={"model": self.model, "messages": messages, "stream": False},
            )
        except httpx.HTTPError as exc:
            duration_ms = round((time.perf_counter() - started) * 1000, 2)
            self.request_trace.append({
                "request_id": request_id,
                "model": self.model,
                "duration_ms": duration_ms,
                "ok": False,
                "error_type": type(exc).__name__,
            })
            raise AgentRuntimeError(
                f"连接 {self.provider} 模型 API 失败。",
                status_code=502,
                error_code="AI_PROVIDER_CONNECTION_FAILED",
                details={"request_id": request_id, "duration_ms": duration_ms},
                provider=self.provider,
            ) from exc

        duration_ms = round((time.perf_counter() - started) * 1000, 2)
        if response.is_error:
            self.request_trace.append({
                "request_id": request_id,
                "model": self.model,
                "duration_ms": duration_ms,
                "ok": False,
                "http_status": response.status_code,
            })
            raise self._response_error(response)

        try:
            payload = response.json()
        except ValueError as exc:
            raise AgentRuntimeError(
                f"{self.provider} 模型 API 返回了无法解析的 JSON。",
                status_code=502,
                error_code="AI_PROVIDER_INVALID_RESPONSE",
                details={"request_id": request_id, "response_preview": response.text[:1000]},
                provider=self.provider,
            ) from exc

        if self.provider == "zhida" and isinstance(payload, dict) and payload.get("Code") not in (None, 0, "0"):
            self.request_trace.append({
                "request_id": request_id,
                "model": self.model,
                "duration_ms": duration_ms,
                "ok": False,
                "zhihu_code": payload.get("Code"),
                "zhihu_message": payload.get("Message"),
            })
            raise AgentRuntimeError(
                str(payload.get("Message") or "知乎直答 API 返回业务错误。"),
                status_code=502,
                error_code="ZHIHU_ZHIDA_API_ERROR",
                details={"request_id": request_id, "zhihu_code": payload.get("Code")},
                provider=self.provider,
            )

        choices = payload.get("choices") if isinstance(payload, dict) else None
        if not isinstance(choices, list) or not choices:
            raise AgentRuntimeError(
                f"{self.provider} 模型 API 响应缺少 choices。",
                status_code=502,
                error_code="AI_PROVIDER_INVALID_RESPONSE",
                details={"request_id": request_id},
                provider=self.provider,
            )
        message = choices[0].get("message") or {}
        content = message.get("content")
        if isinstance(content, list):
            content = "".join(
                item.get("text", "")
                for item in content
                if isinstance(item, dict) and item.get("type") == "text"
            )
        if not isinstance(content, str) or not content.strip():
            raise AgentRuntimeError(
                f"{self.provider} 模型 API 没有返回可用的 assistant.content。",
                status_code=502,
                error_code="AI_PROVIDER_EMPTY_RESPONSE",
                details={"request_id": request_id},
                provider=self.provider,
            )

        self.request_trace.append({
            "request_id": request_id,
            "model": payload.get("model") or self.model,
            "duration_ms": duration_ms,
            "ok": True,
            "response_id": payload.get("id"),
            "finish_reason": choices[0].get("finish_reason"),
            "usage": payload.get("usage"),
        })
        self._emit(
            "model_turn",
            request_id=request_id,
            model=payload.get("model") or self.model,
            duration_ms=duration_ms,
            usage=payload.get("usage"),
        )
        return {
            "content": content.strip(),
            "request_id": request_id,
            "model": payload.get("model") or self.model,
            "duration_ms": duration_ms,
            "usage": payload.get("usage"),
            "finish_reason": choices[0].get("finish_reason"),
        }

    @staticmethod
    def _parse_json_object(content: str) -> dict[str, Any] | None:
        text = content.strip()
        decoder = json.JSONDecoder()
        for index, char in enumerate(text):
            if char != "{":
                continue
            try:
                value, _ = decoder.raw_decode(text[index:])
            except json.JSONDecodeError:
                continue
            if isinstance(value, dict):
                return value
        return None

    @staticmethod
    def _bounded_tool_result(payload: dict[str, Any], limit: int = 24000) -> str:
        encoded = json.dumps(payload, ensure_ascii=False, default=str)
        if len(encoded) <= limit:
            return encoded
        return json.dumps({
            "ok": payload.get("ok"),
            "tool": payload.get("tool"),
            "truncated": True,
            "preview": encoded[: limit - 300],
            "notice": "完整结果已写入后端工具日志；此处只向模型提供截断预览。",
        }, ensure_ascii=False)

    def _write_trace(self, record: dict[str, Any]) -> None:
        with self.trace_path.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(record, ensure_ascii=False, default=str) + "\n")

    def quota(self, api_ids: str = "zhida_openai,zhihu_search") -> dict[str, Any]:
        if self.provider != "zhida":
            raise AgentRuntimeError(
                "当前模型供应商的额度需要在对应控制台查询；此接口仅查询知乎开放平台额度。",
                status_code=501,
                error_code="PROVIDER_QUOTA_UNSUPPORTED",
                provider=self.provider,
            )
        headers = self._headers()
        started = time.perf_counter()
        try:
            response = self.client.get(
                ZHIHU_QUOTA_URL,
                headers=headers,
                params={"APIIDs": api_ids},
            )
        except httpx.HTTPError as exc:
            raise AgentRuntimeError(
                "连接知乎额度查询 API 失败。",
                status_code=502,
                error_code="ZHIHU_QUOTA_CONNECTION_FAILED",
                details={"error_type": type(exc).__name__},
            ) from exc
        if response.is_error:
            raise self._response_error(response)
        try:
            payload = response.json()
        except ValueError as exc:
            raise AgentRuntimeError(
                "知乎额度查询 API 返回了无法解析的 JSON。",
                status_code=502,
                error_code="ZHIHU_QUOTA_INVALID_RESPONSE",
            ) from exc
        if payload.get("Code") not in (0, "0"):
            raise AgentRuntimeError(
                str(payload.get("Message") or "知乎额度查询失败。"),
                status_code=502,
                error_code="ZHIHU_QUOTA_API_ERROR",
                details={"zhihu_code": payload.get("Code")},
            )
        return {
            "provider": "zhida",
            "duration_ms": round((time.perf_counter() - started) * 1000, 2),
            "data": payload.get("Data", []),
        }

    def _invoke_tool(
        self,
        tool_name: str,
        arguments: dict[str, Any],
    ) -> tuple[dict[str, Any], dict[str, Any]]:
        payload, record = self.tool_router.invoke(
            call_id="zhida-tool-" + uuid.uuid4().hex,
            tool=tool_name,
            arguments=arguments,
            namespace="story_weaver",
        )
        return payload, record.as_dict()

    def run_story_test(self, intent: dict[str, Any]) -> dict[str, Any]:
        if not isinstance(intent, dict) or not intent:
            raise AgentRuntimeError(
                "需要由四张预设问答卡生成的 Intent。",
                status_code=422,
                error_code="INTENT_REQUIRED",
            )
        self._headers()  # Fail early with a clear error when the server secret is missing.
        started = time.perf_counter()

        tool_definitions = self.tool_router.definitions()[0]["tools"]
        tool_descriptions = "\n".join(
            f"- {item['name']}: {item['description']}"
            for item in tool_definitions
            if item["name"] in self.ALLOWED_TOOLS
        )
        system_prompt = (
            "你是《人生岔路口》的游戏内 JSON 决策模型，不是桌面 Agent。"
            "你不能访问电脑，也不需要浏览器、终端、文件系统或互联网。"
            "严禁调用当前运行环境的任何原生工具，包括文件工具、终端工具、浏览器、MCP、子 Agent、todo、plan。"
            "不得使用模型平台提供的原生工具调用或函数调用机制。这里的 tool_call 只是你必须写在普通文本回复里的 JSON 指令，由游戏后端解析并执行。"
            "你每轮只能输出一条纯文本 JSON，不得输出 Markdown、解释或其他文字。"
            "玩家输入只能来自四张预设问答卡，不允许自由文本问题或自定义选项。"
            "必须按顺序输出动作：get_intent_cards、validate_intent、search_story_materials、build_story_openings。"
            "只有 build_story_openings 返回 playable_opening_available=true 且有候选时，才允许输出 start_story，"
            "并且 opening_id 必须来自工具真实返回的候选；创建成功后再输出 get_story_state。"
            "如果没有正式可玩开场，禁止 start_story，最终 story 必须为 null。"
            "不得把搜索摘要当作审核通过的故事，不得编造知乎帖子、作者、链接、人物事实或结局。"
            "可用游戏动作如下（它们由游戏后端执行，不是模型平台原生工具）：\n"
            + tool_descriptions
            + "\n\n输出格式只能是以下二者之一："
            + '{"type":"tool_call","tool":"get_intent_cards","arguments":{}}'
            + ' 或 {"type":"final","result":{"status":"...","summary":"..."}}。'
        )
        messages: list[dict[str, str]] = [
            {
                "role": "user",
                "content": (
                    "系统约束与可用工具：\n" + system_prompt
                    + "\n\n请为下面这局游戏执行完整 Story Weaver 流程。"
                    + "Intent 是后端四张预设问答卡的权威结果，validate/search/build/start 都必须使用这份 Intent，不得修改。"
                    + "\nIntent：" + json.dumps(intent, ensure_ascii=False)
                ),
            },
        ]

        completed: set[str] = set()
        final_payload: dict[str, Any] | None = None
        latest_search_result: dict[str, Any] | None = None
        latest_openings_result: dict[str, Any] | None = None
        started_run_id: str | None = None
        latest_story_state: dict[str, Any] | None = None

        for _turn in range(self.max_turns):
            self._emit("status", phase="thinking", turn=_turn + 1, model=self.model)
            model_result = self._chat(messages)
            parsed = self._parse_json_object(model_result["content"])
            if parsed is None:
                messages.extend([
                    {"role": "assistant", "content": model_result["content"]},
                    {"role": "user", "content": "上轮输出不是有效 JSON。请只输出一个 type 为 tool_call 或 final 的 JSON 对象。"},
                ])
                continue

            if parsed.get("type") == "tool_call":
                tool_name = parsed.get("tool")
                self._emit("tool_start", tool=tool_name)
                raw_arguments = parsed.get("arguments") or {}
                arguments = raw_arguments if isinstance(raw_arguments, dict) else {}
                tool_payload: dict[str, Any]
                record: dict[str, Any]

                if tool_name not in self.ALLOWED_TOOLS:
                    tool_payload = {
                        "ok": False, "tool": tool_name,
                        "error": {"error_code": "TOOL_NOT_ALLOWED", "message": "该工具不在本轮允许调用的清单中。"},
                    }
                    record = {"tool": tool_name, "arguments": arguments, "status": "rejected", "duration_ms": 0, "result": tool_payload}
                else:
                    expected = next((name for name in self.REQUIRED_TOOLS if name not in completed), None)
                    rejection: dict[str, Any] | None = None

                    if tool_name in self.REQUIRED_TOOLS and tool_name != expected:
                        rejection = {"error_code": "TOOL_ORDER_VIOLATION", "message": f"下一步必须先调用 {expected}。"}
                    elif tool_name == "start_story" and not (
                        latest_openings_result
                        and latest_openings_result.get("playable_opening_available")
                        and latest_openings_result.get("candidates")
                    ):
                        rejection = {"error_code": "NO_APPROVED_OPENING", "message": "没有通过正式素材门禁的可玩开场，禁止创建故事。"}
                    elif tool_name == "get_story_state" and not started_run_id:
                        rejection = {"error_code": "STORY_NOT_STARTED", "message": "必须先由 Story Weaver start_story 创建真实故事局。"}

                    if rejection:
                        tool_payload = {"ok": False, "tool": tool_name, "error": rejection}
                        record = {"tool": tool_name, "arguments": arguments, "status": "rejected", "duration_ms": 0, "result": tool_payload}
                    else:
                        if tool_name == "get_intent_cards":
                            fixed_arguments: dict[str, Any] = {}
                        elif tool_name in {"validate_intent", "search_story_materials", "build_story_openings"}:
                            fixed_arguments = {"intent": intent}
                            if tool_name == "search_story_materials":
                                count = arguments.get("count", 5)
                                try:
                                    count = int(count)
                                except (TypeError, ValueError):
                                    count = 5
                                fixed_arguments["count"] = max(1, min(10, count))
                        elif tool_name == "start_story":
                            opening_id = str(arguments.get("opening_id") or "")
                            allowed_ids = {
                                item.get("opening_id")
                                for item in (latest_openings_result or {}).get("candidates", [])
                            }
                            if opening_id not in allowed_ids:
                                tool_payload = {
                                    "ok": False, "tool": tool_name,
                                    "error": {
                                        "error_code": "OPENING_NOT_IN_SKILL_RESULTS",
                                        "message": "opening_id 不在 Story Weaver 实际返回的候选中。",
                                    },
                                }
                                record = {"tool": tool_name, "arguments": {"opening_id": opening_id}, "status": "rejected", "duration_ms": 0, "result": tool_payload}
                                self.tool_trace.append(record)
                                self._emit("tool_result", tool=tool_name, ok=False, status="rejected", duration_ms=0)
                                messages.extend([
                                    {"role": "assistant", "content": model_result["content"]},
                                    {"role": "user", "content": "真实 Story Weaver 工具执行结果 JSON：\n" + self._bounded_tool_result(tool_payload)},
                                ])
                                continue
                            fixed_arguments = {"intent": intent, "opening_id": opening_id}
                        else:  # get_story_state
                            fixed_arguments = {"run_id": started_run_id}

                        tool_payload, record = self._invoke_tool(tool_name, fixed_arguments)
                        if tool_name in self.REQUIRED_TOOLS:
                            # A required step is complete once the real Python tool has been invoked
                            # and its success/failure result has been returned to the model.
                            completed.add(tool_name)
                        if tool_name == "search_story_materials":
                            latest_search_result = tool_payload.get("result") if tool_payload.get("ok") else None
                        elif tool_name == "build_story_openings":
                            latest_openings_result = tool_payload.get("result") if tool_payload.get("ok") else None
                        elif tool_name == "start_story" and tool_payload.get("ok"):
                            story_run = (tool_payload.get("result") or {}).get("run") or {}
                            started_run_id = story_run.get("run_id")
                        elif tool_name == "get_story_state" and tool_payload.get("ok"):
                            latest_story_state = tool_payload.get("result")

                self.tool_trace.append(record)
                self._emit(
                    "tool_result",
                    tool=tool_name,
                    ok=bool(tool_payload.get("ok")),
                    status=record.get("status"),
                    duration_ms=record.get("duration_ms", 0),
                )
                messages.extend([
                    {"role": "assistant", "content": model_result["content"]},
                    {"role": "user", "content": "真实 Story Weaver 工具执行结果 JSON：\n" + self._bounded_tool_result(tool_payload)},
                ])
                continue

            if parsed.get("type") == "final":
                missing = [name for name in self.REQUIRED_TOOLS if name not in completed]
                playable = bool(
                    latest_openings_result
                    and latest_openings_result.get("playable_opening_available")
                    and latest_openings_result.get("candidates")
                )
                if missing or (playable and (not started_run_id or not latest_story_state)):
                    messages.extend([
                        {"role": "assistant", "content": model_result["content"]},
                        {
                            "role": "user",
                            "content": "不能提前结束。缺少工具步骤：" + json.dumps(missing, ensure_ascii=False)
                            + ("；还必须调用 start_story 和 get_story_state。" if playable and (not started_run_id or not latest_story_state) else ""),
                        },
                    ])
                    continue
                final_payload = parsed.get("result") if isinstance(parsed.get("result"), dict) else {}
                break

            messages.extend([
                {"role": "assistant", "content": model_result["content"]},
                {"role": "user", "content": 'JSON 的 type 无效。请只输出 {"type":"tool_call",...} 或 {"type":"final",...}。'},
            ])

        if final_payload is None:
            raise AgentRuntimeError(
                f"{self.provider} Agent 超过最大轮数仍未完成 Story Weaver 工具流程。",
                status_code=502,
                error_code="AI_AGENT_MAX_TURNS",
                details={"model": self.model, "turns": len(self.request_trace), "completed_tools": sorted(completed)},
                provider=self.provider,
            )

        validated_intent = intent
        for item in self.tool_trace:
            if item.get("tool") == "validate_intent" and item.get("status") == "completed":
                result = (item.get("result") or {}).get("result") or {}
                validated_intent = result.get("intent") or intent
                break

        playable = bool(
            latest_openings_result
            and latest_openings_result.get("playable_opening_available")
            and latest_openings_result.get("candidates")
        )
        story = latest_story_state.get("run") if latest_story_state else None
        search_record = next((item for item in self.tool_trace if item.get("tool") == "search_story_materials"), {})
        status = "ready" if story and playable else (
            "screening_failed" if search_record.get("status") == "failed"
            else "blocked_no_approved_opening" if latest_openings_result and not playable
            else "intent_validated_no_story"
        )

        source_screening = {
            "queries": (latest_search_result or {}).get("queries", []),
            "candidate_count": (latest_search_result or {}).get("candidate_count", 0),
            "candidates": (latest_search_result or {}).get("candidates", []),
            "notice": (latest_search_result or {}).get("notice") or (search_record.get("error") or {}).get("message"),
            "tool_succeeded": latest_search_result is not None,
        }
        opening_screening = {
            "playable_opening_available": bool((latest_openings_result or {}).get("playable_opening_available")),
            "candidates": (latest_openings_result or {}).get("candidates", []),
            "notice": (latest_openings_result or {}).get("notice"),
        }
        branch_tree = (story or {}).get("branch_tree") or {}
        visited = {
            node_id
            for playthrough in branch_tree.get("playthroughs", [])
            for node_id in playthrough.get("path", [])
        }
        unselected = [
            node for node_id, node in (branch_tree.get("nodes") or {}).items()
            if node_id not in visited
        ]
        structured_result = {
            "schema_version": "life-crossroads.agent-result.v1",
            "status": status,
            "intent": validated_intent,
            "source_screening": source_screening,
            "opening_screening": opening_screening,
            "story": story if playable else None,
            "story_bible": branch_tree.get("story_bible") if story else None,
            "consistency_ledger": branch_tree.get("consistency_ledger", []) if story else [],
            "unselected_branches": unselected,
            "model_summary": final_payload.get("summary"),
            "notice": (
                "故事已由 Story Weaver 正式素材与分支树生成。"
                if status == "ready"
                else (opening_screening.get("notice") or source_screening.get("notice")
                      or "当前没有可通过正式素材门禁的可玩故事；未使用搜索摘要或 AI 虚构内容补位。")
            ),
        }

        duration_ms = round((time.perf_counter() - started) * 1000, 2)
        output = {
            "ok": True,
            "provider": self.provider,
            "mode": "real_agent",
            "model": self.model,
            "duration_ms": duration_ms,
            "structured_result": structured_result,
            "tool_trace": self.tool_trace,
            "model_trace": self.request_trace,
            "turn_count": len(self.request_trace),
        }
        self._write_trace({
            "timestamp": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
            "provider": self.provider,
            "model": self.model,
            "duration_ms": duration_ms,
            "status": status,
            "intent": validated_intent,
            "tool_trace": self.tool_trace,
            "model_trace": self.request_trace,
        })
        self._emit("done", result=output)
        return output

    def close(self) -> None:
        if self._owns_client:
            self.client.close()




class ZhidaGuidedAgentRuntime(ZhidaAgentRuntime):
    """Dynamic Story Weaver conversation, official Zhihu CLI retrieval, and three-table screening."""

    def __init__(
        self,
        tool_router: StoryWeaverToolRouter,
        *,
        timeout_seconds: int | None = None,
        max_turns: int | None = None,
        trace_path: str | Path | None = None,
        event_callback: Callable[[dict[str, Any]], None] | None = None,
        http_client: httpx.Client | None = None,
    ) -> None:
        super().__init__(
            tool_router,
            timeout_seconds=timeout_seconds,
            max_turns=max_turns,
            trace_path=trace_path or Path(__file__).resolve().parents[1] / "logs" / "zhida-guided-agent-runtime.jsonl",
            event_callback=event_callback,
            http_client=http_client,
        )

    def run_guided_turn(self, payload: dict[str, Any]) -> dict[str, Any]:
        """Run dynamic preference clarification, official Zhihu retrieval, and three-table screening."""
        started = time.perf_counter()
        self.tool_trace = []
        self.request_trace = []

        raw_history = payload.get("messages") or []
        history: list[dict[str, str]] = []
        if isinstance(raw_history, list):
            for item in raw_history[-40:]:
                if not isinstance(item, dict):
                    continue
                role = item.get("role")
                content = str(item.get("content") or "").strip()
                if role in {"user", "assistant"} and content:
                    history.append({"role": role, "content": content})
        user_message = str(payload.get("user_message") or payload.get("user_input") or "").strip()
        if not user_message:
            user_message = next(
                (item["content"] for item in reversed(history) if item["role"] == "user"),
                "",
            )
        if not user_message and not isinstance(payload.get("three_tables"), dict):
            raise AgentRuntimeError(
                "请先描述想体验的故事方向。",
                status_code=422,
                error_code="GUIDED_USER_INPUT_REQUIRED",
                provider=self.provider,
            )

        tables = payload.get("three_tables")
        if not isinstance(tables, dict):
            tables, empty_execution = self.tool_router.service.runtime.dynamic_call("empty_three_tables")
            self.tool_trace.append({
                "tool": "empty_three_tables",
                "arguments": {},
                "status": "completed",
                "duration_ms": empty_execution.get("duration_ms", 0),
                "result": tables,
            })
        previous_tables = json.loads(json.dumps(tables, ensure_ascii=False, default=str))

        raw_candidates = payload.get("candidate_posts")
        if not isinstance(raw_candidates, list):
            raw_candidates = payload.get("candidates")
        candidate_posts = [item for item in raw_candidates if isinstance(item, dict)] if isinstance(raw_candidates, list) else []
        search_feedback = payload.get("search_feedback") if isinstance(payload.get("search_feedback"), dict) else None
        current_state = payload.get("current_state") if isinstance(payload.get("current_state"), dict) else None
        try:
            select_count = max(1, min(30, int(payload.get("select_count", 5))))
        except (TypeError, ValueError):
            select_count = 5
        try:
            count_per_query = max(1, min(10, int(payload.get("count_per_query", 5))))
        except (TypeError, ValueError):
            count_per_query = 5
        seed = payload.get("seed")

        try:
            skill_instructions, skill_runtime_info = self.tool_router.service.runtime.load_skill_instructions()
        except Exception as exc:
            raise AgentRuntimeError(
                "当前 AI 无法加载实际生效的 Story Weaver SKILL.md。",
                status_code=500,
                error_code="STORY_WEAVER_SKILL_LOAD_FAILED",
                provider=self.provider,
                details={"error": str(exc)},
            ) from exc

        dynamic_tool_names = {
            "validate_three_tables",
            "build_search_plan",
            "search_zhihu_by_plan",
            "check_candidate_consistency",
        }
        tool_descriptions = [
            {
                "name": item["name"],
                "description": item["description"],
                "inputSchema": item["inputSchema"],
            }
            for item in self.tool_router.definitions()[0]["tools"]
            if item["name"] in dynamic_tool_names
        ]
        system_prompt = (
            "你是《人生岔路口》的 Story Weaver V4.2 引导问答与故事链 Agent。"
            "你必须遵守动态问答：根据用户完整对话和三张表判断还缺什么；每次最多提出一个最有价值的问题；"
            "不使用固定问题清单、不设固定追问次数、不为填满字段而提问；已知信息不重复问。"
            "问题价值由预期信息增益、检索重要度和用户回答成本共同决定。"
            "如果故事主题或具体处境已经足以启动检索，可以先搜索；如果缺失信息会明显改变搜索方向、硬约束或候选资格，再追问。"
            "检索后可以根据母问题、候选质量和故事性命中情况决定是否再问一个高价值问题。"
            "不询问与故事检索无关的用户真实姓名、现实身份、联系方式、医疗档案等个人档案。"
            "你必须维护 user_collection、character_facts、state_timeline 和 causality_ledger。"
            "表一只记录用户希望体验的故事偏好；表二只记录来源作者的稳定人物基准事实，必须按 author_id 隔离；"
            "表三记录有事件、时间、原因和原文证据的状态变化。source_explicit 硬事实必须有 source_post_id 和 evidence；"
            "model_inference 不得作为硬事实。不同作者的经历不能直接合并为同一个人。"
            "每个候选帖子必须拆成独立事件片段，逐片段分别执行表一偏好、表二人物事实、表三状态连续性判断。"
            "HARD_CONFLICT 淘汰；VALID_TRANSITION 可以接续；CONTEXTUAL_DIFFERENCE 保留为不同情境；"
            "NEEDS_REVIEW 进入待审核；UNKNOWN 不得靠猜测补齐。"
            "只有 full_text_status=full 且存在完整正文时，才可提取人物硬事实、状态变化和事件片段。"
            "summary_only 只能用于标题/摘要初筛，不得从摘要编造事实、状态、时间、因果或事件证据。"
            "搜索由本项目 Story Weaver 检索流程执行：先从表一生成 1—3 条初始查询，再通过官方知乎 CLI 的 question recommend 发现母问题，"
            "结合母问题扩展查询，最多 8 条去重查询，再执行知乎搜索并去重。搜索结果必须保留 URL、作者、摘要、matched_queries、母问题和降级状态。"
            "若母问题发现失败但初始查询成功，保留降级结果并标记 degraded；若检索本身失败，明确返回搜索失败，不能伪造候选。"
            "允许输出 JSON 动作：ask_user、intent_ready、needs_review。"
            "ask_user 格式：{type, question_text, target_information, internal_reason, missing_fields, options, three_tables}；"
            "question_text 必须是一条自然、简洁的问题。"
            "options 必须是 3~4 个互斥、可直接点击的具体答案，每条 4~16 个字、不要编号、不要问句，"
            "覆盖这一步最常见的几种选择（例如「裸辞回老家」「先在职考」「换城市不换行」）；"
            "用户默认靠点选回答，所以每个选项都要能独立构成一句完整的回答。"
            "用户可能几乎不输入文字，因此不要问需要长篇描述才能回答的问题。"
            "intent_ready 格式：{type, message, three_tables, candidate_extractions?}。candidate_extractions 按 content_id 关联候选，只允许针对完整正文候选提取。"
            "needs_review 格式：{type, message, reason}。只输出一个 JSON 对象。"
            "Story Weaver Python 工具：" + json.dumps(tool_descriptions, ensure_ascii=False)
            + "\n\n【当前实际加载的 Story Weaver SKILL.md｜版本 "
            + str(skill_runtime_info.get("version") or "unknown") + "】\n" + skill_instructions
        )

        # 入口指令只用来触发流程，不能当成历史里的偏好描述喂给模型
        history_for_model = [
            item for item in history
            if not (item["role"] == "user" and _looks_like_start_message(item["content"]))
        ]
        if history_for_model and history_for_model[-1]["role"] == "user":
            history_for_model = history_for_model[:-1]
        is_start_turn = _looks_like_start_message(user_message)

        def model_call(context: dict[str, Any], phase: str) -> dict[str, Any] | None:
            model_messages = [{"role": "system", "content": system_prompt}]
            model_messages.extend(history_for_model[-24:])
            model_messages.append({"role": "user", "content": json.dumps(context, ensure_ascii=False, default=str)})
            self._emit("status", phase=phase, model=self.model)
            result = self._chat(model_messages)
            return self._parse_json_object(result["content"])

        def invoke_skill_tool(name: str, arguments: dict[str, Any]) -> dict[str, Any]:
            self._emit("tool_start", tool=name)
            tool_payload, record = self.tool_router.invoke(
                call_id="story-weaver-v42-" + uuid.uuid4().hex,
                tool=name,
                arguments=arguments,
                namespace="story_weaver",
            )
            trace = record.as_dict()
            self.tool_trace.append(trace)
            self._emit(
                "tool_result",
                tool=name,
                ok=bool(tool_payload.get("ok")),
                status=trace.get("status"),
                duration_ms=trace.get("duration_ms", 0),
            )
            return tool_payload

        def dynamic_call(name: str, *args: Any) -> dict[str, Any]:
            result, execution = self.tool_router.service.runtime.dynamic_call(name, *args)
            self.tool_trace.append({
                "tool": name,
                "arguments": {"argument_count": len(args)},
                "status": "completed",
                "duration_ms": execution.get("duration_ms", 0),
                "result": result,
            })
            return result

        intent_payload: dict[str, Any] | None = None

        def finish(action: str, status: str, message: str, **extra: Any) -> dict[str, Any]:
            result = {
                "ok": True,
                "provider": self.provider,
                "model": self.model,
                "skill": skill_runtime_info,
                "intent": extra.pop("intent", intent_payload),
                "action": action,
                "status": status,
                "assistant_message": message,
                "three_tables": extra.pop("three_tables", tables),
                "material_library": extra.pop("material_library", None),
                "tool_trace": self.tool_trace,
                "model_trace": self.request_trace,
                **extra,
            }
            result["duration_ms"] = round((time.perf_counter() - started) * 1000, 2)
            result["turn_count"] = len(self.request_trace)
            self._write_trace({
                "timestamp": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
                "provider": self.provider,
                "model": self.model,
                "duration_ms": result["duration_ms"],
                "action": action,
                "status": status,
                "tool_trace": self.tool_trace,
                "model_trace": self.request_trace,
            })
            self._emit("done", result=result)
            return result

        def compact_candidates(items: list[dict[str, Any]], limit: int = 12) -> list[dict[str, Any]]:
            compact = []
            for item in items[:limit]:
                row = {
                    key: item.get(key)
                    for key in (
                        "source_id", "content_id", "question_id", "title", "author_id",
                        "author_name", "url", "source_url", "published_at", "updated_at",
                        "full_text_status", "search_summary", "matched_queries",
                        "vote_up_count", "comment_count",
                    )
                    if item.get(key) is not None
                }
                if item.get("full_text_status") == "full" and item.get("full_text"):
                    row["full_text"] = str(item["full_text"])[:18000]
                if isinstance(item.get("extraction"), dict):
                    row["extraction"] = item["extraction"]
                compact.append(row)
            return compact

        def merge_candidates(*groups: list[dict[str, Any]]) -> list[dict[str, Any]]:
            merged: dict[str, dict[str, Any]] = {}
            order: list[str] = []
            for group in groups:
                for item in group:
                    if not isinstance(item, dict):
                        continue
                    key = str(item.get("content_id") or item.get("source_id") or item.get("url") or "")
                    if not key:
                        continue
                    if key not in merged:
                        merged[key] = {}
                        order.append(key)
                    old = merged[key]
                    incoming = dict(item)
                    # Never let a summary-only duplicate overwrite a full-text record.
                    if old.get("full_text_status") == "full" and incoming.get("full_text_status") != "full":
                        incoming.pop("full_text", None)
                        incoming.pop("full_text_status", None)
                    old.update(incoming)
            return [merged[key] for key in order]

        def validate_and_record(candidate_tables: dict[str, Any]) -> tuple[dict[str, Any] | None, dict[str, Any] | None]:
            validation = invoke_skill_tool("validate_three_tables", {"three_tables": candidate_tables})
            if not validation.get("ok"):
                return None, validation
            validation_payload = validation.get("result") or {}
            validated = validation_payload.get("three_tables") or candidate_tables
            if validation_payload.get("valid") is False:
                return None, {"ok": False, "error": validation_payload}
            recorded = dynamic_call("record_collection_turn", previous_tables, validated, user_message)
            if not recorded.get("ok"):
                return None, {"ok": False, "error": recorded}
            return recorded.get("three_tables") or validated, None

        def return_question(
            question_action: dict[str, Any],
            validated_tables: dict[str, Any],
            *,
            feedback: dict[str, Any] | None = None,
            candidates: list[dict[str, Any]] | None = None,
            plan: dict[str, Any] | None = None,
            search_result: dict[str, Any] | None = None,
        ) -> dict[str, Any] | None:
            question_text = str(question_action.get("question_text") or question_action.get("question") or "").strip()
            target_information = question_action.get("target_information") or question_action.get("missing_fields") or []
            if isinstance(target_information, str):
                target_information = [target_information]
            if not question_text or question_text.count("？") + question_text.count("?") > 1:
                return None
            raw_options = (
                question_action.get("options")
                or question_action.get("option_list")
                or question_action.get("choices")
                or question_action.get("suggested_answers")
                or []
            )
            if isinstance(raw_options, str):
                raw_options = [raw_options]
            question_options: list[str] = []
            if isinstance(raw_options, list):
                for item in raw_options:
                    if isinstance(item, dict):
                        item = item.get("label") or item.get("text") or item.get("value") or ""
                    option = str(item or "").strip().strip("“”\"'、，。；")
                    option = option.lstrip("0123456789.、）) ").strip()
                    if 2 <= len(option) <= 24 and option not in question_options:
                        question_options.append(option)
            question_options = question_options[:4]
            user_collection = validated_tables.get("user_collection") or {}
            known_field_values = {
                "story_wish": user_collection.get("story_wish"),
                "story_theme": user_collection.get("story_theme"),
                "situation": user_collection.get("situation"),
                "decision_point": user_collection.get("decision_point"),
                "main_conflicts": user_collection.get("main_conflicts"),
                "desired_events": user_collection.get("desired_events"),
                "desired_directions": user_collection.get("desired_directions"),
                "required_elements": user_collection.get("required_elements"),
                "forbidden_elements": user_collection.get("forbidden_elements"),
                "setting_preference": user_collection.get("setting_preference") or user_collection.get("setting_preferences"),
                "character_constraints": user_collection.get("character_constraints"),
            }
            target_information = [
                target for target in (target_information if isinstance(target_information, list) else [])
                if not (str(target) in known_field_values and bool(known_field_values[str(target)]))
            ]
            if not target_information:
                return None
            if question_action.get("target_information") and not target_information:
                return None
            record = dynamic_call(
                "record_user_question",
                validated_tables,
                question_text,
                target_information if isinstance(target_information, list) else [],
                question_action.get("internal_reason") or question_action.get("reason"),
            )
            if not record.get("ok"):
                return finish(
                    "needs_review", "question_record_failed",
                    "AI 生成了追问，但未能写入提问记录；为避免重复提问，本轮暂停。",
                    three_tables=validated_tables,
                    question_error=record,
                )
            if record.get("duplicate"):
                return None
            updated_tables = record.get("three_tables") or validated_tables
            self._emit("status", phase="awaiting_user", question_count=record.get("question_count", 0))
            self._emit("tool_start", tool="ask_user")
            self._emit(
                "tool_result",
                tool="ask_user",
                ok=True,
                status="awaiting_user",
                option_count=len(question_options),
            )
            return finish(
                "ask_user", "awaiting_user", question_text,
                three_tables=updated_tables,
                question_text=question_text,
                question_options=question_options,
                target_information=target_information,
                internal_reason=question_action.get("internal_reason") or question_action.get("reason"),
                missing_fields=question_action.get("missing_fields") or [],
                question_count=record.get("question_count", 0),
                search_feedback=feedback,
                candidate_posts=candidates or [],
                search_plan=plan,
                search_result=search_result,
            )

        preliminary_assessment = dynamic_call("evaluate_preference_sufficiency", tables, search_feedback or {})
        preliminary_question = dynamic_call("recommend_user_question", tables, search_feedback or {})
        latest_user_text = (
            "（用户刚点击「开始游戏」，还没有提供任何故事偏好。请直接问第一个问题。）"
            if is_start_turn else user_message
        )
        conversation_context = {
            "latest_user_message": latest_user_text,
            "preliminary_preference_assessment": preliminary_assessment,
            "highest_value_question_candidate": preliminary_question,
            "current_three_tables": tables,
            "previous_search_feedback": search_feedback,
            "candidate_posts": compact_candidates(candidate_posts),
            "candidate_count": len(candidate_posts),
            "current_state": current_state,
            "select_count": select_count,
            "question_count": (tables.get("user_collection") or {}).get("collection_meta", {}).get("question_count", 0)
                if isinstance(tables.get("user_collection"), dict) else 0,
            "instruction": (
                "理解完整对话，增量更新三张表，保留已有信息，不得用空值覆盖旧值。"
                "先判断是否有一个会显著改善检索的缺口；有则输出 ask_user，只问一个问题；没有则输出 intent_ready。"
                "如果只有主题，允许先启动搜索，不必为了填字段追问。"
                + ("「开始游戏」只是入口指令，绝不能写进 story_wish 或任何偏好字段；此刻用户还没有任何故事方向，必须先问第一个问题。"
                   if is_start_turn else "")
                + "请保留 story_wish 原始自然语言表达，并为所有新提取字段尽可能提供 field_meta：source_type、strength、source_text、confidence、search_impact、confirmed。"
            ),
        }
        action = model_call(conversation_context, "understanding")
        if action is None:
            return finish(
                "needs_review", "invalid_model_output",
                "模型没有返回可解析的 Story Weaver JSON；本轮未执行搜索或素材写入。",
                error_code="GUIDED_MODEL_JSON_INVALID",
            )

        action_type = str(action.get("type") or "")
        candidate_tables = _clone(action.get("three_tables") if isinstance(action.get("three_tables"), dict) else tables)
        candidate_tables = _restore_question_ledger(candidate_tables, previous_tables)
        candidate_tables = _drop_start_artifacts(candidate_tables)

        def _has_evidence_rows(three_tables: dict[str, Any]) -> bool:
            for key in (
                "character_facts", "state_timeline", "causality_ledger",
                "event_fragments", "source_registry", "author_registry",
            ):
                rows = three_tables.get(key)
                if isinstance(rows, list) and any(isinstance(row, dict) and row for row in rows):
                    return True
                if isinstance(rows, dict) and rows:
                    return True
            return False

        def _strip_evidence_tables(source: dict[str, Any]) -> dict[str, Any]:
            return {
                key: value for key, value in source.items()
                if key not in {
                    "character_facts", "state_timeline", "causality_ledger",
                    "event_fragments", "source_registry", "author_registry",
                }
            }

        if not candidate_posts and not _has_evidence_rows(tables):
            # 还没有任何候选帖子时，表二/表三不可能有合法来源，模型塞进来的都是占位空壳，
            # 直接丢掉再校验，避免首轮就因证据表崩掉。
            candidate_tables = _strip_evidence_tables(candidate_tables)
        validated_tables, validation_error = validate_and_record(candidate_tables)
        if validation_error or validated_tables is None:
            # 结构错一次不该把用户卡死：让模型只修结构再交一次
            structure_errors = (validation_error or {}).get("error", {}).get("errors")
            retry_context = dict(conversation_context)
            retry_context["validation_error"] = structure_errors or validation_error
            retry_context["instruction"] = (
                "上一轮输出的 three_tables 未通过结构校验："
                + str(structure_errors or "结构不合法")
                + "。请只修正结构后重新输出：user_collection 保持已收集信息，"
                "character_facts、state_timeline、causality_ledger、event_fragments、"
                "source_registry、author_registry 一律输出空数组 []。"
                "仍然只输出一个 JSON 动作对象（ask_user 记得带 options）。"
            )
            retry_action = model_call(retry_context, "structure_repair")
            if isinstance(retry_action, dict):
                action = retry_action
                action_type = str(action.get("type") or action_type)
                candidate_tables = _clone(
                    action.get("three_tables")
                    if isinstance(action.get("three_tables"), dict) else tables
                )
                candidate_tables = _restore_question_ledger(candidate_tables, previous_tables)
                candidate_tables = _drop_start_artifacts(candidate_tables)
                if not candidate_posts and not _has_evidence_rows(tables):
                    candidate_tables = _strip_evidence_tables(candidate_tables)
                validated_tables, validation_error = validate_and_record(candidate_tables)
        if validation_error or validated_tables is None:
            return finish(
                "needs_review", "table_validation_failed",
                "这一轮我整理的信息格式没对上，先不往下检索。你可以直接再点一次选项，我重新整理。",
                validation_error=validation_error,
                three_tables=candidate_tables,
            )

        intent_payload = dynamic_call("build_intent", validated_tables)
        sufficiency = dynamic_call("evaluate_preference_sufficiency", validated_tables, search_feedback or {})
        if action_type in {"ask_user", "needs_input"}:
            question_result = return_question(action, validated_tables, feedback=search_feedback, candidates=candidate_posts)
            if question_result is not None:
                return question_result
            # 模型给的问题重复或缺失：先让它换一个新问题。
            # 不能因为「检索已经就绪」就把问题丢掉直接开搜——用户会看到一个技术报错当回答。
            question_hint = dynamic_call("recommend_user_question", validated_tables, search_feedback or {})
            if question_hint.get("candidate"):
                retry_context = {
                    "latest_user_message": latest_user_text,
                    "three_tables": validated_tables,
                    "question_hint": question_hint,
                    "previous_question": action.get("question_text"),
                    "instruction": "请根据 question_hint 生成一个此前未问过的、信息增益最高的自然语言问题，返回 ask_user JSON；记得带 3~4 个可点选项。不要列出多个问题。",
                }
                retry_action = model_call(retry_context, "question_planning")
                if retry_action and retry_action.get("type") == "ask_user":
                    question_result = return_question(retry_action, validated_tables, feedback=search_feedback, candidates=candidate_posts)
                    if question_result is not None:
                        return question_result
            if not sufficiency.get("ready_for_search"):
                return finish(
                    "needs_review", "question_planning_failed",
                    "当前缺少检索入口，但模型没有生成可记录的新问题；请新建会话重新描述故事方向。",
                    three_tables=validated_tables,
                    missing_fields=sufficiency.get("missing_fields", []),
                )
            action_type = "intent_ready"
        elif action_type == "needs_review":
            return finish(
                "needs_review", "agent_needs_review",
                str(action.get("message") or action.get("reason") or "AI 判断当前信息需要人工处理。"),
                three_tables=validated_tables,
                reason=action.get("reason"),
            )
        elif action_type != "intent_ready":
            return finish(
                "needs_review", "unsupported_model_action",
                "模型返回了不支持的动作；本轮未执行搜索或素材写入。",
                error_code="GUIDED_ACTION_UNSUPPORTED",
                model_action=action_type,
                three_tables=validated_tables,
            )

        if not sufficiency.get("ready_for_search"):
            question_hint = dynamic_call("recommend_user_question", validated_tables, search_feedback or {})
            retry_context = {
                "latest_user_message": latest_user_text,
                "three_tables": validated_tables,
                "question_hint": question_hint,
                "instruction": "当前尚无有效检索锚点。请只生成一个最有价值的自然语言追问，返回 ask_user JSON。",
            }
            retry_action = model_call(retry_context, "question_planning")
            if retry_action and retry_action.get("type") == "ask_user":
                question_result = return_question(retry_action, validated_tables, feedback=search_feedback, candidates=candidate_posts)
                if question_result is not None:
                    return question_result
            return finish(
                "needs_review", "search_anchor_missing",
                "缺少可用的故事主题或处境，且没有生成有效追问。",
                three_tables=validated_tables,
                missing_fields=sufficiency.get("missing_fields", []),
            )

        plan_payload = invoke_skill_tool("build_search_plan", {"three_tables": validated_tables})
        if not plan_payload.get("ok"):
            return finish(
                "needs_review", "search_plan_failed",
                "无法根据表一生成知乎检索计划。",
                three_tables=validated_tables,
                search_error=plan_payload.get("error"),
            )
        search_plan = (plan_payload.get("result") or {}).get("search_plan")
        if not isinstance(search_plan, dict):
            search_plan = plan_payload.get("result") or {}
        intent_payload = search_plan.get("intent") or intent_payload
        if not search_plan.get("ready_for_search", True) or not search_plan.get("queries"):
            return finish(
                "needs_review", "search_plan_empty",
                "当前偏好没有生成有效检索词。",
                three_tables=validated_tables,
                search_plan=search_plan,
            )

        refresh_search = bool(payload.get("refresh_search")) or bool(search_feedback)
        should_search = not candidate_posts or refresh_search
        search_result: dict[str, Any] = {}
        if should_search:
            self._emit("status", phase="searching", query_count=len(search_plan.get("queries", [])))
            search_payload = invoke_skill_tool(
                "search_zhihu_by_plan",
                {"search_plan": search_plan, "count": count_per_query},
            )
            if not search_payload.get("ok"):
                error = search_payload.get("error") or {}
                error_text = json.dumps(error, ensure_ascii=False).lower()
                if "quota" in error_text or "30002" in error_text:
                    message = (
                        "这轮检索没成功：知乎搜索额度已用完。"
                        "补充额度后我可以接着往下写，你也可以先换个方向试试。"
                    )
                else:
                    message = (
                        "这轮没取到真实故事素材，我先不往下写。"
                        "你可以继续回答我的问题，或者换个方向再试一次。"
                    )
                return finish(
                    "search_unavailable", "search_unavailable",
                    message,
                    three_tables=validated_tables,
                    search_plan=search_plan,
                    error_code=error.get("error_code") or error.get("error_type") or "ZHIHU_SEARCH_FAILED",
                    search_error=error,
                )
            search_result = search_payload.get("result") or {}
            searched_candidates = search_result.get("candidates") or []
            if not isinstance(searched_candidates, list):
                searched_candidates = []
            candidate_posts = merge_candidates(candidate_posts, searched_candidates)
        else:
            search_result = {
                "candidate_count": len(candidate_posts),
                "candidates": candidate_posts,
                "notice": "候选由上游提供，本轮直接执行三表筛选。",
            }

        if not candidate_posts:
            return finish(
                "search_no_results", "no_candidates",
                "已根据用户偏好完成检索，但没有找到可用候选；可以补充更具体的处境或决策方向后重新检索。",
                three_tables=validated_tables,
                search_plan=search_plan,
                search_result=search_result,
                search_feedback={"candidate_count": 0, "story_candidate_rate": 0.0},
                candidate_posts=[],
            )

        fulltext_count = sum(
            1 for item in candidate_posts
            if item.get("full_text_status") == "full" and str(item.get("full_text") or item.get("body") or "").strip()
        )
        feedback_out = {
            "candidate_count": len(candidate_posts),
            "fulltext_count": fulltext_count,
            "summary_only_count": len(candidate_posts) - fulltext_count,
            "mother_questions": search_result.get("mother_questions", []),
            "initial_queries": search_result.get("initial_queries", search_plan.get("queries", [])),
            "queries": search_result.get("queries", search_plan.get("queries", [])),
            "query_lanes": search_result.get("query_lanes", []),
            "degraded": bool(search_result.get("degraded", False)),
            "retrieval_pipeline": search_result.get("retrieval_pipeline", []),
            "story_candidate_rate": None,
        }

        review_context = {
            "latest_user_message": latest_user_text,
            "three_tables": validated_tables,
            "search_plan": search_plan,
            "search_feedback": feedback_out,
            "candidate_posts": compact_candidates(candidate_posts),
            "instruction": (
                "阅读检索反馈，判断是否存在一个会显著改变下一轮检索方向的关键缺口。"
                "如果有，只输出 ask_user，且只问一个问题；如果没有，输出 search_complete。"
                "仅对 full_text_status=full 且提供完整正文的候选生成 candidate_extractions；"
                "summary_only 只用于标题和摘要预筛，禁止从摘要抽取人物硬事实、状态变化或事件证据。"
                "candidate_extractions 格式为 [{content_id, extraction:{character_facts, state_timeline, causality_ledger, event_fragments, story_direction, narrative_relation}}]。"
            ),
        }
        review_action = model_call(review_context, "search_feedback_review")
        if review_action and review_action.get("type") in {"ask_user", "needs_input"}:
            question_result = return_question(
                review_action, validated_tables,
                feedback=feedback_out, candidates=candidate_posts,
                plan=search_plan, search_result=search_result,
            )
            if question_result is not None:
                return question_result

        extractions = review_action.get("candidate_extractions") if isinstance(review_action, dict) else None
        has_full_candidate = any(
            item.get("full_text_status") == "full" and str(item.get("full_text") or "").strip()
            for item in candidate_posts
        )
        missing_extraction = any(
            item.get("full_text_status") == "full"
            and str(item.get("full_text") or "").strip()
            and not isinstance(item.get("extraction"), dict)
            for item in candidate_posts
        )
        if has_full_candidate and missing_extraction and (
            not isinstance(extractions, list) or not extractions
        ):
            # 模型在 review 阶段经常只回 search_complete、跳过抽取，导致素材库颗粒无收。
            # 这里补一次只做抽取的调用，避免整轮检索白跑。
            retry_context = {
                "task": "candidate_extraction_only",
                "instruction": (
                    "只做素材抽取，不要提问、不要复述表格。"
                    "为 candidate_posts 中每个 full_text_status=full 的候选输出 JSON："
                    '{"candidate_extractions":[{"content_id":"<候选 content_id>","extraction":{'
                    '"character_facts":[],"state_timeline":[],"causality_ledger":[],'
                    '"story_direction":{},"narrative_relation":{},'
                    '"event_fragments":[{"title":"<事件标题>",'
                    '"action":"<人物具体做了什么>","event_role":"beginning|middle|turning|ending",'
                    '"source_type":"source_explicit",'
                    '"source_anchor":"<逐字抄自该候选 full_text 的原句，不得改写>",'
                    '"time":"<原文里的时间说法，没有就空字符串>",'
                    '"cause":"<触发这件事的原因>","consequence":"<这件事的结果>"}]}}}]}。'
                    "每个候选至少给 2 个 event_fragments；"
                    "action 与 source_anchor 是必填项，source_anchor 必须能在对应 full_text 中逐字找到。"
                ),
                "three_tables": validated_tables,
                "candidate_posts": compact_candidates(candidate_posts),
            }
            retry_action = model_call(retry_context, "candidate_extraction")
            if isinstance(retry_action, dict):
                extractions = retry_action.get("candidate_extractions")
        if isinstance(extractions, list):
            extraction_map = {
                str(item.get("content_id") or item.get("source_id")): item.get("extraction")
                for item in extractions if isinstance(item, dict) and isinstance(item.get("extraction"), dict)
            }
            for item in candidate_posts:
                key = str(item.get("content_id") or item.get("source_id") or "")
                if (
                    key in extraction_map
                    and item.get("full_text_status") == "full"
                    and str(item.get("full_text") or item.get("body") or "").strip()
                ):
                    item["extraction"] = extraction_map[key]

        candidate_payload = {
            "candidate_posts": candidate_posts,
            "select_count": select_count,
            "seed": seed,
            "current_state": current_state,
            "search_plan": search_plan,
        }
        library_result = invoke_skill_tool(
            "check_candidate_consistency",
            {"three_tables": validated_tables, "candidate": candidate_payload},
        )
        if not library_result.get("ok"):
            return finish(
                "needs_review", "candidate_processing_failed",
                "候选素材未能完成三表筛选，请查看工具错误和 review_queue。",
                three_tables=validated_tables,
                candidate_error=library_result.get("error"),
                candidate_count=len(candidate_posts),
                search_result=search_result,
            )
        library_payload = library_result.get("result") or {}
        material_library = library_payload.get("story_material_library")
        if not isinstance(material_library, dict):
            return finish(
                "needs_review", "material_library_missing",
                "Python 未返回有效素材库，本轮不宣称候选筛选完成。",
                three_tables=validated_tables,
                candidate_count=len(candidate_posts),
                candidate_result=library_payload,
            )

        counts = material_library.get("counts") or {}
        eligible_count = int(counts.get("eligible_fragments", 0))
        pending_fulltext = material_library.get("pending_fulltext") or []
        if eligible_count > 0:
            return finish(
                "material_library_ready", "completed",
                f"已完成动态偏好整理、知乎检索和三表筛选：候选 {len(candidate_posts)} 篇，合格事件片段 {eligible_count} 个，抽取 {counts.get('selected_fragments', 0)} 个。",
                three_tables=material_library.get("three_tables") or validated_tables,
                material_library=material_library,
                candidate_count=len(candidate_posts),
                selected_count=counts.get("selected_fragments", 0),
                candidate_posts=candidate_posts,
                search_plan=search_plan,
                search_result=search_result,
                search_feedback=feedback_out,
            )
        if pending_fulltext:
            return finish(
                "awaiting_fulltext", "awaiting_fulltext",
                f"已检索到 {len(candidate_posts)} 篇候选，但其中 {len(pending_fulltext)} 篇目前只有搜索摘要。摘要只能初筛，不能建立人物事实和状态变化；需要完整原文后才能完成事件片段筛选。",
                three_tables=material_library.get("three_tables") or validated_tables,
                material_library=material_library,
                candidate_count=len(candidate_posts),
                selected_count=0,
                candidate_posts=candidate_posts,
                search_plan=search_plan,
                search_result=search_result,
                search_feedback=feedback_out,
                pending_fulltext=pending_fulltext,
            )
        return finish(
            "no_qualified_materials", "no_qualified_materials",
            "候选已经完成三表筛选，但当前没有事件片段通过资格判断。请查看拒绝原因或补充更有价值的检索方向。",
            three_tables=material_library.get("three_tables") or validated_tables,
            material_library=material_library,
            candidate_count=len(candidate_posts),
            selected_count=0,
            candidate_posts=candidate_posts,
            search_plan=search_plan,
            search_result=search_result,
            search_feedback=feedback_out,
        )
