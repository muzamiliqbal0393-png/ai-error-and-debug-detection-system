"""End-to-end: the round-11 rules must reach the HTTP surface with their patches attached.

The analyzer tests prove a rule fires. They do not prove the API serialises the finding, or that the
deterministic patch survives the trip through the service layer - and the project's whole claim is
"a student pastes code into the UI and gets a fixed file back". These tests drive the real FastAPI
app, so a change that breaks the pipeline fails here rather than in a browser.
"""
from __future__ import annotations


def _analyze(client, language: str, code: str) -> dict:
    response = client.post("/api/analyze", json={"code": code, "language": language, "include_ai": False})
    assert response.status_code == 201, response.text
    return response.json()


def test_python_rule_reaches_the_api_with_a_patch(client):
    body = _analyze(client, "python", 'def read_age():\n    text = input("Age: ")\n    return int(text)\n')
    findings = body["findings"]
    assert any("unvalidated input()" in item["description"] for item in findings)
    patched = [item for item in findings if item.get("corrected_code")]
    assert patched, "the API returned a finding with no patch"
    assert "except ValueError" in patched[0]["corrected_code"]


def test_javascript_rule_reaches_the_api_with_a_patch(client):
    body = _analyze(client, "javascript",
                    "function t(a) {\n  for (let i = 0; i <= a.length; i++) {\n    a[i]\n  }\n}\n")
    findings = body["findings"]
    assert any("Loop bound" in item["description"] for item in findings)
    patched = [item for item in findings if item.get("corrected_code")]
    assert patched and "i < a.length" in patched[0]["corrected_code"]


def test_java_rule_reaches_the_api_with_a_patch(client):
    body = _analyze(client, "java",
                    "public class A {\n    public int f(int[] v) {\n        return v[v.length];\n    }\n}\n")
    findings = body["findings"]
    assert any("equal to the array length" in item["description"] for item in findings)
    patched = [item for item in findings if item.get("corrected_code")]
    assert patched and "v.length - 1" in patched[0]["corrected_code"]


def test_cpp_rule_reaches_the_api_with_a_patch(client):
    body = _analyze(client, "cpp",
                    "void p(int values[3]) {\n    for (int i = 0; i <= 3; i++) {\n        values[i];\n    }\n}\n")
    findings = body["findings"]
    assert any("Off-by-one" in item["description"] for item in findings)
    patched = [item for item in findings if item.get("corrected_code")]
    assert patched and "i < 3" in patched[0]["corrected_code"]


def test_clean_code_produces_no_findings_over_the_api(client):
    body = _analyze(client, "python", "def add(a, b):\n    return a + b\n")
    assert body["findings"] == []


def test_every_language_round_trips_a_patch_that_still_parses(client):
    """The patch the API hands back must be syntactically valid in its own language."""
    from app.services import deterministic_fixes

    sources = {
        "python": 'def read_age():\n    text = input("Age: ")\n    return int(text)\n',
        "javascript": "function t(a) {\n  for (let i = 0; i <= a.length; i++) {\n    a[i]\n  }\n}\n",
        "java": "public class A {\n    public int f(int[] v) {\n        return v[v.length];\n    }\n}\n",
        "cpp": "void p(int values[3]) {\n    for (int i = 0; i <= 3; i++) {\n        values[i];\n    }\n}\n",
    }
    for language, source in sources.items():
        body = _analyze(client, language, source)
        patched = [item for item in body["findings"] if item.get("corrected_code")]
        assert patched, f"{language}: no patch returned over the API"
        ok, message = deterministic_fixes.verify_patch(patched[0]["corrected_code"], language)
        assert ok, f"{language}: API returned a patch that does not parse/compile - {message}"
