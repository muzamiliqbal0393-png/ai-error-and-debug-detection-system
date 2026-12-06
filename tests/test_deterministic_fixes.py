

# ---------------------------------------------------------------------------------------------
# Regression: the SQL-injection patch used to look fixed and still be unsafe.
#
# Reported from a real paste of a student login script. The old `_py_sql_variable` emitted
# `WHERE username = ''` (the value's quotes were left behind and the variable dropped) and never
# rewrote `cursor.execute(query)`, so the parameters were built and never used. Because the result
# still parsed, `verify=True` reported "parses" and the UI offered it as a fix.
# ---------------------------------------------------------------------------------------------
def test_sql_injection_fix_keeps_every_value_and_passes_the_parameters():
    from app.analyzers.python_analyzer import PythonAnalyzer
    from app.services.deterministic_fixes import deterministic_fix

    source = (
        "import sqlite3\n"
        "conn = sqlite3.connect('users.db')\n"
        "cursor = conn.cursor()\n"
        "username = input('u')\n"
        "password = input('p')\n"
        'query = "SELECT * FROM users WHERE username = \'" + username + "\' AND password = \'" + password + "\'"\n'
        "cursor.execute(query)\n"
        "user = cursor.fetchone()\n"
    )
    findings = [f for f in PythonAnalyzer().analyze(source).findings if f.category == "security"]
    assert findings, "the SQL-injection rule stopped firing"

    out = deterministic_fix(source, "python", findings[0], verify=True)
    assert out is not None, "no fix produced"
    code = out["code"]

    compile(code, "<patched>", "exec")                     # still valid Python
    assert "username = ''" not in code, "the value was replaced by an empty literal"
    assert "%s" in code and code.count("%s") == 2, "expected one placeholder per interpolated value"
    assert "query_params = (username, password)" in code, "values are not collected"
    assert "execute(query, query_params)" in code, "parameters were built but never passed"


def test_sql_fix_handles_a_single_interpolated_value():
    """One value, one placeholder, one tuple element — and still passed to execute()."""
    from app.analyzers.python_analyzer import PythonAnalyzer
    from app.services.deterministic_fixes import deterministic_fix

    source = (
        'query = "SELECT * FROM users WHERE username = \'" + username + "\'"\n'
        "cursor = connect()\n"
        "cursor.execute(query)\n"
    )
    findings = [f for f in PythonAnalyzer().analyze(source).findings if f.category == "security"]
    assert findings, "the rule stopped firing on a single-value statement"

    out = deterministic_fix(source, "python", findings[0], verify=True)
    assert out is not None
    code = out["code"]
    compile(code, "<patched>", "exec")
    assert 'username = \'\'' not in code
    assert code.count("%s") == 1
    assert "query_params = username" in code
    assert "execute(query, query_params)" in code


def test_the_sql_fix_emits_nothing_when_the_consume_site_is_missing():
    """Defensive guard: the helper must refuse rather than emit a patch nothing consumes.

    The analyzer only raises this finding when an `execute()` exists, so this drives the helper
    directly — that is the only way to reach the guard, and the guard is what keeps a future
    refactor from reintroducing a parameters-built-but-unused patch.
    """
    from types import SimpleNamespace
    import app.services.deterministic_fixes as fixes

    lines = ['query = "SELECT * FROM users WHERE username = \'" + username + "\'"\n',
             "print(\"no consume site here\")\n"]
    finding = SimpleNamespace(line=1, metadata={"fix_kind": "py_sql_variable"})
    assert fixes._py_sql_variable("".join(lines), list(lines), finding, "\n") is None
