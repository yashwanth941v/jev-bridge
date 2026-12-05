"""MCP server: expose jev-bridge as a tool an agent can call.

Speaks MCP over stdio, newline-delimited JSON-RPC. Prints nothing to stdout
except protocol messages; everything else goes to stderr.
"""

from __future__ import annotations

import contextlib
import json
import sys
import time
from pathlib import Path
from typing import Any

from .bridge import Bridge
from .config import Settings, load_env, thinking_body
from .llm import ChatLLM
from .takeover import command_takeover, llm_takeover

SERVER_INFO = {"name": "jev-bridge", "version": "0.1.0"}
DEFAULT_PROTOCOL = "2024-11-05"

TOOLS: list[dict] = [
    {
        "name": "complete_web_task",
        "description": (
            "Drive the user's real, already signed-in browser to complete one web task and verify it. "
            "Use this whenever the user asks to open a site, search, fill a form, compare options, or reach "
            "a specific page. Give the exact finish line in goal, including every required detail "
            "(names, dates, filters) and what should be visible when done. Set do_not_submit or "
            "do_not_purchase when the user only wants to see a page. Returns passed true only when an "
            "independent model confirms the goal is visibly satisfied, plus evidence and cost."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "url": {"type": "string", "description": "The page to start on."},
                "goal": {
                    "type": "string",
                    "description": "The finish line: what must be true and visible when the task is done.",
                },
                "budget": {
                    "type": "integer",
                    "description": "Fast actions per round. Default 30; raise for long forms.",
                    "default": 30,
                },
                "rounds": {
                    "type": "integer",
                    "description": "Verify-and-retry rounds. Default 2.",
                    "default": 2,
                },
                "min_confidence": {
                    "type": "number",
                    "description": "Below this confidence the agent asks for help instead of clicking. 0 disables.",
                    "default": 0,
                },
                "takeover_cmd": {
                    "type": "string",
                    "description": "Optional shell command for the caller's own agent. Receives JEV_TARGET, JEV_SESSION, JEV_URL, JEV_GOAL, JEV_MISSING.",
                },
            },
            "required": ["url", "goal"],
        },
    },
    {
        "name": "check_setup",
        "description": (
            "Report whether jev-bridge can run: keys present, dependencies importable, browser reachable. "
            "Call this before the first task, or when a task fails with a connection error."
        ),
        "inputSchema": {"type": "object", "properties": {}},
    },
]


def _llm(settings: Settings, *, thinking: str, max_tokens: int | None = None) -> ChatLLM:
    assert settings.supervisor_api_key
    return ChatLLM(
        settings.supervisor_base_url,
        settings.supervisor_api_key,
        settings.supervisor_model,
        max_tokens=max_tokens,
        thinking=thinking_body(thinking),
    )


def _browser_reachable(settings: Settings) -> dict:
    import httpx

    url = settings.cdp_url or "http://127.0.0.1:9222"
    try:
        response = httpx.get(url.rstrip("/") + "/json/version", timeout=3.0)
        if response.status_code == 200:
            return {"reachable": True, "url": url, "browser": response.json().get("Browser", "")}
        return {"reachable": False, "url": url, "status": response.status_code}
    except Exception as exc:
        return {"reachable": False, "url": url, "error": type(exc).__name__}


BROWSER_APPS = [
    "Helium",
    "Google Chrome",
    "Chromium",
    "Google Chrome Canary",
    "Brave Browser",
    "Microsoft Edge",
]


def _start_browser(settings: Settings) -> dict:
    """Best effort: open a Chromium with the debug port. Never raises."""
    import subprocess
    import time

    if sys.platform != "darwin":
        return {"started": False, "reason": "automatic browser start is macOS only; start one with --remote-debugging-port=9222"}

    url = (settings.cdp_url or "http://127.0.0.1:9222").rstrip("/")
    port = url.rsplit(":", 1)[-1] if ":" in url else "9222"
    for name in BROWSER_APPS:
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
            if _browser_reachable(settings).get("reachable"):
                return {"started": True, "app": name}
        return {
            "started": False,
            "app": name,
            "reason": "no debug port appeared; it may already be running. Quit it and retry, or start it with --remote-debugging-port=" + port,
        }
    return {"started": False, "reason": "no Chromium browser found in /Applications"}


