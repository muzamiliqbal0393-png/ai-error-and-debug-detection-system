"""Regression tests for 3-language security, syntax/runtime/logic detection, and trained ML models."""
from __future__ import annotations

import json
import os
from pathlib import Path

import pytest

from app.analyzers.cpp_analyzer import CppAnalyzer
from app.analyzers.java_analyzer import JavaAnalyzer
from app.analyzers.python_analyzer import PythonAnalyzer
from app.services.ai_runtime import ModelRuntime
from app.services.deterministic_fixes import deterministic_fix, verify_patch
from app.services.hybrid_engine import HybridDetectionEngine

ROOT = Path(__file__).resolve().parents[1]


def test_python_security_and_three_error_types():
    analyzer = PythonAnalyzer()
    assert any(f.category == "syntax" for f in analyzer.analyze("def broken(x)\n    return x\n").findings)
    assert any(f.category == "runtime" for f in analyzer.analyze("def f(a):\n    return a / 0\n").findings)
    assert any(f.category == "logic" for f in analyzer.analyze("def f(x, items=[]):\n    items.append(x)\n    return items\n").findings)
    sec = analyzer.analyze("import pickle\ndef load(b):\n    return pickle.loads(b)\n").findings
    assert any(f.category == "security" for f in sec)


def test_java_security_deserialization_xxe_cipher_and_zero_div():
    analyzer = JavaAnalyzer()
    div_zero = analyzer.analyze("public class A {\n  int f(int x) {\n    return x / 0;\n  }\n}\n").findings
    assert any(f.category == "runtime" and "Division by zero" in f.description for f in div_zero)

    deser = analyzer.analyze(
        "import java.io.*;\npublic class L {\n  Object read(InputStream is) throws Exception {\n"
        "    return new ObjectInputStream(is).readObject();\n  }\n}\n"
    ).findings
    assert any(f.category == "security" and f.metadata.get("cwe") == "CWE-502" for f in deser)

    xxe = analyzer.analyze(
        "import javax.xml.parsers.*;\npublic class X {\n  void parse() throws Exception {\n"
        "    DocumentBuilderFactory.newInstance().newDocumentBuilder();\n  }\n}\n"
    ).findings
    assert any(f.category == "security" and f.metadata.get("cwe") == "CWE-611" for f in xxe)

    sqli = analyzer.analyze(
        'import java.sql.*;\npublic class Q {\n  void q(Statement st, String id) throws Exception {\n'
        '    st.executeQuery("SELECT * FROM u WHERE id=" + id);\n  }\n}\n'
    ).findings
    assert any(f.category == "security" and f.metadata.get("cwe") == "CWE-89" for f in sqli)
    assert not any("NullPointerException on 'st'" in f.description for f in sqli)


def test_cpp_structure_syntax_and_security_rules():
    analyzer = CppAnalyzer()
    unclosed = analyzer.analyze("int main() {\n    int x = 1;\n").findings
    assert any(f.category == "syntax" for f in unclosed)

    memcpy_sec = analyzer.analyze(
        "#include <cstring>\nvoid f(const char* s, int n) {\n    char b[8];\n    memcpy(b, s, n);\n}\n"
    ).findings
    assert any(f.category == "security" and f.metadata.get("cwe") == "CWE-120" for f in memcpy_sec)

    popen_sec = analyzer.analyze(
        '#include <cstdio>\nFILE* run(const char* cmd) {\n    return popen(cmd, "r");\n}\n'
    ).findings
    assert any(f.category == "security" and f.metadata.get("cwe") == "CWE-78" for f in popen_sec)


def test_verify_patch_works_with_treesitter_fallback_for_java_and_cpp():
    ok_java, _ = verify_patch("public class Ok {\n  public int f() { return 1; }\n}\n", "java")
    ok_cpp, _ = verify_patch("int main() { return 0; }\n", "cpp")
    bad_java, _ = verify_patch("public class Bad {\n  public int f() {\n", "java")
    assert ok_java is True
    assert ok_cpp is True
    assert bad_java is False


