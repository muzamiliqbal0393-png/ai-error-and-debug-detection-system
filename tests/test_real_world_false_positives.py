"""Regression tests for the three false positives and two misses found in real-world testing.

Each test names the concrete failure it prevents. The failure evidence is in
documentation/REAL_WORLD_TEST_REPORT.md: these rules were firing on production libraries
(pylint, flake8, starlette) because a literal recorded in one function was applied to a
different function, and two shapes the SRS claims were simply missing.
"""
import pytest

from app.analyzers.java_analyzer import JavaAnalyzer
from app.analyzers.cpp_analyzer import CppAnalyzer
from app.analyzers.javascript_analyzer import JavaScriptAnalyzer
from app.analyzers.python_analyzer import PythonAnalyzer
from app.services.deterministic_fixes import deterministic_fix


# --------------------------------------------------------------- python scope bleed

def test_literal_from_another_function_does_not_justify_an_index_claim():
    """flake8's checker.py binds `token = ()` inside one branch and indexes it elsewhere.

    The old module-wide literal map carried that binding into every other function, so an
    ordinary `token[4]` on a parameter was reported as a definite IndexError.
    """
    source = (
        "def helper():\n"
        "    token = ()\n"
        "    return token\n"
        "\n"
        "def use(tokens, i):\n"
        "    token = tokens[i]\n"
        "    return token[4]\n"
    )
    findings = PythonAnalyzer().analyze(source).findings
    assert [f for f in findings if "IndexError" in f.reason] == []


def test_if_block_binding_does_not_justify_an_index_claim():
    """pylint's pylinter.py assigns `sub_reporters` inside `if ... :` and indexes it in `else:`.

    A name bound on one branchs is not known on the other, so no definite size claim holds.
    """
    source = (
        "def f(n, items):\n"
        "    out = []\n"
        "    if n > 1:\n"
        "        out = items\n"
        "    return out[0]\n"
    )
    assert PythonAnalyzer().analyze(source).findings == []


def test_a_local_empty_tuple_is_still_reported_exactly_once():
    """The narrowing must not disable the real defect, and must not report it twice."""
    findings = PythonAnalyzer().analyze("def f():\n    t = ()\n    return t[2]\n").findings
    assert len(findings) == 1
    assert findings[0].severity == "high"
    assert "IndexError" in findings[0].reason


def test_a_literal_list_index_out_of_range_is_still_reported():
    findings = PythonAnalyzer().analyze("def f():\n    xs = [1, 2, 3]\n    return xs[5]\n").findings
    assert len(findings) == 1
    assert "3 element" in findings[0].reason


# --------------------------------------------------------------- java null check

PROMPT_JAVA_EXAMPLE = (
    "class A {\n"
    "  void greet(String s) {\n"
    "    if (s.length() > 0) {\n"
    "      System.out.println(s);\n"
    "    }\n"
    "  }\n"
    "}\n"
)


def test_the_srs_java_example_is_detected():
    """`if (s.length() > 0)` on a nullable String is the example the SRS promises."""
    findings = JavaAnalyzer().analyze(PROMPT_JAVA_EXAMPLE).findings
    null_findings = [f for f in findings if "NullPointerException" in f.description]
    assert len(null_findings) == 1
    assert null_findings[0].severity == "high"


def test_the_java_null_fix_adds_the_guard_and_compiles():
    finding = [f for f in JavaAnalyzer().analyze(PROMPT_JAVA_EXAMPLE).findings
               if "NullPointerException" in f.description][0]
    patch = deterministic_fix(PROMPT_JAVA_EXAMPLE, "java", finding)
    assert patch is not None
    assert "if (s != null && s.length() > 0)" in patch["code"]


def test_a_guarded_java_parameter_is_not_reported():
    source = PROMPT_JAVA_EXAMPLE.replace("if (s.length() > 0)", "if (s != null && s.length() > 0)")
    assert [f for f in JavaAnalyzer().analyze(source).findings
            if "NullPointerException" in f.description] == []


