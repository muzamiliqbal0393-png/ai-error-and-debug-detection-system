#!/usr/bin/env python3
"""Render a project Markdown document to a print-ready PDF.

Usage:
    python tools/md_to_pdf.py <input.md> <output.pdf> [--title "..."] [--subtitle "..."]

Uses Markdown (with tables/fenced code) -> styled HTML -> WeasyPrint.
Code blocks are syntax highlighted with Pygments and wrapped so nothing runs off the page.
"""

from __future__ import annotations

import argparse
import datetime as dt
import html
import re
import sys
from pathlib import Path

import markdown
from pygments import highlight
from pygments.formatters import HtmlFormatter
from pygments.lexers import get_lexer_by_name
from pygments.util import ClassNotFound
from weasyprint import HTML

CSS = """
@page {
  size: A4;
  margin: 20mm 16mm 18mm 16mm;
  @bottom-center {
    content: counter(page) " / " counter(pages);
    font-family: "DejaVu Sans", sans-serif;
    font-size: 8pt;
    color: #8a8a96;
  }
  @bottom-right {
    content: "DebugMind AI";
    font-family: "DejaVu Sans", sans-serif;
    font-size: 8pt;
    color: #b0b0bb;
  }
}
@page :first { margin: 0; @bottom-center { content: none } @bottom-right { content: none } }

* { box-sizing: border-box }
body {
  font-family: "DejaVu Sans", "Liberation Sans", sans-serif;
  font-size: 9.6pt;
  line-height: 1.55;
  color: #23232e;
  hyphens: auto;
}

/* ---------- cover ---------- */
.cover {
  page-break-after: always;
  height: 297mm;
  background: #14121f;
  color: #fff;
  padding: 42mm 22mm 20mm 22mm;
  position: relative;
}
.cover .eyebrow {
  font-size: 9pt; letter-spacing: .22em; text-transform: uppercase;
  color: #a99cf5; margin-bottom: 12mm;
}
.cover h1 {
  font-size: 30pt; line-height: 1.15; margin: 0 0 6mm 0;
  color: #fff; border: none; padding: 0; font-weight: 700;
}
.cover .sub {
  font-size: 12pt; color: #c8c4e8; line-height: 1.5; margin-bottom: 16mm;
}
.cover .rule { width: 34mm; height: 3px; background: #7c5cf5; margin-bottom: 14mm; }
.cover .meta { font-size: 9pt; color: #9d9ab5; line-height: 1.9; }
.cover .meta b { color: #e8e6f6; font-weight: 600; }
.cover .badge {
  position: absolute; bottom: 22mm; left: 22mm; right: 22mm;
  border-top: 1px solid #2e2a45; padding-top: 6mm;
  font-size: 8.2pt; color: #8f8ba8; line-height: 1.7;
}

/* ---------- headings ---------- */
h1, h2, h3, h4 { font-family: "DejaVu Sans", sans-serif; font-weight: 700; color: #14121f }
h1 {
  font-size: 17pt; margin: 12mm 0 4mm 0; padding-bottom: 2.5mm;
  border-bottom: 2px solid #7c5cf5; page-break-after: avoid;
}
h1:first-of-type { margin-top: 0 }
h2 { font-size: 12.6pt; margin: 8mm 0 3mm 0; color: #2b2140; page-break-after: avoid }
h3 { font-size: 10.4pt; margin: 6mm 0 2mm 0; color: #3d3357; page-break-after: avoid }
h4 { font-size: 9.8pt; margin: 4mm 0 1.5mm 0; color: #4a4066 }

p { margin: 0 0 2.6mm 0 }
strong { color: #14121f }
hr { border: none; border-top: 1px solid #e3e0ee; margin: 7mm 0 }

/* ---------- tables ---------- */
table {
  width: 100%; border-collapse: collapse; margin: 3mm 0 5mm 0;
  font-size: 8.4pt; page-break-inside: avoid;
}
thead { background: #f2effc }
th {
  text-align: left; padding: 2.2mm 2.4mm; font-weight: 700; color: #241b3d;
  border-bottom: 1.4px solid #c9bfee; font-size: 8.3pt;
}
td { padding: 1.9mm 2.4mm; border-bottom: 1px solid #ece9f6; vertical-align: top }
tbody tr:nth-child(even) { background: #fbfaff }

/* ---------- code ---------- */
code {
  font-family: "DejaVu Sans Mono", monospace; font-size: 8.1pt;
  background: #f4f2fc; color: #4a2f9e; padding: .4mm 1.2mm; border-radius: 2px;
}
pre {
  background: #fbfaff; border: 1px solid #e6e2f5; border-left: 3px solid #7c5cf5;
  border-radius: 3px; padding: 3mm 3.4mm; margin: 3mm 0 4mm 0;
  page-break-inside: avoid; overflow-wrap: break-word;
}
pre code {
  background: none; color: #23232e; padding: 0; font-size: 7.7pt; line-height: 1.45;
  white-space: pre-wrap; word-break: break-word;
}

/* ---------- lists ---------- */
ul, ol { margin: 0 0 3mm 0; padding-left: 6mm }
li { margin-bottom: 1.2mm }
li > ul, li > ol { margin-top: 1.2mm }

/* ---------- blockquote ---------- */
blockquote {
  margin: 3mm 0; padding: 2.5mm 4mm; background: #f7f5ff;
  border-left: 3px solid #b9a8f7; color: #3a3355; font-size: 9pt;
}
blockquote p:last-child { margin-bottom: 0 }

/* ---------- links ---------- */
a { color: #5b3fd6; text-decoration: none; word-break: break-all }
"""

