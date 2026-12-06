"""False-positive guards for every rule added to close the self-audit gap.

Reaching 82/82 recall is only worth anything if the rules that got there do not fire on correct
code. Three things are checked here:

1. **The clean probes stay clean.** Fourteen hand-written, individually justified "no_error"
   programs must produce zero findings of the new heuristic classes.
2. **Honest branches are not called inverted.** The contradiction rule keys on polarity, so the
   cases that must NOT fire are: a negated *condition* (which flips the meaning back), a positive
   consequence with a positive alternative, and a refusal message sitting in the `else` (legitimate).
3. **Our own source is not a victim.** The analyzers are run over `backend/` and `ml/`; a rule that
   fires on the project's own code as if it were broken is a rule that will fire on a user's code.

Each of these was a real regression observed while the rules were being written, which is why they
are pinned rather than assumed.
"""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "backend"))
sys.path.insert(0, str(ROOT / "ml" / "evaluation"))

from app.analyzers.java_analyzer import JavaAnalyzer  # noqa: E402
from app.analyzers.python_analyzer import PythonAnalyzer  # noqa: E402

NEW_RULES = ("contradict", "opposite answer", "caller's dict")


def _new_findings(result) -> list:
    return [f for f in result.findings
            if any(token in (f.description or "").lower() for token in NEW_RULES)]


# ---------------------------------------------------------------------------------------------
# 1. clean probes
# ---------------------------------------------------------------------------------------------


def test_clean_probes_produce_no_findings_from_the_new_rules():
    from probe_set import PROBES

    clean = [probe for probe in PROBES if probe.get("error_type") == "no_error"]
    assert len(clean) >= 14, "the clean probe set shrank; re-check before trusting this guard"

    offenders = []
    for probe in clean:
        if probe["language"] != "python":
            continue
        offenders.extend((probe["id"], finding.line, finding.description)
                         for finding in _new_findings(PythonAnalyzer().analyze(probe["code"])))
    assert not offenders, f"new rules fired on clean code: {offenders}"


# ---------------------------------------------------------------------------------------------
# 2. honest branches must not be flagged
# ---------------------------------------------------------------------------------------------

HONEST_NEGATED_CONDITION = '''
def can_vote(age):
    if not age >= 18:
        return "Tum vote nahi de sakte"
    else:
        return "Tum vote de sakte ho"
'''

HONEST_POSITIVE_BOTH_BRANCHES = '''
def describe(count):
    if count > 0:
        return "there are some items"
    else:
        return "there are no items"
'''

REFUSAL_IN_THE_ELSE = '''
def authorize(role):
    if role == "admin":
        return "access granted"
    else:
        return "access denied"
'''

JAVA_HONEST_TERNARY = """
public class Labels {
    public String label(int count) {
        return count > 0 ? "some" : "none";
    }
}
"""


@pytest.mark.parametrize("source", [
    HONEST_NEGATED_CONDITION,
    HONEST_POSITIVE_BOTH_BRANCHES,
    REFUSAL_IN_THE_ELSE,
])
def test_honest_python_branches_are_not_called_inverted(source):
    """A negated condition, two positive answers, and a refusal in the else are all correct code."""
    assert not _new_findings(PythonAnalyzer().analyze(source)), (
        "the contradiction rule fired on correct branch logic")


def test_honest_java_ternary_is_not_called_inverted():
    assert not _new_findings(JavaAnalyzer().analyze(JAVA_HONEST_TERNARY))


def test_a_quoted_message_inside_a_function_body_is_not_a_branch_answer():
    """An analyzer's own message text ("cannot be converted") is data, not a return value.

    This exact shape fired on java_analyzer.py before the rule was restricted to `return` values.
    """
    source = '''
def explain():
    message = "the value cannot be converted to an int"
    if True:
        return "ok"
    else:
        return "not ok"
'''
    assert not _new_findings(PythonAnalyzer().analyze(source))


# ---------------------------------------------------------------------------------------------
# 3. the project's own source
# ---------------------------------------------------------------------------------------------


def _own_files(limit: int) -> list[Path]:
    files = sorted((ROOT / "backend" / "app").rglob("*.py"))
    files += sorted((ROOT / "ml" / "evaluation").rglob("*.py"))
    return files[:limit]


def test_the_contradiction_rule_never_fires_on_our_own_analyzers():
    """The strongest available false-positive test: run each analyzer over its own source.

    An "inverted logic" claim about the code that implements the analyzer is almost certainly
    wrong, and it is exactly what a polarity heuristic gets wrong when it reads quoted messages.
    """
    offenders = []
    for path in _own_files(limit=40):
        source = path.read_text(encoding="utf-8")
        for finding in PythonAnalyzer().analyze(source).findings:
            text = (finding.description or "").lower()
            if "contradict" in text:
                offenders.append((path.name, finding.line, finding.description))
    assert not offenders, f"contradiction rule fired on our own source: {offenders[:5]}"


def test_a_dict_the_module_itself_populates_is_not_a_caller_contract():
    """`block["in_plain_words"]` is fine when this module wrote that key.

    plain_explanation.py fired four times on exactly this before the rule learned to look for a
    literal-key assignment anywhere in the module.
    """
    path = ROOT / "backend" / "app" / "services" / "plain_explanation.py"
    findings = _new_findings(PythonAnalyzer().analyze(path.read_text(encoding="utf-8")))
    assert not [f for f in findings if "caller's dict" in f.description.lower()]