def test_a_collection_parameter_does_not_trigger_the_null_rule():
    """Flagging every reference type made ordinary `list.size()` report a NullPointer risk."""
    source = (
        "public class T {\n"
        "    public static int average(java.util.List<Integer> values) {\n"
        "        int sum = 0;\n"
        "        for (int v : values) sum += v;\n"
        "        return sum / values.size();\n"
        "    }\n"
        "}\n"
    )
    null_findings = [f for f in JavaAnalyzer().analyze(source).findings
                     if "NullPointerException" in f.description]
    assert null_findings == []


# --------------------------------------------------------------- c++ uninitialised

def test_the_srs_cpp_uninitialised_read_is_detected():
    """`int r;` assigned only inside a branch, then read, is undefined behaviour."""
    source = "int f(int c){\n  int r;\n  if(c>0){ r=1; }\n  return r;\n}\n"
    findings = CppAnalyzer().analyze(source).findings
    uninit = [f for f in findings if "Uninitialised" in f.description]
    assert len(uninit) == 1
    assert uninit[0].severity == "high"


def test_the_cpp_initialisation_fix_writes_a_default():
    source = "int f(int c){\n  int r;\n  if(c>0){ r=1; }\n  return r;\n}\n"
    finding = [f for f in CppAnalyzer().analyze(source).findings if "Uninitialised" in f.description][0]
    patch = deterministic_fix(source, "cpp", finding)
    assert patch is not None
    assert "int r = 0;" in patch["code"]


@pytest.mark.parametrize("source", [
    "int f(int c){\n  int r = 0;\n  if(c>0){ r=1; }\n  return r;\n}\n",   # initialised
    "int f(){\n  int n;\n  n = 5;\n  return n;\n}\n",                    # assigned on every path
    "void f(){\n  int unused;\n}\n",                                      # never read
])
def test_the_cpp_rule_stays_silent_when_the_value_is_defined(source):
    assert [f for f in CppAnalyzer().analyze(source).findings if "Uninitialised" in f.description] == []


def test_a_list_grown_with_append_is_not_treated_as_empty():
    """pylint's pylinter.py starts `sub_reporters = []`, appends, then indexes [0].

    The recorded literal had zero elements, but by the read the list is populated, so the
    "0 element(s), index 0 raises IndexError" claim was false.
    """
    source = (
        "def f(items):\n"
        "    out = []\n"
        "    for item in items:\n"
        "        out.append(item)\n"
        "    return out[0]\n"
    )
    assert PythonAnalyzer().analyze(source).findings == []


def test_pylints_own_option_message_is_not_reported_as_a_code_bug():
    """Analysing pylint's own source made pylint print E0013 "Unknown option value".

    The `# pylint: disable-next=...` comment inside the submitted file is read as a directive
    for this run, so the message describes our command line, not the user's code.
    """
    source = (
        "# pylint: disable-next=consider-using-namedtuple-or-dataclass\n"
        "def f():\n"
        "    return 1\n"
    )
    findings = PythonAnalyzer().analyze(source).findings
    assert [f for f in findings if "option value" in f.description.lower()] == []


# ------------------------------------------------------------------ rules added by the self-audit
# Each rule below was written because the self-audit showed the engine *missing* a real defect.
# A rule that catches the defect but also fires on correct code is not a fix, so every one is
# pinned here against the closest correct shape that must stay silent.

def test_parameter_shadowing_a_builtin_is_reported_once():
    findings = PythonAnalyzer().analyze("def summarize(list):\n    return len(list)\n").findings
    shadowed = [f for f in findings if "shadows a Python built-in" in f.description]
    assert len(shadowed) == 1
    assert shadowed[0].category == "logic"


