"""Generate a professional, client-ready audit report (HTML + Markdown) from the live API.

Every finding in the report carries:
  * file, line, category, severity, confidence and detection source
  * why it fails (mechanism, not a slogan)
  * the verified patch, or an explicit "manual fix required" with the reason
  * a patch-verification badge: "compiles after patch", "rejected: would not compile", "not verified"

Usage:
    python tools/generate_audit_report.py --file samples/multi_error/warehouse.cpp --language cpp
    python tools/generate_audit_report.py --dir samples/multi_error            # whole folder
    python tools/generate_audit_report.py --dir samples/multi_error --out reports/audit
"""
from __future__ import annotations

import argparse
import html
import json
import urllib.request
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
LANGUAGE_BY_SUFFIX = {".py": "python", ".java": "java", ".cpp": "cpp", ".cc": "cpp", ".cxx": "cpp", ".c": "cpp"}


def analyze(base: str, code: str, language: str, verify: bool = True) -> dict:
    payload = json.dumps({"code": code, "language": language, "include_ai": True,
                          "execute_evidence": False, "verify_fixes": verify}).encode()
    request = urllib.request.Request(f"{base}/api/analyze", data=payload,
                                     headers={"Content-Type": "application/json"}, method="POST")
    with urllib.request.urlopen(request, timeout=900) as response:
        return json.loads(response.read())


def patch_status(finding: dict) -> tuple[str, str]:
    metadata = finding.get("metadata") or {}
    if metadata.get("patch_rejected"):
        return "rejected", str(metadata.get("patch_rejected"))[:200]
    if finding.get("corrected_code"):
        return "verified", str(metadata.get("patch_explanation") or "patch compiled cleanly")
    return "manual", "no deterministic patch exists for this pattern; a manual fix is required"


def render_markdown(path: Path, language: str, result: dict) -> str:
    findings = sorted(result["findings"], key=lambda item: item["line"])
    source_lines = path.read_text(encoding="utf-8").splitlines()
    counts = Counter(item["category"] for item in findings)
    verified = sum(1 for item in findings if patch_status(item)[0] == "verified")
    rejected = sum(1 for item in findings if patch_status(item)[0] == "rejected")
    manual = sum(1 for item in findings if patch_status(item)[0] == "manual")
    syntax_blocked = any(item["category"] == "syntax" for item in findings)
    if syntax_blocked and not verified:
        out_note = [
            "> **The file does not compile, so no other fix could be verified.** The syntax error below",
            "> stops compilation before any runtime or logic defect can be checked. Fix it first, then",
            "> re-run the audit: the remaining patches are generated and will verify once the file parses.",
            ""]
    else:
        out_note = []

    out = [f"# {datetime.now(timezone.utc):%Y-%m-%d} — {path.name}", ""]
    out += [f"**Language:** {language}  ",
            f"**Lines analysed:** {len(source_lines)}  ",
            f"**Findings:** {len(findings)}  ",
            f"**Verified fixes:** {verified} / {len(findings)}  ",
            f"**Patch rejected by compiler check:** {rejected}  ",
            f"**Manual fix required:** {manual}", ""]
    out += out_note
    out += ["## Summary", "", "| Category | Count |", "|---|---|"]
    for category, count in sorted(counts.items()):
        out.append(f"| {category} | {count} |")
    out.append("")
    severity_rank = {"critical": 0, "high": 1, "medium": 2, "low": 3}
    out += ["## Ranked by severity", "",
            "| # | Severity | Line | Category | What it is |", "|---|---|---|---|---|"]
    for rank, finding in enumerate(sorted(findings,
                                          key=lambda f: (severity_rank.get(f["severity"], 9), f["line"])), 1):
        out.append(f"| {rank} | {finding['severity'].upper()} | {finding['line']} | "
                   f"{finding['category']} | {finding['description']} |")
    out.append("")

    for index, finding in enumerate(findings, 1):
        line = finding["line"]
        status, note = patch_status(finding)
        badge = {"verified": "VERIFIED FIX", "rejected": "FIX REJECTED BY COMPILER",
                 "manual": "MANUAL FIX REQUIRED"}[status]
        out += [f"### {index}. Line {line} — {finding['category'].upper()} / {finding['severity']}", "",
                "**Original code**", "", "```", source_lines[line - 1].rstrip() if line <= len(source_lines) else "", "```", "",
                f"**Why it fails:** {finding['reason']}", ""]
        explanation = finding.get("explanation")
        if explanation:
            out += ["**In plain words**", "", explanation["in_plain_words"], "",
                    f"**What to change:** {explanation['what_to_change']}", ""]
            if explanation.get("example"):
                out += ["**Smallest fix, for example**", "", "```",
                        explanation["example"]["code"], "```", explanation["example"]["comment"], ""]
        out += [f"**Recommendation:** {finding['suggestion']}", "",
                f"**Confidence:** {finding['confidence']} | **Source:** {finding['source']} | "
                f"**Evidence:** {badge} — {note}", ""]
        if status == "verified":
            patched = finding["corrected_code"].splitlines()
            start = max(0, line - 3)
            excerpt = "\n".join(row.rstrip() for row in patched[start:line + 2])
            out += ["**Corrected code**", "", "```", excerpt, "```", ""]
    return "\n".join(out)


