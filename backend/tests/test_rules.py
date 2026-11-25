"""Each retail rule on a tiny hand-made store where the right answer is known (6.1)."""
import copy
import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from store3d.rules import evaluate, load_rules  # noqa: E402

W, D = 10000, 12000


def store(items=(), designs=None, doors=None, columns=(), partitions=()):
    """A 10 x 12 m store. Wall ring around it; main door in the middle of the bottom (y=0) wall."""
    ring = {"o": [[-150, -150], [W + 150, -150], [W + 150, D + 150], [-150, D + 150]],
            "h": [[[0, 0], [0, D], [W, D], [W, 0]]]}
    designs = designs or {}
    designs.setdefault("low", {"display_name": "Low unit", "role": "floor_unit", "height_mm": 900, "sub_brand": None})
    designs.setdefault("tall", {"display_name": "Tall unit", "role": "floor_unit", "height_mm": 1800, "sub_brand": None})
    designs.setdefault("wall", {"display_name": "Wall unit", "role": "wall_unit", "height_mm": 2400, "sub_brand": None})
    designs.setdefault("till", {"display_name": "Cash counter", "role": "till", "height_mm": 1000, "sub_brand": None})
    return {"size": [W, D], "outline": [[0, 0], [W, 0], [W, D], [0, D]], "walls": [ring], "columns": list(columns),
            "partitions": list(partitions), "front_side": "-y",
            "doors": doors if doors is not None else [{"id": "d1", "b": [4250, 0, 5750, 790], "w": 1500, "main": True}],
            "items": [{"id": i[0], "block": i[1], "b": i[2], "f": i[3], "z": i[4] if len(i) > 4 else "main"} for i in items],
            "fixture_designs": designs}


def result(scene, rule_id, rules=None):
    return next(r for r in evaluate(scene, rules)["rules"] if r["id"] == rule_id)


def passed(scene, rule_id, rules=None):
    return result(scene, rule_id, rules)["passed"]


def tweak(**rule_values):
    rules = copy.deepcopy(load_rules())
    for rule_id, values in rule_values.items():
        rules["rules"][rule_id].update(values)
    return rules


# ---- entrance clear

def test_entrance_clear():
    assert passed(store(), "entrance_clear") is True
    near = store([("a", "low", [4500, 1000, 5500, 1500], "+y")])                 # inside the 1.8 m strip
    r = result(near, "entrance_clear")
    assert r["passed"] is False and r["items"] == ["a"]
    far = store([("a", "low", [4500, 3000, 5500, 3500], "+y")])
    assert passed(far, "entrance_clear") is True
    off_to_the_side = store([("a", "low", [1000, 1000, 2000, 1500], "+y")])
    assert passed(off_to_the_side, "entrance_clear") is True


def test_back_of_house_is_ignored_where_it_should_be():
    scene = store([("a", "low", [4500, 1000, 5500, 1500], "+y", "boh")])
    assert passed(scene, "fixture_gap") is True and passed(scene, "main_aisle") is True


# ---- main aisle

def test_main_aisle():
    assert passed(store(), "main_aisle") is True
    wall_of_fixtures = [("r%d" % i, "low", [i * 1000, 6000, i * 1000 + 1000, 6500], "+y") for i in range(10)]
    r = result(store(wall_of_fixtures), "main_aisle")
    assert r["passed"] is False and r["value"] < 0.7
    # leave a 1.5 m opening: wide enough for a 1.2 m aisle
    opening = [f for f in wall_of_fixtures if f[0] not in ("r4", "r5")]
    opening += [("r4", "low", [4000, 6000, 4250, 6500], "+y"), ("r5", "low", [5750, 6000, 6000, 6500], "+y")]
    assert passed(store(opening), "main_aisle") is True
    narrow = [f for f in wall_of_fixtures if f[0] not in ("r4", "r5")]            # a 2 m opening is fine, so narrow it to 0.8
    narrow += [("r4", "low", [4000, 6000, 4600, 6500], "+y"), ("r5", "low", [5400, 6000, 6000, 6500], "+y")]
    assert passed(store(narrow), "main_aisle") is False


# ---- gaps between fixtures

def test_fixture_gap():
    squeezed = store([("a", "low", [2000, 5000, 3000, 5500], "+y"), ("b", "low", [3500, 5000, 4500, 5500], "+y")])
    r = result(squeezed, "fixture_gap")
    assert r["passed"] is False and r["items"] == ["a", "b"] and r["details"][0]["gap_mm"] == 500
    roomy = store([("a", "low", [2000, 5000, 3000, 5500], "+y"), ("b", "low", [4000, 5000, 5000, 5500], "+y")])
    assert passed(roomy, "fixture_gap") is True
    touching = store([("a", "low", [2000, 5000, 3000, 5500], "+y"), ("b", "low", [3000, 5000, 4000, 5500], "+y")])
    assert passed(touching, "fixture_gap") is True                                  # a run of fixtures is fine
    assert passed(squeezed, "fixture_gap", tweak(fixture_gap={"min_gap_mm": 400})) is True


# ---- clearance in front of wall units, doors, the till

def test_wall_unit_clearance():
    unit = ("w", "wall", [0, 5000, 500, 7000], "+x")
    assert passed(store([unit]), "wall_unit_clearance") is True
    crowded = store([unit, ("a", "low", [1100, 5500, 1600, 6000], "+y")])           # 600 mm in front
    r = result(crowded, "wall_unit_clearance")
    assert r["passed"] is False and set(r["items"]) == {"w", "a"}
    ok = store([unit, ("a", "low", [1700, 5500, 2200, 6000], "+y")])                # 1200 mm away
    assert passed(ok, "wall_unit_clearance") is True
    assert passed(store([("a", "low", [4000, 5000, 5000, 5500], "+y")]), "wall_unit_clearance") is None   # no wall units: n/a


