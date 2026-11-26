# Store3D — DXF → Branded 3D Store Viewer
### Roadmap for Claude Code (VS Code) — v3

> **How to use this file (instructions for Claude Code)**
>
> 1. Read this whole file first. Do **not** write code yet.
> 2. Work **one phase at a time**, in order. Inside a phase, work **one task at a time**.
> 3. For each task: **(a) Plan** → write a short plan (files, approach, how you'll test) and wait for my "go". **(b) Execute**. **(c) Verify** → run the checks listed and show me the output. **(d) Tick** the checkbox here and add a line to the Progress log.
> 4. At the end of each phase, stop and give me a short summary + how to run/demo it. Don't start the next phase until I say so.
> 5. **Keep the code simple.** I have to present this and write a research paper from it. Small readable functions, plain Python and plain JavaScript, clear names, short comments. No extra frameworks or libraries beyond Section 4 unless I approve.
> 6. If the real files differ from what this document says, tell me before changing direction.

---

## 1. Goal and the core question

**Goal:** upload any store layout DXF → Claude designs the store (brand, theme, fixtures) → save `scene.json` → render it as a branded, interactive 3D store.

**Core question (Phase 1 must answer it first):**
*Given any DXF, can Claude — with no hard-coded brand or fixture knowledge — produce a `scene.json` we can save and render as a believable branded 3D store?*

**Design rule — "Claude designs, code measures and draws":**
- **Code** reads exact geometry from the DXF (positions, sizes, rotations) and draws whatever the JSON describes.
- **Claude** decides everything else: store type, brand, sub-brands, theme colours, zone names, fixture names, heights, and the 3D design of every fixture.
- Nothing is hard-coded per brand or per fixture type. It must work for any DXF.
- Claude never outputs world coordinates or code. It outputs JSON; fixture shapes use local fractions of each fixture's footprint.

The existing `Titan Store 3D_withOptions.html` is only a **visual benchmark** to compare against. No data is extracted from it.

**Test data:** the 17 DXFs in `test_cases/` (7 stores, several runs each). They are git-ignored.

---

## 2. Pipeline

```mermaid
flowchart TD
    A[/"DXF upload + optional brand hint / brand guidelines"/] --> B["1. Parse DXF (code: ezdxf)"]
    B --> C["2. Build digest (code)"]
    C --> D["3. CLAUDE: Design store"]
    D --> E["4. Validate (code)"]
    E --> F["5. Build scene.json (code)"]
    F --> G["6. Render 3D (JS parts renderer)"]
    F --> S[("saved: scene.json")]
    G -.-> H["7. Optional: visual self-check (screenshots → CLAUDE → fixes)"]
    H -.-> F
    F -.-> J["8. Optional: rules + layout options"]
```

| # | Step | Who | Input | Output |
|---|---|---|---|---|
| 1 | Parse DXF | code | `.dxf` file | Raw entities, each with an `id`: layer, type, points; for INSERTs: block name, insert point, rotation, scale, rotated footprint bbox |
| 2 | Build digest | code | raw entities | Compact JSON (~2–6k tokens): layers + counts, unique blocks with `w×d` + count + layers they appear on, entities `{id, layer, block, bbox, rot, near_wall}`, outline, front/glass side, any text. Origin (0,0), mm |
| 3 | **Design store** | Claude API | system prompt (parts vocabulary + rules) + digest + optional brand hint / guidelines | Design JSON — see 2.1 |
| 4 | Validate | code | design JSON | Clean design: known shapes/materials only, fractions in 0–1, heights 0–3500 mm, ids/blocks exist. Bad fixture → simple labelled box + warning |
| 5 | Build scene | code | geometry (1) + design (4) | **`scene.json`** — the saved artifact — see 2.3 |
| 6 | Render | JS | `scene.json` | 3D view (orbit, plan, walk-through, click-to-inspect) |
| 7 | Self-check (optional) | code + Claude | 3–4 screenshots + current design | List of problems + JSON fixes; max 2 rounds |
| 8 | Rules + options (optional) | code + Claude | `scene.json` + rule set | Rule report; option layouts |

### 2.1 Claude call — "Design store"

**System prompt contains:**
- Role: retail store designer turning a 2D CAD plan into a 3D design.
- Output JSON only, matching the schema below (enforced with tool use / structured output).
- Never output world coordinates or code.
- The **parts vocabulary** (2.2) and allowed materials.
- Infer brand and sub-brands from block names, layer names and text. If unsure, say so in `assumptions`.
- If brand guidelines are provided, follow them over general knowledge.

**User message:** the digest + optional brand hint + optional guidelines text.

**Claude returns:**
```json
{
  "store_type": "eyewear",
  "brand": {"id": "titan", "name": "Titan Eye+", "confidence": 0.85},
  "sub_brands": ["TITAN", "FT", "IB", "ACE"],
  "theme": {
    "sub_brand_colors": {"TITAN": "#1f3b73", "FT": "#b3202a", "IB": "#2a2a2a", "ACE": "#0f6b63"},
    "wall_height_mm": 3000,
    "glass_height_mm": 2700,
    "materials": {"wall": "#f4f2ed", "floor": "#dcc6a4"},
    "signage": {"front_text": "TITAN"}
  },
  "layer_roles": {"WALL": "wall", "PARTITION": "partition", "GLASS": "glass", "WALL_HATCH": "ignore"},
  "zones": {"CLINIC": {"label": "Eye clinic", "floor": "#d3e2e7"}},
  "fixtures": {
    "titan_frames_full": {
      "display_name": "Titan frames wall unit",
      "sub_brand": "TITAN",
      "height_mm": 2400,
      "parts": [
        {"shape": "box", "u": [0, 1], "v": [0, 0.08], "z": [0, 2400], "material": "brand"},
        {"shape": "box", "u": [0, 1], "v": [0, 1], "z": [0, 110], "material": "dark"},
        {"shape": "shelves", "u": [0.02, 0.98], "v": [0.1, 1], "z": [900, 2000], "step_mm": 300, "material": "glass"},
        {"shape": "text_panel", "u": [0.05, 0.95], "v": [1, 1], "z": [2100, 2380], "text": "TITAN", "material": "brand"}
      ]
    }
  },
  "entity_fixes": [{"id": "e40", "facing": "+x"}, {"id": "e88", "main_door": true}],
  "assumptions": ["Block '92.52' read as a counter from its size and layer"]
}
```

### 2.2 Parts vocabulary (shared by prompt and renderer → `docs/parts_spec.md`)

Local frame of a fixture: `u` runs along its length (0→1), `v` from its back (against wall) to its front (0→1), `z` is height in mm from the floor.

| Shape | Fields | Meaning |
|---|---|---|
| `box` | `u`, `v`, `z`, `material` | Solid block |
| `cylinder` | `u` (centre), `v` (centre), `r_mm`, `z`, `material` | Round post, seat, basin |
| `shelves` | `u`, `v`, `z`, `step_mm`, `material` | Repeated thin shelves |
| `text_panel` | `u`, `v`, `z`, `text`, `material` | Flat sign facing the front |
| `wedge` | `u`, `v`, `z`, `low_side`, `low_mm`, `material` | Block with a sloping top |
| `sphere` | `u` (centre), `v` (centre), `z` (centre), `r_mm`, `material` | Ball, globe, round light |
| `ring` | `u` (centre), `v` (centre), `r_mm`, `thickness_mm`, `z`, `material` | Hollow cylinder: basin, planter, frame |
| `prism` | `points` (`[u, v]` list), `z`, `material` | Any flat outline extruded upwards |

Materials: `brand` (the fixture's sub-brand colour), `white`, `dark`, `wood`, `steel`, `glass`, `mirror`, `light`, or a hex colour `#rrggbb`.

### 2.3 The artifact — `scene.json` (schema_version 1)
```jsonc
{
  "schema_version": 1,
  "source": {"file": "aditya_central_ikon_run-1.dxf", "units": "mm"},
  "store_type": "eyewear",
  "brand": {"id": "titan", "name": "Titan Eye+", "confidence": 0.85},
  "size": [9710, 13234],
  "walls":  [{"o": [[0, 0], [9710, 0], ...], "h": []}],
  "glass":  [[440, 3345], [3645, 4384]],
  "doors":  [{"hx": 5284, "y": -144, "w": 900, "dir": -1, "main": true}],
  "zones":  {"CLINIC": {"b": [3659, 10896, 6507, 13234], "label": "Eye clinic", "floor": "#d3e2e7"}},
  "items":  [{"id": "e40", "block": "titan_frames_full", "b": [8775, 4126, 9175, 6349], "f": "-x", "z": "RETAIL"}],
  "fixture_designs": { /* copied from Claude's "fixtures", keyed by block name */ },
  "theme":  { /* from Claude's "theme" */ },
  "assumptions": [],
  "warnings": []
}
```

---

## 3. Limits to keep in mind
- Brand colours come from Claude's general knowledge unless guidelines are uploaded.
- Cryptic block names (`92.52`, `rr`) are guessed from size + layer; listed in `assumptions`.
- Claude's output varies between runs → designs are cached per block name and per brand (Phase 2).

---

## 4. Tech stack

| Part | Tech |
|---|---|
| Backend | Python 3.11+, FastAPI, uvicorn, `ezdxf`, `shapely`, `pydantic`, `python-dotenv`, `anthropic` |
| Screenshots (self-check) | `playwright` (Python) |
| Frontend | Plain HTML + ES-module JavaScript, three.js (pinned version) |
| Tests | `pytest` |

`.env` (never commit; provide `.env.example`):
```
ANTHROPIC_API_KEY=
CLAUDE_MODEL=            # a current Claude model ID from docs.claude.com
STORE3D_MAX_UPLOAD_MB=20
STORE3D_SELF_CHECK=false
```

---

## 5. Folder structure (target)

```
store3d/
├── backend/
│   ├── store3d/                 # reusable Python package
│   │   ├── __init__.py          # exports dxf_to_scene, router
│   │   ├── parse.py             # step 1: DXF → raw entities with ids
│   │   ├── digest.py            # step 2: raw entities → compact digest
│   │   ├── ai.py                # ALL Claude calls live here
│   │   ├── prompts.py           # system prompts + parts vocabulary text
│   │   ├── validate.py          # step 4: pydantic models + sanity checks
│   │   ├── scene.py             # step 5: merge → scene.json
│   │   ├── selfcheck.py         # step 7: screenshots → Claude → fixes
│   │   ├── cache.py             # Phase 2: design cache
│   │   ├── pipeline.py          # dxf_to_scene(): runs steps 1–5 (+7)
│   │   └── api.py               # FastAPI router
│   ├── data/
│   │   ├── fixture_designs.json # cache: block name → design
│   │   └── brand_themes/        # cache: brand → theme
│   ├── main.py
│   ├── tests/
│   ├── samples/                 # a few sample DXFs
│   └── requirements.txt / pyproject.toml
├── frontend/
│   ├── index.html               # upload page
│   ├── app.js
│   ├── viewer/
│   │   ├── StoreViewer.js       # load(scene), dispose()
│   │   ├── build.js             # floor, walls, glass, doors, zones
│   │   └── parts.js             # generic parts renderer: box, cylinder, shelves, text_panel, wedge, sphere, ring, prism
│   └── style.css
├── tools/                       # inspect_dxf.py, poc.py, screenshot.py
├── docs/                        # parts_spec.md, dxf_survey.md, poc_results.md
├── logs/ai_calls.jsonl
├── .env.example
└── README.md
```

---

## 6. Roadmap

### Phase 0 — Setup
- [x] **0.1** Folder structure, `requirements.txt`, venv instructions, `.env.example`, `.gitignore`.
- [x] **0.2** `tools/inspect_dxf.py`: print layers, entity counts per layer, block names with sizes, text strings, `$INSUNITS`. Run on all 17 DXFs in `test_cases/` → `docs/dxf_survey.md`.
- [x] **0.3** Write `docs/parts_spec.md` (Section 2.2) — the single spec shared by the prompt and the renderer.

**Verify:** survey covers all 7 stores (17 DXFs); parts spec reviewed by me.

---

### Phase 1 — Proof of concept: answer the core question ⭐
One script, `tools/poc.py`, runs steps 1–5 on any DXF and writes `scene.json`. No web server yet.

- [x] **1.1** `parse.py` (step 1): read DXF (path or bytes), check units (mm only; else convert or reject), give every entity an `id`, rotated footprint bbox for INSERTs, explode nested blocks. Walls from closed LWPOLYLINEs; loose LINEs joined with `shapely.ops.polygonize`. Outline → `size`; origin to (0,0).
- [x] **1.2** `digest.py` (step 2): compact digest (Section 2, row 2). Print token estimate.
- [x] **1.3** `prompts.py` + `ai.py` (step 3): "Design store" call exactly as in 2.1, structured output. Timeout + 1 retry. Log tokens/time to `logs/ai_calls.jsonl`.
- [x] **1.4** `validate.py` (step 4): pydantic models for the design; invalid fixture → labelled box + warning.
- [x] **1.5** `scene.py` (step 5): merge geometry + design → `scene.json` (2.3).
- [x] **1.6** `viewer/parts.js` + a bare `tools/poc_view.html` that loads a `scene.json` and draws floor, walls, glass and every fixture from its `parts`.
- [x] **1.7** **Evaluation** on at least 3 different stores (more if time) → `docs/poc_results.md`:
  - **Geometry:** wall/door/glass/fixture counts match the DXF; all items inside the outline.
  - **Validity:** % of fixtures with valid parts and sensible heights.
  - **Visual review:** I score each store 1–5 for realism and brand feel (old HTML used only as a visual benchmark).
  - **Stability:** same file, 3 runs — how different are the designs?
  - **Cost:** tokens in/out and seconds per file.

**Verify / decision point:** I review `poc_results.md`. If good → continue. If not → adjust prompt / digest / parts vocabulary before building anything else.

---

### Phase 2 — Design cache (consistency + cost)
- [x] **2.1** `cache.py`: save each fixture design to `data/fixture_designs.json` (key = block name) and each brand theme to `data/brand_themes/<brand>.json`.
- [x] **2.2** On upload, send Claude only the block names without a cached design; reuse the cached theme for a known brand.
- [x] **2.3** `"locked": true` flag for designs I've approved — Claude can't overwrite them.
- [x] **2.4** "Regenerate" option that ignores the cache.

**Verify:** same DXF twice → second run makes no Claude call and looks identical; a new store only sends its new block names.

---

### Phase 3 — Full renderer
- [x] **3.1** `StoreViewer.js` + `build.js`: scene setup (lights, camera, shadows, views, walk-through). The three.js scene setup may be adapted from the old HTML; its fixture code is **not** reused.
- [x] **3.2** `parts.js` finished: all shapes and materials from `parts_spec.md`; `brand` material resolves to the fixture's sub-brand colour from `scene.theme`. No brand or fixture names in the code.
- [x] **3.3** All sizes (camera centre, shadow bounds, wall height) computed from `scene.size` and `scene.theme`.
- [x] **3.4** Click-to-inspect shows `display_name`, sub-brand, zone, size.
- [x] **3.5** `selfcheck.py` + `tools/screenshot.py` (step 7): Playwright renders 3–4 views → sent to Claude with the design → Claude returns problems + JSON fixes → apply → max 2 rounds. Controlled by `STORE3D_SELF_CHECK`.

**Verify:** 3 different stores render with no code changes; self-check run shows before/after screenshots.

---

### Phase 4 — API + upload page
- [x] **4.1** `api.py`: `POST /api/scene` (multipart `.dxf`, optional `brand_hint`, optional `guidelines` file, `self_check` flag), `GET /api/health`. Clear errors: not a DXF / unsupported units / no walls / AI unavailable.
- [x] **4.2** `main.py` serves API + `frontend/`.
- [x] **4.3** `index.html` + `app.js`: DXF drag-and-drop, optional brand guidelines upload, progress, errors, 3D view, "Regenerate", self-check toggle, "Download scene.json", "Load saved scene.json".
- [x] **4.4** Side panel: brand + confidence, `assumptions`, `warnings`.

**Verify:** `uvicorn main:app --reload`, upload 3 different stores; upload a `.txt` → clean error.

---

### Phase 5 — Packaging for reuse
- [x] **5.1** `pyproject.toml`: `pip install ./backend` → `from store3d import dxf_to_scene, router`.
- [x] **5.2** All settings via a config object (API key, model, cache paths, self-check) — no globals.
- [x] **5.3** `examples/viewer_only.html` (~15 lines) loads a saved `scene.json`.
- [x] **5.4** `examples/use_as_library.py` and `examples/mount_in_fastapi.py`.
- [x] **5.5** `README.md`: setup, run, pipeline diagram, three ways to plug in, how to lock/edit a fixture design, how to add brand guidelines, how to get the git-ignored test DXFs.

**Verify:** fresh venv + empty folder, follow only the README, it works.

---

### Phase 6 (optional) — Retail rules + layout options
Only when asked.
- [x] **6.1** `rules.py`: retail rules as plain `shapely` functions (entrance clear zone, main aisle width, gaps between fixtures, clearance in front of wall units/doors/till, till visible from entrance, floor fixture height limit, sub-brand grouping). Rule values in a JSON file, not code.
- [x] **6.2** Rule panel for the uploaded layout.
- [x] **6.3** Multiple runs uploaded together → shown as options.
- [x] **6.4** (Stretch) Claude proposes new fixture positions as JSON → `rules.py` checks → failures sent back → max 3 rounds. Code has the final say.

### Phase 7 — Any DXF, any brand (Claude interprets, code measures)
Why: plans that do not follow the drawing style of the first 17 (open outline walls, a drawing packed in one block, fixtures drawn as plain shapes, empty surveys) were rejected before Claude was asked anything.
- [x] **7.1** `inventory.py`: a neutral summary of everything in the file (all layers, blocks, texts incl. the title block on the sheet) instead of only what the parser already understands.
- [x] **7.2** Claude "interpretation" call (`interpret_plan`): layer roles + how to read each (`polygon`, `centreline`, `segments`, `footprints`), block kinds (fixture / container / door / symbol), which layer is the store, facts from the title block. No coordinates. Cached per drawing fingerprint; keyword guess is the offline fallback.
- [x] **7.3** Generic readers in `parse.py` driven by the interpretation: thicken centre-lines into walls, open container blocks, move a copy of the layout onto the store, closed shapes as fixtures, door/glass as lines, ignore drawings far from the store. The 17 test plans read exactly as before.
- [x] **7.4** Repair loop: code checks the reading (no walls, implausible size, a "fixture" as big as the store, fixtures expected but none read) and gives Claude the problems for a second look (max 2). Upload no longer rejects "no walls" before Claude is asked.
- [x] **7.5** Empty survey (fewer than 6 fixtures): Claude proposes a programme in words (`wall_run:left`, `island`, `counter:back_right`, `room:back_left`); `programme.py` places it with real clearances and drops what does not fit. Marked as proposed in the scene.
- [ ] **7.6** Rules that adapt: a rule-template library; Claude turns the brand's guidelines text into enabled rules, parameter changes and new rules; stored on the brand record.
- [ ] **7.7** Run all 25 local DXFs (17 test plans + 8 in Downloads) end to end and record the results.

---

---

## 7. Rules for Claude Code while building

- Simple, readable code first. Comments explain *why*.
- All Claude API code in `ai.py`; all prompts in `prompts.py`.
- Never send the raw DXF to Claude — only the digest.
- Claude never outputs world coordinates or code. Fixture `parts` use local fractions of the footprint only.
- No brand, sub-brand or fixture name may appear in the code. Everything comes from Claude's JSON.
- Every Claude reply is validated before use; failure falls back to a labelled box, never crashes.
- Every phase ends with passing tests and a runnable demo.
- Don't commit `.env`, large DXFs or `node_modules`.

---

## 8. Progress log

| Date | Task | Note |
|---|---|---|
| 2026-11-25 | 0.1 | Folders, requirements, .env.example, .gitignore, venv; DXFs copied to test_cases/ (17 files) |
| 2026-11-25 | 0.2 | tools/inspect_dxf.py + docs/dxf_survey.md (17 files, all mm) |
| 2026-11-25 | 1.1 | parse.py + tests/test_parse.py: 88 tests pass on all 17 DXFs |
| 2026-11-25 | 1.2 | digest.py + tests: ~1.4-1.9k tokens per file, 191 tests pass |
| 2026-11-25 | 0.3 | docs/parts_spec.md written (8 shapes: box, cylinder, shelves, text_panel, wedge, sphere, ring, prism) |
| 2026-11-25 | 1.3 | prompts.py + ai.py + tests (6 fake-client tests). Real call on vijay2_run-1: 11.7k in / 5.8k out tokens, 41 s, 28 of 28 fixtures designed |
| 2026-11-25 | 1.4 | validate.py + 25 tests; real vijay2 reply: 28 fixtures valid, 0 labelled boxes after 2 repairs (missing z, part above height_mm) |
| 2026-11-25 | 1.5 | scene.py + pipeline.py + tools/poc.py; 313 tests pass on all 17 DXFs. Fixed a 1.1 bug: inner wall outline was kept as a solid slab (aditya, haldwani) |
| 2026-11-25 | 1.6 | frontend/viewer/parts.js (8 shapes) + tools/poc_view.html; vijay2 and kbagh (no AI) render in headless Chrome |
| 2026-11-25 | 1.7 | Evaluation on 3 stores x 3 runs (docs/poc_results.md). Found and fixed: Claude stopped after 1 fixture (-> two-stage call, every block required), and returned parts: [] (-> minItems 1). Final: 100% valid fixtures, 0 labelled boxes, ~$0.22 and ~20 s per store. Visual scores pending (user) |
| 2026-11-25 | 2.1-2.4 | cache.py, cache-aware pipeline, locked flag, regenerate, tools/cache_tool.py; 329 tests. Live: vijay2 6 calls then 0 calls; kbagh (new store) 2 calls, 25/28 designs from cache; no API key still works from the cache |
| 2026-11-25 | 3.1-3.5 | StoreViewer.js + build.js + viewer.html (views, walls mode, walk-through, click-to-inspect), screenshot.py (Playwright), selfcheck.py + ai.review_scene + front-blocked code check; 339 tests. Live: self-check restored 5/5 planted facing defects and rebuilt empty wall bays (docs/phase3_screens) |
| 2026-11-25 | 4.1-4.4 | api.py (POST /api/scene, /api/scene/stream with progress, /api/health, error codes), main.py, index.html + app.js + style.css, DxfError codes, progress hook; 351 tests + tools/e2e_check.py (7 browser checks pass) |
| 2026-11-25 | 5.1-5.5 | pyproject.toml (pip install ./backend), Config object replaces settings dict, parts_spec.md moved into the package, examples (library, FastAPI mount, viewer only), README. Verified in fresh venvs: install, library from an empty folder, FastAPI mount, pip install -e .[dev] + 357 tests |
| 2026-11-25 | 6.1-6.4 | rules.py + rules.json (9 retail rules), fixture roles (Claude tags, one-call backfill for cached designs), rule panel with 3D highlight, several DXFs as layout options with a comparison table, optimize.py (Claude proposes moves, code checks and scores, max 3 rounds), /api/rules and /api/layout; 387 tests, 16 browser checks. Live: vijay2 3/9 -> 5/9 rules with 9 valid moves |
| 2026-11-26 | — | UI theme from the Titan demo page (neutral): mint/ink chrome, Space Grotesk + Inter, light/dark, option strip with mini plans, rules score block, floating tools, labels/zone names, hover tooltip, walk pad; ACES lighting, tiled zone floors, glass mullions, wall edge lines. No brand names added. 16 browser checks pass |
| 2026-11-26 | 7.1-7.5 | inventory.py, interpret.py (Claude reads the drawing: roles, read_as, containers, facts), generic readers + repair loop in parse.py/pipeline.py, programme.py for empty surveys. 401 tests. Live: Mumbai_Eye_plus (empty survey) -> Titan Eye+ found from the title block, 17 proposed fixtures, 6/9 rules; Sujatha_Nagar 30 fixtures; Sea_wood_mall_titan reads as one drawing; 17 test plans unchanged |
| 2026-11-25 | — | Roadmap replaced by v3 (Claude designs fixtures as parts; old 0.2 golden extraction dropped, inspect task renumbered 0.2) |
