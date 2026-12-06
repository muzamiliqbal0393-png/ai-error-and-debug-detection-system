"""No-regression floor for the self-audit.

`scripts/self_audit.py` writes realistic buggy files by hand, plants a known defect list, and runs
the real analyzers. These tests pin the measured result so a later rule change cannot quietly make
the engine worse. They are a floor, not a target: raising the floor is only allowed together with a
higher measured number, never by editing the fixtures to match the engine.

The distinction the tests keep honest:

* a **rule gap** — a defect the engine could catch from the source alone and does not. That is a
  defect and belongs in `test_the_self_audit_measured_recall_does_not_regress`.
* an **intent-only miss** — the code is syntactically and semantically valid; deciding it is wrong
  needs a specification the source does not contain (an inverted vote condition, an inverted
  ternary label, a dict whose key schema is unknown). Those stay listed in
  `INTENT_ONLY_MISSES` and are asserted to be missed *on purpose*, so nobody later "fixes" them by
  adding a rule that guesses.
"""
from __future__ import annotations

import io
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

import self_audit  # noqa: E402


# Defects that need a specification, not a parser. Each one is a legitimate "the engine stayed
# silent" result; adding a rule for them would be guessing intent from shape.
# Updated 2026-11-07. These three were previously listed here. They are now reported by real rules,
# not by guessing, so they were moved out deliberately:
#
#   "inverted condition in the vote check"  -> `_check_contradictory_branch_messages`: the two
#        branches *return* opposite polarity ("Tum vote nahi de sakte" vs "Tum vote de sakte ho").
#        The source displays the contradiction; no claim about intent is needed.
#   "inverted boolean return"               -> the Java ternary counterpart, same signal.
#   "KeyError: dict access without a guard" -> the dict-parameter rule: `order` is a parameter and
#        `"items"` is a literal this file writes, so the caller decides the keys.
#
# The guard against over-fitting these is tests/test_analyzer_false_positives.py, which runs the
# analyzers over our own source tree and over clean probes.
INTENT_ONLY_MISSES: set[str] = set()

# A planted defect that lands on a line where a *different, real* defect is also present. The engine
# reports the line once (correctly), so only one of the two can be matched. Listing it here keeps the
# floor honest instead of hiding it.
LINE_COLLISIONS = {
    "unboxing a missing map value",           # same line as the int-returning `average` truncation
}


@pytest.fixture(scope="module")
def report():
    return self_audit.run()


def test_the_self_audit_measured_recall_does_not_regress(report):
    caught = report["totals"]["caught"]
    planted = report["totals"]["planted"]
    # Measured 82/82 (100 %) with the +/-1-line window and 78/82 (95.1 %) on the exact line, across
    # 12 files in 4 languages. History: 78/82 (95.1 %) and 73/82 (89.0 % exact) before the rules
    # added on 2026-11-07. The floor sits two below the measurement so formatting cannot fail the
    # build, while a real rule loss fails it loudly.
    assert planted == 82
    assert caught >= 80, f"self-audit recall dropped to {caught}/{planted}"


def test_the_strict_exact_line_recall_does_not_regress(report):
    assert report["totals"]["caught_exact"] >= 76


def test_every_remaining_miss_is_an_intent_only_miss(report):
    """A new miss that is *not* in the intent-only list means a rule silently stopped working."""
    missed = {item["name"] for data in report["files"].values() for item in data["missed"]}
    allowed = INTENT_ONLY_MISSES | LINE_COLLISIONS
    assert missed <= allowed, f"unexplained misses: {sorted(missed - allowed)}"


def test_the_intent_only_misses_are_still_missed(report):
    """If one of these starts being reported, a rule is guessing and needs review, not applause."""
    missed = {item["name"] for data in report["files"].values() for item in data["missed"]}
    wrong = {item["name"] for data in report["files"].values() for item in data["wrong_category"]}
    unexpectedly_caught = INTENT_ONLY_MISSES - (missed | wrong)
    assert not unexpectedly_caught, (
        f"{sorted(unexpectedly_caught)} are now reported; confirm a real rule (not a guess) does it "
        "and move them out of INTENT_ONLY_MISSES deliberately")


