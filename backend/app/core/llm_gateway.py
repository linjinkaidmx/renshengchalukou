"""
LLMGateway & BaseAgent（v2/v1 共享基础设施）：
统一封装异步 OpenAI 兼容 HTTP 调用（DeepSeek / 火山方舟 ARK）、JSON 解析与流式输出，
未配置外部 API 密钥或上游超时时，在非强制模式下允许回退启发式；强制 LLM 模式下显式抛 LLMCallError。
"""

from __future__ import annotations

import json
import logging
import re
import time
from typing import Any, AsyncIterator
import httpx

from app.config import EngineSettings, get_settings
from app.core.text_guards import ThinkTagStreamFilter, strip_think_tags

logger = logging.getLogger("app.llm")

_PROVIDER_FALLBACK_STATUS_CODES = {401, 402, 403, 408, 409, 425, 429, 500, 502, 503, 504}

_HTML_ERROR_HEAD_RE = re.compile(r"^\s*(?:<!doctype\s+html|<html\b)", re.IGNORECASE)


def _is_html_error_page(body_text: str) -> bool:
    """上游返回 HTML 页面（反爬/网关错页/登录页）而非 API JSON：该供应商本次不可用。"""
    text = body_text or ""
    return bool(_HTML_ERROR_HEAD_RE.match(text[:256])) or "<title>知乎</title>" in text[:512].lower()


def _safe_error_body(body_text: str, limit: int = 180) -> str:
    """错误文案脱敏：绝不把 HTML 页面原文糊到玩家面前。"""
    if _is_html_error_page(body_text):
        return "上游返回异常页面（非 API 响应）"
    return (body_text or "")[:limit]


def _provider_should_fallback(status_code: int, body_text: str = "") -> bool:
    """Only switch providers for credentials, quota/rate limits and upstream availability failures."""
    if status_code in _PROVIDER_FALLBACK_STATUS_CODES or status_code >= 500:
        return True
    # HTTP 400 也可能只是上游反爬/网关给的 HTML 错页（zhida 实测），不是调用方的业务错误。
    if status_code >= 400 and _is_html_error_page(body_text):
        return True
    low = (body_text or "").lower()
    return any(token in low for token in (
        "insufficient_quota", "quota_exceeded", "quota exceeded", "rate_limit_exceeded",
        "billing_hard_limit", "30001", "30002", "20001",
        "余额不足", "额度已用尽", "额度已用完", "配额已用尽", "今日额度已用完",
    ))


def _provider_error_text(payload: Any) -> str:
    if not isinstance(payload, dict):
        return ""
    error = payload.get("error")
    if isinstance(error, dict):
        return " ".join(str(error.get(key) or "") for key in ("code", "type", "message"))
    if error:
        return str(error)
    code = payload.get("code", payload.get("Code"))
    if code not in (None, 0, "0", "OK", "ok", "success"):
        message = payload.get("message", payload.get("Message", ""))
        return f"{code} {message}".strip()
    if payload.get("success") is False:
        return str(payload.get("message") or payload.get("Message") or "provider returned success=false")
    return ""


class LLMCallError(RuntimeError):
    """强制 LLM 模式下，未配置密钥或上游大模型调用/解析失败时抛出的显式异常（严禁静默降级）。"""

    def __init__(self, message: str, *, status_code: int = 502) -> None:
        super().__init__(message)
        self.message = message
        self.status_code = status_code


def _strip_json_fences(raw: str) -> str:
    text = raw.strip()
    text = re.sub(r"^```(?:json)?\s*", "", text, flags=re.IGNORECASE)
    text = re.sub(r"\s*```$", "", text)
    return text.strip()


_THINK_TAG_RE = re.compile(r"<think>.*?</think>", flags=re.DOTALL | re.IGNORECASE)
_JSON_FENCE_RE = re.compile(r"```(?:json)?\s*(.*?)\s*```", flags=re.DOTALL | re.IGNORECASE)

# 流式风控拒答识别：DeepSeek/Ark 被内容安全拦截时常以"抱歉/无法回答"收尾并给 finish_reason=content_filter
_STREAM_HEAD_LIMIT = 140
_STREAM_REFUSAL_RE = re.compile(
    r"抱歉|无法回答|无法提供|无法协助|不能协助|违反.{0,8}(规定|法律|政策|准则)|敏感内容|不予(回答|显示|提供)"
)


