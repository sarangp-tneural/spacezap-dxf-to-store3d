"""Phase 7: reading drawings that do not follow the usual conventions. Every DXF here is built in the test with ezdxf
(real plans are not in git), and every style of drawing has its own small case."""
import sys
from pathlib import Path

import ezdxf
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from store3d.interpret import check_geometry, keyword_interpretation, normalise  # noqa: E402
from store3d.inventory import build_inventory, fingerprint  # noqa: E402
from store3d.parse import DxfError, build_geometry, parse_dxf  # noqa: E402
from store3d.programme import place_programme  # noqa: E402

OUTLINE = [(100000, 0), (106000, 0), (106000, 12000), (100000, 12000)]


def new_doc():
    doc = ezdxf.new("R2010")
    doc.header["$INSUNITS"] = 4
    return doc


def geometry(doc, interp=None):
    parsed = parse_dxf(doc, interp)
    return parsed, build_geometry(parsed, None, interp)


def test_open_outline_wall_layer_becomes_a_wall():
    doc = new_doc()
    doc.layers.add("OUTLINE_WALL")
    ring = OUTLINE + OUTLINE[:1]                                             # ends where it started but is not flagged closed
    doc.modelspace().add_lwpolyline(ring, dxfattribs={"layer": "OUTLINE_WALL"})
    parsed, geo = geometry(doc)
    assert geo["size"] == [6000, 12000]
    assert len(geo["walls"]) == 1 and geo["walls"][0]["h"]            # a thin ring: a wall with the room as a hole
    assert not check_geometry(geo)


def test_outline_without_any_wall_layer_gets_assumed_walls():
    doc = new_doc()
    doc.layers.add("STORE")
    doc.modelspace().add_lwpolyline(OUTLINE, close=True, dxfattribs={"layer": "STORE"})
    interp = {"layers": {"STORE": {"role": "outline", "read_as": "polygon", "thickness_mm": None}}}
    parsed, geo = geometry(doc, interp)
    assert geo["walls"] and any("assumed" in w for w in geo["warnings"])


def test_no_walls_and_no_outline_is_the_only_hard_error():
    doc = new_doc()
    doc.modelspace().add_circle((0, 0), 100)
    with pytest.raises(DxfError) as err:
        geometry(doc)
    assert err.value.code == "no_walls"


def test_door_line_and_glass_line_are_read():
    doc = new_doc()
    for layer in ("OUTLINE_WALL", "DOOR", "GLASS"):
        doc.layers.add(layer)
    msp = doc.modelspace()
    msp.add_lwpolyline(OUTLINE, dxfattribs={"layer": "OUTLINE_WALL"})
    msp.add_line((102000, 0), (103000, 0), dxfattribs={"layer": "DOOR"})
    msp.add_line((100000, 0), (102000, 0), dxfattribs={"layer": "GLASS"})
    parsed, geo = geometry(doc)
    assert len(geo["doors"]) == 1 and geo["doors"][0]["w"] >= 1000
    assert len(geo["glass"]) == 1


def test_closed_polylines_on_a_fixture_layer_are_fixtures_when_claude_says_so():
    doc = new_doc()
    for layer in ("OUTLINE_WALL", "SHELVES"):
        doc.layers.add(layer)
    msp = doc.modelspace()
    msp.add_lwpolyline(OUTLINE, dxfattribs={"layer": "OUTLINE_WALL"})
    for i in range(3):
        msp.add_lwpolyline([(101000 + i * 1500, 2000), (102000 + i * 1500, 2000), (102000 + i * 1500, 2600), (101000 + i * 1500, 2600)],
                           close=True, dxfattribs={"layer": "SHELVES"})
    msp.add_lwpolyline([(100000, 0), (100100, 0), (100100, 100), (100000, 100)], close=True, dxfattribs={"layer": "SHELVES"})   # too small
    interp = {"layers": {"SHELVES": {"role": "fixture", "read_as": "footprints", "thickness_mm": None}}}
    parsed, geo = geometry(doc, interp)
    assert len(geo["items"]) == 3
    assert {i["block"] for i in geo["items"]} == {"SHELVES 1000x600"}        # same size = same block = one design


