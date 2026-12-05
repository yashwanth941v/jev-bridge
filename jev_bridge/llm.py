"""One small OpenAI-compatible client.

Works with OpenAI, OpenRouter, Groq, Together, DeepSeek, Ollama, vLLM,
LiteLLM, or any gateway that speaks /chat/completions. No SDK needed.
"""

from __future__ import annotations

import json
import re
import time

import httpx

_CLIENT = httpx.Client(timeout=120.0)


class LLMError(RuntimeError):
    pass


class ChatLLM:
    def __init__(
        self,
        base_url: str,
        api_key: str,
        model: str,
        *,
        timeout: float = 120.0,
        retries: int = 2,
        max_tokens: int | None = None,
        thinking: dict | None = None,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.api_key = api_key
        self.model = model
        self.timeout = timeout
        self.retries = retries
        self.max_tokens = max_tokens
        self.thinking = thinking
        self.last_usage: dict = {}

    def chat(self, system: str, user: str, *, json_mode: bool = True, temperature: float = 0.0) -> str:
        body: dict = {
            "model": self.model,
            "temperature": temperature,
            "messages": [
                {"role": "system", "content": system},
                {"role": "user", "content": user},
            ],
        }
        return self._post(self._prepare(body, json_mode))

    def chat_image(
        self,
        system: str,
        user: str,
        image_b64: str,
        *,
        mime: str = "image/jpeg",
        json_mode: bool = True,
    ) -> str:
        body: dict = {
            "model": self.model,
            "temperature": 0.0,
            "messages": [
                {"role": "system", "content": system},
                {
                    "role": "user",
                    "content": [
                        {"type": "text", "text": user},
                        {"type": "image_url", "image_url": {"url": "data:" + mime + ";base64," + image_b64}},
                    ],
                },
            ],
        }
        return self._post(self._prepare(body, json_mode))

    def json(self, system: str, user: str) -> dict:
        return parse_json(self.chat(system, user, json_mode=True))

    def json_image(self, system: str, user: str, image_b64: str, *, mime: str = "image/jpeg") -> dict:
        return parse_json(self.chat_image(system, user, image_b64, mime=mime))

    def _prepare(self, body: dict, json_mode: bool) -> dict:
        if json_mode:
            body["response_format"] = {"type": "json_object"}
        if self.max_tokens:
            body["max_tokens"] = self.max_tokens
        if self.thinking:
            body.update(self.thinking)
        return body

    def _post(self, body: dict) -> str:
        url = self.base_url + "/chat/completions"
        last = ""
        for attempt in range(self.retries + 1):
            try:
                response = _CLIENT.post(
                    url,
                    json=body,
                    headers={"Authorization": "Bearer " + self.api_key},
                    timeout=self.timeout,
                )
            except httpx.HTTPError as exc:
                last = str(exc)
                if attempt < self.retries:
                    time.sleep(0.6 * 2**attempt)
                    continue
                raise LLMError("model connection failed: " + last) from None
            if response.status_code in {429, 500, 502, 503, 529} and attempt < self.retries:
                last = "HTTP " + str(response.status_code)
                time.sleep(0.6 * 2**attempt)
                continue
            if response.is_error:
                raise LLMError(f"model provider returned HTTP {response.status_code}: {response.text[:300]}")
            data = response.json()
            self.last_usage = data.get("usage") or {}
            try:
                return data["choices"][0]["message"]["content"] or ""
            except (KeyError, IndexError, TypeError):
                raise LLMError("model response had no message content") from None
        raise LLMError("model unavailable: " + last)


def parse_json(raw: str) -> dict:
    text = (raw or "").strip()
    fence = chr(96) * 3
    if text.startswith(fence):
        text = re.sub(r"^" + fence + r"[a-zA-Z]*", "", text).strip()
        if text.endswith(fence):
            text = text[: -len(fence)].strip()
    start, end = text.find("{"), text.rfind("}")
    if start == -1 or end == -1 or end < start:
        raise LLMError(f"no JSON object in model output: {text[:200]!r}")
    try:
        value = json.loads(text[start : end + 1])
    except json.JSONDecodeError as exc:
        raise LLMError(f"invalid JSON from model: {exc}") from None
    if not isinstance(value, dict):
        raise LLMError("model output was not a JSON object")
    return value
