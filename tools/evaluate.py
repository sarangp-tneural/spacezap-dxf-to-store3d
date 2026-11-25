"""Task 1.7 evaluation: run the pipeline N times on a few stores, measure it, take screenshots.

  python tools/evaluate.py vijay2_run-1 kbagh_run-1 haldwani_run-1 --runs 3

Costs real Claude tokens (about 12k in / 6k out per call). Writes:
  scenes/eval/<store>_r<k>.scene.json, <store>_r<k>.design.json   (git-ignored)
  docs/poc_screens/<store>_{iso,top}.png                          (screenshots of run 1)
  docs/poc_metrics.json and docs/poc_results.md                   (the report; you add the visual scores)
"""
import argparse
import itertools
import json
import subprocess
import sys
import tempfile
import time
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from shapely.geometry import Polygon, box

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))
from store3d.ai import design_store, make_client  # noqa: E402
from store3d.config import Config  # noqa: E402
from store3d.digest import dxf_to_digest  # noqa: E402
from store3d.pipeline import dxf_to_scene  # noqa: E402

PRICE_IN, PRICE_OUT = 2.0, 10.0            # $ per million tokens, Claude Sonnet 5.5
OUT = ROOT / "scenes" / "eval"
SHOTS = ROOT / "docs" / "poc_screens"


# --------------------------------------------------------------------------- running

def one_run(store, k, config, client):
    dxf = ROOT / "test_cases" / f"{store}.dxf"
    digest, _ = dxf_to_digest(dxf)
    raw, info = design_store(digest, config=config, client=client, label=f"eval {store} r{k}")
    scene, _ = dxf_to_scene(dxf, design=raw)
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / f"{store}_r{k}.design.json").write_text(json.dumps(raw, indent=1))
    (OUT / f"{store}_r{k}.scene.json").write_text(json.dumps(scene, indent=1))
    return {"store": store, "run": k, "raw": raw, "scene": scene, "info": info, "digest": digest}


# --------------------------------------------------------------------------- metrics

def geometry_metrics(run):
    s, d = run["scene"], run["digest"]
    outline = Polygon(s["outline"]).buffer(0).buffer(50)
    outside = [i["id"] for i in s["items"] if not outline.contains(box(*i["b"]))]
    return {"walls": len(s["walls"]), "glass": len(s["glass"]), "doors": len(s["doors"]),
            "items": len(s["items"]), "digest_fixtures": len(d["entities"]), "items_outside_outline": len(outside),
            "main_doors": sum(x["main"] for x in s["doors"]), "size": s["size"]}


def validity_metrics(run):
    s, raw = run["scene"], run["raw"]
    designs = s["fixture_designs"]
    n = len(designs)
    fallback = sum(1 for f in designs.values() if f.get("fallback"))
    shapes = Counter(p["shape"] for f in designs.values() for p in f["parts"])
    heights_ok = sum(1 for f in raw["fixtures"].values()
                     if isinstance(f.get("height_mm"), (int, float)) and 300 <= f["height_mm"] <= 3500)
    repairs = [w for w in s["warnings"] if w.startswith(("fixture", "theme", "zone", "layer", "entity", "fixtures"))]
    return {"fixtures": n, "labelled_boxes": fallback, "valid_pct": round(100 * (n - fallback) / max(n, 1), 1),
            "heights_in_range_pct": round(100 * heights_ok / max(len(raw["fixtures"]), 1), 1),
            "repair_warnings": len(repairs), "parts_per_fixture": round(sum(shapes.values()) / max(n, 1), 1),
            "shapes": dict(shapes), "assumptions": len(s["assumptions"])}


def jaccard(a, b):
    a, b = set(a), set(b)
    return len(a & b) / max(len(a | b), 1)


