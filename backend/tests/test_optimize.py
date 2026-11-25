"""6.4: Claude proposes moves, code checks them and keeps the best layout. Fake Claude, tiny hand-made stores."""
import copy
import json
import sys
from contextlib import contextmanager
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from store3d import ai  # noqa: E402
from store3d.api import create_router  # noqa: E402
from store3d.config import Config  # noqa: E402
from store3d.optimize import apply_moves, improve_layout  # noqa: E402
from store3d.rules import evaluate, load_rules  # noqa: E402
from test_rules import store  # noqa: E402

BLOCKER = ("a", "low", [4500, 1000, 5500, 1500], "+y")        # stands in the entrance zone: entrance_clear fails
OTHER = ("b", "low", [1000, 6000, 2000, 6500], "+y")
WALL_UNIT = ("w", "wall", [0, 8000, 500, 10000], "+x")


def move(id_, x, y, rotate=False, **kw):
    return {"id": id_, "x": x, "y": y, "rotate": rotate, **kw}


class FakeMover:
    """Answers layout requests from a list of replies (the last repeats). An Exception in the list is raised."""

    def __init__(self, replies):
        self.replies, self.requests = replies, []
        self.messages = SimpleNamespace(stream=self.stream)

    @contextmanager
    def stream(self, **kwargs):
        self.requests.append(kwargs)
        reply = self.replies[min(len(self.requests) - 1, len(self.replies) - 1)]
        if isinstance(reply, Exception):
            raise reply
        reply = reply if isinstance(reply, dict) else {"moves": reply, "note": ""}
        message = SimpleNamespace(stop_reason="end_turn", content=[SimpleNamespace(type="text", text=json.dumps({"note": "", **reply}))],
                                  usage=SimpleNamespace(input_tokens=500, output_tokens=50))
        yield SimpleNamespace(get_final_message=lambda: message)

    def user_text(self, n):
        return self.requests[n]["messages"][0]["content"]


@pytest.fixture
def config(tmp_path):
    return Config(api_key="k", model="m", log_path=tmp_path / "ai.jsonl", cache_dir=tmp_path / "cache")


def run(scene, replies, config, **kw):
    client = FakeMover(replies)
    better, info = improve_layout(scene, config, client, **kw)
    return better, info, client


# ---- the loop

def test_a_valid_move_improves_the_layout_and_the_input_is_not_modified(config):
    scene = store([BLOCKER, OTHER])
    before = copy.deepcopy(scene)
    better, info, client = run(scene, [[move("a", 6000, 6000)]], config)
    p = better["layout_proposal"]
    assert p["improved"] and p["score_after"]["passed"] > p["score_before"]["passed"]
    assert p["moves"] == [{"id": "a", "from": [4500, 1000, 5500, 1500], "to": [6000, 6000, 7000, 6500], "facing": "+y"}]
    moved = next(i for i in better["items"] if i["id"] == "a")
    assert moved["b"] == [6000, 6000, 7000, 6500]
    assert better["rules"]["passed"] == p["score_after"]["passed"]                  # the report was recomputed
    assert scene == before                                                          # input untouched
    assert len(client.requests) == 1 and info["calls"] == 1                         # everything passes after round 1: stop


def test_each_kind_of_bad_move_is_rejected_with_a_reason(config):
    scene = store([BLOCKER, OTHER, WALL_UNIT])
    bad = [move("nope", 3000, 3000), move("w", 3000, 3000), move("a", 9800, 6000), move("a", -500, 100),
           move("a", 1500, 6200), move("a", 0, 0, rotate=False)]
    applied, rejected = apply_moves(scene, bad, load_rules())
    reasons = {r["id"]: r["reason"] for r in rejected}
    assert applied == [] or all(a["id"] == "a" for a in applied)
    assert "no such fixture" in reasons["nope"] and "fixed" in reasons["w"]
    assert any("outline" in r["reason"] for r in rejected)
    assert any("overlap fixture b" in r["reason"] for r in rejected)


def test_a_move_into_a_wall_or_column_is_rejected():
    scene = store([BLOCKER], columns=[[3000, 3000, 3400, 3400]])
    _, rejected = apply_moves(scene, [move("a", 3100, 3100)], load_rules())
    assert "column" in rejected[0]["reason"]
    _, rejected = apply_moves(scene, [move("a", -100, 5000)], load_rules())        # half inside the wall ring
    assert rejected


def test_rejections_are_sent_back_and_rounds_stop_at_three(config):
    scene = store([BLOCKER, OTHER])
    better, _, client = run(scene, [[move("a", 1500, 6200)]], config)               # always overlaps fixture b
    assert len(client.requests) == 3 and not better["layout_proposal"]["improved"]
    assert "overlap fixture b" in client.user_text(1) and "none of your moves could be applied" in client.user_text(1)
    assert better["items"] == scene["items"] and better["layout_proposal"]["moves"] == []     # nothing changed: original returned


