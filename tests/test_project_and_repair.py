"""Security and behaviour tests for ZIP project intake and the bounded repair loop."""
import io
import zipfile

import pytest

from app.services.project_analyzer import (
    ProjectIntakeError,
    analyze_project,
    build_dependency_map,
    extract_zip,
)
from app.services.repair_loop import run_repair_loop

CLEAN_PY = "def add(a, b):\n    return a + b\n"
BUGGY_PY = (
    "def average(nums):\n"
    "    return sum(nums) / len(nums)\n"
    "\n"
    "password = \"hardcoded-demo-secret\"\n"
    "print(average([]))\n"
)
UTIL_PY = "def helper(value):\n    return value * 2\n"


def make_zip(entries: dict[str, str | bytes]) -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        for name, content in entries.items():
            archive.writestr(name, content)
    return buffer.getvalue()


def test_zip_extracts_supported_sources_and_skips_noise():
    content = make_zip({
        "src/app.py": BUGGY_PY,
        "src/Main.java": "public class Main { public static void main(String[] a) {} }",
        "src/engine.cpp": "#include <iostream>\nint main() { return 0; }\n",
        "README.md": "# docs",
        "node_modules/pkg/index.js": "module.exports = 1",
        "build/app.class": b"\xca\xfe\xba\xbe",
    })
    bundle = extract_zip(content)
    paths = sorted(item.path for item in bundle.files)
    assert paths == ["src/Main.java", "src/app.py", "src/engine.cpp"]
    assert bundle.languages == {"python": 1, "java": 1, "cpp": 1}
    reasons = {item["path"] for item in bundle.skipped}
    assert "README.md" in reasons and "build/app.class" in reasons


def test_zip_rejects_path_traversal():
    content = make_zip({"../../etc/evil.py": CLEAN_PY, "src/ok.py": CLEAN_PY})
    bundle = extract_zip(content)
    assert [item.path for item in bundle.files] == ["src/ok.py"]
    assert any("unsafe path" in item["reason"] for item in bundle.skipped)


def test_zip_rejects_absolute_and_drive_paths():
    content = make_zip({"/etc/passwd.py": CLEAN_PY, "C:/windows/evil.py": CLEAN_PY, "safe.py": CLEAN_PY})
    bundle = extract_zip(content)
    assert [item.path for item in bundle.files] == ["safe.py"]


def test_zip_bomb_ratio_is_rejected():
    payload = "a = 1\n" * 400_000  # highly compressible
    content = make_zip({"huge.py": payload})
    with pytest.raises(ProjectIntakeError) as exc:
        extract_zip(content)
    assert "ZIP bomb" in str(exc.value) or "compression ratio" in str(exc.value)


def test_zip_without_supported_sources_is_rejected():
    content = make_zip({"notes.txt": "hello", "image.png": b"\x89PNG"})
    with pytest.raises(ProjectIntakeError):
        extract_zip(content)


def test_not_a_zip_is_rejected():
    with pytest.raises(ProjectIntakeError):
        extract_zip(b"this is not a zip archive")


def test_dependency_map_finds_imports_and_symbols():
    content = make_zip({
        "src/main.py": "from src.util import helper\n\ndef run():\n    return helper(2)\n",
        "src/util.py": UTIL_PY,
        "src/other.py": CLEAN_PY,
    })
    bundle = extract_zip(content)
    dependency_map = build_dependency_map(bundle)
    pairs = {(edge["from"], edge["to"]) for edge in dependency_map["edges"]}
    assert ("src/main.py", "src/util.py") in pairs
    assert "helper" in dependency_map["declared_symbols"]


def test_project_analysis_reports_findings_per_file():
    content = make_zip({"src/app.py": BUGGY_PY, "src/util.py": UTIL_PY})
    result = analyze_project(extract_zip(content))
    assert result["totals"]["files"] == 2
    assert result["totals"]["findings"] >= 2
    assert result["totals"]["by_category"].get("security", 0) >= 1
    for finding_file in result["files"]:
        assert finding_file["path"].startswith("src/")


def test_repair_loop_resolves_a_deterministic_security_finding():
    result = run_repair_loop(BUGGY_PY, "python", "average.py", max_iterations=2)
    assert result["status"] == "completed"
    assert result["initial_findings"] >= 2
    # every reported resolution is backed by a re-analysis iteration
    for iteration in result["iterations"]:
        assert iteration["applied"] is True
        assert isinstance(iteration["resolved"], bool)
    assert result["final_findings"] <= result["initial_findings"]


def test_repair_loop_never_claims_more_resolutions_than_iterations():
    result = run_repair_loop(BUGGY_PY, "python", "average.py", max_iterations=1)
    assert len(result["iterations"]) <= 1
    assert result["resolved_findings"] <= len(result["iterations"])


def test_repair_loop_on_clean_code_changes_nothing():
    result = run_repair_loop(CLEAN_PY, "python", "clean.py", max_iterations=2)
    assert result["iterations"] == []
    assert result["code"] == CLEAN_PY
    assert result["changed"] is False
