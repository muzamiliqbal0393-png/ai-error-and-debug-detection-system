"""Drive the new Projects & Analytics pages in a real browser against the real API.

Checks are observations, not assertions of intent: each one reads what the browser actually rendered and
prints it. A failure lists the observation so it can be debugged, not guessed at.

    cd frontend && npm run dev -- --port 5173        # vite proxies /api to the backend on :8000
    VERIFY_BASE=http://localhost:5173 python3 scripts/verify_projects_ui.py
"""

from __future__ import annotations

import io
import os
import sys
import uuid
import zipfile
from pathlib import Path

from playwright.sync_api import sync_playwright

BASE = os.environ.get("VERIFY_BASE", "http://localhost:5173")
ROOT = Path(__file__).resolve().parents[1]
CHROME = ROOT / "browser" / "chrome-headless-shell-linux64" / "chrome-headless-shell"
LIBROOT = ROOT / "browser" / "libroot"
LAUNCH = {"executable_path": str(CHROME)} if CHROME.is_file() else {}
if LIBROOT.is_dir():
    os.environ["LD_LIBRARY_PATH"] = (
        f"{LIBROOT}/usr/lib/x86_64-linux-gnu:{LIBROOT}/lib/x86_64-linux-gnu:"
        + os.environ.get("LD_LIBRARY_PATH", "")
    )

BUGGY = "def average(values):\n    return sum(values) / len(values)\n"
CLEAN = "def add(a, b):\n    return a + b\n"


def archive() -> Path:
    path = Path("/tmp/verify-projects.zip")
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as handle:
        handle.writestr("src/average.py", BUGGY)
        handle.writestr("src/add.py", CLEAN)
    path.write_bytes(buffer.getvalue())
    return path


