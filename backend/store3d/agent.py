"""Agent mode on top of the brand library.

A run = code reads the DXF (extract.py) -> looks up the brand's saved fixtures in the database -> the Claude Agent
SDK agent writes ONLY the missing fixture builders (checked, then saved) -> code assembles the page from the fixed
template (assemble.py). When nothing is missing the agent is not called at all: zero tokens.

"Research brand" runs the agent without a DXF: it studies the brand's real stores on the web and saves the brand
profile (palette, signage) plus reusable components (materials, storefront, floor, helper functions) that every later
fixture of that brand builds on.

Needs ANTHROPIC_API_KEY (or a logged-in Claude Code) for the agent. Roughly: a first run of a new brand writes each
fixture once; later plans of that brand cost nothing.
"""
import asyncio
import json
import os
import queue
import re
import threading
import time
import urllib.request
from pathlib import Path

try:                                   # the SDK reads ANTHROPIC_API_KEY from the environment
    from dotenv import load_dotenv
    load_dotenv(Path(__file__).resolve().parents[2] / ".env")
except ImportError:
    pass

from . import db
from .assemble import render_page
from .extract import extract
from .fixture_check import check_fixture, syntax_ok
from . import reading

MODEL = os.environ.get("AGENT_MODEL", "claude-opus-5-5")
MAX_TURNS = int(os.environ.get("AGENT_MAX_TURNS", "80"))
MAX_BUDGET_USD = float(os.environ.get("AGENT_MAX_BUDGET_USD", "4"))
ROOT = Path(__file__).resolve().parents[2]
JOBS_DIR = Path(os.environ.get("STORE3D_JOBS_DIR", ROOT / "jobs"))
ASSETS_DIR = Path(os.environ.get("STORE3D_ASSETS_DIR", ROOT / "backend" / "data" / "brand_assets"))
SERVER = "lib"

SYSTEM = """You build the 3D shop-fit library for a retail brand. A page template already draws the store shell, lights,
walls, glass and camera from a DXF; you only write what is specific to the brand: fixture builders (and, when asked,
shared components). Everything you save is stored in a database and reused for every later plan of that brand, so write
each piece once, make it parametric, and keep the code short (it costs output tokens).

FIXTURE BUILDER: one JS function expression, `function build(f) { ... }`, run at module scope with three.js (THREE) and
these helpers (units are METRES, y is up):
  frame(f) -> {g, L, D}   g = Group at the fixture's centre; local +x runs along its length L, local +z points to the
                          customer (front), -z is the back, D = depth. Always build inside L x D. f has f.bb (mm),
                          f.layer, f.label, f.rot.
  box(parent,w,h,d,material,x,y,z,shadow=true)  cyl(parent,rTop,rBottom,h,material,x,y,z,seg=24)  (y = centre height)
  archShape(w,h) / archFrame(w,h,thickness) -> THREE.Shape (use with ShapeGeometry / ExtrudeGeometry)
  mat.{white,oak,marble,gold,silver,glass,mirror,led,steel,dark,wall,partition,bust,storefront}  accent(hex) glow(hex)
  velvet(hex) secColor(f) (the colour of the section the fixture sits in)  logoTex(text,fg,bg,w,h)  canvasTex  rnd(seed)
  prop(kind,g,x,y,z,ry)  kind: ring|bangle|bust|chain  (tiny instanced display props, cheap; use them for merchandise)
  addLabel(f,g,y)  one label above every fixture (y = label height)    spinners.push(group)  slow rotation
Rules: size from L and D (a block can be placed at different lengths); heights are the real-world shop-fit height of
that kind of fixture; never hardcode positions in plan coordinates; no network, images or DOM except canvasTex; at most
~40 lines; call addLabel last; reuse the brand's saved helper components (see get_job_summary) instead of repeating code.
Example:
function build(f){ const {g,L,D}=frame(f); box(g,L,0.1,D,mat.dark,0,0.05,0); box(g,L,0.8,D,mat.white,0,0.5,0);
  box(g,L,0.03,D+0.02,mat.marble,0,0.915,0); addLabel(f,g,1.2); }
save_fixture runs your code on a real placement and rejects it with numbers if it throws or leaves the footprint; read the
message, fix, and save again. Do not use Bash or screenshots; there is nothing to verify beyond those messages.

COMPONENTS (save_component): kind `helper` = module-scope function declarations fixtures can call (e.g. function
wallBayCore(g,L,D,H,colour){...}); `materials` = `function(ctx){...}` that recolours/replaces entries of ctx.mat (runs
first; ctx has THREE, mat, canvasTex, rnd, accent, glow, DATA ...); `floor` = `function(ctx){ return material }`;
`storefront` = `function(ctx, arch){...}` that draws the whole shopfront (arch = {glass:[[x0,y0,x1,y1]mm], mainDoor,
brand}; plan x,y mm -> three (x/1000, -y/1000)), returning {fascia, sign} meshes or nothing. Brand name: ctx.DATA.brand.name.

Search the web only for what you need (the brand's real store look: palette, materials, fixture shapes, signage) and stop
as soon as you can make confident choices: 2-4 searches. Keep replies short; the work is the saved code."""


