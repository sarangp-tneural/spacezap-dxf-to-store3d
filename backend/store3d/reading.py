"""Step 1 of a run: HOW TO READ the drawing, decided by the agent (Claude Agent SDK), checked by code.

The agent gets the drawing's inventory (layers, blocks, texts; about 2K tokens, never the raw DXF) and answers with
a reading: a role for every layer, a kind for every block (fixture / container / door / symbol / ignore) and the facts
it can see. Code applies the reading, measures the result and sends problems back (e.g. "only 4 fixtures read although
you said the model holds furniture: open the container blocks"). A reading that passes is cached by the drawing's
fingerprint (same layer and block names = same drawing convention), so later plans from the same source cost nothing.
"""
import json

from .cache import DesignCache
from .config import Config
from .interpret import check_geometry, describe_problems, normalise
from .inventory import build_inventory, fingerprint
from .parse import DxfError, build_geometry, load_doc, parse_dxf
from .prompts import INTERPRET_TEMPLATE, interpret_message

MIN_FIXTURES = 6               # fewer than this read from a drawing that says it has fixtures: send it back
MAX_SUBMITS = 3                # readings the agent may submit; the last one is used even if code still has doubts
SERVER = "reading"

INSTRUCTIONS = INTERPRET_TEMPLATE.replace("Reply with the JSON only.", "").rstrip() + """

HOW TO ANSWER: call the tool submit_reading once with reading_json = a JSON string of this shape:
{"layers":[{"layer":"..","role":"..","read_as":"..","thickness_mm":0}], "blocks":[{"block":"..","kind":".."}],
 "store_layer":".." or null, "facts":{"brand":"","store_type":"","stated_area_sqm":null,"rooms":[],"front_side":"-y"},
 "fixtures_present":true, "notes":""}
The tool applies your reading to the drawing and replies with what it found, or with problems to fix; then submit again.
A block placed once that is the size of the whole store, or that holds many other blocks and shapes, is a container:
the furniture is inside it. Do not use any other tool and do not explain at length."""


class State:
    def __init__(self):
        self.interp, self.problems, self.items, self.attempts = None, [], 0, 0


def build_server(state, inventory, doc, emit):
    from claude_agent_sdk import create_sdk_mcp_server, tool

    @tool("submit_reading", "Submit how to read the drawing; returns what the code found, or the problems to fix.", {"reading_json": str})
    async def submit_reading(args):
        state.attempts += 1
        try:
            reply = json.loads(args["reading_json"])
            interp = normalise(reply, inventory)
        except (ValueError, KeyError, TypeError) as err:
            return {"content": [{"type": "text", "text": f"REJECTED: the reading is not valid ({err}). Send the JSON shape from the instructions."}]}
        try:
            geo = build_geometry(parse_dxf(doc, interp), None, interp)
            problems = check_geometry(geo, interp)
            n = len(geo["items"])
            if interp.get("fixtures_present") and n < MIN_FIXTURES:
                problems.append(f"you said fixtures are present but only {n} were read; look for furniture inside blocks placed once "
                                f"(containers) and for layers that hold fixture shapes")
            found = f"{n} fixtures, {len(geo['walls'])} wall shapes, {len(geo['doors'])} doors, {len(geo['partitions'])} partitions, size {geo['size']} mm"
            by_block = {}
            for it in geo["items"]:
                by_block[it["block"]] = by_block.get(it["block"], 0) + 1
            found += "; blocks read as fixtures: " + (", ".join(f"{b} x{c}" for b, c in list(by_block.items())[:15]) or "none")
        except DxfError as err:
            problems, found, n = [str(err)], "nothing readable", 0
        state.interp, state.problems, state.items = interp, problems, n
        emit({"type": "progress", "kind": "info", "message": f"reading #{state.attempts}: {found}"})
        if problems and state.attempts < MAX_SUBMITS:
            return {"content": [{"type": "text", "text": f"Found: {found}\nPROBLEMS (fix and submit again):\n{describe_problems(problems)}"}]}
        suffix = "" if not problems else "\nSome doubts remain (" + "; ".join(problems) + "), but this was your last attempt."
        return {"content": [{"type": "text", "text": f"ACCEPTED. Found: {found}{suffix}"}]}

    return create_sdk_mcp_server(SERVER, tools=[submit_reading])


def read_plan(dxf_bytes, brand_name, emit, cancel, run_agent):
    """-> (interpretation or None, usage, how) with how in cached | agent | keywords. None means: use layer-name keywords.
    run_agent(prompt, server, system, ...) is agent._run_agent (passed in to avoid a circular import)."""
    import asyncio
    usage = {"tokens_in": 0, "tokens_out": 0, "cost_usd": 0.0}
    doc = load_doc(dxf_bytes)
    inventory = build_inventory(doc)
    fp = fingerprint(inventory)
    cache = DesignCache(Config().cache_dir)
    cached = cache.get_interpretation(fp)
    if cached:
        emit({"type": "progress", "kind": "info", "message": "Using the saved reading of this drawing style (no tokens)"})
        return cached, usage, "cached"
    emit({"type": "progress", "kind": "info", "message": "The agent is reading how this drawing is organised"})
    state = State()
    prompt = interpret_message(inventory, None, None, brand_name or None) + "\n\nSubmit your reading with submit_reading."
    try:
        usage = asyncio.run(run_agent(prompt, build_server(state, inventory, doc, emit), emit, cancel, system=INSTRUCTIONS,
                                      server_name=SERVER, builtin=[], max_turns=8, budget=1.5))
    except Exception as err:
        emit({"type": "progress", "kind": "error", "message": f"the reading step failed ({type(err).__name__}: {err}); falling back to layer-name keywords"})
        return None, usage, "keywords"
    if state.interp is None:
        emit({"type": "progress", "kind": "error", "message": "the agent did not submit a reading; falling back to layer-name keywords"})
        return None, usage, "keywords"
    if not state.problems:
        cache.put_interpretation(fp, state.interp)
    return state.interp, usage, "agent"