@pytest.mark.parametrize("file_name,minimum", [
    ("python_login.py", 8),
    ("python_order.py", 6),
    ("java_service.java", 9),
    ("cpp_buffer.cpp", 7),
    ("javascript_cart.js", 9),
    ("python_flask_api.py", 7),
    ("python_file_import.py", 5),
    ("python_retry_loop.py", 4),
    ("python_report.py", 4),
    ("java_bank_account.java", 5),
    ("java_parser.java", 2),
    ("cpp_list.cpp", 6),
])
def test_no_single_language_falls_behind(report, file_name, minimum):
    """Per-file floors: one bad language is averaged away by a good one, so each is pinned."""
    assert len(report["files"][file_name]["caught"]) >= minimum


def test_the_engine_is_not_flooding_the_report(report):
    """Recall is worthless if every line is a finding: pin precision as a ceiling on noise."""
    emitted = report["totals"]["findings"]
    caught = report["totals"]["caught"]
    assert emitted <= 120, f"engine emitted {emitted} findings for 82 planted defects"
    assert caught / emitted >= 0.6, "fewer than 60 % of emitted findings are real planted defects"


# --------------------------------------------------------------------- patches for the new rules
# A finding without a patch leaves the reader to do the work by hand. Each rule the audit above
# forced into existence therefore ships a deterministic patch, and the patch is pinned here on the
# thing that matters: the *behaviour* after the patch, not just that it parses.

def _patch(language, source, marker):
    from app.analyzers.cpp_analyzer import CppAnalyzer
    from app.analyzers.java_analyzer import JavaAnalyzer
    from app.analyzers.python_analyzer import PythonAnalyzer
    from app.services.deterministic_fixes import deterministic_fix

    analyzers = {"python": PythonAnalyzer, "java": JavaAnalyzer, "cpp": CppAnalyzer}
    findings = [f for f in analyzers[language]().analyze(source).findings if marker in f.description]
    assert findings, f"rule did not fire: {marker}"
    return deterministic_fix(source, language, findings[0], verify=True)


def test_the_unvalidated_input_patch_returns_instead_of_raising():
    result = _patch("python", 'def read_age():\n    text = input("Age: ")\n    return int(text)\n',
                    "unvalidated input()")
    assert result["verified"] is True
    namespace: dict = {}
    exec("def fake_input(_prompt=''):\n    return 'abc'\n", namespace)
    namespace["input"] = namespace.pop("fake_input")
    exec(result["code"], namespace)
    assert namespace["read_age"]() == 0, "malformed input must return the fallback, not raise"


def test_the_none_arithmetic_patch_produces_a_number():
    result = _patch("python", "def total(price, tax):\n    discount = None\n    return price + tax + discount\n",
                    "arithmetic on None")
    namespace: dict = {}
    exec(result["code"], namespace)
    assert namespace["total"](10, 5) == 15


def test_the_shadowed_parameter_patch_keeps_the_builtin_usable_elsewhere():
    source = 'def summarize(list):\n    return len(list)\n\n\ndef build():\n    return list("abc")\n'
    result = _patch("python", source, "shadows a Python built-in")
    assert result["verified"] is True
    namespace: dict = {}
    exec(result["code"], namespace)
    assert namespace["summarize"]([1, 2]) == 2
    assert namespace["build"]() == ["a", "b", "c"], "the built-in must survive in another function"


def test_the_java_length_index_patch_returns_the_last_element():
    result = _patch("java", "public class A {\n    public int f(int[] v) {\n        return v[v.length];\n    }\n}\n",
                    "equal to the array length")
    assert "v.length - 1" in result["code"]
    assert "v.length == 0" in result["code"], "the empty array must be handled, not left to throw"
    assert result["verified"] is True


def test_the_java_unboxing_patch_rejects_null_explicitly():
    result = _patch("java", "public class A {\n    public int unwrap(Integer value) {\n        return value;\n    }\n}\n",
                    "unboxed on return")
    assert "requireNonNull" in result["explanation"] or "must not be null" in result["code"]
    assert result["verified"] is True


def test_the_java_credential_patch_reads_from_the_environment():
    result = _patch("java", 'public class A {\n    private static final String API_KEY = "sk-live-abcdef123456";\n}\n',
                    "Hardcoded credential")
    assert 'System.getenv("API_KEY")' in result["code"]
    assert "sk-live-abcdef123456" not in result["code"], "the literal must be gone, not merely shadowed"


