"""Run steps 1-5: DXF -> scene.json. The one function other code needs: dxf_to_scene().

With a DesignCache, Claude is only asked for what the cache does not already know:
  * a plan whose fixture blocks are mostly cached for one brand skips the store-level (GLOBAL) call
  * only blocks without a cached design are sent to Claude
  * nothing at all is sent when everything is cached (zero calls), or when there is no API key (labelled boxes
    for whatever is unknown)
"""
import os
import time

from .ai import (AIError, assign_roles, design_fixtures, design_global, interpret_plan, make_client, propose_programme,
                 total_usage)
from .cache import MIN_COVERAGE, slug  # noqa: F401
from .config import Config
from .digest import build_digest
from .interpret import check_geometry, keyword_interpretation
from .inventory import build_inventory, fingerprint
from .parse import DxfError, build_geometry, load_doc, parse_dxf
from .programme import place_programme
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


def programme_brief(geo, digest, facts):
    """What Claude needs to propose a layout for an empty store: size, doors, rooms, brand. No drawing detail."""
    w, d = geo["size"]
    return {"size_mm": geo["size"], "floor_area_sqm": round(w * d / 1e6, 1), "outline": digest["outline"],
            "front_side": digest["front_side"], "doors": [x["b"] for x in geo["doors"]],
            "columns": [x["b"] for x in geo["columns"]], "brand": facts.get("brand"), "store_type": facts.get("store_type"),
            "stated_area_sqm": facts.get("stated_area_sqm"), "rooms_named_in_drawing": facts.get("rooms"),
            "texts": digest["sheet_texts"][:25]}


MIN_FIXTURES = 6                   # fewer than this read from the drawing: treat the plan as having none (junk blocks, a stray symbol)
MAX_REREADS = 2                    # second looks Claude gets when code finds the reading implausible


def read_drawing(source, cache, client, config, brand_hint, regenerate, label, say):
    """Understand the drawing before using it: inventory -> Claude says how to read it -> code reads it -> code checks
    the result and, if it looks wrong, Claude gets the problems and reads again. Falls back to layer-name keywords
    when there is no AI. Returns (parsed, geo, interp, usages, notes). Raises DxfError only if nothing drawable exists."""
    usages, notes = [], []
    doc = load_doc(source)
    inventory = build_inventory(doc)
    fp = fingerprint(inventory)
    interp = cache.get_interpretation(fp) if cache and not regenerate else None
    from_cache = interp is not None
    if interp is None and client is not None:
        say("interpret", "Asking Claude how to read the drawing")
        try:
            interp, usage = interpret_plan(inventory, brand_hint=brand_hint, config=config, client=client, label=label)
            usages.append(usage)
        except AIError as err:
            notes.append(f"could not ask Claude how to read the drawing: {err}")
    interp = interp or keyword_interpretation(inventory)

    last_error, geo, parsed = None, None, None
    for attempt in range(MAX_REREADS + 1):
        try:
            parsed = parse_dxf(doc, interp)
            geo, last_error = build_geometry(parsed, None, interp), None
            problems = check_geometry(geo, interp)
        except DxfError as err:
            geo, last_error, problems = None, err, [str(err)]
        if not problems or client is None or attempt == MAX_REREADS:
            break
        say("interpret", "Something looks wrong with the reading; asking Claude to look again")
        try:
            interp, usage = interpret_plan(inventory, problems, interp, brand_hint, config, client, label)
            usages.append(usage)
            from_cache = False
        except AIError as err:
            notes.append(f"second reading failed: {err}")
            break
    if geo is None:
        raise last_error
    stated = (interp.get("facts") or {}).get("stated_area_sqm")
    measured = geo["size"][0] * geo["size"][1] / 1e6
    if stated and not 0.75 <= measured / stated <= 1.25 and not problems:     # the outline is a bounding box: only a rough check
        notes.append(f"the drawing states about {stated:g} m2 but the store outline measures about {measured:.0f} m2")
    if problems:
        notes.append("the drawing may be misread: " + "; ".join(problems))
    elif cache and interp["source"] == "claude" and not from_cache:
        cache.put_interpretation(fp, interp)
    return parsed, geo, interp, usages, notes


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
    config = config or Config.from_env()
    read_client, read_error = client, None
    if read_client is None and design is None:
        try:
            read_client = make_client(config)
        except AIError as err:
            read_error = err
    read_usages = []
    if design is None:                                           # step 1: understand and read the drawing
        parsed, geo, interp, read_usages, read_notes = read_drawing(source, cache, read_client, config, brand_hint,
                                                                    regenerate, name, say)
        warnings += read_notes
    else:                                                        # a ready-made design (tests / replays): keyword reading
        parsed = parse_dxf(source)
        interp = None
        geo = build_geometry(parsed)
    facts = (interp or {}).get("facts") or {}
    brand_hint = brand_hint or facts.get("brand") or None
    digest = build_digest(parsed, geo)                           # step 2
    if digest["front_side"] is None and facts.get("front_side") in ("-y", "+y", "-x", "+x"):
        digest["front_side"] = facts["front_side"]

    programme = None
    if design is None and len(geo["items"]) < MIN_FIXTURES:       # an empty survey (or fixtures we cannot read): Claude proposes, code places
        if read_client is None:
            warnings.append("this plan has no fixtures, so only the walls are shown (no AI key to propose a layout)")
        else:
            say("programme", "The plan has no fixtures: asking Claude what a store like this holds")
            try:
                reply, usage = propose_programme(programme_brief(geo, digest, facts), guidelines, config, read_client, name)
                read_usages.append(usage)
                items, unplaced = place_programme(geo, reply["fixtures"], digest["front_side"])
                geo["items"] = items
                asked = sum(max(1, f["count"]) for f in reply["fixtures"])
                programme = {"proposed": True, "requested": asked, "placed": len(items), "unplaced": unplaced,
                             "note": reply["note"]}
                digest = build_digest(parsed, geo)
                if digest["front_side"] is None and facts.get("front_side") in ("-y", "+y", "-x", "+x"):
                    digest["front_side"] = facts["front_side"]
            except AIError as err:
                warnings.append(f"no fixtures in the plan and Claude could not propose a layout: {err}")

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

    if read_usages:                                              # the reading calls count towards the totals
        for key in ("input_tokens", "output_tokens", "cache_read_tokens", "cache_write_tokens"):
            info[key] = info.get(key, 0) + sum(u[key] for u in read_usages)
        info["calls"] = info.get("calls", 0) + len(read_usages)
        info["seconds"] = round(info.get("seconds", 0) + sum(u["seconds"] for u in read_usages), 1)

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
        geo2 = build_geometry(parsed, None if interp and interp["source"] == "claude" else clean["layer_roles"], interp)
        digest = build_digest(parsed, geo2)
        if programme:                                            # proposed fixtures are not in the drawing: keep them
            geo2["items"] = geo["items"]
        geo = geo2
    except DxfError as err:
        warnings.append(f"layer roles gave no usable geometry ({err}); keyword roles kept")

    say("scene", "Building the 3D scene")
    scene = build_scene(name, geo, clean, digest, warnings)       # step 5
    if programme:
        scene["programme"] = programme
        scene["assumptions"].append(f"The drawing has no fixtures: Claude proposed {programme['placed']} fixtures "
                                    f"({programme['note']}) and code placed them. This is a suggestion, not the real layout.")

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
