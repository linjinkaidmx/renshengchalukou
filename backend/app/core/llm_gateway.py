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


def _parse_json_from_text(raw: str) -> dict[str, Any] | list[Any]:
    """容错提取大模型输出中的 JSON（兼容 <think> 标签、前后说明文字与 Markdown 代码块）。"""
    cleaned = _THINK_TAG_RE.sub("", raw or "").strip()
    stripped = _strip_json_fences(cleaned)
    try:
        parsed = json.loads(stripped)
        if isinstance(parsed, (dict, list)):
            return parsed
    except json.JSONDecodeError as first_err:
        pass
    else:
        first_err = json.JSONDecodeError("JSON 根节点必须为对象或数组", stripped, 0)

    for match in _JSON_FENCE_RE.finditer(cleaned):
        block = match.group(1).strip()
        if not block:
            continue
        try:
            parsed = json.loads(block)
            if isinstance(parsed, (dict, list)):
                return parsed
        except json.JSONDecodeError:
            continue

    decoder = json.JSONDecoder()
    for idx, ch in enumerate(cleaned):
        if ch not in "{[":
            continue
        try:
            parsed, _ = decoder.raw_decode(cleaned, idx)
            if isinstance(parsed, (dict, list)):
                return parsed
        except json.JSONDecodeError:
            continue

    raise first_err


class LLMGateway:
    """异步 LLM 网关：支持 chat_json、chat_text 与 stream_text。"""

    def __init__(self, settings: EngineSettings | None = None) -> None:
        self.settings = settings or get_settings()
        self._thinking_param_supported = True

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
    ) -> dict[str, Any]:
        disable_thinking = self.settings.llm_disable_thinking and self._thinking_param_supported
        eff_max_tokens = (
            max_tokens
            if disable_thinking
            else max(max_tokens, self.settings.llm_min_tokens_when_thinking)
        )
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
        if disable_thinking:
            payload["enable_thinking"] = False
        return payload

    @staticmethod
    def _is_unknown_thinking_param_error(status_code: int, body_text: str) -> bool:
        if status_code not in (400, 422):
            return False
        low = body_text.lower()
        return "enable_thinking" in low or "extra_inputs" in low or "unknown field" in low

    async def _post_completion(
        self,
        *,
        system: str,
        user: str,
        temperature: float,
        max_tokens: int,
        json_mode: bool = False,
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
        )
        last_err: str | None = None
        try:
            async with httpx.AsyncClient(timeout=self.settings.llm_timeout_seconds) as client:
                resp = await client.post(url, headers=headers, json=payload)
                if (
                    "enable_thinking" in payload
                    and self._is_unknown_thinking_param_error(resp.status_code, resp.text)
                ):
                    self._thinking_param_supported = False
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
        except httpx.HTTPStatusError as exc:
            last_err = f"HTTP {exc.response.status_code}: {exc.response.text[:240]}"
            logger.warning("LLM HTTP error on %s: %s", self.settings.active_llm_model, last_err)
        except Exception as exc:
            last_err = repr(exc)
            logger.warning("LLM request failed on %s: %s", self.settings.active_llm_model, last_err)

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
    ) -> str | None:
        if not self.is_live:
            if self.settings.strict_llm:
                self.ensure_live()
            return None

        attempts = 2 if self.strict_required else 1
        last_err = "LLM 返回空内容"
        for _ in range(attempts):
            data = await self._post_completion(
                system=system,
                user=user,
                temperature=temperature,
                max_tokens=max_tokens,
                json_mode=False,
            )
            if not isinstance(data, dict):
                continue
            try:
                choice = data["choices"][0]
                content = choice["message"].get("content") or ""
                if content.strip():
                    return content
                last_err = f"LLM chat_text 返回空内容 (finish_reason={choice.get('finish_reason')})"
                logger.warning("%s (model=%s)", last_err, self.settings.active_llm_model)
            except Exception as exc:
                last_err = f"LLM chat_text 响应结构解析失败: {exc!r}"
                logger.warning(last_err)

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
    ) -> dict[str, Any] | list[Any] | None:
        if not self.is_live:
            if self.settings.strict_llm:
                self.ensure_live()
            return None

        attempts = 2 if self.strict_required else 1
        last_err = "LLM 未返回合法 JSON"
        for _ in range(attempts):
            data = await self._post_completion(
                system=system,
                user=user,
                temperature=temperature,
                max_tokens=max_tokens,
                json_mode=True,
            )
            if not isinstance(data, dict):
                continue
            content = ""
            try:
                choice = data["choices"][0]
                content = choice["message"].get("content") or ""
                if not content.strip():
                    last_err = f"LLM chat_json 返回空内容 (finish_reason={choice.get('finish_reason')})"
                    logger.warning("%s (model=%s)", last_err, self.settings.active_llm_model)
                    continue
                return _parse_json_from_text(content)
            except Exception as exc:
                last_err = f"LLM chat_json JSON 解析失败: {exc!r}"
                logger.warning("%s | raw=%r", last_err, content[:240])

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
        )
        try:
            async with httpx.AsyncClient(timeout=self.settings.llm_timeout_seconds) as client:
                async with client.stream("POST", url, headers=headers, json=payload) as resp:
                    if (
                        "enable_thinking" in payload
                        and resp.status_code in (400, 422)
                    ):
                        err_body = (await resp.aread()).decode("utf-8", errors="ignore")
                        if self._is_unknown_thinking_param_error(resp.status_code, err_body):
                            self._thinking_param_supported = False
                            payload = self._build_payload(
                                system=system,
                                user=user,
                                temperature=temperature,
                                max_tokens=max_tokens,
                                json_mode=False,
                                stream=True,
                            )
                            async with client.stream("POST", url, headers=headers, json=payload) as retry_resp:
                                retry_resp.raise_for_status()
                                async for line in retry_resp.aiter_lines():
                                    if not line.startswith("data:"):
                                        continue
                                    raw = line[5:].strip()
                                    if raw == "[DONE]":
                                        break
                                    try:
                                        chunk = json.loads(raw)
                                        delta = chunk["choices"][0].get("delta", {}).get("content")
                                        if delta:
                                            yield delta
                                    except Exception:
                                        continue
                            return
                    resp.raise_for_status()
                    async for line in resp.aiter_lines():
                        if not line.startswith("data:"):
                            continue
                        raw = line[5:].strip()
                        if raw == "[DONE]":
                            break
                        try:
                            chunk = json.loads(raw)
                            delta = chunk["choices"][0].get("delta", {}).get("content")
                            if delta:
                                yield delta
                        except Exception:
                            continue
        except Exception as exc:
            logger.warning("LLM stream_text error on %s: %r", self.settings.active_llm_model, exc)
            return