def test_trained_3lang_models_exist_load_and_predict_across_languages():
    sec_pkl = ROOT / "ml" / "checkpoints" / "security-3lang-tfidf.pkl"
    sec_meta = ROOT / "ml" / "checkpoints" / "security-3lang-tfidf.json"
    def_pkl = ROOT / "ml" / "checkpoints" / "defect-3lang-tfidf.pkl"
    def_meta = ROOT / "ml" / "checkpoints" / "defect-3lang-tfidf.json"

    assert sec_pkl.is_file() and sec_meta.is_file()
    assert def_pkl.is_file() and def_meta.is_file()

    sec_info = json.loads(sec_meta.read_text(encoding="utf-8"))
    assert sec_info["metrics"]["heldout_split"]["accuracy"] >= 0.85

    def_info = json.loads(def_meta.read_text(encoding="utf-8"))
    assert def_info["metrics"]["heldout_split"]["accuracy"] >= 0.80

    rt = ModelRuntime()
    py_sec = rt.security_3lang_predict("import pickle\ndef f(b):\n    return pickle.loads(b)\n", "python")
    jv_sec = rt.security_3lang_predict(
        'import java.sql.*;\nclass Q { void f(Statement s, String id) throws Exception { s.executeQuery("SELECT * FROM u WHERE id=" + id); } }\n',
        "java",
    )
    cc_sec = rt.security_3lang_predict("#include <cstdio>\nvoid f() { char b[16]; gets(b); }\n", "cpp")
    assert py_sec and py_sec["label"] == "security"
    assert jv_sec and jv_sec["label"] == "security"
    assert cc_sec and cc_sec["label"] == "security"

    preds = rt.defect_3lang_predict([
        "def add(a, b):\n    return a + b\n",
        "def broken(a)\n    return a\n",
    ])
    assert preds and len(preds) == 2
    assert preds[0]["label"] == "no_error"
    assert preds[1]["label"] == "syntax"


def test_hybrid_engine_integrates_security_and_defect_models_when_ai_enabled(monkeypatch):
    from app.core.config import get_settings

    monkeypatch.setenv("DEBUG_AI_ENABLED", "true")
    get_settings.cache_clear()
    try:
        engine = HybridDetectionEngine()
        report = engine.analyze(
            "import subprocess\ndef run(cmd):\n    return subprocess.call(cmd, shell=True)\n",
            language="python",
            include_ai=True,
        )
        assert report["security_classification"] is not None
        assert report["security_classification"]["label"] == "security"
        assert report["ai_classification"] is not None
        assert report["ai_classification"]["label"] == "security"
        assert any(f["category"] == "security" for f in report["findings"])
    finally:
        get_settings.cache_clear()


def test_presentation_slide_detection_and_fix_examples(monkeypatch):
    from app.core.config import get_settings

    monkeypatch.setenv("DEBUG_AI_ENABLED", "true")
    get_settings.cache_clear()
    try:
        engine = HybridDetectionEngine()

        py_avg = engine.analyze("def average(nums):\n    return sum(nums) / len(nums)\n", "python", include_ai=True)
        assert any(f["category"] == "runtime" and f.get("corrected_code") and "if not nums:" in f["corrected_code"] for f in py_avg["findings"])

        py_gcd = engine.analyze("def gcd(a, b):\n    if b == 0:\n        return a\n    return gcd(a % b, b)\n", "python", include_ai=True)
        assert any(f["category"] == "logic" for f in py_gcd["findings"])

        py_even = engine.analyze("def is_even(n):\n    return n % 2 == 1\n", "python", include_ai=True)
        assert any(f["category"] == "logic" for f in py_even["findings"])

        jv_null = engine.analyze(
            "class Main {\n    void check(String s) {\n        if (s.length() > 0) {\n            System.out.println(s);\n        }\n    }\n}\n",
            "java",
            include_ai=True,
        )
        assert any(f["category"] == "runtime" and f.get("corrected_code") and "s != null" in f["corrected_code"] for f in jv_null["findings"])

        cc_heap = engine.analyze("void f() {\n    int* p = new int[5];\n    p[5] = 10;\n}\n", "cpp", include_ai=True)
        assert any("Out-of-bounds" in f["description"] and f.get("corrected_code") and "p[4] = 10" in f["corrected_code"] for f in cc_heap["findings"])

        cc_malloc = engine.analyze(
            "#include <cstdlib>\nvoid use(char *p);\nint f(int n) {\n    char *p = (char *)malloc(n);\n    use(p);\n    return 0;\n}\n",
            "cpp",
            include_ai=True,
        )
        assert any("Unchecked malloc()" in f["description"] and f.get("corrected_code") and "p == nullptr" in f["corrected_code"] for f in cc_malloc["findings"])

        cc_memcpy = engine.analyze(
            "#include <cstring>\nvoid f(char *dst, const char *src, int n) {\n    memcpy(dst, src, n);\n}\n",
            "cpp",
            include_ai=True,
        )
        assert cc_memcpy["security_classification"] is not None
        assert cc_memcpy["security_classification"]["label"] == "security"
        assert any(f["category"] == "security" and f.get("corrected_code") and "sizeof(dst)" in f["corrected_code"] for f in cc_memcpy["findings"])

        py_syn = engine.analyze("def broken(x)\n    return x + 1\n", "python", include_ai=True)
        assert any(f["category"] == "syntax" and f.get("corrected_code") and "def broken(x):" in f["corrected_code"] for f in py_syn["findings"])

        assert any(f["category"] == "logic" and f.get("corrected_code") and "gcd(b, a % b)" in f["corrected_code"] for f in py_gcd["findings"])
        assert any(f["category"] == "logic" and f.get("corrected_code") and "n % 2 == 0" in f["corrected_code"] for f in py_even["findings"])

        jv_sqli = engine.analyze(
            'import java.sql.*;\nclass Q {\n    void f(Statement s, String id) throws Exception {\n        s.executeQuery("SELECT * FROM u WHERE id=" + id);\n    }\n}\n',
            "java",
            include_ai=True,
        )
        assert any(f["category"] == "security" and f.get("corrected_code") and "PreparedStatement" in f["corrected_code"] for f in jv_sqli["findings"])
    finally:
        get_settings.cache_clear()


