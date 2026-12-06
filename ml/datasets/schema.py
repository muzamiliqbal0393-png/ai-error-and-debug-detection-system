"""Unified sample construction and transparent deterministic labels."""
import hashlib
import re
from typing import Any

ERROR_TYPES = {"syntax", "runtime", "logic", "security", "no_error"}


def normalize_label(value: Any, default: str = "logic") -> str:
    text = str(value or "").strip().lower().replace("-", "_").replace(" ", "_")
    if text in {"0", "clean", "safe", "benign", "non_vulnerable", "no_error", "none"}:
        return "no_error"
    if "cwe" in text or any(word in text for word in ("vulnerab", "security", "injection", "overflow", "xss")):
        return "security"
    if any(word in text for word in ("syntax", "parse", "indent")):
        return "syntax"
    if any(word in text for word in ("runtime", "exception", "error", "nullpointer", "zerodivision", "indexerror", "typeerror", "nameerror")):
        return "runtime"
    if text in {"1", "bug", "buggy", "defect", "logic", "logical"}:
        return "logic"
    return default if default in ERROR_TYPES else "logic"


def severity_for(error_type: str, text: str = "") -> str:
    """Documented heuristic, not a dataset fact; severity_source records this derivation."""
    content = text.lower()
    if any(word in content for word in ("remote code execution", "cwe-95", "cwe-502", "sql injection", "cwe-89")):
        return "critical"
    if error_type == "security":
        return "high"
    if error_type == "syntax":
        return "high"
    if error_type == "runtime":
        return "medium"
    if error_type == "logic":
        return "medium"
    return "low"


def clean_code(value: Any) -> str:
    if value is None:
        return ""
    text = str(value).replace("\x00", "").replace("\r\n", "\n").replace("\r", "\n")
    return "\n".join(line.rstrip() for line in text.split("\n")).strip()


def content_hash(language: str, buggy: str, fixed: str = "") -> str:
    normalized_buggy = re.sub(r"\s+", " ", buggy).strip()
    normalized_fixed = re.sub(r"\s+", " ", fixed).strip()
    return hashlib.sha256(f"{language}|{normalized_buggy}|{normalized_fixed}".encode()).hexdigest()


def make_record(*, dataset: str, source_id: str, language: str, buggy_code: Any,
                fixed_code: Any = None, error_type: Any = "logic", severity: str | None = None,
                explanation: str = "", label_source: str = "dataset", metadata: dict | None = None):
    buggy = clean_code(buggy_code)
    fixed = clean_code(fixed_code)
    if not buggy:
        return None
    label = normalize_label(error_type)
    raw_language = language.strip().lower()
    normalized_language = "cpp" if raw_language in {"c++", "c/c++"} else {"py": "python"}.get(raw_language, raw_language)
    return {
        "dataset": dataset, "source_id": str(source_id), "language": normalized_language,
        "buggy_code": buggy, "fixed_code": fixed or None, "error_type": label,
        "severity": severity if severity in {"low", "medium", "high", "critical"} else severity_for(label, explanation),
        "severity_source": "dataset" if severity else "deterministic_heuristic",
        "explanation": str(explanation or ""), "label_source": label_source,
        "metadata": metadata or {},
    }