_SENTENCE_END_RE = re.compile(r"[^。！？!?]+[。！？!?]+[”’」』】》）]*|[^。！？!?]+$")


def normalize_narrative_paragraphs(text: str, *, max_para_len: int = 220) -> str:
    """将生成正文规范化为以空行（\\n\\n）分隔的自然段；若大模型漏掉换行则按句切分兜底。"""
    cleaned = (text or "").replace("\r\n", "\n").replace("\r", "\n").strip()
    if not cleaned:
        return ""

    raw_paras = [p.strip() for p in re.split(r"\n+", cleaned) if p.strip()]
    out_paras: list[str] = []
    for para in raw_paras:
        if len(para) <= max_para_len:
            out_paras.append(para)
            continue
        sentences = [s.strip() for s in _SENTENCE_END_RE.findall(para) if s.strip()]
        if len(sentences) <= 1:
            out_paras.append(para)
            continue
        total_len = sum(len(s) for s in sentences)
        consumed = 0
        buf = ""
        for idx, sent in enumerate(sentences):
            buf += sent
            consumed += len(sent)
            remaining = total_len - consumed
            if len(buf) >= 115 and remaining >= 60 and idx < len(sentences) - 1:
                out_paras.append(buf.strip())
                buf = ""
        if buf.strip():
            out_paras.append(buf.strip())

    return "\n\n".join(out_paras)


class BaseAgent:
    """所有剧组 Agent 的统一基类。"""

    role_name: str = "BaseAgent"

    def __init__(self, llm: LLMGateway | None = None) -> None:
        self.llm = llm or LLMGateway()
