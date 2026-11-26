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
    async def agent_run(file: UploadFile = File(...), brand: str = Form("")):
        """Agent mode: Claude Agent SDK writes the whole 3D page itself. Streams NDJSON progress, then {"type":"result","url"}."""
        from . import agent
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
        job_id = agent.new_job(data)
        gen = agent.run_job(job_id, brand.strip()[:80])
        return StreamingResponse((json.dumps(e) + "\n" for e in gen), media_type="application/x-ndjson")

    @router.get("/agent/{job_id}/store3d.html")
    def agent_result(job_id: str):
        from fastapi.responses import FileResponse
        from . import agent
        path = agent.result_path(job_id)
        if path is None or not path.exists():
            return error(404, "not_found", "no such result")
        return FileResponse(path, media_type="text/html")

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


router = create_router()
