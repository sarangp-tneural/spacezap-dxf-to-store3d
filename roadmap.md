# Store3D — DXF → Branded 3D Store Viewer
### Roadmap for Claude Code (VS Code) — v2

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

**Goal:** upload any store layout DXF → get a saved `scene.json` → render it as a branded, interactive 3D store.

**Core question (Phase 1 must answer it first):**
*Given any old plan, can the pipeline produce an artifact (`scene.json`) we can save and render in 3D?*
Saving, brand handling and the frontend are easy once this works.

**Design rule — "Claude labels, code measures":**
- All geometry (positions, sizes, rotations) comes from code (`ezdxf`). Coordinates never go through the LLM.
- Claude only supplies *meaning*: what each block/layer is, which 3D recipe to use, sub-brand, height, display name, and (once per brand) colours and styles.
- Claude never writes JavaScript at runtime. It picks a recipe from a fixed list and fills in its parameters.

---

## 2. What we learned from the existing HTML

`Titan Store 3D_withOptions.html` (three.js r128) was made by hand in a Claude chat. Breakdown of where its data came from — this is exactly what the pipeline must now produce automatically:

| In the HTML | Example | Source then | Source in the pipeline |
|---|---|---|---|
| `M.walls / doors / glass / size` | 3 walls, 5 doors, 4 glass spans, 9710×13234 | DXF geometry | **Code** (step 1) |
| `item.k`, `item.b`, `item.f`, `item.z` | `titan_frames_full`, bbox, `-x`, `RETAIL` | DXF block name, insert, rotation, layer | **Code** (step 1); facing fixes from **Claude call 1** |
| `item.n` / `NM` friendly names | `cch` → "Consultation chair" | Hand-written by Claude | **Claude call 1** → `display_name` |
| Sub-brand per fixture | name prefix IB / FT / ACE / else TITAN | Hard-coded rule | **Claude call 1** → `sub_brand` |
| `switch(it.k)` → `wallUnit()`, `table()`, counter… | one JS recipe per kind | Hand-written by Claude | **Renderer recipe library** (written once) + **Claude call 1** picks `recipe` + params |
| Heights | wall 3000, wall unit 2400, kids/smart 1800, table 750 | Guessed by Claude | **Claude call 1** (per fixture) + **brand kit** (defaults) |
| `BR` sub-brand colours | TITAN `#1f3b73`, FT `#b3202a`, IB `#2a2a2a`, ACE `#0f6b63` | Chosen by Claude | **Brand kit** (Claude call 2, once per brand) |
| `ZC` zone colours + labels | CLINIC → "Eye clinic", blue tiles | Chosen by Claude | **Brand kit** + zone labels from call 1 |
| "TITAN" front sign, `WALL_H` | | Chosen by Claude | **Brand kit** |
| `CX`, `CZ`, shadow bounds | hard-coded for vijay2 | Hand-tuned | **Renderer**, computed from `scene.size` |
| `OPT` rules + options | 12 rules, 5 layouts | Scripts in that chat | **Phase 6** (optional) |

---

## 3. Pipeline (flowchart + inputs/outputs)

```mermaid
flowchart TD
    A[/"DXF upload + optional brand hint"/] --> B["1. Parse DXF (code: ezdxf)"]
    B --> C["2. Build digest (code)"]
    C --> D{"3. Name cache lookup (code)"}
    D -- "all names known" --> G
    D -- "unknown names" --> E["4. CLAUDE CALL 1: interpret plan (per file)"]
    E --> F["5. Validate (code)"]
    F --> G["6. Brand kit (file, or CLAUDE CALL 2 once per brand)"]
    G --> H["7. Build scene.json (code)"]
    H --> I["8. Render 3D (JS recipe library)"]
    H --> S[("saved: scene.json")]
    F --> K[("saved: name_cache.json")]
    G --> BK[("saved: brand_kits/<brand>.json")]
    H -.-> J["9. Optional: rules + layout options"]
```

| # | Step | Who | Input | Output |
|---|---|---|---|---|
| 1 | Parse DXF | code | `.dxf` file | Raw entities, each with an `id`: layer, type, points; for INSERTs: block name, insert point, rotation, scale, rotated footprint bbox |
| 2 | Build digest | code | raw entities | Compact JSON (~4–6k tokens): layers + counts, unique blocks with `w×d` + count, entities `{id, layer, block, bbox, rot, near_wall}`, outline, front side, zone layers. Origin shifted to (0,0), mm |
| 3 | Name cache lookup | code | block + layer names | Known names → saved specs; list of unknown names |
| 4 | **Claude call 1** | Claude API | system prompt with fixed vocabularies + digest + unknown names | Labels JSON (no coordinates) — see 3.1 |
| 5 | Validate | code | Claude JSON | Clean labels (recipe in allowed list, height 300–3500 mm, ids exist; failures → `generic_box`). New answers saved to name cache |
| 6 | Brand kit | file / **Claude call 2** | brand name, sub-brands found, store type, optional guidelines | `brand_kits/<brand>.json` — see 3.2 |
| 7 | Build scene | code | geometry (1) + labels (5) + brand kit (6) | **`scene.json`** — the saved artifact — see 3.3 |
| 8 | Render | JS | `scene.json` | 3D view (orbit, plan, walk-through, click-to-inspect) |
| 9 | Rules + options (optional) | code + **Claude call 3** | `scene.json` + rule set | Rule report; option layouts |

