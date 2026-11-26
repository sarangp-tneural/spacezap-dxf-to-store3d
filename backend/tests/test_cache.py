"""Phase 2: the design cache and how the pipeline uses it. Fake Claude, real DXFs (skipped if absent)."""
import json
import sys
import threading
from contextlib import contextmanager
from pathlib import Path
from types import SimpleNamespace

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from store3d.cache import DesignCache, slug  # noqa: E402
from store3d.config import Config  # noqa: E402
from store3d.digest import dxf_to_digest  # noqa: E402
from store3d.pipeline import dxf_to_scene  # noqa: E402
from store3d.prompts import fixture_blocks  # noqa: E402

CASES = Path(__file__).resolve().parents[2] / "test_cases"
V, K = CASES / "vijay2_run-1.dxf", CASES / "kbagh_run-1.dxf"
needs_dxf = pytest.mark.skipif(not V.exists(), reason="test DXFs are not in the repo")

BOX = {"display_name": "Box", "sub_brand": None, "height_mm": 900, "fallback": False,
       "parts": [{"shape": "box", "material": "white", "u": [0, 1], "v": [0, 1], "z": [0, 900]}]}


# ------------------------------------------------------------------ the storage layer

def test_slug():
    assert slug("Titan Eye+") == "titan_eye" and slug("") == "unknown"


def test_put_get_and_size_tolerance(tmp_path):
    c = DesignCache(tmp_path)
    assert c.put_fixture("Brand", "B1", BOX, [1000, 400], "m")
    assert c.get_fixture("brand", "B1", [1000, 400]) == BOX
    assert c.get_fixture("brand", "B1", [1100, 420]) == BOX          # within 15%
    assert c.get_fixture("brand", "B1", [2000, 400]) is None          # a different footprint is a miss
    assert c.get_fixture("other", "B1", [1000, 400]) is None          # other brand
    assert c.get_fixture("brand", "nope") is None


def test_fallbacks_are_never_cached(tmp_path):
    c = DesignCache(tmp_path)
    assert not c.put_fixture("b", "B1", {**BOX, "fallback": True}, [1, 1])
    assert c.list_fixtures() == {}


def test_first_design_wins_unless_forced_and_locked_never_changes(tmp_path):
    c = DesignCache(tmp_path)
    c.put_fixture("b", "B1", BOX, [1000, 400])
    other = {**BOX, "display_name": "Other"}
    assert not c.put_fixture("b", "B1", other, [1000, 400])                       # kept
    assert c.put_fixture("b", "B1", other, [1000, 400], force=True)               # regenerate
    assert c.get_fixture("b", "B1")["display_name"] == "Other"
    c.set_locked("b", "B1")
    assert not c.put_fixture("b", "B1", BOX, [1000, 400], force=True)             # locked beats force
    assert not c.delete_fixture("b", "B1")
    assert c.get_fixture("b", "B1", [9000, 9000])["display_name"] == "Other"      # locked: used at any size
    c.set_locked("b", "B1", False)
    assert c.delete_fixture("b", "B1")


def test_find_brand_needs_enough_coverage(tmp_path):
    c = DesignCache(tmp_path)
    for b in ("A", "B", "C"):
        c.put_fixture("brand", b, BOX, [100, 100])
    assert c.find_brand({"A": [100, 100], "B": [100, 100], "C": [100, 100], "D": [100, 100]}, [])[0] == "brand"   # 75%
    assert c.find_brand({"A": [100, 100], "X": [1, 1], "Y": [1, 1], "Z": [1, 1]}, [])[0] is None                  # 25%


def test_files_are_plain_readable_json(tmp_path):
    c = DesignCache(tmp_path)
    c.put_fixture("brand", "B1", BOX, [10, 10])
    data = json.loads((tmp_path / "fixture_designs.json").read_text())
    assert data["brand"]["B1"]["design"]["display_name"] == "Box" and data["brand"]["B1"]["locked"] is False


# ------------------------------------------------------------------ the pipeline with a cache

