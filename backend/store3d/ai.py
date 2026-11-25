"""ALL Claude API calls live here.

design_store(digest) -> the "Design store" result in the v3 shape (dicts keyed by name).

How it works (two stages, because one big reply was unreliable):
  1. GLOBAL call: store type, brand, sub-brands, theme, layer roles, zones, entity fixes.
  2. FIXTURE calls, a few blocks each, in parallel. The reply schema makes every block in the chunk a
     REQUIRED key, so Claude cannot leave a fixture out. (Measured: with one big reply and the list
     "one entry per block", Claude stopped after the first fixture in about half the runs. A schema with all
     blocks required is rejected as too large above ~8 blocks, hence the chunks.)

Wire format vs. v3 shape: the structured-output schema wants fixed-key objects, so some parts of the reply are
lists such as [{"layer": "WALL", "role": "wall"}]. `to_v3()` turns them into the dicts the rest of the pipeline
expects. The reply is only *parsed* here; strict checking of shapes, ranges and materials is validate.py's job.
"""
import json
import os
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import anthropic
from dotenv import load_dotenv

import base64

from .prompts import (ROLES, fixture_blocks, fixtures_message, global_message, review_system_prompt, review_text,
                      system_prompt)

ROOT = Path(__file__).resolve().parents[2]          # repo root (holds .env and logs/)
GLOBAL_MAX_TOKENS = 8000
CHUNK_MAX_TOKENS = 16000
CHUNK_SIZE = 6                                      # blocks per fixture call (the schema limit is about 8)
PARALLEL_CALLS = 6                                  # chunks run at once (each takes ~40 s, mostly schema compile)
TIMEOUT_S = 240.0


class AIError(Exception):
    """Claude could not give a usable design. The pipeline falls back to labelled boxes."""


# --------------------------------------------------------------------------- settings

def load_settings():
    """Read .env once. No globals: callers pass the result around."""
    load_dotenv(ROOT / ".env")
    return {
        "api_key": os.getenv("ANTHROPIC_API_KEY") or None,
        "model": os.getenv("CLAUDE_MODEL") or None,
        "log_path": Path(os.getenv("STORE3D_AI_LOG") or ROOT / "logs" / "ai_calls.jsonl"),
        "self_check": os.getenv("STORE3D_SELF_CHECK", "false").strip().lower() in ("1", "true", "yes"),
        "cache_dir": Path(os.getenv("STORE3D_CACHE_DIR") or ROOT / "backend" / "data"),
    }


def make_client(settings):
    if not settings["api_key"] or not settings["model"]:
        raise AIError("ANTHROPIC_API_KEY and CLAUDE_MODEL must be set in .env")
    # the SDK retries connection errors / 429 / 5xx once; bad replies are retried in call_json()
    return anthropic.Anthropic(api_key=settings["api_key"], timeout=TIMEOUT_S, max_retries=1)


# --------------------------------------------------------------------------- schemas

NUM_OR_RANGE = {"anyOf": [{"type": "number"}, {"type": "array", "items": {"type": "number"}}]}

PART_SCHEMA = {
    "type": "object", "additionalProperties": False,
    "required": ["shape", "material"],
    "properties": {
        "shape": {"type": "string", "enum": ["box", "cylinder", "shelves", "text_panel",
                                             "wedge", "sphere", "ring", "prism"]},
        "material": {"type": "string"},
        "u": NUM_OR_RANGE, "v": NUM_OR_RANGE, "z": NUM_OR_RANGE,
        "r_mm": {"type": "number"}, "step_mm": {"type": "number"},
        "thickness_mm": {"type": "number"}, "low_mm": {"type": "number"},
        "low_side": {"type": "string", "enum": ["front", "back", "left", "right"]},
        "text": {"type": "string"},
        "points": {"type": "array", "items": {"type": "array", "items": {"type": "number"}}},
    },
}

FIXTURE_SCHEMA = {
    "type": "object", "additionalProperties": False,
    "required": ["display_name", "sub_brand", "height_mm", "parts"],
    "properties": {"display_name": {"type": "string"}, "sub_brand": {"type": ["string", "null"]},
                   "height_mm": {"type": "number"},
                   "parts": {"type": "array", "minItems": 1, "items": PART_SCHEMA}}}   # minItems: Claude returned [] for ~5 blocks

STRINGS = {"type": "array", "items": {"type": "string"}}

