"""The brand library: one SQLite file holding brands, their saved fixtures and reusable components, and the job log.

Why: a fixture (a short three.js function) is written by the agent once and reused for every later plan of the same
brand, so later runs cost no output tokens. Stdlib sqlite3 only; one short-lived connection per call (thread-safe).

  brands      id, name, profile_json (palette, finishes, signage, style notes, reference images)
  fixtures    brand_id + block_key -> builder_js        (the agent's work; unique per brand and DXF block name)
  components  brand_id (NULL = shared by all brands) + kind + name -> js
  jobs        one row per run: status, reused / generated counts, tokens, cost
"""
import json
import os
import re
import sqlite3
import time
import uuid
from contextlib import closing
from pathlib import Path

DB_PATH = Path(os.environ.get("STORE3D_DB", Path(__file__).resolve().parents[1] / "data" / "store3d.db"))
COMPONENT_KINDS = ("helper", "materials", "storefront", "floor")
KIT_KINDS = ("materials", "signage", "shopfront", "fixture", "helper")
HEX = re.compile(r"#[0-9a-fA-F]{6}")

SCHEMA = """
CREATE TABLE IF NOT EXISTS brands (
  id TEXT PRIMARY KEY, name TEXT NOT NULL, profile_json TEXT NOT NULL DEFAULT '{}', created_at REAL NOT NULL);
CREATE TABLE IF NOT EXISTS fixtures (
  brand_id TEXT NOT NULL REFERENCES brands(id) ON DELETE CASCADE, block_key TEXT NOT NULL,
  name TEXT NOT NULL, category TEXT NOT NULL DEFAULT '', dims_json TEXT NOT NULL DEFAULT '{}',
  builder_js TEXT NOT NULL, version INTEGER NOT NULL DEFAULT 1, source TEXT NOT NULL DEFAULT 'agent',
  tokens_out INTEGER NOT NULL DEFAULT 0, created_at REAL NOT NULL, updated_at REAL NOT NULL,
  PRIMARY KEY (brand_id, block_key));
CREATE TABLE IF NOT EXISTS components (
  id INTEGER PRIMARY KEY AUTOINCREMENT, brand_id TEXT REFERENCES brands(id) ON DELETE CASCADE,
  kind TEXT NOT NULL, name TEXT NOT NULL, js TEXT NOT NULL, created_at REAL NOT NULL,
  UNIQUE (brand_id, kind, name));
CREATE TABLE IF NOT EXISTS brand_kit (
  id INTEGER PRIMARY KEY AUTOINCREMENT, brand_id TEXT NOT NULL REFERENCES brands(id) ON DELETE CASCADE,
  kind TEXT NOT NULL, name TEXT NOT NULL, role TEXT NOT NULL DEFAULT '', block_key TEXT NOT NULL DEFAULT '',
  js TEXT NOT NULL, version INTEGER NOT NULL DEFAULT 1, created_at REAL NOT NULL, updated_at REAL NOT NULL,
  UNIQUE (brand_id, kind, name));
CREATE TABLE IF NOT EXISTS job_events (
  id INTEGER PRIMARY KEY AUTOINCREMENT, job_id TEXT NOT NULL, ts REAL NOT NULL, kind TEXT NOT NULL, message TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS job_events_job ON job_events (job_id, id);
CREATE TABLE IF NOT EXISTS jobs (
  id TEXT PRIMARY KEY, brand_id TEXT, mode TEXT NOT NULL DEFAULT 'generate', status TEXT NOT NULL DEFAULT 'queued',
  message TEXT NOT NULL DEFAULT '', reused INTEGER NOT NULL DEFAULT 0, generated INTEGER NOT NULL DEFAULT 0,
  tokens_in INTEGER NOT NULL DEFAULT 0, tokens_out INTEGER NOT NULL DEFAULT 0, cost_usd REAL NOT NULL DEFAULT 0,
  created_at REAL NOT NULL, finished_at REAL);
"""


