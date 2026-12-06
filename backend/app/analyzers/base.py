"""Shared analyzer types and safe subprocess helpers."""
from dataclasses import asdict, dataclass, field
from pathlib import Path
import hashlib
import os
import re
import subprocess
import sys
from typing import Any


@dataclass
class Finding:
    category: str
    severity: str
    line: int
    code: str
    description: str
    reason: str
    suggestion: str
    source: str
    column: int | None = None
    end_line: int | None = None
    confidence: float = 1.0
    metadata: dict[str, Any] = field(default_factory=dict)
    fingerprint: str = ""
    id: str = ""
    corrected_code: str | None = None
    fix_source: str | None = None

    def __post_init__(self):
        if not self.fingerprint:
            identity = f"{self.category}|{self.line}|{self.description}|{self.code.strip()}"
            self.fingerprint = hashlib.sha256(identity.encode()).hexdigest()[:24]

    def to_dict(self):
        payload = asdict(self)
        # every finding ships with a beginner-readable block, built from the finding itself
        try:
            from app.services.plain_explanation import explain_for_beginners
            payload["explanation"] = explain_for_beginners(self, self.metadata.get("language", ""))
        except Exception:                                    # never let an explanation break analysis
            payload["explanation"] = None
        return payload


@dataclass
class AnalyzerResult:
    findings: list[Finding]
    tools: list[dict[str, Any]]
    language: str


def line_at(source: str, line: int) -> str:
    lines = source.splitlines()
    return lines[line - 1].strip() if 0 < line <= len(lines) else ""


def runtime_python_path() -> str:
    """Expose the running app's module paths to trusted Python analyzer subprocesses."""
    return os.pathsep.join(dict.fromkeys(path for path in sys.path if path))


# JVM-based tools spin up a runtime and burn CPU during startup, so a tight RLIMIT_CPU kills them
# before they can finish. They get a generous wall-clock budget and no CPU rlimit instead.
JVM_TOOL_NAMES = {"javac", "java", "javaparser", "pmd", "spotbugs"}


def safe_run(command: list[str], *, timeout: int = 12, cwd: str | None = None,
             input_text: str | None = None, python_path: str | None = None,
             cpu_rlimit: bool | None = None) -> subprocess.CompletedProcess:
    """Run an analyzer, never the submitted program. Shells and inherited env are avoided."""
    if cpu_rlimit is None:
        executable = Path(command[0]).name.lower() if command else ""
        cpu_rlimit = executable not in JVM_TOOL_NAMES and not executable.startswith(("java", "pmd", "spotbugs"))
    env = {"PATH": os.environ.get("PATH", ""), "LANG": "C.UTF-8", "PYTHONIOENCODING": "utf-8"}
    if os.name == "nt":
        for key in ("SYSTEMROOT", "WINDIR", "TEMP", "TMP", "COMSPEC"):
            if key in os.environ:
                env[key] = os.environ[key]
    if python_path is not None:
        env["PYTHONPATH"] = python_path
    preexec_fn = None
    if os.name == "posix":
        def limits():
            import resource
            if cpu_rlimit:
                resource.setrlimit(resource.RLIMIT_CPU, (max(1, timeout), max(1, timeout)))
            resource.setrlimit(resource.RLIMIT_FSIZE, (2_000_000, 2_000_000))
            # A JVM needs far more than 64 descriptors; a tight limit makes javac hang.
            nofile = 4096 if not cpu_rlimit else 64
            try:
                resource.setrlimit(resource.RLIMIT_NOFILE, (nofile, nofile))
            except (ValueError, OSError):
                pass
        preexec_fn = limits
    return subprocess.run(
        command, input=input_text, text=True, capture_output=True, timeout=timeout,
        cwd=cwd, env=env, shell=False, preexec_fn=preexec_fn,
    )


def strip_comments_and_strings(source: str) -> str:
    """Keep newlines/columns while blanking comments and literals for structural checks."""
    pattern = re.compile(r'//[^\n]*|/\*.*?\*/|#(?!!)[^\n]*|"(?:\\.|[^"\\])*"|\'(?:\\.|[^\'\\])*\'', re.S)
    return pattern.sub(lambda m: "".join("\n" if c == "\n" else " " for c in m.group(0)), source)
