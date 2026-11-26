"""Agent mode: let Claude (Claude Agent SDK) read the DXF, write the three.js code, run it and fix its own mistakes.

Each job gets a folder  <jobs_dir>/<id>/  holding store.dxf; the agent must write output/store3d.html there.
Roughly $1-2 and 5-10 minutes per run. Needs ANTHROPIC_API_KEY.
"""
import asyncio
import os
import queue
import re
import threading
import uuid
from pathlib import Path

MODEL = os.environ.get("AGENT_MODEL", "claude-opus-5-5")
JOBS_DIR = Path(os.environ.get("STORE3D_JOBS_DIR", Path(__file__).resolve().parents[2] / "jobs"))

PROMPT = """The file store.dxf is a 2D CAD plan of a store. The brand is {brand}.
Create a 3D model of it as ONE self-contained HTML file (three.js) saved as output/store3d.html.
Read the DXF with ezdxf, place every fixture at its real position and size.
Search the web for the brand's store design to choose fixtures and finishes.
Load three.js from a CDN (jsdelivr, an exact version) and include orbit controls so the model can be explored."""


def new_job(dxf_bytes):
    job_id = uuid.uuid4().hex[:12]
    folder = JOBS_DIR / job_id
    (folder / "output").mkdir(parents=True)
    (folder / "store.dxf").write_bytes(dxf_bytes)
    return job_id


def result_path(job_id):
    if not re.fullmatch(r"[0-9a-f]{12}", job_id):
        return None
    return JOBS_DIR / job_id / "output" / "store3d.html"


def _describe(msg):
    """One short line for the UI from an SDK message, or None."""
    from claude_agent_sdk import AssistantMessage, ResultMessage
    if isinstance(msg, AssistantMessage):
        for block in msg.content:
            name = type(block).__name__
            if name == "ToolUseBlock":
                inp = getattr(block, "input", {}) or {}
                detail = inp.get("command") or inp.get("file_path") or inp.get("query") or ""
                return f"{block.name}: {str(detail)[:140]}"
            if name == "TextBlock" and block.text.strip():
                return block.text.strip().splitlines()[0][:160]
    if isinstance(msg, ResultMessage):
        return "finished" if not msg.is_error else f"error: {msg.result}"
    return None


async def _run(job_id, brand, emit):
    from claude_agent_sdk import ClaudeAgentOptions, query
    folder = JOBS_DIR / job_id
    options = ClaudeAgentOptions(
        model=MODEL, cwd=str(folder),
        allowed_tools=["Read", "Write", "Bash", "WebSearch"],
        permission_mode="acceptEdits",
    )
    async for msg in query(prompt=PROMPT.format(brand=brand or "unknown (infer it from the plan)"), options=options):
        line = _describe(msg)
        if line:
            emit({"type": "progress", "message": line})


def run_job(job_id, brand):
    """Run the agent in a thread; yield events: progress / result / error. Blocking generator for StreamingResponse."""
    events = queue.Queue()

    def work():
        try:
            asyncio.run(_run(job_id, brand, events.put))
            if result_path(job_id).exists():
                events.put({"type": "result", "url": f"/api/agent/{job_id}/store3d.html"})
            else:
                events.put({"type": "error", "message": "the agent finished without writing output/store3d.html"})
        except Exception as err:
            events.put({"type": "error", "message": f"{type(err).__name__}: {err}"})
        finally:
            events.put(None)

    threading.Thread(target=work, daemon=True).start()
    while True:
        try:
            event = events.get(timeout=10)
        except queue.Empty:
            yield {"type": "ping"}
            continue
        if event is None:
            return
        yield event
