# Store3D

Upload a store-plan **DXF** and get a branded, interactive **3D store**.

Code reads the exact geometry from the DXF (walls, doors, glass, where every fixture stands). **Claude designs
everything else**: what kind of store it is, the brand and sub-brands, the theme colours, and the 3D design of every
fixture, written as a small JSON list of simple parts. The result is one saved file, `scene.json`, that a web viewer
(three.js) draws. Nothing is hard-coded per brand or per fixture, so it works for any plan.

```mermaid
flowchart TD
    A[/"DXF upload + optional brand hint / guidelines"/] --> B["1. Parse DXF (code: ezdxf)"]
    B --> C["2. Build digest (code)"]
    C --> D["3. CLAUDE: design the store<br/>(design cache: only unknown fixtures are sent)"]
    D --> E["4. Validate (code)"]
    E --> F["5. Build scene.json (code)"]
    F --> G["6. Render 3D (JS viewer)"]
    F --> S[("scene.json")]
    G -.-> H["7. Optional self-check:<br/>screenshots to Claude, fixes applied"]
    H -.-> F
    F --> R["Retail rules report (code)"]
    R -.-> L["Optional: Claude proposes a better layout,<br/>code checks every move"]
```

## 1. Set up

You need Python 3.11 or newer and (for the AI part) an Anthropic API key.

```bash
git clone <this repo> && cd <this repo>
python3 -m venv .venv && source .venv/bin/activate        # Windows: .venv\Scripts\activate
pip install -e "./backend[dev]"                            # the package, the web server, the tests

cp .env.example .env                                       # then edit .env:
#   ANTHROPIC_API_KEY=sk-ant-...
#   CLAUDE_MODEL=<a current Claude model id from docs.claude.com>
```

Without a key everything still runs: designs already in the cache are used, and anything unknown is drawn as a
labelled box. All settings live in one object, `store3d.Config` (read from `.env` or environment variables):

| Variable | Meaning | Default |
|---|---|---|
| `ANTHROPIC_API_KEY`, `CLAUDE_MODEL` | Claude access | none |
| `AGENT_MODEL` | Claude model for the agent modes (Full quality and library mode); the old pipeline uses `CLAUDE_MODEL` | `claude-sonnet-5-5` |
| `FULL_MODEL_FIRST`, `FULL_MODEL_NEXT` | Full quality model when the brand has no kit yet / already has one (empty = `AGENT_MODEL`) | `AGENT_MODEL` |
| `AGENT_MAX_TURNS`, `AGENT_MAX_BUDGET_USD` | turn and spend limit per library-mode run | 80, 4 |
| `FULL_MAX_TURNS`, `FULL_MAX_BUDGET_USD` | turn and spend limit per Full quality run | 120, 8 |
| `STORE3D_CACHE_DIR` | where designs are cached | `backend/data` (a checkout) or `~/.store3d/cache` |
| `STORE3D_AI_LOG` | one JSON line per Claude call (tokens, seconds) | `logs/ai_calls.jsonl` |
| `STORE3D_MAX_UPLOAD_MB` | largest accepted DXF | 20 |
| `STORE3D_SELF_CHECK` | review screenshots and fix problems by default | false |
| `STORE3D_FRONTEND_DIR` | the viewer files, needed only for the self-check | `frontend/` in a checkout |

> The web page and viewer share one look (frontend/style.css): white and ink with a mint accent, light and dark. Fixture and wall colours still come from the scene's theme.

## 2. Run it

```bash
cd backend && uvicorn main:app --reload        # then open http://localhost:8000
```

Drop a `.dxf` on the page (optionally add a brand hint, brand guidelines as a `.txt`/`.md` file, and the self-check
box). You get the 3D store (views: 3D / Plan / Front / Walk; walls full / low / hidden; click a fixture to inspect it),
the brand and Claude's confidence, its assumptions, warnings, and buttons to **download `scene.json`**, **regenerate**
the designs, or **load a saved `scene.json`** without the server.

A brand-new brand takes about a minute (about 20 cents of Claude calls). The next plan of the same brand reuses cached
designs and usually costs a few cents or nothing.

## 3. Three ways to plug it in

**a) As a Python library**: DXF in, `scene.json` out ([examples/use_as_library.py](examples/use_as_library.py)).

```python
from store3d import Config, DesignCache, dxf_to_scene

config = Config.from_env()
scene, info = dxf_to_scene("plan.dxf", config=config, cache=DesignCache(config.cache_dir))
# scene is a plain dict (save it with json.dump); info has Claude calls/tokens and which designs came from the cache
```

**b) Inside your own FastAPI app** ([examples/mount_in_fastapi.py](examples/mount_in_fastapi.py)).

