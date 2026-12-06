"""Regression tests for the detection-breadth work: static rules plus execution evidence.

Every assertion here is about behaviour that was measured, not assumed. If a rule regresses,
the corresponding test fails with the sample inline so the defect is obvious.
"""
from __future__ import annotations

import pytest

from app.analyzers.cpp_analyzer import CppAnalyzer
from app.analyzers.java_analyzer import JavaAnalyzer
from app.analyzers.python_analyzer import PythonAnalyzer
from app.services.execution_runner import ExecutionRunner


def categories(result):
    return {finding.category for finding in result.findings}


def descriptions(result):
    return " | ".join(finding.description for finding in result.findings)


# --------------------------------------------------------------------------- Python statics
@pytest.mark.parametrize("source,category,fragment", [
    ("d = {'a': 1}\nprint(d['b'])\n", "runtime", "key"),
    ("val = 'abc'\nnum = int(val)\n", "runtime", "ValueError"),
    ("x = 'text'\nprint(x + 5)\n", "runtime", "Incompatible operands"),
    ("a = None\nif a == None:\n    print('null')\n", "logic", "None"),
    ("sum = 0\nfor i in [1, 2]:\n    sum = sum + i\n", "logic", "built-in"),
    ("def f():\n    return 1\n    print('never')\n", "logic", "Unreachable"),
])
def test_python_static_rules_fire(source, category, fragment):
    result = PythonAnalyzer().analyze(source)
    assert category in categories(result), descriptions(result)
    assert fragment.lower() in descriptions(result).lower(), descriptions(result)


def test_python_records_identifier_keyerror_with_correct_line():
    result = PythonAnalyzer().analyze("d = {'a': 1}\nprint(d['b'])\n")
    runtime = [f for f in result.findings if f.category == "runtime"]
    assert runtime and runtime[0].line == 2


# --------------------------------------------------------------------------- C++ statics
def test_cpp_flags_char_array_compared_to_literal():
    source = ('#include <iostream>\nint main() {\n    char a[] = "x";\n'
              '    if (a == "x") { std::cout << "eq"; }\n    return 0;\n}\n')
    result = CppAnalyzer().analyze(source)
    assert "logic" in categories(result), descriptions(result)
    assert "Character array compared" in descriptions(result)


def test_cpp_flags_signed_unsigned_comparison():
    source = ('#include <iostream>\nint main() {\n    int n = -1;\n    unsigned u = 2;\n'
              '    if (n < u) { std::cout << "less"; }\n    return 0;\n}\n')
    result = CppAnalyzer().analyze(source)
    assert "logic" in categories(result), descriptions(result)
    assert "Signed value compared with an unsigned" in descriptions(result)


def test_cpp_flags_loop_bound_past_container_end():
    source = ('#include <vector>\nint main() {\n    std::vector<int> v{1, 2, 3};\n'
              '    int sum = 0;\n    for (int i = 0; i <= 3; i++) { sum += v[i]; }\n'
              '    return sum;\n}\n')
    result = CppAnalyzer().analyze(source)
    runtime = [f for f in result.findings if f.category == "runtime"]
    assert runtime, descriptions(result)
    assert any("Loop bound walks past" in f.description for f in runtime)


# --------------------------------------------------------------------------- Java statics
def test_java_detects_array_bounds_from_compiler_and_rules():
    source = ('public class D {\n    public static void main(String[] a) {\n'
              '        int[] arr = {1, 2};\n        System.out.println(arr[5]);\n    }\n}\n')
    result = JavaAnalyzer().analyze(source)
    assert "runtime" in categories(result), descriptions(result)


# --------------------------------------------------------------------------- execution layer
def test_execution_reports_python_indexerror_with_line():
    outcome = ExecutionRunner(timeout_seconds=8).run(
        "def get(lst):\n    print(lst)\n    return lst[10]\n\nprint(get([1, 2]))\n", "python")
    assert outcome.returncode != 0
    assert outcome.exception_type == "IndexError"
    assert outcome.failing_line == 3


