"""SpotBugs worker: real analysis when the toolchain exists, an honest refusal when not.

Two classes of test:

* always run — availability reporting, isolation choice, XML parsing, refusals
* gated       — the real end-to-end run, skipped with a reason when no toolchain is reachable

"Docker counts as a toolchain": in docker mode the container carries its own javac and
SpotBugs, so a host without either can still run the real analysis and the tests must not
skip just because the host is bare.
"""

from __future__ import annotations

import shutil
import xml.etree.ElementTree as ElementTree
from pathlib import Path

import pytest

from app.services import spotbugs_worker
from app.core.config import get_settings


def _docker_ready() -> bool:
    """True when docker mode is configured and a daemon answers."""
    settings = get_settings()
    mode = (getattr(settings, "spotbugs_mode", "") or "auto").lower()
    if mode not in {"docker", "auto"}:
        return False
    if not shutil.which("docker"):
        return False
    import subprocess
    try:
        probe = subprocess.run(["docker", "info", "--format", "{{.ServerVersion}}"],
                               capture_output=True, text=True, timeout=15)
    except (OSError, subprocess.SubprocessError):
        return False
    if probe.returncode != 0 or not probe.stdout.strip():
        return False
    image = (getattr(settings, "spotbugs_command", "") or "").strip()
    if not image:
        return False
    listed = subprocess.run(["docker", "images", "-q", image],
                            capture_output=True, text=True, timeout=15)
    return listed.returncode == 0 and bool(listed.stdout.strip())


JAVAC = shutil.which("javac")
SPOTBUGS = spotbugs_worker._spotbugs_launcher()
HAVE_DOCKER = _docker_ready()
HAVE_TOOLCHAIN = (JAVAC is not None and SPOTBUGS is not None) or HAVE_DOCKER


def _reason() -> str:
    if HAVE_DOCKER:
        return ""
    return "no javac+SpotBugs on the host and no docker image configured"


STRING_EQ_JAVA = """public class Demo {
    public boolean same(String a, String b) {
        return a == b;
    }
}
"""

CLEAN_JAVA = """public class Clean {
    public int add(int a, int b) {
        return a + b;
    }
}
"""


def test_availability_never_claims_a_tool_that_is_missing(monkeypatch):
    """With no javac and no docker the worker must say unavailable with a reason.

    The exact status depends on what was *asked for*: when docker mode is configured
    explicitly the honest answer is `docker_not_installed`, and when nothing was configured
    the honest answer is `spotbugs_not_installed`. Both are refusals; neither may claim a
    tool exists.
    """
    monkeypatch.setattr(spotbugs_worker, "_javac", lambda: None)
    monkeypatch.setattr(spotbugs_worker, "_docker_available", lambda: False)
    monkeypatch.setattr(spotbugs_worker, "_spotbugs_launcher", lambda: None)
    state = spotbugs_worker.availability()
    assert state["available"] is False
    assert state["status"] in {"javac_not_installed", "spotbugs_not_installed",
                               "docker_not_installed"}
    assert state["isolation"] == "none"
    assert state["message"]


def test_configured_off_mode_disables_the_worker(monkeypatch):
    settings = spotbugs_worker.get_settings()
    monkeypatch.setattr(settings, "spotbugs_mode", "off", raising=False)
    state = spotbugs_worker.availability()
    assert state["available"] is False
    assert state["status"] == "disabled_by_configuration"


def test_docker_mode_without_docker_is_reported(monkeypatch):
    settings = spotbugs_worker.get_settings()
    monkeypatch.setattr(settings, "spotbugs_mode", "docker", raising=False)
    monkeypatch.setattr(spotbugs_worker, "_docker_available", lambda: False)
    state = spotbugs_worker.availability()
    assert state["available"] is False
    assert state["status"] == "docker_not_installed"


def test_subprocess_isolation_is_labelled_as_weaker(monkeypatch):
    settings = spotbugs_worker.get_settings()
    monkeypatch.setattr(settings, "spotbugs_mode", "auto", raising=False)
    monkeypatch.setattr(spotbugs_worker, "_javac", lambda: "/usr/bin/javac")
    monkeypatch.setattr(spotbugs_worker, "_docker_available", lambda: False)
    monkeypatch.setattr(spotbugs_worker, "_spotbugs_launcher", lambda: "/opt/spotbugs")
    state = spotbugs_worker.availability()
    assert state["available"] is True
    assert state["isolation"] == "subprocess"
    # The caller must be told this is not a security boundary.
    assert "not a security boundary" in state["message"].lower()


def test_unavailable_worker_returns_no_findings(monkeypatch):
    monkeypatch.setattr(spotbugs_worker, "availability",
                        lambda: {"available": False, "status": "spotbugs_not_installed",
                                 "isolation": "none", "message": "not installed"})
    result = spotbugs_worker.analyze(STRING_EQ_JAVA, "Demo.java")
    assert result.available is False
    assert result.findings == []
    assert result.status == "spotbugs_not_installed"