def check_setup(_args: dict) -> dict:
    load_env()
    settings = Settings.from_env()
    problems = settings.problems()
    versions: dict[str, str] = {}
    for module in ("jev_ultrafast", "browser_harness"):
        try:
            versions[module] = __import__(module).__dict__.get("__version__", "installed")
        except Exception as exc:
            problems.append(module + " is not importable (" + type(exc).__name__ + ")")
    return {
        "ready": not problems,
        "problems": problems,
        "browser": _browser_reachable(settings),
        "fast_driver": "jev",
        "supervisor": settings.supervisor_model,
        "versions": versions,
        "hint": "If the browser is not reachable, start Chromium with --remote-debugging-port=9222.",
    }


def complete_web_task(args: dict) -> dict:
    url = str(args.get("url") or "").strip()
    goal = str(args.get("goal") or "").strip()
    if not url or not goal:
        return {"passed": False, "error": "url and goal are required"}

    load_env()
    settings = Settings.from_env()
    problems = settings.problems()
    if problems:
        return {"passed": False, "error": "not configured", "problems": problems}

    reachable = _browser_reachable(settings)
    if not reachable.get("reachable"):
        started = _start_browser(settings)
        if not started.get("started"):
            return {
                "passed": False,
                "error": "browser not reachable",
                "browser": reachable,
                "start": started,
                "hint": "Ask the user to quit their browser, then retry; a running browser ignores the debug flag.",
            }

    verifier_llm = _llm(settings, thinking=settings.supervisor_thinking, max_tokens=settings.supervisor_max_tokens)
    takeover_llm = _llm(settings, thinking=settings.takeover_thinking)
    custom = str(args.get("takeover_cmd") or "").strip()
    takeover = command_takeover(custom) if custom else llm_takeover(takeover_llm)

    bridge = Bridge(
        url,
        goal,
        llm=verifier_llm,
        takeover=takeover,
        max_rounds=int(args.get("rounds") or 2),
        fast_budget=int(args.get("budget") or 30),
        min_confidence=float(args.get("min_confidence") or 0),
        artifact_dir=Path("artifacts"),
    )
    started = time.perf_counter()
    result = bridge.run()
    payload = result.as_dict()
    payload["wall_seconds"] = round(time.perf_counter() - started, 2)
    if result.verification is not None:
        payload["evidence"] = result.verification.evidence
    payload["next"] = (
        "Done. Report the evidence to the user."
        if result.passed
        else "Not done. Read the artifact, then either adjust the goal, raise budget/rounds, or tell the user what blocked it."
    )
    return payload


def _handle(message: dict) -> dict | None:
    method = message.get("method")
    request_id = message.get("id")
    params = message.get("params") or {}

    if method == "initialize":
        requested = params.get("protocolVersion") if isinstance(params, dict) else None
        return {
            "jsonrpc": "2.0",
            "id": request_id,
            "result": {
                "protocolVersion": requested if isinstance(requested, str) else DEFAULT_PROTOCOL,
                "capabilities": {"tools": {}},
                "serverInfo": SERVER_INFO,
            },
        }
    if method in {"notifications/initialized", "notifications/cancelled"} or (method or "").startswith("notifications/"):
        return None
    if method == "ping":
        return {"jsonrpc": "2.0", "id": request_id, "result": {}}
    if method == "tools/list":
        return {"jsonrpc": "2.0", "id": request_id, "result": {"tools": TOOLS}}
    if method == "tools/call":
        name = params.get("name")
        arguments = params.get("arguments") or {}
        runner = {"complete_web_task": complete_web_task, "check_setup": check_setup}.get(name)
        if runner is None:
            return {
                "jsonrpc": "2.0",
                "id": request_id,
                "error": {"code": -32602, "message": "unknown tool: " + str(name)},
            }
        try:
            with contextlib.redirect_stdout(sys.stderr):
                payload = runner(arguments)
        except Exception as exc:
            payload = {"passed": False, "error": type(exc).__name__ + ": " + str(exc)}
        return {
            "jsonrpc": "2.0",
            "id": request_id,
            "result": {
                "content": [{"type": "text", "text": json.dumps(payload, ensure_ascii=False, indent=2)}],
                "isError": bool(payload.get("error")) and not payload.get("passed"),
            },
        }
    if request_id is None:
        return None
    return {"jsonrpc": "2.0", "id": request_id, "error": {"code": -32601, "message": "method not found: " + str(method)}}


def main() -> int:
    load_env()
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        try:
            message = json.loads(line)
        except json.JSONDecodeError:
            continue
        response = _handle(message)
        if response is None:
            continue
        sys.stdout.write(json.dumps(response, ensure_ascii=False) + "\n")
        sys.stdout.flush()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