COVER = """
<div class="cover">
  <div class="eyebrow">Final Year Project · Documentation</div>
  <h1>{title}</h1>
  <div class="rule"></div>
  <div class="sub">{subtitle}</div>
  <div class="meta">
    <b>Project</b> &nbsp;DebugMind AI — AI Software Debug &amp; Detection System<br/>
    <b>University</b> &nbsp;University of Narowal — BS Computer Science<br/>
    <b>Languages</b> &nbsp;Python, Java, C++<br/>
    <b>Document date</b> &nbsp;{date}<br/>
    <b>Commit</b> &nbsp;{commit}
  </div>
  <div class="badge">
    Every figure in this document was read from the repository's own output —
    <span style="color:#c8c4e8">{metrics}</span> — or measured against the live deployment.
    Results that did not work are reported as failures, not omitted.
  </div>
</div>
"""


def highlight_code(block: str, lang: str) -> str:
    """Return highlighted HTML for a fenced code block, falling back to escaped text."""
    try:
        lexer = get_lexer_by_name(lang)
    except ClassNotFound:
        return f"<pre><code>{html.escape(block)}</code></pre>"
    formatter = HtmlFormatter(nowrap=True, style="friendly")
    body = highlight(block, lexer, formatter)
    return f"<pre><code>{body}</code></pre>"


def convert(md_text: str) -> str:
    """Markdown -> HTML with fenced code highlighted separately from tables."""
    # Pull fenced blocks out first so the Markdown table/footnote processors cannot touch them.
    fences: list[tuple[str, str, str]] = []

    def stash(match: re.Match) -> str:
        lang = (match.group(1) or "").strip().lower()
        code = match.group(2)
        token = f"\n\n@@CODEBLOCK{len(fences)}@@\n\n"
        fences.append((token, code, lang))
        return token

    text = re.sub(r"```([A-Za-z0-9_+-]*)\n(.*?)```", stash, md_text, flags=re.S)

    body = markdown.markdown(
        text,
        extensions=["tables", "fenced_code", "attr_list", "sane_lists", "toc"],
        output_format="html5",
    )

    for token, code, lang in fences:
        body = body.replace(f"<p>{token.strip()}</p>", highlight_code(code, lang))
        body = body.replace(token.strip(), highlight_code(code, lang))
    return body


def build(md_path: Path, pdf_path: Path, title: str, subtitle: str, commit: str) -> None:
    md_text = md_path.read_text(encoding="utf-8")

    # The cover carries the title, so drop a leading H1 that would only repeat it.
    md_text = re.sub(r"\A#\s+[^\n]+\n", "", md_text)

    body = convert(md_text)
    today = dt.date.today().isoformat()
    doc = f"""<!doctype html><html><head><meta charset="utf-8"><style>{CSS}</style></head><body>
{COVER.format(title=html.escape(title), subtitle=html.escape(subtitle), date=today, commit=commit,
              metrics="<i>reports/evaluation/*.json, ml/checkpoints/*/metrics.json</i>")}
{body}
</body></html>"""

    html_path = pdf_path.with_suffix(".html")
    html_path.write_text(doc, encoding="utf-8")
    HTML(string=doc, base_url=str(md_path.parent)).write_pdf(str(pdf_path))
    print(f"PDF  : {pdf_path}  ({pdf_path.stat().st_size / 1024:.0f} KB)")
    print(f"HTML : {html_path}")


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("input")
    ap.add_argument("output")
    ap.add_argument("--title", default=None)
    ap.add_argument("--subtitle", default=None)
    ap.add_argument("--commit", default="")
    args = ap.parse_args()

    md_path = Path(args.input).resolve()
    pdf_path = Path(args.output).resolve()
    title = args.title or md_path.stem.replace("_", " ")
    subtitle = args.subtitle or ""
    build(md_path, pdf_path, title, subtitle, args.commit)
    return 0


if __name__ == "__main__":
    sys.exit(main())
