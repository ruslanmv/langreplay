"""Optional browser smoke checks; install playwright and its Chromium browser first."""

from __future__ import annotations

import subprocess
import sys
import tempfile
import threading
from pathlib import Path

from playwright.sync_api import sync_playwright

from langreplay.ui.server import make_server


def main() -> None:
    with tempfile.TemporaryDirectory(prefix="langreplay-ui-") as directory:
        root = Path(directory)
        subprocess.run([sys.executable, "-m", "langreplay", "-C", str(root), "demo"], check=True, timeout=120)
        server = make_server(root, port=0)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        base = f"http://127.0.0.1:{server.server_address[1]}"
        try:
            with sync_playwright() as playwright:
                browser = playwright.chromium.launch()
                for width in (360, 390, 768, 1440):
                    context = browser.new_context(viewport={"width": width, "height": 850})
                    page = context.new_page()
                    page.goto(base + "/#/cases")
                    page.locator("main h1").wait_for()
                    assert page.locator("html").get_attribute("data-layout") == "classic"
                    page.get_by_role("button", name="Account and appearance").click()
                    page.get_by_role("menuitem", name="Appearance").click()
                    assert page.locator("html").get_attribute("data-layout") == "premium"
                    page.keyboard.press("Escape")
                    page.reload()
                    page.locator("main h1").wait_for()
                    assert page.locator("html").get_attribute("data-layout") == "premium"
                    for mode in ("premium", "classic"):
                        if mode == "classic":
                            page.get_by_role("button", name="Account and appearance").click()
                            page.get_by_role("menuitem", name="Appearance").click()
                            page.keyboard.press("Escape")
                        assert page.locator("html").get_attribute("data-layout") == mode
                        for route in ("cases", "runs", "builds", "docs/overview", "flow",
                                      "cases/ebook-return-wrong-format"):
                            page.goto(base + "/#/" + route)
                            page.locator("main h1").wait_for()
                            assert not page.locator("main .error").count(), route
                            assert page.evaluate(
                                "document.documentElement.scrollWidth <= window.innerWidth + 1"
                                " && document.querySelector('main').scrollWidth"
                                " <= document.querySelector('main').clientWidth + 1"
                            ), (width, mode, route)
                        page.locator(".step-comparison .original-side").first.wait_for()
                        page.locator(".step-comparison .candidate-side").first.wait_for()
                    context.close()
                browser.close()
        finally:
            server.shutdown()
            server.server_close()
            thread.join(timeout=10)


if __name__ == "__main__":
    main()
