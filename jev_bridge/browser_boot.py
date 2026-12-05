"""Find or start a Chromium that exposes a CDP port."""

from __future__ import annotations

import subprocess
import sys
import time
from pathlib import Path

import httpx

from .config import Settings

APPS = [
    "Helium",
    "Google Chrome",
    "Chromium",
    "Google Chrome Canary",
    "Brave Browser",
    "Microsoft Edge",
]


def cdp_url(settings: Settings, port: int | None = None) -> str:
    if settings.cdp_url:
        return settings.cdp_url.rstrip("/")
    return "http://127.0.0.1:" + str(port or 9222)


def browser_reachable(settings: Settings) -> dict:
    if settings.cdp_url:
        return _probe(cdp_url(settings))
    for port in (9222, discover_port()):
        if not port:
            continue
        state = _probe(cdp_url(settings, port))
        if state.get("reachable"):
            return state
    port = discover_port()
    if port:
        import socket

        try:
            with socket.create_connection(("127.0.0.1", port), timeout=2):
                return {"reachable": True, "url": "ws://127.0.0.1:" + str(port), "mode": "websocket"}
        except OSError:
            pass
    return _probe(cdp_url(settings, 9222))


def _probe(url: str) -> dict:
    url = url.rstrip("/")
    try:
        response = httpx.get(url + "/json/version", timeout=3.0)
        if response.status_code == 200:
            return {"reachable": True, "url": url, "browser": response.json().get("Browser", "")}
        return {"reachable": False, "url": url, "status": response.status_code}
    except Exception as exc:
        return {"reachable": False, "url": url, "error": type(exc).__name__}


def start_browser(settings: Settings) -> dict:
    """Best effort: open an installed Chromium with the debug port. Never raises."""
    if sys.platform != "darwin":
        return {"started": False, "reason": "automatic start is macOS only; run one with --remote-debugging-port"}
    url = cdp_url(settings, discover_port())
    port = url.rsplit(":", 1)[-1] if ":" in url else "9222"
    for name in APPS:
        app = "/Applications/" + name + ".app"
        if not Path(app).exists():
            continue
        try:
            subprocess.run(
                ["open", "-a", app, "--args", "--remote-debugging-port=" + port],
                check=False,
                capture_output=True,
                timeout=15,
            )
        except Exception as exc:
            return {"started": False, "app": name, "reason": type(exc).__name__}
        for _ in range(10):
            time.sleep(1)
            if browser_reachable(settings).get("reachable"):
                return {"started": True, "app": name}
        return {
            "started": False,
            "app": name,
            "reason": "no debug port appeared; it may already be running. Quit it and retry.",
        }
    return {"started": False, "reason": "no Chromium browser found in /Applications"}


def ensure_browser(settings: Settings) -> dict:
    state = browser_reachable(settings)
    if state.get("reachable"):
        return state
    started = start_browser(settings)
    state["start"] = started
    state["reachable"] = bool(started.get("started"))
    return state


PROFILE_DIRS = [
    Path.home() / "Library/Application Support/Google/Chrome",
    Path.home() / "Library/Application Support/Helium",
    Path.home() / "Library/Application Support/Chromium",
    Path.home() / "Library/Application Support/Google/Chrome Canary",
    Path.home() / "Library/Application Support/BraveSoftware/Brave-Browser",
    Path.home() / "Library/Application Support/Microsoft Edge",
]


def discover_ws() -> str | None:
    """Chrome 147+ writes the WebSocket path next to the port."""
    for directory in PROFILE_DIRS:
        candidate = directory / "DevToolsActivePort"
        try:
            lines = candidate.read_text(encoding="utf-8").splitlines()
        except Exception:
            continue
        if len(lines) >= 2 and lines[0].strip().isdigit():
            return "ws://127.0.0.1:" + lines[0].strip() + lines[1].strip()
    return None


def discover_port() -> int | None:
    """Chrome 136+ ignores --remote-debugging-port on the default profile.
    Enabling chrome://inspect/#remote-debugging writes the real port here."""
    for directory in PROFILE_DIRS:
        candidate = directory / "DevToolsActivePort"
        try:
            first = candidate.read_text(encoding="utf-8").splitlines()[0].strip()
        except Exception:
            continue
        if first.isdigit():
            return int(first)
    return None
