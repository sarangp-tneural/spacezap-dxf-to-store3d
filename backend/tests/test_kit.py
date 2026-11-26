"""Brand kit (Full quality), brand profile and brand photo tests: temp database, no agent run, no network, no cost."""
import sys
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from store3d import db, full, images  # noqa: E402
from store3d.api import create_router  # noqa: E402

GOOD = "function buildWallBay(L, D, H) { const g = new THREE.Group(); return g; }"


@pytest.fixture()
def brand(tmp_path, monkeypatch):
    monkeypatch.setattr(db, "DB_PATH", tmp_path / "t.db")
    monkeypatch.setattr(images, "ASSETS_DIR", tmp_path / "assets")
    return db.create_brand("Zed Store")["id"]


@pytest.fixture()
def client(brand):
    app = FastAPI()
    app.include_router(create_router())
    return TestClient(app)


# ------------------------------------------------------------------ kit storage

def test_kit_upsert_bumps_version_and_slugs_name(brand):
    first = db.save_kit_item(brand, "fixture", "Wall Bay!", GOOD, "wall bay", "WB1")
    again = db.save_kit_item(brand, "fixture", "wall bay", GOOD + " // v2", "wall bay", "WB1")
    assert first["name"] == again["name"] == "wall_bay" and (first["version"], again["version"]) == (1, 2)
    assert len(db.get_kit(brand)) == 1


def test_kit_rejects_unknown_kind(brand):
    with pytest.raises(ValueError):
        db.save_kit_item(brand, "banana", "x", GOOD)


def test_kit_delete_and_brand_cascade(brand):
    row = db.save_kit_item(brand, "helper", "h", GOOD)
    assert db.delete_kit_item(brand, row["id"]) == 1 and db.get_kit(brand) == []
    db.save_kit_item(brand, "helper", "h", GOOD)
    db.delete_brand(brand)
    assert db.get_kit(brand) == []


# ------------------------------------------------------------------ save_kit_item validation

def test_validate_kit_item(brand):
    assert full.validate_kit_item(brand, "fixture", "a", GOOD)[0]
    assert not full.validate_kit_item(brand, "banana", "a", GOOD)[0]
    assert not full.validate_kit_item(brand, "fixture", "a", "const x = 1;")[0]                     # no function
    assert not full.validate_kit_item(brand, "fixture", "a", "import * as T from 'three';\n" + GOOD)[0]
    assert not full.validate_kit_item(brand, "fixture", "a", GOOD + "/*" + "x" * full.KIT_MAX_ITEM + "*/")[0]
    ok, msg = full.validate_kit_item(brand, "fixture", "a", "function broken( { ")
    if full.shutil.which("node"):
        assert not ok and "syntax" in msg


def test_validate_kit_cap(brand, monkeypatch):
    monkeypatch.setattr(full, "KIT_MAX_ITEMS", 2)
    db.save_kit_item(brand, "fixture", "a", GOOD)
    db.save_kit_item(brand, "fixture", "b", GOOD)
    assert not full.validate_kit_item(brand, "fixture", "c", GOOD)[0]
    assert full.validate_kit_item(brand, "fixture", "a", GOOD)[0]                                    # replacing is still allowed


def test_write_kit_files(brand, tmp_path):
    assert full.write_kit_files(tmp_path, []) == ""
    db.save_kit_item(brand, "fixture", "wall bay", GOOD, "wall bay", "WB1")
    text = full.write_kit_files(tmp_path, db.get_kit(brand))
    assert (tmp_path / "kit" / "fixture__wall_bay.js").read_text() == GOOD
    assert "kit/fixture__wall_bay.js" in text and "role: wall bay" in text and "DXF block: WB1" in text


# ------------------------------------------------------------------ profile

def test_merge_profile_validates_and_merges_colours(brand):
    db.merge_profile(brand, {"tagline": "  Pretty  ", "palette": {"accent": "#a24d61", "accent2": "#e9a9b4"}})
    p = db.merge_profile(brand, {"palette": {"accent": "#000000"}, "notes": "n"})
    assert p["tagline"] == "Pretty" and p["palette"] == {"accent": "#000000", "accent2": "#e9a9b4"} and p["notes"] == "n"
    for bad in ({"palette": {"accent": "red"}}, {"palette": {"nope": "#000000"}}, {"tagline": 5}, {"sign": []}, [1]):
        with pytest.raises(ValueError):
            db.merge_profile(brand, bad)


def test_profile_and_kit_api(client, brand):
    r = client.put(f"/api/brands/{brand}/profile", json={"tagline": "Hi", "sign": {"fg": "#ffffff"}})
    assert r.status_code == 200 and r.json()["profile"]["sign"] == {"fg": "#ffffff"}
    assert client.put(f"/api/brands/{brand}/profile", json={"sign": {"fg": "white"}}).status_code == 400
    assert client.put("/api/brands/nope/profile", json={}).status_code == 404
    row = db.save_kit_item(brand, "fixture", "wall bay", GOOD, "wall bay", "WB1")
    lib = client.get(f"/api/brands/{brand}/library").json()
    assert lib["brand"]["profile"]["tagline"] == "Hi" and lib["kit"][0]["name"] == "wall_bay" and lib["kit"][0]["lines"] == 1
    assert client.get(f"/api/brands/{brand}/kit/{row['id']}").json()["js"] == GOOD
    assert client.delete(f"/api/brands/{brand}/kit/{row['id']}").json() == {"deleted": True}
    assert client.get(f"/api/brands/{brand}/kit/{row['id']}").status_code == 404


# ------------------------------------------------------------------ brand photos

def test_photo_library_api(client, brand):
    png = ("a b.png", b"x", "image/png")
    assert client.post(f"/api/brands/{brand}/images", files=[("files", png)]).json() == {"added": 1}
    assert client.post(f"/api/brands/{brand}/images", files=[("files", ("a.txt", b"x", "text/plain"))]).status_code == 400
    listing = client.get(f"/api/brands/{brand}/images").json()
    img = listing["images"][0]
    assert client.get(img["url"]).status_code == 200
    assert client.get(f"/api/brands/{brand}/images/..%2F..%2Fsecret").status_code == 404
    assert client.delete(img["url"]).json() == {"deleted": True}
    assert client.get(f"/api/brands/{brand}/images").json()["images"] == []


def test_photo_library_limit(client, brand):
    files = [("files", (f"{i}.jpg", b"x", "image/jpeg")) for i in range(images.MAX_PER_BRAND)]
    assert client.post(f"/api/brands/{brand}/images", files=files).status_code == 200
    assert client.post(f"/api/brands/{brand}/images", files=[files[0]]).status_code == 400
