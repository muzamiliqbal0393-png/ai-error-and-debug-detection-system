"""Render a project analysis result (POST /api/project/upload) into a shareable report.

Usage:  python tools/project_report.py <result.json> <out-basename>

Writes <out-basename>.html and <out-basename>.md with the same content:
summary, severity-ranked findings, the applied fix for each, and honest limits.
"""
from __future__ import annotations

import html
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

SEVERITY_ORDER = {"critical": 0, "high": 1, "medium": 2, "low": 3}
SEVERITY_LABEL = {"critical": "CRITICAL", "high": "HIGH", "medium": "MEDIUM", "low": "LOW"}
LANG_LABEL = {"python": "Python", "java": "Java", "cpp": "C++"}


def rows(result: dict) -> list[dict]:
    out = []
    for entry in result["results"]:
        for finding in entry["report"]["findings"]:
            meta = finding.get("metadata") or {}
            out.append({
                "file": entry["path"],
                "language": entry["language"],
                "line": finding.get("line"),
                "severity": finding.get("severity", "low"),
                "category": finding.get("category", ""),
                "description": finding.get("description", ""),
                "reason": finding.get("reason", ""),
                "suggestion": finding.get("suggestion", ""),
                "code": (finding.get("code") or "").strip(),
                "verification": meta.get("patch_verification"),
                "fix_note": meta.get("patch_explanation"),
                "cwe": meta.get("cwe"),
                "source": finding.get("source", ""),
                "patch": finding.get("corrected_code") or "",
                "plain": (finding.get("explanation") or {}).get("in_plain_words"),
            })
    out.sort(key=lambda r: (SEVERITY_ORDER.get(r["severity"], 9), r["file"], r["line"] or 0))
    return out


def changed_lines(original: str, patched: str) -> list[str]:
    """Lines present in the patch but not in the original (the actual fix)."""
    existing = set(original.splitlines())
    return [line for line in patched.splitlines() if line.strip() and line not in existing]


def markdown(result: dict, findings: list[dict], originals: dict[str, str]) -> str:
    totals = result["totals"]
    verified = sum(1 for f in findings if f["verification"] in ("compiles", "parses"))
    lines = [
        "# DebugMind AI — Project Analysis Report",
        "",
        f"- **Archive:** `{result['filename']}` ({result['size_bytes']:,} bytes)",
        f"- **Generated:** {datetime.now(timezone.utc).strftime('%Y-%m-%d %H:%M UTC')}",
        f"- **Files analysed:** {totals['files_analyzed']} of {totals['files']} "
        f"({', '.join(LANG_LABEL.get(k, k) for k in result['languages'])})",
        f"- **Findings:** {totals['findings']} — "
        + ", ".join(f"{SEVERITY_LABEL.get(k, k)} {v}" for k, v in
                    sorted(totals["by_severity"].items(), key=lambda kv: SEVERITY_ORDER.get(kv[0], 9))),
        f"- **Fixes applied and verified:** {verified} of {len(findings)}",
        "- **Code executed:** no (static analysis only)",
        "",
        "## Findings, ranked by severity",
        "",
        "| # | File | Line | Severity | Category | Finding | Fix | Verified |",
        "|---|---|---|---|---|---|---|---|",
    ]
    for index, f in enumerate(findings, 1):
        lines.append(
            f"| {index} | `{f['file']}` | {f['line']} | {SEVERITY_LABEL.get(f['severity'], f['severity'])} "
            f"| {f['category']} | {f['description']} | {f['fix_note'] or '—'} "
            f"| {f['verification'] or 'not checked'} |")
    lines.append("")

    for index, f in enumerate(findings, 1):
        lines += [f"### {index}. {f['description']}", "",
                  f"- **Location:** `{f['file']}` line {f['line']} ({LANG_LABEL.get(f['language'], f['language'])})",
                  f"- **Severity:** {SEVERITY_LABEL.get(f['severity'], f['severity'])} · **Category:** {f['category']}"
                  + (f" · **CWE:** {f['cwe']}" if f["cwe"] else ""),
                  f"- **Detected by:** {f['source']}", ""]
        if f["plain"]:
            lines += [f"**In plain words:** {f['plain']}", ""]
        lines += [f"**Why it is wrong:** {f['reason']}", "",
                  f"**What to change:** {f['suggestion']}", ""]
        if f["code"]:
            lines += ["Offending line:", "```", f["code"], "```", ""]
        added = changed_lines(originals.get(f["file"], ""), f["patch"])
        if added:
            lines += [f"**Applied fix** ({f['verification']}):", "```diff"]
            lines += [f"+ {line}" for line in added]
            lines += ["```", ""]
    lines += ["## Honest limits", "",
              "- Analysis is static: nothing was compiled into a binary or executed on the host.",
              "- A passing parse/compile check proves the patch is syntactically valid; it does not prove "
              "the program is now correct for every input.",
              "- Fixes stay review-only: they reach the training corpus only after a reviewer approves "
              "them on the Review Queue screen.",
              ""]
    return "\n".join(lines)