def _clean_trailing_commas(text: str) -> str:
    """移除 JSON 对象或数组闭合括号前多余的尾随逗号。"""
    return re.sub(r",\s*([}\]])", r"\1", text)


def _try_loads_json(text: str) -> tuple[dict[str, Any] | list[Any] | None, json.JSONDecodeError | None]:
    """尝试解析整段 JSON 文本（含尾随逗号清洗兜底）。"""
    first_err: json.JSONDecodeError | None = None
    for candidate_text in (text, _clean_trailing_commas(text)):
        try:
            parsed = json.loads(candidate_text)
        except json.JSONDecodeError as exc:
            if first_err is None:
                first_err = exc
            continue
        if isinstance(parsed, (dict, list)):
            return parsed, None
        if first_err is None:
            first_err = json.JSONDecodeError("JSON 根节点必须为对象或数组", candidate_text, 0)
    return None, first_err


def _normalize_json_candidate(
    obj: Any, *, expect_dict: bool
) -> dict[str, Any] | list[Any] | None:
    """按期望类型归一化候选 JSON（expect_dict 时自动解包单元素 [{...}]，忽略 [1] 等数组）。"""
    if isinstance(obj, dict):
        return obj
    if isinstance(obj, list):
        if not expect_dict:
            return obj
        if len(obj) == 1 and isinstance(obj[0], dict):
            return obj[0]
    return None


def _scan_top_level_json(text: str, *, expect_dict: bool) -> list[dict[str, Any] | list[Any]]:
    """从正文中扫描所有顶层合法 JSON 对象/数组（跳过已解析外层对象的内部嵌套括号）。"""
    decoder = json.JSONDecoder()
    results: list[dict[str, Any] | list[Any]] = []
    # 只在未指定 expect_dict 时扫描 '[' 作为候选入口；expect_dict=True 时也允许单元素 '[{' 解包
    idx = 0
    length = len(text)
    while idx < length:
        ch = text[idx]
        if ch == "{" or (ch == "[" and (not expect_dict or text[idx : idx + 20].lstrip("[").lstrip().startswith("{"))):
            try:
                parsed, end_idx = decoder.raw_decode(text, idx)
            except json.JSONDecodeError:
                idx += 1
                continue
            normalized = _normalize_json_candidate(parsed, expect_dict=expect_dict)
            if normalized is not None:
                results.append(normalized)
            idx = max(idx + 1, end_idx)
            continue
        idx += 1
    return results


def _pick_best_json_candidate(
    high_priority: list[dict[str, Any] | list[Any]],
    scan_candidates: list[dict[str, Any] | list[Any]],
    required_keys: tuple[str, ...] | None,
) -> dict[str, Any] | list[Any] | None:
    """按优先级与尾部优先（Last-Valid-Wins）筛选最符合契约的 JSON 候选。"""
    if not high_priority and not scan_candidates:
        return None
    if not required_keys:
        return high_priority[-1] if high_priority else scan_candidates[-1]

    # 高优先级（完整文本 / 代码块）逆序优先，其次扫描候选逆序
    ordered = list(reversed(high_priority)) + list(reversed(scan_candidates))
    for cand in ordered:
        if isinstance(cand, dict) and all(k in cand for k in required_keys):
            return cand

    best_cand: dict[str, Any] | list[Any] | None = None
    best_hits = -1
    for cand in ordered:
        if not isinstance(cand, dict):
            continue
        hits = sum(1 for k in required_keys if k in cand)
        if hits > best_hits:
            best_hits = hits
            best_cand = cand
    if best_cand is not None and best_hits > 0:
        return best_cand
    return high_priority[-1] if high_priority else scan_candidates[-1]


