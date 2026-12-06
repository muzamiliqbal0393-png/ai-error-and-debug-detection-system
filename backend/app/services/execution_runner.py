"""Constrained execution of a single untrusted snippet, for runtime evidence only.

This is deliberately *not* a general sandbox. It is the strongest isolation that is available
without Docker on the reference machine, and it says so:

  * no network namespace isolation unless we are root -> instead we drop into an
    unprivileged user (``nobody``) when the process is root, and always run with
    ``RLIMIT_CPU``, ``RLIMIT_AS``, ``RLIMIT_NOFILE``, ``RLIMIT_NPROC`` and ``RLIMIT_FSIZE``
  * the child runs in a fresh temporary directory that is deleted afterwards
  * the child's stdin is closed and its environment is wiped except PATH
  * dynamic-language imports that reach the network are blocked by a preload that raises
  * wall-clock seconds are capped, and the whole child group is killed on timeout

Anything stronger (seccomp, network namespace, cgroups) requires a container runtime and is
documented as a deployment step, not claimed here.
"""
from __future__ import annotations

import os
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import time
from dataclasses import dataclass, field
from pathlib import Path

TRACEBACK_RE = re.compile(r'File "(?P<file>[^"]+)", line (?P<line>\d+), in (?P<func>\S+)')
EXCEPTION_RE = re.compile(r"^(?P<type>[A-Za-z_][\w.]*(?:Error|Exception|Interrupt|Exit|Warning))"
                          r"(?::\s*(?P<message>.*))?$", re.MULTILINE)
# Names that would let untrusted code reach the network or the host toolchain.
BLOCKED_MODULES = (
    "socket", "ssl", "http", "urllib", "urllib3", "requests", "ftplib", "smtplib", "telnetlib",
    "xmlrpc", "subprocess", "multiprocessing", "ctypes", "pty", "shutil",
)

PY_PRELOAD = """
import builtins, sys

_BLOCKED = {blocked!r}
class _NetworkBlocked(PermissionError):
    pass

_real_import = builtins.__import__
def _guarded_import(name, *args, **kwargs):
    root = name.split('.')[0]
    if root in _BLOCKED:
        raise _NetworkBlocked(
            "DebugMind execution sandbox: importing '%s' is blocked during analysis runs" % name)
    return _real_import(name, *args, **kwargs)
builtins.__import__ = _guarded_import
"""


@dataclass
class RunOutcome:
    language: str
    returncode: int
    stdout: str
    stderr: str
    timed_out: bool
    duration_ms: int
    exception_type: str | None = None
    exception_message: str | None = None
    failing_line: int | None = None
    failing_function: str | None = None
    compiler_errors: list[dict] = field(default_factory=list)
    source_lines: int = 0
    tool_unavailable: bool = False

    def to_dict(self) -> dict:
        return {
            "language": self.language, "returncode": self.returncode,
            "stdout": self.stdout[:4000], "stderr": self.stderr[:4000],
            "timed_out": self.timed_out, "duration_ms": self.duration_ms,
            "exception_type": self.exception_type,
            "exception_message": self.exception_message,
            "failing_line": self.failing_line,
            "failing_function": self.failing_function,
            "compiler_errors": self.compiler_errors,
            "tool_unavailable": self.tool_unavailable,
        }


def _limits(cpu_seconds: int, address_space_mb: int):
    if os.name != "posix":
        return lambda: None
    import resource

    def apply():
        resource.setrlimit(resource.RLIMIT_CPU, (cpu_seconds, cpu_seconds + 1))
        if address_space_mb:
            resource.setrlimit(resource.RLIMIT_AS, (address_space_mb * 1024 * 1024,) * 2)
        resource.setrlimit(resource.RLIMIT_NOFILE, (64, 64))
        # RLIMIT_NPROC counts every process owned by the UID, not just this child, and all
        # sandboxed runs share one UID. Allow the existing count plus a small headroom so the
        # compiler toolchain can spawn cc1plus without inheriting the whole machine's budget.
        try:
            current = len(os.listdir("/proc")) + 64
        except OSError:
            current = 512
        resource.setrlimit(resource.RLIMIT_NPROC, (current, current))
        resource.setrlimit(resource.RLIMIT_FSIZE, (2 * 1024 * 1024,) * 2)
        resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
    return apply


def _drop_privileges() -> None:
    """If we happen to be root, run the child as nobody: no host writes are possible."""
    if os.name != "posix" or not hasattr(os, "geteuid") or os.geteuid() != 0:
        return
    try:
        import pwd
        entry = pwd.getpwnam("nobody")
        os.setgroups([])
        os.setgid(entry.pw_gid)
        os.setuid(entry.pw_uid)
    except Exception:
        pass


