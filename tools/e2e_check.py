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

            # 3b. the rule panel (6.2): nine rules, a score, and a click outlines the fixtures involved
            results.append(("rule panel lists 9 rules", page.locator("#rules .rule").count() == 9))
            results.append(("rule score shown", "pass" in page.inner_text("#rules-score")))
            failing = page.locator("#rules .rule.fail:not([disabled])")
            failing.first.click()
            results.append(("clicking a rule outlines fixtures", page.evaluate("window.__store3d.viewer.highlights.length") > 0))
            page.screenshot(path=OUT / "7_rules.png")
            failing.first.click()
            results.append(("clicking again clears the outline", page.evaluate("window.__store3d.viewer.highlights.length") == 0))

            # 3c. several plans at once = layout options (6.3)
            page.click("#again")
            page.set_input_files("#file", [str(ROOT / "test_cases" / f"vijay2_run-{n}.dxf") for n in (1, 2, 3)])
            page.click("#go")
            page.wait_for_selector("#result:not([hidden])", timeout=240000)
            page.wait_for_selector("#option-list .option")
            results.append(("3 plans -> 3 option cards", page.locator("#option-list .option").count() == 3))
            page.click("#option-list .option:nth-child(2)")
            page.wait_for_timeout(1200)
            results.append(("choosing an option shows that plan", "vijay2_run-2" in page.inner_text("#brand-sub")))
            page.locator("#compare summary").click()
            results.append(("comparison table has a row per rule + a total", page.locator("#compare-table tr").count() == 11))
            page.screenshot(path=OUT / "8_options.png")

            # 3d. "Suggest a better layout" (6.4): the server answer is replayed from a saved live run, so this costs nothing
            proposal = ROOT / "scenes" / "vijay2_run-1.proposal.scene.json"
            if proposal.exists():
                body = json.dumps({"type": "progress", "stage": "layout", "message": "Round 1 of 3"}) + "\n" + \
                       json.dumps({"type": "result", "scene": json.loads(proposal.read_text()), "info": {"calls": 3}}) + "\n"
                page.route("**/api/layout/stream", lambda route: route.fulfill(body=body, content_type="application/x-ndjson"))
                page.click("#option-list .option:nth-child(1)")
                page.wait_for_timeout(800)
                page.click("#improve")
                page.wait_for_function("document.querySelectorAll('#option-list .option').length === 4", timeout=20000)
                results.append(("proposal appears as a 4th option", "AI proposal" in page.inner_text("#option-list .option:nth-child(4)")))
                results.append(("proposal banner shows the score change", "→" in page.inner_text("#error")))
                page.screenshot(path=OUT / "9_proposal.png")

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