def _parse_json_from_text(
    raw: str,
    *,
    expect_dict: bool = True,
    required_keys: tuple[str, ...] | None = None,
) -> dict[str, Any] | list[Any]:
    """容错提取大模型输出中的 JSON（兼容 <think>、尾随逗号、编号干扰、代码块与尾部优先）。"""
    cleaned = _THINK_TAG_RE.sub("", raw or "").strip()
    stripped = _strip_json_fences(cleaned)

    high_priority: list[dict[str, Any] | list[Any]] = []
    parsed_whole, first_err = _try_loads_json(stripped)
    if parsed_whole is not None:
        normalized = _normalize_json_candidate(parsed_whole, expect_dict=expect_dict)
        if normalized is not None:
            high_priority.append(normalized)
        elif first_err is None:
            first_err = json.JSONDecodeError("JSON 类型不符合预期（期望对象）", stripped, 0)

    for match in _JSON_FENCE_RE.finditer(cleaned):
        block = match.group(1).strip()
        if not block:
            continue
        parsed_block, _ = _try_loads_json(block)
        if parsed_block is not None:
            normalized = _normalize_json_candidate(parsed_block, expect_dict=expect_dict)
            if normalized is not None:
                high_priority.append(normalized)

    scan_candidates = _scan_top_level_json(cleaned, expect_dict=expect_dict)
    if not scan_candidates and not high_priority:
        cleaned_no_comma = _clean_trailing_commas(cleaned)
        if cleaned_no_comma != cleaned:
            scan_candidates = _scan_top_level_json(cleaned_no_comma, expect_dict=expect_dict)

    best = _pick_best_json_candidate(high_priority, scan_candidates, required_keys)
    if best is not None:
        return best

    raise first_err or json.JSONDecodeError("未找到合法 JSON", cleaned, 0)


