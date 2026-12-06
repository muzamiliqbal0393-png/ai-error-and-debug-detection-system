"""Tree-sitter integration must add structure when present and degrade cleanly when not.

The rule under test: an optional parser is never reported as active unless it ran.
"""

from __future__ import annotations

import pytest

from app.analyzers import treesitter
from app.analyzers.cpp_analyzer import CppAnalyzer
from app.analyzers.java_analyzer import JavaAnalyzer

HAVE_JAVA_PARSER = treesitter.availability().get("java", {}).get("available", False)
HAVE_CPP_PARSER = treesitter.availability().get("cpp", {}).get("available", False)

GOOD_JAVA = """public class A {
    int sum(int[] xs) {
        int total = 0;
        for (int x : xs) {
            total += x;
        }
        return total;
    }
}
"""

BROKEN_JAVA = """public class A {
    void f( {
        int x = 1;
    }
}
"""

GOOD_CPP = """#include <cstdio>
int main() {
    for (int i = 0; i < 3; i++) {
        printf("%d", i);
    }
    return 0;
}
"""

BROKEN_CPP = """int main() {
    int x = ;
    return 0;
}
"""


def test_availability_reports_both_languages():
    status = treesitter.availability()
    assert set(status) == {"java", "cpp"}
    for language, entry in status.items():
        assert "available" in entry and isinstance(entry["available"], bool)
        # An unavailable parser must carry a machine-readable status, not silently pass.
        if not entry["available"]:
            assert entry["status"] in {"tree_sitter_not_installed", "grammar_not_installed"}
            assert entry.get("message")


@pytest.mark.skipif(not HAVE_JAVA_PARSER, reason="tree-sitter-java is not installed")
def test_java_parser_extracts_structure():
    result = treesitter.parse(GOOD_JAVA, "java")
    assert result.available and result.parsed
    assert result.errors == []
    assert len(result.structures["function"]) >= 1
    assert len(result.structures["loop"]) >= 1


@pytest.mark.skipif(not HAVE_JAVA_PARSER, reason="tree-sitter-java is not installed")
def test_java_parser_reports_syntax_error_lines():
    result = treesitter.parse(BROKEN_JAVA, "java")
    assert result.errors, "a file with 'void f( {' must produce a parse error"
    assert all(error.line >= 1 for error in result.errors)


@pytest.mark.skipif(not HAVE_JAVA_PARSER, reason="tree-sitter-java is not installed")
def test_java_analyzer_surfaces_parser_syntax_finding():
    report = JavaAnalyzer().analyze(BROKEN_JAVA)
    syntax = [f for f in report.findings if f.category == "syntax"]
    assert syntax, "broken Java must yield a syntax finding"
    tool = next(t for t in report.tools if t.get("name") == "Tree-sitter")
    assert tool["available"] is True and tool["status"] == "completed"
    assert tool["syntax_errors"] >= 1


@pytest.mark.skipif(not HAVE_CPP_PARSER, reason="tree-sitter-cpp is not installed")
def test_cpp_parser_extracts_structure():
    result = treesitter.parse(GOOD_CPP, "cpp")
    assert result.parsed
    assert result.errors == []
    assert len(result.structures["function"]) >= 1
    assert len(result.structures["loop"]) >= 1


@pytest.mark.skipif(not HAVE_CPP_PARSER, reason="tree-sitter-cpp is not installed")
def test_cpp_analyzer_surfaces_parser_syntax_finding():
    report = CppAnalyzer().analyze(BROKEN_CPP)
    syntax = [f for f in report.findings if f.category == "syntax"]
    assert syntax
    assert any(f.line == 2 for f in syntax), [f.line for f in syntax]


@pytest.mark.skipif(not HAVE_JAVA_PARSER, reason="tree-sitter-java is not installed")
def test_valid_code_produces_no_parser_finding():
    report = JavaAnalyzer().analyze(GOOD_JAVA)
    parser_findings = [f for f in report.findings if "tree-sitter" in (f.source or "")]
    assert parser_findings == []


def test_parser_unavailable_is_reported_not_silent(monkeypatch):
    """Simulate a machine without the grammar: the tool must say unavailable."""
    monkeypatch.setattr(treesitter, "availability",
                        lambda: {"cpp": {"available": False, "status": "grammar_not_installed",
                                         "message": "Install tree-sitter-cpp to parse cpp"}})
    monkeypatch.setattr(treesitter, "parse",
                        lambda *a, **k: pytest.fail("parser must not run when unavailable"))

    report = CppAnalyzer().analyze(GOOD_CPP)
    tool = next(t for t in report.tools if t.get("name") == "Tree-sitter")
    assert tool["available"] is False
    assert tool["status"] == "grammar_not_installed"
    assert "tree-sitter-cpp" in tool["message"]


def test_unsupported_language_returns_unavailable_result():
    result = treesitter.parse("print('hi')", "python")
    assert result.available is False
    assert result.parsed is False
    assert "unsupported" in result.reason


def test_parse_result_serialises():
    result = treesitter.parse(BROKEN_CPP, "cpp")
    payload = result.as_dict()
    assert set(payload) >= {"language", "available", "parsed", "errors", "structure_counts", "reason"}
    assert isinstance(payload["errors"], list)