def slug(text):
    return re.sub(r"[^a-z0-9]+", "_", str(text).lower()).strip("_") or "unknown"


def connect():
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(DB_PATH, timeout=30)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.executescript(SCHEMA)
    if "filename" not in {r[1] for r in conn.execute("PRAGMA table_info(jobs)")}:     # older databases
        conn.execute("ALTER TABLE jobs ADD COLUMN filename TEXT NOT NULL DEFAULT ''")
    if "log_hidden" not in {r[1] for r in conn.execute("PRAGMA table_info(jobs)")}:
        conn.execute("ALTER TABLE jobs ADD COLUMN log_hidden INTEGER NOT NULL DEFAULT 0")
    return conn


def _rows(sql, args=()):
    with closing(connect()) as c:
        return [dict(r) for r in c.execute(sql, args)]


def _run(sql, args=()):
    with closing(connect()) as c, c:
        return c.execute(sql, args).rowcount


# ------------------------------------------------------------------ brands

def list_brands():
    rows = _rows("SELECT b.id, b.name, (SELECT COUNT(*) FROM fixtures f WHERE f.brand_id = b.id) AS fixtures, "
                 "(SELECT COUNT(*) FROM components c WHERE c.brand_id = b.id) AS components "
                 "FROM brands b ORDER BY b.name COLLATE NOCASE")
    return rows


def get_brand(brand_id):
    rows = _rows("SELECT * FROM brands WHERE id = ?", (brand_id,))
    if not rows:
        return None
    row = rows[0]
    row["profile"] = json.loads(row.pop("profile_json") or "{}")
    return row


def create_brand(name):
    """Create the brand if it is new; return it either way (so 'Other' -> typing a known name is harmless)."""
    name = re.sub(r"\s+", " ", str(name)).strip()[:80]
    if not name:
        raise ValueError("a brand needs a name")
    brand_id = slug(name)
    _run("INSERT OR IGNORE INTO brands (id, name, created_at) VALUES (?, ?, ?)", (brand_id, name, time.time()))
    return get_brand(brand_id)


def rename_brand(brand_id, name):
    """Change the display name only. The id (and so the kit, fixtures, photos and plans) stays the same."""
    name = re.sub(r"\s+", " ", str(name)).strip()[:80]
    if not name:
        raise ValueError("a brand needs a name")
    _run("UPDATE brands SET name = ? WHERE id = ?", (name, brand_id))
    return get_brand(brand_id)


def save_profile(brand_id, profile):
    _run("UPDATE brands SET profile_json = ? WHERE id = ?", (json.dumps(profile), brand_id))


def merge_profile(brand_id, new):
    """Validate `new` (a dict) and merge it into the brand's profile (palette / sign merge key by key). Raises ValueError."""
    if not isinstance(new, dict):
        raise ValueError("the profile must be a JSON object")
    clean = dict(new)
    for key, limit in (("tagline", 200), ("notes", 4000)):
        if key in clean:
            if not isinstance(clean[key], str):
                raise ValueError(f"{key} must be text")
            clean[key] = clean[key].strip()
            if len(clean[key]) > limit:       # never cut silently: the agent must shorten it itself
                raise ValueError(f"{key} is {len(clean[key])} characters; the limit is {limit}. Shorten it and save again")
    for key, fields in (("palette", ("accent", "accent2")), ("sign", ("fg", "bg"))):
        if key in clean:
            if not isinstance(clean[key], dict):
                raise ValueError(f"{key} must be an object")
            for f, v in clean[key].items():
                if f not in fields or not isinstance(v, str) or not HEX.fullmatch(v):
                    raise ValueError(f"{key}.{f} must be a hex colour like #a24d61 (allowed: {', '.join(fields)})")
    if "sections" in clean and not isinstance(clean["sections"], dict):
        raise ValueError("sections must be an object")
    old = get_brand(brand_id)["profile"]
    for key in ("palette", "sign"):
        if key in clean:
            clean[key] = {**(old.get(key) or {}), **clean[key]}
    profile = {**old, **clean}
    save_profile(brand_id, profile)
    return profile


