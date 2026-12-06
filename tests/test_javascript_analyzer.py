"""FR-31: JavaScript is analysed with a real parser, not a regex pretending to be one.

The requirement stayed NOT COMPLETED for this whole project because no fourth language had a parser
behind it, and adding a language without one would have been a fake row in the matrix. These tests
exist to prove the row is real: syntax findings come from Tree-sitter's own ERROR/MISSING nodes, and
if the parser package is absent the analyzer says so instead of silently reporting clean code.
"""
from __future__ import annotations

import pytest

from app.analyzers.javascript_analyzer import JavaScriptAnalyzer, availability
from app.services.language import detect_language

PARSER = availability()["available"]

CLEAN = "function add(a, b) {\n  return a + b;\n}\n"
SYNTAX_ERROR = "function f() {\n  let x = ;\n}\n"


def analyze(source: str):
    return JavaScriptAnalyzer().analyze(source)


def test_clean_javascript_produces_no_findings():
    assert analyze(CLEAN).findings == []


@pytest.mark.skipif(not PARSER, reason="tree_sitter_javascript not installed")
def test_a_real_parse_error_is_reported_as_syntax():
    findings = analyze(SYNTAX_ERROR).findings
    syntax = [f for f in findings if f.category == "syntax"]
    assert syntax, "Tree-sitter reported no ERROR node for invalid JavaScript"
    assert syntax[0].line == 2
    assert syntax[0].severity == "critical"
    # The finding must be traceable to the parser, not to a heuristic.
    assert "Tree-sitter" in syntax[0].reason


def test_eval_is_a_critical_security_finding():
    findings = analyze("function run(input) {\n  eval(input);\n}\n").findings
    eval_findings = [f for f in findings if "eval" in f.description.lower()]
    assert eval_findings and eval_findings[0].category == "security"
    assert eval_findings[0].severity == "critical"


def test_innerhtml_is_reported_with_a_concrete_fix():
    findings = analyze("function show(el, data) {\n  el.innerHTML = data;\n}\n").findings
    hit = [f for f in findings if "innerHTML" in f.description]
    assert hit
    assert "textContent" in hit[0].suggestion


def test_every_finding_carries_a_reason_and_a_suggestion():
    findings = analyze(
        "function f(el, data) {\n"
        "  el.innerHTML = data;\n"
        "  eval(data);\n"
        "  var x = 1;\n"
        "}\n").findings
    assert findings
    for finding in findings:
        assert finding.reason.strip(), f"{finding.description} has no reason"
        assert finding.suggestion.strip(), f"{finding.description} has no suggestion"
        assert finding.source == "javascript-source"
        assert finding.metadata["language"] == "javascript"


def test_availability_is_reported_honestly():
    status = availability()
    assert "available" in status and "status" in status
    if not status["available"]:
        assert "install" in status["message"].lower()


def test_one_finding_per_line_keeps_the_report_readable():
    # `eval(x) == null` matches both the eval rule and the loose-comparison rule.
    findings = analyze("function f(x) {\n  if (eval(x) == null) { return 1; }\n}\n").findings
    lines = [f.line for f in findings]
    assert len(lines) == len(set(lines)), f"more than one finding on a line: {lines}"


@pytest.mark.parametrize("source,expected", [
    ("function f() { return 1; }", "javascript"),
    ("const f = () => 1;", "javascript"),
    ('const fs = require("fs");', "javascript"),
    ("def f():\n    return 1\n", "python"),
    ("public class A { }", "java"),
    ("#include <vector>\nint main() { return 0; }", "cpp"),
])
def test_language_detection_distinguishes_javascript_from_java(source, expected):
    """`class` and `const` are not enough: JavaScript must not be swallowed by the Java rule."""
    assert detect_language(source) == expected
