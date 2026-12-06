"""Five real analyzer gaps, found by writing three deliberately broken files and reading the output.

The exercise was: three files (Python / Java / C++), every line loaded with a known defect, then
compare what the analyzers reported against a hand-written list of what is actually wrong. Five
defects were silently missed, and all five share a shape -- the analyzer looked only at the line
where the *symptom* appears, not at the code that causes it:

1. ``String sql = "..." + id;`` ... ``executeQuery(sql)`` -- SQL injection reported only when the
   concatenation and the execute call sat on the same line.
2. ``catch (Exception e) { }`` -- an empty catch block was never reported at all.
3. ``for (int i = 0; i <= n; i++) arr[i]`` -- the off-by-one rule matched ``.size()`` and literals
   but not a plain parameter, which is the most common form in C++.
4. ``void f(int* p) { *p = 10; }`` called with ``nullptr`` -- the null-deref rule only tracked locals
   assigned ``NULL``, never a parameter.
5. ``f = open(path)`` with no ``close()`` and no ``with`` -- no descriptor-leak rule existed.

Each test below pins the defect *and* its safe twin, because a rule that fires on the safe shape is
worse than a rule that is missing.
"""
from __future__ import annotations

import pytest

from app.analyzers.cpp_analyzer import CppAnalyzer
from app.analyzers.java_analyzer import JavaAnalyzer
from app.analyzers.python_analyzer import PythonAnalyzer


def _describe(findings) -> list[str]:
    return [f.description for f in findings]


def _lines(findings) -> list[int]:
    return [f.line for f in findings]


# --------------------------------------------------------------- 1. Java SQL built off the call line
SQL_BUILT_THEN_EXECUTED = '''import java.sql.*;
class UserDao {
    String find(String id, Connection c) throws Exception {
        String sql = "SELECT * FROM users WHERE id = '" + id + "'";
        return c.createStatement().executeQuery(sql).getString(1);
    }
}'''

SQL_PARAMETERISED = '''import java.sql.*;
class UserDao {
    String find(String id, Connection c) throws Exception {
        String sql = "SELECT * FROM users WHERE id = ?";
        PreparedStatement ps = c.prepareStatement(sql);
        ps.setString(1, id);
        return ps.executeQuery().getString(1);
    }
}'''

SQL_LITERAL_ONLY = '''import java.sql.*;
class Report {
    String all(Connection c) throws Exception {
        String sql = "SELECT * FROM users " + "ORDER BY name";
        return c.createStatement().executeQuery(sql).getString(1);
    }
}'''


def test_sql_injection_is_found_when_the_query_is_built_on_an_earlier_line():
    """The shape every real DAO uses: build the SQL, then execute the variable."""
    findings = JavaAnalyzer().analyze(SQL_BUILT_THEN_EXECUTED).findings
    assert any("SQL injection" in d for d in _describe(findings)), _describe(findings)


def test_a_parameterised_query_is_not_reported_as_sql_injection():
    findings = JavaAnalyzer().analyze(SQL_PARAMETERISED).findings
    assert not any("SQL injection" in d for d in _describe(findings)), _describe(findings)


def test_concatenating_two_literals_is_not_sql_injection():
    """Concatenation alone is not the defect; a non-literal operand is."""
    findings = JavaAnalyzer().analyze(SQL_LITERAL_ONLY).findings
    assert not any("SQL injection" in d for d in _describe(findings)), _describe(findings)


# --------------------------------------------------------------- 2. empty catch block
EMPTY_CATCH = '''class Worker {
    void run() {
        try {
            work();
        } catch (Exception e) {
        }
    }
    void work() {}
}'''

HANDLED_CATCH = '''class Worker {
    void run() {
        try {
            work();
        } catch (Exception e) {
            System.err.println("failed: " + e.getMessage());
        }
    }
    void work() {}
}'''


def test_an_empty_catch_block_is_reported():
    findings = JavaAnalyzer().analyze(EMPTY_CATCH).findings
    assert any("Empty catch" in d for d in _describe(findings)), _describe(findings)


def test_a_catch_block_that_logs_is_silent():
    findings = JavaAnalyzer().analyze(HANDLED_CATCH).findings
    assert not any("Empty catch" in d for d in _describe(findings)), _describe(findings)


