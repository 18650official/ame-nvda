# -*- coding: utf-8 -*-
"""OpenAI 兼容协议客户端：对话、工具调用、视觉、语音转写。

只用标准库，不依赖 NVDA，可在测试中独立运行。
"""

from __future__ import annotations

import json
import mimetypes
import socket
import ssl
import time
import urllib.error
import urllib.request
import uuid
from dataclasses import dataclass, field
from typing import Any


class ProviderError(Exception):
    def __init__(self, message: str, kind: str = "error", status: int | None = None) -> None:
        super().__init__(message)
        self.message = message
        self.kind = kind
        self.status = status

    def __str__(self) -> str:
        return self.message


@dataclass
class ToolCall:
    id: str
    name: str
    arguments: str


@dataclass
class ChatResult:
    content: str
    tool_calls: list[ToolCall] = field(default_factory=list)
    finish_reason: str = ""
    usage: dict[str, Any] = field(default_factory=dict)
    raw: dict[str, Any] = field(default_factory=dict)


def image_part(jpeg_bytes: bytes) -> dict[str, Any]:
    import base64

    return {
        "type": "image_url",
        "image_url": {"url": "data:image/jpeg;base64," + base64.b64encode(jpeg_bytes).decode("ascii")},
    }


def text_part(text: str) -> dict[str, Any]:
    return {"type": "text", "text": text}