def test_parse_xml_maps_category_severity_and_precise_line(tmp_path):
    """The class-level SourceLine spans the whole file; the method one is the location."""
    xml = """<?xml version="1.0"?>
<BugCollection>
  <BugInstance type="ES_COMPARING_PARAMETER_STRING_WITH_EQ" priority="1" rank="14">
    <Class classname="Demo">
      <SourceLine classname="Demo" start="1" end="5" sourcepath="Demo.java"/>
    </Class>
    <Method classname="Demo" name="same">
      <SourceLine classname="Demo" start="3" end="3" sourcepath="Demo.java"/>
    </Method>
    <LongMessage>comparing String parameters using ==</LongMessage>
  </BugInstance>
  <BugInstance type="SQL_NONCONSTANT_STRING_PASSED_TO_EXECUTE" priority="2">
    <Method classname="Repo"><SourceLine classname="Repo" start="12" end="12" sourcepath="Repo.java"/></Method>
  </BugInstance>
</BugCollection>"""
    path = tmp_path / "report.xml"
    path.write_text(xml, encoding="utf-8")

    findings = spotbugs_worker._parse_xml(path, {"Demo": "Demo.java"})

    assert len(findings) == 2
    first = findings[0]
    assert first["line"] == 3, "must take the narrowest span, not the class header"
    assert first["severity"] == "high"       # priority 1
    assert first["category"] == "logic"      # ES -> logic
    assert "ES_COMPARING_PARAMETER_STRING_WITH_EQ" in first["description"]
    assert first["source"] == "spotbugs"

    second = findings[1]
    assert second["category"] == "security"  # SQL -> security
    assert second["severity"] == "medium"    # priority 2
    assert second["line"] == 12


def test_parse_xml_survives_a_broken_report(tmp_path):
    path = tmp_path / "broken.xml"
    path.write_text("<BugCollection><BugInstance", encoding="utf-8")
    assert spotbugs_worker._parse_xml(path, {}) == []


def test_parse_xml_missing_file_returns_empty(tmp_path):
    assert spotbugs_worker._parse_xml(tmp_path / "nope.xml", {}) == []


def test_tool_entry_shape_matches_analyzer_contract():
    result = spotbugs_worker.SpotBugsResult(available=False, status="spotbugs_not_installed",
                                            message="not installed")
    entry = result.tool_entry()
    assert entry["name"] == "SpotBugs"
    assert entry["available"] is False
    assert entry["status"] == "spotbugs_not_installed"


@pytest.mark.skipif(not HAVE_TOOLCHAIN, reason=_reason() or "toolchain required")
def test_real_run_finds_a_string_comparison_and_reports_the_right_line():
    result = spotbugs_worker.analyze(STRING_EQ_JAVA, "Demo.java")
    assert result.status == "completed", result.message
    assert result.compiled_class_count >= 1
    patterns = [f["metadata"]["spotbugs_type"] for f in result.findings]
    assert "ES_COMPARING_PARAMETER_STRING_WITH_EQ" in patterns, patterns
    match = next(f for f in result.findings
                 if f["metadata"]["spotbugs_type"] == "ES_COMPARING_PARAMETER_STRING_WITH_EQ")
    assert match["line"] == 3


@pytest.mark.skipif(not HAVE_TOOLCHAIN, reason=_reason() or "toolchain required")
def test_real_run_on_a_broken_file_reports_compile_failure_not_findings():
    result = spotbugs_worker.analyze("public class Bad { void f( { } }", "Bad.java")
    assert result.status in {"compile_failed", "no_classes"}
    assert result.findings == []
    assert result.diagnostics, "the compiler message must be surfaced, not swallowed"


@pytest.mark.skipif(not HAVE_TOOLCHAIN, reason=_reason() or "toolchain required")
def test_worker_cleans_up_its_temporary_directory(monkeypatch):
    import glob

    before = set(glob.glob("/tmp/debugmind-spotbugs-*"))
    spotbugs_worker.analyze(CLEAN_JAVA, "Clean.java")
    after = set(glob.glob("/tmp/debugmind-spotbugs-*"))
    assert after <= before, f"temporary directories leaked: {after - before}"


def test_docker_mode_does_not_require_a_host_jdk(monkeypatch):
    """In docker mode the container carries javac, so a bare host must still be 'available'."""
    settings = spotbugs_worker.get_settings()
    monkeypatch.setattr(settings, "spotbugs_mode", "docker", raising=False)
    monkeypatch.setattr(spotbugs_worker, "_javac", lambda: None)
    monkeypatch.setattr(spotbugs_worker, "_docker_available", lambda: True)
    monkeypatch.setattr(spotbugs_worker, "_spotbugs_launcher", lambda: None)
    state = spotbugs_worker.availability()
    assert state["available"] is True
    assert state["isolation"] == "docker"


@pytest.mark.skipif(not HAVE_DOCKER, reason="no docker image configured for the worker")
def test_docker_isolation_reports_itself_and_finds_a_real_bug():
    """The whole point of the container: real findings, and the caller is told the boundary."""
    result = spotbugs_worker.analyze(STRING_EQ_JAVA, "Demo.java")
    assert result.status == "completed", result.message
    assert result.isolation == "docker"
    assert result.compiled_class_count >= 1
    patterns = [f["metadata"]["spotbugs_type"] for f in result.findings]
    assert "ES_COMPARING_PARAMETER_STRING_WITH_EQ" in patterns, patterns
    assert all(f["metadata"]["isolation"] == "docker" for f in result.findings)