### 3.1 Claude call 1 — interpret plan

**Send** (system prompt):
- Task: label each layer and block of a retail store plan. Return JSON only. Never output coordinates.
- Allowed `role`: `wall, partition, column, glass, door, outline, zone, fixture, ignore`
- Allowed `recipe`: `wall_unit, floor_bed, table_with_chairs, counter, mirror, chair, basin, wc, urinal, cabinet, equipment, monitor, generic_box`
- Height range: 300–3500 mm.

**Send** (user message): the digest + the list of unknown names + brand hint if given.

**Receive** (enforced with tool use / structured output):
```json
{
  "store_type": "eyewear",
  "layer_roles": {"PARTITION": "partition", "WALL_HATCH": "ignore", "TNAI REF": "ignore"},
  "blocks": {
    "titan_frames_full": {"recipe": "wall_unit", "sub_brand": "TITAN", "height_mm": 2400,
                          "display_name": "Titan frames, full wall unit", "header_text": "TITAN", "confidence": 0.95},
    "cch":   {"recipe": "chair", "sub_brand": null, "height_mm": 900,
              "display_name": "Consultation chair", "confidence": 0.7},
    "edger": {"recipe": "equipment", "sub_brand": null, "height_mm": 1100,
              "display_name": "Semi edger machine", "confidence": 0.8}
  },
  "zones": {"CLINIC": {"label": "Eye clinic", "type": "service"}},
  "entity_fixes": [{"id": "e40", "facing": "+x"}, {"id": "e88", "main_door": true}],
  "assumptions": ["edger height guessed from footprint"]
}
```

### 3.2 Brand kit — `brand_kits/titan.json`
Made by Claude call 2 the first time a brand is seen (input: brand name, sub-brands found in the DXF, store type, optional guidelines), then edited by hand when real brand data arrives. Nothing is seeded from the old hand-made HTML.
```json
{
  "brand": "titan",
  "display_name": "Titan Eye+",
  "sub_brand_colors": {"TITAN": "#1f3b73", "FT": "#b3202a", "IB": "#2a2a2a", "ACE": "#0f6b63", "KIDS": "#e08a1e", "SMART": "#34475c"},
  "zone_styles": {"RETAIL": {"floor": "#dcc6a4", "label": "Retail floor"}, "CLINIC": {"floor": "#d3e2e7", "label": "Eye clinic"}},
  "materials": {"wall": "#f4f2ed", "white": "#f6f5f1", "dark": "#2a2b2d", "counter": "#1f3b73"},
  "heights_mm": {"wall": 3000, "glass": 2700, "wall_unit": 2400, "low_unit": 1800, "table": 750, "counter": 1060},
  "signage": {"front_text": "TITAN"}
}
```

### 3.3 The artifact — `scene.json` (schema_version 1)
Same idea as the old HTML's `M` (walls / glass / doors / zones / items), plus labels and theme. Field names below are the contract; the old HTML is not a source.
```jsonc
{
  "schema_version": 1,
  "source": {"file": "vijay2_run-1.dxf", "units": "mm"},
  "brand": "titan",
  "store_type": "eyewear",
  "size": [9710, 13234],
  "walls":  [{"o": [[x, y], ...], "h": []}],
  "glass":  [[440, 3345], [3645, 4384]],
  "doors":  [{"hx": 5284, "y": -144, "w": 900, "dir": -1, "main": true}],
  "zones":  {"RETAIL": [535, 0, 9175, 10796]},
  "items":  [{"id": "e40", "k": "titan_frames_full", "b": [8775, 4126, 9175, 6349], "f": "-x", "z": "RETAIL",
              "recipe": "wall_unit", "sub_brand": "TITAN", "height_mm": 2400,
              "display_name": "Titan frames, full wall unit", "header_text": "TITAN"}],
  "theme":  { /* copy of brand_kits/titan.json */ },
  "assumptions": [],
  "warnings": ["2 blocks rendered as generic_box"]
}
```

---

## 4. Tech stack

| Part | Tech |
|---|---|
| Backend | Python 3.11+, FastAPI, uvicorn, `ezdxf`, `shapely`, `pydantic`, `python-dotenv`, `anthropic` |
| Frontend | Plain HTML + ES-module JavaScript, three.js (pinned version) |
| Tests | `pytest` |

