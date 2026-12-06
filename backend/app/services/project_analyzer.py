"""Safe multi-file (ZIP) project intake and combined analysis.

Security model (all enforced below, not documented only):
* Reject archives larger than the configured byte budget.
* Reject path traversal (`..`), absolute paths, and drive letters.
* Reject symlinks and non-regular entries.
* Reject more than ``max_files`` entries and a compression ratio above ``max_zip_ratio``
  (ZIP-bomb guard).
* Ignore build/VCS/binary artifacts by extension and directory name.
* Never execute, import, or evaluate submitted source; analysis is parse-only.
"""
from __future__ import annotations

import io
import re
import zipfile
from dataclasses import dataclass, field
from pathlib import Path

from app.services.language import EXTENSIONS, detect_language

IGNORED_DIRS = {
    ".git", ".svn", ".hg", "node_modules", "__pycache__", ".venv", "venv", "env",
    "build", "dist", "out", "target", "bin", "obj", ".idea", ".vs", "vendor",
    "coverage", ".mypy_cache", ".pytest_cache", ".gradle", "cmake-build-debug",
}
IGNORED_SUFFIXES = {
    ".class", ".jar", ".o", ".obj", ".so", ".dll", ".dylib", ".exe", ".pyc", ".pyo",
    ".png", ".jpg", ".jpeg", ".gif", ".svg", ".ico", ".pdf", ".zip", ".tar", ".gz",
    ".mp4", ".webm", ".mp3", ".woff", ".woff2", ".ttf", ".db", ".sqlite", ".lock",
}
MAX_ENTRY_BYTES = 2_000_000
MAX_FILES = 400
MAX_ZIP_RATIO = 120  # uncompressed:compressed


class ProjectIntakeError(ValueError):
    """Raised when an archive or file set violates the intake policy."""


@dataclass
class ProjectFile:
    path: str
    language: str
    code: str
    size_bytes: int


@dataclass
class ProjectBundle:
    files: list[ProjectFile] = field(default_factory=list)
    skipped: list[dict] = field(default_factory=list)

    @property
    def languages(self) -> dict[str, int]:
        counts: dict[str, int] = {}
        for item in self.files:
            counts[item.language] = counts.get(item.language, 0) + 1
        return counts


def _is_unsafe_path(name: str) -> bool:
    if not name or name.endswith("/"):
        return True
    normalized = name.replace("\\", "/")
    if normalized.startswith("/") or re.match(r"^[A-Za-z]:", normalized):
        return True
    parts = [part for part in normalized.split("/") if part]
    return any(part == ".." for part in parts)


def _should_skip(name: str) -> bool:
    parts = [part.lower() for part in name.replace("\\", "/").split("/") if part]
    if any(part in IGNORED_DIRS for part in parts[:-1]):
        return True
    suffix = Path(parts[-1]).suffix.lower()
    return suffix in IGNORED_SUFFIXES or suffix not in EXTENSIONS


def extract_zip(content: bytes, max_total_bytes: int = 20_000_000) -> ProjectBundle:
    """Extract supported source files from a ZIP archive without touching the filesystem."""
    if len(content) > max_total_bytes:
        raise ProjectIntakeError(f"Archive exceeds {max_total_bytes} bytes")
    if not zipfile.is_zipfile(io.BytesIO(content)):
        raise ProjectIntakeError("Uploaded file is not a valid ZIP archive")

    bundle = ProjectBundle()
    total_uncompressed = 0
    with zipfile.ZipFile(io.BytesIO(content)) as archive:
        infos = archive.infolist()
        if len(infos) > MAX_FILES:
            raise ProjectIntakeError(f"Archive contains {len(infos)} entries; limit is {MAX_FILES}")
        compressed = max(1, sum(item.compress_size for item in infos))
        uncompressed = sum(item.file_size for item in infos)
        if uncompressed / compressed > MAX_ZIP_RATIO:
            raise ProjectIntakeError(
                f"Suspicious compression ratio {uncompressed / compressed:.0f}:1 "
                f"(limit {MAX_ZIP_RATIO}:1) — possible ZIP bomb")
        for info in infos:
            name = info.filename
            if info.is_dir():
                continue
            if _is_unsafe_path(name):
                bundle.skipped.append({"path": name, "reason": "unsafe path"})
                continue
            # symlinks are stored with the unix file type in the high bits
            if (info.external_attr >> 16) & 0o170000 == 0o120000:
                bundle.skipped.append({"path": name, "reason": "symlink entry rejected"})
                continue
            if _should_skip(name):
                bundle.skipped.append({"path": name, "reason": "unsupported or ignored file type"})
                continue
            if info.file_size > MAX_ENTRY_BYTES:
                bundle.skipped.append({"path": name, "reason": f"entry exceeds {MAX_ENTRY_BYTES} bytes"})
                continue
            total_uncompressed += info.file_size
            if total_uncompressed > max_total_bytes:
                raise ProjectIntakeError(f"Extracted source exceeds {max_total_bytes} bytes")
            try:
                raw = archive.read(info)
            except (RuntimeError, zipfile.BadZipFile) as exc:
                bundle.skipped.append({"path": name, "reason": f"unreadable entry: {type(exc).__name__}"})
                continue
            if b"\x00" in raw[:4096]:
                bundle.skipped.append({"path": name, "reason": "binary content"})
                continue
            try:
                code = raw.decode("utf-8-sig")
            except UnicodeDecodeError:
                bundle.skipped.append({"path": name, "reason": "not UTF-8 text"})
                continue
            language = EXTENSIONS[Path(name).suffix.lower()]
            bundle.files.append(ProjectFile(path=name, language=language, code=code, size_bytes=len(raw)))
    if not bundle.files:
        raise ProjectIntakeError("No supported Python, Java, or C++ source files were found in the archive")
    return bundle