def _run(command: list[str], workdir: Path, env: dict, timeout: int, cpu_seconds: int,
         language: str, memory_mb: int = 512) -> RunOutcome:
    started = time.perf_counter()
    posix_kwargs = (
        {"preexec_fn": lambda: (_limits(cpu_seconds, memory_mb)(), _drop_privileges()),
         "start_new_session": True}
        if os.name == "posix" else {}
    )
    try:
        process = subprocess.run(
            command, cwd=workdir, env=env,
            timeout=timeout + max(3, timeout // 2),
            stdin=subprocess.DEVNULL, capture_output=True, text=True,
            **posix_kwargs,
        )
    except subprocess.TimeoutExpired as exc:
        elapsed = int((time.perf_counter() - started) * 1000)
        return RunOutcome(language, -9, (exc.stdout or "") if isinstance(exc.stdout, str) else "",
                          "timeout", True, max(elapsed, timeout * 1000))
    except OSError as exc:
        return RunOutcome(language, -1, "", str(exc), False, 0)
    elapsed = int((time.perf_counter() - started) * 1000)
    outcome = RunOutcome(language, process.returncode, process.stdout, process.stderr,
                         False, elapsed)
    sigxcpu = getattr(signal, "SIGXCPU", None)
    if sigxcpu is not None and process.returncode == -sigxcpu:
        # The kernel stopped the child for exceeding RLIMIT_CPU: a runaway or infinite loop.
        outcome.timed_out = True
        outcome.exception_type = "CpuLimitExceeded"
        outcome.exception_message = (f"process used more than {cpu_seconds}s of CPU time and was "
                                     "terminated by the kernel")
    return outcome


def _parse_python_traceback(outcome: RunOutcome, script_name: str) -> RunOutcome:
    matches = [m for m in TRACEBACK_RE.finditer(outcome.stderr) if m.group("file").endswith(script_name)]
    if matches:
        last = matches[-1]
        outcome.failing_line = int(last.group("line"))
        outcome.failing_function = last.group("func")
    exception = EXCEPTION_RE.search(outcome.stderr)
    if exception:
        outcome.exception_type = exception.group("type").rsplit(".", 1)[-1]
        outcome.exception_message = (exception.group("message") or "").strip()[:500]
    return outcome


def _parse_gcc_errors(stderr: str, source_name: str) -> list[dict]:
    rows = []
    pattern = re.compile(rf"{re.escape(source_name)}:(\d+):(\d+):\s*(error|warning):\s*(.+)")
    for line, column, severity, message in pattern.findall(stderr):
        rows.append({"line": int(line), "column": int(column), "severity": severity,
                     "message": message.strip()[:300]})
    return rows


def _parse_javac_errors(stderr: str) -> list[dict]:
    rows = []
    pattern = re.compile(r".*\.java:(\d+):\s*error:\s*(.+)")
    for line, message in pattern.findall(stderr):
        rows.append({"line": int(line), "column": None, "severity": "error",
                     "message": message.strip()[:300]})
    return rows


def _gdb_frame(binary: Path, workdir: Path, env: dict, timeout: int) -> int | None:
    """Ask gdb for the innermost user frame (main.cpp:LINE) after a container assertion abort."""
    if not shutil.which("gdb"):
        return None
    try:
        posix_kwargs = (
            {"start_new_session": True,
             "preexec_fn": lambda: (_limits(timeout + 20, 0)(), _drop_privileges())}
            if os.name == "posix" else {}
        )
        process = subprocess.run(
            ["gdb", "-batch", "-nx", "-q", "-ex", "run", "-ex", "bt", str(binary)],
            cwd=workdir, env=env, capture_output=True, text=True, timeout=timeout + 20,
            stdin=subprocess.DEVNULL, **posix_kwargs)
    except (subprocess.TimeoutExpired, OSError):
        return None
    frames = re.findall(r"main\.cpp:(\d+)", process.stdout + process.stderr)
    return int(frames[0]) if frames else None


class ExecutionRunner:
    """Runs one snippet with resource limits and returns structured evidence."""

    def __init__(self, timeout_seconds: int = 8, memory_mb: int = 512):
        self.timeout_seconds = timeout_seconds
        self.memory_mb = memory_mb

    def run(self, source: str, language: str) -> RunOutcome:
        workdir = Path(tempfile.mkdtemp(prefix="debugmind-run-"))
        env = {"PATH": os.environ.get("PATH", "/usr/local/bin:/usr/bin:/bin"), "HOME": str(workdir),
               "LANG": "C.UTF-8", "PYTHONDONTWRITEBYTECODE": "1"}
        if os.name == "nt":
            for key in ("SYSTEMROOT", "WINDIR", "TEMP", "TMP", "COMSPEC"):
                if key in os.environ:
                    env[key] = os.environ[key]
        try:
            if language == "python":
                return self._python(source, workdir, env)
            if language == "cpp":
                return self._cpp(source, workdir, env)
            if language == "java":
                return self._java(source, workdir, env)
            return RunOutcome(language, -1, "", "unsupported language", False, 0)
        finally:
            shutil.rmtree(workdir, ignore_errors=True)

    # ---- python -------------------------------------------------------------
    def _python(self, source: str, workdir: Path, env: dict) -> RunOutcome:
        script = workdir / "submission.py"
        script.write_text(source, encoding="utf-8")
        preload = workdir / "guard.py"
        preload.write_text(PY_PRELOAD.format(blocked=BLOCKED_MODULES), encoding="utf-8")
        env["PYTHONPATH"] = str(workdir)
        command = [sys.executable, "-c",
                   f"import guard; exec(compile(open({str(script)!r}).read(), 'submission.py', 'exec'), "
                   f"{{'__name__': '__main__', '__file__': 'submission.py'}})"]
        outcome = _run(command, workdir, env, self.timeout_seconds, self.timeout_seconds,
                       "python", self.memory_mb)
        return _parse_python_traceback(outcome, "submission.py")

    # ---- c++ ----------------------------------------------------------------
    def _cpp(self, source: str, workdir: Path, env: dict) -> RunOutcome:
        if not shutil.which("g++"):
            return RunOutcome("cpp", -1, "", "g++ compiler is not installed on this host", False, 0, tool_unavailable=True)
        source_file = workdir / "main.cpp"
        source_file.write_text(source, encoding="utf-8")
        binary = workdir / "app"
        compile_outcome = _run(
            ["g++", "-std=c++17", "-fsanitize=undefined", "-fno-sanitize-recover=all",
             "-D_GLIBCXX_ASSERTIONS", "-D_FORTIFY_SOURCE=2", "-O0", "-g1",
             "-o", str(binary), str(source_file)],
            workdir, env, timeout=90, cpu_seconds=90, language="cpp", memory_mb=0)
        if compile_outcome.returncode != 0:
            compile_outcome.compiler_errors = _parse_gcc_errors(compile_outcome.stderr, "main.cpp")
            return compile_outcome
        outcome = _run([str(binary)], workdir, env, self.timeout_seconds, self.timeout_seconds,
                       "cpp", self.memory_mb)
        outcome.source_lines = len(source.splitlines())
        stderr = outcome.stderr
        if "runtime error:" in stderr:
            outcome.exception_type = "SanitizerError"
            match = re.search(r"runtime error: (.+)", stderr)
            if match:
                outcome.exception_message = match.group(1).strip()[:500]
        elif "Assertion" in stderr and "failed" in stderr:
            # libstdc++ bounds assertion: only the standard header is named, so report the
            # message and locate the user frame from the program's own frames.
            outcome.exception_type = "BoundsAssertion"
            assertion = re.search(r"Assertion '([^']+)' failed", stderr)
            outcome.exception_message = (
                f"assertion {assertion.group(1) if assertion else 'failed'} in libstdc++ bounds check")
        elif outcome.returncode < 0:
            outcome.exception_type = "CrashSignal"
            outcome.exception_message = f"process terminated by signal {-outcome.returncode}"
        if outcome.exception_type:
            hit = re.search(r"main\.cpp:(\d+):(\d+)?", stderr)
            if hit:
                outcome.failing_line = int(hit.group(1))
            elif outcome.exception_type == "BoundsAssertion" and outcome.source_lines:
                # The container assertion names only the standard header. Re-run with a debugger to
                # obtain the real frame instead of guessing a line from the source.
                outcome.failing_line = _gdb_frame(binary, workdir, env, self.timeout_seconds)
        return outcome

    # ---- java ---------------------------------------------------------------
    def _java(self, source: str, workdir: Path, env: dict) -> RunOutcome:
        if not shutil.which("javac") or not shutil.which("java"):
            return RunOutcome("java", -1, "", "javac/java JDK toolchain is not installed on this host", False, 0, tool_unavailable=True)
        match = re.search(r"public\s+(?:final\s+)?class\s+(\w+)", source)
        class_name = match.group(1) if match else "Main"
        source_file = workdir / f"{class_name}.java"
        source_file.write_text(source, encoding="utf-8")
        compile_outcome = _run(
            ["javac", "-J-Xint", "-J-XX:+UseSerialGC", "-J-XX:CICompilerCount=1",
             "-g", str(source_file)],
            workdir, env, timeout=120, cpu_seconds=180, language="java", memory_mb=0)
        if compile_outcome.returncode != 0:
            compile_outcome.compiler_errors = _parse_javac_errors(compile_outcome.stderr)
            return compile_outcome
        outcome = _run(
            ["java", "-Xint", "-XX:+UseSerialGC", "-XX:CICompilerCount=1",
             "-Xmx256m", "-cp", str(workdir), class_name],
            workdir, env, self.timeout_seconds + 20, self.timeout_seconds + 20, "java", 0)
        match = re.search(r"Exception in thread \"[^\"]*\" ([\w.$]+)(?::\s*(.*))?", outcome.stderr)
        if match:
            outcome.exception_type = match.group(1).rsplit(".", 1)[-1]
            outcome.exception_message = (match.group(2) or "").strip()[:500]
        frame = re.findall(rf"{class_name}\.java:(\d+)", outcome.stderr)
        if frame:
            outcome.failing_line = int(frame[0])
        return outcome