def test_container_block_is_opened_and_its_fixtures_are_read():
    doc = new_doc()
    doc.layers.add("OUTLINE_WALL")
    shelf = doc.blocks.new("SHELF")
    shelf.add_lwpolyline([(0, 0), (900, 0), (900, 400), (0, 400)], close=True)
    packed = doc.blocks.new("EVERYTHING")
    for i in range(7):
        packed.add_blockref("SHELF", (101000 + i * 1000, 3000))
    msp = doc.modelspace()
    msp.add_lwpolyline(OUTLINE, dxfattribs={"layer": "OUTLINE_WALL"})
    msp.add_blockref("EVERYTHING", (0, 0))
    plain = geometry(doc)[1]
    assert len(plain["items"]) == 1                                         # without help: one giant "fixture"
    interp = {"blocks": {"EVERYTHING": "container"}}
    parsed, geo = geometry(doc, interp)
    assert len(geo["items"]) == 7 and {i["block"] for i in geo["items"]} == {"SHELF"}


def test_a_copy_of_the_layout_elsewhere_is_moved_onto_the_store():
    doc = new_doc()
    doc.layers.add("OUTLINE_WALL")
    shelf = doc.blocks.new("SHELF")
    shelf.add_lwpolyline([(0, 0), (900, 0), (900, 400), (0, 400)], close=True)
    copy = doc.blocks.new("LAYOUT_COPY")
    copy.add_lwpolyline([(0, 0), (6000, 0), (6000, 12000), (0, 12000)], close=True, dxfattribs={"layer": "OUTLINE_WALL"})
    for i in range(7):
        copy.add_blockref("SHELF", (500, 1000 + i * 1000))
    msp = doc.modelspace()
    msp.add_lwpolyline(OUTLINE, dxfattribs={"layer": "OUTLINE_WALL"})
    msp.add_blockref("LAYOUT_COPY", (-50000, 0))                             # 50 m away from the real plan
    parsed, geo = geometry(doc, {"blocks": {"LAYOUT_COPY": "container"}})
    assert len(geo["items"]) == 7
    assert all(0 <= i["b"][0] and i["b"][2] <= geo["size"][0] for i in geo["items"])      # now inside the store
    assert geo["size"] == [6000, 12000]


def test_title_block_text_in_paper_space_reaches_the_inventory():
    doc = new_doc()
    block = doc.blocks.new("TITLE")
    block.add_text("BRAND NAME : ACME OPTICS")
    doc.layout("Model")
    layout = doc.layouts.new("Sheet1")
    layout.add_blockref("TITLE", (0, 0))
    inventory = build_inventory(doc)
    assert any("ACME OPTICS" in t for t in inventory["texts_on_sheet_and_in_blocks"])


def test_keywords_read_outline_wall_and_claude_overrides_them():
    doc = new_doc()
    doc.layers.add("A-XYZ")
    doc.modelspace().add_lwpolyline(OUTLINE, dxfattribs={"layer": "A-XYZ"})
    inventory = build_inventory(doc)
    assert keyword_interpretation(inventory)["layers"]["A-XYZ"]["role"] == "ignore"      # keywords cannot know
    interp = normalise({"layers": [{"layer": "A-XYZ", "role": "wall_outline", "read_as": "centreline", "thickness_mm": 200}],
                        "blocks": [], "store_layer": "A-XYZ", "facts": {}, "fixtures_present": False, "notes": ""}, inventory)
    parsed, geo = geometry(doc, interp)
    assert geo["size"] == [6000, 12000] and geo["walls"]


def test_fingerprint_depends_on_names_only():
    a, b = new_doc(), new_doc()
    for d in (a, b):
        d.layers.add("WALL")
    a.modelspace().add_line((0, 0), (1, 1), dxfattribs={"layer": "WALL"})
    b.modelspace().add_line((0, 0), (500, 900), dxfattribs={"layer": "WALL"})
    assert fingerprint(build_inventory(a)) == fingerprint(build_inventory(b))


