"""A small, dependency-free PDF writer used for analysis and history reports.

Why not ReportLab: the deployment target is an academic CPU host and the dependency list is kept
short on purpose. A report is text on numbered A4 pages, which PDF expresses directly, so this
module writes the file itself:

* objects are emitted in order with a real cross-reference table and ``startxref`` offset, so any
  reader (and ``pypdf``) opens the result;
* every page's content stream is Flate-compressed, and each literal string is escaped -- an
  unbalanced ``(`` or a backslash in a code snippet cannot corrupt the syntax;
* non-Latin characters are transliterated instead of dropped: the base-14 fonts cannot carry them,
  and silently losing ``é`` or ``₨`` from a report would be a lie about the source.
"""
from __future__ import annotations

import re
import unicodedata
import zlib
from datetime import datetime, timezone

PAGE_WIDTH, PAGE_HEIGHT = 595, 842          # A4 in points
MARGIN = 56
BODY_SIZE, HEADING_SIZE, TITLE_SIZE = 10, 12, 17
LEADING = 14
WRAP_COLUMNS = 92

# Substitutes for characters that have no base-14 glyph but a well-known ASCII rendering.
_SUBSTITUTIONS = {
    "\u2014": "-", "\u2013": "-", "\u2018": "'", "\u2019": "'", "\u201c": '"', "\u201d": '"',
    "\u2022": "*", "\u2026": "...", "\u00b7": "-", "\u2192": "->", "\u20b9": "Rs.",
    "\u2265": ">=", "\u2264": "<=", "\u00d7": "x", "\u2713": "OK", "\u00a0": " ",
}


def _latin(text: str) -> str:
    """Fold text into the ASCII range the base-14 fonts can actually draw."""
    out = []
    for character in unicodedata.normalize("NFKD", text or ""):
        if character in _SUBSTITUTIONS:
            out.append(_SUBSTITUTIONS[character])
        elif ord(character) < 128:
            out.append(character)
        elif unicodedata.combining(character):
            continue
        else:
            out.append("?")
    return "".join(out)


def _escape(text: str) -> str:
    return text.replace("\\", r"\\").replace("(", r"\(").replace(")", r"\)").replace("\r", " ")


def _wrap(line: str, width: int = WRAP_COLUMNS) -> list[str]:
    if not line:
        return [""]
    words, rows, current = line.split(" "), [], ""
    for word in words:
        candidate = f"{current} {word}".strip()
        if len(candidate) <= width:
            current = candidate
        else:
            if current:
                rows.append(current)
            # A single token longer than the column (a long path or URL) is hard-split.
            while len(word) > width:
                rows.append(word[:width])
                word = word[width:]
            current = word
    rows.append(current)
    return rows


def _markdown_lines(markdown: str) -> list[tuple[str, int]]:
    """(text, size) pairs: headings are a little larger, fences and rules become plain text."""
    lines: list[tuple[str, int]] = []
    for raw in (markdown or "").splitlines():
        stripped = raw.rstrip()
        if stripped.startswith("```"):
            continue
        heading = re.match(r"^(#{1,6})\s+(.*)$", stripped)
        if heading:
            size = TITLE_SIZE if len(heading.group(1)) == 1 else HEADING_SIZE
            lines.append((_latin(heading.group(2)), size))
        elif set(stripped) <= {"-", "="} and len(stripped) >= 3:
            lines.append(("_" * 60, BODY_SIZE))
        elif stripped.startswith("|"):
            lines.append((_latin(stripped.strip("|").replace("|", " | ")), BODY_SIZE))
        else:
            lines.append((_latin(stripped.lstrip("#").rstrip()), BODY_SIZE))
    return lines


def _paginate(lines: list[tuple[str, int]]) -> list[list[tuple[str, int]]]:
    usable = PAGE_HEIGHT - 2 * MARGIN - 26      # leave room for the page footer
    pages: list[list[tuple[str, int]]] = [[]]
    used = 0
    for text, size in lines:
        for row in _wrap(text):
            step = LEADING if size == BODY_SIZE else LEADING + 4
            if used + step > usable:
                pages.append([])
                used = 0
            pages[-1].append((row, size))
            used += step
    return pages


def _content_stream(rows: list[tuple[str, int]], page_number: int, total: int) -> bytes:
    parts = ["BT", f"/F1 {BODY_SIZE} Tf", f"{MARGIN} {PAGE_HEIGHT - MARGIN} Td"]
    previous = BODY_SIZE
    for text, size in rows:
        if size != previous:
            parts.append(f"/F1 {size} Tf")
            previous = size
        parts.append(f"({_escape(text)}) Tj")
        parts.append(f"0 -{LEADING if size == BODY_SIZE else LEADING + 4} Td")
    footer = f"Page {page_number}/{total}"
    parts.append(f"/F1 8 Tf")
    parts.append(f"0 -{LEADING + 4} Td")
    parts.append(f"({_escape(footer)}) Tj")
    parts.append("ET")
    return "\n".join(parts).encode("latin-1", "replace")


def markdown_to_pdf(markdown: str, title: str = "DebugMind AI Report") -> bytes:
    """Render markdown-ish text to a valid, multi-page, numbered PDF document."""
    pages = _paginate(_markdown_lines(markdown))
    total = len(pages)

    font_number, catalog_number = 1, 2
    first_page = 3
    pages_number = first_page + 2 * total
    info_number = pages_number + 1

    objects: dict[int, bytes] = {
        font_number: b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica "
                     b"/Encoding /WinAnsiEncoding >>",
        catalog_number: f"<< /Type /Catalog /Pages {pages_number} 0 R >>".encode(),
    }
    page_numbers: list[int] = []
    for index, rows in enumerate(pages, 1):
        stream = zlib.compress(_content_stream(rows, index, total), 9)
        content_number = first_page + 2 * (index - 1) + 1
        page_number = first_page + 2 * (index - 1)
        objects[content_number] = (b"<< /Length " + str(len(stream)).encode()
                                   + b" /Filter /FlateDecode >>\nstream\n" + stream + b"\nendstream")
        objects[page_number] = (
            f"<< /Type /Page /Parent {pages_number} 0 R /MediaBox [0 0 {PAGE_WIDTH} {PAGE_HEIGHT}] "
            f"/Resources << /Font << /F1 {font_number} 0 R >> >> "
            f"/Contents {content_number} 0 R >>").encode()
        page_numbers.append(page_number)
    kids = " ".join(f"{number} 0 R" for number in page_numbers)
    objects[pages_number] = f"<< /Type /Pages /Count {total} /Kids [{kids}] >>".encode()
    stamp = datetime.now(timezone.utc).strftime("D:%Y%m%d%H%M%SZ")
    objects[info_number] = (f"<< /Title ({_escape(_latin(title))}) /Producer (DebugMind AI) "
                            f"/CreationDate ({stamp}) >>").encode()

    out = bytearray(b"%PDF-1.4\n")
    offsets = [0]
    for number in range(1, info_number + 1):
        offsets.append(len(out))
        out += f"{number} 0 obj\n".encode() + objects[number] + b"\nendobj\n"
    xref_offset = len(out)
    out += f"xref\n0 {info_number + 1}\n".encode()
    out += b"0000000000 65535 f \n"
    for offset in offsets[1:]:
        out += f"{offset:010d} 00000 n \n".encode()
    out += (f"trailer\n<< /Size {info_number + 1} /Root {catalog_number} 0 R "
            f"/Info {info_number} 0 R >>\nstartxref\n{xref_offset}\n%%EOF\n").encode()
    return bytes(out)