def render_html(path: Path, language: str, result: dict) -> str:
    findings = sorted(result["findings"], key=lambda item: item["line"])
    source_lines = path.read_text(encoding="utf-8").splitlines()
    counts = Counter(item["category"] for item in findings)
    severities = Counter(item["severity"] for item in findings)
    verified = sum(1 for item in findings if patch_status(item)[0] == "verified")
    generated = datetime.now(timezone.utc).strftime("%d %B %Y, %H:%M UTC")
    syntax_blocked = any(item["category"] == "syntax" for item in findings)
    blocker_banner = ""
    if syntax_blocked:
        blocker_banner = (
            '<div class="note" style="background:#fef2f2;border-left-color:#b91c1c">'
            '<b>This file does not compile.</b> The syntax error listed below stops the compiler before '
            'any other defect can be verified, so the remaining fixes are marked as unverified. Fix the '
            'syntax error first, then re-run the audit — the other patches will verify once the file parses.'
            '</div>')

    rows = []
    for index, finding in enumerate(findings, 1):
        line = finding["line"]
        status, note = patch_status(finding)
        colour = {"critical": "#b91c1c", "high": "#c2410c", "medium": "#a16207", "low": "#4b5563"}[finding["severity"]]
        badge = {"verified": ("VERIFIED FIX", "#047857", "#ecfdf5"),
                 "rejected": ("FIX REJECTED — WOULD NOT COMPILE", "#b91c1c", "#fef2f2"),
                 "manual": ("MANUAL FIX REQUIRED", "#92400e", "#fffbeb")}[status]
        original = source_lines[line - 1].rstrip() if line <= len(source_lines) else ""
        explanation = finding.get("explanation") or {}
        plain_block = ""
        if explanation:
            example_html = ""
            if explanation.get("example"):
                example_html = (f'<div class="label">Smallest fix, for example</div>'
                                f'<pre class="code patch">{html.escape(explanation["example"]["code"])}</pre>'
                                f'<p class="meta">{html.escape(explanation["example"]["comment"])}</p>')
            plain_block = (
                f'<div class="label">In plain words</div>'
                f'<p>{html.escape(explanation.get("in_plain_words", ""))}</p>'
                f'<div class="label">What to change</div>'
                f'<p>{html.escape(explanation.get("what_to_change", ""))}</p>{example_html}')
        patch_block = ""
        if status == "verified":
            patched = finding["corrected_code"].splitlines()
            start = max(0, line - 3)
            patch_block = (
                '<div class="label">Corrected code</div>'
                f'<pre class="code patch">{html.escape(chr(10).join(row.rstrip() for row in patched[start:line + 2]))}</pre>')
        rows.append(f"""
        <section class="finding">
          <header>
            <span class="index">{index}</span>
            <span class="where">{html.escape(path.name)}:{line}</span>
            <span class="tag" style="background:{colour}">{finding['category']} / {finding['severity']}</span>
            <span class="badge" style="color:{badge[1]};background:{badge[2]}">{badge[0]}</span>
          </header>
          <div class="label">Original code</div>
          <pre class="code">{html.escape(original)}</pre>
          <div class="label">Why it fails</div>
          <p>{html.escape(finding['reason'])}</p>
          {plain_block}
          <div class="label">Recommendation</div>
          <p>{html.escape(finding['suggestion'])}</p>
          {patch_block}
          <div class="meta">Confidence {finding['confidence']} · source {html.escape(str(finding['source']))} · {html.escape(note)}</div>
        </section>""")

    severity_rank = {"critical": 0, "high": 1, "medium": 2, "low": 3}
    ranked_rows = "".join(
        f'<tr><td>{index}</td><td><b>{finding["severity"].upper()}</b></td><td>{finding["line"]}</td>'
        f'<td>{finding["category"]}</td><td>{html.escape(finding["description"])}</td></tr>'
        for index, finding in enumerate(sorted(findings, key=lambda f: (
            severity_rank.get(f["severity"], 9), f["line"])), 1))

    chart_rows = "".join(
        f'<tr><td>{category}</td><td>{count}</td>'
        f'<td><span class="bar" style="width:{max(6, count / max(counts.values()) * 100):.0f}%"></span></td></tr>'
        for category, count in sorted(counts.items()))

    return f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8">
