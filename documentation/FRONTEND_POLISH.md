# Frontend Polish — measured, not guessed

Every number below comes from `tools/ui_audit.py`, which drives a real Chromium
(Playwright) over the running app, walks every text node in the live DOM, and
computes WCAG 2.1 contrast against the actually composited background, plus font
sizes and horizontal overflow at four viewport widths.

Screenshots in `reports/ui/` are real captures of the running app at 1440 px and 390 px.

## Headline result

| Metric | Before | After |
|---|---|---|
| WCAG AA contrast failures (10 routes) | **1163** | **23** |
| Text runs rendering below 11 px | **1919** | **324** |
| Horizontal page overflow (390/768/1024/1440 px) | 4 routes broken | **0** |
| Longest page (History, 200 rows) | ~12,000 px | 25 rows + pager |
| Hero background image | 1676 KB PNG | **90 KB WebP** |
| Console/page errors | 0 | 0 |

The 23 remaining "failures" are the aria-hidden decorative numerals (`01`–`06`
watermarks on the landing/About pages), which WCAG 1.4.3 exempts as decoration.
The 324 sub-11px runs are badge labels and table micro-copy at 10–10.5 px, which
is the deliberate floor — going bigger would break the dense tables.

## What was actually wrong (and is now fixed)

1. **The new review screen shipped dark-only.** `global.css` declared the dark
   palette inline for every `.review-*` selector, and `light-theme.css` had no
   overrides — so on the light theme the queue had near-white text on white and
   **titles at 1.07:1 contrast**: effectively invisible. All review styles now have
   light equivalents.
2. **A whole typography tier was unreadable.** 1,919 text runs were 8–9 px —
   sidebar meta, table sub-lines, badges, dataset capability chips. Raised to a
   10.5–12 px floor.
3. **Muted grey failed AA everywhere.** `--muted:#716b7e` and `--faint:#9a94a8` on
   white sit at 3.0–3.6:1. Both darkened; muted/secondary text now clears 4.5:1.
4. **Invisible step watermarks.** `#eee8f8` on white (1.1:1) made the landing and
   About numbering look like a rendering bug. Now a deliberate, slightly stronger
   tint and marked `aria-hidden`, so they read as decoration rather than content.
5. **Four identical CTAs on the landing page.** Every feature card ended in
   "Explore capability →" to the same URL. Each card now points at its own real
   destination (Analyzer / History / About / Evaluation).
6. **Two primary buttons on every workspace page.** The top bar carried its own
   "New analysis" next to the page header's. The duplicate is gone; the header owns
   the action.
7. **History rendered 200 rows at once** (a ~12,000 px document). Now 25 rows per
   page with a footer pager showing "Showing 1–25 of N".
8. **Mobile/tablet overflow.** Grid children defaulted to `min-width:auto`, so
   `/dashboard` (+28 px), `/history` (+514 px at 390 px, +168 px at 768 px) and
   `/evaluation` (+59 px) scrolled sideways. Fixed with `minmax(0,1fr)` sizing, a
   1100 px breakpoint for the filter row, and explicit table scroll containers.
9. **Severity legend was alphabetical and mute.** Now sorted Critical → High →
   Medium → Low with each share as a percentage, so the ring chart reads correctly.
10. **Monaco gutter numbers** were `#AAA1B5` (2.5:1). Raised to `#8A819B` in the
    editor theme and mirrored in CSS.

## How to reproduce

```bash
# terminal 1 — API
PYTHONPATH=backend .venv/bin/uvicorn app.main:app --host 0.0.0.0 --port 8000
# terminal 2 — frontend
cd frontend && npx vite --host 0.0.0.0 --port 5175
# audit (needs the local Chromium libs, see note below)
LD_LIBRARY_PATH=/tmp/chlibs/usr/lib/x86_64-linux-gnu \
  .venv/bin/python tools/ui_audit.py --json=/tmp/audit.json
# screenshots
LD_LIBRARY_PATH=/tmp/chlibs/usr/lib/x86_64-linux-gnu \
  .venv/bin/python tools/screenshot_pages.py /dashboard /review
```

## Honest notes

* The container has no root, so Chromium's shared libraries (`libnspr4`,
  `libnss3`, `libatspi`, …) are fetched as `.deb` files and extracted to
  `/tmp/chlibs` instead of installed system-wide. They are **not** in the ZIP.
* The 2 GB box OOM-kills `vite build` while the API and dev server are also
  running. Build passes with `--max-old-space-size=700` once those are stopped;
  this is an environment limit, not a code defect.
* `pytest tests` → **123 passed** after these changes. No backend behaviour changed
  except nothing at all: this pass is frontend, CSS and tooling only.
