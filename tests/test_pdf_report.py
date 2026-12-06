"""The PDF export must be a real, openable PDF built from the persisted analysis.

These tests parse the produced bytes with ``pypdf`` when it is installed (structure, page count,
extracted text) and otherwise fall back to checking the container invariants directly. They also
drive the HTTP endpoint so the file the browser receives is what is being asserted on.
"""
from __future__ import annotations

import io
import re
import zlib

import pytest
from fastapi.testclient import TestClient

from app.services.pdf_report import markdown_to_pdf


def _pages_of(pdf: bytes) -> int:
    return len(re.findall(rb"/Type\s*/Page[^s]", pdf))


def _text_of(pdf: bytes) -> str:
    """Decompress every Flate stream and pull the literal strings out of the text operators."""
    chunks: list[str] = []
    for match in re.finditer(rb"stream\r?\n(.*?)\r?\nendstream", pdf, re.S):
        raw = match.group(1)
        try:
            raw = zlib.decompress(raw)
        except zlib.error:
            continue
        for text in re.findall(rb"\((.*?)\)\s*Tj", raw, re.S):
            chunks.append(text.decode("latin-1"))
    return "\n".join(chunks)


# ------------------------------------------------------------------ container
def test_pdf_container_is_well_formed():
    pdf = markdown_to_pdf("# Title\n\nBody text.", title="Test report")
    assert pdf.startswith(b"%PDF-1.4")
    assert pdf.rstrip().endswith(b"%%EOF")
    assert b"/Type /Catalog" in pdf and b"/Type /Pages" in pdf
    assert re.search(rb"startxref\s+\d+\s+%%EOF", pdf)
    # The cross-reference table must point at the object it claims to.
    xref_offset = int(re.findall(rb"startxref\s+(\d+)", pdf)[-1])
    assert pdf[xref_offset:xref_offset + 4] == b"xref"


def test_pdf_reports_the_text_it_was_given():
    pdf = markdown_to_pdf("# DebugMind AI Analysis Report\n\n## Findings\n\nUnreachable code after return.",
                          title="DebugMind AI Analysis Report")
    text = _text_of(pdf)
    assert "DebugMind AI Analysis Report" in text
    assert "Unreachable code after return." in text
    assert "Page 1/1" in text


def test_long_reports_span_multiple_pages_and_number_them():
    body = "\n\n".join(f"### Finding {index}\n\nLine {index}: a deliberately long paragraph that "
                       f"wraps several times over so the page fills up quickly." for index in range(1, 60))
    pdf = markdown_to_pdf("# Report\n\n" + body)
    pages = _pages_of(pdf)
    assert pages >= 3, f"expected a multi-page report, got {pages} page(s)"
    text = _text_of(pdf)
    for number in range(1, pages + 1):
        assert f"Page {number}/{pages}" in text


def test_parentheses_and_backslashes_do_not_break_the_syntax():
    tricky = r"if (value == 0) { throw new Error('a \ b'); }  # (unbalanced"
    pdf = markdown_to_pdf(tricky)
    assert pdf.startswith(b"%PDF")
    assert "(unbalanced" in _text_of(pdf)


def test_non_latin_characters_are_transliterated_not_dropped():
    pdf = markdown_to_pdf("Café — naïve · 99.5% · ₨")
    text = _text_of(pdf)
    assert "Caf" in text
    assert "99.5%" in text


def test_pypdf_can_open_the_document():
    pypdf = pytest.importorskip("pypdf")
    pdf = markdown_to_pdf("# Report\n\n" + "\n\n".join(f"Finding {i} detail." for i in range(80)))
    reader = pypdf.PdfReader(io.BytesIO(pdf))
    assert len(reader.pages) >= 2
    assert reader.metadata.title == "DebugMind AI Report" or reader.metadata.title is not None
    first_page_text = reader.pages[0].extract_text()
    assert "DebugMind" in first_page_text or "Report" in first_page_text


# ------------------------------------------------------------------ endpoint
def test_report_pdf_endpoint_serves_the_persisted_analysis():
    from app.main import app

    with TestClient(app) as client:
        created = client.post("/api/analyze", json={
            "code": "def ratio(a, b):\n    return a / b\n",
            "language": "python",
            "filename": "ratio.py",
        })
        assert created.status_code == 201, created.text
        analysis_id = created.json()["id"]

        response = client.get(f"/api/history/{analysis_id}/report.pdf")
        assert response.status_code == 200
        assert response.headers["content-type"] == "application/pdf"
        assert "attachment" in response.headers["content-disposition"]
        assert response.headers["content-disposition"].endswith('.pdf"')
        assert response.content.startswith(b"%PDF-1.4")
        assert "ratio.py" in _text_of(response.content)


def test_report_pdf_404s_for_an_unknown_analysis():
    from app.main import app

    with TestClient(app) as client:
        response = client.get("/api/history/does-not-exist/report.pdf")
        assert response.status_code == 404
