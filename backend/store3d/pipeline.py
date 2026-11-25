"""Run steps 1-5: DXF -> scene.json. The one function other code needs: dxf_to_scene().

With a DesignCache, Claude is only asked for what the cache does not already know:
  * a plan whose fixture blocks are mostly cached for one brand skips the store-level (GLOBAL) call
  * only blocks without a cached design are sent to Claude
  * nothing at all is sent when everything is cached (zero calls), or when there is no API key (labelled boxes
    for whatever is unknown)
"""
import os
import time

from .ai import AIError, assign_roles, design_fixtures, design_global, make_client, total_usage
from .cache import MIN_COVERAGE, slug  # noqa: F401
from .config import Config
from .digest import build_digest
from .parse import DxfError, build_geometry, parse_dxf
from .prompts import fixture_blocks
from .rules import evaluate as evaluate_rules
from .scene import build_scene
from .screenshot import ScreenshotError
from .selfcheck import self_check as run_self_check
from .validate import validate_design


def design_from_brand_record(record, digest):
    """A store-level design built from the cached brand file (no Claude call)."""
    zones = {z: record["zones"][z] for z in digest["zones"] if z in record.get("zones", {})}
    doors = [row[0] for row in digest["doors"] if row[2] == record.get("main_door_block")]
    return {"store_type": record["store_type"], "brand": record["brand"], "sub_brands": list(record["sub_brands"]),
            "theme": record["theme"], "layer_roles": {l: record["layer_roles"][l] for l in digest["layers"]
                                                      if l in record["layer_roles"]},
            "zones": zones, "fixtures": {}, "assumptions": [],
            "entity_fixes": [{"id": doors[0], "main_door": True}] if doors else []}


def merge_cached_theme(design, record):
    """A known brand keeps its cached look; sub-brands new to the cache keep the colours Claude just chose."""
    theme = dict(record["theme"])
    colors = dict(design["theme"]["sub_brand_colors"])
    colors.update(record["theme"]["sub_brand_colors"])
    theme["sub_brand_colors"] = colors
    theme["signage"] = design["theme"]["signage"]                 # the sign text belongs to this store
    design["theme"] = theme
    design["sub_brands"] = list(dict.fromkeys(record["sub_brands"] + design["sub_brands"]))
    return design


def design_with_cache(digest, cache, brand_hint, guidelines, config, client, regenerate, label, say=lambda s, m: None):
    """Returns (design v3 shape, info, brand_id, new_blocks, global_new, notes).
    new_blocks = blocks Claude designed now (to be cached); global_new = the store-level design came from Claude."""
    started = time.time()
    usages, notes = [], []
    blocks = fixture_blocks(digest)
    sizes = {b: digest["blocks"][b]["size"] for b in blocks}

    # 1. the store-level design: from the cache if we recognise the brand, else ask Claude
    design, brand_id, global_new = None, None, False
    if cache and not regenerate:
        known, coverage, layers_known = cache.find_brand(sizes, digest["layers"])
        record = cache.get_brand(known) if known else None
        if record and layers_known:
            design, brand_id = design_from_brand_record(record, digest), known
    if design is None:
        try:
            if client is None:
                raise AIError("no API client")
            say("design", "Asking Claude about the brand, theme and layers")
            design, usage = design_global(digest, brand_hint, guidelines, config, client, label)
            usages.append(usage)
            global_new = True
            brand_id = slug(design["brand"]["id"])
            record = cache.get_brand(brand_id) if cache else None
            if record and (not regenerate or record.get("locked")):
                design = merge_cached_theme(design, record)
        except AIError as err:
            notes.append(f"AI unavailable for the store-level design: {err}")
            known, coverage, _ = cache.find_brand(sizes, digest["layers"]) if cache else (None, 0, False)
            record = cache.get_brand(known) if known else None
            if record:                                              # still use what the cache knows
                design, brand_id = design_from_brand_record(record, digest), known
            else:
                return {}, {"calls": 0, "seconds": 0, "missing_blocks": blocks, "cached_blocks": []}, None, [], False, notes

    # 2. fixtures: cached ones are reused; locked ones always; everything else goes to Claude
    fixtures, cached_blocks = {}, []
    for b in blocks:
        hit = cache.get_fixture(brand_id, b, sizes[b]) if cache else None
        if hit and (not regenerate or cache.is_locked(brand_id, b)):
            fixtures[b] = hit
            cached_blocks.append(b)
    needed = [b for b in blocks if b not in fixtures]
    say("design", f"{len(cached_blocks)} fixture designs from the cache; designing {len(needed)} new" if needed
        else f"All {len(blocks)} fixture designs came from the cache")
    new_fixtures, assumptions, missing = {}, [], []
    if needed and client is None:
        missing = needed
    elif needed:
        try:
            new_fixtures, assumptions, missing, fixture_usages = design_fixtures(
                digest, design, needed, brand_hint, guidelines, config, client, label)
            usages += fixture_usages
        except AIError as err:
            notes.append(f"AI unavailable for fixture designs: {err}")
            missing = needed
    fixtures.update(new_fixtures)

    # cached designs made before roles existed: one small call labels them (and the cache keeps the answer)
    lacking = [b for b, f in fixtures.items() if not f.get("role")]
    if lacking and client is not None:
        say("design", f"Labelling {len(lacking)} fixture roles for the layout rules")
        try:
            info_for = [{"block": b, "display_name": fixtures[b]["display_name"], "height_mm": fixtures[b]["height_mm"],
                         "size_mm": digest["blocks"][b]["size"], "layers": digest["blocks"][b]["layers"],
                         "sub_brand": fixtures[b]["sub_brand"]} for b in lacking]
            roles, usage = assign_roles(info_for, config, client, label)
            usages.append(usage)
            for b, role in roles.items():
                if b in fixtures:
                    fixtures[b]["role"] = role
                    if cache and brand_id:
                        cache.set_missing_role(brand_id, b, role)
        except AIError as err:
            notes.append(f"could not label fixture roles: {err}")
    design["fixtures"] = fixtures
    design["assumptions"] = list(dict.fromkeys(design["assumptions"] + assumptions))
    info = {**total_usage(usages, started), "missing_blocks": missing, "cached_blocks": cached_blocks}
    return design, info, brand_id, list(new_fixtures), global_new, notes


