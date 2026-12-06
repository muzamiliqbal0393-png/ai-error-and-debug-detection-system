#!/usr/bin/env python3
"""Render every project document into one print-ready PDF.

Usage:
    python tools/build_combined_pdf.py <output.pdf> [--commit <sha>]

Why this exists next to `md_to_pdf.py`: that tool renders one document. The project now has
28 of them and a reader who wants "everything we did" should not have to open 28 files, so
this builds a single document with a cover, a table of contents, numbered sections and a
page footer that names the section you are in.

Ordering is deliberate, not alphabetical: the reader is taken from the summary of what this
is, into the phase-2 results that are current, then the supporting evidence, then the
historical phase-1 documents, then the operational guides. Superseded or environment-
specific documents are listed in an appendix rather than mixed in, so nobody reads a stale
number as if it were current.
"""

from __future__ import annotations

import argparse
import datetime as dt
import html
import re
import subprocess
import sys
from pathlib import Path

import markdown
from pygments import highlight
from pygments.formatters import HtmlFormatter
from pygments.lexers import get_lexer_by_name
from pygments.util import ClassNotFound
from weasyprint import HTML

ROOT = Path(__file__).resolve().parents[1]
DOCS = ROOT / "documentation"

# (file, title, blurb). Order is the reading order, see the module docstring.
CURRENT = [
    ("PHASE2_FINAL_SUMMARY.md", "Phase 2 — Final Delivery Summary",
     "Har measured number: old vs new metrics, dataset counts, training time, checkpoint "
     "paths, Docker SpotBugs results, aur 8 baqi limitations."),
    ("PHASE2_ML_REPORT.md", "Phase 2 — ML Quality Report",
     "Root-cause diagnosis, v4/v5 comparison, per-class tables, probe results, "
     "environment problems, reproduce commands."),
    ("PHASE2_STATUS_AUDIT.md", "Phase 2 — Requirement Audit",
     "Requirement-by-requirement status with the evidence for each one."),
    ("DATASETS.md", "Datasets",
     "Aathon datasets: source, licence, row counts, import method, aur kya reject hua."),
    ("ML_V3_RESULTS.md", "ML v3 Results",
     "Wo analysis jis se pata chala ke model language par label predict kar raha tha."),
    ("ML_RESULTS_2.0.md", "ML Results 2.0",
     "Pehla CodeBERT round: baseline numbers aur jo seekha gaya."),
    ("TRAINING_AND_DETECTION_GUIDE.md", "Training & Detection Guide",
     "Model kaise train hota hai, kaise load hota hai, aur detection pipeline kaise chalti hai."),
    ("TRAINING_PIPELINE.md", "Training Pipeline",
     "Data → corpus → LoRA → checkpoint → evaluation ka poora flow."),
    ("DETECTION_CAPABILITY_2.0.md", "Detection Capability",
     "Kaun se bugs pakde jate hain, kaun se nahi, aur kyun."),
    ("PATCH_ENGINE_2.0.md", "Deterministic Patch Engine",
     "Trusted repair path — har patch verify hota hai."),
    ("ARCHITECTURE.md", "Architecture",
     "Backend, frontend, analyzers, ML runtime ka structure."),
    ("API.md", "API Reference",
     "Har endpoint, request/response shape, aur error behaviour."),
    ("SECURITY.md", "Security",
     "Untrusted code kabhi backend host par execute nahi hota; docker isolation."),
    ("TESTING.md", "Testing",
     "231 tests, kya cover hota hai, kya skip hota hai aur kyun."),
    ("SIX_REQUIREMENTS.md", "Original Six Requirements",
     "Project ke shuru ke 6 requirements aur unka status."),
    ("TRACEABILITY.md", "Traceability",
     "Requirement → implementation → test mapping."),
    ("FRESH_CODE_VALIDATION.md", "Fresh Code Validation",
     "Naye code par testing ka record."),
    ("MULTI_ERROR_REPORT.md", "Multi-Error Report",
     "Ek file mein kai bugs — detection aur fixing ka record."),
    ("DEPLOYMENT.md", "Deployment",
     "Backend aur frontend deploy karne ka tareeqa."),
    ("DEPLOYMENT_2.0.md", "Deployment 2.0",
     "Vercel deployment ka updated setup."),
    ("IMPLEMENTATION_REPORT.md", "Implementation Report",
     "Phase 1 ka implementation record."),
    ("FINAL_PROJECT_REPORT.md", "Final Project Report",
     "Phase 1 ka closing report."),
    ("PHASE1_AUDIT_2.0.md", "Phase 1 Audit",
     "Phase 1 ka honest audit."),
]