def pair_stability(r1, r2):
    a, b = r1["raw"], r2["raw"]
    roles = [a["layer_roles"].get(k) == b["layer_roles"].get(k) for k in a["layer_roles"] if k in b["layer_roles"]]
    common = [k for k in a["fixtures"] if k in b["fixtures"]]
    sub = [a["fixtures"][k]["sub_brand"] == b["fixtures"][k]["sub_brand"] for k in common]
    height = [abs(a["fixtures"][k]["height_mm"] - b["fixtures"][k]["height_mm"]) <= 0.15 * max(a["fixtures"][k]["height_mm"], 1)
              for k in common]
    shapes = [jaccard({p["shape"] for p in a["fixtures"][k]["parts"]}, {p["shape"] for p in b["fixtures"][k]["parts"]})
              for k in common]
    main = lambda r: [d["id"] for d in r["scene"]["doors"] if d["main"]]
    return {"brand_same": a["brand"]["id"] == b["brand"]["id"], "store_type_same": a["store_type"].lower() == b["store_type"].lower(),
            "sub_brands_jaccard": jaccard(a["sub_brands"], b["sub_brands"]),
            "layer_roles_same": sum(roles) / max(len(roles), 1), "fixture_sub_brand_same": sum(sub) / max(len(sub), 1),
            "fixture_height_within_15pct": sum(height) / max(len(height), 1),
            "fixture_shape_set_jaccard": sum(shapes) / max(len(shapes), 1), "main_door_same": main(r1) == main(r2)}


def mean(rows, key):
    vals = [float(r[key]) for r in rows]
    return round(sum(vals) / len(vals), 3)


# --------------------------------------------------------------------------- screenshots

def screenshot(url, path):
    with tempfile.TemporaryDirectory() as profile:
        subprocess.run(["google-chrome", "--headless=new", "--no-sandbox", "--use-angle=swiftshader", "--enable-unsafe-swiftshader",
                        "--ignore-gpu-blocklist", f"--user-data-dir={profile}", "--window-size=1400,900",
                        "--virtual-time-budget=40000", f"--screenshot={path}", url],
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=180)