def new_job(dxf_bytes):
    job_id = db.new_job_id()
    folder = JOBS_DIR / job_id
    (folder / "output").mkdir(parents=True)
    (folder / "store.dxf").write_bytes(dxf_bytes)
    return job_id


def result_path(job_id):
    if not re.fullmatch(r"[0-9a-f]{12}", job_id):
        return None
    return JOBS_DIR / job_id / "output" / "store3d.html"


def delete_plan(job_id):
    """Delete a saved plan: its database row, log and the job folder (DXF + page). Returns True if it existed."""
    import shutil
    if not re.fullmatch(r"[0-9a-f]{12}", job_id):
        return False
    existed = db.delete_job(job_id) > 0
    folder = JOBS_DIR / job_id
    if folder.is_dir():
        shutil.rmtree(folder, ignore_errors=True)
        existed = True
    return existed


def _text(msg):
    return {"content": [{"type": "text", "text": msg}]}


def _clip(text, n):
    text = str(text).strip()
    return text if len(text) <= n else text[:n] + f"… (+{len(text) - n} chars)"


def _events(msg):
    """Everything worth showing from one SDK message: [(kind, text)]. kinds: text | thinking | tool | result."""
    from claude_agent_sdk import AssistantMessage, UserMessage
    out = []
    blocks = msg.content if isinstance(msg, (AssistantMessage, UserMessage)) and not isinstance(msg.content, str) else []
    for block in blocks:
        name = type(block).__name__
        if name == "TextBlock" and block.text.strip():
            out.append(("text", _clip(block.text, 1500)))
        elif name == "ThinkingBlock" and getattr(block, "thinking", "").strip():
            out.append(("thinking", _clip(block.thinking, 1200)))
        elif name == "ToolUseBlock":
            inp = getattr(block, "input", {}) or {}
            tool = block.name.replace(f"mcp__{SERVER}__", "")
            if "js" in inp:                         # a fixture / component: show its code
                out.append(("tool", f"{tool}: {inp.get('block_key') or inp.get('name') or ''}\n{_clip(inp['js'], 2500)}"))
            else:
                out.append(("tool", f"{tool}: {_clip(json.dumps(inp, ensure_ascii=False), 500)}"))
        elif name == "ToolResultBlock":
            content = block.content
            if isinstance(content, list):
                content = " ".join(c.get("text", "") for c in content if isinstance(c, dict))
            out.append(("result", _clip(content or "", 700)))
    return out


def recorder(job_id, emit):
    """An emit() that also saves every progress event to the database (the agent's log), so it can be read later."""
    def record(event):
        if event.get("type") == "progress":
            db.add_event(job_id, event.get("kind", "info"), event["message"])
        elif event.get("type") == "error":
            db.add_event(job_id, "error", event["message"])
        emit(event)
    return record