```python
from store3d import create_router          # or: from store3d import router  (settings read from .env)
app.include_router(create_router(Config.from_env()))      # adds POST /api/scene, /api/scene/stream, GET /api/health
```

**c) Just the viewer**, for a `scene.json` you already have: copy `frontend/viewer/`, then
([examples/viewer_only.html](examples/viewer_only.html), about 12 lines):

```js
import { StoreViewer } from './viewer/StoreViewer.js';
const viewer = new StoreViewer(document.getElementById('stage'));
viewer.load(sceneJson);                    // viewer.setView('top' | 'walk' ...), viewer.setWallMode('low')
```
Serve the folder over HTTP (`python -m http.server`); three.js 0.160.0 is loaded from a CDN by an import map.

### The API

| Call | Does |
|---|---|
| `GET /api/health` | `{"status": "ok", "ai_configured": true, ...}` |
| `POST /api/scene` | multipart: `file` (.dxf), optional `brand_hint`, `guidelines` (text file), `self_check`, `regenerate`; returns `{"scene", "info"}` |
| `POST /api/scene/stream` | same form; newline-delimited JSON: `progress` events, then `result` (or `error`) |
| `POST /api/agent/run` | multipart: `file` (.dxf), `brand_id` (or `brand` name), `full=true` for Full quality, optional `preview` (PNG/JPEG picture of the same drawing: Claude uses it for fixture facing, door swings and names; the DXF stays the truth for positions), `web`, `restudy`; streams NDJSON `progress` events then `result {url, summary}` |
| `POST /api/rules` | body: a scene.json; returns the retail rules report |
| `POST /api/layout` and `/api/layout/stream` | body: a scene.json; returns it with a proposed better layout (`scene["layout_proposal"]`: moves, score before/after) |

Errors are `{"error": {"code", "message"}}`: 400 `not_a_dxf` / `bad_guidelines`, 413 `too_large`, 422 `unsupported_units` /
`no_walls`, 422 `bad_scene`, 503 `ai_unavailable` (layout proposals only). If Claude is unavailable when building a scene you still get one (with warnings and labelled boxes).

## 4. The design cache: consistency and cost

Claude's designs differ a little from run to run, and each costs money. The first design of a fixture (per brand, per
block name) is saved and reused by every later plan of that brand that has a similar-sized block with the same name. A
plan whose blocks are all cached makes **zero** Claude calls.

The cache is two readable JSON files in `STORE3D_CACHE_DIR`: `fixture_designs.json` and `brand_themes/<brand>.json`.

```bash
python tools/cache_tool.py list                       # what is cached (L = locked)
python tools/cache_tool.py lock tanishq CASH_COUNTER  # keep this design: Claude can never overwrite it
python tools/cache_tool.py unlock tanishq CASH_COUNTER
python tools/cache_tool.py delete tanishq CASH_COUNTER
python tools/cache_tool.py lock-brand tanishq         # freeze the brand's theme
```

To edit a design by hand, change its `parts` in `fixture_designs.json` (the format is in
[backend/store3d/parts_spec.md](backend/store3d/parts_spec.md)), then lock it. **Regenerate** (button or
`regenerate=true`) asks Claude again for everything except locked designs.

## 5. Retail rules and layout options

Every scene carries a **rules report** (`scene["rules"]`), computed by plain code (`store3d.rules`), no AI. Nine rules, with
their numbers in [backend/store3d/rules.json](backend/store3d/rules.json): the entrance is clear (1.8 m), a 1.2 m main aisle runs
into the store, walking gaps of 0.9 m between floor fixtures, 1 m in front of wall units and doors, 1.5 m in front of the till,
the till is visible from the entrance, free-standing fixtures are 1.4 m or lower, and each sub-brand stays together. A
rule that does not apply (no till) is left out of the score. Change a number, or `"enabled": false`, to tune it; or pass your own
dict: `evaluate(scene, rules=...)`. Fixtures are labelled by Claude with a `role` (wall unit, floor unit, till, ...) when it
designs them; older cached designs are labelled in one small call the first time they are used.

In the web page the panel lists the rules (click one to outline the fixtures involved in 3D). **Upload several DXFs at once
(for example three runs of one store) and they become layout options**: pick one to view it, and a table compares which rules
each one passes.

**Suggest a better layout** (button, `POST /api/layout`, or `store3d.optimize.improve_layout(scene, config)`): Claude is shown the
store, the fixed and movable fixtures and the failing rules, and proposes new positions. Code checks every move (inside the
store, no overlap with walls, columns, partitions or other fixtures; wall units and back of house never move), re-scores the
layout, and feeds rejections back for up to 3 rounds. The best layout seen wins, which may be the original, and it comes back as
a new option. This is the one place Claude outputs coordinates, and none is used unchecked. Typical cost: 3 calls, about 15 cents.

