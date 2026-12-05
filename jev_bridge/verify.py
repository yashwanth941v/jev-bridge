"""Independent checking. The fast driver's own DONE claim is never trusted."""

from __future__ import annotations

import json
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from typing import Any

from .llm import ChatLLM, LLMError
from .observe import Observation

Check = tuple[str, Callable[[Observation], Any]]

VISION_SYSTEM = """You verify whether a browser task is actually complete, using a screenshot of the page.
Judge only what is visible in the screenshot and the text you are given. Do not trust any claim by another agent.
Return one JSON object with exactly these keys:
  "passed": boolean, true only when every requirement is visibly satisfied
  "missing": array of short strings, one per unmet requirement, empty when passed
  "evidence": array of short strings describing what you see, supporting the verdict
Never write prose outside the JSON object."""

VERIFIER_SYSTEM = """You verify whether a browser task is actually complete.
Judge only from the state you are given. Do not assume, and do not trust any claim made by another agent.
A visible matching result is not proof that every requested option, filter, date or field was applied.
Return one JSON object with exactly these keys:
  "passed": boolean, true only when every requirement is visibly satisfied
  "missing": array of short strings, one per unmet requirement, empty when passed
  "evidence": array of short strings, quoted from the visible state, supporting the verdict
Never write prose outside the JSON object."""


@dataclass
class VerifyResult:
    passed: bool
    missing: list[str] = field(default_factory=list)
    evidence: list[str] = field(default_factory=list)
    note: str = ""
    source: str = "checks"
    usage: dict = field(default_factory=dict)
    latency_ms: int = 0

    def as_dict(self) -> dict:
        return {
            "passed": self.passed,
            "missing": self.missing,
            "evidence": self.evidence,
            "note": self.note,
            "source": self.source,
            "latency_ms": self.latency_ms,
        }


class Verifier:
    def __init__(
        self,
        llm: ChatLLM | None = None,
        checks: Sequence[Check] = (),
        max_text: int = 3000,
        max_elements: int = 60,
        image_loader: Callable[[], dict | None] | None = None,
        visual_verify: bool = False,
    ) -> None:
        self.llm = llm
        self.checks = list(checks)
        self.max_text = max_text
        self.max_elements = max_elements
        self.image_loader = image_loader
        self.visual_verify = visual_verify

    def __call__(
        self,
        observation: Observation,
        goal: str,
        history: Sequence[dict] | None = None,
    ) -> VerifyResult:
        missing: list[str] = []
        evidence: list[str] = []
        for name, check in self.checks:
            try:
                outcome = check(observation)
            except Exception as exc:
                missing.append(name + ": check crashed (" + type(exc).__name__ + ")")
                continue
            if isinstance(outcome, tuple):
                ok = bool(outcome[0])
                note = str(outcome[1]) if len(outcome) > 1 else ""
            else:
                ok, note = bool(outcome), ""
            if ok:
                evidence.append(name + ": " + (note or "ok"))
            else:
                missing.append(name + ": " + (note or "failed"))
        if missing:
            return VerifyResult(False, missing, evidence, "a deterministic check failed", "checks")
        if self.llm is None:
            if not self.checks:
                return VerifyResult(False, ["no verifier is configured"], [], "add a check or a supervising model", "none")
            return VerifyResult(True, [], evidence, "deterministic checks only", "checks")

        payload = {
            "goal": goal,
            "page": {
                "url": observation.url,
                "title": observation.title,
                "visible_text": observation.text[: self.max_text],
            },
            "elements": observation.element_payload()[: self.max_elements],
            "recent_actions": [
                {k: item.get(k) for k in ("action", "kind", "text", "page_changed")}
                for item in list(history or [])[-6:]
            ],
        }
        started = _now_ms()
        try:
            answer = self.llm.json(VERIFIER_SYSTEM, json.dumps(payload, ensure_ascii=False))
        except LLMError as exc:
            return VerifyResult(False, ["the verification model failed"], evidence, str(exc), "llm", latency_ms=_now_ms() - started)

        passed = answer.get("passed")
        if not isinstance(passed, bool):
            return VerifyResult(False, ["the verification model returned no verdict"], evidence, "invalid verifier response", "llm")
        model_missing = [str(item) for item in (answer.get("missing") or [])][:12]
        model_evidence = [str(item) for item in (answer.get("evidence") or [])][:12]
        result = VerifyResult(
            passed=passed,
            missing=[] if passed else (model_missing or ["the goal is not visibly satisfied"]),
            evidence=evidence + model_evidence,
            note="independent model verdict",
            source="llm",
            usage=dict(getattr(self.llm, "last_usage", {}) or {}),
            latency_ms=_now_ms() - started,
        )
        if result.passed or not self.visual_verify or self.image_loader is None:
            return result
        if not observation.looks_visual():
            return result
        try:
            shot = self.image_loader()
        except Exception:
            return result
        if not shot:
            return result
        visual_started = _now_ms()
        try:
            visual = self.llm.json_image(VISION_SYSTEM, json.dumps(payload, ensure_ascii=False), shot["b64"])
        except LLMError:
            return result
        if visual.get("passed") is True:
            seen = [str(item) for item in (visual.get("evidence") or [])][:8]
            return VerifyResult(
                True,
                [],
                seen,
                "visual verdict overruled the text verdict",
                "vision",
                usage=dict(getattr(self.llm, "last_usage", {}) or {}),
                latency_ms=_now_ms() - visual_started,
            )
        return result


def _now_ms() -> int:
    import time

    return int(time.perf_counter() * 1000)