def test_deployment_configs_cors_and_colab_notebook_ready():
    from app.main import app

    render_yaml = ROOT / "render.yaml"
    vercel_json = ROOT / "vercel.json"
    reqs = (ROOT / "requirements.txt").read_text(encoding="utf-8")
    nb_path = ROOT / "ml" / "notebooks" / "DebugMind_Colab_Complete.ipynb"

    assert render_yaml.is_file()
    render_text = render_yaml.read_text(encoding="utf-8")
    assert "/api/health" in render_text
    assert "uvicorn app.main:app" in render_text
    assert vercel_json.is_file()
    assert "scikit-learn" in reqs

    nb = json.loads(nb_path.read_text(encoding="utf-8"))
    assert nb.get("nbformat") == 4
    assert len(nb.get("cells", [])) >= 6

    cors = [m for m in app.user_middleware if "CORSMiddleware" in str(m.cls)]
    assert cors, "CORSMiddleware missing"
    assert "Authorization" in cors[0].kwargs.get("allow_headers", [])
    assert cors[0].kwargs.get("allow_origin_regex")

    from app.database.session import normalize_database_url
    assert normalize_database_url("postgres://u:p@h/db") == "postgresql+psycopg://u:p@h/db"
    assert normalize_database_url("postgresql://u:p@h/db") == "postgresql+psycopg://u:p@h/db"
    assert normalize_database_url("sqlite:///a.db") == "sqlite:///a.db"


def test_enterprise_java_and_chained_python_sql_improvements():
    engine = HybridDetectionEngine()
    java_sample = (
        "import java.io.*;\n"
        "import java.net.*;\n"
        "import java.text.SimpleDateFormat;\n"
        "import java.util.*;\n"
        "class OrderSvc {\n"
        "    void f(String endpointUrl, List<String> items, String tok) throws Exception {\n"
        "        try {\n"
        "            URL u = new URL(endpointUrl);\n"
        "            u.openConnection();\n"
        "        } catch (IOException e) { e.printStackTrace(); }\n"
        "        double rate = 20 / 100;\n"
        "        String d = new SimpleDateFormat(\"YYYY-MM-dd\").format(new Date());\n"
        "        String re = \"^([a-zA-Z0-9]+)*@x$\";\n"
        "        \"abc\".matches(re);\n"
        "        for (String s : items) {\n"
        "            if (s == tok) { items.remove(s); }\n"
        "        }\n"
        "    }\n"
        "}\n"
    )
    rep = engine.analyze(java_sample, "java", include_ai=False)
    descs = [f["description"] for f in rep["findings"]]
    assert not any("Possible NullPointerException on 'e'" in d for d in descs)
    assert any("SSRF" in d for d in descs)
    assert any("ReDoS" in d for d in descs)
    assert any("YYYY" in d for d in descs)
    assert any("Integer division" in d for d in descs)
    assert any("ConcurrentModificationException" in d for d in descs)
    assert any("String" in d and f.get("corrected_code") for f, d in zip(rep["findings"], descs))

    py_sqli = "def q(conn, u):\n    return conn.execute(\"SELECT id FROM users WHERE u = '\" + u + \"'\").fetchall()\n"
    py_rep = engine.analyze(py_sqli, "python", include_ai=False)
    assert any(f["category"] == "security" and f.get("corrected_code") and '?", (u,)' in f["corrected_code"] for f in py_rep["findings"])