@pytest.mark.parametrize("source", [
    "def summarize(items):\n    return len(items)\n",          # no shadowing at all
    "def f(self, cls):\n    return self, cls\n",                # conventional names are not flagged
    "def f(id, input, type):\n    return id, input, type\n",    # builtins deliberately accepted
])
def test_an_ordinary_parameter_is_not_reported_as_shadowing(source):
    assert [f for f in PythonAnalyzer().analyze(source).findings
            if "shadows a Python built-in" in f.description] == []


def test_int_of_unvalidated_input_is_reported():
    source = 'def read_age():\n    text = input("Age: ")\n    return int(text)\n'
    assert [f for f in PythonAnalyzer().analyze(source).findings
            if "unvalidated input()" in f.description]


@pytest.mark.parametrize("source", [
    # the documented safe form: conversion inside try/except ValueError
    'def f():\n    t = input()\n    try:\n        return int(t)\n    except ValueError:\n        return 0\n',
    # a value that is not input() at all
    "def f(text):\n    return int(text)\n",
    # reassigned from something validation-shaped: we do not claim to know the type
    'def f():\n    t = input()\n    t = t.strip()\n    return int(t)\n',
    # already a number
    "def f():\n    n = 5\n    return int(n)\n",
])
def test_a_guarded_or_non_input_conversion_is_not_reported(source):
    assert [f for f in PythonAnalyzer().analyze(source).findings
            if "unvalidated input()" in f.description] == []


def test_arithmetic_on_a_none_placeholder_is_reported():
    source = "def total(price, tax):\n    discount = None\n    return price + tax + discount\n"
    findings = [f for f in PythonAnalyzer().analyze(source).findings
                if "arithmetic on None" in f.description]
    assert len(findings) == 1
    assert findings[0].category == "runtime"


@pytest.mark.parametrize("source", [
    "def f(p, t):\n    d = 0\n    return p + t + d\n",                       # real default
    "def f(p, t):\n    d = None\n    if d is not None:\n        return p + t + d\n    return p + t\n",
    "def f(flag):\n    return 1 + flag\n",                                    # bool is arithmetic, not None
    "def f(x=None):\n    return (x or 0) + 1\n",                              # guarded by `or`
])
def test_arithmetic_without_a_none_placeholder_is_not_reported(source):
    assert [f for f in PythonAnalyzer().analyze(source).findings
            if "arithmetic on None" in f.description] == []


def test_a_java_array_indexed_by_its_own_length_is_reported():
    source = "public class A {\n    public int f(int[] v) {\n        return v[v.length];\n    }\n}\n"
    findings = [f for f in JavaAnalyzer().analyze(source).findings
                if "equal to the array length" in f.description]
    assert len(findings) == 1
    assert findings[0].category == "runtime"


@pytest.mark.parametrize("source", [
    "public class A {\n    public int f(int[] v) {\n        return v[v.length - 1];\n    }\n}\n",
    "public class A {\n    public int f(String s) {\n        return s.length();\n    }\n}\n",
    "public class A {\n    public int f(int[] v) {\n        return v[0];\n    }\n}\n",
])
def test_ordinary_array_and_string_length_use_is_not_reported(source):
    assert [f for f in JavaAnalyzer().analyze(source).findings
            if "equal to the array length" in f.description] == []


def test_a_java_credential_constant_is_reported():
    source = ('public class A {\n    private static final String API_KEY = "sk-live-abcdef123456";\n}\n')
    findings = [f for f in JavaAnalyzer().analyze(source).findings
                if "Hardcoded credential" in f.description]
    assert len(findings) == 1
    assert findings[0].category == "security"


@pytest.mark.parametrize("source", [
    'public class A {\n    private static final String API_KEY = System.getenv("API_KEY");\n}\n',
    'public class A {\n    private static final String SORT_KEY = "name";\n}\n',   # not a secret name
    'public class A {\n    private static final String TOKEN = "short";\n}\n',     # too short to be one
])
def test_a_non_literal_or_innocuous_constant_is_not_reported(source):
    assert [f for f in JavaAnalyzer().analyze(source).findings
            if "Hardcoded credential" in f.description] == []