class Library:
    """The tools the agent calls (and the state they share for one run)."""

    def __init__(self, brand_id, blocks=None, samples=None, emit=lambda e: None):
        self.brand_id, self.blocks, self.samples, self.emit = brand_id, blocks or {}, samples or {}, emit
        self.saved_fixtures, self.saved_components = [], []

    def helpers_js(self):
        return "\n".join(c["js"] for c in db.get_components(self.brand_id) if c["kind"] == "helper")

    def summary(self):
        brand = db.get_brand(self.brand_id)
        have = db.get_fixtures(self.brand_id)
        lines = [f"Brand: {brand['name']}", "Profile: " + (json.dumps(brand["profile"]) if brand["profile"] else "(empty: not researched yet)")]
        comps = [f"{c['kind']}:{c['name']}" for c in db.get_components(self.brand_id)]
        lines.append("Saved components: " + (", ".join(comps) or "none"))
        lines.append("Saved fixtures: " + (", ".join(f"{k} ({v['name']})" for k, v in have.items()) or "none"))
        if self.blocks:
            lines.append("MISSING blocks to build (block | count | unrotated size mm | layers | how many stand against a wall):")
            for k, v in self.blocks.items():
                lines.append(f"  {k} | {v['count']} | {v['size'][0]} x {v['size'][1]} | {', '.join(v['layers'])} | {v['against_wall']}")
        return "\n".join(lines)

    def save_fixture(self, block_key, name, category, js):
        sample = self.samples.get(block_key) or {"block": block_key, "layer": "x", "bb": [0, 0, 2400, 500], "face": "-y"}
        ok, msg = check_fixture(js, sample, self.helpers_js())
        if not ok:
            return False, msg
        db.save_fixture(self.brand_id, block_key, name.strip()[:60] or block_key, category.strip()[:30], {"sample_bb": sample["bb"], "face": sample.get("face")}, js.strip(),
                        tokens_out=len(js) // 4)
        self.saved_fixtures.append(block_key)
        return True, msg

    def save_component(self, kind, name, js):
        try:
            ok, msg = syntax_ok(js)
            if not ok:
                return False, msg
            db.save_component(self.brand_id, kind, name, js.strip())
        except ValueError as err:
            return False, str(err)
        self.saved_components.append(f"{kind}:{name}")
        return True, "saved"

    def download_image(self, url):
        if not re.match(r"https?://", url):
            return False, "only http(s) urls"
        folder = ASSETS_DIR / self.brand_id
        folder.mkdir(parents=True, exist_ok=True)
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "store3d-research/1.0"})
            with urllib.request.urlopen(req, timeout=20) as resp:
                kind = resp.headers.get("Content-Type", "")
                if not kind.startswith("image/"):
                    return False, f"not an image ({kind})"
                body = resp.read(3_000_001)
        except Exception as err:
            return False, f"download failed: {err}"
        if len(body) > 3_000_000:
            return False, "image larger than 3 MB"
        ext = {"image/png": ".png", "image/webp": ".webp", "image/gif": ".gif"}.get(kind.split(";")[0], ".jpg")
        path = folder / f"ref{len(list(folder.iterdir())) + 1}{ext}"
        path.write_bytes(body)
        return True, str(path)


def build_server(lib):
    from claude_agent_sdk import create_sdk_mcp_server, tool

    @tool("get_job_summary", "Brand profile, saved components/fixtures and the blocks that still need a fixture builder.", {})
    async def get_job_summary(args):
        return _text(lib.summary())

    @tool("save_fixture", "Check and save a fixture builder for a DXF block. Returns ok, or what to fix.",
          {"block_key": str, "name": str, "category": str, "js": str})
    async def save_fixture(args):
        ok, msg = lib.save_fixture(args["block_key"], args.get("name", ""), args.get("category", ""), args["js"])
        return _text(("saved. " if ok else "REJECTED: ") + msg)

    @tool("save_component", "Save a reusable brand component. kind: helper | materials | storefront | floor.",
          {"kind": str, "name": str, "js": str})
    async def save_component(args):
        ok, msg = lib.save_component(args["kind"], args["name"], args["js"])
        return _text(("saved " if ok else "REJECTED: ") + msg)

    @tool("save_brand_profile", "Save the brand profile JSON: {tagline, palette:{accent,accent2}, sign:{fg,bg}, "
                                "sections:{layer:{name,color}}, notes}. Merges into the existing profile.", {"profile_json": str})
    async def save_brand_profile(args):
        try:
            new = json.loads(args["profile_json"])
            if not isinstance(new, dict):
                raise ValueError("must be a JSON object")
        except ValueError as err:
            return _text(f"REJECTED: {err}")
        profile = {**db.get_brand(lib.brand_id)["profile"], **new}
        db.save_profile(lib.brand_id, profile)
        return _text("saved")

    @tool("download_image", "Download a reference image of the brand's store to a local file; then Read the path to look at it.", {"url": str})
    async def download_image(args):
        ok, msg = lib.download_image(args["url"])
        return _text(msg if ok else "FAILED: " + msg)

    return create_sdk_mcp_server(SERVER, tools=[get_job_summary, save_fixture, save_component, save_brand_profile, download_image])


