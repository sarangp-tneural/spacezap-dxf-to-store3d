"""Phase 6.4 (stretch): Claude proposes new fixture positions, the rules check them. The code has the final say.

    better, info = improve_layout(scene, config, client)
    better["layout_proposal"]   # moves, score before/after, what was rejected and why

Round by round (at most 3):  rules.evaluate -> Claude proposes moves -> each move is checked by code (inside the
store, no overlaps; only MOVABLE fixtures may move) -> valid moves are
applied -> rules.evaluate again. Rejections and score drops go back to Claude as feedback. At the end the best
layout seen wins; if nothing beat the original, the original is returned unchanged.

This is the one place Claude outputs coordinates; every one is checked here before it is used.
"""
import copy

from shapely.geometry import box

from . import ai
from .rules import MIN_OVERLAP_MM2, Layout, evaluate, load_rules

MAX_ROUNDS = 3
MAX_MOVES = 12
CLOCKWISE = {"+y": "+x", "+x": "-y", "-y": "-x", "-x": "+y"}      # seen from above


def movable_ids(layout):
    """Customer-area fixtures that are not wall units. Everything else stays where the DXF put it."""
    return {i["id"] for i in layout.items if i["customer"] and i["role"] != "wall"}


def describe(layout, ids, movable):
    out = []
    for i in layout.items:
        if (i["id"] in ids) != movable:
            continue
        b = i["item"]["b"]
        row = {"id": i["id"], "role": i["role"], "box": b, "facing": i["item"]["f"]}
        if movable:
            row.update(name=i["design"].get("display_name", i["item"]["block"]), sub_brand=i["sub_brand"],
                       height_mm=i["height"], width_depth_mm=[b[2] - b[0], b[3] - b[1]])
        out.append(row)
    return out


def apply_moves(scene, moves, rules):
    """Check each move and apply the valid ones to `scene` (in place). Returns (applied, rejected).
    rejected = [{"id", "reason"}]: the reasons are sent back to Claude."""
    layout = Layout(scene, rules)
    allowed = movable_ids(layout)
    current = {i["id"]: box(*i["item"]["b"]) for i in layout.items}
    items = {i["id"]: i for i in scene["items"]}
    fixed_shapes = [g for g in [layout.walls] + layout.columns + layout.partitions if g is not None]
    applied, rejected = [], []
    for m in moves[:MAX_MOVES]:
        item = items.get(m.get("id"))
        if item is None:
            rejected.append({"id": m.get("id"), "reason": "no such fixture"})
            continue
        if m["id"] not in allowed:
            rejected.append({"id": m["id"], "reason": "this fixture is fixed (wall unit or back of house)"})
            continue
        x0, y0, x1, y1 = item["b"]
        w, d = (y1 - y0, x1 - x0) if m.get("rotate") else (x1 - x0, y1 - y0)       # a quarter turn swaps width and depth
        target = box(m["x"], m["y"], m["x"] + w, m["y"] + d)
        reason = None
        if not layout.outline.buffer(1).contains(target):
            reason = "it would leave the store outline"
        elif any(g.intersection(target).area > MIN_OVERLAP_MM2 for g in fixed_shapes):
            reason = "it would overlap a wall, column or partition"
        else:
            hit = next((other for other, shape in current.items()
                        if other != m["id"] and shape.intersection(target).area > MIN_OVERLAP_MM2), None)
            if hit:
                reason = f"it would overlap fixture {hit}"
        if reason:
            rejected.append({"id": m["id"], "reason": reason})
            continue
        facing = m.get("facing") or (CLOCKWISE[item["f"]] if m.get("rotate") else item["f"])
        applied.append({"id": m["id"], "from": list(item["b"]), "to": [round(v) for v in target.bounds], "facing": facing})
        item["b"] = [round(v) for v in target.bounds]
        item["f"] = facing
        if m.get("rotate"):
            item["rot"] = (item.get("rot", 0) + 90) % 360
        current[m["id"]] = target
    return applied, rejected


def moved_items(original, scene):
    """Items whose box or facing differ from the original scene."""
    before = {i["id"]: i for i in original["items"]}
    return [{"id": i["id"], "from": before[i["id"]]["b"], "to": i["b"], "facing": i["f"]}
            for i in scene["items"] if i["b"] != before[i["id"]]["b"] or i["f"] != before[i["id"]]["f"]]


def improve_layout(scene, config=None, client=None, rules=None, max_rounds=MAX_ROUNDS, progress=None, label=""):
    """Returns (scene with a proposed layout, info). The input scene is not modified.
    Raises ai.AIError if Claude could not be reached in the first round."""
    say = progress or (lambda stage, message: None)
    rules = rules or load_rules()
    original = copy.deepcopy(scene)
    original["rules"] = evaluate(original, rules)
    work = copy.deepcopy(original)
    best, best_key = copy.deepcopy(original), (original["rules"]["passed"], 0)
    rounds, feedback, usages, last_error = [], [], [], None

    for n in range(1, max_rounds + 1):
        report = work["rules"]
        failing = [r for r in report["rules"] if r["passed"] is False]
        if not failing:
            break
        say("layout", f"Round {n} of {max_rounds}: {report['passed']} of {report['total']} rules pass; asking Claude for moves")
        layout = Layout(work, rules)
        ids = movable_ids(layout)
        try:
            reply, usage = ai.propose_moves(work, report, rules, describe(layout, ids, True), describe(layout, ids, False),
                                            feedback, config, client, label)
        except ai.AIError as err:
            last_error = err
            break
        usages.append(usage)
        applied, rejected = apply_moves(work, reply["moves"], rules)
        before_passed = report["passed"]
        work["rules"] = evaluate(work, rules)
        rounds.append({"round": n, "proposed": len(reply["moves"]), "applied": applied, "rejected": rejected,
                       "passed": work["rules"]["passed"], "note": reply["note"]})
        feedback = [f"fixture {r['id']} was not moved: {r['reason']}" for r in rejected]
        if work["rules"]["passed"] < before_passed:
            feedback.append(f"your moves lowered the rules passing from {before_passed} to {work['rules']['passed']}")
        if not applied:
            feedback.append("none of your moves could be applied; try different positions")
        key = (work["rules"]["passed"], -len(moved_items(original, work)))         # more rules pass, then fewer moves
        if key > best_key:
            best, best_key = copy.deepcopy(work), key

    if not rounds and last_error:
        raise last_error
    moves = moved_items(original, best)
    best["layout_proposal"] = {
        "improved": best_key > (original["rules"]["passed"], 0),
        "score_before": {"passed": original["rules"]["passed"], "total": original["rules"]["total"]},
        "score_after": {"passed": best["rules"]["passed"], "total": best["rules"]["total"]},
        "moves": moves, "rounds": rounds,
    }
    info = ai.total_usage(usages, 0)
    info["seconds"] = round(sum(u["seconds"] for u in usages), 1)
    return best, info