```python
from store3d.rules import evaluate
report = evaluate(scene)        # {"passed": 3, "total": 9, "rules": [{"id", "title", "passed", "message", "items": [...]}, ...]}
```

## 5b. Plans that do not look like the usual ones

Before anything is built, Store3D asks Claude how to *read* the drawing (`interpret.py`). Claude sees an inventory
(`inventory.py`): every layer with its entity types and extent, every block, and all text including the title block
on the sheet. It answers in a fixed vocabulary, never in coordinates: which layer is the wall or the store outline,
whether a line is the middle of a wall (the code thickens it), which block is a whole drawing to open up, which
closed shapes are fixtures, what the brand and store type are. Code reads the drawing that way and checks the result;
if it looks wrong (no walls, a "fixture" as large as the store ...) Claude gets the problems and reads again (twice at
most). Without an API key, layer-name keywords do the reading. The reading is cached per drawing style.

A plan with almost no fixtures (an empty survey) gets a *proposed* layout: Claude says what such a store holds ("frame
walls on both sides, two islands, a till at the back right") and `programme.py` places it with the real clearances,
dropping what does not fit. The scene says so in its assumptions (`scene["programme"]`).

## 6. Brand guidelines

Upload a `.txt` or `.md` file with the page (or pass `guidelines="..."` to `dxf_to_scene`). It is sent to Claude, which is
told to follow it over its general knowledge: palette hex codes, sub-brand names, signage text, fixture rules. A brand hint
such as `Titan Eye+` helps when the plan does not name the brand. Without either, Claude infers the brand from layer and
block names and says how sure it is (the confidence bar), listing what it guessed under **Assumptions**.

## 7. The self-check (optional)

With the checkbox, `STORE3D_SELF_CHECK=true`, or `self_check=True`: the viewer is screenshotted (3D, plan, front,
walk-through), Claude reviews the pictures, and its fixes (a fixture's parts, or which way an item faces) are validated and
applied, at most two rounds. Improved designs are saved to the cache. It needs `pip install playwright` and a Chrome
or Chromium. Positions and sizes always come from the DXF and are never changed.

## 8. What is in the repo

```
backend/store3d/     the Python package: parse.py, digest.py, ai.py + prompts.py (ALL Claude calls and prompts),
                     validate.py, scene.py, cache.py, selfcheck.py, screenshot.py, pipeline.py, api.py, config.py,
                     rules.py + rules.json (retail rules), optimize.py (layout proposals),
                     parts_spec.md (the 3D parts vocabulary shared by the prompt and the renderer)
backend/main.py      uvicorn main:app: API + web page
frontend/            index.html + app.js (upload page), viewer.html (standalone viewer), viewer/ (StoreViewer, build, parts)
examples/            library, FastAPI mount, viewer only
tools/               poc.py (DXF -> scene.json), cache_tool.py, screenshot.py, evaluate.py, e2e_check.py, inspect_dxf.py
docs/                dxf_survey.md, poc_results*.md (evaluation), phase screenshots
test_cases/          sample DXFs (git-ignored: copy your own plans here to run the tests that use them)
roadmap.md           how and why it was built, task by task
```

Rules the code follows: Claude never outputs coordinates or code (only JSON using local fractions of each fixture's
footprint); every Claude reply is validated before use and falls back to a labelled box instead of crashing; no brand,
sub-brand or fixture name appears in the code.

## 9. Tests and checks

```bash
cd backend && pytest                    # about 390 tests; the ones that need real DXFs skip themselves if test_cases/ is empty
python tools/e2e_check.py               # drives the web page in a real browser (needs Chrome/Chromium, Playwright)
python tools/poc.py plan.dxf            # DXF -> scenes/plan.scene.json from the command line
```

The DXF files in `test_cases/` are not in git (large, and they are your data). Put plans there (any `*.dxf`) to run the
parser/pipeline tests and the end-to-end check on your own files.

## 10. Limits

* Brand colours and looks come from Claude's general knowledge unless you upload guidelines.
* Cryptic block names (`92.52`, `rr`) are guessed from size and layer; the guesses are listed as assumptions.
* A plan must be in mm, cm, m, inches or feet, with walls drawn as closed shapes or lines on a wall layer.
* Fixtures are built from 8 simple shapes (box, cylinder, shelves, text panel, wedge, sphere, ring, prism): no logos,
  textures, curved walls or opening doors.
* Evaluation on 3 plans and what went wrong along the way: `docs/poc_results.md` and `docs/poc_results_round*.md`.