def to_html(result: dict, findings: list[dict], originals: dict[str, str]) -> str:
    totals = result["totals"]
    verified = sum(1 for f in findings if f["verification"] in ("compiles", "parses"))
    esc = html.escape
    cards = []
    for index, f in enumerate(findings, 1):
        added = changed_lines(originals.get(f["file"], ""), f["patch"])
        diff = "\n".join(f"+ {line}" for line in added)
        plain = f'<p class="plain"><b>In plain words:</b> {esc(f["plain"])}</p>' if f["plain"] else ""
        cards.append(f"""
    <article class="finding sev-{esc(f['severity'])}">
      <header>
        <span class="sev">{esc(SEVERITY_LABEL.get(f['severity'], f['severity']))}</span>
        <span class="cat">{esc(f['category'])}</span>
        <span class="verify {'ok' if f['verification'] else 'na'}">{esc(f['verification'] or 'not checked')}</span>
        <h3>{index}. {esc(f['description'])}</h3>
        <p class="loc">{esc(f['file'])} · line {f['line']} · {esc(LANG_LABEL.get(f['language'], f['language']))}
        {'· CWE ' + esc(str(f['cwe'])) if f['cwe'] else ''}</p>
      </header>
      {plain}
      <p><b>Why it is wrong:</b> {esc(f['reason'])}</p>
      <p><b>What to change:</b> {esc(f['suggestion'])}</p>
      {'<pre class="bad">' + esc(f['code']) + '</pre>' if f['code'] else ''}
      {'<pre class="diff">' + esc(diff) + '</pre>' if diff else ''}
      <p class="by">Detected by {esc(f['source'])}</p>
    </article>""")

    trs = "\n".join(
        f"<tr><td>{i}</td><td><code>{esc(f['file'])}</code></td><td>{f['line']}</td>"
        f"<td><span class='pill sev-{esc(f['severity'])}'>{esc(SEVERITY_LABEL.get(f['severity'], f['severity']))}</span></td>"
        f"<td>{esc(f['category'])}</td><td>{esc(f['description'])}</td>"
        f"<td>{esc(f['fix_note'] or '—')}</td>"
        f"<td class='{'ok' if f['verification'] else ''}'>{esc(f['verification'] or '—')}</td></tr>"
        for i, f in enumerate(findings, 1))

    return f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8"><title>DebugMind AI — Project Analysis Report</title>
