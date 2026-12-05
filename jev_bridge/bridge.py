"""The loop: fast driver runs, supervisor verifies, agent takes over, fast driver resumes."""

from __future__ import annotations

import json
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

from .config import Settings
from .llm import ChatLLM
from .observe import Observation
from .takeover import Takeover, TakeoverContext, TakeoverResult, llm_takeover
from .verify import Verifier, VerifyResult
from .vision import actor as vision_actor
from .vision import click as vision_click
from .vision import locate as vision_locate
from .vision import screenshot as vision_screenshot


SHIM_JS = Path(__file__).with_name("shim.js").read_text(encoding="utf-8")


@dataclass
class Result:
    passed: bool
    rounds: int
    reason: str
    verification: VerifyResult | None
    elapsed_s: float
    log: list[dict] = field(default_factory=list)
    usage: dict = field(default_factory=dict)
    timings: dict = field(default_factory=dict)
    artifact: str | None = None

    def as_dict(self) -> dict:
        return {
            "passed": self.passed,
            "rounds": self.rounds,
            "reason": self.reason,
            "elapsed_s": self.elapsed_s,
            "usage": self.usage,
            "timings": self.timings,
            "artifact": self.artifact,
            "verification": self.verification.as_dict() if self.verification else None,
        }


class Bridge:
    """Run a fast browser agent, verify with an independent model, escalate when it stalls."""

    def __init__(
        self,
        url: str,
        goal: str,
        *,
        llm: ChatLLM | None = None,
        takeover: Takeover | None = None,
        verifier: Verifier | None = None,
        checks: tuple = (),
        max_rounds: int = 3,
        fast_budget: int = 40,
        min_confidence: float = 0.0,
        max_corrections: int = 1,
        artifact_dir: str | Path | None = None,
        vision: bool = True,
        visual_verify: bool = True,
        on_event: Callable[[dict], None] | None = None,
        agent: Any | None = None,
    ) -> None:
        if not goal or not goal.strip():
            raise ValueError("a goal is required")
        self.url = url
        self.goal = goal.strip()
        self.llm = llm
        self._settings = Settings.from_env()
        self._typesafe_key = self._settings.typesafe_api_key
        self.vision_enabled = bool(vision and self._typesafe_key)
        self.visual_verify = bool(visual_verify and self._typesafe_key)
        self.verifier = verifier or Verifier(
            llm=llm,
            checks=checks,
            image_loader=self._screenshot if self.visual_verify else None,
            visual_verify=self.visual_verify,
        )
        if takeover is not None:
            self.takeover: Takeover | None = takeover
        elif llm is not None:
            self.takeover = llm_takeover(llm)
        else:
            self.takeover = None
        self.max_rounds = max(1, max_rounds)
        self.fast_budget = max(1, fast_budget)
        self.min_confidence = max(0.0, float(min_confidence))
        self.max_corrections = max(0, int(max_corrections))
        self.artifact_dir = Path(artifact_dir) if artifact_dir else None
        self.on_event = on_event
        self.vision_takeover = vision_actor(llm, self._typesafe_key) if (self.vision_enabled and llm is not None) else None
        self._vision_used = False
        self._forced: set[str] = set()
        self.agent = agent
        self._log: list[dict] = []
        self._usage: dict = {}
        self._timings: dict = {"pump_ms": 0, "verify_ms": 0, "takeover_ms": 0}
        self._verdict_cache: dict[str, VerifyResult] = {}
        self._started = 0.0

    def run(self) -> Result:
        self._started = time.perf_counter()
        agent = self.agent or self._start_agent()
        self.agent = agent
        verification: VerifyResult | None = None

        rounds = 0
        for rounds in range(1, self.max_rounds + 1):
            self._emit("round", round=rounds, budget=self.fast_budget)
            self._vision_used = False
            self._forced = set()
            corrections = 0
            while True:
                self._pump(self.fast_budget)
                ended = self.agent.state.get("status")
                verification = self._verify(self.observe())
                self._emit("verified", **verification.as_dict())
                if verification.passed:
                    return self._finish(self._result(True, rounds, "verified", verification))
                if ended == "done" and corrections < self.max_corrections:
                    corrections += 1
                    self._emit("corrected", missing=verification.missing, attempt=corrections)
                    self._correct(verification.missing)
                    self._unlock()
                    continue
                break

            if self.takeover is None:
                return self._finish(self._result(False, rounds, "not verified, and no takeover is configured", verification))

            self._emit("takeover", missing=verification.missing, round=rounds)
            outcome = self._take_over(verification, rounds)
            self._emit("takeover_done", done=outcome.done, note=outcome.note)
            self._add_usage(outcome.usage)

            if outcome.done:
                verification = self._verify(self.observe(), fresh=True)
                self._emit("verified", **verification.as_dict())
                if verification.passed:
                    return self._finish(self._result(True, rounds, "verified after takeover", verification))

            if rounds < self.max_rounds:
                self._unlock()

        return self._finish(self._result(False, rounds, "round budget exhausted", verification))

    def observe(self) -> Observation:
        browser = getattr(self.agent, "browser", None)
        if browser is not None and hasattr(browser, "evaluate"):
            try:
                browser.evaluate(SHIM_JS)
                self.agent.state["page"] = browser.observe(screenshot=getattr(self.agent, "screenshots", False))
            except Exception:
                pass
        return Observation.from_snapshot(self.agent.snapshot())

    # --- fast driver -----------------------------------------------------

    def _start_agent(self) -> Any:
        import os

        import jev_ultrafast.agent as fast_agent
        from jev_ultrafast import Agent

        from .config import Settings

        settings = Settings.from_env()
        if settings.cdp_url:
            os.environ.setdefault("BU_CDP_URL", settings.cdp_url)
        from .browser_boot import discover_ws, ensure_browser

        if not settings.cdp_url:
            ws = discover_ws()
            if ws:
                os.environ.setdefault("BU_CDP_WS", ws)

        state = ensure_browser(settings)
        if not state.get("reachable"):
            raise RuntimeError("browser not reachable: " + str(state.get("start") or state))
        from .text import field_text as fast_field_text

        fast_agent.field_text = fast_field_text
        fast_agent.MAX_STEPS = max(fast_agent.MAX_STEPS, self.fast_budget * self.max_rounds + 10)
        agent = Agent(self.url, self.goal)
        self._focus_tab(agent)
        self._wait_for_content(agent, timeout=8.0)
        self._focus_tab(agent)
        self._quiesce(agent)
        return agent

    def _focus_tab(self, agent: Any) -> None:
        """Keep the working tab in front; never leave the user on another tab."""
        target = getattr(getattr(agent, "browser", None), "target", None)
        if not target:
            return
        try:
            agent.browser.call("Target.activateTarget", targetId=target)
            return
        except Exception:
            pass
        try:
            from browser_harness.helpers import cdp

            cdp("Target.activateTarget", targetId=target)
        except Exception:
            self._emit("warn", reason="could not focus the working tab")

    def _quiesce(self, agent: Any) -> None:
        """Stop animations and transitions so a decision is still valid when it lands."""
        css = (
            "*,*::before,*::after{animation-play-state:paused!important;"
            "animation-delay:0s!important;transition:none!important;"
            "scroll-behavior:auto!important;caret-color:transparent!important}"
        )
        try:
            agent.browser.evaluate(
                "(() => { if (window.__jevQuiet) return true; window.__jevQuiet = true;"
                " const s = document.createElement('style'); s.id = '__jevQuiet';"
                " s.textContent = " + repr(css) + "; (document.head || document.documentElement).appendChild(s);"
                " return true; })()"
            )
        except Exception as exc:
            self._emit("warn", reason="could not freeze animations: " + type(exc).__name__)

    def _wait_for_content(self, agent: Any, *, timeout: float) -> None:
        """Single-page apps finish painting after readyState is complete."""
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            page = agent.state.get("page") or {}
            if (page.get("actions") or []) or (page.get("text") or "").strip():
                return
            time.sleep(0.4)
            try:
                agent.state["page"] = agent.browser.observe(screenshot=getattr(agent, "screenshots", False))
            except Exception:
                pass

    def _pump(self, budget: int) -> None:
        if not hasattr(self.agent, "command"):
            self._pump_generator(budget)
            return
        agent = self.agent
        acted = 0
        stale_count = 0
        started = time.perf_counter()
        last_step = None
        while acted < budget:
            status = agent.state.get("status")
            if status in {"done", "blocked"}:
                break
            try:
                if hasattr(agent.browser, "evaluate"):
                    agent.browser.evaluate(SHIM_JS)
            except Exception:
                pass
            try:
                agent.command("predict")
            except Exception as exc:
                if type(exc).__name__ == "StalePage":
                    stale_count += 1
                    if stale_count >= 6:
                        self._emit("halt", reason="the page never settled")
                        break
                    self._emit("stale", reason="page still changing; looking again")
                    time.sleep(0.15)
                    continue
                if isinstance(exc, ValueError):
                    self._emit("halt", reason=str(exc))
                    break
                raise
            decisions = agent.state.get("decisions") or []
            decision = decisions[-1] if decisions else {}
            choice = decision.get("choice")
            confidence = decision.get("confidence")
            self._emit(
                "decision",
                choice=choice,
                operation=decision.get("operation"),
                confidence=confidence,
                target_confidence=decision.get("target_confidence"),
            )
            if (
                self.min_confidence
                and choice not in {"DONE", "BLOCKED"}
                and isinstance(confidence, (int, float))
                and confidence < self.min_confidence
            ):
                self._emit("low_confidence", choice=choice, confidence=confidence, threshold=self.min_confidence)
                break
            before_fp = (agent.state.get("page") or {}).get("fingerprint")
            try:
                agent.command("act", {"fingerprint": agent.state["page"]["fingerprint"]})
            except Exception as exc:
                if type(exc).__name__ == "StalePage":
                    stale_count += 1
                    choice = str(decision.get("choice"))
                    if stale_count >= 2 and choice not in self._forced and self._force_click(choice, agent.state.get("page") or {}):
                        self._forced.add(choice)
                        stale_count = 0
                        acted += 1
                        self._emit("force_click", choice=choice, reason="the page kept moving under the pointer")
                        try:
                            agent.state["page"] = agent.browser.observe(screenshot=getattr(agent, "screenshots", False))
                        except Exception:
                            pass
                        continue
                    if stale_count >= 6:
                        if self.vision_enabled and not self._vision_used and self._vision_click(decision, agent.state.get("page") or {}):
                            self._vision_used = True
                            stale_count = 0
                            continue
                        self._emit("halt", reason="the page kept changing before any action landed")
                        break
                    self._emit("stale", reason="page changed before acting; looking again")
                    time.sleep(0.2)
                    continue
                if isinstance(exc, ValueError):
                    self._emit("halt", reason=str(exc))
                    break
                raise
            acted += 1
            stale_count = 0
            history = agent.state.get("history") or []
            key = (len(history), agent.state.get("status"))
            if history and key != last_step:
                last_step = key
                last = history[-1] if history else {}
                self._emit(
                    "step",
                    n=len(history),
                    status=agent.state.get("status"),
                    action=last.get("action", ""),
                    ms=agent.state.get("elapsed_ms"),
                )
            entry = history[-1] if history else {}
            if (
                entry.get("kind") == "click"
                and entry.get("page_changed") is False
                and agent.state.get("status") not in {"done", "blocked"}
            ):
                label = str(entry.get("action") or "")
                self._emit("click_no_effect", label=label[:60])
                self._settle(agent, 4.0)
                if (agent.state.get("page") or {}).get("fingerprint") == before_fp:
                    for attempt in (1, 2):
                        if not self._retry_click(label, agent.state.get("page") or {}):
                            break
                        self._emit("retry_click", label=label[:60], attempt=attempt)
                        time.sleep(0.4 * attempt)
                        self._settle(agent, 3.0)
                        if (agent.state.get("page") or {}).get("fingerprint") != before_fp:
                            self._emit("retry_worked", label=label[:60])
                            break
        self._timings["pump_ms"] += int((time.perf_counter() - started) * 1000)

    def _pump_generator(self, budget: int) -> None:
        agent = self.agent
        seen = 0
        started = time.perf_counter()
        last_step = None
        try:
            for state in agent.run():
                seen += 1
                history = state.get("history") or []
                key = (len(history), state.get("status"))
                if key != last_step:
                    last_step = key
                    last = history[-1] if history else {}
                    self._emit(
                        "step",
                        n=len(history),
                        status=state.get("status"),
                        action=last.get("action", ""),
                        ms=state.get("elapsed_ms"),
                    )
                if seen >= budget:
                    self._emit("pause", reason="round step budget reached")
                    break
        except ValueError as exc:
            self._emit("halt", reason=str(exc))
        self._timings["pump_ms"] += int((time.perf_counter() - started) * 1000)

    # --- supervisor ------------------------------------------------------

    def _verify(self, observation: Observation, *, fresh: bool = False) -> VerifyResult:
        key = self._fingerprint(observation)
        if not fresh and key in self._verdict_cache:
            cached = self._verdict_cache[key]
            self._emit("verify_cached", passed=cached.passed)
            return cached
        started = time.perf_counter()
        result = self.verifier(observation, self.goal, self.agent.state.get("history", []))
        self._timings["verify_ms"] += int((time.perf_counter() - started) * 1000)
        self._add_usage(result.usage)
        self._verdict_cache[key] = result
        return result

    def _take_over(self, verification: VerifyResult, round_no: int) -> TakeoverResult:
        agent = self.agent
        browser = getattr(agent, "browser", None)
        observation = self.observe()
        ctx = TakeoverContext(
            goal=self.goal,
            feedback=list(verification.missing),
            observation=observation,
            browser=browser,
            page=observation.raw,
            round=round_no,
            target=getattr(browser, "target", None),
            session=getattr(browser, "session", None),
        )
        selected = self.takeover
        if self.vision_takeover is not None and len(observation.elements) < 5:
            selected = self.vision_takeover
        assert selected is not None
        started = time.perf_counter()
        try:
            return selected(ctx)
        except Exception as exc:
            return TakeoverResult(False, type(exc).__name__ + ": " + str(exc))
        finally:
            self._timings["takeover_ms"] += int((time.perf_counter() - started) * 1000)

    def _settle(self, agent: Any, timeout: float) -> bool:
        """Wait for a slow or still-rendering page to finish before judging it."""
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            try:
                ready = agent.browser.evaluate("document.readyState")
            except Exception:
                ready = None
            page = agent.state.get("page") or {}
            has_content = bool(page.get("actions") or (page.get("text") or "").strip())
            if ready == "complete" and has_content:
                return True
            time.sleep(0.25)
            try:
                agent.state["page"] = agent.browser.observe(screenshot=getattr(agent, "screenshots", False))
            except Exception:
                pass
        return False

    def _retry_click(self, label: str, page: dict) -> bool:
        action = next(
            (a for a in (page.get("actions") or []) if str(a.get("label")) == label and a.get("kind") == "click"),
            None,
        )
        if action is None:
            return False
        return self._force_click(str(action.get("id")), page)

    def _force_click(self, choice: str, page: dict) -> bool:
        """Click the observed node directly when geometry keeps going stale."""
        action = next((a for a in (page.get("actions") or []) if str(a.get("id")) == str(choice)), None)
        if action is None or action.get("kind") != "click":
            return False
        node = action.get("node")
        if not isinstance(node, int):
            return False
        js = (
            "(id => { const c = window.__jevFast; const e = c && c.nodes.get(id);"
            " if (!e || !e.isConnected) return false;"
            " if (e.matches(':disabled') || e.closest('[aria-disabled=true],[inert]')) return false;"
            " if (!e.checkVisibility({checkOpacity:true,checkVisibilityCSS:true})) return false;"
            " e.click(); return true; })(" + str(node) + ")"
        )
        try:
            return bool(self.agent.browser.evaluate(js))
        except Exception:
            return False

    def _screenshot(self) -> dict | None:
        browser = getattr(self.agent, "browser", None)
        if browser is None or not self._typesafe_key:
            return None
        return vision_screenshot(browser)

    def _vision_click(self, decision: dict, page: dict) -> bool:
        action = next(
            (a for a in (page.get("actions") or []) if str(a.get("id")) == str(decision.get("choice"))),
            None,
        )
        if action is None or action.get("kind") != "click":
            return False
        label = str(action.get("label") or "").split(" → ")[0].strip()
        if not label:
            return False
        try:
            shot = self._screenshot()
            if not shot:
                return False
            spot = vision_locate(self._typesafe_key, shot, label)
        except Exception as exc:
            self._emit("warn", reason="vision locate failed: " + str(exc)[:160])
            return False
        if spot["confidence"] < 0.4:
            self._emit("warn", reason="vision locate was not confident enough to click")
            return False
        vision_click(self.agent.browser, spot["x"], spot["y"])
        self._emit(
            "vision_click",
            label=label,
            confidence=spot["confidence"],
            ms=spot["ms"],
            x=round(spot["x"]),
            y=round(spot["y"]),
        )
        self._add_usage(spot.get("usage") or {})
        try:
            self.agent.state["page"] = self.agent.browser.observe(screenshot=False)
        except Exception:
            pass
        return True

    def _correct(self, missing: list[str]) -> None:
        """Tell the fast driver what is still missing instead of escalating."""
        lines = [self.goal, "", "Not finished. Still required:"]
        lines.extend("- " + item for item in missing[:6])
        self.agent.state["goal"] = "\n".join(lines)

    def _unlock(self) -> None:
        """Clear the stopped state so the fast driver may continue, and extend its budget."""
        agent = self.agent
        state = agent.state
        state["status"] = "ready"
        state["plan_index"] = 0
        state["decision"] = None
        if hasattr(agent, "pending_text"):
            agent.pending_text = None
        try:
            state["page"] = agent.browser.observe(screenshot=getattr(agent, "screenshots", False))
        except Exception as exc:
            self._emit("warn", reason="could not re-observe: " + str(exc))
        try:
            import jev_ultrafast.agent as fast_agent

            fast_agent.MAX_STEPS = max(
                fast_agent.MAX_STEPS,
                len(state.get("history", [])) + self.fast_budget,
            )
        except ImportError:
            pass

    # --- bookkeeping -----------------------------------------------------

    def _fingerprint(self, observation: Observation) -> str:
        return str(observation.raw.get("fingerprint") or (observation.url + "|" + observation.text[:200]))

    def _add_usage(self, usage: dict) -> None:
        for key in ("prompt_tokens", "completion_tokens", "input_tokens", "output_tokens"):
            value = usage.get(key)
            if isinstance(value, (int, float)):
                self._usage[key] = self._usage.get(key, 0) + value
        cost = usage.get("cost")
        if isinstance(cost, (int, float)):
            self._usage["cost"] = round(self._usage.get("cost", 0) + cost, 8)

    def _emit(self, kind: str, **data: Any) -> None:
        event = {"kind": kind, "t": round(time.perf_counter() - self._started, 2), **data}
        self._log.append(event)
        if self.on_event is not None:
            self.on_event(event)

    def _result(self, passed: bool, rounds: int, reason: str, verification: VerifyResult | None) -> Result:
        return Result(
            passed=passed,
            rounds=rounds,
            reason=reason,
            verification=verification,
            elapsed_s=round(time.perf_counter() - self._started, 2),
            log=self._log,
            usage=self._usage,
            timings={**self._timings, "total_ms": int((time.perf_counter() - self._started) * 1000)},
        )

    def _finish(self, result: Result) -> Result:
        if self.artifact_dir is not None:
            result.artifact = self._write_artifact(result)
        return result

    def _write_artifact(self, result: Result) -> str | None:
        try:
            self.artifact_dir.mkdir(parents=True, exist_ok=True)
            path = self.artifact_dir / ("run-" + time.strftime("%Y%m%d-%H%M%S") + ".json")
            observation = None
            try:
                observation = self.observe()
            except Exception:
                pass
            payload = {
                "goal": self.goal,
                "start_url": self.url,
                "result": result.as_dict(),
                "final_page": None
                if observation is None
                else {
                    "url": observation.url,
                    "title": observation.title,
                    "text": observation.text[:4000],
                    "elements": observation.element_payload(),
                },
                "log": self._log,
            }
            path.write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")
            return str(path)
        except Exception as exc:
            self._emit("warn", reason="could not write artifact: " + str(exc))
            return None