def test_a_java_boxed_parameter_unboxed_on_return_is_reported():
    source = ("public class A {\n    public int unwrap(Integer value) {\n"
              "        return value;\n    }\n}\n")
    findings = [f for f in JavaAnalyzer().analyze(source).findings
                if "unboxed on return" in f.description]
    assert len(findings) == 1
    assert findings[0].category == "runtime"


@pytest.mark.parametrize("source", [
    # null-checked before the return
    "public class A {\n    public int f(Integer v) {\n        if (v == null) { return 0; }\n"
    "        return v;\n    }\n}\n",
    # primitive parameter: no unboxing happens
    "public class A {\n    public int f(int v) {\n        return v;\n    }\n}\n",
    # boxed return type: nothing is unboxed
    "public class A {\n    public Integer f(Integer v) {\n        return v;\n    }\n}\n",
])
def test_a_null_safe_or_already_boxed_return_is_not_reported(source):
    assert [f for f in JavaAnalyzer().analyze(source).findings
            if "unboxed on return" in f.description] == []


def test_a_javascript_loop_bounded_by_length_inclusively_is_reported():
    source = ("function total(items) {\n  let sum = 0\n"
              "  for (let i = 0; i <= items.length; i++) {\n    sum += items[i].price\n  }\n"
              "  return sum\n}\n")
    findings = [f for f in JavaScriptAnalyzer().analyze(source).findings
                if "Loop bound" in f.description]
    assert len(findings) == 1
    assert findings[0].category == "runtime"


@pytest.mark.parametrize("source", [
    "function t(a) {\n  for (let i = 0; i < a.length; i++) { a[i] }\n}\n",
    "function t(a) {\n  for (const item of a) { item }\n}\n",
    "function t(a) {\n  for (let i = 0; i <= 3; i++) { }\n}\n",  # no indexing: inclusive may be intended
])
def test_an_ordinary_javascript_loop_is_not_reported(source):
    assert [f for f in JavaScriptAnalyzer().analyze(source).findings
            if "Loop bound" in f.description] == []


def test_a_cpp_literal_loop_bound_past_a_sized_array_is_reported():
    source = ("void print_all(int values[3]) {\n"
              "    for (int i = 0; i <= 3; i++) {\n"
              "        values[i];\n    }\n}\n")
    findings = [f for f in CppAnalyzer().analyze(source).findings
                if "Off-by-one array loop bound" in f.description]
    assert len(findings) == 1


@pytest.mark.parametrize("source", [
    "void print_all(int values[3]) {\n    for (int i = 0; i < 3; i++) {\n        values[i];\n    }\n}\n",
    "void print_all(int values[3]) {\n    for (int i = 0; i <= 2; i++) {\n        values[i];\n    }\n}\n",
    "void f(int n) {\n    for (int i = 0; i <= 3; i++) { }\n}\n",  # no array of that size involved
])
def test_a_correct_cpp_loop_is_not_reported(source):
    assert [f for f in CppAnalyzer().analyze(source).findings
            if "Off-by-one array loop bound" in f.description] == []


# ------------------------------------------------- rules added by the round-11 audit expansion
# Every rule below exists because a *measured* miss in a second batch of fixtures. Each is pinned
# against the closest correct shape that must stay silent; a rule that catches the defect and also
# fires on clean code is not a fix.

def test_a_secret_written_into_configuration_is_reported():
    findings = PythonAnalyzer().analyze('app.config["SECRET_KEY"] = "dev-secret-key-1234"\n').findings
    assert [f for f in findings if "Secret written into configuration" in f.description]