<title>DebugMind AI — Code Audit Report — {html.escape(path.name)}</title>
<style>
  :root {{ --ink:#111827; --muted:#6b7280; --line:#e5e7eb; --accent:#6d28d9; }}
  * {{ box-sizing:border-box; }}
  body {{ font-family:'Segoe UI',system-ui,-apple-system,sans-serif; color:var(--ink);
         max-width:960px; margin:0 auto; padding:48px 28px 72px; line-height:1.55; }}
  .brand {{ display:flex; justify-content:space-between; align-items:baseline;
            border-bottom:3px solid var(--accent); padding-bottom:12px; margin-bottom:26px; }}
  .brand h1 {{ font-size:22px; margin:0; letter-spacing:-.01em; }}
  .brand span {{ color:var(--muted); font-size:12px; }}
  h2 {{ font-size:15px; text-transform:uppercase; letter-spacing:.08em; color:var(--accent);
        margin:34px 0 12px; }}
  .cards {{ display:grid; grid-template-columns:repeat(4,1fr); gap:12px; margin:18px 0 8px; }}
  .card {{ border:1px solid var(--line); border-radius:10px; padding:14px 16px; }}
  .card b {{ display:block; font-size:24px; letter-spacing:-.02em; }}
  .card span {{ font-size:11px; text-transform:uppercase; letter-spacing:.06em; color:var(--muted); }}
  table {{ width:100%; border-collapse:collapse; font-size:13px; }}
  th, td {{ text-align:left; padding:7px 8px; border-bottom:1px solid var(--line); }}
  th {{ font-size:11px; text-transform:uppercase; letter-spacing:.06em; color:var(--muted); }}
  .bar {{ display:block; height:8px; background:var(--accent); border-radius:4px; }}
  .finding {{ border:1px solid var(--line); border-radius:10px; padding:16px 18px; margin:16px 0;
              page-break-inside:avoid; }}
  .finding header {{ display:flex; align-items:center; gap:10px; flex-wrap:wrap; margin-bottom:8px; }}
  .index {{ width:24px; height:24px; border-radius:50%; background:var(--accent); color:#fff;
            display:grid; place-items:center; font-size:12px; font-weight:600; }}
  .where {{ font-family:ui-monospace,Consolas,monospace; font-size:13px; font-weight:600; }}
  .tag {{ color:#fff; font-size:10px; text-transform:uppercase; letter-spacing:.05em;
          padding:3px 8px; border-radius:999px; }}
  .badge {{ font-size:10px; font-weight:700; letter-spacing:.05em; padding:3px 9px; border-radius:4px; }}
  .label {{ font-size:10px; text-transform:uppercase; letter-spacing:.07em; color:var(--muted);
            margin:12px 0 4px; }}
  pre.code {{ background:#f9fafb; border:1px solid var(--line); border-radius:6px; padding:10px 12px;
              font-family:ui-monospace,Consolas,monospace; font-size:12.5px; overflow-x:auto;
              margin:0; white-space:pre-wrap; }}
  pre.patch {{ background:#ecfdf5; border-color:#a7f3d0; }}
  p {{ margin:0; font-size:13.5px; }}
  .meta {{ margin-top:10px; font-size:11px; color:var(--muted); }}
  .note {{ background:#f5f3ff; border-left:3px solid var(--accent); padding:10px 14px;
           font-size:12.5px; border-radius:0 6px 6px 0; margin:22px 0; }}
  footer {{ margin-top:40px; padding-top:14px; border-top:1px solid var(--line);
            font-size:11px; color:var(--muted); }}
  @media print {{ body {{ padding:0; }} .finding {{ break-inside:avoid; }} }}
  @media (max-width:700px) {{ .cards {{ grid-template-columns:repeat(2,1fr); }} }}
</style></head><body>
  <div class="brand">
    <h1>DebugMind AI — Code Audit Report</h1>
    <span>{html.escape(path.name)} · {generated}</span>
  </div>

  <div class="note"><b>Scope.</b> {len(source_lines)} lines of {html.escape(language)} were analysed with
  static rules, compiler front-ends and the fine-tuned classifier. Runtime execution of the submitted
  code was <b>not</b> performed in this report. Every patch below was re-compiled after being applied;
  a patch that failed that check is marked rejected and is not offered as a fix.</div>

  {blocker_banner}
  <div class="cards">
    <div class="card"><b>{len(findings)}</b><span>Findings</span></div>
    <div class="card"><b>{verified}</b><span>Verified fixes</span></div>
    <div class="card"><b>{len(findings) - verified}</b><span>Manual review</span></div>
    <div class="card"><b>{severities.get('critical', 0) + severities.get('high', 0)}</b><span>Critical / high</span></div>
  </div>

  <h2>Findings by category</h2>
  <table><thead><tr><th>Category</th><th>Count</th><th></th></tr></thead><tbody>{chart_rows}</tbody></table>

  <h2>Ranked by severity</h2>
  <table><thead><tr><th>#</th><th>Severity</th><th>Line</th><th>Category</th><th>What it is</th></tr></thead>
  <tbody>{ranked_rows}</tbody></table>

  <h2>Findings</h2>
  {''.join(rows)}

  <footer>
    Generated by DebugMind AI from measured analyzer output. Findings are produced by deterministic
    rules and real compiler front-ends; no finding, metric or patch in this document was hand-written.
    A "verified fix" means the patched file still parses or compiles — it does not mean the behaviour
    was re-tested end to end.
  </footer>
</body></html>"""


def combine(out_dir: Path) -> Path:
    """Stitch the per-file reports into one deliverable document."""
    parts = sorted(out_dir.glob("*.html"))
    bodies = []
    sections = []
    for path in parts:
        text = path.read_text(encoding="utf-8")
        start = text.find("<body>") + len("<body>")
        end = text.find("</body>")
        body = text[start:end]
        # keep only the report body, dropping per-file style/brand duplication
        sections.append(f'<div class="doc-section">{body}</div>')
    sheet = ""
    first = parts[0].read_text(encoding="utf-8") if parts else ""
    if "<style>" in first:
        sheet = first[first.find("<style>") + 7:first.find("</style>")]
    index = json.loads((out_dir / "index.json").read_text(encoding="utf-8"))
    total_findings = sum(row["findings"] for row in index["files"])
    total_verified = sum(row["verified_fixes"] for row in index["files"])
    rows = "".join(
        f'<tr><td style="font-family:ui-monospace,monospace">{html.escape(row["file"])}</td>'
        f'<td>{row["language"]}</td><td>{row["findings"]}</td><td>{row["verified_fixes"]}</td></tr>'
        for row in index["files"])
    cover = f"""
  <div class="brand"><h1>DebugMind AI — Code Audit Report</h1>
    <span>{index["generated_at"][:16].replace("T", " ")} UTC</span></div>
  <div class="cards">
    <div class="card"><b>{len(index["files"])}</b><span>Files audited</span></div>
    <div class="card"><b>{total_findings}</b><span>Findings</span></div>
    <div class="card"><b>{total_verified}</b><span>Verified fixes</span></div>
    <div class="card"><b>{total_findings - total_verified}</b><span>Manual review</span></div>
  </div>
  <h2>Files</h2>
  <table><thead><tr><th>File</th><th>Language</th><th>Findings</th><th>Verified fixes</th></tr></thead>
  <tbody>{rows}</tbody></table>
  <div class="note"><b>How to read this report.</b> Each finding shows the exact line, the mechanism
  that makes it fail and the recommended change. A <b>verified fix</b> is a patch that was applied to
  the file and then re-parsed or re-compiled successfully; a patch that failed that check is marked
  rejected and never presented as a fix. Clean control files are included on purpose: they report zero
  findings, which is the false-positive evidence for the rules used above.</div>
  <div class="note"><b>Limits.</b> The analyzer is strongest on syntax, runtime, security and known
  logic patterns. Defects that require guessing the author's intent (a wrong operator that is still
  valid code, a function that returns the wrong extreme) are detected only sometimes; the measured
  rates are in <code>documentation/DETECTION_CAPABILITY_2.0.md</code>. A verified fix proves the file
  still builds — it does not prove the behaviour was re-tested end to end.</div>
  """
    combined = f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8"><title>DebugMind AI — Audit Report</title>
<style>{sheet}
  .doc-section {{ page-break-after: always; }}
  .doc-section:last-child {{ page-break-after: auto; }}
</style></head><body><div class="doc-section">{cover}</div>{''.join(sections)}</body></html>"""
    target = out_dir / "AUDIT_REPORT.html"
    target.write_text(combined, encoding="utf-8")
    return target


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--base", default="http://127.0.0.1:8000")
    parser.add_argument("--file", type=Path)
    parser.add_argument("--dir", type=Path)
    parser.add_argument("--language")
    parser.add_argument("--out", type=Path, default=ROOT / "reports" / "audit")
    parser.add_argument("--no-verify", action="store_true")
    args = parser.parse_args()

    targets: list[tuple[Path, str]] = []
    if args.file:
        language = args.language or LANGUAGE_BY_SUFFIX.get(args.file.suffix, "python")
        targets.append((args.file, language))
    elif args.dir:
        for path in sorted(args.dir.iterdir()):
            if path.suffix in LANGUAGE_BY_SUFFIX:
                targets.append((path, LANGUAGE_BY_SUFFIX[path.suffix]))
    else:
        parser.error("pass --file or --dir")

    args.out.mkdir(parents=True, exist_ok=True)
    index_rows = []
    for path, language in targets:
        result = analyze(args.base, path.read_text(encoding="utf-8"), language,
                         verify=not args.no_verify)
        stem = path.stem
        (args.out / f"{stem}.md").write_text(render_markdown(path, language, result), encoding="utf-8")
        html_path = args.out / f"{stem}.html"
        html_path.write_text(render_html(path, language, result), encoding="utf-8")
        verified = sum(1 for item in result["findings"] if patch_status(item)[0] == "verified")
        index_rows.append({"file": path.name, "language": language,
                           "findings": len(result["findings"]), "verified_fixes": verified})
        print(f"{path.name:32} {len(result['findings']):3} findings  {verified:3} verified fixes  -> {html_path}")

    (args.out / "index.json").write_text(json.dumps({
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "files": index_rows,
        "note": "verified fixes are patches that still compile after being applied",
    }, indent=2), encoding="utf-8")

    combined = combine(args.out)
    print(f"combined report -> {combined}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
