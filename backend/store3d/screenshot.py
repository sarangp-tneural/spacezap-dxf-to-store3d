"""Render a scene.json to PNG screenshots with the real 3D viewer (headless Chrome via Playwright).

Used by the self-check (selfcheck.py) and by tools/screenshot.py. The frontend folder is served from a tiny
local web server; the scene is handed over from memory, so nothing is written to disk.
"""
import functools
import json
import shutil
import threading
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

# view -> wall mode. Low walls let the camera see into the store; the front view keeps them (shopfront).
DEFAULT_VIEWS = {"iso": "low", "top": "low", "front": "full", "walk": "full"}
CHROME_FLAGS = ["--no-sandbox", "--use-angle=swiftshader", "--enable-unsafe-swiftshader", "--ignore-gpu-blocklist"]


class ScreenshotError(Exception):
    pass


def start_server(scene, frontend_dir):
    """Serve the frontend folder, plus /scene.json from memory. Returns (server, base_url)."""
    body = json.dumps(scene).encode()

    class Handler(SimpleHTTPRequestHandler):
        def do_GET(self):
            if self.path.split("?")[0] == "/scene.json":
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
            else:
                super().do_GET()

        def log_message(self, *args):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), functools.partial(Handler, directory=str(frontend_dir)))
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server, f"http://127.0.0.1:{server.server_address[1]}"


def take_screenshots(scene, frontend_dir, views=None, size=(1200, 800), timeout_ms=90000):
    """Returns {view: PNG bytes}. `frontend_dir` holds viewer.html and viewer/*.js (Config.frontend_dir).
    Raises ScreenshotError if the viewer files, the browser or the page are not available."""
    if not frontend_dir or not (Path(frontend_dir) / "viewer.html").is_file():
        raise ScreenshotError("the viewer files were not found; set STORE3D_FRONTEND_DIR to the frontend folder")
    try:
        from playwright.sync_api import sync_playwright
    except ImportError as err:
        raise ScreenshotError(f"playwright is not installed: {err}")
    views = views or DEFAULT_VIEWS
    server, base = start_server(scene, frontend_dir)
    shots = {}
    try:
        with sync_playwright() as p:
            chrome = shutil.which("google-chrome") or shutil.which("chromium") or shutil.which("chromium-browser")
            try:
                browser = p.chromium.launch(executable_path=chrome, args=CHROME_FLAGS) if chrome \
                    else p.chromium.launch(args=CHROME_FLAGS)
            except Exception as err:
                raise ScreenshotError(f"could not start a browser: {err}")
            try:
                for view, walls in views.items():
                    page = browser.new_page(viewport={"width": size[0], "height": size[1]})
                    errors = []
                    page.on("pageerror", lambda e: errors.append(str(e)))
                    page.goto(f"{base}/viewer.html?scene=/scene.json&view={view}&walls={walls}")
                    try:
                        page.wait_for_function("window.__ready === true || window.__error", timeout=timeout_ms)
                    except Exception:
                        raise ScreenshotError(f"viewer did not become ready ({view}); page errors: {errors}")
                    if page.evaluate("window.__error || null"):
                        raise ScreenshotError(f"viewer error: {page.evaluate('window.__error')}")
                    page.wait_for_timeout(500)                               # let a few frames render
                    shots[view] = page.locator("#stage canvas").screenshot()
                    page.close()
            finally:
                browser.close()
    finally:
        server.shutdown()
    return shots
