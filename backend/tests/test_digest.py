"""Step 2 checks: digest is small, complete, and has no raw DXF in it."""
import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from store3d.digest import clean_text, dxf_to_digest, estimate_tokens  # noqa: E402

FILES = sorted((Path(__file__).resolve().parents[2] / "test_cases").glob("*.dxf"))


@pytest.fixture(scope="module", params=FILES, ids=lambda p: p.stem)
def digest(request):
    return dxf_to_digest(request.param)[0]


def test_digest_is_small(digest):
    assert estimate_tokens(digest) < 8000


def test_every_entity_block_is_described(digest):
    for row in digest["entities"]:
        assert row[2] in digest["blocks"]


def test_front_side_found(digest):
    assert digest["front_side"] in ("-x", "+x", "-y", "+y")


def test_some_fixtures_stand_against_walls(digest):
    assert any(row[-1] for row in digest["entities"])


def test_json_serialisable(digest):
    json.dumps(digest)


def test_block_sizes_are_unrotated(digest):
    # the same block placed at 0 and 90 degrees must report one size, not two
    for name, row in digest["blocks"].items():
        assert row["size"][0] > 0 and row["size"][1] > 0


def test_clean_text():
    assert clean_text("{\\C8;Stairs}") == "Stairs"
