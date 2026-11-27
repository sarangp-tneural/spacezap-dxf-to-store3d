"""Brand kit (Full quality), brand profile and brand photo tests: temp database, no agent run, no network, no cost."""
import sys
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from store3d import agent, db, full, images  # noqa: E402
from store3d.api import create_router  # noqa: E402

PNG = b"\x89PNG\r\n\x1a\n" + b"x" * 8
JPG = b"\xff\xd8\xff\xe0" + b"x" * 8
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
    png = ("a b.png", PNG, "image/png")
    assert client.post(f"/api/brands/{brand}/images", files=[("files", png)]).json() == {"added": 1, "rejected": []}
    assert client.post(f"/api/brands/{brand}/images", files=[("files", ("a.txt", b"x", "text/plain"))]).status_code == 400
    listing = client.get(f"/api/brands/{brand}/images").json()
    img = listing["images"][0]
    assert client.get(img["url"]).status_code == 200
    assert client.get(f"/api/brands/{brand}/images/..%2F..%2Fsecret").status_code == 404
    assert client.delete(img["url"]).json() == {"deleted": True}
    assert client.get(f"/api/brands/{brand}/images").json()["images"] == []


def test_photo_library_limit(client, brand):
    files = [("files", (f"{i}.jpg", JPG, "image/jpeg")) for i in range(images.MAX_PER_BRAND)]
    assert client.post(f"/api/brands/{brand}/images", files=files).status_code == 200
    assert client.post(f"/api/brands/{brand}/images", files=[files[0]]).status_code == 400


def test_photo_must_be_a_real_image(client, brand):
    heic = b"\x00\x00\x00\x1cftypheic" + b"x" * 8                              # what a phone HEIC / video renamed .jpg looks like
    r = client.post(f"/api/brands/{brand}/images", files=[("files", ("tanishq.jpg", heic, "image/jpeg"))])
    assert r.status_code == 400 and "HEIC" in r.json()["error"]["message"]
    assert client.get(f"/api/brands/{brand}/images").json()["images"] == []


def test_photos_studied_once(client, brand):
    client.post(f"/api/brands/{brand}/images", files=[("files", ("a.png", PNG, "image/png")), ("files", ("b.jpg", JPG, "image/jpeg"))])
    first, second = [i["id"] for i in images.list_images(brand)]
    assert len(images.paths(brand, only_new=True)) == 2
    images.mark_studied(brand, [first])
    assert [p.name for p in images.paths(brand, only_new=True)] == [second]
    assert [i["studied"] for i in client.get(f"/api/brands/{brand}/images").json()["images"]] == [True, False]
    images.delete(brand, first)                                                   # deleting forgets the flag
    assert images.list_images(brand)[0]["id"] == second
    images.mark_studied(brand, [second])
    images.clear_studied(brand)                                                   # 're-study photos'
    assert len(images.paths(brand, only_new=True)) == 1


# ------------------------------------------------------------------ Full quality prompt: photos and web policy

def test_research_text_policy():
    new_only = full.research_text(2, 0, False)
    assert "NEW reference photo" in new_only and "save_brand_profile" in new_only and "no web access" in new_only
    assert "Do not re-read photos" in full.research_text(0, 3, False)
    both = full.research_text(1, 3, True)
    assert "already summarised" in both and "WebSearch" in both
    assert "no reference photos" in full.research_text(0, 0, True) and "WebSearch" in full.research_text(0, 0, True)


def test_plan_extents_prefers_store_outline():
    plan = {"store_outline_mm": [11225, 16030], "raw_extents": [139, 126, 38533, 22305]}
    assert full.plan_extents(plan) == [0, 0, 11225, 16030]
    assert full.plan_extents({"store_outline_mm": None, "raw_extents": [100, 100, 600, 400]}) == [0, 0, 500, 300]
    assert full.plan_extents({"store_outline_mm": None, "raw_extents": None}) is None