# Read for completeness, but they are operational notes or superseded: kept in an appendix so
# the main body does not read like a changelog.
APPENDIX = [
    ("API_URL_SETUP.md", "API URL Setup"),
    ("DEPLOY_LOG.md", "Deployment Log"),
    ("DEPLOY_STATUS.md", "Deployment Status"),
    ("FRONTEND_POLISH.md", "Frontend Polish Notes"),
    ("GITHUB_PUSH_GUIDE.md", "GitHub Push Guide"),
]

CSS = """
@page {
  size: A4;
  margin: 20mm 16mm 18mm 16mm;
  @bottom-center {
    content: counter(page) " / " counter(pages);
    font-family: "DejaVu Sans", sans-serif; font-size: 8pt; color: #8a8a96;
  }
  @bottom-left {
    content: string(section);
    font-family: "DejaVu Sans", sans-serif; font-size: 8pt; color: #8a8a96;
  }
  @bottom-right {
    content: "DebugMind AI";
    font-family: "DejaVu Sans", sans-serif; font-size: 7.5pt; color: #b0b0bc;
  }
}
@page cover { margin: 0; @bottom-center { content: none } @bottom-left { content: none }
              @bottom-right { content: none } }

* { box-sizing: border-box }
body {
  font-family: "DejaVu Serif", "DejaVu Sans", Georgia, serif;
  font-size: 9.6pt; line-height: 1.62; color: #24242e; margin: 0;
  hyphens: auto;
}

/* ---------- cover ---------- */
.cover {
  page: cover; height: 297mm; padding: 42mm 26mm 26mm 26mm;
  background: linear-gradient(150deg, #17132c 0%, #241a45 52%, #33245e 100%);
  color: #fff; page-break-after: always;
}
.cover .eyebrow {
  font-family: "DejaVu Sans", sans-serif; font-size: 8.5pt; letter-spacing: 2.6pt;
  text-transform: uppercase; color: #b9a8f7; margin-bottom: 10mm;
}
.cover h1 {
  font-family: "DejaVu Sans", sans-serif; font-size: 30pt; line-height: 1.18;
  margin: 0 0 7mm 0; font-weight: 700; border: 0; padding: 0; color: #fff;
}
.cover .rule { width: 34mm; height: 3pt; background: #8f75f0; margin-bottom: 7mm }
.cover .sub {
  font-family: "DejaVu Sans", sans-serif; font-size: 11.5pt; color: #ddd6ff;
  line-height: 1.55; margin-bottom: 16mm;
}
.cover .meta {
  font-family: "DejaVu Sans", sans-serif; font-size: 8.8pt; line-height: 2.05;
  color: #cfc8ec; border-top: 1px solid rgba(255,255,255,.18); padding-top: 6mm;
}
.cover .meta b { color: #fff; font-weight: 600; display: inline-block; min-width: 30mm }
.cover .badge {
  margin-top: 14mm; padding: 5mm 6mm; border-radius: 2mm;
  background: rgba(255,255,255,.07); border: 1px solid rgba(185,168,247,.35);
  font-family: "DejaVu Sans", sans-serif; font-size: 8.4pt; line-height: 1.65; color: #e5dfff;
}

/* ---------- table of contents ---------- */
.toc { page-break-after: always }
.toc h2 {
  font-family: "DejaVu Sans", sans-serif; font-size: 17pt; color: #17132c;
  border: 0; margin: 0 0 6mm 0; padding: 0;
}
.toc .lede { font-size: 9.4pt; color: #55556a; margin-bottom: 7mm }
.toc ol { list-style: none; padding: 0; margin: 0 }
.toc li {
  padding: 2.4mm 0; border-bottom: .3pt dotted #d6d3e6;
  font-family: "DejaVu Sans", sans-serif;
}
.toc .n {
  color: #8f75f0; font-weight: 700; font-size: 8.5pt; margin-right: 4mm;
  display: inline-block; min-width: 6mm;
}
.toc .t { font-size: 10pt; font-weight: 600; color: #24242e }
.toc .d { display: block; font-size: 8.3pt; color: #6a6a80; margin-left: 10mm;
          margin-top: .8mm; line-height: 1.5 }

/* ---------- sections ---------- */
.section { page-break-before: always }
h1 {
  string-set: section content();
  font-family: "DejaVu Sans", sans-serif; font-size: 19pt; color: #17132c;
  margin: 0 0 2mm 0; padding-bottom: 3mm; border-bottom: 2pt solid #6b4fe0;
  line-height: 1.2;
}
.section .blurb {
  font-family: "DejaVu Sans", sans-serif; font-size: 8.8pt; color: #6a6a80;
  margin: 0 0 6mm 0; line-height: 1.55; font-style: italic;
}
h2 {
  font-family: "DejaVu Sans", sans-serif; font-size: 12.5pt; color: #2a2150;
  margin: 8mm 0 2.5mm 0; page-break-after: avoid;
}
h3 {
  font-family: "DejaVu Sans", sans-serif; font-size: 10.4pt; color: #3a3060;
  margin: 6mm 0 2mm 0; page-break-after: avoid;
}
h4 { font-family: "DejaVu Sans", sans-serif; font-size: 9.4pt; margin: 4mm 0 1.5mm 0 }
p { margin: 0 0 3mm 0 }

/* ---------- tables ---------- */
table {
  width: 100%; border-collapse: collapse; margin: 3mm 0 5mm 0;
  font-family: "DejaVu Sans", sans-serif; font-size: 7.9pt; line-height: 1.42;
  page-break-inside: avoid;
}
th {
  background: #f0ecfd; color: #2a2150; text-align: left; padding: 2mm 2.2mm;
  border: .4pt solid #d5cdf0; font-weight: 700;
}
td { padding: 1.7mm 2.2mm; border: .4pt solid #e2ddf0; vertical-align: top }
tr:nth-child(even) td { background: #fbfaff }

/* ---------- code ---------- */
pre {
  background: #f6f5fa; border: .4pt solid #e0dcee; border-left: 2.6pt solid #8f75f0;
  border-radius: 1mm; padding: 2.6mm 3mm; margin: 3mm 0 5mm 0;
  font-family: "DejaVu Sans Mono", monospace; font-size: 7.6pt; line-height: 1.45;
  page-break-inside: avoid; overflow-wrap: break-word;
}
pre code {
  background: none; color: #23232e; padding: 0; font-size: 7.6pt;
  white-space: pre-wrap; word-break: break-word;
}
code {
  font-family: "DejaVu Sans Mono", monospace; font-size: 8.3pt;
  background: #f2effb; padding: .2mm 1mm; border-radius: .8mm; color: #4a3a8a;
}

/* ---------- lists, quotes, links ---------- */
ul, ol { margin: 0 0 3mm 0; padding-left: 6mm }
li { margin-bottom: 1.1mm }
blockquote {
  margin: 3mm 0; padding: 2.5mm 4mm; background: #f7f5ff;
  border-left: 3pt solid #b9a8f7; color: #3a3355; font-size: 9pt;
}
blockquote p:last-child { margin-bottom: 0 }
a { color: #5b3fd6; text-decoration: none; word-break: break-all }
hr { border: 0; border-top: .5pt solid #ddd9ea; margin: 6mm 0 }
"""