`.env` (never commit; provide `.env.example`):
```
ANTHROPIC_API_KEY=
CLAUDE_MODEL=            # a current Claude model ID from docs.claude.com
STORE3D_MAX_UPLOAD_MB=20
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
│   │   ├── cache.py             # step 3: name cache read/write
│   │   ├── ai.py                # steps 4 + 6: ALL Claude calls live here
│   │   ├── prompts.py           # system prompts + allowed vocabularies
│   │   ├── validate.py          # step 5: pydantic models + sanity checks
│   │   ├── brand.py             # step 6: load/create brand kits
│   │   ├── scene.py             # step 7: merge → scene.json (+ pydantic model)
│   │   ├── pipeline.py          # dxf_to_scene(): runs steps 1–7
│   │   └── api.py               # FastAPI router
│   ├── data/
│   │   ├── name_cache.json
│   │   └── brand_kits/          # default.json, titan.json
│   ├── main.py
│   ├── tests/
│   ├── samples/                 # small sample DXFs + example scene.json outputs
│   └── requirements.txt / pyproject.toml
├── frontend/
│   ├── index.html               # upload page
│   ├── app.js
│   ├── viewer/
│   │   ├── StoreViewer.js       # load(scene), dispose()
│   │   ├── build.js             # floor, walls, glass, doors, zones
│   │   └── recipes.js           # recipe library: wall_unit, table_with_chairs, counter, …
│   └── style.css
├── tools/                       # inspect_dxf.py, poc.py
├── logs/ai_calls.jsonl
├── .env.example
└── README.md
```

---

## 6. Roadmap

### Phase 0 — Setup and references
- [x] **0.1** Folder structure, `requirements.txt`, venv instructions, `.env.example`, `.gitignore`.
- [~] **0.2** ~~Extract golden data from the HTML~~ — **dropped.** Everything must come from the DXF + Claude. No answer key is taken from the old hand-made HTML.
- [x] **0.3** `tools/inspect_dxf.py`: print layers, entity counts per layer, block names with sizes, text strings, `$INSUNITS`. Run on all 17 DXFs in `test_cases/` → `docs/dxf_survey.md` (list of every distinct layer and block name).

**Verify:** survey covers all 7 stores (17 DXFs in `test_cases/`).

---

### Phase 1 — Proof of concept: answer the core question ⭐
Goal: one script, `tools/poc.py`, that runs steps 1–7 on any DXF and writes `scene.json`. Minimal, no web server.

- [x] **1.1** `parse.py` (step 1): read DXF (path or bytes), check units (mm only; otherwise convert or reject), give every entity an `id`, compute rotated footprint bbox for INSERTs, explode nested blocks. Walls from closed LWPOLYLINEs; loose LINEs joined with `shapely.ops.polygonize`. Outline → `size`; shift origin to (0,0).
- [ ] **1.2** `digest.py` (step 2): build the compact digest (Section 3, row 2). Print its token estimate.
- [ ] **1.3** `prompts.py` + `ai.py` (step 4): Claude call 1 exactly as in 3.1, using tool use / structured output. Timeout + 1 retry. Log tokens/time to `logs/ai_calls.jsonl`.
- [ ] **1.4** `validate.py` (step 5): pydantic models; unknown recipe or bad height → `generic_box` + warning.
- [ ] **1.5** `brand.py` (step 6): load `brand_kits/<brand>.json`; if missing, Claude call 2 creates it from brand name + sub-brands found + store type. No seeding from the HTML.
- [ ] **1.6** `scene.py` (step 7): merge → `scene.json` (3.3).
- [ ] **1.7** Minimal render check: a bare `tools/poc_view.html` that draws every item as a coloured box of its `height_mm` with its `display_name` — just to see the result.
- [ ] **1.8** **Evaluation** on all 17 DXFs in `test_cases/` → `docs/poc_results.md`:
  - **Geometry (code checks, no answer key):** every item inside the outline; no overlapping items; walls form closed shapes; entity counts match the DXF; size looks sane.
  - **Label accuracy:** I list Claude's `display_name / recipe / sub_brand / height` for a few files; you mark each right/wrong → accuracy number for the paper.
  - **Coverage:** % of items not `generic_box`, per store.
  - **Stability:** same file 3 runs → same labels?
  - **Cost:** tokens in/out and seconds per file.

**Verify / decision point:** I review `poc_results.md`. If good → continue. If not → we adjust prompt / digest before building anything else.

---