# --------------------------------------------------------------- 3. C++ loop bounded by a parameter
LOOP_TO_PARAMETER = '''int sum(int arr[], int n) {
    int total = 0;
    for (int i = 0; i <= n; i++) {
        total += arr[i];
    }
    return total;
}'''

LOOP_EXCLUSIVE = '''int sum(int arr[], int n) {
    int total = 0;
    for (int i = 0; i < n; i++) {
        total += arr[i];
    }
    return total;
}'''


def test_a_loop_reading_up_to_and_including_a_parameter_bound_is_reported():
    findings = CppAnalyzer().analyze(LOOP_TO_PARAMETER).findings
    assert any("Off-by-one" in d for d in _describe(findings)), _describe(findings)


def test_an_exclusive_parameter_bound_is_silent():
    findings = CppAnalyzer().analyze(LOOP_EXCLUSIVE).findings
    assert not any("Off-by-one" in d for d in _describe(findings)), _describe(findings)


# --------------------------------------------------------------- 4. null parameter dereference
NULL_PARAMETER_DEREF = '''void write(int* p) {
    *p = 10;
}
int main() {
    write(nullptr);
    return 0;
}'''

NULL_CHECKED = '''void write(int* p) {
    if (!p) {
        return;
    }
    *p = 10;
}
int main() {
    write(nullptr);
    return 0;
}'''


def test_dereferencing_a_parameter_that_callers_pass_null_is_reported():
    findings = CppAnalyzer().analyze(NULL_PARAMETER_DEREF).findings
    assert any("null pointer" in d.lower() for d in _describe(findings)), _describe(findings)


def test_a_guarded_null_dereference_is_silent():
    findings = CppAnalyzer().analyze(NULL_CHECKED).findings
    assert not any("possibly null" in d.lower() for d in _describe(findings)), _describe(findings)


# --------------------------------------------------------------- 5. file opened, never closed
UNCLOSED = '''def read(path):
    f = open(path)
    data = f.read()
    return data
'''

WITH_BLOCK = '''def read(path):
    with open(path) as f:
        return f.read()
'''

EXPLICITLY_CLOSED = '''def read(path):
    f = open(path)
    data = f.read()
    f.close()
    return data
'''


def test_a_file_opened_without_close_or_with_is_reported():
    findings = PythonAnalyzer().analyze(UNCLOSED).findings
    assert any("without being closed" in d for d in _describe(findings)), _describe(findings)


@pytest.mark.parametrize("source", [WITH_BLOCK, EXPLICITLY_CLOSED])
def test_a_context_manager_or_an_explicit_close_is_silent(source):
    findings = PythonAnalyzer().analyze(source).findings
    assert not any("without being closed" in d for d in _describe(findings)), _describe(findings)


# --------------------------------------------------------------- the one gap that is still open
def test_the_one_defect_from_the_trial_still_not_detected_is_recorded():
    """Java unboxing of an `Integer` that may be null throws NullPointerException.

    The trial file had `public int unbox(Integer boxed) { return boxed + 1; }` and no rule fired.
    That is the **only** defect from the three trial files still undetected; everything else the
    trial exposed is fixed above. It is pinned in the negative so the gap stays visible in the suite
    rather than in someone's memory -- when the rule is added this test fails, and the case moves up
    into a positive test.
    """
    known_gap = '''class T {
    int unbox(Integer boxed) {
        return boxed + 1;
    }
}'''
    findings = _describe(JavaAnalyzer().analyze(known_gap).findings)
    assert not any("unbox" in d.lower() for d in findings), (
        "the Java autoboxing/unboxing gap is now covered -- promote this case to a positive test")


def test_a_container_off_by_one_was_already_covered():
    """Recorded because the trial nearly mis-reported it as a gap: the rule exists, it just needs a
    container. `bad_cpp.cpp` used a raw array parameter, which the parameter rule now covers."""
    source = '''int last(std::vector<int>& v) {
    int total = 0;
    for (int i = 0; i <= v.size(); i++) {
        total += v[i];
    }
    return total;
}'''
    findings = _describe(CppAnalyzer().analyze(source).findings)
    assert any("Off-by-one" in d for d in findings), findings
