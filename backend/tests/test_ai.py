"""Claude call tests with a fake client: no network, no cost."""
import json
import sys
from contextlib import contextmanager
from pathlib import Path
from types import SimpleNamespace

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from store3d import ai  # noqa: E402
from store3d.prompts import system_prompt, user_message  # noqa: E402

GOOD = {
    "store_type": "jewellery",
    "brand": {"id": "x", "name": "X", "confidence": 0.5},
    "sub_brands": ["A"],
    "theme": {"sub_brand_colors": [{"sub_brand": "A", "color": "#112233"}], "wall_height_mm": 3000,
              "glass_height_mm": 2700, "wall_color": "#ffffff", "floor_color": "#cccccc", "front_text": "X"},
    "layer_roles": [{"layer": "WALL", "role": "wall"}],
    "zones": [{"layer": "BOH", "label": "Back of house", "floor": "#dddddd"}],
    "fixtures": [{"block": "B1", "display_name": "Box", "sub_brand": None, "height_mm": 900,
                  "parts": [{"shape": "box", "material": "white", "u": [0, 1], "v": [0, 1], "z": [0, 900]}]}],
    "entity_fixes": [{"id": "e1", "main_door": True}],
    "assumptions": ["guess"],
}


def fake_client(replies):
    """Each call pops one reply: a dict (good JSON), a string (raw text) or an Exception."""
    calls = []

    @contextmanager
    def stream(**kwargs):
        calls.append(kwargs)
        item = replies.pop(0)
        if isinstance(item, Exception):
            raise item
        text = item if isinstance(item, str) else json.dumps(item)
        message = SimpleNamespace(stop_reason="end_turn", content=[SimpleNamespace(type="text", text=text)],
                                  usage=SimpleNamespace(input_tokens=10, output_tokens=20))
        yield SimpleNamespace(get_final_message=lambda: message)

    return SimpleNamespace(messages=SimpleNamespace(stream=stream)), calls


@pytest.fixture
def settings(tmp_path):
    return {"api_key": "k", "model": "test-model", "log_path": tmp_path / "ai.jsonl"}


def test_good_reply_is_converted_to_v3_shape(settings):
    client, calls = fake_client([GOOD])
    design, info = ai.design_store({"size": [1, 1]}, settings=settings, client=client)
    assert design["theme"]["sub_brand_colors"] == {"A": "#112233"}
    assert design["theme"]["signage"] == {"front_text": "X"}
    assert design["layer_roles"] == {"WALL": "wall"}
    assert design["fixtures"]["B1"]["height_mm"] == 900
    assert design["zones"]["BOH"]["label"] == "Back of house"
    assert info["output_tokens"] == 20
    # the schema and prompt were really sent
    assert calls[0]["output_config"]["format"]["type"] == "json_schema"
    assert "box" in calls[0]["system"]


def test_bad_json_then_good_retries_once(settings):
    client, calls = fake_client(["not json", GOOD])
    design, _ = ai.design_store({}, settings=settings, client=client)
    assert design["store_type"] == "jewellery" and len(calls) == 2


def test_two_failures_raise_aierror(settings):
    client, calls = fake_client(["nope", {"store_type": "x"}])   # second one breaks the schema
    with pytest.raises(ai.AIError):
        ai.design_store({}, settings=settings, client=client)
    assert len(calls) == 2


def test_calls_are_logged(settings):
    client, _ = fake_client(["nope", GOOD])
    ai.design_store({}, settings=settings, client=client, label="t")
    rows = [json.loads(line) for line in settings["log_path"].read_text().splitlines()]
    assert [r["ok"] for r in rows] == [False, True] and rows[1]["output_tokens"] == 20


def test_missing_key_is_a_clean_error():
    with pytest.raises(ai.AIError):
        ai.make_client({"api_key": None, "model": None})


def test_prompts_contain_spec_and_digest():
    assert "PARTS SPEC" in system_prompt() and "wedge" in system_prompt()
    assert '"size":[1,2]' in user_message({"size": [1, 2]}, brand_hint="hint", guidelines="g")
