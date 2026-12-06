import subprocess

from app.analyzers.python_analyzer import PythonAnalyzer
from app.services.hybrid_engine import HybridDetectionEngine

engine = HybridDetectionEngine()


def analyze(code):
    return engine.analyze(code, "python", include_ai=False)


def test_indentation_error_has_exact_line():
    report = analyze("def broken():\npass\n")
    assert report["findings"][0]["category"] == "syntax"
    assert report["findings"][0]["line"] == 2
    assert report["findings"][0]["severity"] == "critical"


def test_name_error_from_real_static_tools():
    report = analyze("def demo():\n    return missing_name\n")
    finding = next(item for item in report["findings"] if "missing_name" in item["description"])
    assert finding["category"] == "runtime"
    assert finding["line"] == 2


def test_type_error_and_safe_patch():
    report = analyze('message = "count: " + 3\n')
    finding = next(item for item in report["findings"] if "Incompatible operands" in item["description"])
    assert finding["category"] == "runtime"
    assert finding["line"] == 1
    assert 'str(3)' in finding["corrected_code"]
    assert finding["fix_source"] == "deterministic"


def test_constant_zero_division():
    report = analyze("result = 10 / 0\n")
    assert any(item["category"] == "runtime" and item["line"] == 1 and "zero" in item["description"].lower() for item in report["findings"])


def test_empty_list_division_guard_patch():
    report = analyze("def average(nums):\n    return sum(nums) / len(nums)\n")
    finding = next(item for item in report["findings"] if "empty collection" in item["description"])
    assert finding["line"] == 2
    assert "if not nums:\n        return 0" in finding["corrected_code"]


def test_index_error_has_exact_line():
    report = analyze("values = [10, 20]\nprint(values[4])\n")
    finding = next(item for item in report["findings"] if "index" in item["description"].lower())
    assert finding["category"] == "runtime"
    assert finding["line"] == 2


def test_logical_identity_comparison_deduplicated_and_fixed():
    report = analyze("def check(value):\n    if value is 1:\n        return True\n")
    findings = [item for item in report["findings"] if "line" in item and item["line"] == 2 and item["category"] == "logic"]
    assert len(findings) == 1
    assert "== 1" in findings[0]["corrected_code"]


def test_security_rules_and_metadata():
    """`eval("1 + 1")` is a constant: only runtime text is dynamic execution (CWE-95).

    This test used to assert a CWE-95 finding for the literal case too. That expectation was the
    false positive: `model.eval()` and `eval("1 + 1")` carry no attacker-controlled text, and the
    analyzer now requires the argument to be a real expression. The credential half is unchanged.
    """
    report = analyze('password = "do-not-hardcode"\nvalue = eval(payload)\n')
    security = [item for item in report["findings"] if item["category"] == "security"]
    assert len(security) >= 2
    assert any(item["metadata"].get("cwe") == "CWE-95" for item in report["findings"])
    assert any(item["metadata"].get("cwe") == "CWE-798" for item in report["findings"])


def test_eval_of_a_constant_is_not_dynamic_execution():
    assert [item for item in analyze('value = eval("1 + 1")')["findings"]
            if item["metadata"].get("cwe") == "CWE-95"] == []


def test_no_untrusted_python_execution(tmp_path):
    marker = tmp_path / "should-not-exist"
    code = f'from pathlib import Path\nPath({str(marker)!r}).write_text("executed")\n'
    report = analyze(code)
    assert report["summary"]["untrusted_code_executed"] is False
    assert not marker.exists()


def test_missing_flake8_module_is_not_reported_as_completed(monkeypatch):
    import app.analyzers.python_analyzer as module

    monkeypatch.setattr(module.importlib.util, "find_spec", lambda name: True)
    monkeypatch.setattr(module, "safe_run", lambda *args, **kwargs: subprocess.CompletedProcess(
        args=args[0] if args else [], returncode=1, stdout="", stderr="No module named flake8",
    ))
    tool = PythonAnalyzer()._flake8("print('safe')\n", [])[0]
    assert tool["available"] is False
    assert tool["status"] == "interpreter_unavailable"


def test_sql_injection_is_detected_in_all_string_building_styles():
    from app.analyzers.python_analyzer import PythonAnalyzer

    cases = {
        "percent": 'def f(cur, name):\n    cur.execute("SELECT * FROM u WHERE n = \'%s\'" % name)\n',
        "format": 'def f(cur, name):\n    cur.execute("SELECT * FROM u WHERE n = \'{}\'".format(name))\n',
        "fstring": 'def f(cur, name):\n    cur.execute(f"SELECT * FROM u WHERE n = \'{name}\'")\n',
    }
    for name, source in cases.items():
        findings = [item for item in PythonAnalyzer().analyze(source).findings if "SQL injection" in item.description]
        assert findings, f"SQL injection missed for {name} style"
        assert findings[0].metadata.get("cwe") == "CWE-89"


def test_parameterised_query_is_not_flagged():
    from app.analyzers.python_analyzer import PythonAnalyzer

    source = 'def f(cur, name):\n    cur.execute("SELECT * FROM u WHERE n = %s", (name,))\n'
    assert not [item for item in PythonAnalyzer().analyze(source).findings if "SQL injection" in item.description]
