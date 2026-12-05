from jev_bridge.llm import parse_json
from jev_bridge.observe import Observation
from jev_bridge.verify import Verifier


def obs(text="done"):
    return Observation(url="https://e", title="T", text=text, elements=[], raw={})


def test_parse_json_strips_code_fences():
    fence = chr(96) * 3
    raw = fence + "json\n{\"a\": 1}\n" + fence
    assert parse_json(raw) == {"a": 1}


def test_failed_check_skips_the_model():
    class Boom:
        def json(self, *args, **kwargs):
            raise AssertionError("the model must not be called when a check fails")

    verifier = Verifier(llm=Boom(), checks=[("date", lambda o: (False, "no date"))])
    result = verifier(obs(), "book")
    assert not result.passed
    assert result.missing == ["date: no date"]
    assert result.source == "checks"


def test_passing_check_then_model_verdict():
    class Yes:
        def json(self, *args, **kwargs):
            return {"passed": True, "missing": [], "evidence": ["Sep 20 is visible"]}

    verifier = Verifier(llm=Yes(), checks=[("date", lambda o: (True, "Sep 20"))])
    result = verifier(obs(), "book")
    assert result.passed
    assert result.source == "llm"
    assert "date: Sep 20" in result.evidence


def test_no_verifier_fails_closed():
    result = Verifier()(obs(), "book")
    assert not result.passed
    assert result.source == "none"


class VisualYes:
    def __init__(self):
        self.last_usage = {}

    def json(self, *args, **kwargs):
        return {"passed": False, "missing": ["the page does not show it"], "evidence": []}

    def json_image(self, *args, **kwargs):
        return {"passed": True, "missing": [], "evidence": ["green Saved button is visible"]}


def test_visual_verdict_overrules_text_on_visual_pages():
    observation = Observation(url="u", title="t", text="tiny", elements=[], raw={})
    verifier = Verifier(llm=VisualYes(), image_loader=lambda: {"b64": "x"}, visual_verify=True)
    result = verifier(observation, "click it")
    assert result.passed
    assert result.source == "vision"
    assert "green Saved button is visible" in result.evidence


def test_visual_verdict_is_opt_in():
    class NoImages(VisualYes):
        def json_image(self, *args, **kwargs):
            raise AssertionError("images must not be used unless enabled")

    observation = Observation(url="u", title="t", text="tiny", elements=[], raw={})
    verifier = Verifier(llm=NoImages(), image_loader=lambda: {"b64": "x"}, visual_verify=False)
    result = verifier(observation, "click it")
    assert not result.passed
    assert result.source == "llm"