def test_mixed_upload_saves_the_good_ones(client, brand):
    heic = b"\x00\x00\x00\x1cftypheic" + b"x" * 8
    files = [("files", ("ok1.png", PNG, "image/png")), ("files", ("phone.jpg", heic, "image/jpeg")),
             ("files", ("notes.txt", b"hi", "text/plain")), ("files", ("ok2.jpg", JPG, "image/jpeg"))]
    r = client.post(f"/api/brands/{brand}/images", files=files)
    assert r.status_code == 200
    body = r.json()
    assert body["added"] == 2 and sorted(x["name"] for x in body["rejected"]) == ["notes.txt", "phone.jpg"]
    assert "HEIC" in next(x["message"] for x in body["rejected"] if x["name"] == "phone.jpg")
    assert [i["name"] for i in client.get(f"/api/brands/{brand}/images").json()["images"]] == ["ok1.png", "ok2.jpg"]


def test_upload_over_the_limit_saves_up_to_the_limit(client, brand):
    files = [("files", (f"{i}.jpg", JPG, "image/jpeg")) for i in range(images.MAX_PER_BRAND + 2)]
    body = client.post(f"/api/brands/{brand}/images", files=files).json()
    assert body["added"] == images.MAX_PER_BRAND and len(body["rejected"]) == 2 and "full" in body["rejected"][0]["message"]


# ------------------------------------------------------------------ photos are shrunk before the agent reads them

def test_shrink_makes_a_small_copy(tmp_path):
    PIL = pytest.importorskip("PIL.Image")
    import os
    big = tmp_path / "big.jpg"
    PIL.frombytes("RGB", (3200, 2400), os.urandom(3200 * 2400 * 3)).save(big, "JPEG", quality=95)       # noisy = a large file
    small = images.shrink(big, tmp_path / "out" / "big.jpg")
    with PIL.open(small) as im:
        assert max(im.size) == images.AGENT_MAX_EDGE and im.format == "JPEG"
    assert small.stat().st_size < big.stat().st_size / 3 and small.stat().st_size < 1_000_000


def test_shrink_falls_back_to_a_copy_for_unreadable_files(tmp_path):
    src = tmp_path / "x.jpg"
    src.write_bytes(JPG)                                       # looks like a JPEG, but is not decodable
    assert images.shrink(src, tmp_path / "o" / "x.jpg").read_bytes() == JPG


def test_prepared_copies_are_made_once_and_removed_with_the_photo(client, brand):
    client.post(f"/api/brands/{brand}/images", files=[("files", ("a.png", PNG, "image/png"))])
    first = images.prepared(brand)
    assert len(first) == 1 and first[0].parent.name == "prepared" and first[0].exists()
    mtime = first[0].stat().st_mtime_ns
    assert images.prepared(brand)[0].stat().st_mtime_ns == mtime                  # not rebuilt
    images.delete(brand, first[0].name)
    assert not first[0].exists() and images.prepared(brand) == []


def test_agent_options_allow_big_tool_results():
    from claude_agent_sdk import ClaudeAgentOptions
    assert ClaudeAgentOptions(max_buffer_size=agent.MAX_BUFFER_BYTES).max_buffer_size >= 16 * 1024 * 1024


# ------------------------------------------------------------------ kit completeness (class support, gate, automatic save)

PAGE = """<html><script type="importmap">{"imports":{}}</script><script type="module">
import * as THREE from 'three';
class BoxBatch { add(m) { return this; } build() { return new THREE.Group(); } }
function textMat(t) { return new THREE.MeshBasicMaterial(); }
function makeMats() { return { black: new THREE.MeshStandardMaterial() }; }
function buildWallBay(L, D, M) { const b = new BoxBatch(); const s = "}{ not code"; return b.build(); /* } */ }
function buildCashDesk(L) { return new THREE.Group(); }
function onResize() { (function inner() { function buildNested() {} })(); }
(function iife() { function buildHidden() {} })();
</script></html>"""


def test_class_declarations_are_accepted(brand):
    ok, msg = full.validate_kit_item(brand, "helper", "BoxBatch", "class BoxBatch { add() { return this; } }")
    assert ok, msg
    ok, msg = full.validate_kit_item(brand, "helper", "x", "const a = 1;")
    assert not ok and "class" in msg