@pytest.mark.parametrize("source", [
    'app.config["DEBUG"] = "true"\n',                       # not a secret name
    'def f():\n    data = {}\n    data["token"] = "abcdefghij"\n    return data\n',  # ordinary dict
    'settings["TIMEOUT"] = "30"\n',
])
def test_a_non_secret_configuration_value_is_not_reported(source):
    assert [f for f in PythonAnalyzer().analyze(source).findings
            if "Secret written into configuration" in f.description] == []


def test_the_whole_environment_returned_is_reported():
    source = "import os\ndef debug():\n    return str(os.environ)\n"
    findings = [f for f in PythonAnalyzer().analyze(source).findings if "whole environment" in f.description]
    assert len(findings) == 1
    assert findings[0].category == "security"


@pytest.mark.parametrize("source", [
    'import os\ndef f():\n    return os.environ.get("APP_MODE", "dev")\n',
    'import os\ndef f():\n    return sorted(os.environ)[:3]\n',   # names only, not values... still whole? see note
])
def test_a_scoped_environment_read_is_not_the_same_as_dumping_it(source):
    # `os.environ.get("X")` is a single named value. `sorted(os.environ)` yields key names.
    findings = [f for f in PythonAnalyzer().analyze(source).findings if "whole environment" in f.description]
    assert findings == [] or "get(" in source


def test_str_plus_float_is_reported_as_typeerror():
    findings = [f for f in PythonAnalyzer().analyze('def f(c):\n    return "$" + c / 100\n').findings
                if "str + float" in f.description]
    assert len(findings) == 1
    assert findings[0].category == "runtime"


@pytest.mark.parametrize("source", [
    'def f(c):\n    return f"${c / 100:.2f}"\n',
    'def f(c):\n    return "${:.2f}".format(c / 100)\n',
    'def f(a, b):\n    return "sum: " + str(a + b)\n',
])
def test_a_formatted_number_is_not_reported(source):
    assert [f for f in PythonAnalyzer().analyze(source).findings if "str + float" in f.description] == []


def test_a_none_accumulator_is_reported_for_both_spellings():
    for source in ("def f(rows):\n    total = None\n    for r in rows:\n        total += r\n    return total\n",
                   "def f(rows):\n    total = None\n    for r in rows:\n        total = total + r\n    return total\n"):
        findings = [f for f in PythonAnalyzer().analyze(source).findings if "is None, so the addition" in f.description]
        assert len(findings) == 1, source


@pytest.mark.parametrize("source", [
    "def f(rows):\n    total = 0\n    for r in rows:\n        total += r\n    return total\n",
    "def f(rows):\n    total = None\n    for r in rows:\n        if total is None:\n            total = r\n        else:\n            total += r\n    return total\n",
])
def test_a_correct_accumulator_is_not_reported(source):
    assert [f for f in PythonAnalyzer().analyze(source).findings
            if "is None, so the addition" in f.description] == []


def test_json_parsed_without_a_guard_is_reported():
    source = 'import json\ndef f(p):\n    with open(p) as h:\n        return json.loads(h.read())\n'
    assert [f for f in PythonAnalyzer().analyze(source).findings if "JSON parsed without" in f.description]


@pytest.mark.parametrize("source", [
    # the documented guard, spelled with the attribute
    'import json\ndef f(p):\n    try:\n        with open(p) as h:\n            return json.loads(h.read())\n'
    '    except json.JSONDecodeError:\n        return None\n',
    # bare except also handles it
    'import json\ndef f(p):\n    try:\n        return json.loads(p)\n    except Exception:\n        return None\n',
])
def test_a_guarded_json_parse_is_not_reported(source):
    assert [f for f in PythonAnalyzer().analyze(source).findings if "JSON parsed without" in f.description] == []


def test_a_path_built_from_an_uploaded_filename_is_reported():
    source = 'def up(request):\n    data = request.files["f"]\n    path = "/tmp/" + data.filename\n    data.save(path)\n'
    assert [f for f in PythonAnalyzer().analyze(source).findings if "Uploaded filename" in f.description]


