"""Regression tests for the false positives found while measuring the unseen probe set.

Both bugs below were found by scoring the *shipped* engine on 56 unseen probes
(`ml/evaluation/evaluate_hybrid_probes.py`), not by reading code:

1. A valid library snippet with no `main()` was reported as a runtime defect, because the Java
   launcher says "Main method not found" and the C++ linker says "undefined reference to `main`".
   Those are compile/link outcomes, not observations of a failing program. On the probe set this
   flagged 4/4 clean java snippets and 3/3 clean cpp snippets.
2. The guard that fixed (1) then crashed on compiler diagnostics, because `compiler_errors`
   entries are dicts and the guard joined them as strings. A crash inside the analysis path is
   worse than the false positive it was fixing: it turned 5 correct syntax verdicts into errors.

The engine is used through its public `analyze()` so the tests keep guarding the real path.
"""

from __future__ import annotations

import pytest

from app.services.hybrid_engine import HybridDetectionEngine, _missing_entry_point

JAVA_LIBRARY = """public class MathUtil {
  public static int max(int a, int b) {
    return a > b ? a : b;
  }
}
"""

CPP_LIBRARY = """#include <algorithm>

int larger(int a, int b) {
    return std::max(a, b);
}
"""

JAVA_SYNTAX_ERROR = """public class Broken {
  public static void main(String[] args) {
    int x = ;
  }
}
"""


@pytest.mark.parametrize("source,language", [(JAVA_LIBRARY, "java"), (CPP_LIBRARY, "cpp")])
def test_library_snippet_without_main_is_not_a_runtime_defect(source, language):
    result = HybridDetectionEngine().analyze(source, language=language, include_ai=False,
                                             execute_evidence=True)
    categories = [finding["category"] for finding in result["findings"]]
    assert "runtime" not in categories, categories
    execution = result.get("execution_evidence") or {}
    if execution.get("available") and execution.get("not_applicable"):
        # reported for transparency, but it must not become a finding
        assert "no entry point" in execution["not_applicable"]


def test_syntax_error_still_reported_when_compiler_diagnostics_are_dicts():
    result = HybridDetectionEngine().analyze(JAVA_SYNTAX_ERROR, language="java", include_ai=False,
                                             execute_evidence=True)
    categories = [finding["category"] for finding in result["findings"]]
    assert "syntax" in categories, categories


class _Outcome:
    def __init__(self, stderr="", compiler_errors=None):
        self.stderr = stderr
        self.compiler_errors = compiler_errors or []


def test_entry_point_guard_recognises_both_toolchains():
    assert _missing_entry_point(_Outcome('Error: Main method not found in class MathUtil'))
    assert _missing_entry_point(_Outcome("/usr/bin/ld: undefined reference to `main'"))
    assert not _missing_entry_point(_Outcome("Exception in thread \"main\" java.lang.NullPointerException"))
    assert not _missing_entry_point(_Outcome("IndexError: list index out of range"))


def test_entry_point_guard_accepts_dict_diagnostics():
    outcome = _Outcome("", [{"line": 3, "column": 13, "message": "';' expected"}])
    assert _missing_entry_point(outcome) is False
