"""ALL Claude API calls live here.

design_store(digest) -> the "Design store" reply in the v3 shape (dicts keyed by name).

Wire format vs. v3 shape: the API's structured output wants fixed-key objects, so Claude returns
lists such as [{"block": "X", ...}]. `to_v3()` turns those into the dicts keyed by name that the rest
of the pipeline (validate.py, scene.py) expects. The reply is only *parsed* here; strict checking of
shapes, ranges and materials is validate.py's job.
"""
import json
import os
import time
from pathlib import Path

import anthropic
from dotenv import load_dotenv

from .prompts import ROLES, system_prompt, user_message

ROOT = Path(__file__).resolve().parents[2]          # repo root (holds .env and logs/)
MAX_TOKENS = 32000                                  # a design lists ~30 fixtures, each with parts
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
    }


def make_client(settings):
    if not settings["api_key"] or not settings["model"]:
        raise AIError("ANTHROPIC_API_KEY and CLAUDE_MODEL must be set in .env")
    # the SDK retries connection errors / 429 / 5xx once; we retry bad replies once in design_store()
    return anthropic.Anthropic(api_key=settings["api_key"], timeout=TIMEOUT_S, max_retries=1)


# --------------------------------------------------------------------------- schema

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

DESIGN_SCHEMA = {
    "type": "object", "additionalProperties": False,
    "required": ["store_type", "brand", "sub_brands", "theme", "layer_roles", "zones",
                 "fixtures", "entity_fixes", "assumptions"],
    "properties": {
        "store_type": {"type": "string"},
        "brand": {"type": "object", "additionalProperties": False, "required": ["id", "name", "confidence"],
                  "properties": {"id": {"type": "string"}, "name": {"type": "string"},
                                 "confidence": {"type": "number"}}},
        "sub_brands": {"type": "array", "items": {"type": "string"}},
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
        "fixtures": {"type": "array", "items": {
            "type": "object", "additionalProperties": False,
            "required": ["block", "display_name", "sub_brand", "height_mm", "parts"],
            "properties": {"block": {"type": "string"}, "display_name": {"type": "string"},
                           "sub_brand": {"type": ["string", "null"]}, "height_mm": {"type": "number"},
                           "parts": {"type": "array", "items": PART_SCHEMA}}}},
        "entity_fixes": {"type": "array", "items": {
            "type": "object", "additionalProperties": False, "required": ["id"],
            "properties": {"id": {"type": "string"},
                           "facing": {"type": "string", "enum": ["+x", "-x", "+y", "-y"]},
                           "main_door": {"type": "boolean"}}}},
        "assumptions": {"type": "array", "items": {"type": "string"}},
    },
}


# --------------------------------------------------------------------------- wire -> v3 shape

def to_v3(raw):
    """List-style reply -> the v3 dicts keyed by name (roadmap 2.1)."""
    theme = raw["theme"]
    return {
        "store_type": raw["store_type"],
        "brand": raw["brand"],
        "sub_brands": raw["sub_brands"],
        "theme": {
            "sub_brand_colors": {c["sub_brand"]: c["color"] for c in theme["sub_brand_colors"]},
            "wall_height_mm": theme["wall_height_mm"],
            "glass_height_mm": theme["glass_height_mm"],
            "materials": {"wall": theme["wall_color"], "floor": theme["floor_color"]},
            "signage": {"front_text": theme["front_text"]},
        },
        "layer_roles": {r["layer"]: r["role"] for r in raw["layer_roles"]},
        "zones": {z["layer"]: {"label": z["label"], "floor": z["floor"]} for z in raw["zones"]},
        "fixtures": {f["block"]: {k: f[k] for k in ("display_name", "sub_brand", "height_mm", "parts")}
                     for f in raw["fixtures"]},
        "entity_fixes": raw["entity_fixes"],
        "assumptions": raw["assumptions"],
    }


# --------------------------------------------------------------------------- the call

def log_call(settings, record):
    path = settings["log_path"]
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "a", encoding="utf-8") as f:
        f.write(json.dumps(record) + "\n")


def call_once(client, settings, digest, brand_hint, guidelines):
    """One streamed request. Returns (design dict in wire format, usage info)."""
    started = time.time()
    # Streaming: the reply can be long, and streaming avoids HTTP timeouts on big max_tokens.
    with client.messages.stream(
        model=settings["model"],
        max_tokens=MAX_TOKENS,
        system=system_prompt(),
        messages=[{"role": "user", "content": user_message(digest, brand_hint, guidelines)}],
        output_config={"effort": "medium", "format": {"type": "json_schema", "schema": DESIGN_SCHEMA}},
    ) as stream:
        message = stream.get_final_message()
    info = {"seconds": round(time.time() - started, 1), "stop_reason": message.stop_reason,
            "input_tokens": message.usage.input_tokens, "output_tokens": message.usage.output_tokens}

    if message.stop_reason == "refusal":
        raise AIError("Claude declined the request")
    if message.stop_reason == "max_tokens":
        raise AIError("reply was cut off (max_tokens)")
    text = "".join(b.text for b in message.content if b.type == "text")
    try:
        return json.loads(text), info
    except json.JSONDecodeError as err:
        raise AIError(f"reply was not valid JSON: {err}")


def design_store(digest, brand_hint=None, guidelines=None, settings=None, client=None, label=""):
    """Ask Claude to design the store. Retries once; raises AIError if both attempts fail."""
    settings = settings or load_settings()
    client = client or make_client(settings)
    last_error = None
    for attempt in (1, 2):
        try:
            raw, info = call_once(client, settings, digest, brand_hint, guidelines)
            design = to_v3(raw)               # KeyError here = reply broke the schema
            log_call(settings, {"time": time.strftime("%Y-%m-%dT%H:%M:%S"), "label": label,
                                "model": settings["model"], "attempt": attempt, "ok": True, **info})
            return design, info
        except (AIError, KeyError, TypeError, anthropic.APIError) as err:
            last_error = err
            log_call(settings, {"time": time.strftime("%Y-%m-%dT%H:%M:%S"), "label": label,
                                "model": settings["model"], "attempt": attempt, "ok": False,
                                "error": f"{type(err).__name__}: {err}"})
    raise AIError(f"design failed after 2 attempts: {last_error}")