def dxf_to_scene(source, name=None, brand_hint=None, guidelines=None, design=None, config=None, client=None,
                 cache=None, regenerate=False, self_check=None, progress=None):
    """source: path or bytes. design: a ready-made Claude design (skips Claude and the cache, for tests/replays).
    cache: a DesignCache, or None for no caching. regenerate: ignore cached designs (locked ones are kept).
    self_check: screenshot the result and let Claude fix visible problems (default: STORE3D_SELF_CHECK in .env).
    progress: optional callable(stage, message) told what the pipeline is doing (for a progress bar).
    Returns (scene dict, info dict: Claude calls/tokens, which blocks came from the cache)."""
    say = progress or (lambda stage, message: None)
    warnings, info, brand_id, new_blocks, global_new = [], {}, None, [], False
    design_given = design is not None
    ai_error = None
    name = name or (os.path.basename(str(source)) if not isinstance(source, (bytes, bytearray)) else "upload.dxf")

    say("parse", "Reading the DXF")
    parsed = parse_dxf(source)                                   # step 1
    geo = build_geometry(parsed)                                 # roles guessed from layer names
    digest = build_digest(parsed, geo)                           # step 2

    say("design", "Working out what is in the plan")
    if design is None:                                           # step 3 (with the design cache)
        config = config or Config.from_env()
        try:
            client = client or make_client(config)
        except AIError as err:                                   # no API key: the cache can still answer
            client, ai_error = None, err
        if client is None and cache is None:
            design = {}
        else:
            design, info, brand_id, new_blocks, global_new, notes = design_with_cache(
                digest, cache, brand_hint, guidelines, config, client, regenerate, name, say)
            warnings += notes
            if ai_error and (info["missing_blocks"] or notes):    # only worth saying if the AI was actually needed
                warnings.insert(0, f"AI unavailable: {ai_error}")

    say("validate", "Checking the design")
    clean, validation_warnings = validate_design(design, digest)  # step 4
    warnings += validation_warnings

    if cache and brand_id:                                       # remember what Claude just designed
        sizes = {b: digest["blocks"][b]["size"] for b in digest["blocks"]}
        for b in new_blocks:
            cache.put_fixture(brand_id, b, clean["fixtures"][b], sizes[b], config.model if config else "",
                              force=regenerate)
        if global_new:
            door_block = {row[0]: row[2] for row in digest["doors"]}
            main = next((door_block[f["id"]] for f in clean["entity_fixes"] if f.get("main_door") and f["id"] in door_block), None)
            cache.put_brand(brand_id, {"brand": clean["brand"], "store_type": clean["store_type"],
                                       "sub_brands": clean["sub_brands"], "theme": clean["theme"],
                                       "layer_roles": clean["layer_roles"], "zones": clean["zones"],
                                       "main_door_block": main}, force=regenerate)

    try:                                                         # Claude's layer roles may change the geometry
        geo2 = build_geometry(parsed, clean["layer_roles"])
        digest = build_digest(parsed, geo2)
        geo = geo2
    except DxfError as err:
        warnings.append(f"layer roles gave no usable geometry ({err}); keyword roles kept")

    say("scene", "Building the 3D scene")
    scene = build_scene(name, geo, clean, digest, warnings)       # step 5

    wanted = config.self_check if self_check is None and config else bool(self_check)
    if wanted and client is not None and design_given is False:   # step 7 (optional)
        try:
            say("selfcheck", "Reviewing screenshots of the store (self-check)")
            report = run_self_check(scene, config, client, locked=lambda b: bool(cache and brand_id and cache.is_locked(brand_id, b)),
                                    label=name)
            info["self_check"] = report
            if cache and brand_id:                                # improved designs replace the cached ones
                sizes = {b: digest["blocks"][b]["size"] for b in digest["blocks"]}
                for b in report["fixed_blocks"]:
                    cache.put_fixture(brand_id, b, scene["fixture_designs"][b], sizes[b], config.model, force=True)
        except (ScreenshotError, AIError) as err:
            scene["warnings"].append(f"self-check skipped: {err}")
    scene["rules"] = evaluate_rules(scene)                          # Phase 6: retail rules, after all changes are in
    return scene, info
