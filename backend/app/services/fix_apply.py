"""Apply an approved fix to a file on disk — with a backup, a validation gate, and a path jail.

The product never edits code on its own. A developer looks at the original and the corrected version in the
UI, presses apply, and this module does the write. Three rules make that safe:

1. **Validation first.** The corrected source must actually parse before anything is written:
   Python via ``ast.parse``, Java via a real ``javac`` compile, C++ via a real ``g++ -fsyntax-only``.
   Balanced-delimiter checking is kept as a *fallback* for when the toolchain is absent, and when it
   is used the verdict says so (``compiler_verified: false``) — a bracket check is not a compile and
   must not be reported as one. An unparseable "fix" is refused, which also stops the repair
   model's garbage output from ever reaching a file.
2. **A backup always.** The original bytes go to ``reports/fix_backups/<id>/<filename>.<stamp>.bak`` with a
   manifest recording the source path, hash, and who approved it. Restoring is a file copy, not a guess.
3. **A path jail.** Writes are only allowed inside ``DEBUG_FIX_APPLY_ROOT`` (default: the repository's
   ``workspace`` directory). Absolute paths, ``..`` segments, symlinks pointing outside, and paths outside
   the jail are refused. Writing to arbitrary server paths would turn this endpoint into a remote file
   overwrite primitive.

Apply is disabled unless ``DEBUG_FIX_APPLY_ENABLED=true``; the endpoint then reports
``disabled`` and the UI explains why instead of pretending the button worked.
"""

from __future__ import annotations

import ast
import hashlib
import json
import os
from datetime import datetime, timezone
from pathlib import Path
import re
import shutil

from app.core.config import get_settings

BACKUP_DIR = "reports/fix_backups"
LANGUAGE_EXTENSIONS = {"python": {".py"}, "java": {".java"},
                       "cpp": {".cpp", ".cc", ".cxx", ".h", ".hpp", ".c"}}


class FixValidationError(ValueError):
    """The proposed correction is not valid code for its language."""


def _brackets_balanced(source: str) -> tuple[bool, str]:
    pairs = {"(": ")", "{": "}", "[": "]"}
    stack: list[str] = []
    in_string: str | None = None
    escaped = False
    for character in source:
        if in_string:
            if escaped:
                escaped = False
            elif character == "\\":
                escaped = True
            elif character == in_string:
                in_string = None
            continue
        if character in "\"'":
            in_string = character
        elif character in pairs:
            stack.append(pairs[character])
        elif character in pairs.values():
            if not stack or stack.pop() != character:
                return False, "unbalanced brackets"
    if stack:
        return False, f"{len(stack)} unclosed bracket(s)"
    if in_string:
        return False, "unterminated string literal"
    return True, "balanced brackets"


def _compile_check(source: str, language: str, timeout: int = 60) -> tuple[bool, bool, str]:
    """Run the real compiler. Returns (ok, compiler_was_available, detail).

    The second element matters: when javac/g++ is missing we fall back to a delimiter check, and
    the caller has to be able to tell the user which of the two actually happened.
    """
    import subprocess
    import tempfile

    if language == "java":
        match = re.search(r"public\s+(?:final\s+)?(?:abstract\s+)?class\s+(\w+)", source)
        filename = f"{match.group(1) if match else 'Main'}.java"
        launcher = "javac"
        command_for = lambda path, out: ["javac", "-J-Xint", "-J-XX:+UseSerialGC",
                                        "-J-XX:CICompilerCount=1", "-d", str(out), str(path)]
    else:
        filename = "main.cpp"
        launcher = "g++"
        command_for = lambda path, out: ["g++", "-std=c++17", "-fsyntax-only", str(path)]

    if shutil.which(launcher) is None:
        return False, False, f"{launcher} is not installed"

    workdir = Path(tempfile.mkdtemp(prefix="debugmind-validate-"))
    try:
        path = workdir / filename
        path.write_text(source, encoding="utf-8")
        result = subprocess.run(command_for(path, workdir), cwd=workdir, capture_output=True,
                                text=True, timeout=timeout)
        if result.returncode == 0:
            return True, True, f"{launcher} accepted the corrected source"
        lines = (result.stderr or "").strip().splitlines()
        return False, True, (lines[0][:200] if lines else f"{launcher} rejected the source")
    except (subprocess.TimeoutExpired, OSError) as error:
        return False, True, f"{launcher} check failed to run: {error}"
    finally:
        shutil.rmtree(workdir, ignore_errors=True)


