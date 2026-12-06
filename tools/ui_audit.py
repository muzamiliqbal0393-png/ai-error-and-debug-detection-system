"""UI quality audit of the running frontend.

Measures, per route:
  * WCAG 2.1 contrast of every visible text element (AA needs 4.5:1, or 3:1 for >=18.66px bold / 24px)
  * how many text elements render below 11px (unreadably small for a dashboard)
  * horizontal overflow at mobile width
  * console/page errors

Usage:
    LD_LIBRARY_PATH=/tmp/chlibs/usr/lib/x86_64-linux-gnu \
    .venv/bin/python tools/ui_audit.py [--json out.json] [routes...]
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

from playwright.sync_api import sync_playwright

BASE = "http://127.0.0.1:5175"
ROUTES = ["/", "/dashboard", "/analyzer", "/history", "/review", "/training",
          "/datasets", "/evaluation", "/settings", "/about"]

AUDIT_JS = r"""
() => {
  const parse = (c) => {
    const m = c.match(/rgba?\(([^)]+)\)/); if (!m) return null;
    const p = m[1].split(',').map(Number);
    return { r: p[0], g: p[1], b: p[2], a: p.length > 3 ? p[3] : 1 };
  };
  const lum = ({ r, g, b }) => {
    const f = (v) => { v /= 255; return v <= 0.03928 ? v / 12.92 : Math.pow((v + 0.055) / 1.055, 2.4); };
    return 0.2126 * f(r) + 0.7152 * f(g) + 0.0722 * f(b);
  };
  const ratio = (a, b) => { const L1 = lum(a), L2 = lum(b); const hi = Math.max(L1, L2), lo = Math.min(L1, L2); return (hi + 0.05) / (lo + 0.05); };
  const blend = (top, bottom) => ({ r: top.r * top.a + bottom.r * (1 - top.a), g: top.g * top.a + bottom.g * (1 - top.a), b: top.b * top.a + bottom.b * (1 - top.a), a: 1 });

  // Composite the effective background. A painted image/gradient cannot be sampled,
  // so such elements are flagged unknown instead of being guessed as dark or light.
  const bgOf = (el) => {
    let node = el, out = { r: 255, g: 255, b: 255, a: 1 };
    const stack = [];
    while (node) {
      const cs = getComputedStyle(node);
      const c = parse(cs.backgroundColor);
      if (c && c.a > 0) stack.push(c);
      if (c && c.a === 1) break;
      if (cs.backgroundImage && cs.backgroundImage !== 'none') return null;
      node = node.parentElement;
    }
    for (let i = stack.length - 1; i >= 0; i--) out = blend(stack[i], out);
    return out;
  };

  const results = [];
  let unknown = 0;
  const walker = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT);
  const seen = new Set();
  while (walker.nextNode()) {
    const t = walker.currentNode;
    const text = t.textContent.trim();
    if (!text) continue;
    const el = t.parentElement;
    if (!el || seen.has(el)) continue;
    seen.add(el);
    const cs = getComputedStyle(el);
    if (cs.display === 'none' || cs.visibility === 'hidden' || parseFloat(cs.opacity) < 0.1) continue;
    const rect = el.getBoundingClientRect();
    if (rect.width < 2 || rect.height < 2) continue;
    const fg = parse(cs.color); if (!fg) continue;
    const bg = bgOf(el);
    if (!bg) { unknown += 1; continue; }          // text over a photo/gradient: not measurable here
    if (fg.a === 0) { unknown += 1; continue; }   // background-clip:text fills, not a color
    const color = fg.a < 1 ? blend(fg, bg) : fg;
    const size = parseFloat(cs.fontSize);
    const bold = parseInt(cs.fontWeight) >= 700;
    const large = size >= 24 || (size >= 18.66 && bold);
    const cr = ratio(color, bg);
    results.push({
      cls: (el.className || '').toString().slice(0, 48),
      tag: el.tagName.toLowerCase(),
      text: text.slice(0, 40),
      size: Math.round(size * 10) / 10,
      ratio: Math.round(cr * 100) / 100,
      needs: large ? 3 : 4.5,
      ok: cr >= (large ? 3 : 4.5),
    });
  }
  return {
    total: results.length,
    violations: results.filter((r) => !r.ok),
    tiny: results.filter((r) => r.size < 11),
    overflowX: (() => {
      // Elements inside a deliberate horizontal scroller (wide tables) do not count as
      // page overflow; only content that escapes the document does.
      const w = window.innerWidth;
      let worst = 0;
      document.querySelectorAll('body *').forEach((el) => {
        let node = el;
        while (node && node !== document.body) {
          const ox = getComputedStyle(node).overflowX;
          if (ox === 'auto' || ox === 'scroll') return;   // inside a scroller: fine
          node = node.parentElement;
        }
        // Monaco keeps 16,777,216px placeholder layers inside its own hidden overflow box.
        if (el.closest('.monaco-editor')) return;
        const r = el.getBoundingClientRect();
        if (r.width > 0 && r.right > w) worst = Math.max(worst, Math.round(r.right - w));
      });
      return worst;
    })(),
    overImage: unknown,
  };
}
"""


def audit(routes: list[str], width: int = 1440, verbose: bool = True) -> dict:
    report: dict[str, dict] = {}
    with sync_playwright() as p:
        browser = p.chromium.launch(args=["--disable-dev-shm-usage"])
        for route in routes:
            page = browser.new_page(viewport={"width": width, "height": 950})
            errors: list[str] = []
            page.on("pageerror", lambda e: errors.append(str(e)[:120]))
            page.on("console", lambda m: errors.append(m.text[:120]) if m.type == "error" else None)
            page.goto(BASE + route, wait_until="domcontentloaded")
            page.wait_for_timeout(2000)
            data = page.evaluate(AUDIT_JS)
            data["errors"] = errors[:5]
            report[route] = data
            if verbose:
                v = data["violations"]
                worst = sorted(v, key=lambda r: r["ratio"])[:4]
                print(f"{route:12s} text={data['total']:3d}  contrast-fail={len(v):2d}  "
                      f"under-11px={len(data['tiny']):2d}  overflowX={data['overflowX']:3d}  "
                      f"errors={len(data['errors'])}")
                for w in worst:
                    print(f"     {w['ratio']:>5}:1  {w['size']}px  .{w['cls']:<28} {w['text'][:36]!r}")
            page.close()
        browser.close()
    return report


if __name__ == "__main__":
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    out = None
    for a in sys.argv[1:]:
        if a.startswith("--json"):
            out = a.split("=", 1)[1] if "=" in a else sys.argv[sys.argv.index(a) + 1]
    report = audit(args or ROUTES)
    totals = {
        "contrast_fail": sum(len(r["violations"]) for r in report.values()),
        "tiny": sum(len(r["tiny"]) for r in report.values()),
        "text": sum(r["total"] for r in report.values()),
        "errors": sum(len(r["errors"]) for r in report.values()),
    }
    print("\nTOTAL", json.dumps(totals))
    if out:
        Path(out).write_text(json.dumps(report, indent=1))
        print("wrote", out)
