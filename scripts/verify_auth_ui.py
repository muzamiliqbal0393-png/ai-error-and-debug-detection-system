"""Drive the real register -> workspace -> sign-out flow in a browser against the local API.

Run it with the API on :8123 serving the freshly built frontend bundle. Every assertion is about
what the browser actually shows; nothing here reports a success it did not observe.
"""
from __future__ import annotations

import os
import sys
import uuid
from pathlib import Path

from playwright.sync_api import sync_playwright

BASE = os.environ.get("VERIFY_BASE", "http://localhost:8123")
# The bundled chrome lives in browser/ with its libraries unpacked beside it; Playwright's own
# download is missing system libraries in this sandbox, so point it at the working binary.
CHROME = Path(__file__).resolve().parents[1] / "browser" / "chrome-headless-shell-linux64" / "chrome-headless-shell"
LIBROOT = Path(__file__).resolve().parents[1] / "browser" / "libroot"
LAUNCH = {"executable_path": str(CHROME)} if CHROME.is_file() else {}
if LIBROOT.is_dir():
    os.environ["LD_LIBRARY_PATH"] = f"{LIBROOT}/usr/lib/x86_64-linux-gnu:{LIBROOT}/lib/x86_64-linux-gnu:" + os.environ.get("LD_LIBRARY_PATH", "")


def main() -> int:
    email = f"ui-{uuid.uuid4().hex[:8]}@example.com"
    password = "StrongPass123"
    checks: list[tuple[str, bool, str]] = []
    console_errors: list[str] = []

    def check(name: str, condition: bool, detail: str = "") -> None:
        checks.append((name, bool(condition), detail))

    with sync_playwright() as pw:
        browser = pw.chromium.launch(**LAUNCH)
        page = browser.new_page(viewport={"width": 1440, "height": 900})
        page.on("console", lambda msg: console_errors.append(msg.text) if msg.type == "error" else None)
        page.on("pageerror", lambda err: console_errors.append(str(err)))

        # 1. Anonymous visitor is sent to /login, and comes back to the page they asked for.
        page.goto(f"{BASE}/dashboard", wait_until="networkidle")
        check("anonymous /dashboard -> /login", "/login" in page.url, page.url)
        check("login form visible", page.locator("form.auth-form").is_visible())
        page.screenshot(path="/home/user/auth_login.png")

        # 2. Register through the real form.
        page.click("text=Create an account")
        page.wait_for_url("**/register**")
        page.fill('input[autocomplete="name"]', "Muzamil Iqbal")
        page.fill('input[type="email"]', email)
        page.fill('input[type="password"]', password)
        page.screenshot(path="/home/user/auth_register.png")
        page.click("button.auth-submit")
        page.wait_for_url("**/dashboard**", timeout=20000)
        page.wait_for_load_state("networkidle")
        check("register lands on /dashboard", page.url.endswith("/dashboard"), page.url)
        check("account chip shows the name",
              "Muzamil Iqbal" in (page.locator(".account-name").inner_text() or ""))
        page.screenshot(path="/home/user/auth_dashboard.png")

        # 3. The session survives a reload (token read from storage, re-checked by /api/auth/me).
        page.reload(wait_until="networkidle")
        check("session survives reload", "/dashboard" in page.url and page.locator(".account-name").is_visible())

        # 4. Sign out from the account menu.
        page.click(".account-button")
        page.wait_for_selector(".account-dropdown", state="visible")
        page.screenshot(path="/home/user/auth_menu.png")
        page.click(".account-signout")
        page.wait_for_url("**/login**", timeout=20000)
        check("sign out returns to /login", "/login" in page.url, page.url)
        page.goto(f"{BASE}/dashboard", wait_until="networkidle")
        check("after sign out /dashboard is guarded again", "/login" in page.url, page.url)

        # 5. Sign back in with the same credentials.
        page.fill('input[type="email"]', email)
        page.fill('input[type="password"]', password)
        page.click("button.auth-submit")
        page.wait_for_url("**/dashboard**", timeout=20000)
        check("login with the created account works", "/dashboard" in page.url, page.url)

        # 6. A wrong password is refused and the message is shown, not swallowed.
        page.click(".account-button")
        page.click(".account-signout")
        page.wait_for_url("**/login**")
        page.fill('input[type="email"]', email)
        page.fill('input[type="password"]', "definitely-wrong")
        page.click("button.auth-submit")
        page.wait_for_selector(".auth-error", timeout=20000)
        check("wrong password shows an inline error",
              "incorrect" in page.locator(".auth-error").inner_text().lower(),
              page.locator(".auth-error").inner_text())
        page.screenshot(path="/home/user/auth_error.png")

        # 7. The public landing page now offers sign-in instead of a bare "Launch workspace".
        page.goto(BASE, wait_until="networkidle")
        check("landing shows Sign in / Get started",
              page.locator("text=Get started").count() > 0 or page.locator("text=Sign in").count() > 0)
        page.screenshot(path="/home/user/auth_landing.png")

        browser.close()

    width = max(len(name) for name, _, _ in checks)
    failures = 0
    for name, ok, detail in checks:
        print(f"{'PASS' if ok else 'FAIL'}  {name.ljust(width)}  {'' if ok else detail}")
        failures += 0 if ok else 1
    print(f"\n{len(checks) - failures}/{len(checks)} checks passed")
    relevant = [error for error in console_errors
                if "favicon" not in error and "404" not in error and "401" not in error]
    print(f"console errors: {len(relevant)}")
    for error in relevant[:8]:
        print("  !", error[:200])
    return 0 if failures == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
