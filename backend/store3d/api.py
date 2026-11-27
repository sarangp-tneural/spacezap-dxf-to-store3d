"""FastAPI router: upload a DXF, get a scene.json.

  GET  /api/health          is the service up, is Claude configured
  POST /api/scene           multipart form -> {"scene": ..., "info": ...}              (waits for the result)
  POST /api/scene/stream    same form -> newline-delimited JSON: progress events, then the result   (for UIs)
  POST /api/rules           a scene.json -> the retail rules report (the same one stored in scene["rules"])
  POST /api/layout[/stream] a scene.json -> the same scene with a proposed better layout (Claude proposes, code checks)

Form fields: file (.dxf, required), brand_hint (text), guidelines (a .txt/.md file), self_check (bool),
regenerate (bool: ignore cached designs).

Errors are JSON {"error": {"code", "message"}} with a status you can act on:
  400 not_a_dxf / bad_guidelines    413 too_large    422 unsupported_units / no_walls
Claude being unavailable is NOT an error: the scene still comes back, with warnings and labelled boxes.
"""
import json
import os
import queue
import threading

from fastapi import APIRouter, Body, File, Form, UploadFile
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import JSONResponse, StreamingResponse

from .ai import AIError, make_client
from .cache import DesignCache
from .config import Config
from .parse import DxfError, load_doc, unit_scale
from .optimize import improve_layout
from .rules import evaluate as evaluate_rules
from .pipeline import dxf_to_scene

DRAWING_TYPES = ("LWPOLYLINE", "POLYLINE", "LINE", "INSERT")
MAX_GUIDELINES_CHARS = 20000
HEARTBEAT_S = 10


def error(status, code, message):
    return JSONResponse(status_code=status, content={"error": {"code": code, "message": message}})


def ndjson(job):
    """Run job(progress) in a thread and stream its progress as newline-delimited JSON, then the result (or an error).
    `job` returns (scene, info). Events: {"type": "progress"|"result"|"error"|"ping", ...}."""
    events = queue.Queue()

    def work():
        try:
            scene, info = job(lambda stage, message: events.put({"type": "progress", "stage": stage, "message": message}))
            events.put({"type": "result", "scene": scene, "info": info})
        except DxfError as err:
            events.put({"type": "error", "code": err.code, "message": str(err)})
        except AIError as err:
            events.put({"type": "error", "code": "ai_unavailable", "message": str(err)})
        except Exception as err:                           # never leave the browser waiting
            events.put({"type": "error", "code": "internal", "message": f"{type(err).__name__}: {err}"})
        finally:
            events.put(None)

    threading.Thread(target=work, daemon=True).start()

    def lines():
        while True:
            try:
                event = events.get(timeout=HEARTBEAT_S)
            except queue.Empty:
                yield json.dumps({"type": "ping"}) + "\n"     # keeps proxies from closing a quiet connection
                continue
            if event is None:
                return
            yield json.dumps(event) + "\n"

    return StreamingResponse(lines(), media_type="application/x-ndjson")


