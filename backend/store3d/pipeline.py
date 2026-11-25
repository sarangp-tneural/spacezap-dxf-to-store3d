"""Run steps 1-5: DXF -> scene.json. The one function other code needs: dxf_to_scene()."""
import os

from .ai import AIError, design_store
from .digest import build_digest
from .parse import DxfError, build_geometry, parse_dxf
from .scene import build_scene
from .validate import validate_design


def dxf_to_scene(source, name=None, brand_hint=None, guidelines=None, design=None, settings=None, client=None):
    """source: path or bytes. design: a ready-made Claude design (skips the API call, for tests/replays).
    Returns (scene dict, info dict with token counts if Claude was called)."""
    warnings, info = [], {}
    name = name or (os.path.basename(str(source)) if not isinstance(source, (bytes, bytearray)) else "upload.dxf")

    parsed = parse_dxf(source)                                   # step 1
    geo = build_geometry(parsed)                                 # roles guessed from layer names
    digest = build_digest(parsed, geo)                           # step 2

    if design is None:                                           # step 3
        try:
            design, info = design_store(digest, brand_hint, guidelines, settings=settings, client=client, label=name)
        except AIError as err:
            warnings.append(f"AI unavailable, using labelled boxes: {err}")
            design = {}

    clean, validation_warnings = validate_design(design, digest)  # step 4
    warnings += validation_warnings

    try:                                                         # Claude's layer roles may change the geometry
        geo2 = build_geometry(parsed, clean["layer_roles"])
        digest = build_digest(parsed, geo2)
        geo = geo2
    except DxfError as err:
        warnings.append(f"Claude's layer roles gave no usable geometry ({err}); keyword roles kept")

    return build_scene(name, geo, clean, digest, warnings), info  # step 5