def delete_brand(brand_id):
    return _run("DELETE FROM brands WHERE id = ?", (brand_id,))


# ------------------------------------------------------------------ fixtures

def get_fixtures(brand_id):
    """{block_key: row} for one brand."""
    out = {}
    for row in _rows("SELECT * FROM fixtures WHERE brand_id = ?", (brand_id,)):
        row["dims"] = json.loads(row.pop("dims_json") or "{}")
        out[row["block_key"]] = row
    return out


def save_fixture(brand_id, block_key, name, category, dims, builder_js, source="agent", tokens_out=0):
    now = time.time()
    _run("INSERT INTO fixtures (brand_id, block_key, name, category, dims_json, builder_js, source, tokens_out, created_at, updated_at) "
         "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?) "
         "ON CONFLICT (brand_id, block_key) DO UPDATE SET name = excluded.name, category = excluded.category, "
         "dims_json = excluded.dims_json, builder_js = excluded.builder_js, source = excluded.source, "
         "tokens_out = excluded.tokens_out, version = version + 1, updated_at = excluded.updated_at",
         (brand_id, block_key, name, category, json.dumps(dims or {}), builder_js, source, tokens_out, now, now))


def delete_fixture(brand_id, block_key):
    return _run("DELETE FROM fixtures WHERE brand_id = ? AND block_key = ?", (brand_id, block_key))


# ------------------------------------------------------------------ components

def get_components(brand_id):
    """Components that apply to a brand: shared ones, with the brand's own overriding by (kind, name)."""
    merged = {}
    for row in _rows("SELECT * FROM components WHERE brand_id IS NULL OR brand_id = ? ORDER BY brand_id IS NOT NULL, id", (brand_id,)):
        merged[(row["kind"], row["name"])] = row
    return list(merged.values())


def save_component(brand_id, kind, name, js):
    if kind not in COMPONENT_KINDS:
        raise ValueError(f"component kind must be one of {COMPONENT_KINDS}")
    name = slug(name)
    now = time.time()
    with closing(connect()) as c, c:
        # UNIQUE with a NULL brand_id does not de-duplicate in SQLite, so replace by hand
        c.execute("DELETE FROM components WHERE brand_id IS ? AND kind = ? AND name = ?", (brand_id, kind, name))
        c.execute("INSERT INTO components (brand_id, kind, name, js, created_at) VALUES (?, ?, ?, ?, ?)",
                  (brand_id, kind, name, js, now))


def get_component(component_id):
    rows = _rows("SELECT * FROM components WHERE id = ?", (component_id,))
    return rows[0] if rows else None


def delete_component(component_id):
    return _run("DELETE FROM components WHERE id = ?", (component_id,))


# ------------------------------------------------------------------ brand kit (Full quality: standalone three.js pieces)

