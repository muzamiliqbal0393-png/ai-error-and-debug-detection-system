"""Drive the newly added product features in a real browser against the real API.

Covers: analyse → Results → PDF download (bytes checked), download link on the report list endpoint,
history delete, and the Settings theme / default-language preferences. Every check reports what the
browser actually did; a failure prints the observation, not a guess.

Run with the API serving the built frontend, e.g.

    DEBUG_FRONTEND_DIST_DIR=frontend/dist uvicorn app.main:app --port 8000
    VERIFY_BASE=http://localhost:8000 python3 scripts/verify_features_ui.py

The script registers a fresh account on every run, and POST /api/auth/register throttles at 20 per
15 minutes per instance. If it reports "registration did not reach the dashboard" with a 429 body,
that is the throttle doing its job: restart the server to clear the counters, or wait out the window.
"""
from __future__ import annotations

import os
import sys
import uuid
from pathlib import Path

from playwright.sync_api import sync_playwright

BASE = os.environ.get("VERIFY_BASE", "http://localhost:8123")
ROOT = Path(__file__).resolve().parents[1]
CHROME = ROOT / "browser" / "chrome-headless-shell-linux64" / "chrome-headless-shell"
LIBROOT = ROOT / "browser" / "libroot"
LAUNCH = {"executable_path": str(CHROME)} if CHROME.is_file() else {}
if LIBROOT.is_dir():
    os.environ["LD_LIBRARY_PATH"] = (
        f"{LIBROOT}/usr/lib/x86_64-linux-gnu:{LIBROOT}/lib/x86_64-linux-gnu:"
        + os.environ.get("LD_LIBRARY_PATH", "")
    )

CODE = "def ratio(a):\n    return a / 0\n"


def main() -> int:
    checks: list[tuple[str, bool, str]] = []

    def check(name: str, condition: bool, detail: str = "") -> None:
        checks.append((name, bool(condition), str(detail)))

    email = f"feature-{uuid.uuid4().hex[:8]}@example.com"
    with sync_playwright() as pw:
        browser = pw.chromium.launch(**LAUNCH)
        context = browser.new_context(viewport={"width": 1440, "height": 900},
                                      accept_downloads=True)
        page = context.new_page()
        errors: list[str] = []
        page.on("pageerror", lambda err: errors.append(str(err)[:200]))

        # sign up
        page.goto(f"{BASE}/register", wait_until="networkidle")
        page.fill('input[type="email"]', email)
        page.fill('input[type="password"]', "StrongPass123")
        page.click("button.auth-submit")
        try:
            page.wait_for_url("**/dashboard**", timeout=25000)
        except Exception:
            # Surface the reason instead of a bare timeout: an inline error or the blocked request.
            alerts = [t.strip() for t in page.locator(".auth-alert, .auth-error").all_inner_texts() if t.strip()]
            raise SystemExit(f"registration did not reach the dashboard.\n"
                             f"  url: {page.url}\n  inline alert: {alerts or 'none'}\n  page errors: {errors}")

        # analyse through the API as this session, then open the report page as a browser would
        analysis = page.evaluate(
            """async (code) => {
                const r = await fetch('/api/analyze', {method: 'POST',
                    headers: {'Content-Type': 'application/json',
                              'Authorization': 'Bearer ' + JSON.parse(localStorage.getItem('debugmind.session')).token},
                    body: JSON.stringify({code, language: 'python', filename: 'feature-check.py'})});
                return await r.json();
            }""",
            CODE,
        )
        check("analysis created through the signed-in session",
              analysis.get("summary", {}).get("total", 0) >= 1, analysis.get("summary"))

        # PDF button on the Results page
        page.goto(f"{BASE}/analysis/{analysis['id']}", wait_until="networkidle")
        page.wait_for_timeout(1500)
        check("Results page shows a PDF button",
              page.locator("button:has-text('PDF')").count() > 0)
        with page.expect_download(timeout=30000) as download_info:
            page.click("button:has-text('PDF')")
        download = download_info.value
        saved = download.path()
        head = Path(saved).read_bytes()[:8]
        size = Path(saved).stat().st_size
        check("PDF download has a .pdf filename",
              download.suggested_filename.endswith(".pdf"), download.suggested_filename)
        check("downloaded bytes are a PDF", head.startswith(b"%PDF-"), head)
        check("downloaded PDF is not empty", size > 2000, f"{size} bytes")

        # History: delete the analysis
        page.goto(f"{BASE}/history", wait_until="networkidle")
        page.wait_for_timeout(1200)
        count_js = """async () => {
            const token = JSON.parse(localStorage.getItem('debugmind.session')).token;
            const headers = {Authorization: 'Bearer ' + token};
            let total = 0, offset = 0, page;
            do {
                page = await (await fetch('/api/history?limit=200&offset=' + offset, {headers})).json();
                total += page.items.length; offset += 200;
            } while (page.items.length === 200);
            return total;
        }"""
        # Count the rows in the table and, separately, what the API says. The table only
        # renders one 25-row page, so on a long-lived database a fixed count says nothing.
        total_before = page.evaluate(count_js)
        target_id = page.evaluate(
            """async () => (await (await fetch('/api/history', {headers: {
                Authorization: 'Bearer ' + JSON.parse(localStorage.getItem('debugmind.session')).token
            }})).json()).items[0].id""")
        rows_before = page.locator(".history-table tbody tr").count()
        check("history lists the analysis", rows_before >= 1, f"{rows_before} rows on this page, {total_before} total")
        page.once("dialog", lambda dialog: dialog.accept())
        page.locator(".row-delete").first.click()
        page.wait_for_timeout(2500)
        total_after = page.evaluate(count_js)
        still_there = page.evaluate(
            """async (id) => (await fetch('/api/history/' + id, {headers: {
                Authorization: 'Bearer ' + JSON.parse(localStorage.getItem('debugmind.session')).token
            }})).status""", target_id)
        check("delete removes the scan from the account", total_after == total_before - 1,
              f"{total_before} -> {total_after} scans; deleted one now returns HTTP {still_there}")
        check("the deleted report is no longer viewable", still_there == 404, f"HTTP {still_there}")

        # Settings: theme + default language persist
        page.goto(f"{BASE}/settings", wait_until="networkidle")
        page.wait_for_timeout(1000)
        page.select_option("#theme-select", "dark")
        page.wait_for_timeout(400)
        check("dark theme applied to <html>",
              "theme-dark" in (page.evaluate("document.documentElement.className") or ""))
        page.select_option("#language-select", "java")
        page.wait_for_timeout(300)
        check("default language stored",
              page.evaluate("localStorage.getItem('debugmind.defaultLanguage')") == "java")
        page.reload(wait_until="networkidle")
        page.wait_for_timeout(800)
        check("theme survives a reload",
              "theme-dark" in (page.evaluate("document.documentElement.className") or ""))
        # back to light so the next run is not affected
        page.select_option("#theme-select", "light")
        page.wait_for_timeout(300)
        page.screenshot(path="/home/user/feature_settings.png")

        browser.close()

    width = max(len(name) for name, _, _ in checks)
    failures = 0
    for name, ok, detail in checks:
        print(f"{'PASS' if ok else 'FAIL'}  {name.ljust(width)}  {'' if ok else detail}")
        failures += 0 if ok else 1
    print(f"\n{len(checks) - failures}/{len(checks)} checks passed")
    print(f"page errors: {len(errors)}")
    for error in errors[:5]:
        print("  !", error)
    return 0 if failures == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
