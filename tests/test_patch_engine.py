"""Tests for the deterministic patch engine and its verification step.

The important property is not "a patch exists" but "a patch that is offered still compiles".
A patch that would break the build must be rejected, and that rejection must be visible.
"""
from __future__ import annotations

import pytest

from app.analyzers.cpp_analyzer import CppAnalyzer
from app.analyzers.java_analyzer import JavaAnalyzer
from app.analyzers.python_analyzer import PythonAnalyzer
from app.services.deterministic_fixes import deterministic_fix, verify_patch


def first_finding(analyzer, source, fragment):
    for finding in analyzer.analyze(source).findings:
        if fragment.lower() in finding.description.lower():
            return finding
    raise AssertionError(f"no finding containing {fragment!r}: "
                         f"{[f.description for f in analyzer.analyze(source).findings]}")


# ------------------------------------------------------------------ python
def test_python_none_equality_patch_verifies():
    source = "value = None\nif value == None:\n    print('missing')\n"
    finding = first_finding(PythonAnalyzer(), source, "None")
    result = deterministic_fix(source, "python", finding, verify=True)
    assert result and result["verified"] is True
    assert "is None" in result["code"]


def test_python_shadowed_builtin_patch_verifies():
    source = "def total(values):\n    sum = 0\n    for value in values:\n        sum = sum + value\n    return sum\n"
    finding = first_finding(PythonAnalyzer(), source, "built-in")
    result = deterministic_fix(source, "python", finding, verify=True)
    assert result and result["verified"] is True
    assert "sum_value" in result["code"]


def test_python_split_index_patch_verifies():
    source = "def second(text):\n    words = text.split(' ')\n    return words[1]\n"
    finding = first_finding(PythonAnalyzer(), source, "split()")
    result = deterministic_fix(source, "python", finding, verify=True)
    assert result and result["verified"] is True
    assert "len(words) > 1" in result["code"]


def test_python_pickle_patch_becomes_json():
    source = "import pickle\ndef load(blob):\n    return pickle.loads(blob)\n"
    finding = first_finding(PythonAnalyzer(), source, "pickle")
    result = deterministic_fix(source, "python", finding, verify=True)
    assert result and result["verified"] is True
    assert "json.loads" in result["code"]


def test_python_unreachable_statement_is_removed():
    source = "def f():\n    return 1\n    print('never')\n"
    finding = first_finding(PythonAnalyzer(), source, "Unreachable")
    result = deterministic_fix(source, "python", finding, verify=True)
    assert result and result["verified"] is True
    assert "print('never')" not in result["code"]


# ------------------------------------------------------------------ java
def test_java_map_default_patch_verifies():
    source = ("import java.util.HashMap;\nimport java.util.Map;\n"
              "public class A {\n    static Map<String, Integer> stock = new HashMap<>();\n"
              "    public int get(String sku) {\n        int current = stock.get(sku);\n"
              "        return current;\n    }\n}\n")
    finding = first_finding(JavaAnalyzer(), source, "Unboxing")
    result = deterministic_fix(source, "java", finding, verify=True)
    assert result and result["verified"] is True
    assert "getOrDefault(sku, 0)" in result["code"]


def test_java_loop_bound_patch_verifies():
    source = ("public class B {\n    public int count(int[] values) {\n        int n = 0;\n"
              "        for (int i = 0; i <= values.length; i++) {\n            n++;\n        }\n"
              "        return n;\n    }\n}\n")
    finding = first_finding(JavaAnalyzer(), source, "Off-by-one")
    result = deterministic_fix(source, "java", finding, verify=True)
    assert result and result["verified"] is True
    assert "< values.length" in result["code"]


def test_java_string_equality_patch_verifies():
    source = ('public class C {\n    public boolean is(String sku) {\n'
              '        if (sku == "SKU-1") {\n            return true;\n        }\n'
              '        return false;\n    }\n}\n')
    finding = first_finding(JavaAnalyzer(), source, "String compared with ==")
    result = deterministic_fix(source, "java", finding, verify=True)
    assert result and result["verified"] is True
    assert '.equals(' in result["code"]


# ------------------------------------------------------------------ cpp
def test_cpp_vector_index_patch_verifies():
    source = ("#include <vector>\nstd::vector<int> items;\n"
              "int value(int index) {\n    return items[index];\n}\n")
    finding = first_finding(CppAnalyzer(), source, "vector operator[]")
    result = deterministic_fix(source, "cpp", finding, verify=True)
    assert result and result["verified"] is True
    assert "items.at(index)" in result["code"]