def test_scanner_finds_only_top_level_declarations():
    decls = full.top_level_declarations(full.page_script(PAGE))
    assert [(d["name"], d["kind"]) for d in decls] == [("BoxBatch", "class"), ("textMat", "function"), ("makeMats", "function"),
                                                       ("buildWallBay", "function"), ("buildCashDesk", "function"), ("onResize", "function")]
    assert decls[3]["text"].startswith("function buildWallBay") and decls[3]["text"].endswith("}")      # strings and comments with braces do not confuse it


def test_required_pieces_are_builders_and_what_they_use():
    assert [d["name"] for d in full.required_pieces(PAGE)] == ["BoxBatch", "makeMats", "buildWallBay", "buildCashDesk"]    # onResize / textMat are not used by a builder


def test_gap_shrinks_as_pieces_are_saved(brand):
    assert [d["name"] for d in full.kit_gap(brand, PAGE)] == ["BoxBatch", "makeMats", "buildWallBay", "buildCashDesk"]
    db.save_kit_item(brand, "helper", "BoxBatch", "class BoxBatch { build() {} }")
    db.save_kit_item(brand, "fixture", "buildWallBay", GOOD)
    assert [d["name"] for d in full.kit_gap(brand, PAGE)] == ["makeMats", "buildCashDesk"]


def test_save_page_pieces_saves_the_missing_ones_verbatim(brand):
    db.save_kit_item(brand, "fixture", "buildWallBay", GOOD)
    saved, skipped = full.save_page_pieces(brand, PAGE)
    assert saved == ["BoxBatch", "makeMats", "buildCashDesk"] and not skipped
    kit = {k["name"]: k for k in db.get_kit(brand)}
    assert kit["makemats"]["kind"] == "materials" and kit["buildcashdesk"]["kind"] == "fixture" and kit["boxbatch"]["kind"] == "helper"
    assert "function makeMats()" in kit["makemats"]["js"] and kit["buildwallbay"]["version"] == 1       # the saved wall bay is not overwritten
    assert full.kit_gap(brand, PAGE) == []
    assert full.save_page_pieces(brand, PAGE) == ([], [])


def test_auto_saved_piece_names_what_it_needs(brand):
    full.save_page_pieces(brand, PAGE)
    assert "also needs: BoxBatch" in {k["name"]: k for k in db.get_kit(brand)}["buildwallbay"]["js"]


def test_check_page_withholds_ok_until_the_kit_is_complete(brand, tmp_path, monkeypatch):
    import asyncio
    monkeypatch.setattr(full, "check_html", lambda html, extents: (True, "OK: 5 meshes"))
    work = tmp_path / "work"
    work.mkdir()
    (work / "page.html").write_text(PAGE)
    state = {"brand_id": brand, "checks": 0, "ok": False, "kit_saved": 0, "kit_blocked": 0, "kit_missing": [], "profile_saved": False}
    server = full.build_server(work, [0, 0, 1000, 1000], state)
    check = asyncio.run(_call(server, "check_page"))
    assert check.startswith("KIT INCOMPLETE") and "buildWallBay" in check and state["ok"] is True      # the page passed; only the kit is missing
    assert asyncio.run(_call(server, "check_page")).startswith("KIT INCOMPLETE")
    third = asyncio.run(_call(server, "check_page"))
    assert third.startswith("OK") and "WARNING" in third and "buildWallBay" in third                    # no endless loop
    saved = asyncio.run(_call(server, "save_page_pieces"))
    assert "saved 4 piece(s)" in saved and state["kit_saved"] == 4
    assert asyncio.run(_call(server, "check_page")) == "OK: 5 meshes"


async def _call(server, name, args=None):
    """Call one of the server's tools through the SDK's own tool handler (no agent, no model)."""
    from types import SimpleNamespace
    entry = server["instance"]._request_handlers["tools/call"]
    res = await entry.handler(None, SimpleNamespace(name=name, arguments=args or {}))
    return res.content[0].text
