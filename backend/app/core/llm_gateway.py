"""
LLMGateway & BaseAgent（v2/v1 共享基础设施）：
统一封装异步 OpenAI 兼容 HTTP 调用（DeepSeek / 火山方舟 ARK）、JSON 解析与流式输出，
未配置外部 API 密钥或上游超时时，在非强制模式下允许回退启发式；强制 LLM 模式下显式抛 LLMCallError。
"""

from __future__ import annotations

import json
import logging
import re
from typing import Any, AsyncIterator
import httpx

from app.config import EngineSettings, get_settings

logger = logging.getLogger("app.llm")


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
                "当前已启用强制 LLM 模式，但未检测到有效的 DEEPSEEK_API_KEY / ARK_API_KEY。",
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
    ) -> dict[str, Any]:
        mode = self._current_thinking_mode if self.settings.llm_disable_thinking else None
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
            "model": self.settings.active_llm_model,
            "messages": [
                {"role": "system", "content": system},
                {"role": "user", "content": user},
            ],
            "temperature": temperature,
            "max_tokens": eff_max_tokens,
        }
        if json_mode:
            payload["response_format"] = {"type": "json_object"}
        if stream:
            payload["stream"] = True
        if mode == "thinking_obj":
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
    ) -> dict[str, Any] | None:
        url = f"{self.settings.active_llm_base_url}/chat/completions"
        headers = {
            "Authorization": f"Bearer {self.settings.active_llm_api_key}",
            "Content-Type": "application/json",
        }
        payload = self._build_payload(
            system=system,
            user=user,
            temperature=temperature,
            max_tokens=max_tokens,
            json_mode=json_mode,
            disable_thinking=disable_thinking,
        )
        timeout = httpx.Timeout(
            connect=15.0,
            read=self.settings.llm_timeout_seconds,
            write=30.0,
            pool=15.0,
        )
        last_err: str | None = None
        for attempt in range(2):
            try:
                async with httpx.AsyncClient(timeout=timeout) as client:
                    resp = await client.post(url, headers=headers, json=payload)
                    while (
                        ("enable_thinking" in payload or "thinking" in payload)
                        and self._is_unknown_thinking_param_error(resp.status_code, resp.text)
                        and self._advance_thinking_mode()
                    ):
                        payload = self._build_payload(
                            system=system,
                            user=user,
                            temperature=temperature,
                            max_tokens=max_tokens,
                            json_mode=json_mode,
                        )
                        resp = await client.post(url, headers=headers, json=payload)
                    resp.raise_for_status()
                    return resp.json()
            except httpx.TimeoutException as exc:
                last_err = (
                    f"请求超时（超过 {int(self.settings.llm_timeout_seconds)}s 无响应）: {exc!r}"
                )
                logger.warning(
                    "LLM timeout on %s (attempt %d/2): %s",
                    self.settings.active_llm_model,
                    attempt + 1,
                    last_err,
                )
                if attempt == 0:
                    continue
            except httpx.HTTPStatusError as exc:
                last_err = f"HTTP {exc.response.status_code}: {exc.response.text[:240]}"
                logger.warning("LLM HTTP error on %s: %s", self.settings.active_llm_model, last_err)
                break
            except Exception as exc:
                last_err = repr(exc)
                logger.warning("LLM request failed on %s: %s", self.settings.active_llm_model, last_err)
                break

        if self.strict_required:
            raise LLMCallError(f"调用大模型 {self.settings.active_llm_model} 失败: {last_err}")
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
                content = choice["message"].get("content") or ""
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
    ) -> dict[str, Any] | list[Any] | None:
        if not self.is_live:
            if self.settings.strict_llm:
                self.ensure_live()
            return None

        attempts = 2 if self.strict_required else 1
        last_err = "LLM 未返回合法 JSON"
        cur_max_tokens = max_tokens
        cur_user = user
        cur_json_mode = True
        for attempt in range(attempts):
            data = await self._post_completion(
                system=system,
                user=cur_user,
                temperature=temperature,
                max_tokens=cur_max_tokens,
                json_mode=cur_json_mode,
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
        """流式吐出文本片段；强制 LLM 模式下未配置或上游失败时抛出 LLMCallError。"""
        if not self.is_live:
            if self.settings.strict_llm:
                self.ensure_live()
            return

        url = f"{self.settings.active_llm_base_url}/chat/completions"
        headers = {
            "Authorization": f"Bearer {self.settings.active_llm_api_key}",
            "Content-Type": "application/json",
        }
        payload = self._build_payload(
            system=system,
            user=user,
            temperature=temperature,
            max_tokens=max_tokens,
            json_mode=False,
            stream=True,
            disable_thinking=disable_thinking,
        )
        try:
            async with httpx.AsyncClient(timeout=self.settings.llm_timeout_seconds) as client:
                for _ in range(len(self._thinking_modes)):
                    async with client.stream("POST", url, headers=headers, json=payload) as resp:
                        if (
                            ("enable_thinking" in payload or "thinking" in payload)
                            and resp.status_code in (400, 422)
                        ):
                            err_body = (await resp.aread()).decode("utf-8", errors="ignore")
                            if (
                                self._is_unknown_thinking_param_error(resp.status_code, err_body)
                                and self._advance_thinking_mode()
                            ):
                                payload = self._build_payload(
                                    system=system,
                                    user=user,
                                    temperature=temperature,
                                    max_tokens=max_tokens,
                                    json_mode=False,
                                    stream=True,
                                    disable_thinking=disable_thinking,
                                )
                                continue
                        resp.raise_for_status()
                        finished = False
                        truncated = False
                        async for line in resp.aiter_lines():
                            if not line.startswith("data:"):
                                continue
                            raw = line[5:].strip()
                            if raw == "[DONE]":
                                finished = True
                                break
                            try:
                                chunk = json.loads(raw)
                                choice = chunk["choices"][0]
                                reason = choice.get("finish_reason")
                                if reason:
                                    finished = True
                                    truncated = reason not in ("stop", "end_turn")
                                delta = choice.get("delta", {}).get("content")
                                if delta:
                                    yield delta
                            except Exception:
                                continue
                        if require_complete and (not finished or truncated):
                            raise LLMCallError("模型流提前结束或达到输出上限，未提交未完成正文")
                        return
        except Exception as exc:
            logger.warning("LLM stream_text error on %s: %r", self.settings.active_llm_model, exc)
            if require_complete:
                raise LLMCallError("模型流异常，已完成页面可以保留并重试") from exc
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