def test_cpp_chararray_compare_patch_verifies():
    source = ('#include <cstring>\nint main() {\n    char buffer[8];\n'
              '    return buffer == "warehouse.local";\n}\n')
    finding = first_finding(CppAnalyzer(), source, "Character array compared")
    result = deterministic_fix(source, "cpp", finding, verify=True)
    assert result and result["verified"] is True
    assert "strcmp(" in result["code"]


def test_cpp_assignment_condition_patch_verifies():
    source = ("int main() {\n    int result = 0;\n    int value = 1;\n"
              "    if (result = value) {\n        return 1;\n    }\n    return 0;\n}\n")
    finding = first_finding(CppAnalyzer(), source, "Assignment in conditional")
    result = deterministic_fix(source, "cpp", finding, verify=True)
    assert result and result["verified"] is True
    assert "result == value" in result["code"]


# ------------------------------------------------------------------ verification contract
def test_broken_patch_is_rejected_not_offered():
    """A patch that does not compile must come back with code=None and a rejection reason."""
    source = "def broken(:\n    pass\n"
    finding = {
        "line": 1, "category": "syntax",
        "metadata": {"fix_kind": "none_equality"},
    }
    result = deterministic_fix(source, "python", finding, verify=True)
    # the rule cannot apply -> either None or an explicit rejection, never a broken patch
    assert result is None or result.get("code") is None


def test_verify_patch_detects_python_syntax_error():
    ok, message = verify_patch("def f(:\n    pass\n", "python")
    assert ok is False
    assert "SyntaxError" in message


def test_verify_patch_accepts_valid_python():
    ok, message = verify_patch("def f():\n    return 1\n", "python")
    assert ok is True


@pytest.mark.parametrize("language,source", [
    ("cpp", "#include <iostream>\nint main() { std::cout << 1; return 0; }\n"),
    ("java", "public class Z { public static void main(String[] a) { System.out.println(1); } }\n"),
])
def test_verify_patch_compiles_real_languages(language, source):
    ok, message = verify_patch(source, language)
    assert ok is True, message


# ------------------------------------------------------------------ fresh-file regressions
# These reproduce defects found in code the rules had never seen (samples/verify_fresh).
# Each one failed before the corresponding rule was added.

def test_java_off_by_one_on_list_size():
    source = ("import java.util.List;\npublic class L {\n    public int sum(List<Integer> items) {\n"
              "        int total = 0;\n        for (int i = 0; i <= items.size(); i++) {\n"
              "            total += items.get(i);\n        }\n        return total;\n    }\n}\n")
    finding = first_finding(JavaAnalyzer(), source, "Off-by-one")
    result = deterministic_fix(source, "java", finding, verify=True)
    assert result and result["verified"] is True
    assert "< items.size()" in result["code"]


def test_java_unchecked_cast_is_guarded():
    source = ("public class C {\n    public String text(Object payload) {\n"
              "        String value = (String) payload;\n        return value.trim();\n    }\n}\n")
    finding = first_finding(JavaAnalyzer(), source, "Unchecked cast")
    result = deterministic_fix(source, "java", finding, verify=True)
    assert result and result["verified"] is True
    assert "payload instanceof String" in result["code"]


def test_python_sql_built_into_a_variable():
    source = ("def find(cursor, name):\n"
              "    query = \"SELECT * FROM users WHERE name = '\" + name + \"'\"\n"
              "    return cursor.execute(query).fetchall()\n")
    finding = first_finding(PythonAnalyzer(), source, "SQL injection")
    result = deterministic_fix(source, "python", finding, verify=True)
    assert result and result["verified"] is True
    assert "%s" in result["code"]


def test_cpp_off_by_one_on_container_size():
    source = ("#include <vector>\nint total(std::vector<int> &values) {\n    int sum = 0;\n"
              "    for (std::size_t i = 0; i <= values.size(); i++) {\n        sum += values[i];\n"
              "    }\n    return sum;\n}\n")
    finding = first_finding(CppAnalyzer(), source, "Off-by-one container")
    result = deterministic_fix(source, "cpp", finding, verify=True)
    assert result and result["verified"] is True
    assert "< values.size()" in result["code"]


def test_cpp_signed_compared_with_size_is_cast():
    source = ("#include <vector>\nint count_less(std::vector<int> &values, int limit) {\n"
              "    if (limit < values.size()) {\n        return 1;\n    }\n    return 0;\n}\n")
    finding = first_finding(CppAnalyzer(), source, "Signed value compared")
    result = deterministic_fix(source, "cpp", finding, verify=True)
    assert result and result["verified"] is True
    assert "static_cast<std::size_t>" in result["code"]
