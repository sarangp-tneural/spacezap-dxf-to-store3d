"""A brand's reference photos: the library of images the user uploads (the agent never fetches images from the web).

Stored as plain files in <assets>/<brand_id>/library/<8 hex>_<original name>. Full quality and Research brand Read them.
"""
import json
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
STUDIED_FILE = ".studied.json"          # ids of photos the agent has already studied (their look is in the brand profile)


class ImageError(ValueError):
    def __init__(self, code, message):
        super().__init__(message)
        self.code = code


def folder(brand_id):
    return ASSETS_DIR / brand_id / "library"


def real_format(body):
    """'jpg' | 'png' | 'gif' | 'webp' from the file's first bytes, or None (a HEIC / video renamed .jpg, a web page...)."""
    if body[:3] == b"\xff\xd8\xff":
        return "jpg"
    if body[:8] == b"\x89PNG\r\n\x1a\n":
        return "png"
    if body[:6] in (b"GIF87a", b"GIF89a"):
        return "gif"
    if body[:4] == b"RIFF" and body[8:12] == b"WEBP":
        return "webp"
    return None


def _studied(brand_id):
    try:
        return set(json.loads((folder(brand_id) / STUDIED_FILE).read_text()))
    except (OSError, ValueError):
        return set()


def _save_studied(brand_id, ids):
    folder(brand_id).mkdir(parents=True, exist_ok=True)
    (folder(brand_id) / STUDIED_FILE).write_text(json.dumps(sorted(ids)))


def list_images(brand_id):
    """[{id, name, size, studied}] oldest first. `studied` = the agent already read it and saved what it saw in the profile."""
    d = folder(brand_id)
    if not d.is_dir():
        return []
    done = _studied(brand_id)
    files = sorted((p for p in d.iterdir() if p.is_file() and ID_RE.fullmatch(p.name)), key=lambda p: p.stat().st_mtime)
    return [{"id": p.name, "name": p.name[9:], "size": p.stat().st_size, "studied": p.name in done} for p in files]


def mark_studied(brand_id, image_ids):
    _save_studied(brand_id, _studied(brand_id) | set(image_ids))


def clear_studied(brand_id):
    """'Re-study photos': every photo counts as new again."""
    _save_studied(brand_id, set())


def paths(brand_id, only_new=False):
    return [folder(brand_id) / i["id"] for i in list_images(brand_id) if not (only_new and i["studied"])]


def path_of(brand_id, image_id):
    if not ID_RE.fullmatch(image_id):
        return None
    p = folder(brand_id) / image_id
    return p if p.is_file() else None


def check(name, body):
    """The reason a photo is refused, or None when it is fine."""
    if os.path.splitext(name)[1].lower() not in EXTS:
        return "not a jpg, png, webp or gif image"
    if len(body) > MAX_BYTES:
        return f"larger than {MAX_BYTES // (1024 * 1024)} MB"
    if real_format(body) is None:
        return ("not a real image: the file's content is something else, often an iPhone HEIC photo or a video renamed .jpg. "
                "Export it as JPEG and add it again")
    return None


def add(brand_id, files):
    """files: [(filename, bytes)]. Saves every photo that is fine and refuses the others one by one (a bad file never blocks the
    good ones; photos beyond the per-brand limit are refused too). Returns (new ids, [(name, reason)])."""
    room = MAX_PER_BRAND - len(list_images(brand_id))
    added, rejected = [], []
    for name, body in files:
        if not name:
            continue
        name = os.path.basename(name)
        reason = check(name, body)
        if reason is None and len(added) >= room:
            reason = f"the library is full (a brand holds at most {MAX_PER_BRAND} photos); delete some first"
        if reason:
            rejected.append((name, reason))
            continue
        ext = os.path.splitext(name)[1].lower()
        stem = re.sub(r"[^A-Za-z0-9_-]+", "_", os.path.splitext(name)[0]).strip("_")[:50] or "photo"
        fname = f"{uuid.uuid4().hex[:8]}_{stem}{ext}"
        folder(brand_id).mkdir(parents=True, exist_ok=True)
        (folder(brand_id) / fname).write_bytes(body)
        added.append(fname)
    return added, rejected


def delete(brand_id, image_id):
    p = path_of(brand_id, image_id)
    if p is None:
        return False
    p.unlink()
    _save_studied(brand_id, _studied(brand_id) - {image_id})
    return True