def test_door_clearance():
    assert passed(store(), "door_clearance") is True
    assert passed(store([("a", "low", [4500, 1000, 5500, 1500], "+y")]), "door_clearance") is False
    assert passed(store([("a", "low", [4500, 2500, 5500, 3000], "+y")]), "door_clearance") is True


def test_till_clearance():
    till = ("t", "till", [4000, 8000, 5200, 8700], "-y")                            # facing the entrance
    assert passed(store([till]), "till_clearance") is True
    assert passed(store([till, ("a", "low", [4300, 6700, 4900, 7200], "+y")]), "till_clearance") is False   # 800 mm in front
    assert passed(store([till, ("a", "low", [4300, 5800, 4900, 6300], "+y")]), "till_clearance") is True    # 1700 mm away
    assert passed(store(), "till_clearance") is None


# ---- the till can be seen

def test_till_visible():
    till = ("t", "till", [4400, 9000, 5600, 9700], "-y")
    assert passed(store([till]), "till_visible") is True
    screen = ("s", "tall", [4000, 5000, 6000, 5500], "+y")                          # 1.8 m tall, in the line of sight
    r = result(store([till, screen]), "till_visible")
    assert r["passed"] is False and r["items"] == ["s"]
    low = ("s", "low", [4000, 5000, 6000, 5500], "+y")
    assert passed(store([till, low]), "till_visible") is True
    assert passed(store([till], partitions=[[4000, 5000, 6000, 5062]]), "till_visible") is False
    assert passed(store(), "till_visible") is None


# ---- floor fixture height

def test_floor_fixture_height():
    assert passed(store([("a", "tall", [4000, 5000, 5000, 5500], "+y")]), "floor_fixture_height") is False
    assert passed(store([("a", "low", [4000, 5000, 5000, 5500], "+y")]), "floor_fixture_height") is True
    against_wall = store([("a", "tall", [0, 5000, 500, 6000], "+x")])               # tall but standing at the wall
    assert passed(against_wall, "floor_fixture_height") is True


# ---- sub-brand grouping

def test_subbrand_grouping():
    d = {"a1": {"display_name": "A", "role": "floor_unit", "height_mm": 900, "sub_brand": "A"}}
    far_apart = store([("x", "a1", [500, 3000, 1000, 3500], "+y"), ("y", "a1", [9000, 3000, 9500, 3500], "+y")], designs=d)
    assert passed(far_apart, "subbrand_grouping") is True                           # 2 groups, 2 allowed
    r = result(far_apart, "subbrand_grouping", tweak(subbrand_grouping={"max_groups": 1}))
    assert r["passed"] is False and r["items"] in (["x"], ["y"]) and r["details"][0]["groups"] == 2
    near = store([("x", "a1", [500, 3000, 1000, 3500], "+y"), ("y", "a1", [2000, 3000, 2500, 3500], "+y")], designs=d)
    assert passed(near, "subbrand_grouping", tweak(subbrand_grouping={"max_groups": 1})) is True
    assert passed(store([("a", "low", [4000, 5000, 5000, 5500], "+y")]), "subbrand_grouping") is None


# ---- roles, report, configuration

def test_roles_fall_back_to_keywords_and_geometry_when_a_design_has_none():
    designs = {"c": {"display_name": "Cash counter", "height_mm": 1000, "sub_brand": None},
               "u": {"display_name": "Tall thing", "height_mm": 2400, "sub_brand": None},
               "f": {"display_name": "Table", "height_mm": 750, "sub_brand": None}}
    scene = store([("c", "c", [4000, 8000, 5200, 8700], "-y"), ("u", "u", [0, 5000, 500, 7000], "+x"),
                   ("f", "f", [4000, 5000, 5000, 5500], "+y")], designs=designs)
    assert evaluate(scene)["roles"] == {"c": "till", "u": "wall", "f": "floor"}


def test_report_counts_only_rules_that_apply_and_disabled_rules_are_skipped():
    report = evaluate(store())
    assert report["total"] == 5 and report["passed"] == 5                           # wall-unit, till and sub-brand rules do not apply
    assert len(report["rules"]) == 9
    assert len(evaluate(store(), tweak(main_aisle={"enabled": False}))["rules"]) == 8


def test_rule_values_come_from_json_not_code(tmp_path):
    custom = tmp_path / "rules.json"
    rules = load_rules()
    rules["rules"]["entrance_clear"]["depth_mm"] = 500
    custom.write_text(json.dumps(rules))
    scene = store([("a", "low", [4500, 1000, 5500, 1500], "+y")])
    assert passed(scene, "entrance_clear", load_rules(custom)) is True              # 500 mm zone: the item is outside it
    assert passed(scene, "entrance_clear") is False


def test_no_main_door_makes_door_rules_not_applicable():
    scene = store(doors=[])
    assert passed(scene, "entrance_clear") is None and passed(scene, "main_aisle") is None


def test_rules_run_on_a_real_scene():
    here = Path(__file__).resolve().parent
    v = here.parents[1] / "test_cases" / "vijay2_run-1.dxf"
    if not v.exists():
        pytest.skip("test DXFs are not in the repo")
    from store3d.pipeline import dxf_to_scene
    scene, _ = dxf_to_scene(v, design=json.loads((here / "data" / "design_vijay2_run-1.json").read_text()))
    report = evaluate(scene)
    assert report["total"] >= 7 and 0 <= report["passed"] <= report["total"]
    json.dumps(report)                                                              # plain data, ready for the API
    ids = {i["id"] for i in scene["items"]}
    assert all(set(r["items"]) <= ids for r in report["rules"])