### Phase 2 — Name cache
- [ ] **2.1** `cache.py` (step 3): after validation, save every block/layer answer to `data/name_cache.json` (key = name, value = spec + source + date).
- [ ] **2.2** Pipeline only sends **unknown** names to Claude. If nothing is unknown, call 1 is skipped.
- [ ] **2.3** Allow manual overrides in the cache (a `"locked": true` flag that Claude can't overwrite).

**Verify:** second run of the same DXF makes **zero** Claude calls; a new store only sends its new names. With no API key, the pipeline still runs using cache + `generic_box`.

---

### Phase 3 — Renderer with recipe library
- [ ] **3.1** Write `viewer/StoreViewer.js` + `build.js` (three.js, pinned version) with `viewer.load(scene)`. Written fresh from `scene.json`, not ported from the old HTML.
- [ ] **3.2** `recipes.js`: one generic recipe per entry in the recipe list (`wall_unit`, `table_with_chairs`, `chair`, `basin`, `counter`, …) reading only from the item (`height_mm`, `header_text`, `sub_brand` colour from `scene.theme`) — no brand names or block names hard-coded.
- [ ] **3.3** `generic_box` recipe: labelled box sized to footprint and `height_mm`.
- [ ] **3.4** Remove vijay2 magic numbers (`CX`, `CZ`, shadow bounds, `WALL_H`, `13300` in mini-plan) → compute from `scene.size` / `scene.theme`.
- [ ] **3.5** Keep the existing look and controls: views, walk-through, click-to-inspect (shows `display_name`, zone, size).

**Verify:** `scene.json` from Phase 1 renders for several stores with no code change; visual check of all 17 DXFs.

---

### Phase 4 — API + upload page
- [ ] **4.1** `api.py`: `POST /api/scene` (multipart `.dxf`, optional `brand`), `GET /api/health`, `GET /api/brands`. Clear errors: not a DXF / unsupported units / no walls found / AI unavailable (still returns scene with warnings).
- [ ] **4.2** `main.py` serves API + `frontend/`.
- [ ] **4.3** `index.html` + `app.js`: drag-and-drop, progress, errors, 3D view, brand dropdown (re-theme without re-upload), "Download scene.json", "Load saved scene.json", "Load sample".
- [ ] **4.4** Show `assumptions` and `warnings` in a small side panel.

**Verify:** `uvicorn main:app --reload`, upload 3 different stores; upload a `.txt` → clean error.

---

### Phase 5 — Packaging for reuse
- [ ] **5.1** `pyproject.toml`: `pip install ./backend` → `from store3d import dxf_to_scene, router`.
- [ ] **5.2** All settings via a config object (API key, model, cache path, brand kit folder) — no globals.
- [ ] **5.3** `examples/viewer_only.html` (~15 lines) loads a saved `scene.json`.
- [ ] **5.4** `examples/use_as_library.py` and `examples/mount_in_fastapi.py`.
- [ ] **5.5** `README.md`: setup, run, the pipeline diagram, the three ways to plug in, how to add a brand kit, how to add a recipe.

**Verify:** fresh venv + empty folder, follow only the README, it works.

---

### Phase 6 (optional) — Retail rules + layout options
Only when asked.
- [ ] **6.1** `rules.py`: retail rules as plain `shapely` functions (entrance clear 1.8 m, main aisle 1.2 m, 0.9 m between fixtures, 1 m in front of wall units/doors, 1.5 m in front of till, till visible from entrance, floor fixtures ≤ 1.4 m, sub-brand blocks together, …). Defined from retail practice, not from the old HTML.
- [ ] **6.2** Rule panel for the uploaded layout.
- [ ] **6.3** Multiple runs uploaded together → shown as options.
- [ ] **6.4** (Stretch) Claude call 3: proposes new positions as JSON → `rules.py` checks → failures sent back → max 3 rounds. Code has the final say.

**Verify:** rule report runs on all 17 DXFs and each result is explainable.

---

## 7. Rules for Claude Code while building

- Simple, readable code first. Comments explain *why*.
- All Claude API code in `ai.py`; all prompts in `prompts.py`.
- Never send the raw DXF to Claude — only the digest. Never accept coordinates from Claude (Phases 1–5).
- Every Claude reply is validated before use; failure falls back to `generic_box`, never crashes.
- Every phase ends with passing tests and a runnable demo.
- Don't commit `.env`, large DXFs or `node_modules`.

---

## 8. Progress log

| Date | Task | Note |
|---|---|---|
| 2026-11-25 | 0.1 | Folders, requirements, .env.example, .gitignore, venv; DXFs copied to test_cases/ (17 files) |
| 2026-11-25 | 0.2 | Dropped: no data taken from the old HTML |
| 2026-11-25 | 0.3 | tools/inspect_dxf.py + docs/dxf_survey.md (17 files, all mm) |
| 2026-11-25 | 1.1 | parse.py + tests/test_parse.py: 88 tests pass on all 17 DXFs |
| | | |