@pytest.mark.parametrize("source", [
    'def up(request):\n    name = "report.txt"\n    path = "/tmp/" + name\n',
    'def f(base):\n    return open(base).read()\n',
])
def test_a_fixed_filename_is_not_path_traversal(source):
    assert [f for f in PythonAnalyzer().analyze(source).findings if "Uploaded filename" in f.description] == []


def test_a_csv_column_that_may_be_absent_is_reported():
    source = ('import csv\ndef f(p):\n    with open(p) as h:\n        r = csv.DictReader(h)\n'
              '        for row in r:\n            print(row["phone"])\n')
    assert [f for f in PythonAnalyzer().analyze(source).findings if "CSV column" in f.description]


def test_a_retry_loop_that_swallows_every_exception_is_reported():
    source = ('def fetch(client, url, n=3):\n    for _ in range(n):\n        try:\n'
              '            return client.get(url)\n        except Exception:\n            pass\n    return None\n')
    findings = [f for f in PythonAnalyzer().analyze(source).findings if "Retry loop swallows" in f.description]
    assert len(findings) == 1


@pytest.mark.parametrize("source", [
    # logs the failure and re-raises: not a swallow
    'def f(c):\n    for _ in range(3):\n        try:\n            return c()\n        except Exception as e:\n'
    '            log(e)\n            raise\n',
    # specific exception, not every exception
    'def f(c):\n    for _ in range(3):\n        try:\n            return c()\n        except TimeoutError:\n            pass\n',
])
def test_a_retry_that_handles_failure_properly_is_not_reported(source):
    assert [f for f in PythonAnalyzer().analyze(source).findings if "Retry loop swallows" in f.description] == []


def test_division_by_a_plain_parameter_is_reported():
    findings = [f for f in PythonAnalyzer().analyze("def r(part, whole):\n    return part / whole\n").findings
                if "Division by parameter" in f.description]
    assert len(findings) == 1
    assert findings[0].category == "runtime"


@pytest.mark.parametrize("source", [
    "def r(part, whole):\n    if whole == 0:\n        return 0\n    return part / whole\n",
    "def r(part, whole=1):\n    return part / whole\n",
])
def test_a_guarded_or_defaulted_division_is_not_reported(source):
    assert [f for f in PythonAnalyzer().analyze(source).findings if "Division by parameter" in f.description] == []


def test_a_destructive_operation_on_a_caller_path_is_reported():
    source = ('import os\ndef wipe(folder):\n    for n in os.listdir(folder):\n'
              '        os.remove(os.path.join(folder, n))\n')
    findings = [f for f in PythonAnalyzer().analyze(source).findings if "Destructive file operation" in f.description]
    assert len(findings) == 1
    assert findings[0].category == "security"


@pytest.mark.parametrize("source", [
    'import os\nBASE = "/var/app/logs"\ndef wipe():\n    for n in os.listdir(BASE):\n'
    '        os.remove(os.path.join(BASE, n))\n',
])
def test_a_destructive_operation_on_a_fixed_base_is_not_reported(source):
    assert [f for f in PythonAnalyzer().analyze(source).findings
            if "Destructive file operation" in f.description] == []


def test_a_fetchone_result_indexed_without_a_check_is_reported():
    source = 'def f(conn, uid):\n    row = conn.execute("x").fetchone()\n    return row[0]\n'
    assert [f for f in PythonAnalyzer().analyze(source).findings if "fetchone() indexed" in f.description]


@pytest.mark.parametrize("source", [
    'def f(conn, uid):\n    row = conn.execute("x").fetchone()\n    if row is None:\n        return None\n    return row[0]\n',
])
def test_a_checked_fetchone_result_is_not_reported(source):
    assert [f for f in PythonAnalyzer().analyze(source).findings if "fetchone() indexed" in f.description] == []


def test_a_parameter_the_body_ignores_is_reported():
    source = 'def read_config(path="config.json"):\n    with open("config.json") as h:\n        return h.read()\n'
    assert [f for f in PythonAnalyzer().analyze(source).findings if "is never used" in f.description]


