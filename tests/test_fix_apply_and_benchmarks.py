"""The fix-apply workflow and the evaluation-benchmarks endpoint.

The security-relevant behaviour is pinned here on purpose: writes are opt-in, an unparseable correction is
refused, a backup is written before the file changes, absolute paths and ``..`` are refused, and a model is
only ever credited for findings it produced.
"""

from __future__ import annotations

import json
import os
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.core.config import get_settings
from app.main import app
from app.services import fix_apply

ORIGINAL = "def average(values):\n    return sum(values) / len(values)\n"
FIXED = "def average(values):\n    return sum(values) / len(values) if values else 0\n"


@pytest.fixture()
def client():
    with TestClient(app) as test_client:
        yield test_client


@pytest.fixture()
def workspace(tmp_path, monkeypatch):
    """A throwaway jail root plus the opt-in switch, so a test never writes to the real workspace."""
    monkeypatch.setenv("DEBUG_FIX_APPLY_ROOT", str(tmp_path))
    monkeypatch.setenv("DEBUG_FIX_APPLY_ENABLED", "true")
    get_settings.cache_clear()
    target = tmp_path / "average.py"
    target.write_text(ORIGINAL, encoding="utf-8")
    yield tmp_path
    monkeypatch.delenv("DEBUG_FIX_APPLY_ROOT", raising=False)
    monkeypatch.delenv("DEBUG_FIX_APPLY_ENABLED", raising=False)
    get_settings.cache_clear()


# --------------------------------------------------------------------------- validation (no writes)

def test_validate_accepts_a_parseable_python_correction(client):
    body = client.post("/api/fixes/validate",
                       json={"corrected_code": FIXED, "language": "python", "original_code": ORIGINAL}).json()
    assert body["status"] == "valid"
    assert body["parses"] is True
    assert body["changed"] is True


def test_validate_rejects_broken_python_and_says_why(client):
    body = client.post("/api/fixes/validate",
                       json={"corrected_code": "def average(values:\n", "language": "python"}).json()
    assert body["status"] == "invalid"
    assert body["parses"] is False
    assert "never closed" in body["reason"] or "invalid syntax" in body["reason"]


def test_validate_flags_an_unchanged_correction(client):
    body = client.post("/api/fixes/validate",
                       json={"corrected_code": ORIGINAL, "language": "python",
                             "original_code": ORIGINAL}).json()
    assert body["status"] == "valid"
    assert body["changed"] is False
    assert any("not a repair" in warning for warning in body["warnings"])


def test_validate_rejects_unbalanced_braces_in_cpp(client):
    """Truncated C++ must be rejected. Which check catches it depends on the host: a real g++
    reports a compile error, and only a host without g++ falls through to the delimiter check.
    Both are correct rejections; asserting one fixed message would make the test lie about
    whichever path the host actually took."""
    import shutil
    body = client.post("/api/fixes/validate",
                       json={"corrected_code": "int main() { return 0;", "language": "cpp"}).json()
    assert body["status"] == "invalid"
    if shutil.which("g++"):
        assert "compile" in body["reason"]
    else:
        assert "unclosed bracket" in body["reason"]


def test_validate_actually_compiles_java_when_javac_is_present(client):
    """A delimiter check is not a compile. When javac exists it must be the thing that decides."""
    import shutil
    if shutil.which("javac") is None:
        import pytest
        pytest.skip("javac is not installed on this host")
    # Balanced braces, valid identifiers, but not legal Java: only a real compiler rejects this.
    body = client.post("/api/fixes/validate",
                       json={"corrected_code": "public class A { int x = ; }",
                             "language": "java"}).json()
    assert body["status"] == "invalid"
    assert "compile" in body["reason"]


def test_validate_actually_compiles_cpp_when_gpp_is_present(client):
    import shutil
    if shutil.which("g++") is None:
        import pytest
        pytest.skip("g++ is not installed on this host")
    body = client.post("/api/fixes/validate",
                       json={"corrected_code": "int main() { return undefined_thing; }",
                             "language": "cpp"}).json()
    assert body["status"] == "invalid"
    assert "compile" in body["reason"]


