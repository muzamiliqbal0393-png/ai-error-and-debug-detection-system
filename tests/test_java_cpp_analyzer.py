from app.services.hybrid_engine import HybridDetectionEngine

engine = HybridDetectionEngine()


def test_java_null_array_and_logic_findings():
    source = """class Demo {
  void run() {
    String name = null;
    System.out.println(name.length());
    int[] values = new int[2];
    values[2] = 7;
    for (int i = 0; i <= values.length; i++) { System.out.println(i); }
  }
}
"""
    report = engine.analyze(source, "java", include_ai=False)
    assert any(item["category"] == "runtime" and item["line"] == 4 and "NullPointer" in item["description"] for item in report["findings"])
    assert any(item["line"] == 6 and "Array index" in item["description"] for item in report["findings"])
    loop = next(item for item in report["findings"] if item["line"] == 7 and item["category"] == "logic")
    assert "< values.length" in loop["corrected_code"]


def test_java_sql_injection():
    source = 'class Q { void q(Statement s, String id) { s.executeQuery("SELECT * FROM users WHERE id=" + id); } }'
    report = engine.analyze(source, "java", include_ai=False)
    finding = next(item for item in report["findings"] if item["category"] == "security")
    assert finding["metadata"]["cwe"] == "CWE-89"


def test_cpp_buffer_memory_and_out_of_bounds():
    source = """#include <cstdio>
void run() {
  char data[4];
  gets(data);
  data[8] = 1;
  int* value = new int(4);
}
"""
    report = engine.analyze(source, "cpp", include_ai=False)
    assert not any(item["line"] == 3 and "Out-of-bounds" in item["description"] for item in report["findings"]), "Declaration size is not an access"
    assert any(item["line"] == 4 and item["category"] == "security" for item in report["findings"])
    assert any(item["line"] == 5 and "Out-of-bounds" in item["description"] for item in report["findings"])
    assert any(item["line"] == 6 and "memory leak" in item["description"] for item in report["findings"])


def test_cpp_dangling_pointer():
    source = "int* f() { int local = 4; return &local; }\n"
    report = engine.analyze(source, "cpp", include_ai=False)
    assert any("dangling" in item["reason"] or "local variable" in item["description"] for item in report["findings"])


def test_cpp_compiler_syntax_diagnostic_when_available():
    report = engine.analyze("int main() { int value = ; }\n", "cpp", include_ai=False)
    compiler = next(tool for tool in report["tools"] if tool["name"] == "Clang/GCC syntax-only")
    if compiler["available"]:
        assert any(item["category"] == "syntax" and item["line"] == 1 for item in report["findings"])


def test_javac_lane_reports_real_compiler_errors():
    from app.analyzers.java_analyzer import JavaAnalyzer

    broken = "public class Demo {\n    public static void main(String[] a) {\n        System.out.println(x)\n    }\n}"
    result = JavaAnalyzer().analyze(broken)
    compiler = next((tool for tool in result.tools if tool["name"] == "javac"), None)
    assert compiler is not None, "javac lane must always be reported"
    if not compiler.get("available"):
        return  # JDK absent: the tool status says so instead of inventing findings
    assert compiler["status"] == "completed_with_errors"
    assert any(finding.source == "javac" for finding in result.findings)


def test_cpp_runtime_patterns_are_detected():
    from app.analyzers.cpp_analyzer import CppAnalyzer

    cases = {
        "null dereference": ("int main(){\n  int* p = NULL;\n  return *p;\n}", "null pointer"),
        "division by zero": ("int main(){\n  int d = 0;\n  return 100 / d;\n}", "Division by zero"),
        "use after free": ("int main(){\n  int* p = new int(5);\n  delete p;\n  return *p;\n}", "Use after free"),
    }
    for label, (source, expected) in cases.items():
        findings = CppAnalyzer().analyze(source).findings
        assert any(expected.lower() in item.description.lower() for item in findings), f"missed {label}"


def test_clean_cpp_has_no_runtime_false_positives():
    from app.analyzers.cpp_analyzer import CppAnalyzer

    source = "int main(){\n  int a = 5;\n  int b = 2;\n  return a / b;\n}"
    assert CppAnalyzer().analyze(source).findings == []
