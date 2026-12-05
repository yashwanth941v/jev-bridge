"""Image fallback: locate a target in a screenshot, and act when the DOM cannot help."""

from __future__ import annotations

import json
import time
from typing import Any

import httpx

from .llm import ChatLLM, LLMError
from .takeover import TakeoverContext, TakeoverResult

SYSTEMONE = "https://api.typesafe.ai/v1/systemone"

ACTOR_SYSTEM = """You control a browser page whose controls are not exposed as DOM elements.
You can see a screenshot of the page. Choose the single next visible control to click,
or DONE when the goal is visibly complete, or BLOCKED when nothing on screen can progress.
Return one JSON object: {"target": "<short description of the visible control>", "reason": "<short reason>"}"""


def screenshot(browser: Any) -> dict | None:
    page = browser.observe(screenshot=True)
    data = page.get("screenshot")
    if not data:
        return None
    return {
        "b64": data,
        "width": int(page.get("w") or 0),
        "height": int(page.get("h") or 0),
        "text": str(page.get("text") or ""),
    }


def locate(api_key: str, shot: dict, query: str, *, model: str = "jev-latest", timeout: float = 25.0) -> dict:
    if not shot.get("width") or not shot.get("height"):
        raise RuntimeError("screenshot has no size; cannot map coordinates")
    ref = "shot-" + str(int(time.time() * 1000))
    body = {
        "model": model,
        "state": {"shot": ref, "page_text": shot["text"][:1500]},
        "assets": {ref: {"type": "image", "format": "jpg", "data_base64": shot["b64"]}},
        "questions": {"where": {"type": "box", "instructions": "the " + query + " in " + chr(96) + "shot" + chr(96)}},
    }
    started = time.perf_counter()
    response = httpx.post(
        SYSTEMONE,
        json=body,
        headers={"Authorization": "Bearer " + api_key, "TypeSafe-Danger-Zone-Images": "true"},
        timeout=timeout,
    )
    if response.is_error:
        raise RuntimeError("TypeSafe image request failed: HTTP " + str(response.status_code) + " " + response.text[:200])
    data = response.json()
    answer = data["answers"]["where"]
    box = answer["box"]
    x = (box["left"] + box["right"]) / 2 * shot["width"]
    y = (box["top"] + box["bottom"]) / 2 * shot["height"]
    return {
        "x": x,
        "y": y,
        "confidence": float(answer.get("confidence") or 0),
        "box": box,
        "ms": int((time.perf_counter() - started) * 1000),
        "usage": data.get("usage") or {},
    }


def click(browser: Any, x: float, y: float) -> None:
    for event in ("mousePressed", "mouseReleased"):
        browser.call("Input.dispatchMouseEvent", type=event, x=x, y=y, button="left", clickCount=1)


def actor(llm: ChatLLM, api_key: str, *, max_steps: int = 3, min_confidence: float = 0.45):
    """Visual fallback for pages that expose nothing clickable as a DOM element."""

    def run(ctx: TakeoverContext) -> TakeoverResult:
        usage: dict = {}
        note = ""
        for step in range(1, max_steps + 1):
            shot = screenshot(ctx.browser)
            if shot is None:
                return TakeoverResult(False, "no screenshot available", usage)
            payload = json.dumps(
                {
                    "goal": ctx.goal,
                    "what_is_missing": ctx.feedback,
                    "step": step,
                    "visible_text": shot["text"][:1200],
                },
                ensure_ascii=False,
            )
            try:
                answer = llm.json_image(ACTOR_SYSTEM, payload, shot["b64"])
            except LLMError as exc:
                return TakeoverResult(False, str(exc), usage)
            _add(usage, llm.last_usage)

            target = str(answer.get("target") or "").strip()
            if target.upper() == "DONE":
                return TakeoverResult(True, "the visual fallback reported done", usage)
            if not target or target.upper() == "BLOCKED":
                return TakeoverResult(False, str(answer.get("reason") or "nothing visible to click"), usage)
            try:
                spot = locate(api_key, shot, target)
            except Exception as exc:
                return TakeoverResult(False, str(exc), usage)
            _add(usage, spot.get("usage") or {})
            if spot["confidence"] < min_confidence:
                return TakeoverResult(False, "low-confidence location for " + target, usage)
            click(ctx.browser, spot["x"], spot["y"])
            note = "clicked " + repr(target) + " at " + str(round(spot["x"])) + "," + str(round(spot["y"]))
            ctx.feedback = ctx.feedback + ["clicked " + target]
            time.sleep(0.4)
        return TakeoverResult(False, note or "visual step budget exhausted", usage)

    return run


def _add(total: dict, usage: dict) -> None:
    for key in ("prompt_tokens", "completion_tokens", "input_tokens", "output_tokens"):
        value = usage.get(key)
        if isinstance(value, (int, float)):
            total[key] = total.get(key, 0) + value
    cost = usage.get("cost")
    if isinstance(cost, (int, float)):
        total["cost"] = round(total.get("cost", 0) + cost, 8)
