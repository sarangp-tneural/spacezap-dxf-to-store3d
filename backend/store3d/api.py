"""FastAPI router: upload a DXF, get a scene.json.

  GET  /api/health          is the service up, is Claude configured
  POST /api/scene           multipart form -> {"scene": ..., "info": ...}              (waits for the result)
  POST /api/scene/stream    same form -> newline-delimited JSON: progress events, then the result   (for UIs)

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
from functools import lru_cache

from fastapi import APIRouter, File, Form, UploadFile
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import JSONResponse, StreamingResponse

from .ai import load_settings, make_client
from .cache import DesignCache
from .ai import AIError
from .parse import DxfError, build_geometry, parse_dxf
from .pipeline import dxf_to_scene

MAX_GUIDELINES_CHARS = 20000
HEARTBEAT_S = 10


def error(status, code, message):
    return JSONResponse(status_code=status, content={"error": {"code": code, "message": message}})


def create_router(settings=None, client=None, cache_dir=None):
    """Build the router. `settings`/`client`/`cache_dir` can be injected (tests); by default they come from .env."""
    router = APIRouter(prefix="/api")

    @lru_cache(maxsize=1)
    def default_settings():
        return load_settings()

    def get_settings():
        return settings or default_settings()

    def max_bytes():
        return int(float(os.getenv("STORE3D_MAX_UPLOAD_MB", "20")) * 1024 * 1024)

    def get_client(s):
        """The Claude client, or None if there is no key (the pipeline then works from the cache)."""
        if client is not None:
            return client
        try:
            return make_client(s)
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
        try:                                              # cheap checks now, so errors come back as proper statuses
            build_geometry(parse_dxf(data))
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
        s = get_settings()
        cache = DesignCache(cache_dir or s["cache_dir"])
        return dxf_to_scene(data, name=name, brand_hint=brand_hint or None, guidelines=guidelines_text,
                            settings=s, client=get_client(s), cache=cache, regenerate=regenerate,
                            self_check=self_check, progress=progress)

    @router.get("/health")
    def health():
        s = get_settings()
        return {"status": "ok", "ai_configured": bool(client or (s["api_key"] and s["model"])),
                "self_check_default": bool(s.get("self_check"))}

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
        events = queue.Queue()

        def work():
            try:
                scene, info = run(data, name, brand_hint, text, self_check, regenerate,
                                  progress=lambda stage, message: events.put({"type": "progress", "stage": stage, "message": message}))
                events.put({"type": "result", "scene": scene, "info": info})
            except DxfError as err:
                events.put({"type": "error", "code": err.code, "message": str(err)})
            except Exception as err:                       # never leave the browser waiting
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

    return router


router = create_router()