async def _run_agent(prompt, lib, emit, cancel, system=SYSTEM, server_name=SERVER, builtin=("WebSearch", "WebFetch", "Read"),
                     max_turns=None, budget=None):
    """Run the SDK agent; returns {tokens_in, tokens_out, cost_usd}. `lib` is a Library (its tools are built here) or an
    MCP server config (the reading step passes its own)."""
    from claude_agent_sdk import ClaudeAgentOptions, ResultMessage, query
    builtin = list(builtin)
    allowed = [t for t in builtin if t != "Read"] + [f"mcp__{server_name}__*"] + ([f"Read({ASSETS_DIR}/**)"] if "Read" in builtin else [])
    options = ClaudeAgentOptions(
        model=MODEL, system_prompt=system, cwd=str(ROOT), tools=builtin,
        mcp_servers={server_name: build_server(lib) if isinstance(lib, Library) else lib},
        allowed_tools=allowed,
        permission_mode="dontAsk", setting_sources=[], max_turns=max_turns or MAX_TURNS, max_budget_usd=budget or MAX_BUDGET_USD,
    )
    usage = {"tokens_in": 0, "tokens_out": 0, "cost_usd": 0.0}
    gen = query(prompt=prompt, options=options)
    try:
        async for msg in gen:
            if cancel.is_set():
                break
            for kind, text in _events(msg):
                emit({"type": "progress", "kind": kind, "message": text})
            if isinstance(msg, ResultMessage):
                u = msg.usage or {}
                usage = {"tokens_in": int(u.get("input_tokens", 0) + u.get("cache_read_input_tokens", 0) + u.get("cache_creation_input_tokens", 0)),
                         "tokens_out": int(u.get("output_tokens", 0)), "cost_usd": float(msg.total_cost_usd or 0)}
                if msg.is_error:
                    emit({"type": "progress", "kind": "error", "message": f"agent stopped: {msg.subtype} {msg.result or ''}"[:300]})
    finally:
        await gen.aclose()
    return usage


def _stream(work):
    """Run work(emit, cancel) in a thread; yield its events. If the consumer goes away (browser closed), cancel the run."""
    events, cancel = queue.Queue(), threading.Event()

    def target():
        try:
            work(events.put, cancel)
        except Exception as err:
            events.put({"type": "error", "message": f"{type(err).__name__}: {err}"})
        finally:
            events.put(None)

    threading.Thread(target=target, daemon=True).start()
    try:
        while True:
            try:
                event = events.get(timeout=10)
            except queue.Empty:
                yield {"type": "ping"}
                continue
            if event is None:
                return
            yield event
    finally:
        cancel.set()


