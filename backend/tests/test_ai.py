"""Claude call tests with a fake client: no network, no cost."""
import json
import sys
import threading
from contextlib import contextmanager
from pathlib import Path
from types import SimpleNamespace

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from store3d import ai  # noqa: E402
from store3d.config import Config  # noqa: E402
from store3d.prompts import fixture_blocks, fixtures_message, global_message, system_prompt  # noqa: E402

GLOBAL = {
    "store_type": "jewellery",
    "brand": {"id": "x", "name": "X", "confidence": 0.5},
    "sub_brands": ["A"],
    "theme": {"sub_brand_colors": [{"sub_brand": "A", "color": "#112233"}], "wall_height_mm": 3000,
              "glass_height_mm": 2700, "wall_color": "#ffffff", "floor_color": "#cccccc", "front_text": "X"},
    "layer_roles": [{"layer": "WALL", "role": "wall"}],
    "zones": [{"layer": "BOH", "label": "Back of house", "floor": "#dddddd"}],
    "entity_fixes": [{"id": "e9", "main_door": True}],
    "assumptions": ["global guess"],
}
FIXTURE = {"display_name": "Box", "sub_brand": None, "height_mm": 900,
           "parts": [{"shape": "box", "material": "white", "u": [0, 1], "v": [0, 1], "z": [0, 900]}]}
DIGEST = {"blocks": {f"B{i}": {"size": [1, 1]} for i in range(10)} | {"D": {"size": [1, 1]}},
          "doors": [["e9", "door", "D"]], "entities": [], "layers": {}, "zones": {}}


class FakeClaude:
    """Answers GLOBAL and FIXTURES requests from the request text. `bad_blocks`: chunks containing them
    always get a broken reply; `flaky`: the first reply for each request is broken."""

    def __init__(self, bad_blocks=(), flaky=False, global_ok=True):
        self.calls, self.bad_blocks, self.flaky, self.global_ok = [], set(bad_blocks), flaky, global_ok
        self.seen, self.lock = set(), threading.Lock()
        self.messages = SimpleNamespace(stream=self.stream)

    @contextmanager
    def stream(self, **kwargs):
        text = kwargs["messages"][0]["content"]
        with self.lock:
            self.calls.append(kwargs)
            first = text not in self.seen
            self.seen.add(text)
        if "TASK GLOBAL" in text:
            reply = GLOBAL if self.global_ok else "broken"
        else:
            blocks = json.loads(text.split("TASK FIXTURES.")[1].split(": ", 1)[1].rsplit(". Reply", 1)[0])
            broken = self.flaky and first or self.bad_blocks & set(blocks)
            reply = "broken" if broken else {"fixtures": {b: FIXTURE for b in blocks}, "assumptions": [f"chunk {blocks[0]}"]}
        out = reply if isinstance(reply, str) else json.dumps(reply)
        message = SimpleNamespace(stop_reason="end_turn", content=[SimpleNamespace(type="text", text=out)],
                                  usage=SimpleNamespace(input_tokens=100, output_tokens=20))
        yield SimpleNamespace(get_final_message=lambda: message)


@pytest.fixture
def config(tmp_path):
    return Config(api_key="k", model="test-model", log_path=tmp_path / "ai.jsonl", cache_dir=tmp_path / "cache")


def test_two_stage_design_is_complete_and_in_v3_shape(config):
    fake = FakeClaude()
    design, info = ai.design_store(DIGEST, config=config, client=fake)
    assert set(design["fixtures"]) == {f"B{i}" for i in range(10)}          # door block D is not designed
    assert info["calls"] == 3 and info["missing_blocks"] == [] and info["output_tokens"] == 60   # global + 6 + 4
    assert design["theme"]["sub_brand_colors"] == {"A": "#112233"}
    assert design["layer_roles"] == {"WALL": "wall"} and design["zones"]["BOH"]["label"] == "Back of house"
    assert design["assumptions"][0] == "global guess" and len(design["assumptions"]) == 3


def test_each_fixture_call_requires_every_block_in_its_schema(config):
    fake = FakeClaude()
    ai.design_store(DIGEST, config=config, client=fake)
    chunk_calls = [c for c in fake.calls if "TASK FIXTURES" in c["messages"][0]["content"]]
    for c in chunk_calls:
        fmt = c["output_config"]["format"]["schema"]["properties"]["fixtures"]
        assert sorted(fmt["required"]) == sorted(fmt["properties"]) and 0 < len(fmt["required"]) <= ai.CHUNK_SIZE


def test_bad_reply_is_retried_once(config):
    fake = FakeClaude(flaky=True)
    design, info = ai.design_store(DIGEST, config=config, client=fake)
    assert len(design["fixtures"]) == 10 and info["missing_blocks"] == []
    assert len(fake.calls) == 5                                                # global once, each of 2 chunks twice


def test_a_chunk_that_keeps_failing_is_reported_missing(config):
    fake = FakeClaude(bad_blocks={"B7"})                                        # B7 sits in the second chunk
    design, info = ai.design_store(DIGEST, config=config, client=fake)
    assert set(info["missing_blocks"]) == {"B6", "B7", "B8", "B9"}
    assert set(design["fixtures"]) == {f"B{i}" for i in range(6)}


def test_global_failure_raises(config):
    with pytest.raises(ai.AIError):
        ai.design_store(DIGEST, config=config, client=FakeClaude(global_ok=False))


def test_calls_are_logged(config):
    ai.design_store(DIGEST, config=config, client=FakeClaude(), label="t")
    rows = [json.loads(line) for line in config.log_path.read_text().splitlines()]
    assert len(rows) == 3 and all(r["ok"] and r["label"] == "t" for r in rows)


def test_missing_key_is_a_clean_error():
    with pytest.raises(ai.AIError):
        ai.make_client(Config())


def test_prompts():
    s = system_prompt()
    assert "PARTS SPEC" in s and "wedge" in s and "TASK GLOBAL" in s and "TASK FIXTURES" in s
    assert fixture_blocks(DIGEST) == [f"B{i}" for i in range(10)]
    g = global_message({"size": [1, 2]}, brand_hint="hint", guidelines="g")
    assert '"size":[1,2]' in g and "BRAND HINT" in g and "BRAND GUIDELINES" in g and "TASK GLOBAL" in g
    v3 = ai.to_v3(GLOBAL, {})
    f = fixtures_message(DIGEST, v3, ["B1", "B2"])
    assert "STORE SUMMARY" in f and '["B1", "B2"]' in f and "#112233" in f


def test_parts_cannot_be_empty_in_the_schema():
    assert ai.chunk_schema(["a"])["$defs"]["fixture"]["properties"]["parts"]["minItems"] == 1
