"""Regression tests written from a dogfooding run: our own analyzers were run over our own repo.

Every test here names a false positive or a crash that was **observed**, with the file it was
observed in. The rule for the whole file: a finding must be reported when the defect is real, and
must stay silent on the safe shape that produced the false positive. Nothing here is hypothetical.

Measured before/after on 106 of our own files (excluding third-party raw corpora):
214 findings with several crash classes -> 40 findings, no crash, every remainder real.
"""
from __future__ import annotations

import io
import uuid
import zipfile

import pytest
from fastapi.testclient import TestClient

from app.analyzers.python_analyzer import PythonAnalyzer


def _findings(source: str):
    return PythonAnalyzer().analyze(source).findings


def _descriptions(source: str) -> list[str]:
    return [finding.description for finding in _findings(source)]


# --------------------------------------------------------------- 1. analyzer must not crash
def test_annotated_module_assignment_does_not_crash_the_analyzer():
    """`AnnAssign` has `.target`, not `.targets`; scanning our own auth.py raised AttributeError."""
    source = "from __future__ import annotations\nLIMITS: dict[str, int] = {}\n"
    assert _findings(source) == []


def test_our_own_module_annotations_are_analyzable():
    """The exact shape that crashed: a module-level annotated mapping, then a function."""
    source = (
        "from __future__ import annotations\n"
        "REGISTRY: dict[str, int] = {}\n"
        "def get(name: str) -> int:\n"
        "    return REGISTRY[name]\n"
    )
    assert isinstance(_findings(source), list)


# --------------------------------------------------------------- 2. eval/exec provenance
def test_model_eval_method_call_is_not_dynamic_code_execution():
    """`model.eval()` (PyTorch) was reported critical three times in ai_runtime.py."""
    source = "import torch\nmodel = torch.nn.Linear(2, 2)\nmodel.eval()\n"
    assert not [d for d in _descriptions(source) if "Dynamic code execution" in d]


def test_eval_of_a_literal_is_not_reported_but_eval_of_input_is():
    assert not [d for d in _descriptions('eval("1 + 1")\n') if "Dynamic code execution" in d]
    assert [d for d in _descriptions("value = input()\neval(value)\n") if "Dynamic code execution" in d]


# --------------------------------------------------------------- 3. credential heuristics
def test_algorithm_label_is_not_a_hard_coded_credential():
    """`PASSWORD_ALGORITHM = "pbkdf2_sha256"` in our own accounts.py was reported high."""
    source = 'PASSWORD_ALGORITHM = "pbkdf2_sha256"\nSECRET_ENV = "DEBUG_JWT_SECRET"\n'
    assert not [d for d in _descriptions(source) if "credential" in d.lower()]


@pytest.mark.parametrize("source", [
    'DB_PASSWORD = "hunter2hunter2"\n',
    'api_key = "ak_live_9f8e7d6c5b4a"\n',
])
def test_a_real_embedded_secret_is_still_reported(source):
    assert [d for d in _descriptions(source) if "credential" in d.lower()]


# --------------------------------------------------------------- 4. dict key provenance
def test_literal_manifest_indexed_by_its_own_key_is_silent():
    """`for name, path in files.items(): path.exists()` in models.py was a KeyError claim."""
    source = 'files = {"a": 1, "b": 2}\nfor name in files:\n    print(files[name])\n'
    assert not [d for d in _descriptions(source) if "Dictionary key" in d]


def test_module_level_manifest_indexed_by_an_environment_key_is_silent():
    source = 'MANIFEST = {"a": 1}\nimport os\ndef f():\n    return MANIFEST[os.environ["K"]]\n'
    assert not [d for d in _descriptions(source) if "Dictionary key" in d]


def test_a_key_from_a_parameter_is_still_reported():
    source = 'MANIFEST = {"a": 1}\ndef f(key):\n    return MANIFEST[key]\n'
    assert [d for d in _descriptions(source) if "Dictionary key" in d]


# --------------------------------------------------------------- 5. guarded shapes
def test_split_result_guarded_by_a_length_check_is_silent():
    """Our flake8 parser reads `parts[3]` right after `if len(parts) != 4: continue`."""
    source = (
        'row = "a|b"\n'
        'parts = row.split("|", 3)\n'
        "if len(parts) != 4:\n"
        "    raise ValueError(row)\n"
        "print(parts[3])\n"
    )
    assert not [d for d in _descriptions(source) if "split()" in d]


