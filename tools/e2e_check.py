"""End-to-end check of the upload page in a real browser (needs the DXFs in test_cases/ and a cached brand
so no Claude calls are made: run tools/poc.py on the file once first, or accept a one-time cost).

  python tools/e2e_check.py            # starts the server itself, saves screenshots to docs/phase4_screens/
"""
import json
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "docs" / "phase4_screens"


def free_port():
    import socket
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


PORT = free_port()                                  # never collide with another service on this machine
CHROME_FLAGS = ["--no-sandbox", "--use-angle=swiftshader", "--enable-unsafe-swiftshader", "--ignore-gpu-blocklist"]


opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))      # never go through a proxy for localhost


def wait_for_server():
    for _ in range(60):
        try:
            opener.open(f"http://127.0.0.1:{PORT}/api/health", timeout=1)
            return
        except Exception:
            time.sleep(0.5)
    raise SystemExit("server did not start")


def main():
    from playwright.sync_api import sync_playwright
    OUT.mkdir(parents=True, exist_ok=True)
    server = subprocess.Popen([sys.executable, "-m", "uvicorn", "main:app", "--port", str(PORT)], cwd=ROOT / "backend",
                              stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    results = []
    try:
        wait_for_server()
        with sync_playwright() as p:
            browser = p.chromium.launch(executable_path="/usr/bin/google-chrome", args=CHROME_FLAGS)
            page = browser.new_page(viewport={"width": 1400, "height": 850}, accept_downloads=True)
            errors = []
            page.on("pageerror", lambda e: errors.append(str(e)))
            page.goto(f"http://127.0.0.1:{PORT}/")
            page.screenshot(path=OUT / "1_upload.png")

            # 1. a .txt is rejected with a clear message
            (OUT / "notes.txt").write_text("not a plan")
            page.set_input_files("#file", str(OUT / "notes.txt"))
            page.click("#go")
            page.wait_for_selector("#error:not([hidden])")
            results.append(("txt upload -> error shown", "DXF" in page.inner_text("#error-title")))
            page.screenshot(path=OUT / "2_error_txt.png")
            (OUT / "notes.txt").unlink()

            # 2. a real plan
            page.click("#error-close")
            page.set_input_files("#file", str(ROOT / "test_cases" / "vijay2_run-1.dxf"))
            page.click("#go")
            page.wait_for_selector("#progress:not([hidden])")
            page.screenshot(path=OUT / "3_progress.png")
            page.wait_for_selector("#result:not([hidden])", timeout=240000)
            page.wait_for_timeout(1500)
            results.append(("result shown", page.inner_text("#brand-name") != ""))
            results.append(("fixtures listed", "fixtures" in page.inner_text("#brand-sub")))
            page.screenshot(path=OUT / "4_result.png")

            # 3. views, walls, inspect, download
            page.click("[data-view=walk]")
            page.wait_for_timeout(800)
            page.screenshot(path=OUT / "5_walk.png")
            page.click("[data-view=iso]")
            page.select_option("#walls", "low")
            page.wait_for_timeout(800)
            canvas = page.locator("#stage canvas")
            box = canvas.bounding_box()
            for fx, fy in [(0.45, 0.55), (0.5, 0.6), (0.4, 0.5), (0.55, 0.5), (0.35, 0.6), (0.6, 0.65)]:
                page.mouse.click(box["x"] + box["width"] * fx, box["y"] + box["height"] * fy)
                page.wait_for_timeout(250)
                if "mm" in page.inner_text("#inspect"):
                    break
            results.append(("click-to-inspect", "mm" in page.inner_text("#inspect")))
            page.screenshot(path=OUT / "6_inspect.png")
            with page.expect_download() as d:
                page.click("#download")
            saved = OUT / d.value.suggested_filename
            d.value.save_as(saved)
            scene = json.loads(saved.read_text())
            results.append(("download is a scene.json", scene["schema_version"] == 1 and len(scene["items"]) > 0))
            saved.unlink()

            # 4. load a saved scene without the server
            page.click("#again")
            (OUT / "saved.scene.json").write_text(json.dumps(scene))
            page.set_input_files("#load", str(OUT / "saved.scene.json"))
            page.wait_for_selector("#result:not([hidden])")
            results.append(("load saved scene.json", page.inner_text("#brand-name") == scene["brand"]["name"]))
            (OUT / "saved.scene.json").unlink()
            results.append(("no page errors", not errors))
            if errors:
                print("page errors:", errors)
            browser.close()
    finally:
        server.terminate()
    for name, ok in results:
        print(("PASS" if ok else "FAIL"), name)
    sys.exit(0 if all(ok for _, ok in results) else 1)


if __name__ == "__main__":
    main()
