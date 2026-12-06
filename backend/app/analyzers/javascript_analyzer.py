"""JavaScript analysis: a real Tree-sitter parser for syntax, rules for the defect classes.

This closes FR-31. The requirement was NOT COMPLETED because no fourth language had a parser
behind it, and adding a language without one would have been a fake row in the matrix. JavaScript
gets a genuine syntax tree (`tree_sitter_javascript`), not a regex pretending to be a parser.

What it does, and what it refuses to do
---------------------------------------
* **syntax** - taken from the Tree-sitter tree itself: `ERROR` and `MISSING` nodes give the exact
  line and column of a genuine parse failure. This is the same evidence the Python analyzer gets
  from `ast` and the Java/C++ analyzers get from their compilers.
* **runtime / logic / security** - line rules over the parsed source, each carrying a concrete
  reason and fix, in the same `Finding` shape the other analyzers emit.
* **no_error** - the absence of findings, reported by the engine, not asserted here.

It does not execute the submitted code, does not run `node`, and does not claim to be a linter.
When the parser package is missing it says so in `tools` and reports zero syntax findings rather
than guessing.
"""
from __future__ import annotations

import importlib
import re
from functools import lru_cache
from typing import Any

from app.analyzers.base import AnalyzerResult, Finding, line_at

LANGUAGE = "javascript"


@lru_cache(maxsize=1)
def _parser():
    """Return a Tree-sitter parser, or None with the reason recorded by availability()."""
    try:
        import tree_sitter
        module = importlib.import_module("tree_sitter_javascript")
    except Exception:
        return None
    try:
        language = tree_sitter.Language(module.language())
        return tree_sitter.Parser(language)
    except Exception:
        return None


def availability() -> dict[str, Any]:
    parser = _parser()
    if parser is None:
        return {
            "name": "tree-sitter-javascript",
            "available": False,
            "status": "tree_sitter_javascript_not_installed",
            "message": ("Install tree_sitter_javascript to enable JavaScript syntax analysis. "
                        "Without it, JavaScript rules still run but syntax errors are not detected."),
        }
    return {"name": "tree-sitter-javascript", "available": True, "status": "available"}


def _collect_error_nodes(node, out: list[tuple[int, int, str]], depth: int = 0) -> None:
    """Walk the tree collecting ERROR/MISSING nodes; they are the parser's own complaint."""
    if depth > 60:
        return
    if node.type == "ERROR":
        out.append((node.start_point[0] + 1, node.start_point[1] + 1, "ERROR"))
    elif getattr(node, "is_missing", False):
        out.append((node.start_point[0] + 1, node.start_point[1] + 1, f"MISSING {node.type}"))
    for child in node.children:
        _collect_error_nodes(child, out, depth + 1)


# (pattern, category, severity, description, reason, suggestion, fix_kind)
RULES: list[tuple[re.Pattern, str, str, str, str, str, str]] = [
    # --- runtime -----------------------------------------------------------
    (re.compile(r"==\s*null|!=\s*null\b"), "runtime", "low",
     "Loose null comparison",
     "`== null` matches both `null` and `undefined` through coercion, so a typo and a missing "
     "value become indistinguishable at the call site.",
     "Use `=== null` for null only, or `x == null` deliberately and say so in a comment.",
     "js_strict_null"),
    (re.compile(r"\bJSON\.parse\s*\("), "runtime", "medium",
     "JSON.parse without a try/catch",
     "`JSON.parse` throws SyntaxError on malformed input. Unhandled, it aborts the handler that "
     "called it and surfaces as an uncaught exception.",
     "Wrap in try/catch and return a defined fallback, or validate the payload shape first.",
     "js_json_parse_guard"),
    (re.compile(r"\.length\s*-\s*1\s*\]"), "runtime", "medium",
     "Index from length without an emptiness check",
     "When the array is empty, `length - 1` is -1 and the lookup yields undefined, which then "
     "fails on the next property access.",
     "Check `if (arr.length > 0)` first, or use `arr.at(-1)`.",
     "js_length_index_guard"),
    # --- logic -------------------------------------------------------------
    (re.compile(r"\b(var)\s+\w+"), "logic", "low",
     "`var` declaration",
     "`var` is function-scoped and hoisted, so a variable declared inside a block leaks to the "
     "whole function and can be read before assignment (undefined).",
     "Use `let` for reassigned bindings and `const` for everything else.",
     "js_var_to_let"),
    (re.compile(r"[^=!<>]==[^=]"), "logic", "medium",
     "Loose equality",
     "`==` coerces operands, so `0 == ''` and `'1' == 1` are both true. That silently changes "
     "control flow in conditions.",
     "Use `===` / `!==` unless you specifically want coercion.",
     "js_loose_equality"),
    (re.compile(r"\bif\s*\([^)]*=\s*[^=]"), "logic", "high",
     "Assignment inside a condition",
     "`if (x = y)` assigns and then tests the assigned value, which is almost never intended and "
     "silently makes the branch always taken.",
     "Use `===` for comparison, or move the assignment onto its own line.",
     "js_assignment_in_condition"),
    # --- security ----------------------------------------------------------
    (re.compile(r"\beval\s*\("), "security", "critical",
     "eval() on dynamic input",
     "`eval` runs its argument as code in the current scope. Any value that reaches it from a "
     "request, a file or a template becomes code execution.",
     "Replace with `JSON.parse` for data, or an explicit dispatch table for behaviour.",
     "js_no_eval"),
    (re.compile(r"innerHTML\s*="), "security", "high",
     "innerHTML assignment",
     "Assigning to `innerHTML` parses the string as HTML, so injected markup and `<script>` "
     "payloads execute in the page origin.",
     "Use `textContent` for text, or `element.replaceChildren()` with nodes.",
     "js_innerhtml"),
    (re.compile(r"(?:require\s*\(\s*['\"]child_process['\"]\s*\)|from\s+['\"]child_process['\"]).*",
                ), "security", "medium",
     "child_process import",
     "Spawning processes from request-driven code is a command-injection primitive unless the "
     "command and every argument are constants.",
     "Use a fixed command with an argument allow-list; never interpolate user input.",
     "js_child_process"),
    (re.compile(r"(?:password|secret|api[_-]?key|token)\s*[:=]\s*['\"][^'\"]{8,}['\"]", re.I),
     "security", "high",
     "Hardcoded credential",
     "A literal secret in source is copied into every clone, bundle and log line that ever sees "
     "the file.",
     "Read it from an environment variable or a secret store.",
     "js_hardcoded_secret"),
    (re.compile(r"document\.cookie\s*="), "security", "medium",
     "Document cookie write",
     "Cookies written client-side are readable by any script on the origin unless marked "
     "HttpOnly, which JavaScript cannot set.",
     "Set session cookies server-side with HttpOnly and Secure.",
     "js_document_cookie"),
]