GLOBAL_SCHEMA = {
    "type": "object", "additionalProperties": False,
    "required": ["store_type", "brand", "sub_brands", "theme", "layer_roles", "zones", "entity_fixes", "assumptions"],
    "properties": {
        "store_type": {"type": "string"},
        "brand": {"type": "object", "additionalProperties": False, "required": ["id", "name", "confidence"],
                  "properties": {"id": {"type": "string"}, "name": {"type": "string"},
                                 "confidence": {"type": "number"}}},
        "sub_brands": STRINGS,
        "theme": {"type": "object", "additionalProperties": False,
                  "required": ["sub_brand_colors", "wall_height_mm", "glass_height_mm",
                               "wall_color", "floor_color", "front_text"],
                  "properties": {
                      "sub_brand_colors": {"type": "array", "items": {
                          "type": "object", "additionalProperties": False, "required": ["sub_brand", "color"],
                          "properties": {"sub_brand": {"type": "string"}, "color": {"type": "string"}}}},
                      "wall_height_mm": {"type": "number"}, "glass_height_mm": {"type": "number"},
                      "wall_color": {"type": "string"}, "floor_color": {"type": "string"},
                      "front_text": {"type": "string"}}},
        "layer_roles": {"type": "array", "items": {
            "type": "object", "additionalProperties": False, "required": ["layer", "role"],
            "properties": {"layer": {"type": "string"}, "role": {"type": "string", "enum": ROLES}}}},
        "zones": {"type": "array", "items": {
            "type": "object", "additionalProperties": False, "required": ["layer", "label", "floor"],
            "properties": {"layer": {"type": "string"}, "label": {"type": "string"},
                           "floor": {"type": "string"}}}},
        "entity_fixes": {"type": "array", "items": {
            "type": "object", "additionalProperties": False, "required": ["id"],
            "properties": {"id": {"type": "string"},
                           "facing": {"type": "string", "enum": ["+x", "-x", "+y", "-y"]},
                           "main_door": {"type": "boolean"}}}},
        "assumptions": STRINGS,
    },
}


def chunk_schema(blocks):
    """Reply schema for one fixture call: every block in `blocks` is a required key."""
    return {
        "type": "object", "additionalProperties": False, "required": ["fixtures", "assumptions"],
        "$defs": {"fixture": FIXTURE_SCHEMA},
        "properties": {
            "fixtures": {"type": "object", "additionalProperties": False, "required": list(blocks),
                         "properties": {b: {"$ref": "#/$defs/fixture"} for b in blocks}},
            "assumptions": STRINGS},
    }


# --------------------------------------------------------------------------- wire -> v3 shape

def to_v3(glob, fixtures, extra_assumptions=()):
    """GLOBAL reply (+ merged fixtures) -> the v3 dicts keyed by name (roadmap 2.1)."""
    theme = glob["theme"]
    return {
        "store_type": glob["store_type"],
        "brand": glob["brand"],
        "sub_brands": glob["sub_brands"],
        "theme": {
            "sub_brand_colors": {c["sub_brand"]: c["color"] for c in theme["sub_brand_colors"]},
            "wall_height_mm": theme["wall_height_mm"],
            "glass_height_mm": theme["glass_height_mm"],
            "materials": {"wall": theme["wall_color"], "floor": theme["floor_color"]},
            "signage": {"front_text": theme["front_text"]},
        },
        "layer_roles": {r["layer"]: r["role"] for r in glob["layer_roles"]},
        "zones": {z["layer"]: {"label": z["label"], "floor": z["floor"]} for z in glob["zones"]},
        "fixtures": fixtures,
        "entity_fixes": glob["entity_fixes"],
        "assumptions": list(dict.fromkeys(list(glob["assumptions"]) + list(extra_assumptions))),   # no duplicates
    }


# --------------------------------------------------------------------------- calls

def log_call(settings, record):
    path = settings["log_path"]
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "a", encoding="utf-8") as f:
        f.write(json.dumps({"time": time.strftime("%Y-%m-%dT%H:%M:%S"), "model": settings["model"], **record}) + "\n")


def call_json(client, settings, user_text, schema, max_tokens, label, what, system=None, effort="medium"):
    """One streamed request returning parsed JSON; one retry on a bad reply. Returns (obj, usage dict)."""
    last = None
    for attempt in (1, 2):
        started = time.time()
        try:
            # Streaming: replies can be long, and streaming avoids HTTP timeouts on big max_tokens.
            # (Prompt caching was tried: no hits, because each call's reply schema differs, so it only added cost.)
            with client.messages.stream(
                model=settings["model"], max_tokens=max_tokens,
                system=system or system_prompt(),
                messages=[{"role": "user", "content": user_text}],
                output_config={"effort": effort, "format": {"type": "json_schema", "schema": schema}},
            ) as stream:
                message = stream.get_final_message()
            u = message.usage
            usage = {"input_tokens": u.input_tokens, "output_tokens": u.output_tokens,
                     "cache_read_tokens": getattr(u, "cache_read_input_tokens", 0) or 0,
                     "cache_write_tokens": getattr(u, "cache_creation_input_tokens", 0) or 0,
                     "seconds": round(time.time() - started, 1)}
            if message.stop_reason == "refusal":
                raise AIError("Claude declined the request")
            if message.stop_reason == "max_tokens":
                raise AIError("reply was cut off (max_tokens)")
            text = "".join(b.text for b in message.content if b.type == "text")
            try:
                obj = json.loads(text)
            except json.JSONDecodeError as err:
                raise AIError(f"reply was not valid JSON: {err}")
            log_call(settings, {"label": label, "call": what, "attempt": attempt, "ok": True, **usage})
            return obj, usage
        except (AIError, anthropic.APIError) as err:
            last = err
            log_call(settings, {"label": label, "call": what, "attempt": attempt, "ok": False,
                                "error": f"{type(err).__name__}: {str(err)[:200]}"})
    raise AIError(f"{what} failed after 2 attempts: {last}")