<style>
:root{{font-family:ui-sans-serif,system-ui,-apple-system,"Segoe UI",sans-serif;color:#1c1827;background:#f8f7fc}}
body{{margin:0 auto;max-width:1080px;padding:38px 26px 70px;line-height:1.6}}
h1{{font-size:30px;letter-spacing:-.03em;margin:0 0 6px}}
h2{{font-size:20px;margin:38px 0 14px;letter-spacing:-.02em}}
h3{{font-size:16px;margin:6px 0 4px}}
.sub{{color:#6a6279;font-size:13px;margin:0 0 26px}}
.grid{{display:grid;grid-template-columns:repeat(4,1fr);gap:12px;margin:22px 0 30px}}
.tile{{background:#fff;border:1px solid #e6dff0;border-radius:14px;padding:15px 17px;box-shadow:0 6px 22px rgba(47,29,83,.05)}}
.tile span{{display:block;font-size:11px;letter-spacing:.07em;text-transform:uppercase;color:#7c7390;font-weight:700}}
.tile strong{{display:block;font-size:26px;letter-spacing:-.03em;margin-top:4px}}
table{{width:100%;border-collapse:collapse;background:#fff;border:1px solid #e6dff0;border-radius:12px;overflow:hidden;font-size:12.5px}}
th{{text-align:left;background:#f7f4fb;color:#6a6279;font-size:10.5px;text-transform:uppercase;letter-spacing:.07em;padding:10px 12px;border-bottom:1px solid #e6dff0}}
td{{padding:10px 12px;border-bottom:1px solid #eee9f6;vertical-align:top}}
code{{font-family:ui-monospace,SFMono-Regular,Menlo,monospace;font-size:12px}}
.pill{{display:inline-block;padding:2px 8px;border-radius:20px;font-size:10px;font-weight:800;letter-spacing:.04em}}
.sev-critical .pill,.sev-critical .sev{{background:#fff0f2;color:#b8344a;border:1px solid #f0c2cb}}
.sev-high .pill,.sev-high .sev{{background:#fff4ea;color:#9d4a15;border:1px solid #eccfb4}}
.sev-medium .pill,.sev-medium .sev{{background:#fff8e5;color:#7f5206;border:1px solid #e6d3a2}}
.sev-low .pill,.sev-low .sev{{background:#ebf8f2;color:#0f6e51;border:1px solid #b5dfce}}
.finding{{background:#fff;border:1px solid #e6dff0;border-left:4px solid #b8344a;border-radius:12px;padding:16px 18px;margin:14px 0;box-shadow:0 5px 18px rgba(47,29,83,.04)}}
.finding.sev-high{{border-left-color:#d07a2a}}.finding.sev-medium{{border-left-color:#c9a227}}.finding.sev-low{{border-left-color:#159b71}}
.finding header{{display:flex;flex-wrap:wrap;gap:8px;align-items:center}}
.sev{{font-size:10px;font-weight:800;padding:2px 8px;border-radius:20px}}
.cat{{font-size:10px;font-weight:700;color:#5c526e;background:#f3eff9;border:1px solid #e2d9ee;padding:2px 8px;border-radius:20px}}
.verify{{font-size:10px;font-weight:700;padding:2px 8px;border-radius:20px;background:#f3eff9;color:#6a6279;border:1px solid #e2d9ee}}
.verify.ok{{background:#ebf8f2;color:#0f6e51;border-color:#b5dfce}}
.loc{{font-size:12px;color:#6a6279;margin:2px 0 0}}
.finding h3{{flex-basis:100%;margin:6px 0 0}}
.finding p{{font-size:13px;margin:8px 0 0}}
.plain{{background:#f4f0ff;border:1px solid #ded2f6;border-radius:9px;padding:10px 13px;font-size:12.5px}}
pre{{margin:9px 0 0;padding:11px 13px;border-radius:9px;font-size:12px;overflow-x:auto;white-space:pre-wrap}}
pre.bad{{background:#fff5f6;border:1px solid #f2ccd2;color:#a63a4b}}
pre.diff{{background:#f2fbf7;border:1px solid #bfe4d3;color:#136b52}}
.by{{font-size:11px;color:#8a8199;margin-top:10px}}
.ok{{color:#0f6e51;font-weight:700}}
.limits{{background:#fff8ec;border:1px solid #eadfc2;border-radius:12px;padding:16px 20px}}
.limits li{{font-size:13px;margin:7px 0;color:#6b5a33}}
</style></head><body>
<h1>DebugMind AI — Project Analysis Report</h1>
<p class="sub">{esc(result['filename'])} · generated {datetime.now(timezone.utc).strftime('%Y-%m-%d %H:%M UTC')} ·
code never executed (static analysis only)</p>

<div class="grid">
  <div class="tile"><span>Files analysed</span><strong>{totals['files_analyzed']}</strong></div>
  <div class="tile"><span>Findings</span><strong>{totals['findings']}</strong></div>
  <div class="tile"><span>Fixes verified</span><strong>{verified}/{len(findings)}</strong></div>
  <div class="tile"><span>Critical</span><strong>{totals['by_severity'].get('critical', 0)}</strong></div>
</div>

<h2>Findings, ranked by severity</h2>
<table><thead><tr><th>#</th><th>File</th><th>Line</th><th>Severity</th><th>Category</th>
<th>Finding</th><th>Applied fix</th><th>Verified</th></tr></thead><tbody>
{trs}
</tbody></table>

<h2>Detail and applied fixes</h2>
{''.join(cards)}

<h2>Honest limits</h2>
<div class="limits"><ul>
<li>Analysis is static. Nothing was compiled into a binary or executed on the host.</li>
<li>A parse/compile check proves the patch is syntactically valid — not that the program is correct for every input.</li>
<li>Fixes stay review-only: they become training data only after a reviewer approves them.</li>
</ul></div>
</body></html>"""


def load_sources(result: dict, root: Path | None) -> dict[str, str]:
    """Original file text, used to show exactly which lines the patch adds."""
    sources: dict[str, str] = {}
    for entry in result["results"]:
        inline = entry["report"].get("source")
        if inline:
            sources[entry["path"]] = inline
            continue
        if root:
            candidate = root / entry["path"]
            if candidate.is_file():
                sources[entry["path"]] = candidate.read_text(errors="replace")
    return sources


def main() -> None:
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    if len(args) < 2:
        raise SystemExit("usage: project_report.py <result.json> <out-basename> [--sources=<project dir>]")
    root = None
    for a in sys.argv[1:]:
        if a.startswith("--sources="):
            root = Path(a.split("=", 1)[1])
    result = json.loads(Path(args[0]).read_text())
    out = Path(args[1])
    originals = load_sources(result, root)
    findings = rows(result)
    out.with_suffix(".md").write_text(markdown(result, findings, originals))
    out.with_suffix(".html").write_text(to_html(result, findings, originals))
    print(f"wrote {out.with_suffix('.md')} and {out.with_suffix('.html')} ({len(findings)} findings)")


if __name__ == "__main__":
    main()
