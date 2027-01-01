"""Exercise the built Studio against a temporary local API and database.

Run after building the frontend, with Playwright installed in the backend environment.
Use --channel msedge for an installed Edge or omit it for Playwright Chromium.
"""
from __future__ import annotations

import argparse
import os
from pathlib import Path
import socket
import sys
from tempfile import TemporaryDirectory
import threading
from urllib.parse import urlsplit

from fastapi.staticfiles import StaticFiles
from playwright.sync_api import sync_playwright
import uvicorn

ROOT = Path(__file__).resolve().parents[1]


def exercise(browser, base: str) -> None:
    page = browser.new_page(viewport={"width": 1440, "height": 900}, service_workers="block")
    errors = []
    page.on("pageerror", lambda exc: errors.append(str(exc)))

    def offline(route):
        url = route.request.url
        if not url.startswith(base + "/"):
            return route.abort()
        path = urlsplit(url).path
        if path.startswith(("/api/solar/weather", "/api/solar/irradiance", "/api/map/search", "/api/map/buildings",
                            "/api/vision/", "/api/assistant/", "/api/advisor/", "/api/whatif/jobs")):
            return route.fulfill(status=503, content_type="application/json", body="{}")
        route.continue_()

    page.route("**/*", offline)
    page.goto(base + "/")
    page.locator("h1").first.wait_for()
    page.goto(base + "/studio/#/moi")
    page.get_by_text("Xem thử dự án mẫu", exact=True).click()
    back = page.get_by_title("Lưu và về danh sách dự án")
    page.get_by_text("Bồn nước", exact=True).first.wait_for()
    page.locator(".ed-confirm input").check()
    with page.expect_response("**/api/design/generate", timeout=120_000) as generation:
        page.get_by_text("Xếp tấm pin", exact=True).first.click()
    assert generation.value.ok, generation.value.status
    metrics = generation.value.json()["metrics"]
    assert metrics["panel_count"] > 0 and metrics["annual_energy_kwh"] > 0
    page.get_by_text("Đã xếp", exact=False).first.wait_for(timeout=120_000)
    with page.expect_response("**/api/design/electrical") as electrical:
        page.get_by_text("Điện", exact=True).first.click()
    assert electrical.value.ok
    results = page.locator(".electrical-result")
    results.wait_for()
    page.locator(".electrical-assumptions summary").click()
    page.get_by_label("Cáp DC tới inverter (mỗi cực)", exact=True).fill("33")
    results.wait_for(state="detached")
    with page.expect_response("**/api/design/electrical") as rerun:
        page.get_by_role("button", name="Thiết kế điện", exact=True).click()
    assert rerun.value.ok and rerun.value.request.post_data_json["home_run_m"] == 33
    results.wait_for()
    page.keyboard.press("Escape")
    page.get_by_text("Bàn giao", exact=True).first.click()
    with page.expect_response("**/api/design/verify") as verification:
        page.get_by_text("Chạy kiểm tra", exact=True).first.click()
    assert verification.value.ok and verification.value.json()["valid"]
    page.get_by_text("Báo cáo PDF", exact=True).first.click()
    report = page.get_by_role("dialog", name="Xem trước báo cáo")
    report.get_by_text("kWp", exact=False).first.wait_for()
    report.get_by_role("button", name="Đóng", exact=True).click()
    page.keyboard.press("Escape")
    back.click()
    sample = page.get_by_text("Dự án mẫu", exact=True).first
    sample.wait_for()
    page.reload()
    sample.click()
    back.wait_for()
    page.get_by_text("kWp", exact=False).first.wait_for()
    page.get_by_text("3D", exact=True).first.click()
    page.get_by_text("2D", exact=True).first.wait_for()
    # Let pending shader work overlap navigation and observe any late errors after unmount.
    page.wait_for_timeout(1800)
    back.click()
    sample.wait_for()
    page.wait_for_timeout(700)
    assert not errors, errors
    print(f"Studio OK: {metrics['panel_count']} panels, {metrics['annual_energy_kwh']} kWh/year")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dist", type=Path, default=ROOT / "frontend" / "dist")
    parser.add_argument("--channel", default=None)
    args = parser.parse_args()
    sys.path.insert(0, str(ROOT / "backend"))
    with TemporaryDirectory(prefix="solaropt-smoke-") as tmp, socket.socket() as sock:
        os.environ["SOLAROPT_DB_PATH"] = str(Path(tmp) / "studio.db")
        os.environ["PYTHON_DOTENV_DISABLED"] = "1"
        for key in ("GEMINI_API_KEY", "AI_API_KEY", "GROQ_API_KEY", "WHATIF_API_KEY", "OPENAI_API_KEY",
                    "SOLAROPT_ADMIN_EMAIL", "SOLAROPT_ADMIN_PASSWORD"):
            os.environ[key] = ""
        from app.main import app

        app.mount("/", StaticFiles(directory=args.dist, html=True), name="web")
        sock.bind(("127.0.0.1", 0))
        base = f"http://127.0.0.1:{sock.getsockname()[1]}"
        server = uvicorn.Server(uvicorn.Config(app, log_level="error", access_log=False))
        thread = threading.Thread(target=server.run, kwargs={"sockets": [sock]}, daemon=True)
        thread.start()
        try:
            with sync_playwright() as driver:
                browser = driver.chromium.launch(channel=args.channel, headless=True,
                                                 args=["--disable-background-networking", "--enable-unsafe-swiftshader"])
                try:
                    exercise(browser, base)
                finally:
                    browser.close()
        finally:
            server.should_exit = True
            thread.join(5)


if __name__ == "__main__":
    main()
