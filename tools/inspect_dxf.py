"""Survey DXF files: layers, entity counts, blocks (with size), text, units.

Usage:  python tools/inspect_dxf.py test_cases/*.dxf            # print per file
        python tools/inspect_dxf.py test_cases/*.dxf --md docs/dxf_survey.md
"""
import sys
from collections import Counter
from pathlib import Path

import ezdxf
from ezdxf import bbox

# $INSUNITS codes we care about (full list is in the DXF spec)
UNITS = {0: "unitless", 1: "inch", 2: "foot", 4: "mm", 5: "cm", 6: "m"}


def block_size(doc, name):
    """Width x depth of a block's contents in its own coordinates, or None."""
    try:
        box = bbox.extents(doc.blocks[name])
        if not box.has_data:
            return None
        return round(box.size.x), round(box.size.y)
    except Exception:
        return None


def inspect(path):
    doc = ezdxf.readfile(path)
    msp = doc.modelspace()
    ents = list(msp)

    per_layer = {}                      # layer -> Counter of entity types
    for e in ents:
        per_layer.setdefault(e.dxf.layer, Counter())[e.dxftype()] += 1

    inserts = Counter()                 # (block name, layer) -> count
    for e in msp.query("INSERT"):
        inserts[(e.dxf.name, e.dxf.layer)] += 1

    texts = []
    for e in msp.query("TEXT MTEXT"):
        t = e.dxf.text if e.dxftype() == "TEXT" else e.text
        texts.append((e.dxf.layer, t.strip().replace("\n", " ")))

    return {
        "file": Path(path).name,
        "units": UNITS.get(doc.header.get("$INSUNITS", 0), str(doc.header.get("$INSUNITS"))),
        "version": doc.dxfversion,
        "n_entities": len(ents),
        "layers": per_layer,
        "inserts": inserts,
        "block_sizes": {n: block_size(doc, n) for n, _ in inserts},
        "texts": texts,
    }


def print_report(r):
    print(f"\n=== {r['file']}  units={r['units']}  entities={r['n_entities']}")
    for layer, c in sorted(r["layers"].items()):
        print(f"  layer {layer!r}: {dict(c)}")
    for (name, layer), n in sorted(r["inserts"].items()):
        print(f"  block {name!r} on {layer!r} x{n}  size={r['block_sizes'][name]}")
    for layer, t in r["texts"]:
        print(f"  text [{layer}] {t}")


def write_markdown(reports, out):
    """Cross-file summary: every distinct layer / block name and where it occurs."""
    layers, blocks = {}, {}
    for r in reports:
        for layer in r["layers"]:
            layers.setdefault(layer, set()).add(r["file"])
        for (name, _), n in r["inserts"].items():
            blocks.setdefault(name, {})[r["file"]] = blocks.get(name, {}).get(r["file"], 0) + n
    lines = ["# DXF survey", "", f"{len(reports)} files.", "", "## Files", "",
             "| file | units | entities | layers | distinct blocks |", "|---|---|---|---|---|"]
    for r in reports:
        lines.append(f"| {r['file']} | {r['units']} | {r['n_entities']} | {len(r['layers'])} "
                     f"| {len({n for n, _ in r['inserts']})} |")
    lines += ["", "## Layers (distinct)", "", "| layer | in N files |", "|---|---|"]
    for k, v in sorted(layers.items(), key=lambda kv: -len(kv[1])):
        lines.append(f"| `{k}` | {len(v)} |")
    lines += ["", "## Blocks (distinct)", "", "| block | in N files | total inserts | size (w×d mm) |", "|---|---|---|---|"]
    sizes = {}
    for r in reports:
        for n, s in r["block_sizes"].items():
            sizes.setdefault(n, s)
    for k, v in sorted(blocks.items(), key=lambda kv: -len(kv[1])):
        lines.append(f"| `{k}` | {len(v)} | {sum(v.values())} | {sizes.get(k)} |")
    lines += ["", "## Text strings", ""]
    for r in reports:
        if r["texts"]:
            lines.append(f"- **{r['file']}**: " + "; ".join(sorted({t for _, t in r["texts"]})))
    Path(out).write_text("\n".join(lines) + "\n")


if __name__ == "__main__":
    args = sys.argv[1:]
    md = args[args.index("--md") + 1] if "--md" in args else None
    files = [a for a in args if a.endswith(".dxf")]
    reports = [inspect(f) for f in files]
    if md:
        write_markdown(reports, md)
        print(f"wrote {md} ({len(reports)} files)")
    else:
        for r in reports:
            print_report(r)