def save_kit_item(brand_id, kind, name, js, role="", block_key=""):
    """Upsert one kit item for a brand; the version goes up each time it is replaced. Returns the row."""
    if kind not in KIT_KINDS:
        raise ValueError(f"kit kind must be one of {KIT_KINDS}")
    name = slug(name)
    now = time.time()
    with closing(connect()) as c, c:
        row = c.execute("SELECT id, version FROM brand_kit WHERE brand_id = ? AND kind = ? AND name = ?", (brand_id, kind, name)).fetchone()
        if row:
            c.execute("UPDATE brand_kit SET js = ?, role = ?, block_key = ?, version = ?, updated_at = ? WHERE id = ?",
                      (js, role[:80], block_key[:120], row["version"] + 1, now, row["id"]))
        else:
            c.execute("INSERT INTO brand_kit (brand_id, kind, name, role, block_key, js, created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                      (brand_id, kind, name, role[:80], block_key[:120], js, now, now))
    return _rows("SELECT * FROM brand_kit WHERE brand_id = ? AND kind = ? AND name = ?", (brand_id, kind, name))[0]


def get_kit(brand_id):
    return _rows("SELECT * FROM brand_kit WHERE brand_id = ? ORDER BY kind, name", (brand_id,))


def get_kit_item(brand_id, item_id):
    rows = _rows("SELECT * FROM brand_kit WHERE brand_id = ? AND id = ?", (brand_id, item_id))
    return rows[0] if rows else None


def delete_kit_item(brand_id, item_id):
    return _run("DELETE FROM brand_kit WHERE brand_id = ? AND id = ?", (brand_id, item_id))


# ------------------------------------------------------------------ jobs

def new_job_id():
    return uuid.uuid4().hex[:12]


def create_job(job_id, brand_id, mode, filename=""):
    _run("INSERT INTO jobs (id, brand_id, mode, filename, created_at) VALUES (?, ?, ?, ?, ?)",
         (job_id, brand_id, mode, filename, time.time()))


def list_plans(brand_id):
    """Finished 3D pages of a brand, newest first."""
    return _rows("SELECT id, filename, reused, generated, tokens_out, cost_usd, created_at FROM jobs "
                 "WHERE brand_id = ? AND mode = 'generate' AND status = 'done' ORDER BY created_at DESC", (brand_id,))


def cancel_unfinished(job_id):
    """Mark a run cancelled if it never reached a final status (the browser left or the server stopped mid-run)."""
    _run("UPDATE jobs SET status = 'cancelled', finished_at = ? WHERE id = ? AND status IN ('queued', 'running')", (time.time(), job_id))


def cancel_all_unfinished():
    """At start-up: no run can still be going in a new process, so any 'queued' / 'running' row is left over from an interrupted one."""
    _run("UPDATE jobs SET status = 'cancelled', finished_at = ? WHERE status IN ('queued', 'running')", (time.time(),))


def update_job(job_id, **fields):
    if not fields:
        return
    cols = ", ".join(f"{k} = ?" for k in fields)
    _run(f"UPDATE jobs SET {cols} WHERE id = ?", (*fields.values(), job_id))


def get_job(job_id):
    rows = _rows("SELECT * FROM jobs WHERE id = ?", (job_id,))
    return rows[0] if rows else None


# ------------------------------------------------------------------ the agent's log

def add_event(job_id, kind, message):
    """kind: info | text | thinking | tool | result | error"""
    _run("INSERT INTO job_events (job_id, ts, kind, message) VALUES (?, ?, ?, ?)", (job_id, time.time(), kind, message))


def get_events(job_id):
    return _rows("SELECT ts, kind, message FROM job_events WHERE job_id = ? ORDER BY id", (job_id,))


def list_runs(brand_id, limit=50):
    """Every run of a brand (generate and research, finished or not), newest first."""
    return _rows("SELECT id, mode, status, filename, reused, generated, tokens_out, cost_usd, created_at, "
                 "(SELECT COUNT(*) FROM job_events e WHERE e.job_id = jobs.id) AS events FROM jobs "
                 "WHERE brand_id = ? AND log_hidden = 0 ORDER BY created_at DESC LIMIT ?", (brand_id, limit))


def delete_job(job_id):
    """Remove a run, its log and nothing else (the files are removed by agent.delete_plan)."""
    with closing(connect()) as c, c:
        c.execute("DELETE FROM job_events WHERE job_id = ?", (job_id,))
        return c.execute("DELETE FROM jobs WHERE id = ?", (job_id,)).rowcount


def delete_run_log(job_id):
    """Delete a run's log. A run that produced a saved 3D plan keeps its row (the plan lives on) but leaves the runs list."""
    with closing(connect()) as c, c:
        c.execute("DELETE FROM job_events WHERE job_id = ?", (job_id,))
        c.execute("UPDATE jobs SET log_hidden = 1 WHERE id = ? AND mode = 'generate' AND status = 'done'", (job_id,))
        return c.execute("DELETE FROM jobs WHERE id = ? AND NOT (mode = 'generate' AND status = 'done')", (job_id,)).rowcount