def test_the_best_layout_wins_even_if_a_later_round_is_worse(config):
    scene = store([BLOCKER, OTHER])
    round1 = [move("a", 6000, 6000)]                                                # fixes the entrance
    round2 = [move("a", 4500, 1200)]                                                # puts it back in the way
    better, _, client = run(scene, [{"moves": round1}, {"moves": round2}, {"moves": round2}], config)
    # all rules already pass after round 1, so the loop stops there
    assert len(client.requests) == 1 and next(i for i in better["items"] if i["id"] == "a")["b"][0] == 6000
    # a layout that still fails something continues, and a worse round is not kept
    scene2 = store([BLOCKER, OTHER, ("c", "tall", [3000, 8000, 4000, 8500], "+y")])
    worse = [move("a", 4500, 1200), move("b", 4000, 3000)]
    better2, _, client2 = run(scene2, [{"moves": [move("a", 6000, 6000)]}, {"moves": worse}, {"moves": []}], config)
    assert better2["layout_proposal"]["score_after"]["passed"] >= better2["layout_proposal"]["score_before"]["passed"]
    assert next(i for i in better2["items"] if i["id"] == "a")["b"][0] == 6000
    assert any("lowered the rules passing" in client2.user_text(n) for n in range(1, len(client2.requests))) or len(client2.requests) <= 2


def test_nothing_to_fix_makes_no_call(config):
    scene = store([("a", "low", [6000, 6000, 7000, 6500], "+y")])
    better, info, client = run(scene, [[]], config)
    assert client.requests == [] and info["calls"] == 0 and not better["layout_proposal"]["improved"]


def test_a_quarter_turn_swaps_width_and_depth_and_turns_the_facing(config):
    scene = store([BLOCKER])
    better, _, _ = run(scene, [[move("a", 6000, 6000, rotate=True)]], config)
    a = next(i for i in better["items"] if i["id"] == "a")
    assert a["b"] == [6000, 6000, 6500, 7000] and a["f"] == "+x" and a["rot"] == 90      # was 1000 x 500, facing +y


def test_an_explicit_facing_is_used(config):
    better, _, _ = run(store([BLOCKER]), [[move("a", 6000, 6000, facing="-y")]], config)
    assert next(i for i in better["items"] if i["id"] == "a")["f"] == "-y"


def test_claude_failing_first_raises_but_failing_later_keeps_the_best(config):
    with pytest.raises(ai.AIError):
        run(store([BLOCKER, OTHER, ("c", "tall", [3000, 8000, 4000, 8500], "+y")]), [ai.AIError("down")], config)
    scene = store([BLOCKER, OTHER, ("c", "tall", [3000, 8000, 4000, 8500], "+y")])
    better, _, client = run(scene, [{"moves": [move("a", 6000, 6000)]}, ai.AIError("down")], config)
    assert next(i for i in better["items"] if i["id"] == "a")["b"][0] == 6000       # round 1's gain was kept


def test_the_prompt_tells_claude_what_is_fixed_movable_and_failing(config):
    _, _, client = run(store([BLOCKER, WALL_UNIT]), [[]], config)
    text = client.user_text(0)
    assert "FIXED fixtures" in text and '"id":"w"' in text and "MOVABLE fixtures" in text and "Entrance is clear" in text
    assert "Retail layout planner".lower() in client.requests[0]["system"].lower()


# ---- through the API

def api_client(tmp_path, fake=None):
    config = Config(api_key="k" if fake else None, model="m" if fake else None, log_path=tmp_path / "a.jsonl", cache_dir=tmp_path / "c")
    app = FastAPI()
    app.include_router(create_router(config, client=fake))
    return TestClient(app)


def test_api_layout_returns_a_proposal(tmp_path):
    client = api_client(tmp_path, FakeMover([[move("a", 6000, 6000)]]))
    r = client.post("/api/layout", json=store([BLOCKER, OTHER]))
    assert r.status_code == 200 and r.json()["scene"]["layout_proposal"]["improved"] is True


def test_api_layout_errors(tmp_path):
    assert api_client(tmp_path).post("/api/layout", json=store([BLOCKER])).status_code == 503       # no AI
    bad = api_client(tmp_path, FakeMover([[]])).post("/api/layout", json={"hello": "world"})
    assert bad.status_code == 422 and bad.json()["error"]["code"] == "bad_scene"


def test_api_layout_stream_sends_progress_then_the_result(tmp_path):
    client = api_client(tmp_path, FakeMover([[move("a", 6000, 6000)]]))
    r = client.post("/api/layout/stream", json=store([BLOCKER, OTHER]))
    events = [json.loads(line) for line in r.text.splitlines()]
    assert [e["type"] for e in events][-1] == "result" and any(e["type"] == "progress" for e in events)
    assert events[-1]["scene"]["layout_proposal"]["moves"][0]["id"] == "a"
    bad = api_client(tmp_path).post("/api/layout/stream", json=store([BLOCKER]))
    assert json.loads(bad.text.splitlines()[-1])["code"] == "ai_unavailable"