def test_implausible_readings_are_reported_for_a_second_look():
    geo = {"size": [900, 800], "walls": [], "items": []}
    problems = check_geometry(geo, {"fixtures_present": True})
    assert any("no walls" in p for p in problems) and any("plausible" in p for p in problems)
    assert any("fixtures are present" in p for p in problems)
    big = {"size": [6000, 12000], "walls": [1], "items": [{"b": [0, 0, 6000, 9000], "block": "ALL"}]}
    assert any("container" in p for p in check_geometry(big))


# ---------------------------------------------------------------- the programme placer (no fixtures in the plan)

def shell_geo():
    doc = new_doc()
    doc.layers.add("OUTLINE_WALL")
    msp = doc.modelspace()
    msp.add_lwpolyline(OUTLINE, dxfattribs={"layer": "OUTLINE_WALL"})
    msp.add_lwpolyline([(103000, 11000), (103300, 11000), (103300, 11300), (103000, 11300)], close=True, dxfattribs={"layer": "COLUMNS"})
    msp.add_line((102500, 0), (103500, 0), dxfattribs={"layer": "DOOR"})
    return geometry(doc)[1]


PROGRAMME = [
    {"name": "Wall unit", "role": "wall_unit", "count": 8, "width_mm": 1200, "depth_mm": 450, "height_mm": 2400, "placement": "wall_run:left"},
    {"name": "Wall unit R", "role": "wall_unit", "count": 8, "width_mm": 1200, "depth_mm": 450, "height_mm": 2400, "placement": "wall_run:right"},
    {"name": "Island", "role": "floor_unit", "count": 3, "width_mm": 1200, "depth_mm": 700, "height_mm": 1000, "placement": "island"},
    {"name": "Till", "role": "till", "count": 1, "width_mm": 1800, "depth_mm": 700, "height_mm": 1000, "placement": "counter:back_centre"},
    {"name": "Room", "role": "storage", "count": 1, "width_mm": 2400, "depth_mm": 2400, "height_mm": 2700, "placement": "room:back_left"},
]


def test_programme_is_placed_inside_the_store_without_overlaps():
    geo = shell_geo()
    items, notes = place_programme(geo, PROGRAMME, "-y")
    assert len(items) >= 10
    from shapely.geometry import box
    boxes = [box(*i["b"]) for i in items]
    store = box(0, 0, *geo["size"])
    assert all(store.contains(b) for b in boxes)
    assert all(boxes[i].intersection(boxes[j]).area == 0 for i in range(len(boxes)) for j in range(i + 1, len(boxes)))
    door = box(*geo["doors"][0]["b"]).buffer(1000)
    assert not any(door.intersects(b) for b in boxes)                       # the entrance stays clear
    column = box(*geo["columns"][0]["b"])
    assert not any(column.intersects(b) for b in boxes)


def test_programme_drops_what_does_not_fit_and_says_so():
    geo = shell_geo()
    huge = [{"name": "Giant", "role": "floor_unit", "count": 5, "width_mm": 5000, "depth_mm": 5000, "height_mm": 900, "placement": "island"}]
    items, notes = place_programme(geo, huge, "-y")
    assert len(items) < 5 and notes and "of 5 fit" in notes[0]


def test_wall_units_stand_against_the_left_and_right_walls():
    geo = shell_geo()
    items, _ = place_programme(geo, PROGRAMME[:2], "-y")
    left = [i for i in items if i["block"] == "Wall unit"]
    right = [i for i in items if i["block"] == "Wall unit R"]
    assert left and right
    assert all(i["b"][0] < 400 for i in left) and all(i["b"][2] > geo["size"][0] - 400 for i in right)
    assert all(i["rot"] == 90 for i in left + right)                        # long side runs along the wall (y)