def test_the_cpp_literal_loop_patch_keeps_every_element_in_range():
    result = _patch("cpp", "void print_all(int values[3]) {\n    for (int i = 0; i <= 3; i++) {\n"
                           "        values[i];\n    }\n}\n", "Off-by-one array loop bound")
    assert "i < 3" in result["code"]
    assert "i <= 3" not in result["code"]
    assert result["verified"] is True


# ------------------------------------------- patches for the round-11 rule expansion
# Same contract as above: a finding without a working patch is half a result. Each is pinned on the
# behaviour after the patch, not only on the fact that it parses.

def test_every_fix_kind_the_fixtures_emit_has_a_patcher():
    """A rule that names a defect and then has no rewrite is a dead end for the reader."""
    from app.services.deterministic_fixes import REGISTRY
    from app.services.language import detect_language
    import importlib

    module_for = {"python": ("app.analyzers.python_analyzer", "PythonAnalyzer"),
                  "java": ("app.analyzers.java_analyzer", "JavaAnalyzer"),
                  "cpp": ("app.analyzers.cpp_analyzer", "CppAnalyzer"),
                  "javascript": ("app.analyzers.javascript_analyzer", "JavaScriptAnalyzer")}
    self_audit_mod = self_audit
    missing = set()
    for name, source in self_audit_mod.FIXTURES.items():
        language = detect_language(source, filename=name)
        module_path, class_name = module_for[language]
        analyzer = getattr(importlib.import_module(module_path), class_name)()
        for finding in analyzer.analyze(source).findings:
            kind = (finding.metadata or {}).get("fix_kind")
            if kind and kind not in REGISTRY.get(language, {}):
                missing.add((language, kind))
    assert not missing, f"fix_kinds with no patcher: {sorted(missing)}"


def test_the_config_secret_patch_reads_the_environment():
    result = _patch("python", 'app.config["SECRET_KEY"] = "dev-secret-key-1234"\n',
                    "Secret written into configuration")
    assert 'os.environ["SECRET_KEY"]' in result["code"]
    assert "dev-secret-key-1234" not in result["code"]
    assert result["verified"] is True


def test_the_env_dump_patch_keeps_only_the_names():
    result = _patch("python", "import os\ndef debug():\n    return str(os.environ)\n", "whole environment")
    assert "os.environ.items()" not in result["code"]
    assert "dev-secret" not in result["code"]
    assert result["verified"] is True


def test_the_json_guard_patch_returns_none_instead_of_raising():
    source = 'import json\ndef f(p):\n    with open(p) as h:\n        return json.loads(h.read())\n'
    result = _patch("python", source, "JSON parsed without")
    assert result["verified"] is True
    namespace: dict = {"io": io}
    exec(result["code"], namespace)
    class FakeOpen:
        def __init__(self, *args, **kwargs): pass
        def __enter__(self): return io.StringIO("{not json")
        def __exit__(self, *exc): return False
    namespace["open"] = FakeOpen
    assert namespace["f"]("ignored") is None, "malformed JSON must return None, not raise"


def test_the_none_accumulator_patch_sums_correctly():
    result = _patch("python",
                    "def f(rows):\n    total = None\n    for r in rows:\n        total += r\n    return total\n",
                    "is None, so the addition")
    namespace: dict = {}
    exec(result["code"], namespace)
    assert namespace["f"]([1, 2, 3]) == 6


def test_the_param_division_patch_returns_zero_for_a_zero_denominator():
    result = _patch("python", "def ratio(part, whole):\n    return part / whole\n", "Division by parameter")
    namespace: dict = {}
    exec(result["code"], namespace)
    assert namespace["ratio"](10, 0) == 0
    assert namespace["ratio"](10, 2) == 5


def test_the_string_number_patch_produces_a_formatted_string():
    result = _patch("python", 'def f(c):\n    return "$" + c / 100\n', "str + float")
    namespace: dict = {}
    exec(result["code"], namespace)
    assert namespace["f"](250) == "$2.50"