def test_unguarded_split_index_is_still_reported():
    source = 'row = "a|b"\nparts = row.split("|", 3)\nprint(parts[3])\n'
    assert [d for d in _descriptions(source) if "split()" in d]


def test_string_method_on_a_literal_split_element_is_silent():
    source = 'parts = "a.b".split(".")\nlabel = parts[0].lower()\n'
    assert not [d for d in _descriptions(source) if "None check" in d]


def test_string_method_on_a_parameter_subscript_is_still_reported():
    source = "def f(parts, i):\n    return parts[i].lower()\n"
    assert [d for d in _descriptions(source) if "None check" in d]


def test_division_guarded_by_a_conditional_expression_is_silent():
    """`round(sum(v)/len(v), 4) if v else 0.0` is our own mean(); it was reported 13 times."""
    source = "def mean(values):\n    return round(sum(values) / len(values), 4) if values else 0.0\n"
    assert not [d for d in _descriptions(source) if "empty collection" in d]


def test_unguarded_division_by_length_is_still_reported():
    source = "def mean(values):\n    return sum(values) / len(values)\n"
    assert [d for d in _descriptions(source) if "empty collection" in d]


def test_explicitly_safe_xml_parser_is_silent():
    source = (
        "import xml.etree.ElementTree as ET\n"
        'parser = ET.XMLParser(resolve_entities=False)\n'
        'tree = ET.parse("report.xml", parser=parser)\n'
    )
    assert not [d for d in _descriptions(source) if "entity expansion" in d]


def test_default_xml_parser_is_still_reported():
    source = 'import xml.etree.ElementTree as ET\ntree = ET.parse("untrusted.xml")\n'
    assert [d for d in _descriptions(source) if "entity expansion" in d]


# --------------------------------------------------------------- 6. index swap
def test_dict_key_shift_is_not_an_index_overwrite():
    """`best["reference"] = best["bias"]` in tune_decision.py was reported as a lost array element."""
    source = 'best = {"a": 1}\nbest["b"] = best["a"]\n'
    assert not [d for d in _descriptions(source) if "overwrites one element" in d]


def test_index_permutation_is_still_reported():
    source = "def f(a):\n    a[0] = a[1]\n"
    assert [d for d in _descriptions(source) if "overwrites one element" in d]


# --------------------------------------------------------------- 7. lint adapters
def test_pylint_inference_warning_is_labelled_as_inference_not_a_defect():
    """A raw `Value 'known' is unsubscriptable` reads as a verdict; it is only an inference gap."""
    source = "def f(index):\n    known = (1, 2)\n    return known[index]\n"
    pylint = [f for f in _findings(source) if f.source == "pylint"]
    for finding in pylint:
        if "could not infer" in finding.description:
            assert finding.confidence <= 0.6
            assert finding.severity != "critical"


# --------------------------------------------------------------- 8. ownership, found by QA
def _zip(files: dict[str, str]) -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        for name, source in files.items():
            archive.writestr(name, source)
    return buffer.getvalue()


@pytest.fixture()
def client():
    from app.core.security import reset_limiter
    from app.main import app

    reset_limiter()
    with TestClient(app) as test_client:
        yield test_client


def _token(client) -> str:
    email = f"dogfood-{uuid.uuid4().hex[:10]}@example.com"
    return client.post("/api/auth/register",
                       json={"email": email, "password": "StrongPass123"}).json()["access_token"]


def test_another_account_cannot_delete_a_project(client):
    """An anonymous DELETE removed an owned project: the route ignored `owner_id`."""
    owner = {"Authorization": f"Bearer {_token(client)}"}
    created = client.post("/api/projects/upload",
                          files={"file": ("qa.zip", _zip({"a.py": "x = 1\n"}), "application/zip")},
                          headers=owner).json()["project"]
    assert client.delete(f"/api/projects/{created['id']}").status_code == 403
    other = {"Authorization": f"Bearer {_token(client)}"}
    assert client.delete(f"/api/projects/{created['id']}", headers=other).status_code == 403
    assert client.delete(f"/api/projects/{created['id']}", headers=owner).status_code == 204


def test_an_anonymous_project_stays_deletable(client):
    created = client.post("/api/projects/upload",
                          files={"file": ("anon.zip", _zip({"a.py": "x = 1\n"}), "application/zip")}
                          ).json()["project"]
    assert client.delete(f"/api/projects/{created['id']}").status_code == 204
