# Frontend auth + report features — what is done and how it was proven

Date: 2026-11-07 · HEAD `ae14348` · backend suite `308 passed, 14 skipped`

## What was added this phase

| Area | Change | File |
|---|---|---|
| Auth UI | login / register / password reset, mode derived from the route | `frontend/src/pages/AuthPage.jsx` |
| Route guard | signed-out visitors go to `/login` with the original path in `state.from`; loading state while the session is read | `frontend/src/components/RequireAuth.jsx` |
| Account menu | name, email, settings, history, sign out | `frontend/src/components/Layout.jsx` |
| Saved report page | `/issues/:id` per-finding detail | `frontend/src/pages/BugDetail.jsx` |
| Downloads | PDF, Markdown, JSON, CSV buttons on Results | `frontend/src/pages/Results.jsx`, `services/api.js` |
| History | per-row delete with a confirmation dialog | `frontend/src/pages/History.jsx` |
| Settings | appearance (light/dark, applied before first paint), default language, profile, change password | `pages/Settings.jsx`, `services/preferences.js`, `styles/theme-dark.css` |
| Session | written to `localStorage` as `debugmind.session` = `{token, user}` next to the existing `apiToken` | `services/auth.jsx` |
| Rate limit | default 60 → 240 requests/min (one dashboard view costs ~15 requests, so 60/min throttled real clicking) | `backend/app/core/config.py` |

## Proof — scripts, run against a live server

```
$ VERIFY_BASE=http://localhost:8000 python3 scripts/verify_auth_ui.py
10/10 checks passed
console errors: 0

$ VERIFY_BASE=http://localhost:8000 python3 scripts/verify_features_ui.py
PASS  analysis created through the signed-in session
PASS  Results page shows a PDF button
PASS  PDF download has a .pdf filename
PASS  downloaded bytes are a PDF
PASS  downloaded PDF is not empty
PASS  history lists the analysis
PASS  delete removes the scan from the account        (50 -> 49 scans; deleted one returns HTTP 404)
PASS  the deleted report is no longer viewable
PASS  dark theme applied to <html>
PASS  default language stored
PASS  theme survives a reload
11/11 checks passed
page errors: 0
```

Both scripts were run **twice back to back** and passed twice. An earlier flaky run was not flakiness in
the UI: `POST /api/auth/register` throttles at 20 per 15 minutes, and repeated runs exhausted it. The
script now prints the inline error, the URL and the page errors instead of a bare Playwright timeout.

```
$ cd /home/user/ai-software-debug-system && python -m pytest tests -p no:cacheprovider
308 passed, 14 skipped, 1 warning in 106.05s
```

Screenshots from the running app: `shot_results_top.png` (PDF/Markdown/JSON/CSV buttons),
`shot_settings_dark.png` (dark theme, rate limit card showing 240 requests / 60s),
`shot_history_light.png` (per-row delete).

## Repository housekeeping

`f92534d` had committed four backup archives (300 MB + 148 MB zips and bundles) into git, which made
`.git` 1.1 GB and made `git bundle` die with `pack-objects died of signal 9` — the backup script was
failing and reporting nothing. Those blobs were rewritten out of history (`filter-branch`, file set
verified identical apart from `backups/`), `backups/` is now ignored, and `.git` is 43 MB. The backup
zip no longer includes `browser/` (400 MB of downloaded headless Chrome, rebuilt by
`scripts/setup_browser_sandbox.sh`).

```
ok   bundle   43M  backups/debugmind-*.bundle
ok   zip      88M  backups/debugmind-*-quick.zip
```

## Still not done

1. **Deploy.** The live site is still the pre-auth build. Re-checked just now:
   `/api/health` → 200, but `/api/auth/status`, `/api/issues`, `/api/reports` → 404. The Vercel
   connector answers `Access denied` even for `list_projects`, and this sandbox has no `VERCEL_TOKEN`.
   With a token: `VERCEL_TOKEN=… ./scripts/deploy_vercel.sh` (it verifies the URL afterwards).
2. Remaining product scope: Projects page, dashboard analytics, README/diagram polish.
