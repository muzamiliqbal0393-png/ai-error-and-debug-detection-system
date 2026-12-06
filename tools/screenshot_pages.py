"""Real screenshots of the running frontend, at desktop and mobile widths.

Usage:
    LD_LIBRARY_PATH=/tmp/chlibs/usr/lib/x86_64-linux-gnu \
    .venv/bin/python tools/screenshot_pages.py /dashboard /history ...

Writes PNGs into reports/ui/ so a reviewer can see exactly what the app looks like.
"""
from __future__ import annotations

import sys
from pathlib import Path

from playwright.sync_api import sync_playwright

BASE = "http://127.0.0.1:5175"
OUT = Path(__file__).resolve().parents[1] / "reports" / "ui"


def capture(routes: list[str], widths=(1440, 390), scale=1) -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    with sync_playwright() as p:
        browser = p.chromium.launch()
        for width in widths:
            page = browser.new_page(viewport={"width": width, "height": 950}, device_scale_factor=scale)
            problems: list[str] = []
            page.on("pageerror", lambda e: problems.append(f"pageerror: {e}"))
            page.on("console", lambda m: problems.append(f"console: {m.text}") if m.type == "error" else None)
            for route in routes:
                page.goto(BASE + route, wait_until="networkidle")
                page.wait_for_timeout(1400)
                name = route.strip("/").replace("/", "-") or "landing"
                path = OUT / f"{name}-{width}.png"
                page.screenshot(path=str(path), full_page=True)
                height = page.evaluate("document.body.scrollHeight")
                doc_w = page.evaluate("document.documentElement.scrollWidth")
                overflow = doc_w > width + 1
                print(f"{route:14s} w={width:4d}  page-height={height:5d}  "
                      f"h-overflow={'YES' if overflow else 'no'} ({doc_w})  -> {path.name}")
            for message in problems[:6]:
                print("   !", message)
            page.close()
        browser.close()


if __name__ == "__main__":
    routes = sys.argv[1:] or ["/", "/dashboard", "/analyzer", "/history", "/review",
                              "/training", "/datasets", "/evaluation", "/settings", "/about"]
    capture(routes)
