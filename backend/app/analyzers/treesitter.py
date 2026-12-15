"""Optional Tree-sitter parsing for Java and C++.

Python already has `ast`. This module brings the same kind of structural input to the
other two languages **when the optional packages are installed**, and reports honestly
when they are not.

What it provides:

* `parse(source, language)` -> a `ParseResult` with the syntax tree, an error list taken
  from `ERROR`/`MISSING` nodes, and the structures the analyzers care about
  (functions, loops, conditions, call expressions)
* `availability()` -> per-language status, so the API can say "tree-sitter is not
  installed" instead of pretending a parser ran

Nothing here executes code, and nothing here replaces the existing line rules: the rules
stay authoritative for findings, the tree adds structure where a regex is weakest.
"""

from __future__ import annotations

import importlib
from dataclasses import dataclass, field
from functools import lru_cache
from typing import Any

LANGUAGE_MODULES = {
    "java": ("tree_sitter_java", "language"),
    "cpp": ("tree_sitter_cpp", "language"),
}

# Node types worth surfacing to the analyzers, per language.
STRUCTURE_TYPES = {
    "java": {
        "function": {"method_declaration", "constructor_declaration"},
        "loop": {"for_statement", "enhanced_for_statement", "while_statement", "do_statement"},
        "condition": {"if_statement", "ternary_expression"},
        "call": {"method_invocation", "object_creation_expression"},
        "cast": {"cast_expression"},
    },
    "cpp": {
        "function": {"function_definition"},
        "loop": {"for_statement", "for_range_loop", "while_statement", "do_statement"},
        "condition": {"if_statement", "conditional_expression"},
        "call": {"call_expression"},
        "cast": {"cast_expression"},
    },
}


@dataclass
class SyntaxError_:
    """A parse error with a 1-based line, so it lines up with the analyzers."""
    line: int
    column: int
    node_type: str
    missing: bool

    def as_dict(self) -> dict:
        return {"line": self.line, "column": self.column,
                "node_type": self.node_type, "missing": self.missing}


@dataclass
class ParseResult:
    language: str
    available: bool
    parsed: bool = False
    errors: list[SyntaxError_] = field(default_factory=list)
    structures: dict[str, list[dict]] = field(default_factory=dict)
    reason: str = ""

    def as_dict(self) -> dict:
        return {
            "language": self.language,
            "available": self.available,
            "parsed": self.parsed,
            "errors": [e.as_dict() for e in self.errors],
            "structure_counts": {k: len(v) for k, v in self.structures.items()},
            "reason": self.reason,
        }


@lru_cache(maxsize=4)
def _load(language: str):
    """Return (Language, Parser) or raise. Cached: building a parser is not free."""
    module_name, factory = LANGUAGE_MODULES[language]
    from tree_sitter import Language, Parser

    module = importlib.import_module(module_name)
    pointer = getattr(module, factory)()
    lang = Language(pointer)
    return lang, Parser(lang)


def availability() -> dict[str, dict]:
    """Per-language capability report. Never raises."""
    status: dict[str, dict] = {}
    for language in LANGUAGE_MODULES:
        try:
            import tree_sitter  # noqa: F401
        except Exception:
            status[language] = {"available": False, "status": "tree_sitter_not_installed",
                                "message": "Install tree-sitter to enable parser-backed structure."}
            continue
        try:
            _load(language)
            status[language] = {"available": True, "status": "available"}
        except Exception as exc:  # missing grammar wheel, ABI mismatch, ...
            package = LANGUAGE_MODULES[language][0]
            status[language] = {"available": False, "status": "grammar_not_installed",
                                "message": f"Install {package} to parse {language}: {type(exc).__name__}"}
    return status


def _walk(node) -> Any:
    """Depth-first walk without recursion depth limits."""
    stack = [node]
    while stack:
        current = stack.pop()
        yield current
        for child in reversed(current.children):
            stack.append(child)


def _walk_errors(node) -> list[SyntaxError_]:
    """Pruned depth-first walk visiting only subtrees where tree-sitter marked an error."""
    if not getattr(node, "has_error", True):
        return []
    errors: list[SyntaxError_] = []
    stack = [node]
    while stack:
        current = stack.pop()
        if current.type == "ERROR" or current.is_missing:
            errors.append(SyntaxError_(
                line=current.start_point[0] + 1,
                column=current.start_point[1] + 1,
                node_type=current.type,
                missing=current.is_missing,
            ))
            continue
        if getattr(current, "has_error", True):
            for child in reversed(current.children):
                if getattr(child, "has_error", True):
                    stack.append(child)
    return errors


def parse(source: str, language: str, collect_structures: bool = True) -> ParseResult:
    """Parse source and extract structure. Returns an unavailable result on failure."""
    if language not in LANGUAGE_MODULES:
        return ParseResult(language=language, available=False, reason="unsupported language")

    try:
        _, parser = _load(language)
    except Exception as exc:
        return ParseResult(language=language, available=False,
                           reason=f"parser unavailable: {type(exc).__name__}: {exc}")

    # Tree-sitter wants bytes; a trailing newline keeps line numbers stable.
    payload = source if source.endswith("\n") else source + "\n"
    tree = parser.parse(payload.encode("utf-8"))
    root = tree.root_node

    structures: dict[str, list[dict]] = {name: [] for name in STRUCTURE_TYPES[language]}
    if not collect_structures:
        errors = _walk_errors(root)
        return ParseResult(
            language=language,
            available=True,
            parsed=True,
            errors=errors,
            structures=structures,
            reason="ok",
        )

    errors: list[SyntaxError_] = []
    for node in _walk(root):
        if node.type == "ERROR" or node.is_missing:
            errors.append(SyntaxError_(
                line=node.start_point[0] + 1,
                column=node.start_point[1] + 1,
                node_type=node.type,
                missing=node.is_missing,
            ))
            continue
        for category, types in STRUCTURE_TYPES[language].items():
            if node.type in types:
                text = payload[node.start_byte:node.end_byte]
                structures[category].append({
                    "line": node.start_point[0] + 1,
                    "end_line": node.end_point[0] + 1,
                    "text": text[:300],
                })
                break

    return ParseResult(
        language=language,
        available=True,
        parsed=True,
        errors=errors,
        structures=structures,
        reason="ok",
    )


def syntax_findings(result: ParseResult, source: str = "") -> list[dict]:
    """Turn parse errors into analyzer-shaped findings (category 'syntax')."""
    lines = source.splitlines()
    findings = []
    for error in result.errors:
        code = lines[error.line - 1].strip() if 0 < error.line <= len(lines) else ""
        what = "missing token" if error.missing else "unexpected token"
        findings.append({
            "category": "syntax",
            "severity": "high",
            "line": error.line,
            "column": error.column,
            "code": code,
            f"description": f"{result.language.upper()} parse error: {what}",
            "reason": (f"the tree-sitter parser could not build a valid tree at this position "
                       f"(node '{error.node_type}'), so the file does not parse as {result.language}."),
            "suggestion": "Fix the syntax at this location; later rules may be skipped until the file parses.",
            "source": f"{result.language}-tree-sitter",
            "confidence": 0.9,
            "metadata": {"parser": "tree-sitter", "node_type": error.node_type,
                         "missing": error.missing},
        })
    return findings