COVER = """
<div class="cover">
  <div class="eyebrow">Final Year Project &middot; Complete Documentation</div>
  <h1>{title}</h1>
  <div class="rule"></div>
  <div class="sub">{subtitle}</div>
  <div class="meta">
    <b>Project</b>DebugMind AI &mdash; AI Software Debug &amp; Detection System<br/>
    <b>University</b>University of Narowal &mdash; BS Computer Science<br/>
    <b>Languages</b>Python, Java, C++<br/>
    <b>Documents</b>{count} documents, combined<br/>
    <b>Date</b>{date}<br/>
    <b>Commit</b>{commit}
  </div>
  <div class="badge">
    Har number repository ke apne output se padha gaya hai &mdash; evaluation JSON, checkpoint
    manifests, test runs &mdash; ya live deployment par measure kiya gaya. Jo kaam nahi hua wo
    failure ke tor par likha gaya hai, chhupaya nahi gaya.
  </div>
</div>
"""


# The project's Markdown uses emoji and box-drawing glyphs that the PDF font stack does not
# have; WeasyPrint then renders them as garbage bytes (a "→" came out as "%r"). Substituting
# portable text keeps the meaning and removes the corruption. Applied to prose only, never
# inside a fenced code block, where the characters are intentional.
GLYPH_MAP = {
    "\u2192": "->", "\u2190": "<-", "\u21d2": "=>", "\u2194": "<->",
    "\u2705": "[OK]", "\u274c": "[NO]", "\U0001f7e1": "[WARN]",
    "\u26a0\ufe0f": "[!]", "\u26a0": "[!]",
    "\u2500": "-", "\u2502": "|", "\u251c": "+-", "\u2514": "+-",
    "\u25bc": "v",
}


def sanitisie_glyphs(text: str) -> str:
    for bad, good in GLYPH_MAP.items():
        text = text.replace(bad, good)
    return text


