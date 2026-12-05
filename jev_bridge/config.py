"""Settings and .env loading. Nothing here touches the network."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path


def load_env(path: str | Path | None = None) -> Path | None:
    """Load a .env without overriding variables that are already set."""
    candidates = [Path(path)] if path else [Path.cwd() / ".env", Path.home() / ".jev-bridge.env"]
    for candidate in candidates:
        if not candidate.is_file():
            continue
        for line in candidate.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            name, value = line.split("=", 1)
            os.environ.setdefault(name.strip(), value.strip().strip('"').strip("'"))
        return candidate
    return None


def thinking_body(level: str | None) -> dict:
    """Map a friendly level onto the request fields providers actually accept."""
    level = (level or "").strip().lower()
    if level == "disabled":
        return {"thinking": {"type": "disabled"}}
    if level == "low":
        return {"reasoning": {"effort": "low"}}
    if level == "high":
        return {"reasoning": {"effort": "high"}}
    return {}


@dataclass(frozen=True)
class Settings:
    typesafe_api_key: str | None
    text_api_key: str | None
    text_base_url: str
    text_model: str
    supervisor_base_url: str
    supervisor_api_key: str | None
    supervisor_model: str
    supervisor_thinking: str
    takeover_thinking: str
    supervisor_max_tokens: int
    cdp_url: str | None

    @classmethod
    def from_env(cls) -> "Settings":
        return cls(
            typesafe_api_key=os.environ.get("TYPESAFE_API_KEY") or None,
            text_api_key=os.environ.get("TEXT_MODEL_API_KEY") or None,
            text_base_url=os.environ.get("TEXT_MODEL_BASE_URL") or "https://api.deepseek.com/v1",
            text_model=os.environ.get("TEXT_MODEL") or "deepseek-chat",
            supervisor_base_url=(
                os.environ.get("SUPERVISOR_BASE_URL")
                or os.environ.get("OPENAI_BASE_URL")
                or "https://api.openai.com/v1"
            ),
            supervisor_api_key=os.environ.get("SUPERVISOR_API_KEY") or os.environ.get("OPENAI_API_KEY"),
            supervisor_model=os.environ.get("SUPERVISOR_MODEL") or "gpt-4.1-mini",
            supervisor_thinking=os.environ.get("SUPERVISOR_THINKING") or "disabled",
            takeover_thinking=os.environ.get("TAKEOVER_THINKING") or "low",
            supervisor_max_tokens=int(os.environ.get("SUPERVISOR_MAX_TOKENS") or 400),
            cdp_url=os.environ.get("BROWSER_CDP_URL") or None,
        )

    def problems(self) -> list[str]:
        missing: list[str] = []
        if not self.typesafe_api_key:
            missing.append("TYPESAFE_API_KEY is not set, so the fast driver cannot make any decision.")
        if not self.text_api_key:
            missing.append("TEXT_MODEL_API_KEY is not set, so the fast driver cannot type into fields.")
        if not self.supervisor_api_key:
            missing.append("SUPERVISOR_API_KEY is not set, so nothing can verify or take over.")
        return missing
