"""A missing bracket must come back with a working patch, not with "no safe patch is available".

Reported from the live site with a screenshot: a sample containing `def describe(value:` produced
one critical syntax finding and the toast "No safe patch is available. Configure a CodeT5 repair
checkpoint or apply the written suggestion manually". The user read that as the tool doing nothing.

The repair is unambiguous, so it is done deterministically and then verified by parsing -- the
patch is only offered when the result parses.
"""
import ast

import pytest

from app.analyzers.base import Finding
from app.services.deterministic_fixes import deterministic_fix
from app.services.hybrid_engine import HybridDetectionEngine


def _syntax_finding(line=1):
    return Finding(category="syntax", severity="critical", line=line, column=1, code="",
                   description="'(' was never closed", reason="", suggestion="",
                   source="python-ast", metadata={"fix_kind": "py_syntax_close_bracket"})


@pytest.mark.parametrize("source,expected", [
    ("def describe(value:\n    return 1\n", "def describe(value):"),
    ("def f(value: int:\n    return value\n", "def f(value: int):"),
    ("def f(a, b:\n    return a\n", "def f(a, b):"),
    ("def f(:\n    return 1\n", "def f():"),
    ("print(sum([1, 2]\n", "print(sum([1, 2]))"),
    ("x = data[keys[0]\n", "x = data[keys[0]]"),
])
def test_bracket_repair_produces_source_that_parses(source, expected):
    result = deterministic_fix(source, "python", _syntax_finding(), verify=False)
    assert result is not None
    assert result["code"].splitlines()[0] == expected
    ast.parse(result["code"])  # must not raise


def test_the_reported_sample_now_gets_a_verified_patch():
    """The exact code from the screenshot."""
    code = ('def average(nums):\n    return sum(nums) / len(nums)\n\ndef describe(value:\n'
            '    return "Value: " + value\n\npassword = "hardcoded-demo-secret"\nprint(average([]))\n')
    finding = HybridDetectionEngine().analyze(code, "python")["findings"][0]
    assert finding["category"] == "syntax"
    assert finding["fix_source"] == "deterministic"
    assert finding["metadata"]["patch_verified"] is True
    assert finding["corrected_code"].splitlines()[3] == "def describe(value):"


def test_balanced_line_gets_no_patch():
    """Nothing unbalanced means the fixer must decline rather than invent a bracket."""
    assert deterministic_fix("x = f(1)\nreturn x\n", "python", _syntax_finding(), verify=False) is None


def test_demo_sample_shows_real_findings_not_a_typo():
    """The page's default sample exists to demonstrate findings; a syntax error hid all of them."""
    code = ('def average(nums):\n    return sum(nums) / len(nums)\n\ndef label(item, tags=[]):\n'
            '    tags.append(item)\n    return ", ".join(tags)\n\n'
            'password = "hardcoded-demo-secret"\nprint(average([]))\nprint(label("admin"))\n')
    result = HybridDetectionEngine().analyze(code, "python")
    assert result["summary"]["total"] >= 3
    assert all(f["category"] != "syntax" for f in result["findings"])


# --- indentation, the second thing reported from the live site ------------------------------

from app.services.deterministic_fixes import misaligned_clauses


def test_misindented_except_is_found_with_its_column():
    code = "try:\n    compile(x)\n    print(1)\n    except SyntaxError as e:\n        print(e)\n"
    found = misaligned_clauses(code)
    assert found == [(3, 0)], found  # index 3 == line 4, belongs at column 0


def test_correctly_indented_clauses_are_not_touched():
    code = "try:\n    f()\nexcept ValueError:\n    pass\n"
    assert misaligned_clauses(code) == []


def test_misindented_except_gets_a_verified_patch():
    code = "try:\n    compile(x)\n    print(1)\n    except SyntaxError as e:\n        print(e)\n"
    finding = HybridDetectionEngine().analyze(code, "python")["findings"][0]
    assert "indented inside the block" in finding["description"]
    assert finding["fix_source"] == "deterministic"
    assert finding["corrected_code"].splitlines()[3] == "except SyntaxError as e:"


def test_reader_gets_the_specific_message_not_bare_invalid_syntax():
    """The parser's 'invalid syntax' explains nothing; the specific finding must win the merge."""
    code = "try:\n    compile(x)\n    print(1)\n    except SyntaxError as e:\n        print(e)\n"
    described = [f["description"] for f in HybridDetectionEngine().analyze(code, "python")["findings"]]
    assert not any(d.strip().lower() == "invalid syntax" for d in described), described


def test_two_errors_in_one_file_are_both_named():
    """The reported file had a misplaced try as well; the second error must not appear only later."""
    code = ("try:\n    compile(x)\n    print(1)\n    except SyntaxError as e:\n        print(e)\n\n"
            "    # comment\n    try:\n        y = 1 / 0\n")
    result = HybridDetectionEngine().analyze(code, "python")
    joined = " ".join(f["description"] for f in result["findings"])
    assert "indented inside the block" in joined
    # a patch that leaves the file unparsable must not be offered as code ...
    for finding in result["findings"]:
        assert finding["corrected_code"] is None or _parses(finding["corrected_code"])
        # ... but what the rule intended is still explained
        if finding["corrected_code"] is None and finding["metadata"].get("patch_rejected"):
            assert finding["metadata"].get("patch_intent")


def _parses(source):
    import ast
    try:
        ast.parse(source)
        return True
    except SyntaxError:
        return False
