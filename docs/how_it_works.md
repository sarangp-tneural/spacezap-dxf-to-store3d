# How Store3D works, step by step

This explains, in plain language, everything that happens from the moment you give Store3D a DXF file and fill in the form, until you see the 3D store. No programming knowledge is needed.

**The one rule behind everything:** *Claude designs, code measures and draws.*
Claude decides what the store is (brand, colours, what each fixture looks like). Ordinary code does everything that needs exact numbers (reading the plan, measuring, placing, checking, drawing). Claude never writes coordinates or code, so it cannot put a shelf inside a wall by mistake.

---

## The form: what you can give it

| Input | Required? | What it does |
|---|---|---|
| **DXF file(s)** | Yes | The store plan. Giving several plans of the same store makes them *layout options* to compare. |
| **Brand hint** | No | A few words such as "Titan Eye+". Helps Claude when the plan has no obvious brand clues. |
| **Brand guidelines** (.txt or .md) | No | Your own brand rules (colours, materials, tone). Sent to Claude as extra instructions. |
| **Self-check** (checkbox) | No | After the 3D store is built, Claude looks at screenshots of it and fixes visible problems. Slower, uses more AI. |

There are also two buttons you may use later: **Regenerate designs** (ask Claude again for every fixture) and **Load a saved scene.json** (skip all the steps below and just show a store you saved before).

---

## Step 1: The browser sends your files

When you press **Create 3D store**, the page sends each DXF to the server, together with the brand hint, the guidelines and the checkbox choices. The page then shows a progress screen and a timer. The server sends back a running list of what it is doing, so you are never staring at a blank page.

If you gave several DXFs, they are built one after another. The later ones are quicker because of the design memory described in Step 8.

## Step 2: The server checks the upload

Before spending any AI money, the server does cheap checks and refuses early with a clear message:

- Not a `.dxf` file: "That is not a DXF file."
- Too large (the limit is set in the configuration).
- Unreadable guidelines (must be plain text).
- The plan has an unsupported unit, or contains no walls: "Unsupported units" / "No walls found."

## Step 3: Reading the plan (no AI)

A DXF is a technical drawing: lines, polylines, and named *blocks* (a block is a reusable symbol, for example "one shelf unit", placed many times). The code reads it like this:

1. **Units.** It works out whether the drawing is in millimetres, centimetres, metres or inches, and converts everything to millimetres.
2. **Origin.** It moves the drawing so that the corner of the store outline is at 0, 0.
3. **Walls.** It turns wall lines and polylines into wall shapes. Where a wall is drawn as two outlines (an inner and an outer edge), it keeps the thickness between them and removes the inner outline, so a wall does not become a solid slab.
4. **Columns, partitions, doors and glass.** It finds the pillars, the half-height partitions, the door openings and the shopfront glass.
5. **Front of the store.** It works out which side is the shopfront (where the main entrance is), so customers "come in" from the right side and the camera views start from there.
6. **Fixtures.** Every placed block that is not a wall is a fixture. The code measures its true footprint (width and depth, before rotation), its position, which way it faces, and whether it stands against a wall.
7. **Text on the plan.** Text labels in the drawing are collected, because they often name rooms or brands.

## Step 4: Writing a short summary for Claude (the "digest")

A real DXF can be enormous, and Claude does not need all of it. The code boils the plan down to a digest of about 1,500 to 1,900 tokens (a few paragraphs of text), containing:

- the **layers** (the drawing's folders, such as "EE", "MINIMAL", "WALLS"),
- the **block types** with their sizes and how many of each,
- the **fixture positions**, as relative information (against a wall, near the door),
- the **doors**, the **front side** and the **text labels**,
- plus your **brand hint** and **guidelines**, if you gave them.

## Step 5: Do we already know this brand? (the design memory)

Before calling Claude, the server looks in its **design cache** (a folder of readable JSON files). If most of the plan's block names (at least 60%, at similar sizes) are already stored for a known brand, the server recognises the brand. In that case:

- it **skips the big "brand and theme" question** and reuses the stored brand, theme and zones,
- it only asks Claude about blocks it has **never designed before**,
- if there is nothing new to ask and no API key is set, it still works, entirely from memory.

This is why a second plan of the same store is fast and cheap, and why fixtures look the same from one plan to the next.

## Step 6: Claude call 1, the "global" call (new brands only)

Claude receives the digest and answers, in a strict structured format (not free text):

- **Brand and store type** (for example "Tanishq, jewellery retail store") with a **confidence** number. You see this as "Brand confidence 55%".
- **Theme:** wall colour, floor colour, wall height, glass height, sub-brand colours, shopfront text.
- **Layer roles:** what each layer *is* (customer-facing display, back of house, staff, structure...).
- **Zones:** the named areas of the store (main floor, back of house, fitting room...).
- **Fixes for individual items:** for example "this one actually faces the other way".
- **Assumptions and warnings:** anything it had to guess, which the page lists for you.

## Step 7: Claude call 2, designing each fixture (several small calls at once)

For every block that is not in the cache, Claude designs what it looks like. It does not draw; it describes the fixture as a list of **parts** from a fixed vocabulary of eight shapes: *box, cylinder, shelves, text panel, wedge, sphere, ring, prism*. Each part has a size, a position in the fixture's own small coordinate system, a colour or material, and a facing direction. For example, a display counter might be "a box 1,200 x 600 x 900 for the body, a thin box on top for the glass, a text panel on the front".

Claude also gives each fixture:

- a **display name**,
- a **role** (wall unit, floor unit, till, seating, storage, equipment, other), used later by the retail rules.

How it is done safely:

- The blocks are split into **groups of six**, and the groups are sent **in parallel**. (A single huge request was rejected by the AI service, and Claude used to stop after one fixture; small groups with every block required fixed both.)
- Claude is forced to answer in a **JSON structure** that must contain every block in the group, with at least one part each.

## Step 8: Checking and repairing Claude's designs (no AI)

Claude's answer is never trusted blindly. The validator:

- clamps sizes and positions so parts stay inside the fixture's footprint,
- fixes missing or odd values (a missing height means full height; the fixture is raised to its tallest part),
- drops parts it cannot understand,
- if a fixture is hopeless, replaces it with a **plain labelled box** so the store is still complete,
- stores each good design in the design cache so it can be reused. Labelled-box fallbacks are never stored. A design you have **locked** is never overwritten.

## Step 9: Assembling the scene

The code now combines everything into one file, **scene.json**:

- the walls, columns, partitions, glass and doors, in real millimetres,
- the **zones**,
- every fixture placed at its exact position and facing, linked to its design,
- the theme, brand, assumptions and warnings,
- the store outline and which side is the front.

This file is the single source of truth. It can be downloaded, saved, loaded again later, or used by other programs.

## Step 10: The retail rules check (no AI)

The code now checks the layout against nine retail rules. The numbers live in a settings file (`rules.json`) so they can be tuned:

1. The entrance is clear.
2. A main aisle runs from the entrance into the store.
3. Walking gaps between floor fixtures are wide enough.
4. There is space in front of wall units.
5. There is space in front of doors.
6. There is space in front of the till.
7. The till can be seen from the entrance.
8. Floor fixtures are low enough to see across.
9. Fixtures of one sub-brand are kept together.

Each rule gets a pass, fail or "not applicable", plus a short reason and the list of fixtures involved. The result is stored in the scene as "5/9 rules met".

## Step 11: The optional self-check (only if ticked)

1. The server renders the store in a headless browser and takes screenshots from several angles.
2. Claude looks at them with a checklist (floating parts, fixtures sunk in walls, blocked front, wrong facing, odd colours) and says "ok" or lists problems.
3. If there are problems, Claude suggests fixes to *designs* and *facing directions* only. The code applies them, and also adds a code-based check (for example, "is something blocking the front?") because Claude alone sometimes misses things.
4. This repeats at most **two rounds**. The design cache is updated with the improved designs.

## Step 12: The result comes back, and the page draws it

The scene.json returns to the browser. The 3D viewer (three.js) then builds the store:

- the **floor** (tiled, each zone in its own colour) and the ground around the building,
- the **walls**, with fine edge lines, plus columns and partitions,
- the **glass shopfront** with thin frames, and **door markers** (green for the main entrance),
- every **fixture**, built from its parts,
- soft lighting with shadows and a background that follows light or dark mode.

What you can do on the page:

- Switch views: **3D**, **Plan** (top down), **Front**, **Walk** (first person, W A S D plus the mouse, or the on-screen arrow pad).
- Set **walls** to full, low or hidden.
- Turn **fixture labels** and **zone names** on or off.
- **Hover** a fixture to see its name; **click** it for size, sub-brand, zone and block.
- Read the **retail rules** panel and click a rule to outline the fixtures that break it.
- Read the **assumptions** and **warnings** lists, and the usage line (number of Claude calls and tokens).
- **Download scene.json**, **Regenerate designs**, or **Upload another plan**.

## Step 13: Several plans = layout options

If you uploaded several DXFs, each one becomes a card in the options strip with a mini plan drawing and its score. The card with the most rules passed is marked. **Compare the rules** shows a table with one row per rule and one column per option.

## Step 14: "Suggest a better layout" (optional, afterwards)

This is the one place where Claude proposes positions, and the code still has the final say:

1. Claude receives the current layout and the failed rules, and proposes **moves** for movable fixtures (at most 12).
2. For every move the code checks: inside the outline, not in a wall, column or partition, not overlapping another fixture. Wall units and fixtures that cannot move are left alone. Bad moves are thrown away.
3. The code re-scores the new layout against the nine rules.
4. This repeats up to **three rounds**. The best layout wins, and it is added as a new option so you can compare it with the original.

---

## Where each thing is stored

| What | Where |
|---|---|
| Design memory (fixtures per brand, brand themes) | the cache folder: `fixture_designs.json` and `brand_themes/<brand>.json` |
| Every Claude call (what was asked, tokens, time) | `ai_calls.jsonl` log |
| Your settings (API key, model, limits, cache folder) | `.env` / environment variables |
| The finished store | `scene.json` (download it from the page) |

## What costs money and what does not

- **Free (plain code):** reading the DXF, validating, building the scene, the rules, the 3D drawing, loading a saved scene.json.
- **Costs AI:** Claude call 1 (once per new brand), Claude call 2 (only for blocks not yet in the memory), the self-check, "Suggest a better layout", and "Regenerate designs".
- A first run for a brand-new brand takes about a minute. A repeat of a known brand can take a few seconds.

## What can go wrong, and what you see

| Problem | What happens |
|---|---|
| Not a DXF, wrong units, no walls, too large | A clear error message; nothing is built. |
| No API key | The store still builds from the cache. Unknown fixtures appear as labelled boxes, with a note on the upload page. |
| Claude gives a broken design | The validator repairs it, or uses a labelled box. A warning is listed. |
| Brand not recognised | Low "Brand confidence" and a warning. A brand hint helps. |