def take_screenshots(stores):
    SHOTS.mkdir(parents=True, exist_ok=True)
    server = subprocess.Popen([sys.executable, "-m", "http.server", "8766", "--bind", "127.0.0.1"], cwd=ROOT,
                              stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        time.sleep(1.5)
        jobs = [(f"http://127.0.0.1:8766/frontend/viewer.html?scene=/scenes/eval/{s}_r1.scene.json&view={v}", SHOTS / f"{s}_{v}.png")
                for s in stores for v in ("iso", "top")]
        with ThreadPoolExecutor(3) as pool:
            list(pool.map(lambda j: screenshot(*j), jobs))
    finally:
        server.terminate()


# --------------------------------------------------------------------------- report

def write_report(stores, runs_by_store, metrics):
    cost = lambda i: (i["input_tokens"] * PRICE_IN + i["output_tokens"] * PRICE_OUT) / 1e6
    L = ["# PoC results (Task 1.7)", "",
         f"Stores: {', '.join(stores)}. {len(next(iter(runs_by_store.values())))} Claude runs per store, no brand hint, "
         "model from `.env`. Generated by `tools/evaluate.py`; the visual scores are yours to fill in.", "",
         "## Geometry (code vs the DXF)", "", "| store | size (mm) | walls | glass | doors (main) | items | items outside outline |", "|---|---|---|---|---|---|---|"]
    for s in stores:
        g = metrics[s]["geometry"]
        L.append(f"| {s} | {g['size'][0]}×{g['size'][1]} | {g['walls']} | {g['glass']} | {g['doors']} ({g['main_doors']}) | "
                 f"{g['items']} (digest {g['digest_fixtures']}) | {g['items_outside_outline']} |")
    L += ["", "## Validity (Claude's design vs the spec, run 1 of each store)", "",
          "| store | fixtures | labelled boxes | valid % | heights in range % | repair warnings | parts / fixture | shapes used |", "|---|---|---|---|---|---|---|---|"]
    for s in stores:
        v = metrics[s]["validity"]
        L.append(f"| {s} | {v['fixtures']} | {v['labelled_boxes']} | {v['valid_pct']} | {v['heights_in_range_pct']} | "
                 f"{v['repair_warnings']} | {v['parts_per_fixture']} | {v['shapes']} |")
    L += ["", "## What Claude decided (run 1)", "", "| store | store type | brand (confidence) | sub-brands | assumptions |", "|---|---|---|---|---|"]
    for s in stores:
        sc = runs_by_store[s][0]["scene"]
        L.append(f"| {s} | {sc['store_type']} | {sc['brand']['name']} ({sc['brand']['confidence']:.2f}) | "
                 f"{', '.join(sc['sub_brands'])} | {len(sc['assumptions'])} |")
    L += ["", "## Stability (same file, runs compared pairwise)", "",
          "| store | brand same | store type same | sub-brands overlap | layer roles same | fixture sub-brand same | height within 15% | part-shape overlap | main door same |",
          "|---|---|---|---|---|---|---|---|---|"]
    for s in stores:
        p = metrics[s]["stability"]
        L.append(f"| {s} | {p['brand_same']} | {p['store_type_same']} | {p['sub_brands_jaccard']} | {p['layer_roles_same']} | "
                 f"{p['fixture_sub_brand_same']} | {p['fixture_height_within_15pct']} | {p['fixture_shape_set_jaccard']} | {p['main_door_same']} |")
    L += ["", "Brand ids per run:"]
    for s in stores:
        L.append(f"- {s}: " + ", ".join(f"{r['scene']['brand']['id']} ({r['scene']['brand']['confidence']:.2f})" for r in runs_by_store[s]))
    L += ["", "## Cost", "", "| store | run | input tokens | output tokens | seconds | est. $ |", "|---|---|---|---|---|---|"]
    total = 0
    for s in stores:
        for r in runs_by_store[s]:
            i = r["info"]
            total += cost(i)
            L.append(f"| {s} | {r['run']} | {i['input_tokens']} | {i['output_tokens']} | {i['seconds']} | {cost(i):.3f} |")
    L += ["", f"Total estimated cost: ${total:.2f} (at ${PRICE_IN}/${PRICE_OUT} per million tokens in/out).", "",
          "## Screenshots (run 1)", ""]
    for s in stores:
        L.append(f"**{s}**  \n![{s} 3D](poc_screens/{s}_iso.png) ![{s} plan](poc_screens/{s}_top.png)  \n")
    L += ["## Visual review (to be filled in by you)", "", "Score 1-5: realism of the 3D store, and brand feel.", "",
          "| store | realism (1-5) | brand feel (1-5) | notes |", "|---|---|---|---|"]
    L += [f"| {s} |  |  |  |" for s in stores]
    (ROOT / "docs" / "poc_results.md").write_text("\n".join(L) + "\n")
    (ROOT / "docs" / "poc_metrics.json").write_text(json.dumps(metrics, indent=1))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("stores", nargs="+")
    ap.add_argument("--runs", type=int, default=3)
    ap.add_argument("--skip-screens", action="store_true")
    a = ap.parse_args()

    config = Config.from_env()
    client = make_client(config)
    jobs = [(s, k) for s in a.stores for k in range(1, a.runs + 1)]
    with ThreadPoolExecutor(3) as pool:                       # a few calls at once; the API handles it
        results = list(pool.map(lambda j: one_run(j[0], j[1], config, client), jobs))
    runs_by_store = {s: [r for r in results if r["store"] == s] for s in a.stores}

    metrics = {}
    for s, runs in runs_by_store.items():
        pairs = [pair_stability(x, y) for x, y in itertools.combinations(runs, 2)]
        metrics[s] = {"geometry": geometry_metrics(runs[0]), "validity": validity_metrics(runs[0]),
                      "stability": {k: (round(sum(map(float, [p[k] for p in pairs])) / len(pairs), 3)) for k in pairs[0]} if pairs else {}}
    if not a.skip_screens:
        take_screenshots(a.stores)
    write_report(a.stores, runs_by_store, metrics)
    print("wrote docs/poc_results.md")


if __name__ == "__main__":
    main()