class ChatClient:
    def __init__(
        self,
        base_url: str,
        api_key: str,
        model: str,
        timeout: int = 90,
        proxy: str = "",
        temperature: float = 0.2,
        max_tokens: int = 1200,
    ) -> None:
        self.base_url = (base_url or "").rstrip("/")
        self.api_key = api_key or ""
        self.model = model or "deepseek-flash"
        self.timeout = max(5, int(timeout or 90))
        self.proxy = (proxy or "").strip()
        self.temperature = float(temperature)
        self.max_tokens = int(max_tokens)

    # ---------- 底层 ----------

    def _opener(self) -> urllib.request.OpenerDirector:
        handlers: list[Any] = []
        if self.proxy:
            handlers.append(urllib.request.ProxyHandler({"http": self.proxy, "https": self.proxy}))
        handlers.append(urllib.request.HTTPSHandler(context=ssl.create_default_context()))
        return urllib.request.build_opener(*handlers)

    def _request(
        self,
        path: str,
        payload: dict[str, Any] | None = None,
        *,
        method: str = "POST",
        raw_body: bytes | None = None,
        content_type: str = "application/json",
        timeout: int | None = None,
    ) -> dict[str, Any]:
        url = self.base_url + path
        if raw_body is None and payload is not None:
            raw_body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        headers = {
            "Authorization": "Bearer " + self.api_key,
            "Content-Type": content_type,
            "Accept": "application/json",
            "User-Agent": "AleAI-NVDA/0.1",
        }
        req = urllib.request.Request(url, data=raw_body, headers=headers, method=method)
        opener = self._opener()
        last_error: Exception | None = None
        for attempt in range(3):
            try:
                with opener.open(req, timeout=timeout or self.timeout) as resp:
                    body = resp.read()
                if not body:
                    return {}
                return json.loads(body.decode("utf-8", "replace"))
            except urllib.error.HTTPError as exc:
                detail = ""
                try:
                    detail = exc.read().decode("utf-8", "replace")[:500]
                except Exception:
                    pass
                if exc.code in (408, 409, 429) or 500 <= exc.code < 600:
                    last_error = ProviderError(
                        _http_message(exc.code, detail), kind="transient", status=exc.code
                    )
                    if attempt < 2:
                        time.sleep(1.0 + attempt)
                        continue
                raise ProviderError(
                    _http_message(exc.code, detail), kind=_kind_for(exc.code), status=exc.code
                ) from exc
            except (urllib.error.URLError, socket.timeout, TimeoutError, ssl.SSLError) as exc:
                last_error = ProviderError(f"网络错误：{exc}", kind="network")
                if attempt < 2:
                    time.sleep(1.0 + attempt)
                    continue
                raise last_error from exc
        raise last_error or ProviderError("请求失败")

    # ---------- 对外 ----------

    def chat(
        self,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]] | None = None,
        *,
        model: str | None = None,
        max_tokens: int | None = None,
        temperature: float | None = None,
        timeout: int | None = None,
    ) -> ChatResult:
        if not self.api_key:
            raise ProviderError("还没有配置 API Key，请按 NVDA+Ctrl+空格 打开设置。", kind="config")
        payload: dict[str, Any] = {
            "model": model or self.model,
            "messages": messages,
            "thinking": {"type": "disabled"},
            "temperature": self.temperature if temperature is None else temperature,
            "max_tokens": self.max_tokens if max_tokens is None else max_tokens,
            "stream": False,
        }
        if tools:
            payload["tools"] = tools
            payload["tool_choice"] = "auto"
        data = self._request("/chat/completions", payload, timeout=timeout)
        choices = data.get("choices") or []
        if not choices:
            raise ProviderError(f"响应里没有 choices：{str(data)[:300]}", kind="bad_response")
        message = choices[0].get("message") or {}
        calls = [
            ToolCall(
                id=call.get("id") or ("call_" + uuid.uuid4().hex[:12]),
                name=(call.get("function") or {}).get("name", ""),
                arguments=(call.get("function") or {}).get("arguments", "") or "",
            )
            for call in (message.get("tool_calls") or [])
        ]
        content = message.get("content") or ""
        if isinstance(content, list):
            content = "".join(part.get("text", "") for part in content if isinstance(part, dict))
        return ChatResult(
            content=str(content).strip(),
            tool_calls=calls,
            finish_reason=choices[0].get("finish_reason", ""),
            usage=data.get("usage") or {},
            raw=data,
        )

    def models(self) -> list[str]:
        data = self._request("/models", method="GET")
        return sorted(str(item.get("id", "")) for item in (data.get("data") or []))

    def test(self) -> str:
        if not self.api_key:
            raise ProviderError("没有 API Key", kind="config")
        try:
            ids = self.models()
        except ProviderError:
            result = self.chat(
                [{"role": "user", "content": "回复两个字：在线"}],
                max_tokens=8,
                timeout=30,
            )
            return result.content or "在线"
        return "模型：" + "、".join(ids[:8])

    def transcribe(self, wav_bytes: bytes, *, base_url: str, api_key: str, model: str) -> str:
        boundary = "----ale" + uuid.uuid4().hex
        parts: list[bytes] = []
        parts.append(
            (
                f"--{boundary}\r\nContent-Disposition: form-data; name=\"model\"\r\n\r\n{model}\r\n"
            ).encode("utf-8")
        )
        parts.append(
            (
                f"--{boundary}\r\nContent-Disposition: form-data; name=\"file\"; filename=\"speech.wav\"\r\n"
                "Content-Type: audio/wav\r\n\r\n"
            ).encode("utf-8")
            + wav_bytes
            + b"\r\n"
        )
        parts.append(f"--{boundary}--\r\n".encode("utf-8"))
        body = b"".join(parts)
        url = (base_url or "").rstrip("/") + "/audio/transcriptions"
        headers = {
            "Authorization": "Bearer " + api_key,
            "Content-Type": "multipart/form-data; boundary=" + boundary,
            "User-Agent": "AleAI-NVDA/0.1",
        }
        req = urllib.request.Request(url, data=body, headers=headers, method="POST")
        try:
            with self._opener().open(req, timeout=self.timeout) as resp:
                data = json.loads(resp.read().decode("utf-8", "replace"))
            return str(data.get("text", "")).strip()
        except urllib.error.HTTPError as exc:
            detail = ""
            try:
                detail = exc.read().decode("utf-8", "replace")[:300]
            except Exception:
                pass
            raise ProviderError(_http_message(exc.code, detail), kind=_kind_for(exc.code)) from exc
        except Exception as exc:  # noqa: BLE001
            raise ProviderError(f"转写失败：{exc}", kind="network") from exc


def _kind_for(status: int) -> str:
    if status == 401:
        return "auth"
    if status == 403:
        return "permission"
    if status == 404:
        return "not_found"
    if status == 429:
        return "rate_limit"
    if 500 <= status < 600:
        return "server"
    return "bad_request"


def _http_message(status: int, detail: str) -> str:
    hint = {
        401: "API Key 无效或已过期",
        403: "没有权限访问该模型",
        404: "接口地址或模型不存在",
        429: "请求太频繁或额度不足",
    }.get(status, "")
    text = f"HTTP {status}"
    if hint:
        text += "：" + hint
    if detail:
        try:
            parsed = json.loads(detail)
            message = (parsed.get("error") or {}).get("message")
            if message:
                text += "（" + str(message)[:200] + "）"
        except Exception:
            text += "（" + detail[:200] + "）"
    return text


def guess_mime(path: str) -> str:
    return mimetypes.guess_type(path)[0] or "application/octet-stream"