def test_validate_accepts_valid_java_and_cpp(client):
    import shutil
    if shutil.which("javac") and shutil.which("g++"):
        java = client.post("/api/fixes/validate",
                           json={"corrected_code": "public class A { int x = 1; }",
                                 "language": "java"}).json()
        assert java["status"] == "valid", java
        cpp = client.post("/api/fixes/validate",
                          json={"corrected_code": "int main() { return 0; }",
                                "language": "cpp"}).json()
        assert cpp["status"] == "valid", cpp


# --------------------------------------------------------------------------- apply (writes, opt-in)

def test_apply_is_refused_when_disabled(client):
    os.environ.pop("DEBUG_FIX_APPLY_ENABLED", None)
    get_settings.cache_clear()
    response = client.post("/api/fixes/apply",
                           json={"corrected_code": FIXED, "language": "python", "path": "average.py"})
    assert response.status_code == 403
    assert "disabled" in response.json()["detail"].lower()


def test_apply_writes_the_file_and_keeps_a_backup(workspace):
    target = workspace / "average.py"
    result = fix_apply.apply_fix("average.py", FIXED, "python")

    assert result["status"] == "applied"
    assert target.read_text(encoding="utf-8") == FIXED

    backup = Path(get_settings().project_root) / result["backup"]
    assert backup.is_file(), f"backup missing at {backup}"
    assert backup.read_text(encoding="utf-8") == ORIGINAL, "the backup must hold the pre-change contents"
    manifest = json.loads((backup.parent / "manifest.json").read_text(encoding="utf-8"))
    assert manifest["original_sha256"] == result["original_sha256"]
    assert manifest["corrected_sha256"] == result["corrected_sha256"]


def test_apply_refuses_an_unparseable_correction(workspace):
    with pytest.raises(fix_apply.FixValidationError):
        fix_apply.apply_fix("average.py", "def average(values:\n", "python")
    assert (workspace / "average.py").read_text(encoding="utf-8") == ORIGINAL, "the file must be untouched"


def test_apply_refuses_paths_outside_the_jail(workspace):
    for path in ("/etc/passwd", "../escape.py", "sub/../../escape.py"):
        with pytest.raises(fix_apply.FixValidationError):
            fix_apply.resolve_target(path, "python")


def test_apply_refuses_a_stale_review(workspace):
    """If the file changed after review, the hash check stops the write."""
    with pytest.raises(fix_apply.FixValidationError) as error:
        fix_apply.apply_fix("average.py", FIXED, "python", expected_original_hash="0" * 64)
    assert "hash mismatch" in str(error.value)
    assert (workspace / "average.py").read_text(encoding="utf-8") == ORIGINAL


def test_apply_refuses_a_language_extension_mismatch(workspace):
    with pytest.raises(fix_apply.FixValidationError):
        fix_apply.apply_fix("average.py", "class A {}", "java")


def test_apply_404s_for_a_missing_file(workspace):
    with pytest.raises(FileNotFoundError):
        fix_apply.apply_fix("nope.py", FIXED, "python")


# --------------------------------------------------------------------------- benchmarks

def test_benchmarks_reports_only_artifacts_that_exist(client):
    body = client.get("/api/evaluation/benchmarks").json()
    assert body["status"] in {"evaluated", "not_evaluated"}
    for name, block in body["blocks"].items():
        source = Path(get_settings().project_root) / block["_source"]
        assert source.is_file(), f"{name} claims a source file that does not exist: {source}"
        on_disk = json.loads(source.read_text(encoding="utf-8"))
        # the served block is the file plus provenance, nothing recomputed
        for key, value in on_disk.items():
            assert block[key] == value
    for row in body["summary"]:
        assert row["source"].endswith(".json")
        assert row["run"] in body["blocks"]
    # anything not yet produced is named, not silently filled in
    assert isinstance(body["missing"], list)
