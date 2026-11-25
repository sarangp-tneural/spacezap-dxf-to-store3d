"""Step 5 checks: scene.json is complete and consistent. Uses no AI (free) plus one saved real design."""
import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from store3d.pipeline import dxf_to_scene  # noqa: E402
from store3d.scene import default_facing  # noqa: E402

HERE = Path(__file__).resolve().parent
FILES = sorted((HERE.parents[1] / "test_cases").glob("*.dxf"))
SAVED = json.loads((HERE / "data" / "design_vijay2_run-1.json").read_text())


@pytest.fixture(scope="module", params=FILES, ids=lambda p: p.stem)
def scene(request):
    return dxf_to_scene(request.param, design={})[0]          # design={} -> no Claude call, labelled boxes


def test_top_level_fields(scene):
    for key in ("schema_version", "source", "store_type", "brand", "size", "walls", "glass", "doors", "zones",
                "items", "fixture_designs", "theme", "assumptions", "warnings", "outline", "front_side"):
        assert key in scene
    json.dumps(scene)


def test_every_item_has_a_design_and_a_valid_facing(scene):
    for it in scene["items"]:
        assert it["block"] in scene["fixture_designs"]
        assert it["f"] in ("+x", "-x", "+y", "-y")
        assert it["z"] in scene["zones"]


def test_exactly_one_main_door(scene):
    assert sum(d["main"] for d in scene["doors"]) == 1


def test_glass_spans_and_size(scene):
    assert all(a < b for a, b in scene["glass"])
    assert scene["size"][0] > 0 and scene["size"][1] > 0


def test_saved_claude_design_on_vijay2():
    path = HERE.parents[1] / "test_cases" / "vijay2_run-1.dxf"
    if not path.exists():
        pytest.skip("test DXFs are not in the repo")
    s, _ = dxf_to_scene(path, design=SAVED)
    assert s["brand"]["name"] == "Tanishq" and len(s["items"]) == 59
    assert not any(d.get("fallback") for d in s["fixture_designs"].values())
    marked = [d for d in s["doors"] if d["main"]]
    assert marked[0]["id"] == "e151"                          # Claude's pick
    assert s["theme"]["sub_brand_colors"]["EE"].startswith("#")


def test_default_facing():
    assert default_facing(0, False) == "+y" and default_facing(90, False) == "-x"
    assert default_facing(180, False) == "-y" and default_facing(270, False) == "+x"
    assert default_facing(0, True) == "-y" and default_facing(90, True) == "+x"