def highlight_code(block: str, lang: str) -> str:
    try:
        lexer = get_lexer_by_name(lang)
    except ClassNotFound:
        return f"<pre><code>{html.escape(block)}</code></pre>"
    body = highlight(block, lexer, HtmlFormatter(nowrap=True, style="friendly"))
    return f"<pre><code>{body}</code></pre>"


def convert(md_text: str) -> str:
    fences: list[tuple[str, str, str]] = []

    def stash(match: re.Match) -> str:
        lang = (match.group(1) or "").strip().lower()
        token = f"\n\n@@CB{len(fences)}@@\n\n"
        fences.append((token, match.group(2), lang))
        return token

    text = re.sub(r"```([A-Za-z0-9_+-]*)\n(.*?)```", stash, md_text, flags=re.S)
    # fenced blocks are already stashed, so this only touches prose and tables
    text = sanitisie_glyphs(text)
    body = markdown.markdown(text, extensions=["tables", "fenced_code", "attr_list",
                                               "sane_lists", "toc"],
                             output_format="html5")
    for token, code, lang in fences:
        rendered = highlight_code(code, lang)
        body = body.replace(f"<p>{token.strip()}</p>", rendered)
        body = body.replace(token.strip(), rendered)
    return body


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output")
    parser.add_argument("--commit", default="")
    parser.add_argument("--title", default="DebugMind AI — Complete Project Documentation")
    args = parser.parse_args()

    commit = args.commit
    if not commit:
        try:
            commit = subprocess.run(["git", "rev-parse", "--short", "HEAD"], cwd=ROOT,
                                    capture_output=True, text=True, timeout=15).stdout.strip()
        except (OSError, subprocess.SubprocessError):
            commit = "unknown"

    sections: list[tuple[str, str, str, str]] = []  # (title, blurb, html, anchor)
    for index, (filename, title, blurb) in enumerate(CURRENT, 1):
        path = DOCS / filename
        if not path.is_file():
            print(f"  skip (missing): {filename}", file=sys.stderr)
            continue
        text = path.read_text(encoding="utf-8")
        # The cover already carries the title; drop a duplicate leading H1.
        text = re.sub(r"\A#\s+[^\n]+\n", "", text)
        sections.append((title, blurb, convert(text), f"sec{index}"))

    appendix: list[tuple[str, str]] = []
    for filename, title in APPENDIX:
        path = DOCS / filename
        if path.is_file():
            text = re.sub(r"\A#\s+[^\n]+\n", "", path.read_text(encoding="utf-8"))
            appendix.append((title, convert(text)))

    toc_items = "\n".join(
        f'<li><span class="n">{number:02d}</span>'
        f'<span class="t">{html.escape(title)}</span>'
        f'<span class="d">{html.escape(blurb)}</span></li>'
        for number, (title, blurb, _html, _anchor) in enumerate(sections, 1))
    toc = f"""
<div class="toc">
  <h2>Contents</h2>
  <p class="lede">Reading order: summary to current phase-2 results to supporting
  evidence to phase-1 history to operational guides. Superseded notes are in the
  appendix so a stale number cannot be read as a current one.</p>
  <ol>{toc_items}</ol>
</div>
"""

    body = []
    for title, blurb, content, anchor in sections:
        body.append(f'<div class="section" id="{anchor}"><h1>{html.escape(title)}</h1>'
                    f'<p class="blurb">{html.escape(blurb)}</p>{content}</div>')

    if appendix:
        idx = len(sections) + 1
        parts = [f'<h1>{idx}. Appendix — operational notes</h1>',
                 '<p class="blurb">Deployment logs, URL setup and frontend polish notes. '
                 'Included for completeness; these are notes, not results.</p>']
        for title, content in appendix:
            parts.append(f"<h2>{html.escape(title)}</h2>{content}")
        body.append(f'<div class="section">{"".join(parts)}</div>')

    doc = f"""<!doctype html><html><head><meta charset="utf-8"><style>{CSS}</style></head>
<body>
{COVER.format(title=html.escape(args.title),
               subtitle="Poore project ka ek document — phase 2 results, datasets, "
                        "training, evaluation, tests, aur jo nahi ho saka.",
               count=len(sections), date=dt.date.today().isoformat(),
               commit=html.escape(commit))}
{toc}
{"".join(body)}
</body></html>"""

    output = Path(args.output).resolve()
    output.parent.mkdir(parents=True, exist_ok=True)
    html_path = output.with_suffix(".html")
    html_path.write_text(doc, encoding="utf-8")
    HTML(string=doc, base_url=str(DOCS)).write_pdf(str(output))
    print(f"PDF  : {output}  ({output.stat().st_size / 1024:.0f} KB)")
    print(f"HTML : {html_path}")
    print(f"docs : {len(sections)} sections + {len(appendix)} appendix notes")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
