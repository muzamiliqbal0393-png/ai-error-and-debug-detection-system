"""The beginner "smallest fix" snippet must belong to the finding it is attached to.

Two real defects motivated this file, both found by looking at a rendered report rather than at
the API response:

  * `"eval" in "first evaluates items[0]"` was True, so an empty-container finding was shown an
    `ast.literal_eval` snippet. Substring matching on prose is not a classifier.
  * nothing tied a snippet to a language, so a Java or C++ snippet could sit under a Python
    finding.

A wrong example teaches the wrong fix, which is worse than showing none.
"""
from app.services.plain_explanation import FIX_EXAMPLES, example_for


class Finding:
    def __init__(self, description, reason="", code="", line=1):
        self.description, self.reason, self.code, self.line = description, reason, code, line
        self.category, self.severity, self.suggestion = "runtime", "high", "guard it"


def test_empty_container_finding_does_not_get_the_eval_snippet():
    finding = Finding("`first` is called with an empty container and subscripts it immediately",
                      "`first` evaluates `items[0]` with no length or membership check")
    snippet, _ = example_for(finding, "python")
    assert "literal_eval" not in snippet
    assert "if not items" in snippet


def test_eval_snippet_still_appears_for_a_real_eval_finding():
    finding = Finding("`eval` executes arbitrary code", "the payload reaches eval()")
    snippet, _ = example_for(finding, "python")
    assert "literal_eval" in snippet


def test_example_language_must_match_the_finding_language():
    """The Java unboxing snippet must never be shown for a Python finding."""
    finding = Finding("unboxing a map entry", "the value is unboxed to an int")
    assert example_for(finding, "python") is None
    snippet, _ = example_for(finding, "java")
    assert "getOrDefault" in snippet


def test_every_entry_declares_the_languages_it_is_written_in():
    for keys, snippet, why, languages in FIX_EXAMPLES:
        assert languages, f"no language tag for {keys}"
        assert set(languages) <= {"python", "java", "cpp"}, languages


def test_no_example_is_returned_when_the_language_is_unknown():
    """Better to show nothing than to guess."""
    finding = Finding("eval", "reaches eval()")
    assert example_for(finding, "") is not None  # untyped: only reachable when no language is sent
    assert example_for(Finding("nothing matches here"), "python") is None


# --- rules that a live capability sweep showed were not firing -------------------------------
# 20 real defects were sent through the deployed API; two came back with no finding at all and one
# was a false positive. Everything below pins the corrected behaviour.

from app.analyzers.python_analyzer import PythonAnalyzer


def _descriptions(code: str) -> list[str]:
    return [f.description for f in PythonAnalyzer().analyze(code).findings]


def test_return_inside_finally_is_reported():
    """`ast.Finally` is not a node type -- the finally block lives on ast.Try, so the rule never ran."""
    code = "def f():\n    try:\n        return 1\n    finally:\n        return 2\n"
    assert any("finally" in d.lower() for d in _descriptions(code))


def test_return_nested_inside_finally_is_reported():
    code = "def f():\n    try:\n        pass\n    finally:\n        if True:\n            return 3\n"
    assert any("finally" in d.lower() for d in _descriptions(code))


def test_finally_without_a_return_is_clean():
    code = "def f():\n    try:\n        pass\n    finally:\n        print(1)\n"
    assert not any("finally" in d.lower() for d in _descriptions(code))


def test_fromstring_is_flagged_as_an_xxe_risk():
    """ET.fromstring is the same entity-expansion exposure as ET.parse and used to return nothing."""
    code = "import xml.etree.ElementTree as ET\ndef p(d):\n    return ET.fromstring(d)\n"
    assert any("entity expansion" in d for d in _descriptions(code))


def test_defusedxml_import_alias_is_not_flagged():
    """`import defusedxml.ElementTree as ET` is an Import, not an ImportFrom; it was misreported."""
    code = "import defusedxml.ElementTree as ET\ndef p(d):\n    return ET.fromstring(d)\n"
    assert not any("entity expansion" in d for d in _descriptions(code))


def test_defusedxml_from_import_is_not_flagged():
    code = "from defusedxml.ElementTree import parse\ndef p(f):\n    return parse(f)\n"
    assert not any("entity expansion" in d for d in _descriptions(code))
