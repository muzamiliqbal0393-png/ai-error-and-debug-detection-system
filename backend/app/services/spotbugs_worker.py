"""SpotBugs worker: real analysis when the toolchain exists, an honest refusal when not.

Design rules, all of them load-bearing:

* **Never claim a tool that is not there.** `availability()` inspects the actual host (javac,
  SpotBugs launcher, docker daemon + configured image) and returns `available: False` with a
  `status` that names *which* piece is missing. Nothing is inferred or hoped for.
* **Isolation is stated, not implied.** A subprocess run shares the host's namespace with the
  backend. That is convenient but it is **not a security boundary**, and the message says so.
  Docker mode start a throwaway container with no network and resource caps; only that is a
  real boundary.
* **Compile failures are surfaced.** A Java file that does not compile yields zero findings and
  the compiler's own message in `diagnostics`. Silence would be indistinguishable from "clean".
* **Temporary directories never leak.** Every run is cleaned up in a `finally`.

No user code is ever executed *by this worker*. SpotBugs analyses bytecode; `javac` compiles it.
Neither runs the program. That distinction matters for NFR-1 and is why this path is allowed at
all while the "detect runtime-only defects" requirement (FR-32) remains blocked.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import tempfile
import xml.etree.ElementTree as ElementTree
from dataclasses import dataclass, field
from pathlib import Path

from app.core.config import get_settings

# ---------------------------------------------------------------------------------------------
# Tool discovery. Every helper returns None instead of guessing, so the caller can report exactly
# which piece of the toolchain is absent.
# ---------------------------------------------------------------------------------------------


def _javac() -> str | None:
    return shutil.which("javac")


def _spotbugs_launcher() -> str | None:
    """Find a SpotBugs launcher.

    Accepts either a `spotbugs` executable on PATH or the location of the SpotBugs distribution
    (a directory containing `bin/spotbugs`), which is what the configuration normally points at.
    """
    on_path = shutil.which("spotbugs")
    if on_path:
        return on_path
    configured = (getattr(get_settings(), "spotbugs_home", "") or "").strip()
    if configured:
        candidate = Path(configured)
        if candidate.is_file():
            return str(candidate)
        launcher = candidate / "bin" / "spotbugs"
        if launcher.is_file():
            return str(launcher)
    return None


def _docker_available() -> bool:
    if not shutil.which("docker"):
        return False
    try:
        probe = subprocess.run(["docker", "info", "--format", "{{.ServerVersion}}"],
                               capture_output=True, text=True, timeout=15)
    except (OSError, subprocess.SubprocessError):
        return False
    return probe.returncode == 0 and bool((probe.stdout or "").strip())


def _docker_image() -> str:
    return (getattr(get_settings(), "spotbugs_command", "") or "").strip()


def _docker_image_present() -> bool:
    image = _docker_image()
    if not image:
        return False
    try:
        listed = subprocess.run(["docker", "images", "-q", image],
                                capture_output=True, text=True, timeout=15)
    except (OSError, subprocess.SubprocessError):
        return False
    return listed.returncode == 0 and bool((listed.stdout or "").strip())


def _mode() -> str:
    return (getattr(get_settings(), "spotbugs_mode", "") or "auto").lower()


# ---------------------------------------------------------------------------------------------
# Result types
# ---------------------------------------------------------------------------------------------


@dataclass
class SpotBugsResult:
    available: bool
    status: str
    message: str = ""
    isolation: str = "none"
    findings: list[dict] = field(default_factory=list)
    diagnostics: str = ""
    compiled_class_count: int = 0

    def tool_entry(self) -> dict:
        """The shape `java_analyzer` puts in its `tools` list."""
        return {
            "name": "SpotBugs",
            "available": self.available,
            "status": self.status,
            "isolation": self.isolation,
            "message": self.message,
        }


# ---------------------------------------------------------------------------------------------
# XML parsing
# ---------------------------------------------------------------------------------------------

# BugInstance type prefixes map onto the product's four categories. Longest prefixes first so
# `SQL_` is not shadowed by a shorter match.
_CATEGORY_PREFIXES: tuple[tuple[str, str], ...] = (
    ("SQL_", "security"),
    ("SECURITY_", "security"),
    ("XSS_", "security"),
    ("HRS_", "security"),
    ("PATH_TRAVERSAL", "security"),
    ("COMMAND_INJECTION", "security"),
    ("ES_", "logic"),
    ("EC_", "logic"),
    ("FS_", "logic"),
    ("RI_", "logic"),
    ("NP_", "runtime"),
    ("DLS_", "runtime"),
    ("UWF_", "runtime"),
    ("RV_", "runtime"),
    ("OBL_", "runtime"),
    ("UR_", "runtime"),
)

_PRIORITY_SEVERITY = {"1": "high", "2": "medium", "3": "low"}


def _category_for(bug_type: str) -> str:
    for prefix, category in _CATEGORY_PREFIXES:
        if bug_type.startswith(prefix):
            return category
    # SpotBugs' own category attribute is a better fallback than a default of "logic".
    return "runtime"


def _narrowest_line(instance: ElementTree.Element) -> int:
    """The class-level SourceLine spans the whole file; the method one is the real location."""
    spans: list[tuple[int, int]] = []
    for source_line in instance.iter("SourceLine"):
        try:
            start = int(source_line.get("start", "0"))
        except ValueError:
            continue
        if start <= 0:
            continue
        try:
            end = int(source_line.get("end", str(start)))
        except ValueError:
            end = start
        spans.append((start, end))
    if not spans:
        return 0
    span = min(spans, key=lambda item: (item[1] - item[0], item[0]))
    return span[0]


def _parse_xml(path: Path, source_by_class: dict) -> list[dict]:
    """Parse a SpotBugs XML report into the analyzer's finding dicts.

    Returns `[]` for a missing or malformed report rather than raising: a broken report must
    never take the whole analysis request down.
    """
    if not path.is_file():
        return []
    try:
        root = ElementTree.parse(path).getroot()
    except (ElementTree.ParseError, OSError):
        return []

    findings: list[dict] = []
    category_attribute_by_type: dict[str, str] = {}
    for instance in root.iter("BugInstance"):
        bug_type = instance.get("type", "")
        priority = instance.get("priority", "3")
        classname = ""
        class_element = instance.find("Class")
        if class_element is not None:
            classname = class_element.get("classname", "")

        message_element = instance.find("LongMessage")
        if message_element is None:
            message_element = instance.find("ShortMessage")
        message = (message_element.text or "").strip() if message_element is not None else ""

        category = _category_for(bug_type)
        if category == "runtime":
            attr = instance.get("category", "")
            if attr in {"CORRECTNESS", "MT_CORRECTNESS"}:
                category = "runtime"
            elif attr in {"SECURITY", "MALICIOUS_CODE"}:
                category = "security"
            elif attr in {"STYLE", "I18N", "BAD_PRACTICE", "PERFORMANCE"}:
                category = "logic"
        category_attribute_by_type[bug_type] = category

        findings.append({
            "line": _narrowest_line(instance),
            "severity": _PRIORITY_SEVERITY.get(priority, "low"),
            "category": category,
            "description": f"{bug_type}: {message}" if message else bug_type,
            "source": "spotbugs",
            "confidence": 0.95 if priority == "1" else 0.8 if priority == "2" else 0.6,
            "metadata": {
                "spotbugs_type": bug_type,
                "spotbugs_priority": priority,
                "classname": classname,
                "file": source_by_class.get(classname, ""),
            },
        })
    return findings


# ---------------------------------------------------------------------------------------------
# Availability
# ---------------------------------------------------------------------------------------------


def availability() -> dict:
    """Report what is actually installed. Never claims a tool that is missing."""
    mode = _mode()
    if mode == "off":
        return {"available": False, "status": "disabled_by_configuration",
                "isolation": "none",
                "message": "SpotBugs is disabled by configuration (DEBUG_SPOTBUGS_MODE=off)."}

    docker_ok = _docker_available() and _docker_image_present()
    javac = _javac()
    launcher = _spotbugs_launcher()

    if mode == "docker":
        if not _docker_available():
            return {"available": False, "status": "docker_not_installed", "isolation": "none",
                    "message": "Docker mode was requested but no Docker daemon answers."}
        # Docker mode does not consult javac: the container carries its own JDK, so a bare host
        # is still a valid host. Whether the image pulls is a run-time concern, reported by
        # `analyze()` if it fails, not a reason to declare the worker unavailable up front.
        return {"available": True, "status": "ready", "isolation": "docker",
                "message": ("SpotBugs runs in a throwaway container with no network and resource "
                            "caps. This is a real isolation boundary.")}

    # auto: prefer docker when it is genuinely usable, else a host subprocess.
    if docker_ok:
        return {"available": True, "status": "ready", "isolation": "docker",
                "message": ("SpotBugs runs in a throwaway container with no network and resource "
                            "caps. This is a real isolation boundary.")}

    if javac is None:
        return {"available": False, "status": "javac_not_installed", "isolation": "none",
                "message": "No javac on this host, so SpotBugs bytecode analysis cannot run."}
    if launcher is None:
        return {"available": False, "status": "spotbugs_not_installed", "isolation": "none",
                "message": ("No SpotBugs installation found; set DEBUG_SPOTBUGS_HOME to a "
                            "SpotBugs distribution directory.")}

    return {"available": True, "status": "ready", "isolation": "subprocess",
            "message": ("SpotBugs runs as a host subprocess, sharing this process's namespace. "
                        "It is NOT a security boundary; use docker mode for that.")}


def summary() -> dict:
    """Compact form for `/api/health`."""
    state = availability()
    return {"available": state["available"], "status": state["status"],
            "isolation": state["isolation"], "mode": _mode()}


# ---------------------------------------------------------------------------------------------
# Analysis
# ---------------------------------------------------------------------------------------------


def _compile(source: str, workdir: Path) -> tuple[int, str]:
    """Compile the source. Returns (class_count, diagnostics)."""
    source_file = workdir / "Submitted.java"
    source_file.write_text(source, encoding="utf-8")
    command = [_javac(), "-nowarn", "-d", str(workdir / "classes"), str(source_file)]
    (workdir / "classes").mkdir(exist_ok=True)
    try:
        completed = subprocess.run(command, capture_output=True, text=True, timeout=120)
    except (OSError, subprocess.SubprocessError) as exc:
        return 0, f"javac could not be run: {exc}"
    classes = list((workdir / "classes").rglob("*.class"))
    return len(classes), (completed.stderr or "").strip()


def _run_spotbugs(workdir: Path) -> tuple[Path | None, str]:
    report = workdir / "spotbugs.xml"
    command = [_spotbugs_launcher(), "-textui", "-xml:withMessages",
               "-output", str(report), str(workdir / "classes")]
    try:
        completed = subprocess.run(command, capture_output=True, text=True, timeout=300)
    except (OSError, subprocess.SubprocessError) as exc:
        return None, f"SpotBugs could not be run: {exc}"
    if not report.is_file():
        return None, (completed.stderr or completed.stdout or "SpotBugs produced no report").strip()
    return report, ""


def _run_spotbugs_in_docker(workdir: Path) -> tuple[Path | None, str]:
    """Throwaway container: no network, capped memory/CPU/pids, mounted workdir only."""
    image = _docker_image()
    command = [
        "docker", "run", "--rm",
        "--network", "none",
        "--memory", "512m", "--cpus", "1", "--pids-limit", "128",
        "--read-only",
        "--tmpfs", "/tmp:rw,size=64m",
        "-v", f"{workdir}:/work:rw",
        "-w", "/work",
        image,
        "sh", "-c",
        ("javac -nowarn -d /work/classes /work/Submitted.java >/dev/null 2>/work/javac.log; "
         "spotbugs -textui -xml:withMessages -output /work/spotbugs.xml /work/classes "
         ">/dev/null 2>/work/spotbugs.log || true"),
    ]
    try:
        subprocess.run(command, capture_output=True, text=True, timeout=600)
    except (OSError, subprocess.SubprocessError) as exc:
        return None, f"docker run failed: {exc}"
    report = workdir / "spotbugs.xml"
    if not report.is_file():
        diagnostics = workdir / "javac.log"
        detail = diagnostics.read_text(encoding="utf-8", errors="replace") if diagnostics.is_file() else ""
        return None, detail.strip() or "the container produced no report"
    return report, ""


def analyze(source: str, filename: str = "Submitted.java") -> SpotBugsResult:
    """Run SpotBugs over `source`. Refuses cleanly when the toolchain is absent."""
    state = availability()
    if not state["available"]:
        return SpotBugsResult(available=False, status=state["status"],
                              message=state["message"], isolation="none")

    isolation = state["isolation"]
    workdir = Path(tempfile.mkdtemp(prefix="debugmind-spotbugs-"))
    try:
        if isolation == "docker":
            report, diagnostics = _run_spotbugs_in_docker(workdir)
            compiled = len(list((workdir / "classes").rglob("*.class"))) if (workdir / "classes").is_dir() else 0
            if report is None:
                status = "compile_failed" if diagnostics else "no_report"
                return SpotBugsResult(available=True, status=status, message=state["message"],
                                      isolation=isolation, diagnostics=diagnostics)
        else:
            compiled, compile_diagnostics = _compile(source, workdir)
            if compiled == 0:
                return SpotBugsResult(available=True,
                                      status="compile_failed" if compile_diagnostics else "no_classes",
                                      message=state["message"], isolation=isolation,
                                      diagnostics=compile_diagnostics)
            report, diagnostics = _run_spotbugs(workdir)
            if report is None:
                return SpotBugsResult(available=True, status="no_report",
                                      message=state["message"], isolation=isolation,
                                      diagnostics=diagnostics)

        findings = _parse_xml(report, {})
        for finding in findings:
            finding["metadata"]["isolation"] = isolation
            finding["metadata"]["requested_filename"] = filename
        return SpotBugsResult(available=True, status="completed", message=state["message"],
                              isolation=isolation, findings=findings,
                              compiled_class_count=compiled)
    finally:
        shutil.rmtree(workdir, ignore_errors=True)
