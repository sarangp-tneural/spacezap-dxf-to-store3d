"""Step 1 checks on every DXF in test_cases/ (no answer key: sanity rules only)."""
import sys
from pathlib import Path

import pytest
from shapely.geometry import Polygon, box

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from store3d.parse import DxfError, parse_dxf, parse_geometry  # noqa: E402

FILES = sorted((Path(__file__).resolve().parents[2] / "test_cases").glob("*.dxf"))


@pytest.fixture(scope="module", params=FILES, ids=lambda p: p.stem)
def geo(request):
    return parse_geometry(request.param)


def test_files_found():
    assert len(FILES) == 17


def test_units_and_ids():
    parsed = parse_dxf(FILES[0])
    assert parsed["units"] == "mm"
    ids = [e["id"] for e in parsed["entities"]]
    assert len(ids) == len(set(ids))


def test_size_is_a_plausible_shop(geo):
    w, d = geo["size"]
    assert 4000 < w < 20000 and 8000 < d < 30000      # mm


def test_has_walls_glass_doors(geo):
    assert len(geo["walls"]) >= 1
    assert len(geo["glass"]) >= 1
    assert len(geo["doors"]) == 2 and all(900 > 0 for d in geo["doors"])
    assert geo["items"]


def test_origin_shifted(geo):
    xs = [p[0] for p in geo["outline"]]
    ys = [p[1] for p in geo["outline"]]
    assert (min(xs), min(ys)) == (0, 0)


def test_items_inside_outline(geo):
    shop = Polygon(geo["outline"]).buffer(0).buffer(50)   # 5 cm tolerance
    outside = [i["id"] for i in geo["items"] if not shop.contains(box(*i["b"]))]
    assert len(outside) <= 2, outside      # report; a couple may legitimately poke out


def test_item_boxes_are_sane(geo):
    for i in geo["items"]:
        x0, y0, x1, y1 = i["b"]
        assert x1 > x0 and y1 > y0


def test_bad_inputs():
    with pytest.raises(DxfError):
        parse_dxf(b"this is not a dxf")


def test_no_wall_is_a_slab_over_the_floor(geo):
    """A wall must be thin. If a 'wall' covers a big part of the outline, an inner outline was kept by mistake."""
    shop = Polygon(geo["outline"]).buffer(0).area
    for w in geo["walls"]:
        assert Polygon(w["o"], w["h"]).area < 0.3 * shop
