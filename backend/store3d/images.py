"""A brand's reference photos: the library of images the user uploads (the agent never fetches images from the web).

Stored as plain files in <assets>/<brand_id>/library/<8 hex>_<original name>. Full quality and Research brand Read them.
"""
import os
import re
import uuid
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
ASSETS_DIR = Path(os.environ.get("STORE3D_ASSETS_DIR", ROOT / "backend" / "data" / "brand_assets"))
EXTS = {".jpg", ".jpeg", ".png", ".webp", ".gif"}
MAX_PER_BRAND = 12
MAX_BYTES = 8 * 1024 * 1024
ID_RE = re.compile(r"[0-9a-f]{8}_[A-Za-z0-9._-]{1,80}")


class ImageError(ValueError):
    def __init__(self, code, message):
        super().__init__(message)
        self.code = code


def folder(brand_id):
    return ASSETS_DIR / brand_id / "library"


def list_images(brand_id):
    """[{id, name, size}] oldest first."""
    d = folder(brand_id)
    if not d.is_dir():
        return []
    files = sorted((p for p in d.iterdir() if p.is_file() and ID_RE.fullmatch(p.name)), key=lambda p: p.stat().st_mtime)
    return [{"id": p.name, "name": p.name[9:], "size": p.stat().st_size} for p in files]


def paths(brand_id):
    return [folder(brand_id) / i["id"] for i in list_images(brand_id)]


def path_of(brand_id, image_id):
    if not ID_RE.fullmatch(image_id):
        return None
    p = folder(brand_id) / image_id
    return p if p.is_file() else None


def add(brand_id, files):
    """files: [(filename, bytes)]. Validates type, size and the per-brand limit; returns the new ids."""
    files = [(n, b) for n, b in files if n]
    if len(list_images(brand_id)) + len(files) > MAX_PER_BRAND:
        raise ImageError("too_many_images", f"a brand can hold at most {MAX_PER_BRAND} photos; delete some first")
    clean = []
    for name, body in files:
        name = os.path.basename(name)
        ext = os.path.splitext(name)[1].lower()
        if ext not in EXTS:
            raise ImageError("bad_image", f"{name!r} is not a jpg, png, webp or gif image")
        if len(body) > MAX_BYTES:
            raise ImageError("image_too_large", f"{name!r} is larger than {MAX_BYTES // (1024 * 1024)} MB")
        stem = re.sub(r"[^A-Za-z0-9_-]+", "_", os.path.splitext(name)[0]).strip("_")[:50] or "photo"
        clean.append((f"{uuid.uuid4().hex[:8]}_{stem}{ext}", body))
    folder(brand_id).mkdir(parents=True, exist_ok=True)
    for fname, body in clean:
        (folder(brand_id) / fname).write_bytes(body)
    return [n for n, _ in clean]


def delete(brand_id, image_id):
    p = path_of(brand_id, image_id)
    if p is None:
        return False
    p.unlink()
    return True
