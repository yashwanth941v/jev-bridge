"""Text generation for TYPE_TEXT, with reasoning disabled.

Jev's own helper sends a reasoning-effort field that costs seconds per typed
field. The field value is a short, mechanical extraction, so this version asks
for the same JSON with thinking off. Set TEXT_MODEL_THINKING=low or default to
fall back to reasoning.
"""

from __future__ import annotations

import json
import os
import time

from jev_ultrafast.model import post_json
from jev_ultrafast.questions import TEXT_VALUE

from .config import thinking_body


def field_text(context: dict):
    key = os.environ.get("TEXT_MODEL_API_KEY")
    if not key:
        raise ValueError("TYPE_TEXT needs TEXT_MODEL_API_KEY; no text is hardcoded or guessed.")
    base = os.environ.get("TEXT_MODEL_BASE_URL", "https://api.deepseek.com/v1").rstrip("/")
    model = os.environ.get("TEXT_MODEL", "deepseek-chat")
    extra = thinking_body(os.environ.get("TEXT_MODEL_THINKING") or "disabled")
    started = time.perf_counter()
    result = post_json(
        base + "/chat/completions",
        key,
        {
            "model": model,
            "max_tokens": 200,
            "response_format": {"type": "json_object"},
            **extra,
            "messages": [
                {"role": "system", "content": TEXT_VALUE},
                {"role": "user", "content": json.dumps(context)},
            ],
        },
    )
    try:
        output = json.loads(result["choices"][0]["message"]["content"])
        value = output["text"]
        if set(output) != {"text"} or not isinstance(value, str) or not value.strip() or len(value) > 2000:
            raise ValueError()
    except (ValueError, KeyError, TypeError):
        raise ValueError("Text helper returned no valid field value; nothing typed.") from None
    return value, {
        "model": model,
        "latency_ms": round((time.perf_counter() - started) * 1000),
        "usage": result.get("usage", {}),
    }