def create_router(config=None, client=None):
    """Build the router. Pass a Config (and, in tests, a fake Claude client); by default settings come from
    Config.from_env(), read on each request so edits to .env apply without a restart."""
    router = APIRouter(prefix="/api")

    def get_config():
        return config or Config.from_env()

    def max_bytes():
        return int(get_config().max_upload_mb * 1024 * 1024)

    def get_client(cfg):
        """The Claude client, or None if there is no key (the pipeline then works from the cache)."""
        if client is not None:
            return client
        try:
            return make_client(cfg)
        except AIError:
            return None

    async def read_inputs(file, guidelines):
        """Validate the upload. Returns (data, name, guidelines_text) or a JSONResponse error."""
        name = os.path.basename(file.filename or "upload.dxf")
        if not name.lower().endswith(".dxf"):
            return error(400, "not_a_dxf", f"{name!r} is not a .dxf file")
        data = await file.read(max_bytes() + 1)
        if len(data) > max_bytes():
            return error(413, "too_large", f"the file is larger than {max_bytes() // (1024 * 1024)} MB")
        try:                                              # cheap checks now (no AI): is it a DXF, are the units usable, is there any drawing
            doc = load_doc(data)
            unit_scale(doc)
            if not any(e.dxftype() in DRAWING_TYPES for e in doc.modelspace()):
                raise DxfError("no walls found: the model has no lines, polylines or blocks to read", "no_walls")
        except DxfError as err:
            return error(422 if err.code != "not_a_dxf" else 400, err.code, str(err))
        text = None
        if guidelines is not None and guidelines.filename:
            raw = await guidelines.read(MAX_GUIDELINES_CHARS * 4 + 1)
            try:
                text = raw.decode("utf-8")
            except UnicodeDecodeError:
                return error(400, "bad_guidelines", "the guidelines must be a plain text file (.txt or .md)")
            text = text[:MAX_GUIDELINES_CHARS]
        return data, name, text

    def run(data, name, brand_hint, guidelines_text, self_check, regenerate, progress=None):
        cfg = get_config()
        return dxf_to_scene(data, name=name, brand_hint=brand_hint or None, guidelines=guidelines_text,
                            config=cfg, client=get_client(cfg), cache=DesignCache(cfg.cache_dir), regenerate=regenerate,
                            self_check=self_check, progress=progress)

    @router.post("/agent/run")
    async def agent_run(file: UploadFile = File(...), brand: str = Form(""), brand_id: str = Form(""), full: bool = Form(False), web: bool = Form(False),
                        restudy: bool = Form(False), preview: UploadFile = File(None)):
        """Generate the 3D page. Reuses the brand's saved fixtures; the agent builds only the missing ones.
        `brand_id` = an existing brand; `brand` = a name (created if new). `full` = full-quality mode (full.py); with it, `web` forces the text web search and `restudy` makes Claude read all photos again. Streams NDJSON: progress..., result {url, summary}.
        `preview` (optional, full mode only) = a PNG/JPEG picture of the same drawing; Claude uses it for facing, door swings, names and as a cross-check (the DXF stays the truth for coordinates)."""
        from . import agent, db, full as full_mode, images
        name = os.path.basename(file.filename or "")
        if not name.lower().endswith(".dxf"):
            return error(400, "not_a_dxf", f"{name!r} is not a .dxf file")
        data = await file.read(max_bytes() + 1)
        if len(data) > max_bytes():
            return error(413, "too_large", "the file is too large")
        try:
            load_doc(data)
        except DxfError as err:
            return error(400, err.code, str(err))
        plan_preview = None
        if preview is not None and preview.filename:
            pbody = await preview.read(images.MAX_BYTES + 1)
            pname = os.path.basename(preview.filename)
            reason = images.check(pname, pbody)
            if reason:
                return error(400, "bad_preview", f"plan preview {pname!r}: {reason}")
            plan_preview = (pname, pbody)
        record = db.get_brand(brand_id) if brand_id else None
        if record is None:
            if not brand.strip():
                return error(400, "no_brand", "choose a brand, or type a new one")
            record = db.create_brand(brand)
        # full = Claude writes the whole page itself (no library)
        events = full_mode.generate(record["id"], data, name, web=web, restudy=restudy, preview=plan_preview) if full else agent.generate(record["id"], data, name)
        return StreamingResponse((json.dumps(e) + "\n" for e in events), media_type="application/x-ndjson")

    @router.get("/agent/{job_id}/store3d.html")
    def agent_result(job_id: str):
        from fastapi.responses import HTMLResponse
        from . import agent, db, viewer_panel
        path = agent.result_path(job_id)
        if path is None or not path.exists():
            return error(404, "not_found", "no such result")
        html = path.read_text(encoding="utf-8")
        job = db.get_job(job_id)
        brand = db.get_brand(job["brand_id"]) if job and job.get("brand_id") else None
        # Full quality pages get the standard control panel here (not stored in the file); other pages are served as they are
        return HTMLResponse(viewer_panel.inject(html, brand["profile"] if brand else None), headers={"Cache-Control": "no-store"})

    @router.get("/brands")
    def brands_list():
        from . import db
        return {"brands": db.list_brands()}

    @router.post("/brands")
    def brands_create(name: str = Body(..., embed=True)):
        """'Other...' in the dropdown: create the brand (or return it if it exists)."""
        from . import db
        try:
            record = db.create_brand(name)
        except ValueError as err:
            return error(400, "bad_brand", str(err))
        return {"id": record["id"], "name": record["name"]}

    @router.get("/brands/{brand_id}/images")
    def images_list(brand_id: str):
        """The brand's reference photos (uploaded by the user)."""
        from . import db, images
        if db.get_brand(brand_id) is None:
            return error(404, "not_found", "no such brand")
        return {"images": [i | {"url": f"/api/brands/{brand_id}/images/{i['id']}"} for i in images.list_images(brand_id)], "max": images.MAX_PER_BRAND}

    @router.post("/brands/{brand_id}/images")
    async def images_add(brand_id: str, files: list[UploadFile] = File(...)):
        from . import db, images
        if db.get_brand(brand_id) is None:
            return error(404, "not_found", "no such brand")
        blobs = [(f.filename or "", await f.read(images.MAX_BYTES + 1)) for f in files]
        added, rejected = images.add(brand_id, blobs)
        problems = [{"name": n, "message": m} for n, m in rejected]
        if not added and problems:                         # nothing could be saved: say why
            return error(400, "bad_image", "; ".join(f"{p['name']}: {p['message']}" for p in problems))
        return {"added": len(added), "rejected": problems}     # the good ones are saved even when some are refused

    @router.get("/brands/{brand_id}/images/{image_id}")
    def images_get(brand_id: str, image_id: str):
        from fastapi.responses import FileResponse
        from . import db, images
        path = images.path_of(brand_id, image_id) if db.get_brand(brand_id) else None
        return FileResponse(path) if path else error(404, "not_found", "no such image")

    @router.delete("/brands/{brand_id}/images/{image_id}")
    def images_delete(brand_id: str, image_id: str):
        from . import db, images
        return {"deleted": images.delete(brand_id, image_id) if db.get_brand(brand_id) else False}

    @router.get("/brands/{brand_id}/library")
    def brand_library(brand_id: str):
        from . import db
        record = db.get_brand(brand_id)
        if record is None:
            return error(404, "not_found", "no such brand")
        fixtures = [{k: v for k, v in f.items() if k != "builder_js"} | {"lines": f["builder_js"].count("\n") + 1}
                    for f in db.get_fixtures(brand_id).values()]
        comps = [{"id": c["id"], "kind": c["kind"], "name": c["name"], "shared": c["brand_id"] is None, "lines": c["js"].count("\n") + 1}
                 for c in db.get_components(brand_id)]
        kit = [{"id": k["id"], "kind": k["kind"], "name": k["name"], "role": k["role"], "block_key": k["block_key"], "version": k["version"],
                "lines": k["js"].count("\n") + 1} for k in db.get_kit(brand_id)]
        return {"brand": {"id": record["id"], "name": record["name"], "profile": record["profile"]}, "fixtures": fixtures, "components": comps, "kit": kit}

    @router.get("/brands/{brand_id}/kit/{item_id}")
    def kit_get(brand_id: str, item_id: int):
        from . import db
        row = db.get_kit_item(brand_id, item_id)
        return row if row else error(404, "not_found", "no such kit item")

    @router.delete("/brands/{brand_id}/kit/{item_id}")
    def kit_delete(brand_id: str, item_id: int):
        from . import db
        return {"deleted": db.delete_kit_item(brand_id, item_id) > 0}

    @router.put("/brands/{brand_id}/name")
    def brand_rename(brand_id: str, body: dict = Body(...)):
        """Rename a brand (display name only; its id, kit, photos and plans are untouched)."""
        from . import db
        if db.get_brand(brand_id) is None:
            return error(404, "not_found", "no such brand")
        try:
            return {"name": db.rename_brand(brand_id, body.get("name", ""))["name"]}
        except ValueError as err:
            return error(400, "bad_name", str(err))

    @router.put("/brands/{brand_id}/profile")
    def profile_put(brand_id: str, profile: dict = Body(...)):
        """Merge validated fields (tagline, notes, palette, sign, sections) into the brand profile. Returns the new profile."""
        from . import db
        if db.get_brand(brand_id) is None:
            return error(404, "not_found", "no such brand")
        try:
            return {"profile": db.merge_profile(brand_id, profile)}
        except ValueError as err:
            return error(400, "bad_profile", str(err))

    @router.get("/brands/{brand_id}/fixtures/{block_key}")
    def brand_fixture(brand_id: str, block_key: str):
        from . import db
        row = db.get_fixtures(brand_id).get(block_key)
        return row if row else error(404, "not_found", "no such fixture")

    @router.delete("/brands/{brand_id}/fixtures/{block_key}")
    def brand_fixture_delete(brand_id: str, block_key: str):
        """Delete a saved fixture; the next run of a plan using that block regenerates it."""
        from . import db
        return {"deleted": db.delete_fixture(brand_id, block_key)}

    @router.get("/components/{component_id}")
    def component_get(component_id: int, brand_id: str = ""):
        from . import db, preview
        row = db.get_component(component_id)
        if not row:
            return error(404, "not_found", "no such component")
        row["previewable"] = row["kind"] != "helper"
        row["used_by"] = preview.used_by(row["brand_id"] or brand_id, row) if row["kind"] == "helper" else []
        return row

    @router.get("/brands/{brand_id}/preview/fixture/{block_key}")
    def preview_fixture(brand_id: str, block_key: str):
        """A small 3D page of one saved fixture, with length / depth sliders."""
        from fastapi.responses import HTMLResponse
        from . import db, preview
        brand, row = db.get_brand(brand_id), db.get_fixtures(brand_id).get(block_key)
        if not brand or not row:
            return error(404, "not_found", "no such fixture")
        return HTMLResponse(preview.fixture_page(brand, row))

    @router.get("/brands/{brand_id}/preview/component/{component_id}")
    def preview_component(brand_id: str, component_id: int):
        """The finishes (materials / floor) or the shopfront of a brand in 3D. Helpers have no picture: see used_by."""
        from fastapi.responses import HTMLResponse
        from . import db, preview
        brand, comp = db.get_brand(brand_id), db.get_component(component_id)
        if not brand or not comp or comp["kind"] == "helper":
            return error(404, "not_found", "nothing to preview")
        return HTMLResponse(preview.component_page(brand, comp))

    @router.delete("/components/{component_id}")
    def component_delete(component_id: int):
        from . import db
        return {"deleted": db.delete_component(component_id)}

    @router.post("/brands/{brand_id}/profile/generate")
    def profile_generate(brand_id: str, web: bool = True, photos: bool = True):
        """Agent studies the brand's photos and/or reads about it on the web (text only) and saves the brand profile. Streams NDJSON."""
        from . import agent, db
        if db.get_brand(brand_id) is None:
            return error(404, "not_found", "no such brand")
        return StreamingResponse((json.dumps(e) + "\n" for e in agent.generate_profile(brand_id, web, photos)), media_type="application/x-ndjson")

    @router.post("/brands/{brand_id}/research")
    def brand_research(brand_id: str):
        """Agent reads about the brand on the web (text only) and studies the brand's saved reference photos, saves its profile + reusable components. Streams NDJSON."""
        from . import agent, db
        if db.get_brand(brand_id) is None:
            return error(404, "not_found", "no such brand")
        return StreamingResponse((json.dumps(e) + "\n" for e in agent.research(brand_id)), media_type="application/x-ndjson")

    @router.get("/brands/{brand_id}/plans")
    def brand_plans(brand_id: str):
        """Saved 3D pages of this brand (one per finished run); open each at /api/agent/{id}/store3d.html."""
        import os as _os
        from . import agent, db
        plans = [p for p in db.list_plans(brand_id) if (agent.result_path(p["id"]) or _os.devnull) and agent.result_path(p["id"]).exists()]
        return {"plans": [p | {"url": f"/api/agent/{p['id']}/store3d.html"} for p in plans]}

    @router.delete("/plans/{job_id}")
    def plan_delete(job_id: str):
        """Delete a saved 3D plan (page and DXF copy). The run's log is kept; the brand's fixtures are untouched."""
        from . import agent
        return {"deleted": agent.delete_plan(job_id)} if agent.result_path(job_id) else error(400, "bad_id", "not a plan id")

    @router.get("/brands/{brand_id}/runs")
    def brand_runs(brand_id: str):
        from . import db
        return {"runs": db.list_runs(brand_id)}

    @router.delete("/jobs/{job_id}/log")
    def job_log_delete(job_id: str):
        """Delete one run's log only; a saved 3D plan made by that run is kept."""
        from . import db
        db.delete_run_log(job_id)
        return {"deleted": True}

    @router.get("/jobs/{job_id}/log")
    def job_log(job_id: str):
        """The saved log of one run: what the agent said, which tools it called with what, and what came back."""
        from . import db
        job = db.get_job(job_id)
        return {"job": job, "events": db.get_events(job_id)} if job else error(404, "not_found", "no such job")

    @router.get("/jobs/{job_id}")
    def job_status(job_id: str):
        from . import db
        job = db.get_job(job_id)
        return job if job else error(404, "not_found", "no such job")

    @router.get("/health")
    def health():
        cfg = get_config()
        return {"status": "ok", "ai_configured": bool(client or cfg.ai_configured), "self_check_default": cfg.self_check}

    @router.post("/rules")
    def check_rules(scene: dict = Body(...)):
        """Check any scene.json against the retail rules (for a scene that was loaded or edited)."""
        try:
            return evaluate_rules(scene)
        except (KeyError, TypeError, ValueError) as err:
            return error(422, "bad_scene", f"not a usable scene.json: {type(err).__name__}: {err}")

    @router.post("/scene")
    async def make_scene(file: UploadFile = File(...), brand_hint: str = Form(""), guidelines: UploadFile = File(None),
                         self_check: bool = Form(False), regenerate: bool = Form(False)):
        inputs = await read_inputs(file, guidelines)
        if isinstance(inputs, JSONResponse):
            return inputs
        data, name, text = inputs
        try:
            scene, info = await run_in_threadpool(run, data, name, brand_hint, text, self_check, regenerate)
        except DxfError as err:
            return error(422, err.code, str(err))
        return {"scene": scene, "info": info}

    @router.post("/scene/stream")
    async def make_scene_stream(file: UploadFile = File(...), brand_hint: str = Form(""), guidelines: UploadFile = File(None),
                                self_check: bool = Form(False), regenerate: bool = Form(False)):
        inputs = await read_inputs(file, guidelines)
        if isinstance(inputs, JSONResponse):
            return inputs
        data, name, text = inputs
        return ndjson(lambda progress: run(data, name, brand_hint, text, self_check, regenerate, progress))

    def improve(scene, progress=None):
        cfg = get_config()
        return improve_layout(scene, cfg, get_client(cfg), progress=progress, label=scene.get("source", {}).get("file", ""))

    @router.post("/layout")
    async def layout(scene: dict = Body(...)):
        """Claude proposes a better layout; code checks every move against the rules. Returns {"scene", "info"}."""
        try:
            better, info = await run_in_threadpool(improve, scene)
        except AIError as err:
            return error(503, "ai_unavailable", str(err))
        except (KeyError, TypeError, ValueError) as err:
            return error(422, "bad_scene", f"not a usable scene.json: {type(err).__name__}: {err}")
        return {"scene": better, "info": info}

    @router.post("/layout/stream")
    async def layout_stream(scene: dict = Body(...)):
        return ndjson(lambda progress: improve(scene, progress))

    return router


try:        # a restart leaves runs stuck as 'queued' / 'running': none can still be going in a fresh process
    from . import db as _db
    _db.cancel_all_unfinished()
except Exception:
    pass
router = create_router()
