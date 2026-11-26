"""Phase 4 API tests: FastAPI TestClient with a fake Claude. Real DXFs, no network, no cost."""
import io
import json
import sys
from pathlib import Path

import ezdxf
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from store3d.api import create_router  # noqa: E402
from store3d.config import Config  # noqa: E402
from test_cache import FakeClaude  # noqa: E402

V = Path(__file__).resolve().parents[2] / "test_cases" / "vijay2_run-1.dxf"
needs_dxf = pytest.mark.skipif(not V.exists(), reason="test DXFs are not in the repo")


def make_client(tmp_path, fake=None, key=True, max_mb=20):
    config = Config(api_key="k" if key else None, model="m" if key else None, log_path=tmp_path / "ai.jsonl",
                    cache_dir=tmp_path / "cache", max_upload_mb=max_mb)
    app = FastAPI()
    app.include_router(create_router(config, client=fake if key else None))
    return TestClient(app)


def upload(client, path="/api/scene", name="plan.dxf", data=None, **fields):
    data = V.read_bytes() if data is None else data
    return client.post(path, files={"file": (name, data, "application/octet-stream")}, data=fields)


def small_dxf(units=4, walls=True):
    doc = ezdxf.new()
    doc.header["$INSUNITS"] = units
    msp = doc.modelspace()
    if walls:
        for pts in ([(0, 0), (4000, 0), (4000, 150), (0, 150)], [(0, 0), (150, 0), (150, 6000), (0, 6000)]):
            msp.add_lwpolyline(pts, close=True, dxfattribs={"layer": "WALL"})
        msp.add_lwpolyline([(0, 0), (4000, 0), (4000, 6000), (0, 6000)], close=True, dxfattribs={"layer": "Store outline"})
    else:
        msp.add_line((0, 0), (1000, 0))
    out = io.StringIO()
    doc.write(out)
    return out.getvalue().encode()


def test_health(tmp_path):
    body = make_client(tmp_path, FakeClaude()).get("/api/health").json()
    assert body["status"] == "ok" and body["ai_configured"] is True
    assert make_client(tmp_path, key=False).get("/api/health").json()["ai_configured"] is False


@needs_dxf
def test_upload_returns_a_scene(tmp_path):
    r = upload(make_client(tmp_path, FakeClaude()))
    assert r.status_code == 200
    scene = r.json()["scene"]
    assert scene["source"]["file"] == "plan.dxf" and len(scene["items"]) == 59 and scene["brand"]["name"] == "Acme"
    assert r.json()["info"]["calls"] >= 1


@needs_dxf
def test_second_upload_comes_from_the_cache(tmp_path):
    fake = FakeClaude()
    client = make_client(tmp_path, fake)
    upload(client)
    calls = fake.calls
    r = upload(client)
    assert r.status_code == 200 and fake.calls == calls and r.json()["info"]["calls"] == 0


@needs_dxf
def test_brand_hint_and_guidelines_reach_claude(tmp_path):
    fake = FakeClaude()
    client = make_client(tmp_path, fake)
    r = client.post("/api/scene", files={"file": ("plan.dxf", V.read_bytes()), "guidelines": ("g.txt", b"Use deep green.")},
                    data={"brand_hint": "Acme Gold"})
    assert r.status_code == 200
    designs = [t for t in fake.texts if "INVENTORY:" not in t]          # the design calls get hint and guidelines
    assert all("Use deep green." in t and "Acme Gold" in t for t in designs) and designs
    assert all("Acme Gold" in t for t in fake.texts if "INVENTORY:" in t)   # the reading call gets the hint too


def test_not_a_dxf(tmp_path):
    client = make_client(tmp_path, FakeClaude())
    r = upload(client, name="notes.txt", data=b"hello")
    assert r.status_code == 400 and r.json()["error"]["code"] == "not_a_dxf"
    r = upload(client, name="fake.dxf", data=b"this is not a dxf at all")
    assert r.status_code == 400 and r.json()["error"]["code"] == "not_a_dxf"


