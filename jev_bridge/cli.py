"""Command line: doctor, run."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from .bridge import Bridge
from .config import Settings, load_env, thinking_body
from .llm import ChatLLM
from .takeover import command_takeover, llm_takeover


def _llm(settings: Settings, *, thinking: str, max_tokens: int | None = None) -> ChatLLM | None:
    if not settings.supervisor_api_key:
        return None
    return ChatLLM(
        settings.supervisor_base_url,
        settings.supervisor_api_key,
        settings.supervisor_model,
        max_tokens=max_tokens,
        thinking=thinking_body(thinking),
    )


def _print_event(event: dict) -> None:
    kind = event.get("kind")
    t = event.get("t")
    if kind == "round":
        print("[{:>6.2f}s] round {} (budget {} steps)".format(t, event.get("round"), event.get("budget")))
    elif kind == "decision":
        conf = event.get("confidence")
        extra = "" if conf is None else "  conf={:.2f}".format(conf)
        print("  choose:", event.get("operation") or event.get("choice"), extra)
    elif kind == "step":
        print("  step {:>3}  {}".format(event.get("n"), str(event.get("action") or "").split(" \u2192 ")[0][:64]))
    elif kind == "verified":
        verdict = "pass" if event.get("passed") else "fail"
        detail = "" if event.get("passed") else "  " + "; ".join(event.get("missing") or [])[:200]
        print("  verify: {} ({}){}".format(verdict, event.get("source"), detail))
    elif kind == "verify_cached":
        print("  verify: reused the previous verdict (page unchanged)")
    elif kind == "corrected":
        print("  not done; telling the fast driver what is missing (attempt {}): {}".format(event.get("attempt"), "; ".join(event.get("missing") or [])[:160]))
    elif kind == "takeover":
        print("  handing over: " + "; ".join(event.get("missing") or [])[:200])
    elif kind == "takeover_done":
        print("  handed back: done={}  {}".format(event.get("done"), str(event.get("note") or "")[:140]))
    elif kind == "click_no_effect":
        print("  click had no effect: {}; waiting for the page".format(event.get("label")))
    elif kind == "retry_click":
        print("  retrying the same element (attempt {})".format(event.get("attempt")))
    elif kind == "retry_worked":
        print("  retry worked")
    elif kind == "vision_click":
        print("  vision: clicked {} at {},{} (conf {:.2f}, {} ms)".format(event.get("label"), event.get("x"), event.get("y"), event.get("confidence") or 0, event.get("ms")))
    elif kind == "low_confidence":
        print("  low confidence ({:.2f} < {:.2f}); escalating instead of acting".format(event.get("confidence") or 0, event.get("threshold") or 0))
    elif kind in {"halt", "pause", "warn", "stale"}:
        print("  " + kind + ": " + str(event.get("reason") or ""))


def doctor(args: argparse.Namespace) -> int:
    path = load_env(args.env)
    settings = Settings.from_env()
    print("env file: " + (str(path) if path else "none found"))
    problems = settings.problems()
    for probe, label in (("jev_ultrafast", "fast driver"), ("browser_harness", "browser bridge")):
        try:
            module = __import__(probe)
            print(label + ": " + probe + " " + str(getattr(module, "__version__", "installed")))
        except Exception as exc:
            problems.append(label + " is not importable (" + type(exc).__name__ + ")")
    print("supervisor: " + settings.supervisor_model + " at " + settings.supervisor_base_url)
    print("thinking: verify=" + settings.supervisor_thinking + " takeover=" + settings.takeover_thinking)
    print("vision: " + ("on" if settings.typesafe_api_key else "off (no TypeSafe key)"))
    if problems:
        print("")
        print("still needed:")
        for problem in problems:
            print("  - " + problem)
        return 1
    print("")
    print("ready. if the browser is not connected yet, run: browser-harness --doctor")
    print("then: jev-bridge run --url https://example.com --goal 'what to do'")
    return 0


def run(args: argparse.Namespace) -> int:
    load_env(args.env)
    settings = Settings.from_env()
    problems = settings.problems()
    if problems:
        for problem in problems:
            print("cannot start: " + problem, file=sys.stderr)
        return 2

    verifier_llm = _llm(settings, thinking=settings.supervisor_thinking, max_tokens=settings.supervisor_max_tokens)
    takeover_llm = _llm(settings, thinking=settings.takeover_thinking)
    takeover = command_takeover(args.takeover_cmd) if args.takeover_cmd else llm_takeover(takeover_llm)

    bridge = Bridge(
        args.url,
        args.goal,
        llm=verifier_llm,
        takeover=takeover,
        max_rounds=args.rounds,
        fast_budget=args.budget,
        min_confidence=args.min_confidence,
        max_corrections=args.corrections,
        vision=args.vision,
        visual_verify=args.visual_verify,
        artifact_dir=Path(args.artifact_dir) if args.artifact_dir else None,
        on_event=_print_event,
    )
    result = bridge.run()
    print(json.dumps(result.as_dict(), indent=2))
    return 0 if result.passed else 1


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="jev-bridge",
        description="Jev drives, your LLM supervises, your agent takes over.",
    )
    parser.add_argument("--env", default=None, help="path to a .env file")
    sub = parser.add_subparsers(dest="command", required=True)

    sub.add_parser("doctor", help="check keys, imports and configuration")

    runner = sub.add_parser("run", help="run one task")
    runner.add_argument("--url", required=True)
    runner.add_argument("--goal", required=True)
    runner.add_argument("--rounds", type=int, default=2)
    runner.add_argument("--budget", type=int, default=30)
    runner.add_argument("--min-confidence", type=float, default=0.0, help="escalate instead of acting below this confidence (0 disables)")
    runner.add_argument("--corrections", type=int, default=1, help="times to tell the fast driver what is missing before escalating")
    runner.add_argument("--no-vision", dest="vision", action="store_false", help="disable the Box coordinate fallback")
    runner.add_argument("--no-visual-verify", dest="visual_verify", action="store_false", help="disable the screenshot second opinion")
    runner.add_argument("--artifact-dir", default="artifacts", help="where to write the run record (empty string disables)")
    runner.add_argument(
        "--takeover-cmd",
        default=None,
        help="shell command for your own agent; it receives JEV_TARGET, JEV_SESSION, JEV_URL, JEV_GOAL and JEV_MISSING",
    )

    args = parser.parse_args(argv)
    if args.command == "doctor":
        return doctor(args)
    return run(args)
