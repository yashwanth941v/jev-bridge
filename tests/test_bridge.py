from jev_bridge.bridge import Bridge
from jev_bridge.takeover import TakeoverResult
from jev_bridge.verify import VerifyResult


class FakeBrowser:
    target = "target-1"
    session = "session-1"

    def __init__(self, page):
        self.page = page

    def observe(self, screenshot=False):
        return self.page


class FakeAgent:
    screenshots = False

    def __init__(self, status="blocked"):
        self.page = {"url": "https://example.com", "title": "Example", "text": "hello", "actions": []}
        self.browser = FakeBrowser(self.page)
        self.state = {"status": status, "history": [], "page": self.page}

    def run(self):
        self.state["status"] = "blocked"
        yield self.snapshot()

    def snapshot(self):
        return {**self.state, "elements": []}


class ScriptedVerifier:
    def __init__(self, results):
        self.results = list(results)
        self.calls = 0

    def __call__(self, observation, goal, history=None):
        self.calls += 1
        return self.results[min(self.calls - 1, len(self.results) - 1)]


def test_takeover_then_verified():
    verifier = ScriptedVerifier([VerifyResult(False, ["date missing"]), VerifyResult(True, evidence=["date set"])])
    seen = []

    def takeover(ctx):
        seen.append(ctx)
        return TakeoverResult(True, "fixed it")

    bridge = Bridge("https://example.com", "book it", verifier=verifier, takeover=takeover, max_rounds=3, agent=FakeAgent())
    result = bridge.run()

    assert result.passed
    assert result.rounds == 1
    assert len(seen) == 1
    assert seen[0].target == "target-1"
    assert seen[0].session == "session-1"
    assert "date missing" in seen[0].feedback


def test_no_takeover_fails_closed():
    verifier = ScriptedVerifier([VerifyResult(False, ["nope"])])
    result = Bridge("https://e", "g", verifier=verifier, takeover=None, agent=FakeAgent()).run()
    assert not result.passed
    assert result.reason.startswith("not verified")


def test_failed_takeover_gets_another_round():
    verifier = ScriptedVerifier(
        [
            VerifyResult(False, ["a"]),
            VerifyResult(False, ["b"]),
            VerifyResult(False, ["c"]),
        ]
    )
    rounds = []

    def takeover(ctx):
        rounds.append(ctx.round)
        return TakeoverResult(False, "no luck")

    result = Bridge("https://e", "g", verifier=verifier, takeover=takeover, max_rounds=2, agent=FakeAgent()).run()
    assert result.rounds == 2
    assert rounds == [1, 2]
    assert not result.passed


def test_resume_clears_stopped_state():
    verifier = ScriptedVerifier([VerifyResult(False, ["a"]), VerifyResult(False, ["b"]), VerifyResult(False, ["c"])])
    agent = FakeAgent()

    def takeover(ctx):
        return TakeoverResult(False, "no luck")

    Bridge("https://e", "g", verifier=verifier, takeover=takeover, max_rounds=2, agent=agent).run()
    assert agent.state["status"] == "blocked"
    assert agent.state["decision"] is None
