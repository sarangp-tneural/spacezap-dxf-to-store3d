"""Step 7: the self-check loop with a fake Claude and fake screenshots (no browser, no cost)."""
import copy
import json
import sys
from contextlib import contextmanager
from pathlib import Path
from types import SimpleNamespace

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from store3d import selfcheck  # noqa: E402
from store3d.cache import DesignCache  # noqa: E402
from store3d.config import Config  # noqa: E402
from store3d.pipeline import dxf_to_scene  # noqa: E402
from store3d.screenshot import ScreenshotError  # noqa: E402

HERE = Path(__file__).resolve().parent
V = HERE.parents[1] / "test_cases" / "vijay2_run-1.dxf"
SAVED = json.loads((HERE / "data" / "design_vijay2_run-1.json").read_text())
pytestmark = pytest.mark.skipif(not V.exists(), reason="test DXFs are not in the repo")

NEW_PARTS = [{"shape": "box", "material": "wood", "u": [0, 1], "v": [0, 1], "z": [0, 800]},
             {"shape": "box", "material": "glass", "u": [0.1, 0.9], "v": [0.1, 0.9], "z": [800, 1200]}]


class FakeReviewer:
    """Answers REVIEW requests from a list of replies (the last one repeats)."""

    def __init__(self, replies):
        self.replies, self.requests = replies, []
        self.messages = SimpleNamespace(stream=self.stream)

    @contextmanager
    def stream(self, **kwargs):
        self.requests.append(kwargs)
        reply = self.replies[min(len(self.requests) - 1, len(self.replies) - 1)]
        message = SimpleNamespace(stop_reason="end_turn", content=[SimpleNamespace(type="text", text=json.dumps(reply))],
                                  usage=SimpleNamespace(input_tokens=1000, output_tokens=100))
        yield SimpleNamespace(get_final_message=lambda: message)


def ok():
    return {"verdict": "ok", "problems": [], "fixture_fixes": [], "facing_fixes": []}


def fix(block="spinner", parts=NEW_PARTS, **over):
    f = {"block": block, "display_name": "Fixed " + block, "sub_brand": None, "height_mm": 1200, "parts": parts}
    f.update(over)
    return {"verdict": "problems", "problems": [{"view": "iso", "block": block, "what": "looks wrong"}],
            "fixture_fixes": [f], "facing_fixes": []}


@pytest.fixture
def scene():
    return dxf_to_scene(V, design=copy.deepcopy(SAVED))[0]


@pytest.fixture
def config(tmp_path):
    return Config(api_key="k", model="m", log_path=tmp_path / "ai.jsonl", cache_dir=tmp_path / "cache", self_check=True)


@pytest.fixture(autouse=True)
def fake_shots(monkeypatch):
    monkeypatch.setattr(selfcheck, "take_screenshots", lambda scene, frontend_dir: {"iso": b"png1", "top": b"png2"})


def test_nothing_to_fix_stops_after_one_round(scene, config):
    before = copy.deepcopy(scene["fixture_designs"])
    client = FakeReviewer([ok()])
    report = selfcheck.self_check(scene, config, client)
    assert len(report["rounds"]) == 1 and report["fixed_blocks"] == [] and scene["fixture_designs"] == before
    content = client.requests[0]["messages"][0]["content"]
    assert [c["type"] for c in content] == ["image", "image", "text"]          # two screenshots, then the text
    assert scene["self_check"]["usage"]["calls"] == 1


def test_a_fix_is_applied_then_checked_again(scene, config):
    scene["fixture_designs"]["spinner"]["role"] = role_before = "floor_unit"     # the old design's role survives a fix
    client = FakeReviewer([fix(), ok()])
    report = selfcheck.self_check(scene, config, client)
    assert report["fixed_blocks"] == ["spinner"] and len(report["rounds"]) == 2
    d = scene["fixture_designs"]["spinner"]
    assert d["display_name"] == "Fixed spinner" and d["role"] == role_before and [p["material"] for p in d["parts"]] == ["wood", "glass"]
    assert scene["items"] and all(i["block"] in scene["fixture_designs"] for i in scene["items"])


def test_never_more_than_two_rounds(scene, config):
    client = FakeReviewer([fix()])                                              # always finds something
    report = selfcheck.self_check(scene, config, client)
    assert len(report["rounds"]) == 2 and len(client.requests) == 2