def test_unsupported_units_and_no_walls(tmp_path):
    client = make_client(tmp_path, FakeClaude())
    r = upload(client, data=small_dxf(units=3))                                 # 3 = miles
    assert r.status_code == 422 and r.json()["error"]["code"] == "unsupported_units"
    r = upload(client, data=small_dxf(walls=False))
    assert r.status_code == 422 and r.json()["error"]["code"] == "no_walls"


def test_too_large(tmp_path):
    r = upload(make_client(tmp_path, FakeClaude(), max_mb=0.001), data=b"x" * 5000)
    assert r.status_code == 413 and r.json()["error"]["code"] == "too_large"


@needs_dxf
def test_binary_guidelines_are_rejected(tmp_path):
    client = make_client(tmp_path, FakeClaude())
    r = client.post("/api/scene", files={"file": ("plan.dxf", V.read_bytes()), "guidelines": ("g.pdf", b"\xff\xfe\x00\x01")})
    assert r.status_code == 400 and r.json()["error"]["code"] == "bad_guidelines"


@needs_dxf
def test_ai_unavailable_still_returns_a_scene_with_warnings(tmp_path):
    r = upload(make_client(tmp_path, key=False))
    assert r.status_code == 200
    scene = r.json()["scene"]
    assert any("AI unavailable" in w for w in scene["warnings"]) and len(scene["items"]) == 59
    assert all(d.get("fallback") for d in scene["fixture_designs"].values())


@needs_dxf
def test_stream_sends_progress_then_the_result(tmp_path):
    r = upload(make_client(tmp_path, FakeClaude()), path="/api/scene/stream")
    assert r.status_code == 200
    events = [json.loads(line) for line in r.text.splitlines()]
    kinds = [e["type"] for e in events]
    assert kinds[-1] == "result" and kinds.count("progress") >= 4 and "error" not in kinds
    assert events[0]["stage"] == "parse" and events[-1]["scene"]["size"] == [11225, 16030]


def test_stream_errors_use_normal_statuses_before_streaming(tmp_path):
    r = upload(make_client(tmp_path, FakeClaude()), path="/api/scene/stream", name="x.txt", data=b"hi")
    assert r.status_code == 400 and r.json()["error"]["code"] == "not_a_dxf"


@needs_dxf
def test_regenerate_and_self_check_flags_are_accepted(tmp_path, monkeypatch):
    from store3d import selfcheck
    from test_selfcheck import PipelineClaude
    monkeypatch.setattr(selfcheck, "take_screenshots", lambda scene, frontend_dir: {"iso": b"png"})
    fake = PipelineClaude()
    client = make_client(tmp_path, fake)
    r = upload(client, self_check="true")
    assert r.status_code == 200 and r.json()["info"]["self_check"]["fixed_blocks"] == ["spinner"]
    before = fake.design.calls
    assert upload(client).json()["info"]["calls"] == 0                           # cached
    r = upload(client, regenerate="true")
    assert r.status_code == 200 and fake.design.calls > before                   # asked Claude again


@needs_dxf
def test_scene_carries_a_rules_report(tmp_path):
    scene = upload(make_client(tmp_path, FakeClaude())).json()["scene"]
    assert scene["rules"]["total"] >= 5 and len(scene["rules"]["rules"]) == 9


@needs_dxf
def test_rules_endpoint_checks_a_scene_and_rejects_nonsense(tmp_path):
    client = make_client(tmp_path, FakeClaude())
    scene = upload(client).json()["scene"]
    report = client.post("/api/rules", json=scene).json()
    assert report["passed"] == scene["rules"]["passed"] and report["total"] == scene["rules"]["total"]
    bad = client.post("/api/rules", json={"hello": "world"})
    assert bad.status_code == 422 and bad.json()["error"]["code"] == "bad_scene"