class FakeClaude:
    """Answers TASK GLOBAL and TASK FIXTURES from the request text; remembers which blocks were asked for."""

    def __init__(self, brand="Acme", sub_brands=("A",)):
        self.brand, self.sub_brands = brand, list(sub_brands)
        self.global_calls, self.asked, self.lock, self.texts, self.role_calls = 0, [], threading.Lock(), [], 0
        self.messages = SimpleNamespace(stream=self.stream)
        self.read_calls = 0                                      # "how to read the drawing" calls

    @property
    def calls(self):
        return self.global_calls + len(self.asked)

    @contextmanager
    def stream(self, **kwargs):
        text = kwargs["messages"][0]["content"]
        self.texts.append(text)
        if "INVENTORY:" in text:                                 # how to read the drawing: no opinion, keywords decide
            with self.lock:
                self.read_calls += 1
            reply = {"layers": [], "blocks": [], "store_layer": None, "fixtures_present": True, "notes": "",
                     "facts": {"brand": "", "store_type": "", "stated_area_sqm": None, "rooms": [], "front_side": "unknown"}}
        elif "TASK GLOBAL" in text:
            digest = json.loads(text.split("DIGEST of the store plan (JSON):\n")[1].split("\n\n")[0])
            with self.lock:
                self.global_calls += 1
            reply = {"store_type": "jewellery", "brand": {"id": self.brand, "name": self.brand, "confidence": 0.9},
                     "sub_brands": self.sub_brands,
                     "theme": {"sub_brand_colors": [{"sub_brand": s, "color": "#336699"} for s in self.sub_brands],
                               "wall_height_mm": 3000, "glass_height_mm": 2700, "wall_color": "#ffffff",
                               "floor_color": "#cccccc", "front_text": "ACME"},
                     "layer_roles": [{"layer": l, "role": info["guess"]} for l, info in digest["layers"].items()],
                     "zones": [{"layer": z, "label": "Back", "floor": "#dddddd"} for z in digest["zones"]],
                     "entity_fixes": [{"id": digest["doors"][0][0], "main_door": True}], "assumptions": []}
        elif text.startswith("FIXTURES:"):                      # the role backfill
            asked = json.loads(text.split("\n", 1)[1])
            with self.lock:
                self.role_calls += 1
            reply = {"roles": [{"block": b["block"], "role": "floor_unit"} for b in asked]}
        else:
            blocks = json.loads(text.split("TASK FIXTURES.")[1].split(": ", 1)[1].rsplit(". Reply", 1)[0])
            with self.lock:
                self.asked.extend(blocks)
            fx = {"display_name": "New", "role": "floor_unit", "sub_brand": None, "height_mm": 900,
                  "parts": [{"shape": "box", "material": "white", "u": [0, 1], "v": [0, 1], "z": [0, 900]}]}
            reply = {"fixtures": {b: fx for b in blocks}, "assumptions": []}
        message = SimpleNamespace(stop_reason="end_turn", content=[SimpleNamespace(type="text", text=json.dumps(reply))],
                                  usage=SimpleNamespace(input_tokens=10, output_tokens=5))
        yield SimpleNamespace(get_final_message=lambda: message)


@pytest.fixture
def config(tmp_path):
    return Config(api_key="k", model="test-model", log_path=tmp_path / "ai.jsonl", cache_dir=tmp_path / "cache")


def cached(cache, brand="acme"):
    return set(cache.list_fixtures(brand).get(brand, {}))


def run(path, cache, fake, config, **kw):
    return dxf_to_scene(path, config=config, client=fake, cache=cache, **kw)


@needs_dxf
def test_first_run_calls_claude_and_fills_the_cache(tmp_path, config):
    cache, fake = DesignCache(tmp_path / "c"), FakeClaude()
    scene, info = run(V, cache, fake, config)
    blocks = fixture_blocks(dxf_to_digest(V)[0])
    assert fake.global_calls == 1 and sorted(fake.asked) == sorted(blocks) and info["cached_blocks"] == []
    assert cached(cache) == set(blocks)
    assert cache.get_brand("acme")["theme"]["wall_height_mm"] == 3000 and "WALL" in cache.get_brand("acme")["layer_roles"]
    assert not any(d.get("fallback") for d in scene["fixture_designs"].values())


