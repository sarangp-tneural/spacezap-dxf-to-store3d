"""Step 4 checks: every rule in docs/parts_spec.md section 5, plus a real Claude reply."""
import copy
import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from store3d.digest import dxf_to_digest  # noqa: E402
from store3d.validate import clean_part, validate_design  # noqa: E402

HERE = Path(__file__).resolve().parent
DXF = HERE.parents[1] / "test_cases" / "vijay2_run-1.dxf"

DIGEST = {
    "layers": {"WALL": {"guess": "wall"}, "A": {"guess": "fixture"}},
    "blocks": {"B1": {"size": [1000, 400]}, "B2": {"size": [500, 500]}, "D1": {"size": [900, 900]}},
    "entities": [["e1", "A", "B1"], ["e2", "A", "B2"]],
    "doors": [["e9", "door", "D1"]],
    "zones": {"BOH": []},
}
BOX = {"shape": "box", "material": "white", "u": [0, 1], "v": [0, 1], "z": [0, 900]}


def design(**over):
    d = {"store_type": "x", "brand": {"id": "b", "name": "B", "confidence": 0.5}, "sub_brands": ["S"],
         "theme": {"sub_brand_colors": {"S": "#112233"}, "wall_height_mm": 3000, "glass_height_mm": 2700,
                   "materials": {"wall": "#ffffff", "floor": "#cccccc"}, "signage": {"front_text": "X"}},
         "layer_roles": {"WALL": "wall", "A": "fixture"}, "zones": {"BOH": {"label": "Back", "floor": "#dddddd"}},
         "fixtures": {"B1": {"display_name": "One", "sub_brand": "S", "height_mm": 900, "parts": [BOX]},
                      "B2": {"display_name": "Two", "sub_brand": None, "height_mm": 900, "parts": [BOX]}},
         "entity_fixes": [], "assumptions": []}
    d.update(over)
    return d


def run(d=None):
    return validate_design(d or design(), DIGEST)


def part(**kw):
    p = dict(BOX)
    p.update(kw)
    return clean_part(p, 900, [1000, 400], "t", w := [])  # noqa: F841


def warn_of(p, height=900, size=(1000, 400)):
    w = []
    return clean_part(p, height, list(size), "t", w), w


def test_good_design_passes_without_warnings():
    clean, w = run()
    assert w == [] and clean["fixtures"]["B1"]["parts"][0]["shape"] == "box"
    assert "D1" not in clean["fixtures"]          # doors are drawn by code


def test_garbage_input_never_crashes():
    for bad in (None, {}, [], "x", {"fixtures": "no", "theme": 5, "brand": []}):
        clean, w = validate_design(bad, DIGEST)
        assert set(clean["fixtures"]) == {"B1", "B2"} and all(f["fallback"] for f in clean["fixtures"].values())


def test_missing_fixture_becomes_labelled_box():
    d = design()
    del d["fixtures"]["B2"]
    clean, w = run(d)
    assert clean["fixtures"]["B2"]["fallback"] is True and clean["fixtures"]["B2"]["height_mm"] == 900
    assert any("labelled box" in x for x in w)


@pytest.mark.parametrize("h", [100, 5000, "tall", None])
def test_bad_height_gives_labelled_box(h):
    d = design()
    d["fixtures"]["B1"]["height_mm"] = h
    assert run(d)[0]["fixtures"]["B1"]["fallback"] is True


def test_no_valid_parts_gives_labelled_box_but_keeps_name_and_height():
    d = design()
    d["fixtures"]["B1"]["parts"] = [{"shape": "teapot", "material": "white"}]
    f = run(d)[0]["fixtures"]["B1"]
    assert f["fallback"] and f["display_name"] == "One" and f["height_mm"] == 900


def test_unknown_shape_dropped_others_kept():
    d = design()
    d["fixtures"]["B1"]["parts"] = [{"shape": "teapot", "material": "white"}, BOX]
    f = run(d)[0]["fixtures"]["B1"]
    assert len(f["parts"]) == 1 and not f.get("fallback")


def test_too_many_parts_trimmed():
    d = design()
    d["fixtures"]["B1"]["parts"] = [BOX] * 20
    assert len(run(d)[0]["fixtures"]["B1"]["parts"]) == 12


def test_fractions_clamped_and_swapped():
    p, w = warn_of({**BOX, "u": [1.4, -0.2]})
    assert p["u"] == [0, 1] and w
    p, w = warn_of({**BOX, "v": [0.8, 0.2]})
    assert p["v"] == [0.2, 0.8]


def test_z_clamped_to_height():
    p, w = warn_of({**BOX, "z": [0, 2000]})
    assert p["z"] == [0, 900] and w


def test_height_raised_when_a_part_is_taller():
    d = design()
    d["fixtures"]["B1"]["parts"] = [BOX, {**BOX, "z": [900, 1300]}]
    f, w = run(d)[0]["fixtures"]["B1"], run(d)[1]
    assert f["height_mm"] == 1300 and len(f["parts"]) == 2 and any("raised" in x for x in w)


def test_missing_z_means_full_height():
    p, w = warn_of({"shape": "cylinder", "material": "dark", "u": 0.5, "v": 0.5, "r_mm": 100})
    assert p["z"] == [0, 900] and w


def test_unused_fields_are_stripped():
    p, _ = warn_of({**BOX, "low_mm": 0, "low_side": "front", "text": "", "points": [[0, 0]], "r_mm": 5})
    assert set(p) == {"shape", "material", "u", "v", "z"}