def design_global(digest, brand_hint=None, guidelines=None, settings=None, client=None, label=""):
    """TASK GLOBAL: returns (design in v3 shape with no fixtures yet, usage). Raises AIError."""
    settings = settings or load_settings()
    client = client or make_client(settings)
    glob, usage = call_json(client, settings, global_message(digest, brand_hint, guidelines),
                            GLOBAL_SCHEMA, GLOBAL_MAX_TOKENS, label, "global")
    return to_v3(glob, {}), usage


def design_fixtures(digest, design, blocks, brand_hint=None, guidelines=None, settings=None, client=None, label=""):
    """TASK FIXTURES for `blocks`, in parallel chunks. `design` is the v3 store-level design (the summary
    every chunk sees). Returns (fixtures dict, assumptions list, missing blocks, usages list).
    A chunk that fails twice is skipped; its blocks are returned as missing."""
    settings = settings or load_settings()
    client = client or make_client(settings)
    chunks = [blocks[i:i + CHUNK_SIZE] for i in range(0, len(blocks), CHUNK_SIZE)]

    def run_chunk(chunk):
        try:
            reply, u = call_json(client, settings, fixtures_message(digest, design, chunk, brand_hint, guidelines),
                                 chunk_schema(chunk), CHUNK_MAX_TOKENS, label, f"fixtures x{len(chunk)}")
            return chunk, reply, u
        except AIError:
            return chunk, None, None

    fixtures, assumptions, missing, usages = {}, [], [], []
    if chunks:
        with ThreadPoolExecutor(PARALLEL_CALLS) as pool:
            for chunk, reply, u in pool.map(run_chunk, chunks):
                if reply is None:
                    missing += chunk
                    continue
                fixtures.update(reply["fixtures"])
                assumptions += reply["assumptions"]
                usages.append(u)
    return fixtures, assumptions, missing, usages


REVIEW_SCHEMA = {
    "type": "object", "additionalProperties": False,
    "required": ["verdict", "problems", "fixture_fixes", "facing_fixes"],
    "properties": {
        "verdict": {"type": "string", "enum": ["ok", "problems"]},
        "problems": {"type": "array", "items": {
            "type": "object", "additionalProperties": False, "required": ["view", "block", "what"],
            "properties": {"view": {"type": "string"}, "block": {"type": ["string", "null"]}, "what": {"type": "string"}}}},
        "fixture_fixes": {"type": "array", "items": {
            "type": "object", "additionalProperties": False,
            "required": ["block", "display_name", "sub_brand", "height_mm", "parts"],
            "properties": {"block": {"type": "string"}, **FIXTURE_SCHEMA["properties"]}}},
        "facing_fixes": {"type": "array", "items": {
            "type": "object", "additionalProperties": False, "required": ["id", "facing"],
            "properties": {"id": {"type": "string"}, "facing": {"type": "string", "enum": ["+x", "-x", "+y", "-y"]}}}},
    },
}


def review_scene(shots, scene, settings=None, client=None, label="", blocked=()):
    """Ask Claude to look at screenshots ({view: PNG bytes}) of the scene and propose fixes.
    Returns (reply dict, usage). Raises AIError."""
    settings = settings or load_settings()
    client = client or make_client(settings)
    content = [{"type": "image", "source": {"type": "base64", "media_type": "image/png",
                                            "data": base64.b64encode(png).decode()}} for png in shots.values()]
    content.append({"type": "text", "text": review_text({**scene, "_views": list(shots)}, blocked)})
    return call_json(client, settings, content, REVIEW_SCHEMA, GLOBAL_MAX_TOKENS, label, "review",
                     system=review_system_prompt(), effort="high")


TOKEN_KEYS = ("input_tokens", "output_tokens", "cache_read_tokens", "cache_write_tokens")


def total_usage(usages, started):
    return {"calls": len(usages), "seconds": round(time.time() - started, 1),
            **{k: sum(u[k] for u in usages) for k in TOKEN_KEYS}}


def design_store(digest, brand_hint=None, guidelines=None, settings=None, client=None, label=""):
    """No-cache version: GLOBAL, then every fixture block. Returns (design in v3 shape, info).
    A fixture chunk that fails twice ends up in info["missing_blocks"]; validate.py boxes those.
    If the GLOBAL call fails, raises AIError."""
    settings = settings or load_settings()
    client = client or make_client(settings)
    started = time.time()
    design, usage = design_global(digest, brand_hint, guidelines, settings, client, label)
    fixtures, assumptions, missing, usages = design_fixtures(digest, design, fixture_blocks(digest), brand_hint,
                                                             guidelines, settings, client, label)
    design["fixtures"] = fixtures
    design["assumptions"] = list(dict.fromkeys(design["assumptions"] + assumptions))
    return design, {**total_usage([usage] + usages, started), "missing_blocks": missing}