def test_bad_unknown_and_locked_fixes_are_ignored(scene, config):
    bad = fix("MIRROR", parts=[{"shape": "teapot", "material": "white"}])
    unknown = fix("NO_SUCH_BLOCK")
    locked = fix("rr")
    before = copy.deepcopy(scene["fixture_designs"])
    reply = {**bad, "fixture_fixes": bad["fixture_fixes"] + unknown["fixture_fixes"] + locked["fixture_fixes"]}
    report = selfcheck.self_check(scene, config, FakeReviewer([reply, ok()]), locked=lambda b: b == "rr")
    assert report["fixed_blocks"] == [] and scene["fixture_designs"] == before
    assert len(report["rounds"][0]["notes"]) == 3


def test_facing_fix_changes_only_that_item(scene, config):
    item = scene["items"][0]
    other = "+x" if item["f"] != "+x" else "-x"
    reply = {**ok(), "verdict": "problems", "facing_fixes": [{"id": item["id"], "facing": other}, {"id": "nope", "facing": "+x"}]}
    positions = [i["b"] for i in scene["items"]]
    report = selfcheck.self_check(scene, config, FakeReviewer([reply, ok()]))
    assert report["fixed_items"] == [item["id"]] and item["f"] == other
    assert [i["b"] for i in scene["items"]] == positions                        # geometry is never touched


# ---- through the pipeline

class PipelineClaude:
    """A fake that answers the design calls like test_cache.FakeClaude, plus a review that fixes the spinner."""

    def __init__(self):
        from test_cache import FakeClaude
        self.design, self.review = FakeClaude(brand="Acme"), FakeReviewer([fix(), ok()])
        self.messages = SimpleNamespace(stream=self.stream)

    @contextmanager
    def stream(self, **kwargs):
        content = kwargs["messages"][0]["content"]
        target = self.review if isinstance(content, list) else self.design
        with target.stream(**kwargs) as s:
            yield s


def test_pipeline_runs_the_self_check_and_saves_the_fix_to_the_cache(tmp_path, config):
    cache = DesignCache(tmp_path / "c")
    scene, info = dxf_to_scene(V, config=config, client=PipelineClaude(), cache=cache)
    assert info["self_check"]["fixed_blocks"] == ["spinner"]
    assert scene["fixture_designs"]["spinner"]["display_name"] == "Fixed spinner"
    assert cache.get_fixture("acme", "spinner")["display_name"] == "Fixed spinner"     # the cache keeps the improvement


def test_self_check_is_off_unless_asked(tmp_path, config):
    config = config.with_(self_check=False)
    client = PipelineClaude()
    scene, info = dxf_to_scene(V, config=config, client=client, cache=None)
    assert "self_check" not in info and client.review.requests == []


def test_screenshot_failure_does_not_break_the_scene(tmp_path, config, monkeypatch):
    def boom(scene, frontend_dir):
        raise ScreenshotError("no browser")
    monkeypatch.setattr(selfcheck, "take_screenshots", boom)
    scene, info = dxf_to_scene(V, config=config, client=PipelineClaude(), cache=None)
    assert any("self-check skipped" in w for w in scene["warnings"]) and len(scene["items"]) == 59


def test_front_blocked_flags_items_facing_a_wall_and_nothing_else(scene):
    assert selfcheck.front_blocked(scene) == []                                  # the untouched scene is clean
    opposite = {"+x": "-x", "-x": "+x", "+y": "-y", "-y": "+y"}
    for item in scene["items"]:
        item["f"] = opposite[item["f"]]
    flagged = selfcheck.front_blocked(scene)
    assert 5 <= len(flagged) < len(scene["items"])                               # only items that stand at a wall
    assert set(flagged) <= {i["id"] for i in scene["items"]}


def test_blocked_ids_reach_the_review_prompt(scene, config):
    for item in scene["items"][:3]:
        item["f"] = {"+x": "-x", "-x": "+x", "+y": "-y", "-y": "+y"}[item["f"]]
    client = FakeReviewer([ok()])
    selfcheck.self_check(scene, config, client)
    text = client.requests[0]["messages"][0]["content"][-1]["text"]
    assert "FRONT BLOCKED BY A WALL" in text and "[" in text.split("FRONT BLOCKED BY A WALL")[1]