def test_the_fetchone_patch_returns_none_for_a_missing_row():
    source = 'def f(conn):\n    row = conn.execute("q").fetchone()\n    return row[0]\n'
    result = _patch("python", source, "fetchone() indexed")
    assert result["verified"] is True
    # The patch guards the row before indexing it; calling it with a real cursor is out of scope here,
    # so the assertion is on the emitted guard rather than on a fake connection object.
    assert "if row is None:" in result["code"]
    assert result["verified"] is True


def test_the_retry_patch_narrows_the_caught_exception():
    source = ('def f(c):\n    for _ in range(3):\n        try:\n            return c()\n'
              '        except Exception:\n            pass\n    return None\n')
    result = _patch("python", source, "Retry loop swallows")
    assert "except Exception" not in result["code"]
    assert "TimeoutError" in result["code"]
    assert result["verified"] is True


def test_the_unused_parameter_patch_uses_the_parameter():
    source = 'def read_config(path="config.json"):\n    with open("config.json") as h:\n        return h.read()\n'
    result = _patch("python", source, "is never used")
    assert result is not None, "the patch declined; a parameter the body ignores must be rewritable"
    assert "open(path)" in result["code"], result["code"]
    assert result["verified"] is True


def test_the_csv_column_patch_defaults_a_missing_column():
    source = ('import csv\ndef f(p):\n    with open(p) as h:\n        r = csv.DictReader(h)\n'
              '        for row in r:\n            print(row["phone"])\n')
    result = _patch("python", source, "CSV column")
    assert '.get("phone", "")' in result["code"]
    assert result["verified"] is True


def test_the_destructive_delete_patch_leaves_a_parsable_block():
    source = ('import os\ndef wipe(folder):\n    for n in os.listdir(folder):\n'
              '        os.remove(os.path.join(folder, n))\n')
    result = _patch("python", source, "Destructive file operation")
    assert "os.remove" not in result["code"].split("#")[0]
    assert result["verified"] is True, result["verification"]


def test_the_java_parse_patch_names_the_bad_argument():
    source = "public class A {\n    public int p(String t) {\n        return Integer.parseInt(t);\n    }\n}\n"
    result = _patch("java", source, "parse() on unchecked")
    assert "IllegalArgumentException" in result["code"]
    assert result["verified"] is True


def test_the_java_map_patch_uses_get_or_default():
    source = ("import java.util.Map;\npublic class A {\n"
              "    public int b(Map<String,Integer> m, String k) {\n        return m.get(k);\n    }\n}\n")
    result = _patch("java", source, "Map.get() unboxed")
    assert "getOrDefault(k, 0)" in result["code"]
    assert result["verified"] is True


def test_the_cpp_pointer_patch_compares_contents():
    source = "int cmp(char* a, char* b) {\n    if (a == b) {\n        return 1;\n    }\n    return 0;\n}\n"
    result = _patch("cpp", source, "pointer identity")
    assert "strcmp(a, b) == 0" in result["code"]
    assert "#include <cstring>" in result["code"]
    assert result["verified"] is True


def test_the_cpp_double_free_patch_removes_the_second_delete():
    source = "void f() {\n    int* d = new int(7);\n    delete d;\n    delete (d);\n}\n"
    result = _patch("cpp", source, "Double free")
    assert result["code"].count("delete") == 1
    assert result["verified"] is True


def test_every_javascript_fix_kind_has_a_patcher():
    from app.services.deterministic_fixes import REGISTRY
    from app.analyzers.javascript_analyzer import RULES
    kinds = {row[-1] for row in RULES}
    assert kinds <= set(REGISTRY["javascript"]), sorted(kinds - set(REGISTRY["javascript"]))


def test_the_javascript_loop_patch_stops_at_length_minus_one():
    from app.analyzers.javascript_analyzer import JavaScriptAnalyzer
    source = ("function total(items) {\n  let sum = 0\n  for (let i = 0; i <= items.length; i++) {\n"
              "    sum += items[i].price\n  }\n  return sum\n}\n")
    finding = [f for f in JavaScriptAnalyzer().analyze(source).findings if "Loop bound" in f.description][0]
    from app.services.deterministic_fixes import deterministic_fix
    result = deterministic_fix(source, "javascript", finding, verify=True)
    assert "i < items.length" in result["code"]
    assert result["verified"] is True