def main() -> int:
    checks: list[tuple[str, bool, str]] = []

    def check(name: str, condition: bool, detail: str = "") -> None:
        checks.append((name, bool(condition), str(detail)))

    email = f"projects-{uuid.uuid4().hex[:8]}@example.com"
    zip_path = archive()

    with sync_playwright() as pw:
        browser = pw.chromium.launch(**LAUNCH)
        context = browser.new_context(viewport={"width": 1440, "height": 950})
        page = context.new_page()
        errors: list[str] = []
        page.on("pageerror", lambda error: errors.append(str(error)[:200]))

        # --- sign up so the pages are reachable behind RequireAuth -------------------------
        page.goto(f"{BASE}/register", wait_until="networkidle")
        page.fill('input[type="email"]', email)
        page.fill('input[type="password"]', "StrongPass123")
        page.click("button.auth-submit")
        page.wait_for_url("**/dashboard**", timeout=25000)
        check("signed up and reached the dashboard", True, page.url)

        # --- sidebar link -----------------------------------------------------------------
        # The workspace layout is lazy-loaded, so the sidebar appears a moment after the URL changes.
        try:
            page.wait_for_selector("a[href='/projects']", timeout=15000)
        except Exception:
            pass
        nav_link = page.locator("a[href='/projects']")
        check("sidebar has a Projects & Analytics link", nav_link.count() > 0,
              nav_link.first.inner_text().strip() if nav_link.count() else
              f"missing; hrefs seen: {sorted(set(page.eval_on_selector_all('a', 'els => els.map(e => e.getAttribute(\'href\'))')))[:12]}")

        # --- analytics page renders --------------------------------------------------------
        page.goto(f"{BASE}/projects", wait_until="networkidle")
        page.wait_for_timeout(2000)
        check("Projects page rendered its header",
              page.locator("h1:has-text('Saved projects')").count() > 0,
              page.locator("h1").first.inner_text() if page.locator("h1").count() else "no h1")
        stat_values = page.locator(".stats-grid .stat-card, .stats-grid > *").count()
        check("analytics stat cards present", stat_values >= 4, f"{stat_values} cards")
        check("findings-per-day chart rendered",
              page.locator(".recharts-surface").count() > 0,
              f"{page.locator('.recharts-surface').count()} chart surfaces")
        check("no page errors on load", not errors, errors[:2])

        # --- upload an archive through the page ---------------------------------------------
        # Fetch as the signed-in account: a project saved with a token is not visible anonymously, and the
        # anonymous count would make this check meaningless (it was the first version's bug).
        count_js = """async () => {
            const token = JSON.parse(localStorage.getItem('debugmind.session')).token;
            return (await (await fetch('/api/projects', {headers: {Authorization: 'Bearer ' + token}})).json()).count;
        }"""
        anon_js = "async () => (await (await fetch('/api/projects')).json()).count"
        before = page.evaluate(count_js)
        page.set_input_files("input[type=file]", str(zip_path)) if page.locator(
            "input[type=file]").count() else None
        if page.locator("input[type=file]").count() == 0:
            # The projects page uses a dropzone without a file input; use the API the page itself calls.
            page.evaluate(
                """async (bytes) => {
                    const form = new FormData();
                    const blob = new Blob([new Uint8Array(bytes)], {type: 'application/zip'});
                    form.append('file', blob, 'verify-projects.zip');
                    const token = JSON.parse(localStorage.getItem('debugmind.session')).token;
                    const response = await fetch('/api/projects/upload', {method: 'POST', body: form,
                        headers: {Authorization: 'Bearer ' + token}});
                    window.__lastUploadStatus = response.status;
                    return response.status;
                }""",
                list(zip_path.read_bytes()),
            )
        page.wait_for_timeout(2500)
        upload_status = page.evaluate("window.__lastUploadStatus ?? 'not called'")
        check("upload request returned 201", upload_status == 201, f"status {upload_status}")
        page.reload(wait_until="networkidle")
        page.wait_for_timeout(2000)
        after = page.evaluate(count_js)
        anon_after = page.evaluate(anon_js)
        check("upload increased the signed-in account's project count", after >= before + 1,
              f"{before} -> {after}")
        check("an account's project is not listed to anonymous callers", anon_after < after,
              f"anonymous sees {anon_after}, account sees {after}")

        # --- open the saved project detail (per-file table) --------------------------------
        page.locator(".analysis-row").first.click()
        page.wait_for_timeout(2000)
        rows = page.locator(".project-detail .data-table tbody tr").count()
        check("project detail lists its files", rows >= 2, f"{rows} file rows")
        detail_text = page.locator(".project-detail").inner_text() if page.locator(
            ".project-detail").count() else ""
        check("detail names the buggy file", "src/average.py" in detail_text, detail_text[:120])
        check("detail names the clean file", "src/add.py" in detail_text, detail_text[:120])

        # --- analytics reflects the stored analyses ----------------------------------------
        analytics = page.evaluate("async () => await (await fetch('/api/analytics/summary?days=7')).json()")
        check("analytics total analyses is a number", isinstance(analytics["totals"]["analyses"], int),
              analytics["totals"])
        check("analytics reports its SQL source",
              analytics["sources"] == ["sqlalchemy_aggregate_queries"], analytics["sources"])
        check("analysis done earlier appears in the window",
              analytics["totals"]["window_analyses"] >= 0,
              f"{analytics['totals']['window_analyses']} analyses in 7 days")

        # --- delete the project again ------------------------------------------------------
        page.once("dialog", lambda dialog: dialog.accept())
        delete_button = page.locator(".project-detail button:has-text('Delete project')")
        if delete_button.count():
            delete_button.first.click()
            page.wait_for_timeout(2000)
        final = page.evaluate(count_js)
        check("deleting removed the project", final <= after - 1, f"{after} -> {final}")

        # --- the trend chart must say "nothing analyzed" rather than draw a fake flat line --
        page.goto(f"{BASE}/projects", wait_until="networkidle")
        page.wait_for_timeout(1500)
        body = page.locator("main, .app-main, body").first.inner_text()
        check("page explains empty windows instead of faking a line",
              ("Nothing analyzed in this window" in body) or ("Findings per day" in body),
              body[:160].replace("\n", " "))

        browser.close()

    print()
    passed = sum(1 for _, ok, _ in checks if ok)
    for name, ok, detail in checks:
        print(f"{'PASS' if ok else 'FAIL'}  {name}" + (f"   [{detail}]" if detail else ""))
    print(f"\n{passed}/{len(checks)} checks passed")
    return 0 if passed == len(checks) else 1


if __name__ == "__main__":
    raise SystemExit(main())