def test_execution_blocks_network_imports():
    outcome = ExecutionRunner(timeout_seconds=8).run("import socket\nsocket.socket()\n", "python")
    assert outcome.returncode != 0
    assert "blocked" in (outcome.stderr or "").lower()


def test_execution_times_out_infinite_loop():
    outcome = ExecutionRunner(timeout_seconds=3).run("while True:\n    pass\n", "python")
    assert outcome.timed_out is True


def test_execution_reports_java_npe_line():
    import shutil
    if not shutil.which("javac") or not shutil.which("java"):
        pytest.skip("javac/java not installed on this host")
    outcome = ExecutionRunner(timeout_seconds=8).run(
        'public class E {\n public static void main(String[] a){\n  String s=null;\n'
        '  System.out.println(s.length());\n }\n}\n', "java")
    assert outcome.exception_type == "NullPointerException"
    assert outcome.failing_line == 4


def test_execution_reports_cpp_division_by_zero_via_ubsan():
    import shutil
    if not shutil.which("g++"):
        pytest.skip("g++ not installed on this host")
    outcome = ExecutionRunner(timeout_seconds=8).run(
        "#include <iostream>\nint main() {\n    int d = 0;\n    std::cout << 10 / d;\n    return 0;\n}",
        "cpp")
    assert outcome.exception_type == "SanitizerError"
    assert "division by zero" in (outcome.exception_message or "")


def test_clean_program_reports_no_failure():
    import shutil
    if not shutil.which("g++"):
        pytest.skip("g++ not installed on this host")
    outcome = ExecutionRunner(timeout_seconds=8).run(
        "#include <iostream>\nint main() { std::cout << \"ok\"; return 0; }\n", "cpp")
    assert outcome.returncode == 0
    assert outcome.exception_type is None


# ------------------------------------------------------- multi-error benchmark files
def test_large_java_file_reports_many_defects():
    from pathlib import Path
    source = Path("samples/multi_error/InventoryService.java").read_text()
    result = JavaAnalyzer().analyze(source)
    lines = {finding.line for finding in result.findings}
    # spot-check one defect of each category instead of asserting a fragile exact count
    assert 40 in lines, "unboxed map lookup in getStock must be reported"
    assert 152 in lines, "String == comparison must be reported"
    assert 178 in lines, "Runtime.exec must be reported"
    assert 430 in lines, "boxed Integer == must be reported"
    assert 462 in lines, "impossible range check must be reported"
    assert len(result.findings) >= 15


def test_large_java_file_has_no_finding_on_guarded_code():
    from pathlib import Path
    source = Path("samples/multi_error/CleanControl.java").read_text()
    result = JavaAnalyzer().analyze(source)
    assert result.findings == [], [f.description for f in result.findings]


def test_large_python_file_reports_many_defects():
    from pathlib import Path
    source = Path("samples/multi_error/billing_service.py").read_text()
    result = PythonAnalyzer().analyze(source)
    lines = {finding.line for finding in result.findings}
    for expected in (14, 242, 281, 297, 303, 318):
        assert expected in lines, f"line {expected} must be reported"
    assert len(result.findings) >= 18


def test_large_python_control_file_is_clean():
    from pathlib import Path
    source = Path("samples/multi_error/clean_control.py").read_text()
    result = PythonAnalyzer().analyze(source)
    assert result.findings == [], [f.description for f in result.findings]


def test_large_cpp_file_reports_many_defects():
    from pathlib import Path
    source = Path("samples/multi_error/warehouse.cpp").read_text()
    result = CppAnalyzer().analyze(source)
    lines = {finding.line for finding in result.findings}
    for expected in (122, 179, 184, 210, 240, 247, 261, 298, 324):
        assert expected in lines, f"line {expected} must be reported"
    assert len(result.findings) >= 18


def test_large_cpp_control_file_is_clean():
    from pathlib import Path
    source = Path("samples/multi_error/clean_control.cpp").read_text()
    result = CppAnalyzer().analyze(source)
    assert result.findings == [], [f.description for f in result.findings]