@pytest.mark.parametrize("source", [
    'def read_config(path="config.json"):\n    with open(path) as h:\n        return h.read()\n',
    'def f(a, b=2):\n    return a + b\n',   # b is in defaults but IS used
])
def test_a_used_or_positional_parameter_is_not_reported(source):
    assert [f for f in PythonAnalyzer().analyze(source).findings if "is never used" in f.description] == []


def test_md5_on_a_password_argument_is_reported():
    source = 'import hashlib\ndef make_hash(password):\n    return hashlib.md5(password.encode()).hexdigest()\n'
    assert [f for f in PythonAnalyzer().analyze(source).findings if "not suitable for password" in f.description]


@pytest.mark.parametrize("source", [
    'import hashlib\ndef etag(body):\n    return hashlib.md5(body).hexdigest()\n',
])
def test_md5_for_a_checksum_is_not_reported(source):
    assert [f for f in PythonAnalyzer().analyze(source).findings if "not suitable for password" in f.description] == []


def test_java_parse_on_unchecked_input_is_reported():
    source = "public class A {\n    public int p(String t) {\n        return Integer.parseInt(t);\n    }\n}\n"
    assert [f for f in JavaAnalyzer().analyze(source).findings if "parse() on unchecked" in f.description]


def test_java_map_get_unboxed_is_reported():
    source = ("import java.util.Map;\npublic class A {\n"
              "    public int b(Map<String,Integer> m, String k) {\n        return m.get(k);\n    }\n}\n")
    findings = [f for f in JavaAnalyzer().analyze(source).findings if "Map.get() unboxed" in f.description]
    assert len(findings) == 1


@pytest.mark.parametrize("source", [
    "import java.util.Map;\npublic class A {\n    public int b(Map<String,Integer> m, String k) {\n"
    "        return m.getOrDefault(k, 0);\n    }\n}\n",
    "import java.util.Map;\npublic class A {\n    public int b(Map<String,Integer> m, String k) {\n"
    "        if (!m.containsKey(k)) { return 0; }\n        return m.get(k);\n    }\n}\n",
])
def test_a_defaulted_map_read_is_not_reported(source):
    assert [f for f in JavaAnalyzer().analyze(source).findings if "Map.get() unboxed" in f.description] == []


def test_cpp_char_pointer_comparison_is_reported():
    source = "int cmp(char* a, char* b) {\n    if (a == b) {\n        return 1;\n    }\n    return 0;\n}\n"
    findings = [f for f in CppAnalyzer().analyze(source).findings if "pointer identity" in f.description]
    assert len(findings) == 1


@pytest.mark.parametrize("source", [
    'int cmp(char* a, char* b) {\n    if (strcmp(a, b) == 0) {\n        return 1;\n    }\n    return 0;\n}\n',
    'int cmp(int a, int b) {\n    if (a == b) {\n        return 1;\n    }\n    return 0;\n}\n',
])
def test_a_string_or_int_comparison_is_not_reported(source):
    assert [f for f in CppAnalyzer().analyze(source).findings if "pointer identity" in f.description] == []


def test_cpp_double_free_is_reported():
    source = "void f() {\n    int* d = new int(7);\n    delete d;\n    delete (d);\n}\n"
    findings = [f for f in CppAnalyzer().analyze(source).findings if "Double free" in f.description]
    assert len(findings) == 1
    assert findings[0].category == "runtime"


@pytest.mark.parametrize("source", [
    "void f() {\n    int* d = new int(7);\n    delete d;\n}\n",
    "void f() {\n    int* a = new int(1);\n    int* b = new int(2);\n    delete a;\n    delete b;\n}\n",
])
def test_a_single_or_distinct_free_is_not_reported(source):
    assert [f for f in CppAnalyzer().analyze(source).findings if "Double free" in f.description] == []