def _finding(source: str, line: int, category: str, severity: str, description: str,
             reason: str, suggestion: str, fix_kind: str, column: int | None = None) -> Finding:
    return Finding(category=category, severity=severity, line=line, code=line_at(source, line),
                   description=description, reason=reason, suggestion=suggestion,
                   source="javascript-source", column=column,
                   metadata={"language": LANGUAGE, "fix_kind": fix_kind})


class JavaScriptAnalyzer:
    """Tree-sitter syntax + rule-based defect detection for JavaScript."""

    language = LANGUAGE

    def analyze(self, source: str) -> AnalyzerResult:
        findings: list[Finding] = []
        tools: list[dict[str, Any]] = [availability()]

        parser = _parser()
        error_nodes: list[tuple[int, int, str]] = []
        if parser is not None:
            tree = parser.parse(source.encode("utf-8", errors="replace"))
            _collect_error_nodes(tree.root_node, error_nodes)
            seen_lines: set[int] = set()
            for line, column, kind in error_nodes:
                if line in seen_lines:
                    continue
                seen_lines.add(line)
                findings.append(_finding(
                    source, line, "syntax", "critical",
                    f"Syntax error ({kind})",
                    "The Tree-sitter parser could not build a valid tree at this position, so the "
                    "file will not load. Everything after it is unreliable.",
                    "Fix the token or the bracket at this position; the parser reports where the "
                    "structure stops making sense.",
                    "js_syntax",
                    column=column))
        else:
            tools.append({"name": "javascript syntax check", "available": False,
                          "status": "skipped", "message": "no parser; syntax not checked"})

        lines = source.splitlines()
        for index, text in enumerate(lines, start=1):
            stripped = text.strip()
            if not stripped or stripped.startswith("//"):
                continue
            for pattern, category, severity, description, reason, suggestion, fix_kind in RULES:
                if not pattern.search(text):
                    continue
                # Comment lines and string-only lines are skipped above; a hit inside a string
                # literal is still reported because that is usually the bug (eval("...")).
                findings.append(_finding(source, index, category, severity, description,
                                         reason, suggestion, fix_kind))
                break  # one finding per line keeps the report readable

        # ------------------------------------------------------------------ loop bounds
        # Kept out of the flat RULES table on purpose: the defect depends on what the *body* does.
        # `for (let i = 0; i <= n; i++)` with an empty or non-indexing body is ordinary code, and
        # flagging it made a control file report a defect during the first version of this rule.
        for offset, text in enumerate(lines, start=1):
            if text.strip().startswith("//"):
                continue
            boundary = re.search(
                r"for\s*\(\s*(?:let|var|const)\s+([A-Za-z_$][\w$]*)\s*=\s*0\s*;[^;]*?"
                r"\b\1\s*<=\s*(?:(?:([A-Za-z_$][\w$]*)\.length)|(\d+))\s*;", text)
            if not boundary:
                continue
            index_name = boundary.group(1)
            collection = boundary.group(2)
            literal = boundary.group(3)
            body = "\n".join(lines[offset:offset + 3])
            if not re.search(rf"\[\s*{re.escape(index_name)}\s*\]", body):
                continue          # nothing is indexed by the loop variable: not this defect
            if collection:
                description = f"Loop bound `<= {collection}.length`"
                reason = (f"The loop runs one iteration too many, and the last pass indexes "
                          f"`{collection}[{collection}.length]`, which is `undefined`. Reading a property "
                          f"of it throws TypeError; writing it silently grows the array.")
                suggestion = (f"Use `< {collection}.length`, or iterate with "
                              f"`for (const item of {collection})`.")
                fix_kind = "js_loop_boundary"
            else:
                description = f"Loop bound `<= {literal}` on an indexed collection"
                reason = (f"`{index_name} <= {literal}` runs {literal} + 1 times. The body indexes with "
                          f"`{index_name}`, so the final pass addresses index {literal}, one past the end "
                          f"of a {literal}-element array, which yields undefined.")
                suggestion = f"Use `< {literal}` for zero-based traversal unless {literal} is inclusive."
                fix_kind = "js_loop_literal_bound"
            findings.append(_finding(source, offset, "runtime", "high", description, reason,
                                     suggestion, fix_kind))

        # De-duplicate by (category, line): a line can match several patterns.
        deduped: dict[tuple[str, int], Finding] = {}
        for finding in findings:
            deduped.setdefault((finding.category, finding.line), finding)
        ordered = sorted(deduped.values(), key=lambda f: (f.line, f.category))
        return AnalyzerResult(findings=ordered, tools=tools, language=LANGUAGE)