@needs_dxf
def test_second_run_of_the_same_dxf_makes_zero_calls(tmp_path, config):
    cache = DesignCache(tmp_path / "c")
    first, _ = run(V, cache, FakeClaude(), config)
    fake = FakeClaude()
    second, info = run(V, cache, fake, config)
    assert fake.calls == 0 and info["calls"] == 0 and info["input_tokens"] == 0
    assert second["fixture_designs"] == first["fixture_designs"]
    assert second["brand"] == first["brand"] and second["theme"] == first["theme"]
    assert sum(d["main"] for d in second["doors"]) == 1
    assert [d["id"] for d in second["doors"] if d["main"]] == [d["id"] for d in first["doors"] if d["main"]]   # same main door
    assert not any("main door" in w for w in second["warnings"])


@needs_dxf
def test_a_new_store_only_sends_its_new_block_names(tmp_path, config):
    cache = DesignCache(tmp_path / "c")
    run(V, cache, FakeClaude(), config)
    new = [b for b in fixture_blocks(dxf_to_digest(K)[0]) if b not in cached(cache)]
    fake = FakeClaude()
    scene, info = run(K, cache, fake, config)
    assert sorted(fake.asked) == sorted(new) and len(info["cached_blocks"]) > 0
    assert not any(d.get("fallback") for d in scene["fixture_designs"].values())


@needs_dxf
def test_known_brand_keeps_its_cached_theme(tmp_path, config):
    cache = DesignCache(tmp_path / "c")
    run(V, cache, FakeClaude(), config)
    path = tmp_path / "c" / "brand_themes" / "acme.json"
    record = json.loads(path.read_text())
    record["theme"]["materials"]["wall"] = "#abcdef"            # a hand edit
    path.write_text(json.dumps(record))
    scene, _ = run(K, cache, FakeClaude(), config)
    assert scene["theme"]["materials"]["wall"] == "#abcdef"


@needs_dxf
def test_regenerate_asks_again_but_keeps_locked_designs(tmp_path, config):
    cache = DesignCache(tmp_path / "c")
    run(V, cache, FakeClaude(), config)
    blocks = fixture_blocks(dxf_to_digest(V)[0])
    cache.put_fixture("acme", blocks[0], {**BOX, "display_name": "Approved"}, dxf_to_digest(V)[0]["blocks"][blocks[0]]["size"], force=True)
    cache.set_locked("acme", blocks[0])
    fake = FakeClaude()
    scene, info = run(V, cache, fake, config, regenerate=True)
    assert fake.global_calls == 1 and sorted(fake.asked) == sorted(blocks[1:])
    assert info["cached_blocks"] == [blocks[0]]
    assert cache.get_fixture("acme", blocks[1])["display_name"] == "New"        # overwritten
    assert cache.get_fixture("acme", blocks[0])["display_name"] == "Approved"        # locked: untouched
    assert scene["fixture_designs"][blocks[0]]["display_name"] == "Approved"


@needs_dxf
def test_no_api_key_uses_the_cache_and_boxes_the_rest(tmp_path, config):
    cache = DesignCache(tmp_path / "c")
    run(V, cache, FakeClaude(), config)
    no_key = Config(log_path=tmp_path / "ai.jsonl", cache_dir=tmp_path / "cache")
    scene, info = dxf_to_scene(K, config=no_key, cache=cache)               # kbagh: some blocks not cached
    boxes = [k for k, d in scene["fixture_designs"].items() if d.get("fallback")]
    cached = [k for k, d in scene["fixture_designs"].items() if not d.get("fallback")]
    assert boxes and cached and info["calls"] == 0
    assert any("AI unavailable" in w for w in scene["warnings"])
    # and with an empty cache it still produces a scene
    scene2, _ = dxf_to_scene(V, config=no_key, cache=DesignCache(tmp_path / "empty"))
    assert all(d.get("fallback") for d in scene2["fixture_designs"].values())


@needs_dxf
def test_no_cache_means_nothing_is_written(tmp_path, config):
    fake = FakeClaude()
    scene, info = dxf_to_scene(V, config=config, client=fake, cache=None)
    assert fake.global_calls == 1 and not (tmp_path / "c").exists()
