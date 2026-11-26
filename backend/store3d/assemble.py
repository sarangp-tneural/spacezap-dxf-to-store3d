"""Fill the fixed page template with DATA + the brand's saved components and fixtures. Code only, no LLM.

Module order inside the page:  imports, DATA, core (helpers), helper components, COMPONENTS, FIXTURES, main (scene).
A fixture is `function build(f) {...}` and runs at module scope, so it can use every core helper by name.
"""
import json
from pathlib import Path

TEMPLATE_DIR = Path(__file__).parent / "template"
DEFAULT_ACCENT = ("#a24d61", "#e9a9b4")


def read(name):
    return (TEMPLATE_DIR / name).read_text(encoding="utf-8")


def js_string(value):
    return json.dumps(value).replace("</", "<\\/")          # never let data close the <script>


def fixture_entry(block_key, js):
    return f"FIXTURES[{js_string(block_key)}] = ({js.strip().rstrip(';')});"


def components_source(components):
    """-> (helpers JS, `const COMPONENTS = ...` JS). Shared by the page and the previews."""
    comps = {"materials": [], "storefront": None, "floor": None}
    helpers = []
    for c in components:
        if c["kind"] == "helper":
            helpers.append(f"// helper: {c['name']}\n{c['js']}")
        elif c["kind"] == "materials":
            comps["materials"].append(f"({c['js'].strip().rstrip(';')})")
        else:
            comps[c["kind"]] = f"({c['js'].strip().rstrip(';')})"
    components_js = ("const COMPONENTS = { materials: [" + ", ".join(comps["materials"]) + "], storefront: "
                     + (comps["storefront"] or "null") + ", floor: " + (comps["floor"] or "null") + " };")
    return "\n".join(helpers), components_js


def module_source(data, fixtures, components):
    """fixtures: {block: row with builder_js}. components: rows from db.get_components()."""
    helpers, components_js = components_source(components)
    used = {f["block"] for f in data["fixtures"]}
    fixtures_js = "const FIXTURES = {};\n" + "\n".join(fixture_entry(k, v["builder_js"]) for k, v in fixtures.items() if k in used)
    return "\n".join([
        read("imports.js"),
        "const DATA = " + js_string(data) + ";",
        read("core.js"),
        helpers,
        components_js, fixtures_js,
        read("main.js"),
    ])


def render_page(data, fixtures, components, profile=None):
    """Labels come from the saved fixture names. Returns the finished HTML."""
    profile = profile or {}
    palette = profile.get("palette") or {}
    data = dict(data)
    data["fixtures"] = [dict(f, label=(fixtures.get(f["block"]) or {}).get("name") or f["label"]) for f in data["fixtures"]]
    sections = {k: dict(v) for k, v in data["sections"].items()}
    overrides = profile.get("sections") or {}
    for layer, v in sections.items():
        v.update({k: x for k, x in (overrides.get(layer) or {}).items() if k in ("name", "color")})
    data["sections"] = sections
    data["brand"] = dict(data["brand"], sign=profile.get("sign") or {})
    name = data["brand"]["name"]
    html = read("page.html")
    for key, value in {"{{TITLE}}": f"{name} store – 3D model", "{{BRAND}}": name.upper(),
                       "{{SUB}}": profile.get("tagline") or "3D store plan", "{{ACCENT}}": palette.get("accent") or DEFAULT_ACCENT[0],
                       "{{ACCENT2}}": palette.get("accent2") or DEFAULT_ACCENT[1]}.items():
        html = html.replace(key, value.replace("<", "&lt;"))
    return html.replace("/*@MODULE@*/", module_source(data, fixtures, components))