def test_unknown_material_becomes_white_and_hex_is_kept():
    assert warn_of({**BOX, "material": "gold"})[0]["material"] == "white"
    assert warn_of({**BOX, "material": "#AABBCC"})[0]["material"] == "#aabbcc"


def test_cylinder_radius_clamped_to_half_smaller_side():
    p, w = warn_of({"shape": "cylinder", "material": "steel", "u": 0.5, "v": 0.5, "r_mm": 900, "z": [0, 400]})
    assert p["r_mm"] == 200 and w and p["u"] == [0.5]      # footprint 1000 x 400 -> 200


def test_shelves_step_minimum_and_count_limit():
    p, _ = warn_of({"shape": "shelves", "material": "glass", "u": [0, 1], "v": [0, 1], "z": [0, 1500], "step_mm": 10},
                   height=2000)
    assert p["step_mm"] == 50 and p["z"] == [0, 50 * 19]    # step raised to 50, then at most 20 shelves
    p, _ = warn_of({"shape": "shelves", "material": "glass", "u": [0, 1], "v": [0, 1], "z": [300, 300], "step_mm": 300})
    assert p is not None                                     # a single shelf is fine


def test_text_panel_flat_v_and_text_rules():
    p, _ = warn_of({"shape": "text_panel", "material": "brand", "u": [0, 1], "v": 1, "z": [100, 300], "text": "X" * 40})
    assert p["v"] == [1, 1] and len(p["text"]) == 24
    assert warn_of({"shape": "text_panel", "material": "brand", "u": [0, 1], "v": [1, 1], "z": [100, 300], "text": " "})[0] is None


def test_wedge_needs_low_side_and_clamps_low_mm():
    base = {"shape": "wedge", "material": "glass", "u": [0, 1], "v": [0, 1], "z": [100, 800]}
    assert warn_of(base)[0] is None
    p, _ = warn_of({**base, "low_side": "front", "low_mm": 5000})
    assert p["low_mm"] == 800


def test_sphere_and_ring():
    p, _ = warn_of({"shape": "sphere", "material": "light", "u": 0.5, "v": 0.5, "z": 5000, "r_mm": 100})
    assert p["z"] == [900]
    p, _ = warn_of({"shape": "ring", "material": "steel", "u": 0.5, "v": 0.5, "z": [0, 300], "r_mm": 150, "thickness_mm": 500})
    assert p["thickness_mm"] == 145


def test_prism_rules():
    sq = [[0, 0], [1, 0], [1, 1], [0, 1]]
    assert warn_of({"shape": "prism", "material": "wood", "points": sq, "z": [0, 700]})[0]["points"] == sq
    bowtie = [[0, 0], [1, 1], [1, 0], [0, 1]]
    assert warn_of({"shape": "prism", "material": "wood", "points": bowtie, "z": [0, 700]})[0] is None
    assert warn_of({"shape": "prism", "material": "wood", "points": sq[:2], "z": [0, 700]})[0] is None
    assert warn_of({"shape": "prism", "material": "wood", "points": sq * 4, "z": [0, 700]})[0] is None


def test_sub_brand_must_be_known():
    d = design()
    d["fixtures"]["B1"]["sub_brand"] = "NOPE"
    assert run(d)[0]["fixtures"]["B1"]["sub_brand"] is None


def test_layer_roles_cover_every_layer_with_fallback():
    d = design(layer_roles={"WALL": "banana", "GHOST": "wall"})
    clean, w = run(d)
    assert clean["layer_roles"] == {"WALL": "wall", "A": "fixture"}     # bad / missing -> keyword guess
    assert any("GHOST" in x for x in w)


def test_theme_repairs():
    d = design()
    d["theme"]["wall_height_mm"] = 99999
    d["theme"]["sub_brand_colors"] = {"S": "blue"}
    clean, w = run(d)
    assert clean["theme"]["wall_height_mm"] == 3000 and clean["theme"]["sub_brand_colors"]["S"] == "#888888"
    assert clean["theme"]["glass_height_mm"] <= clean["theme"]["wall_height_mm"]


def test_entity_fixes():
    d = design(entity_fixes=[{"id": "e1", "facing": "+x"}, {"id": "e9", "main_door": True},
                             {"id": "e1", "main_door": True}, {"id": "zzz", "facing": "+x"}, {"id": "e2", "facing": "up"}])
    clean, w = run(d)
    assert clean["entity_fixes"] == [{"id": "e1", "facing": "+x"}, {"id": "e9", "main_door": True}]


def test_unknown_fixture_key_ignored():
    d = design()
    d["fixtures"]["NOPE"] = d["fixtures"]["B1"]
    clean, w = run(d)
    assert "NOPE" not in clean["fixtures"] and any("NOPE" in x for x in w)


def test_confidence_clamped():
    d = design(brand={"id": "b", "name": "B", "confidence": 7})
    assert run(d)[0]["brand"]["confidence"] == 1


@pytest.mark.skipif(not DXF.exists(), reason="test DXFs are not in the repo")
def test_real_claude_reply_on_vijay2():
    digest, _ = dxf_to_digest(DXF)
    raw = json.loads((HERE / "data" / "design_vijay2_run-1.json").read_text())
    before = copy.deepcopy(raw)
    clean, w = validate_design(raw, digest)
    assert raw == before                                      # input is not modified
    assert len(clean["fixtures"]) == 28 and not any(f.get("fallback") for f in clean["fixtures"].values())
    assert set(clean["layer_roles"]) == set(digest["layers"])
    assert any(e.get("main_door") for e in clean["entity_fixes"])
    json.dumps(clean)
    print("\nwarnings on the real reply:", w)