class LLMGateway:
    """异步 LLM 网关：支持 chat_json、chat_text 与 stream_text。"""

    def __init__(self, settings: EngineSettings | None = None) -> None:
        self.settings = settings or get_settings()
        base_url_low = self.settings.active_llm_base_url.lower()
        if "volces.com" in base_url_low or "deepseek.com" in base_url_low:
            self._thinking_modes: list[str | None] = ["thinking_obj", "enable_thinking", None]
        else:
            self._thinking_modes = ["enable_thinking", "thinking_obj", None]
        self._thinking_mode_idx: int = 0
        self._model_is_thinking: bool = False

    @property
    def _current_thinking_mode(self) -> str | None:
        return self._thinking_modes[self._thinking_mode_idx]

    def _advance_thinking_mode(self) -> bool:
        if self._thinking_mode_idx + 1 < len(self._thinking_modes):
            self._thinking_mode_idx += 1
            return True
        return False

    @property
    def is_live(self) -> bool:
        return not self.settings.use_mock_llm

    @property
    def strict_required(self) -> bool:
        """只要开启 strict_llm 或已配置实时密钥，均强制走真实 LLM，严禁静默退回本地启发式模板。"""
        return self.settings.strict_llm or self.is_live

    def ensure_live(self) -> None:
        if not self.is_live:
            raise LLMCallError(
                "当前已启用强制 LLM 模式，但未检测到有效的 ZHIHU_ACCESS_SECRET / ARK_API_KEY / DEEPSEEK_API_KEY。",
                status_code=503,
            )

    def _build_payload(
        self,
        *,
        system: str,
        user: str,
        temperature: float,
        max_tokens: int,
        json_mode: bool = False,
        stream: bool = False,
        disable_thinking: bool = False,
        enable_thinking: bool = False,
        provider: str | None = None,
        model: str | None = None,
        thinking_mode: str | None = None,
    ) -> dict[str, Any]:
        # Zhida's official contract guarantees only model/messages/stream.
        # Do not send OpenAI extensions such as temperature, max_tokens or response_format.
        if provider == "zhida":
            payload: dict[str, Any] = {
                "model": model or self.settings.active_llm_model,
                "messages": [
                    {"role": "system", "content": system},
                    {"role": "user", "content": user},
                ],
            }
            if stream:
                payload["stream"] = True
            return payload

        if enable_thinking:
            mode = thinking_mode if provider is not None else "thinking_enabled_obj"
            eff_max_tokens = max(max_tokens, self.settings.llm_min_tokens_when_thinking, 4096)
        else:
            mode = (
                self._current_thinking_mode if self.settings.llm_disable_thinking else None
            ) if provider is None else thinking_mode
            if disable_thinking:
                # 调用方显式要求关闭思考（正文写作类调用）：推理不吃预算，正文拿满 max_tokens
                mode = "thinking_obj"
                eff_max_tokens = max(max_tokens, self.settings.llm_min_tokens_when_thinking)
            elif self._model_is_thinking:
                eff_max_tokens = max(max_tokens, self.settings.llm_min_tokens_when_thinking, 8192)
            elif mode is not None:
                eff_max_tokens = max_tokens
            else:
                eff_max_tokens = max(max_tokens, self.settings.llm_min_tokens_when_thinking)
        payload: dict[str, Any] = {
            "model": model or self.settings.active_llm_model,
            "messages": [
                {"role": "system", "content": system},
                {"role": "user", "content": user},
            ],
            "temperature": temperature,
            "max_tokens": eff_max_tokens,
        }
        if json_mode and not enable_thinking:
            payload["response_format"] = {"type": "json_object"}
        if stream:
            payload["stream"] = True
        if mode == "thinking_enabled_obj":
            payload["thinking"] = {"type": "enabled"}
        elif mode == "enable_thinking_true":
            payload["enable_thinking"] = True
        elif mode == "thinking_obj":
            payload["thinking"] = {"type": "disabled"}
        elif mode == "enable_thinking":
            payload["enable_thinking"] = False
        return payload

    def _expanded_retry_tokens(self, cur_max_tokens: int) -> int:
        return max(cur_max_tokens * 2, self.settings.llm_min_tokens_when_thinking, 3000)

    @staticmethod
    def _is_unknown_thinking_param_error(status_code: int, body_text: str) -> bool:
        if status_code not in (400, 422):
            return False
        low = body_text.lower()
        return (
            "enable_thinking" in low
            or "thinking" in low
            or "extra_inputs" in low
            or "unknown field" in low
        )

    async def _post_completion(
        self,
        *,
        system: str,
        user: str,
        temperature: float,
        max_tokens: int,
        json_mode: bool = False,
        disable_thinking: bool = False,
        enable_thinking: bool = False,
        prefer_providers: tuple[str, ...] | None = None,
        read_timeout: float | None = None,
    ) -> dict[str, Any] | None:
        candidates = list(self.settings.llm_endpoints)
        if not candidates:
            if self.strict_required:
                raise LLMCallError("没有配置可用的大模型供应商 Key。", status_code=503)
            return None

        if prefer_providers:
            rank = {name.lower(): idx for idx, name in enumerate(prefer_providers)}
            candidates.sort(key=lambda ep: rank.get(ep.provider.lower(), len(rank)))

        effective_read_timeout = max(
            self.settings.llm_timeout_seconds,
            read_timeout if read_timeout is not None else (60.0 if enable_thinking else 0.0),
        )
        timeout = httpx.Timeout(
            connect=15.0,
            read=effective_read_timeout,
            write=30.0,
            pool=15.0,
        )
        failures: list[str] = []
        for candidate in candidates:
            if candidate.protocol == "zhida":
                thinking_modes: list[str | None] = [None]
            elif enable_thinking:
                if "volces.com" in candidate.base_url.lower() or "deepseek.com" in candidate.base_url.lower():
                    thinking_modes = ["thinking_enabled_obj", "enable_thinking_true", None]
                else:
                    thinking_modes = ["enable_thinking_true", "thinking_enabled_obj", None]
            elif "volces.com" in candidate.base_url.lower() or "deepseek.com" in candidate.base_url.lower():
                thinking_modes = ["thinking_obj", "enable_thinking", None]
            else:
                thinking_modes = ["enable_thinking", "thinking_obj", None]
            if not enable_thinking and disable_thinking and candidate.protocol != "zhida":
                thinking_modes = ["thinking_obj"] + [m for m in thinking_modes if m != "thinking_obj"]

            target_model = candidate.model
            if (
                enable_thinking
                and candidate.provider.lower() == "deepseek"
                and self.settings.deepseek_thinking_model.strip()
            ):
                target_model = self.settings.deepseek_thinking_model.strip()

            mode_index = 0
            attempt = 0
            while mode_index < len(thinking_modes):
                url = f"{candidate.base_url}/chat/completions"
                headers = {
                    "Authorization": f"Bearer {candidate.api_key}",
                    "Content-Type": "application/json",
                }
                if candidate.protocol == "zhida":
                    headers["X-Request-Timestamp"] = str(int(time.time()))
                payload = self._build_payload(
                    system=system,
                    user=user,
                    temperature=temperature,
                    max_tokens=max_tokens,
                    json_mode=json_mode,
                    disable_thinking=disable_thinking and not enable_thinking,
                    enable_thinking=enable_thinking,
                    provider=candidate.protocol,
                    model=target_model,
                    thinking_mode=thinking_modes[mode_index],
                )
                try:
                    async with httpx.AsyncClient(timeout=timeout) as client:
                        resp = await client.post(url, headers=headers, json=payload)
                    if (
                        candidate.protocol != "zhida"
                        and self._is_unknown_thinking_param_error(resp.status_code, resp.text)
                        and mode_index + 1 < len(thinking_modes)
                    ):
                        mode_index += 1
                        continue
                    if resp.is_error and _provider_should_fallback(resp.status_code, resp.text):
                        failures.append(f"{candidate.provider}: HTTP {resp.status_code}")
                        logger.warning(
                            "LLM provider %s unavailable (HTTP %s); trying next configured provider",
                            candidate.provider, resp.status_code,
                        )
                        break
                    if resp.is_error:
                        raise LLMCallError(
                            f"大模型供应商 {candidate.provider} 返回 HTTP {resp.status_code}: {_safe_error_body(resp.text)}",
                            status_code=resp.status_code,
                        )
                    data = resp.json()
                    provider_error = _provider_error_text(data)
                    if provider_error:
                        if _provider_should_fallback(resp.status_code, provider_error):
                            failures.append(f"{candidate.provider}: {provider_error[:120]}")
                            logger.warning(
                                "LLM provider %s reported quota/upstream error; trying next provider",
                                candidate.provider,
                            )
                            break
                        raise LLMCallError(
                            f"大模型供应商 {candidate.provider} 返回错误: {provider_error[:180]}"
                        )
                    return data
                except LLMCallError:
                    raise
                except httpx.TimeoutException as exc:
                    if attempt == 0:
                        attempt += 1
                        continue
                    failures.append(f"{candidate.provider}: timeout")
                    logger.warning("LLM provider %s timed out; trying next provider: %r", candidate.provider, exc)
                    break
                except httpx.RequestError as exc:
                    if attempt == 0:
                        attempt += 1
                        continue
                    failures.append(f"{candidate.provider}: network error")
                    logger.warning("LLM provider %s network error; trying next provider: %r", candidate.provider, exc)
                    break
                except Exception as exc:
                    failures.append(f"{candidate.provider}: response error")
                    logger.warning("LLM provider %s response failed; trying next provider: %r", candidate.provider, exc)
                    break
            # A new provider starts with its own thinking-parameter negotiation and retry budget.

        last_err = "; ".join(failures) or "没有供应商返回有效响应"
        if self.strict_required:
            raise LLMCallError(f"大模型供应商池全部不可用: {last_err}", status_code=503)
        return None

    async def chat_text(
        self,
        system: str,
        user: str,
        *,
        temperature: float = 0.75,
        max_tokens: int = 1600,
        disable_thinking: bool = False,
    ) -> str | None:
        if not self.is_live:
            if self.settings.strict_llm:
                self.ensure_live()
            return None

        attempts = 2 if self.strict_required else 1
        last_err = "LLM 返回空内容"
        cur_max_tokens = max_tokens
        for _ in range(attempts):
            data = await self._post_completion(
                system=system,
                user=user,
                temperature=temperature,
                max_tokens=cur_max_tokens,
                json_mode=False,
                disable_thinking=disable_thinking,
            )
            if not isinstance(data, dict):
                cur_max_tokens = self._expanded_retry_tokens(cur_max_tokens)
                continue
            try:
                choice = data["choices"][0]
                finish_reason = choice.get("finish_reason")
                if choice["message"].get("reasoning_content"):
                    self._model_is_thinking = True
                content = strip_think_tags(choice["message"].get("content") or "")
                if content.strip():
                    return content
                last_err = f"LLM chat_text 返回空内容 (finish_reason={finish_reason})"
                logger.warning("%s (model=%s)", last_err, self.settings.active_llm_model)
            except Exception as exc:
                last_err = f"LLM chat_text 响应结构解析失败: {exc!r}"
                logger.warning(last_err)
            cur_max_tokens = self._expanded_retry_tokens(cur_max_tokens)

        if self.strict_required:
            raise LLMCallError(last_err)
        return None

    async def chat_json(
        self,
        system: str,
        user: str,
        *,
        temperature: float = 0.35,
        max_tokens: int = 2000,
        expect_dict: bool = True,
        required_keys: tuple[str, ...] | None = None,
        enable_thinking: bool = False,
        prefer_providers: tuple[str, ...] | None = None,
        read_timeout: float | None = None,
    ) -> dict[str, Any] | list[Any] | None:
        if not self.is_live:
            if self.settings.strict_llm:
                self.ensure_live()
            return None

        attempts = 2 if self.strict_required else 1
        last_err = "LLM 未返回合法 JSON"
        cur_max_tokens = max_tokens
        cur_user = user
        cur_json_mode = not enable_thinking
        for attempt in range(attempts):
            data = await self._post_completion(
                system=system,
                user=cur_user,
                temperature=temperature,
                max_tokens=cur_max_tokens,
                json_mode=cur_json_mode,
                enable_thinking=enable_thinking,
                prefer_providers=prefer_providers,
                read_timeout=read_timeout,
            )
            if not isinstance(data, dict):
                cur_max_tokens = self._expanded_retry_tokens(cur_max_tokens)
                continue
            content = ""
            finish_reason: Any = None
            fail_reason: str | None = None
            try:
                choice = data["choices"][0]
                finish_reason = choice.get("finish_reason")
                msg = choice["message"]
                reasoning_text = msg.get("reasoning_content") or ""
                if reasoning_text:
                    self._model_is_thinking = True
                content = msg.get("content") or ""
                if not content.strip():
                    fail_reason = (
                        f"返回空内容 (finish_reason={finish_reason}, "
                        f"reasoning_chars={len(reasoning_text)})"
                    )
                    last_err = f"LLM chat_json {fail_reason}"
                    logger.warning("%s (model=%s)", last_err, self.settings.active_llm_model)
                else:
                    parsed = _parse_json_from_text(
                        content, expect_dict=expect_dict, required_keys=required_keys
                    )
                    if (
                        required_keys
                        and isinstance(parsed, dict)
                        and attempt + 1 < attempts
                    ):
                        missing = [k for k in required_keys if k not in parsed]
                        if missing:
                            fail_reason = f"缺少必需字段: {', '.join(missing)}"
                            last_err = f"LLM chat_json {fail_reason}"
                            logger.warning("%s | raw=%r", last_err, content[:240])
                        else:
                            return parsed
                    else:
                        return parsed
            except Exception as exc:
                preview = content.replace("\n", " ").strip()[:120]
                fail_reason = f"JSON 解析失败 (finish_reason={finish_reason}): {exc!r}"
                last_err = f"LLM chat_json {fail_reason} | preview={preview!r}"
                logger.warning("%s | raw=%r", last_err, content[:240])

            if attempt + 1 < attempts:
                if finish_reason == "length" or not content.strip():
                    # 绕开 DeepSeek json_object 空白输出死循环或思考模型 token 耗尽
                    cur_json_mode = False
                    cur_max_tokens = max(self._expanded_retry_tokens(cur_max_tokens), 8192)
                else:
                    cur_max_tokens = self._expanded_retry_tokens(cur_max_tokens)
                repair_hint = (
                    f"\n\n【格式纠错】上一轮输出未通过校验（{fail_reason or last_err}）。"
                    "请勿输出思考过程、Markdown 说明或编号列表，仅输出单个严格合法的 JSON 对象"
                )
                if required_keys:
                    repair_hint += f"，必须包含字段：{', '.join(required_keys)}"
                repair_hint += "。"
                cur_user = f"{user}{repair_hint}"

        if self.strict_required:
            raise LLMCallError(last_err)
        return None

    async def stream_text(
        self,
        system: str,
        user: str,
        *,
        temperature: float = 0.8,
        max_tokens: int = 1600,
        disable_thinking: bool = False,
        require_complete: bool = False,
    ) -> AsyncIterator[str]:
        """流式输出；只在尚未吐出正文前切换供应商，避免跨供应商拼接半截内容。"""
        if not self.is_live:
            if self.settings.strict_llm:
                self.ensure_live()
            return

        candidates = self.settings.llm_endpoints
        if not candidates:
            if require_complete:
                raise LLMCallError("没有配置可用的大模型供应商 Key。", status_code=503)
            return

        timeout = httpx.Timeout(
            connect=15.0,
            read=self.settings.llm_timeout_seconds,
            write=30.0,
            pool=15.0,
        )
        failures: list[str] = []
        for candidate in candidates:
            if candidate.protocol == "zhida":
                thinking_modes: list[str | None] = [None]
            elif "volces.com" in candidate.base_url.lower() or "deepseek.com" in candidate.base_url.lower():
                thinking_modes = ["thinking_obj", "enable_thinking", None]
            else:
                thinking_modes = ["enable_thinking", "thinking_obj", None]
            if disable_thinking and candidate.protocol != "zhida":
                thinking_modes = ["thinking_obj"] + [m for m in thinking_modes if m != "thinking_obj"]

            mode_index = 0
            provider_failed = False
            while mode_index < len(thinking_modes):
                url = f"{candidate.base_url}/chat/completions"
                headers = {
                    "Authorization": f"Bearer {candidate.api_key}",
                    "Content-Type": "application/json",
                }
                if candidate.protocol == "zhida":
                    headers["X-Request-Timestamp"] = str(int(time.time()))
                payload = self._build_payload(
                    system=system,
                    user=user,
                    temperature=temperature,
                    max_tokens=max_tokens,
                    json_mode=False,
                    stream=True,
                    disable_thinking=disable_thinking,
                    provider=candidate.protocol,
                    model=candidate.model,
                    thinking_mode=thinking_modes[mode_index],
                )
                emitted_any = False
                try:
                    async with httpx.AsyncClient(timeout=timeout) as client:
                        async with client.stream("POST", url, headers=headers, json=payload) as resp:
                            if (
                                candidate.protocol != "zhida"
                                and resp.status_code in (400, 422)
                                and self._is_unknown_thinking_param_error(
                                    resp.status_code,
                                    (await resp.aread()).decode("utf-8", errors="ignore"),
                                )
                                and mode_index + 1 < len(thinking_modes)
                            ):
                                mode_index += 1
                                continue

                            if resp.status_code >= 400:
                                err_body = (await resp.aread()).decode("utf-8", errors="ignore")
                                if _provider_should_fallback(resp.status_code, err_body):
                                    failures.append(f"{candidate.provider}: HTTP {resp.status_code}")
                                    provider_failed = True
                                    logger.warning(
                                        "LLM stream provider %s unavailable (HTTP %s); trying next provider",
                                        candidate.provider, resp.status_code,
                                    )
                                    break
                                raise LLMCallError(
                                    f"大模型供应商 {candidate.provider} 返回 HTTP {resp.status_code}: {_safe_error_body(err_body)}",
                                    status_code=resp.status_code,
                                )

                            finished = False
                            truncated = False
                            stream_error = ""
                            finish_reason_seen = ""
                            think_filter = ThinkTagStreamFilter()
                            # 小缓冲：拒答文本（"抱歉，我无法回答…"）通常几十字内就完结，
                            # 缓冲头部期间若识别出风控拒答，直接当空流换下一供应商重试，
                            # 拒答文本不外泄、开局不报废（2026-11-25 线上开局 502 实锤）。
                            head_buf: list[str] = []
                            released = False
                            async for line in resp.aiter_lines():
                                if not line.startswith("data:"):
                                    continue
                                raw = line[5:].strip()
                                if raw == "[DONE]":
                                    finished = True
                                    break
                                try:
                                    chunk = json.loads(raw)
                                    if chunk.get("error"):
                                        stream_error = str(chunk.get("error"))
                                        break
                                    choice = chunk["choices"][0]
                                    reason = choice.get("finish_reason")
                                    if reason:
                                        finished = True
                                        truncated = reason not in ("stop", "end_turn")
                                        finish_reason_seen = str(reason)
                                        if reason == "error":
                                            stream_error = "upstream stream error"
                                            break
                                    delta = choice.get("delta", {}).get("content")
                                    if delta:
                                        clean_delta = think_filter.feed(delta)
                                        if not clean_delta:
                                            continue
                                        if released:
                                            emitted_any = True
                                            yield clean_delta
                                        else:
                                            head_buf.append(clean_delta)
                                            if sum(len(d) for d in head_buf) >= _STREAM_HEAD_LIMIT:
                                                emitted_any = True
                                                for d in head_buf:
                                                    yield d
                                                head_buf = []
                                                released = True
                                except (KeyError, IndexError, TypeError, json.JSONDecodeError):
                                    continue

                            rem = think_filter.flush()
                            if rem:
                                if released:
                                    emitted_any = True
                                    yield rem
                                else:
                                    head_buf.append(rem)

                            # 风控拒答识别：缓冲未放行 + content_filter + 拒答话术 → 当空流换供应商重试。
                            # 注意此分支下 head_buf 里的拒答文本一个字都没 yield 出去，切换是安全的。
                            refusal_hit = (
                                finish_reason_seen == "content_filter"
                                and not released
                                and bool(_STREAM_REFUSAL_RE.search("".join(head_buf)))
                            )
                            if refusal_hit:
                                head_buf = []
                                failures.append(f"{candidate.provider}: content_filter refusal")
                                logger.warning(
                                    "LLM stream provider %s returned a refusal; trying next provider",
                                    candidate.provider,
                                )
                                provider_failed = True
                                break
                            # 非拒答：缓冲里的就是正文开头，全部放行（流太短没攒满缓冲的正常情况）
                            if head_buf:
                                emitted_any = True
                                for d in head_buf:
                                    yield d
                                head_buf = []
                                released = True
                            if stream_error:
                                if emitted_any:
                                    raise LLMCallError(
                                        f"供应商 {candidate.provider} 在输出正文后中断，不能安全切换"
                                    )
                                failures.append(f"{candidate.provider}: stream error")
                                provider_failed = True
                                break
                            if require_complete and (not finished or truncated):
                                if emitted_any:
                                    raise LLMCallError("模型流提前结束或达到输出上限，未提交未完成正文")
                                failures.append(f"{candidate.provider}: incomplete stream")
                                provider_failed = True
                                break
                            if not emitted_any:
                                failures.append(f"{candidate.provider}: empty stream")
                                provider_failed = True
                                break
                            return
                except LLMCallError:
                    raise
                except httpx.TimeoutException as exc:
                    if emitted_any:
                        if require_complete:
                            raise LLMCallError("模型流输出中途超时，不能切换供应商") from exc
                        logger.warning("LLM stream %s timed out after output began", candidate.provider)
                        return
                    failures.append(f"{candidate.provider}: timeout")
                    logger.warning("LLM stream provider %s timed out; trying next provider: %r", candidate.provider, exc)
                    provider_failed = True
                    break
                except httpx.RequestError as exc:
                    if emitted_any:
                        if require_complete:
                            raise LLMCallError("模型流输出中途断开，不能切换供应商") from exc
                        logger.warning("LLM stream %s disconnected after output began", candidate.provider)
                        return
                    failures.append(f"{candidate.provider}: network error")
                    logger.warning("LLM stream provider %s network error; trying next provider: %r", candidate.provider, exc)
                    provider_failed = True
                    break
                except Exception as exc:
                    if emitted_any:
                        if require_complete:
                            raise LLMCallError("模型流异常中断，不能切换供应商") from exc
                        logger.warning("LLM stream %s failed after output began: %r", candidate.provider, exc)
                        return
                    failures.append(f"{candidate.provider}: response error")
                    logger.warning("LLM stream provider %s failed before output; trying next provider: %r", candidate.provider, exc)
                    provider_failed = True
                    break
            if provider_failed:
                continue

        logger.warning("All configured LLM stream providers failed: %s", "; ".join(failures))
        if require_complete:
            raise LLMCallError("模型供应商池均不可用: " + ("; ".join(failures) or "无有效响应"))
        return

def normalize_narrative_paragraphs(text: str, *, max_para_len: int = 220) -> str:
    """保留作者的自然段与单换行，只统一换行和多余空白。

    max_para_len 为旧调用兼容参数，不再按字数或标点强制拆段。
    """
    cleaned = (text or "").replace("\r\n", "\n").replace("\r", "\n")
    lines = [line.strip() for line in cleaned.split("\n")]
    return re.sub(r"\n{3,}", "\n\n", "\n".join(lines)).strip()


class BaseAgent:
    """所有剧组 Agent 的统一基类。"""

    role_name: str = "BaseAgent"

    def __init__(self, llm: LLMGateway | None = None) -> None:
        self.llm = llm or LLMGateway()