def _declared_symbols(code: str, language: str) -> set[str]:
    if language == "python":
        return set(re.findall(r"^\s*(?:def|class)\s+([A-Za-z_]\w*)", code, re.M))
    return set(re.findall(r"\b(?:class|struct|interface|enum)\s+([A-Za-z_]\w*)", code)) | set(
        re.findall(r"\b(?:public|private|protected|static|void|int|bool|String|double|float|char|auto)"
                   r"[\w<>,\s\*\[\]]*?\b([A-Za-z_]\w*)\s*\(", code))


def _imports(code: str, language: str) -> set[str]:
    if language == "python":
        names = set(re.findall(r"^\s*(?:from\s+([\w\.]+)\s+import|import\s+([\w\.]+))", code, re.M))
        return {first or second for first, second in names if (first or second)}
    if language == "java":
        return set(re.findall(r"^\s*import\s+(?:static\s+)?([\w\.]+);", code, re.M))
    return set(re.findall(r'#include\s*[<"]([^>"]+)[>"]', code))


def build_dependency_map(bundle: ProjectBundle) -> dict:
    """Group files into modules and record genuine cross-file references."""
    declared: dict[str, list[str]] = {}
    for item in bundle.files:
        for symbol in _declared_symbols(item.code, item.language):
            declared.setdefault(symbol, []).append(item.path)

    edges = []
    for item in bundle.files:
        module_stem = Path(item.path).stem
        for imported in _imports(item.code, item.language):
            target = imported.split(".")[-1].strip()
            for candidate in bundle.files:
                if candidate.path == item.path:
                    continue
                if Path(candidate.path).stem == target or candidate.path.replace("\\", "/").endswith(f"{target}.h"):
                    edges.append({"from": item.path, "to": candidate.path,
                                  "kind": "import", "symbol": imported})
        # same-language symbol usage
        for symbol, owners in declared.items():
            if item.path in owners or len(symbol) < 4:
                continue
            if item.language != next((f.language for f in bundle.files if f.path in owners), item.language):
                continue
            if re.search(rf"\b{re.escape(symbol)}\b", item.code):
                for owner in owners:
                    edges.append({"from": item.path, "to": owner, "kind": "symbol", "symbol": symbol})

    seen, unique = set(), []
    for edge in edges:
        key = (edge["from"], edge["to"], edge["kind"], edge["symbol"])
        if key in seen:
            continue
        seen.add(key)
        unique.append(edge)

    modules: dict[str, list[str]] = {}
    for edge in unique:
        key = edge["to"] if Path(edge["to"]).suffix.lower() in EXTENSIONS else edge["from"]
        modules.setdefault(Path(key).parent.as_posix() or ".", []).append(edge["from"])
        modules.setdefault(Path(key).parent.as_posix() or ".", []).append(edge["to"])
    modules = {name: sorted(set(files)) for name, files in modules.items() if files}
    return {"edges": unique[:400], "modules": modules, "declared_symbols": {
        symbol: sorted(set(owners)) for symbol, owners in list(declared.items())[:300]}}


def analyze_project(bundle: ProjectBundle, per_file_limit: int = 60) -> dict:
    """Run the hybrid engine over every file; pair each finding with its file path."""
    from app.services.hybrid_engine import HybridDetectionEngine

    engine = HybridDetectionEngine()
    files_report, results = [], []
    totals = {"files": len(bundle.files), "findings": 0, "by_severity": {}, "by_category": {}}
    for item in bundle.files[:per_file_limit]:
        report = engine.analyze(item.code, item.language, filename=Path(item.path).name, include_ai=True)
        for finding in report["findings"]:
            finding["file"] = item.path
            totals["findings"] += 1
            totals["by_severity"][finding["severity"]] = totals["by_severity"].get(finding["severity"], 0) + 1
            totals["by_category"][finding["category"]] = totals["by_category"].get(finding["category"], 0) + 1
        files_report.append({
            "path": item.path, "language": item.language, "size_bytes": item.size_bytes,
            "lines": item.code.count("\n") + 1, "findings": len(report["findings"]),
            "tools": report.get("tools", []), "ai": report.get("ai"),
        })
        results.append({"path": item.path, "language": item.language, "report": report})
    totals["skipped"] = bundle.skipped[:40]
    totals["skipped_count"] = len(bundle.skipped)
    totals["files_analyzed"] = len(files_report)
    totals["truncated"] = len(bundle.files) > per_file_limit
    return {"totals": totals, "files": files_report, "results": results,
            "dependency_map": build_dependency_map(bundle), "languages": bundle.languages}