def validate_source(source: str, language: str) -> dict:
    """Return a verdict that a human can read, and that gates the write."""
    if not source or not source.strip():
        raise FixValidationError("the corrected source is empty")
    if "\x00" in source:
        raise FixValidationError("the corrected source contains a NUL byte")
    language = (language or "").lower()
    if language == "python":
        try:
            ast.parse(source)
        except SyntaxError as error:
            raise FixValidationError(
                f"corrected Python does not parse: {error.msg} (line {error.lineno})") from error
        return {"language": "python", "parses": True, "compiler_verified": True,
                "detail": "ast.parse accepted the corrected source"}
    if language in {"java", "cpp", "c", "c++"}:
        compiler_language = "java" if language == "java" else "cpp"
        ok, available, detail = _compile_check(source, compiler_language)
        if available:
            if not ok:
                raise FixValidationError(f"corrected {language} does not compile: {detail}")
            return {"language": language, "parses": True, "compiler_verified": True,
                    "detail": detail}
        # No toolchain on this host. A delimiter check is still better than writing anything, but
        # it is not a compile and the verdict must not imply that it was.
        balanced, bracket_detail = _brackets_balanced(source)
        if not balanced:
            raise FixValidationError(f"corrected {language} is not structurally valid: {bracket_detail}")
        return {"language": language, "parses": True, "compiler_verified": False,
                "detail": f"{detail}; fell back to a delimiter check: {bracket_detail}"}
    raise FixValidationError(f"no validator exists for language '{language}'")


def _jail_root() -> Path:
    settings = get_settings()
    configured = os.environ.get("DEBUG_FIX_APPLY_ROOT")
    root = Path(configured).expanduser().resolve() if configured else (settings.project_root / "workspace").resolve()
    root.mkdir(parents=True, exist_ok=True)
    return root


def resolve_target(relative_path: str, language: str) -> Path:
    """Map a user-supplied path to a real file inside the jail, or refuse it."""
    if not relative_path or not relative_path.strip():
        raise FixValidationError("a file path is required")
    candidate = Path(relative_path)
    if candidate.is_absolute():
        raise FixValidationError("absolute paths are not accepted; give a path inside the workspace root")
    if any(part == ".." for part in candidate.parts):
        raise FixValidationError("'..' is not allowed in a path")
    root = _jail_root()
    target = (root / candidate).resolve()
    if root != target and root not in target.parents:
        raise FixValidationError("the path resolves outside the workspace root")
    allowed = LANGUAGE_EXTENSIONS.get((language or "").lower())
    if allowed and target.suffix.lower() not in allowed:
        raise FixValidationError(
            f"'{target.suffix}' does not match language '{language}' (expected {sorted(allowed)})")
    return target


def apply_fix(relative_path: str, corrected_source: str, language: str, *,
              expected_original_hash: str | None = None, approved_by: str | None = None,
              analysis_id: str | None = None) -> dict:
    """Write the correction, keeping a verifiable backup. Returns what actually happened."""
    if not get_settings().fix_apply_enabled and os.environ.get("DEBUG_FIX_APPLY_ENABLED", "").lower() not in {"1", "true", "yes"}:
        raise PermissionError("fix apply is disabled; set DEBUG_FIX_APPLY_ENABLED=true to allow writes")

    verdict = validate_source(corrected_source, language)
    target = resolve_target(relative_path, language)
    if not target.is_file():
        raise FileNotFoundError(f"{relative_path} does not exist inside the workspace root")

    original_bytes = target.read_bytes()
    original_hash = hashlib.sha256(original_bytes).hexdigest()
    if expected_original_hash and expected_original_hash != original_hash:
        raise FixValidationError(
            "the file on disk no longer matches the version you reviewed (hash mismatch); re-read it and "
            "review the change again")

    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
    backup_dir = (get_settings().project_root / BACKUP_DIR / stamp).resolve()
    backup_dir.mkdir(parents=True, exist_ok=True)
    backup_file = backup_dir / f"{target.name}.bak"
    shutil.copy2(target, backup_file)

    new_hash = hashlib.sha256(corrected_source.encode("utf-8")).hexdigest()
    target.write_text(corrected_source, encoding="utf-8", newline="")

    manifest = {
        "applied_at": stamp,
        "file": str(target),
        "relative_path": str(Path(relative_path)),
        "language": language,
        "analysis_id": analysis_id,
        "approved_by": approved_by,
        "original_sha256": original_hash,
        "corrected_sha256": new_hash,
        "backup": str(backup_file),
        "validation": verdict,
        "restore": f"cp {backup_file} {target}",
    }
    (backup_dir / "manifest.json").write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    return {
        "status": "applied",
        "file": str(Path(relative_path)),
        "backup": str(backup_file.relative_to(get_settings().project_root)),
        "original_sha256": original_hash,
        "corrected_sha256": new_hash,
        "validation": verdict,
        "restore_command": manifest["restore"],
    }