def generate(brand_id, dxf_bytes, filename=""):
    """Events for one 'Generate 3D' run: progress..., then result {url, summary} or error."""
    job_id = new_job(dxf_bytes)
    db.create_job(job_id, brand_id, "generate", filename)

    def work(emit, cancel):
        emit = recorder(job_id, emit)
        brand = db.get_brand(brand_id)
        try:
            emit({"type": "progress", "message": "Reading the drawing"})
            interp, read_usage, how = reading.read_plan(dxf_bytes, brand["name"], emit, cancel, _run_agent)
            if cancel.is_set():
                db.update_job(job_id, status="cancelled")
                return
            data, blocks, notes = extract(dxf_bytes, brand["name"], interp=interp)
            have = db.get_fixtures(brand_id)
            missing = {k: v for k, v in blocks.items() if k not in have}
            reused = sum(v["count"] for k, v in blocks.items() if k in have)
            emit({"type": "progress", "message": f"{len(data['fixtures'])} fixtures in {len(blocks)} block types; "
                                                 f"{len(blocks) - len(missing)} already in the {brand['name']} library, {len(missing)} to build"})
            usage = {"tokens_in": 0, "tokens_out": 0, "cost_usd": 0.0}
            saved = []
            warning = None
            n_fix = len(data["fixtures"])
            if n_fix == 0:
                warning = ("No fixtures were found in this drawing. It holds only the building shell (walls, columns, doors); "
                           "the page shows that empty shell.")
            elif n_fix < reading.MIN_FIXTURES:
                warning = f"Only {n_fix} fixtures were read from this drawing; it may use blocks that were not recognised."
            if warning:
                emit({"type": "progress", "kind": "error", "message": "⚠ " + warning})
            if missing:
                samples = {}
                for f in data["fixtures"]:
                    cur = samples.get(f["block"])
                    if cur is None or (f["bb"][2] - f["bb"][0]) * (f["bb"][3] - f["bb"][1]) > (cur["bb"][2] - cur["bb"][0]) * (cur["bb"][3] - cur["bb"][1]):
                        samples[f["block"]] = f
                lib = Library(brand_id, missing, samples, emit)
                prompt = (f"Brand: {brand['name']}. Call get_job_summary, then write and save a fixture builder for each of the "
                          f"{len(missing)} MISSING blocks (one save_fixture per block_key, exactly the block name). Give each a friendly "
                          f"`name` (the label shown in the 3D page, e.g. 'Wall display bay') and a short `category`.")
                usage = asyncio.run(_run_agent(prompt, lib, emit, cancel))
                saved = lib.saved_fixtures
                if cancel.is_set():
                    db.update_job(job_id, status="cancelled")
                    return
            fixtures = db.get_fixtures(brand_id)
            still = [k for k in blocks if k not in fixtures]
            html = render_page(data, fixtures, db.get_components(brand_id), brand["profile"])
            result_path(job_id).write_text(html, encoding="utf-8")
            for k in usage:
                usage[k] += read_usage[k]
            summary = {"warning": warning, "reading": how, "fixtures": len(data["fixtures"]), "reused_blocks": len(blocks) - len(missing), "generated_blocks": len(saved),
                       "reused_instances": reused, "fallback_blocks": still, **usage, "notes": notes}
            db.update_job(job_id, status="done", reused=len(blocks) - len(missing), generated=len(saved), tokens_in=usage["tokens_in"],
                          tokens_out=usage["tokens_out"], cost_usd=usage["cost_usd"], message=json.dumps(summary), finished_at=time.time())
            emit({"type": "result", "url": f"/api/agent/{job_id}/store3d.html", "job_id": job_id, "summary": summary})
        except Exception as err:
            db.update_job(job_id, status="error", message=f"{type(err).__name__}: {err}")
            db.add_event(job_id, "error", f"{type(err).__name__}: {err}")
            raise

    return _stream(work)


def research(brand_id):
    """Events for 'Research brand': the agent studies the brand on the web and saves its profile + components."""
    job_id = db.new_job_id()
    db.create_job(job_id, brand_id, "research")

    def work(emit, cancel):
        emit = recorder(job_id, emit)
        brand = db.get_brand(brand_id)
        lib = Library(brand_id, emit=emit)
        prompt = (f"Research the retail brand '{brand['name']}': how its stores actually look (search the web; use download_image on "
                  f"2-4 good store-interior photos and Read them). Then save: (1) save_brand_profile with tagline, palette "
                  f"{{accent, accent2}} (hex), sign {{fg, bg}} for the shopfront sign; (2) a `materials` component recolouring/"
                  f"replacing mat.* with the brand's real finishes (floor, wall, wood, metal, glass); (3) optionally a `floor` and a "
                  f"`storefront` component if the brand has a distinctive one; (4) 2-5 `helper` functions for this brand's "
                  f"recurring shop-fit pieces (e.g. wall display bay, glass counter, cash desk) that later fixtures can call. "
                  f"Components are saved to the database and reused for every {brand['name']} store.")
        usage = asyncio.run(_run_agent(prompt, lib, emit, cancel))
        summary = {"components": lib.saved_components, **usage}
        db.update_job(job_id, status="cancelled" if cancel.is_set() else "done", tokens_in=usage["tokens_in"], tokens_out=usage["tokens_out"],
                      cost_usd=usage["cost_usd"], message=json.dumps(summary), finished_at=time.time())
        emit({"type": "research_done", "job_id": job_id, "summary": summary})

    return _stream(work)