# ---------------------------------------------------------------------------
# Regression probes added after a fresh multi-language project audit: three real
# defects were detected as "clean" before. Each test fails if that returns.
# ---------------------------------------------------------------------------
def test_java_division_by_collection_size_is_reported():
    from app.analyzers.java_analyzer import JavaAnalyzer

    source = (
        "public class T {\n"
        "    public static int average(java.util.List<Integer> values) {\n"
        "        int sum = 0;\n"
        "        for (int v : values) sum += v;\n"
        "        return sum / values.size();\n"
        "    }\n"
        "}\n"
    )
    findings = JavaAnalyzer().analyze(source).findings
    match = [f for f in findings if "values.size()" in f.description]
    assert match, "division by a collection size must be reported"
    assert match[0].metadata.get("fix_kind") == "java_divide_guard"


def test_java_size_division_guard_compiles():
    from app.analyzers.java_analyzer import JavaAnalyzer
    from app.services.deterministic_fixes import deterministic_fix

    source = (
        "public class T {\n"
        "    public static int average(java.util.List<Integer> values) {\n"
        "        int sum = 0;\n"
        "        for (int v : values) sum += v;\n"
        "        return sum / values.size();\n"
        "    }\n"
        "}\n"
    )
    finding = JavaAnalyzer().analyze(source).findings[0]
    patch = deterministic_fix(source, "java", finding, verify=True)
    assert patch is not None
    assert "isEmpty()" in patch["code"]
    assert patch["verified"] is True, patch["verification"]


def test_cpp_printf_with_std_string_is_reported_and_fixed():
    from app.analyzers.cpp_analyzer import CppAnalyzer
    from app.services.deterministic_fixes import deterministic_fix

    source = (
        "#include <cstdio>\n#include <string>\n"
        "void print_line(const std::string &text) {\n"
        '    printf("%s\\n", text);\n}\n'
    )
    findings = CppAnalyzer().analyze(source).findings
    match = [f for f in findings if "std::string" in f.description]
    assert match, 'printf("%s", std::string) must be reported'
    patch = deterministic_fix(source, "cpp", match[0], verify=True)
    assert patch is not None and ".c_str()" in patch["code"]
    assert patch["verified"] is True, patch["verification"]


def test_cpp_division_by_unguarded_parameter_is_reported_and_fixed():
    from app.analyzers.cpp_analyzer import CppAnalyzer
    from app.services.deterministic_fixes import deterministic_fix

    source = (
        "double mean_of(const double *values, int count) {\n"
        "    double total = 0.0;\n"
        "    for (int i = 0; i < count; i++) total += values[i];\n"
        "    return total / count;\n}\n"
    )
    findings = CppAnalyzer().analyze(source).findings
    match = [f for f in findings if "count" in f.description]
    assert match, "division by an unguarded parameter must be reported"
    patch = deterministic_fix(source, "cpp", match[0], verify=True)
    assert patch is not None and "count == 0" in patch["code"]
    assert patch["verified"] is True, patch["verification"]


def test_guarded_division_is_not_reported():
    """The rules must not fire when the code already checks the divisor."""
    from app.analyzers.cpp_analyzer import CppAnalyzer
    from app.analyzers.java_analyzer import JavaAnalyzer

    cpp = (
        "double mean_of(const double *values, int count) {\n"
        "    if (count == 0) return 0.0;\n"
        "    double total = 0.0;\n"
        "    for (int i = 0; i < count; i++) total += values[i];\n"
        "    return total / count;\n}\n"
    )
    assert not [f for f in CppAnalyzer().analyze(cpp).findings if "/ count" in f.description or "count'" in f.description]
    java = (
        "public class T {\n"
        "    public static int average(java.util.List<Integer> values) {\n"
        "        if (values.isEmpty()) return 0;\n"
        "        int sum = 0;\n"
        "        for (int v : values) sum += v;\n"
        "        return sum / values.size();\n"
        "    }\n"
        "}\n"
    )
    assert not [f for f in JavaAnalyzer().analyze(java).findings if "values.size()" in f.description]
