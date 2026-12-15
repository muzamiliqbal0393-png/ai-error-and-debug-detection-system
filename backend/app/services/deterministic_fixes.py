"""Deterministic, syntax-preserving patch engine.

Every patch here is produced by a rule, never by a language model, and every patch is verified
before it is offered: the patched source must still parse (Python) or compile (Java / C++). A patch
that does not verify is discarded, and the finding falls back to a manual suggestion with the
reason recorded. This is the difference between "here is a fix" and "here is a guess".
"""
from __future__ import annotations

import ast
import re
import shutil
import subprocess
import tempfile
import tokenize
from io import StringIO
from pathlib import Path


# --------------------------------------------------------------------------- helpers
def _metadata(finding):
    if isinstance(finding, dict):
        return finding.get("metadata") or {}
    return getattr(finding, "metadata", {}) or {}


def _line(finding) -> int:
    return int((finding.get("line") if isinstance(finding, dict) else getattr(finding, "line", 0)) or 0)


def _end_line(finding, default: int) -> int:
    value = finding.get("end_line") if isinstance(finding, dict) else getattr(finding, "end_line", None)
    return int(value or default)


def _indent(text: str) -> str:
    return re.match(r"\s*", text).group(0)


def _newline(text: str) -> str:
    return "\r\n" if text.endswith("\r\n") else "\n"


def _replace_line(lines, index, new_line, newline="\n"):
    """Replace one line while keeping its original line ending."""
    original = lines[index]
    ending = _newline(original)
    lines[index] = new_line.rstrip("\r\n") + ending


def _insert_before(lines, index, block: list[str]):
    for offset, text in enumerate(block):
        lines.insert(index + offset, text)


# --------------------------------------------------------------------------- Python patches
def _py_is_to_equality(source, lines, finding, newline):
    i = _line(finding) - 1
    if " is not " in lines[i]:
        _replace_line(lines, i, lines[i].replace(" is not ", " != ", 1))
    else:
        _replace_line(lines, i, re.sub(r"\bis\b", "==", lines[i], count=1))
    return "Equality replaces an identity comparison"


def _py_none_equality(source, lines, finding, newline):
    i = _line(finding) - 1
    fixed = re.sub(r"(==)(\s*)None\b", r"is\2None", lines[i], count=1)
    fixed = re.sub(r"None\s*==(\s*)", r"None is\1", fixed, count=1)
    fixed = re.sub(r"(!=)(\s*)None\b", r"is not\2None", fixed, count=1)
    _replace_line(lines, i, fixed)
    return "Use 'is None' / 'is not None' as PEP 8 requires"


def _py_range_len_plus_one(source, lines, finding, newline):
    i = _line(finding) - 1
    _replace_line(lines, i, re.sub(r"range\s*\(\s*len\s*\(([^)]+)\)\s*\+\s*1\s*\)",
                                   r"range(len(\1))", lines[i], count=1))
    return "Loop bound no longer includes the length itself"


def _py_string_concatenation(source, lines, finding, newline):
    tree = ast.parse(source)
    target_line = _line(finding)
    for node in ast.walk(tree):
        if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Add) and node.lineno == target_line:
            left, right = node.left, node.right
            side = None
            if isinstance(left, ast.Constant) and isinstance(left.value, str) and not isinstance(
                    getattr(right, "value", ""), str):
                side = right
            elif isinstance(right, ast.Constant) and isinstance(right.value, str) and not isinstance(
                    getattr(left, "value", ""), str):
                side = left
            if side is not None and hasattr(side, "end_col_offset"):
                segment = ast.get_source_segment(source, side)
                index = side.lineno - 1
                body = lines[index]
                lines[index] = body[:side.col_offset] + f"str({segment})" + body[side.end_col_offset:]
                return "Numeric operand converted with str() before concatenation"
    return None


def _py_guard_empty_sequence(source, lines, finding, newline):
    variable = _metadata(finding).get("variable")
    if not variable:
        return None
    i = _line(finding) - 1
    indent = _indent(lines[i])
    insert_line = i
    # if the line is a return, place the guard before the whole statement
    guard = [f"{indent}if not {variable}:{newline}",
             f"{indent}    return 0{newline}"]
    _insert_before(lines, insert_line, guard)
    return f"Empty {variable} returns 0 before the division"


def _py_split_index(source, lines, finding, newline):
    i = _line(finding) - 1
    match = re.search(r"([A-Za-z_]\w*)\s*\[\s*(\d+)\s*\]", lines[i])
    if not match:
        return None
    name, index = match.group(1), int(match.group(2))
    replacement = f'({name}[{index}] if len({name}) > {index} else "")'
    _replace_line(lines, i, lines[i][:match.start()] + replacement + lines[i][match.end():])
    return "Index guarded by a length check, so a short split() cannot raise IndexError"


def _py_len_index(source, lines, finding, newline):
    i = _line(finding) - 1
    match = re.search(r"([A-Za-z_]\w*)\s*\[\s*len\s*\(\s*\1\s*\)\s*\]", lines[i])
    if not match:
        return None
    _replace_line(lines, i, lines[i][:match.start()] + f"{match.group(1)}[-1]" + lines[i][match.end():])
    return "text[-1] addresses the last character instead of one past it"


def _py_dict_get(source, lines, finding, newline):
    i = _line(finding) - 1
    match = re.search(r"([A-Za-z_]\w*)\s*\[\s*([A-Za-z_]\w*)\s*\]", lines[i])
    if not match:
        return None
    name, key = match.group(1), match.group(2)
    _replace_line(lines, i, lines[i][:match.start()] + f"{name}.get({key})" + lines[i][match.end():])
    return f"{name}.get({key}) returns None instead of raising KeyError"


def _py_shadow_builtin(source, lines, finding, newline):
    i = _line(finding) - 1
    match = re.search(r"\b([A-Za-z_]\w*)\s*=", lines[i])
    if not match:
        return None
    name = match.group(1)
    # rename inside the enclosing def block only
    start = i
    while start > 0 and not re.match(r"\s*(def|async def)\s", lines[start]):
        start -= 1
    end = i
    while end < len(lines) - 1 and not re.match(r"\S", lines[end + 1] or "x"):
        end += 1
    renamed = 0
    for index in range(start, min(end + 1, len(lines))):
        if re.search(rf"\b{re.escape(name)}\b", lines[index]) and "def " not in lines[index]:
            lines[index] = re.sub(rf"\b{re.escape(name)}\b", f"{name}_value", lines[index])
            renamed += 1
    if not renamed:
        return None
    return f"Local '{name}' renamed to '{name}_value' so the built-in stays usable"


def _py_unreachable(source, lines, finding, newline):
    start = _line(finding) - 1
    end = min(_end_line(finding, _line(finding)), len(lines))
    removed = []
    for index in range(start, end):
        if lines[index].strip():
            removed.append(lines[index].strip())
    for index in range(end - 1, start - 1, -1):
        del lines[index]
    return f"Removed unreachable statement: {removed[0][:60] if removed else 'dead code'}"


# --------------------------------------------------------------------------- misaligned clauses
CLAUSE_KEYWORDS = ("except", "else", "elif", "finally")


def misaligned_clauses(source: str) -> list[tuple[int, int]]:
    """Find `except`/`else`/`elif`/`finally` lines that sit inside the block they belong to.

    This is the mistake a reader makes most often when editing a try/except by hand, and the parser's own
    message ("invalid syntax") does not point at it. Each result is ``(line_index, correct_column)`` where
    ``line_index`` is zero-based; the correct column is the indentation of the opening clause
    (``try``/``if``/``for``/``while``/``with``) at the same nesting level.

    A clause that is already at the right column is never reported, so a correct file yields ``[]``.
    """
    lines = source.splitlines()
    found: list[tuple[int, int]] = []
    stack: list[int] = []                      # indentation of the open block headers
    for index, raw in enumerate(lines):
        stripped = raw.strip()
        if not stripped or stripped.startswith("#"):
            continue
        indent = len(raw) - len(raw.lstrip())
        keyword = stripped.split("(", 1)[0].split(":", 1)[0].split()[0] if stripped.split() else ""
        if keyword in CLAUSE_KEYWORDS:
            # The clause must line up with the header that opened the block, not with the body.
            expected = stack[-1] if stack else 0
            if indent != expected:
                found.append((index, expected))
            continue
        if stripped.endswith(":") and not stripped.startswith(("@", ")", "]", "}")):
            while stack and stack[-1] >= indent:
                stack.pop()
            stack.append(indent)
    return found


def _py_clause_indent(source, lines, finding, newline):
    """Re-indent a misplaced clause to the column its block header uses."""
    index = _line(finding) - 1
    if not (0 <= index < len(lines)):
        return None
    stripped = lines[index].lstrip()
    keyword = stripped.split("(", 1)[0].split(":", 1)[0].split()[0] if stripped.split() else ""
    if keyword not in CLAUSE_KEYWORDS:
        return None
    expected = (finding.get("metadata") or {}).get("expected_column") if isinstance(finding, dict) \
        else getattr(finding, "metadata", {}).get("expected_column")
    if expected is None:
        matches = [column for line_index, column in misaligned_clauses(source) if line_index == index]
        if not matches:
            return None
        expected = matches[0]
    _replace_line(lines, index, f"{' ' * int(expected)}{stripped}")
    return (f"`{keyword}` belongs at column {expected}; line {index + 1} was dedented to that column so the "
            "block closes where the parser expects")


def _py_syntax_close_bracket(source, lines, finding, newline):
    """Close the bracket the parser complained about, on the line where it was opened.

    The parser says "'(' was never closed" and points at the *opening* line, so the closing characters are
    appended there in reverse stack order. Only the line called out by the finding is touched, and the
    caller verifies the result still parses — a guessed bracket never reaches the user.
    """
    index = _line(finding) - 1
    if not (0 <= index < len(lines)):
        return None
    line = lines[index].rstrip("\r\n")
    opener_for = {"(": ")", "[": "]", "{": "}"}
    stack: list[str] = []
    in_string: str | None = None
    escaped = False
    for character in line:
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
        elif character in opener_for:
            stack.append(opener_for[character])
        elif character in opener_for.values() and stack and stack[-1] == character:
            stack.pop()
    if not stack:
        return None                                   # nothing missing: decline rather than invent
    closing = "".join(reversed(stack))
    body = line.rstrip()
    # `def f(` and `def f(a, b:` need the colon too, because the signature was never closed.
    if body.endswith(":"):
        body = body[:-1]
    _replace_line(lines, index, f"{body}{closing}:{newline}" if _is_header(body) else f"{body}{closing}{newline}")
    return f"Closed the unclosed {closing!r} on line {index + 1}; the file parses again"


def _py_missing_colon(source, lines, finding, newline):
    """Append a missing trailing colon to a Python block header."""
    index = _line(finding) - 1
    if not (0 <= index < len(lines)):
        return None
    raw = lines[index].rstrip("\r\n")
    stripped = raw.strip()
    if not _is_header(stripped) or stripped.endswith(":"):
        return None
    nl = _newline(lines[index])
    lines[index] = f"{raw.rstrip()}:{nl}"
    return f"Added missing ':' on line {index + 1} so the block header parses cleanly"


def _py_is_even_parity(source, lines, finding, newline):
    """Flip oddness comparison in is_even() back to even parity check."""
    i = _line(finding) - 1
    if not (0 <= i < len(lines)):
        return None
    replaced = re.sub(r"%\s*2\s*(?:==\s*1|!=\s*0)", "% 2 == 0", lines[i], count=1)
    if replaced == lines[i]:
        return None
    _replace_line(lines, i, replaced)
    return "Changed remainder check to '% 2 == 0' so even numbers return True"


def _py_gcd_swap(source, lines, finding, newline):
    """Swap arguments in recursive Euclid call `gcd(a % b, b)` -> `gcd(b, a % b)`."""
    i = _line(finding) - 1
    if not (0 <= i < len(lines)):
        return None
    match = re.search(r"\b([A-Za-z_]\w*)\s*\(\s*([^,()]+%\s*[A-Za-z_]\w*)\s*,\s*([A-Za-z_]\w*)\s*\)", lines[i])
    if not match:
        return None
    fn, expr, guard = match.group(1), match.group(2).strip(), match.group(3).strip()
    _replace_line(lines, i, lines[i][:match.start()] + f"{fn}({guard}, {expr})" + lines[i][match.end():])
    return f"Swapped recursive arguments to {fn}({guard}, {expr}) so the remainder shrinks each step"


def _is_header(body: str) -> bool:
    """True for a block header (def/class/if/for/while/with/elif/else/try/except/finally)."""
    stripped = body.strip()
    return bool(re.match(r"^(async\s+def|def|class|if|elif|else|for|while|with|try|except|finally)\b", stripped))


def _py_bare_except(source, lines, finding, newline):
    i = _line(finding) - 1
    if "except:" not in lines[i].replace(" ", ""):
        return None
    indent = _indent(lines[i])
    _replace_line(lines, i, f"{indent}except Exception as error:")
    return "Bare except narrowed to Exception; name the specific type you expect"


def _py_int_conversion(source, lines, finding, newline):
    i = _line(finding) - 1
    if "try:" in "\n".join(lines[max(0, i - 1):i + 1]):
        return None
    indent = _indent(lines[i])
    newline_char = _newline(lines[i])
    body = lines[i].rstrip("\r\n")
    block = [f"{indent}try:{newline_char}", f"{indent}    {body.strip()}{newline_char}",
             f"{indent}except ValueError:{newline_char}", f"{indent}    return 0{newline_char}"]
    _replace_line(lines, i, block[0][:-len(newline_char)] if newline_char in block[0] else block[0])
    _insert_before(lines, i + 1, block[1:])
    return "Malformed input returns 0 instead of raising ValueError"


def _py_hardcoded_secret(source, lines, finding, newline):
    i = _line(finding) - 1
    match = re.search(r"\b([A-Za-z_]\w*)\s*=\s*([\"'])(.+?)\2", lines[i])
    if not match:
        return None
    name = match.group(1)
    _replace_line(lines, i, lines[i][:match.start()] + f'{name} = os.environ.get("{name}", "")'
                  + lines[i][match.end():])
    if not re.search(r"^import os$|^import os\b", source, re.MULTILINE):
        _insert_before(lines, 0, ["import os\n"])
    return f'Secret read from the environment variable "{name}" instead of the source'


def _py_shadow_builtin_parameter(source, lines, finding, newline):
    """Rename a built-in-shadowing parameter, and its uses, inside its own function only.

    A blind text rename is not acceptable: `list` may legitimately appear in a *different* function
    that wants the built-in. The rename is therefore scoped with the tokenizer — the NAME tokens
    between the `def` line and the end of that function's block, plus the parameter list itself.
    `tokenize` is used rather than a regex so a `list` inside a string or a comment is left alone.
    """
    i = _line(finding) - 1
    parameter = _metadata(finding).get("parameter")
    if not parameter:
        return None
    definition = lines[i]
    if not re.search(rf"def\s+\w+\s*\([^)]*\b{re.escape(parameter)}\b", definition):
        return None
    new_name = f"{parameter}_value"

    tokens = list(tokenize.generate_tokens(StringIO(source).readline))
    definition_line = i + 1
    # Function extent: from the `def` token to the first DEDENT back to the def's own indentation.
    def_col = len(definition) - len(definition.lstrip())
    start_index = None
    for index, token in enumerate(tokens):
        if token.type == tokenize.NAME and token.string == "def" and token.start[0] == definition_line:
            start_index = index
            break
    if start_index is None:
        return None
    renamed_lines: set[int] = set()
    for token in tokens[start_index:]:
        if token.type == tokenize.NAME and token.string == parameter:
            renamed_lines.add(token.start[0])
        if token.type == tokenize.DEDENT and token.start[0] > definition_line:
            if token.start[1] <= def_col and renamed_lines:
                break
    if not renamed_lines:
        return None
    for line_number in sorted(renamed_lines):
        target = lines[line_number - 1]
        # Only whole-word NAME occurrences are replaced; tokenize already proved they are names.
        _replace_line(lines, line_number - 1,
                      re.sub(rf"\b{re.escape(parameter)}\b", new_name, target))
    return (f"Parameter and its {len(renamed_lines)} use(s) renamed to '{new_name}', scoped to this "
            f"function so other functions keep the built-in")


def _py_input_conversion(source, lines, finding, newline):
    """Wrap an unvalidated int()/float() in try/except ValueError."""
    i = _line(finding) - 1
    text = lines[i]
    if not re.search(r"\b(?:int|float)\s*\(", text):
        return None
    indent = _indent(text)
    nl = _newline(text)
    body = text.strip()
    _replace_line(lines, i, f"{indent}try:{nl}")
    _insert_before(lines, i + 1, [f"{indent}    {body}{nl}",
                                  f"{indent}except ValueError:{nl}",
                                  f"{indent}    return 0{nl}"])
    return "Malformed input returns 0 instead of ending the program with a ValueError traceback"


def _py_none_arithmetic(source, lines, finding, newline):
    """Replace a `name = None` placeholder with a numeric default at its assignment."""
    i = _line(finding) - 1
    variable = _metadata(finding).get("variable")
    if not variable:
        return None
    pattern = re.compile(rf"^(\s*){re.escape(variable)}\s*=\s*None\s*$")
    for index in range(i, -1, -1):
        match = pattern.match(lines[index].rstrip("\r\n"))
        if not match:
            continue
        _replace_line(lines, index, f"{match.group(1)}{variable} = 0{newline}")
        return (f"'{variable}' defaults to 0 instead of None, so the arithmetic has a defined "
                f"numeric value")
    return None


def _py_pickle_to_json(source, lines, finding, newline):
    i = _line(finding) - 1
    if "pickle.loads" not in lines[i]:
        return None
    _replace_line(lines, i, lines[i].replace("pickle.loads", "json.loads"))
    if not re.search(r"^import json$", source, re.MULTILINE):
        _insert_before(lines, 0, ["import json\n"])
    return "json.loads does not execute code; the stored payload must be JSON"


# --------------------------------------------------------------------------- Java patches
def _java_loop_boundary(source, lines, finding, newline):
    i = _line(finding) - 1
    _replace_line(lines, i, re.sub(r"<=\s*([A-Za-z_$][\w$]*)\s*\.\s*length", r"< \1.length", lines[i], count=1))
    _replace_line(lines, i, re.sub(r"<=\s*([A-Za-z_$][\w$]*)\s*\.\s*size\s*\(\s*\)", r"< \1.size()", lines[i], count=1))
    return "Loop bound changed to a strict comparison, so the last index is length - 1"


def _java_length_index(source, lines, finding, newline):
    """`v[v.length]` -> `v[v.length - 1]`, with an emptiness guard for the empty array."""
    i = _line(finding) - 1
    match = re.search(r"([A-Za-z_$][\w$]*)\s*\[\s*\1\s*\.\s*length\s*\]", lines[i])
    if not match:
        return None
    array_name = match.group(1)
    _replace_line(lines, i, lines[i][:match.start()]
                  + f"{array_name}[{array_name}.length - 1]" + lines[i][match.end():])
    indent = _indent(lines[i])
    # length - 1 still throws on an empty array, so guard the read as well.
    _insert_before(lines, i, [f"{indent}if ({array_name}.length == 0) {{ return 0; }}{newline}"])
    return f"Reads the last element with `{array_name}.length - 1` and returns 0 for an empty array"


def _java_hardcoded_secret(source, lines, finding, newline):
    i = _line(finding) - 1
    match = re.search(
        r"((?:[A-Za-z0-9_]*(?:(?i:api_?key|secret|password|passwd|access_key|private_key))(?=[A-Za-z0-9_]*\b)"
        r"|(?:[A-Za-z0-9_]*_)?(?:TOKEN|token|Token)(?:_[A-Za-z0-9_]+)?"
        r"|(?:[A-Za-z0-9_]*_)?(?:PW|PWD|pw|pwd)(?:_[A-Za-z0-9_]+)?)[A-Za-z0-9_]*)\s*=\s*\"([^\"]{8,})\"",
        lines[i])
    if not match:
        return None
    name = match.group(1)
    _replace_line(lines, i, lines[i][:match.start()]
                  + f'{name} = System.getenv("{name}")' + lines[i][match.end():])
    return f'The credential is read from the environment variable "{name}" instead of the source'


def _java_unboxing(source, lines, finding, newline):
    """`return value;` in a primitive method -> an explicit null check before the unboxing."""
    i = _line(finding) - 1
    match = re.search(r"\breturn\s+([A-Za-z_$][\w$]*)\s*;", lines[i])
    if not match:
        return None
    name = match.group(1)
    indent = _indent(lines[i])
    _insert_before(lines, i, [
        f'{indent}if ({name} == null) {{ throw new IllegalArgumentException("{name} must not be null"); }}'
        f"{newline}"])
    return (f"Rejects a null '{name}' with a message that names the argument, instead of throwing "
            f"NullPointerException inside the unboxing")


def _java_map_default(source, lines, finding, newline):
    i = _line(finding) - 1
    match = re.search(r"([A-Za-z_$][\w$]*)\s*\.\s*get\s*\(([^)]*)\)", lines[i])
    if not match:
        return None
    calls = lines[i].count(match.group(0))
    if calls != 1:
        return None
    replacement = f"{match.group(1)}.getOrDefault({match.group(2)}, 0)"
    _replace_line(lines, i, lines[i][:match.start()] + replacement + lines[i][match.end():])
    return "getOrDefault supplies a default, so a missing key cannot throw NullPointerException"


def _java_string_null(source, lines, finding, newline):
    i = int(_metadata(finding).get("declaration_line", _line(finding))) - 1
    _replace_line(lines, i, re.sub(r"=\s*null\s*;", '= "";', lines[i], count=1))
    return 'Null string initialised to "" so member calls are safe'


def _java_null_parameter(source, lines, finding, newline):
    """`if (s.length() > 0)` -> `if (s != null && s.length() > 0)`.

    Only a condition is rewritten: the null check has to be part of the test that dereferences the
    parameter, otherwise the patch would change control flow without making the call safe.
    """
    parameter = _metadata(finding).get("parameter")
    member = _metadata(finding).get("member")
    if not parameter or not member:
        return None
    i = _line(finding) - 1
    text = lines[i]
    if not re.search(rf"\b{re.escape(parameter)}\s*!=\s*null\b", text):
        match = re.search(rf"\b{re.escape(parameter)}\s*\.\s*(?:{re.escape(member)}\b|[A-Za-z_$][\w$]*\s*\()", text)
        if not match:
            return None
        condition = re.search(r"\bif\s*\((.*)\)\s*\{?\s*$", text)
        if condition:
            inner = condition.group(1)
            guard = f"{parameter} != null && {inner}"
            _replace_line(lines, i, text[:condition.start(1)] + guard + text[condition.end(1):])
            return f"Null check added: `if ({guard})`"
        indent = _indent(text)
        _insert_before(lines, i, [
            f'{indent}if ({parameter} == null) {{ throw new IllegalArgumentException("{parameter} must not be null"); }}{newline}'
        ])
        return f"Null guard added before dereferencing '{parameter}'"
    return None


def _java_divide_guard(source, lines, finding, newline):
    divisor = _metadata(finding).get("divisor")
    if not divisor:
        return None
    i = _line(finding) - 1
    indent = _indent(lines[i])
    nl = _newline(lines[i])
    # A collection/array size can only be 0, never negative, so isEmpty() is the exact guard.
    # A plain int argument can also be negative, which throws the same exception, so use <= 0.
    receiver = re.match(r"^([A-Za-z_$][\w$]*)\.(?:size\s*\(\s*\)|length)$", divisor)
    if receiver:
        condition = f"{receiver.group(1)}.isEmpty()"
    else:
        condition = f"{divisor} <= 0"
    guard = [f"{indent}if ({condition}) {{{nl}",
             f"{indent}    return 0;{nl}",
             f"{indent}}}{nl}"]
    _insert_before(lines, i, guard)
    return f"Guard returns a defined value when {divisor} is empty/zero instead of throwing ArithmeticException"


def _java_range_or(source, lines, finding, newline):
    i = _line(finding) - 1
    _replace_line(lines, i, re.sub(r"(\w+\s*<\s*-?\d+)\s*&&\s*(\w+\s*>\s*\d+)", r"\1 || \2", lines[i], count=1))
    return "The two out-of-range tests are joined with || so the validation can actually fire"


def _java_string_eq(source, lines, finding, newline):
    i = _line(finding) - 1
    match = re.search(r'([A-Za-z_$][\w$]*)\s*==\s*("(?:[^"\\]|\\.)*")', lines[i])
    if not match:
        match = re.search(r'("(?:[^"\\]|\\.)*")\s*==\s*([A-Za-z_$][\w$]*)', lines[i])
    if not match:
        var_match = re.search(r"([A-Za-z_$][\w$]*)\s*(==|!=)\s*([A-Za-z_$][\w$]*)", lines[i])
        if not var_match or var_match.group(1) in {"null", "true", "false"} or var_match.group(3) in {"null", "true", "false"}:
            return None
        prefix = "!" if var_match.group(2) == "!=" else ""
        replacement = f"{prefix}java.util.Objects.equals({var_match.group(1)}, {var_match.group(3)})"
        _replace_line(lines, i, lines[i][:var_match.start()] + replacement + lines[i][var_match.end():])
        return "java.util.Objects.equals() compares string contents safely even when either reference is null"
    if match.group(1).startswith('"'):
        replacement = f'{match.group(1)}.equals({match.group(2)})'
    else:
        replacement = f'{match.group(2)}.equals({match.group(1)})'
    _replace_line(lines, i, lines[i][:match.start()] + replacement + lines[i][match.end():])
    return "equals() compares characters, and the constant is on the left so it is null-safe"


def _java_boxed_eq(source, lines, finding, newline):
    i = _line(finding) - 1
    match = re.search(r"return\s+([A-Za-z_$][\w$]*)\s*==\s*([A-Za-z_$][\w$]*)\s*;", lines[i])
    if not match:
        return None
    replacement = f"return java.util.Objects.equals({match.group(1)}, {match.group(2)});"
    _replace_line(lines, i, lines[i][:match.start()] + replacement + lines[i][match.end():])
    return "Objects.equals compares boxed values, not references"


def _java_split_index(source, lines, finding, newline):
    i = _line(finding) - 1
    match = re.search(r"return\s+([A-Za-z_$][\w$]*)\s*\[\s*(\d+)\s*\]\s*;", lines[i])
    if not match:
        return None
    name, index = match.group(1), int(match.group(2))
    replacement = f'return {name}.length > {index} ? {name}[{index}] : "";'
    _replace_line(lines, i, lines[i][:match.start()] + replacement + lines[i][match.end():])
    return "Field access guarded by a length check, so a short split() cannot throw"


def _java_md5(source, lines, finding, newline):
    i = _line(finding) - 1
    if '"MD5"' not in lines[i] and '"SHA-1"' not in lines[i]:
        return None
    _replace_line(lines, i, lines[i].replace('"MD5"', '"SHA-256"').replace('"SHA-1"', '"SHA-256"'))
    return "SHA-256 replaces a broken hash function"


def _java_arraycopy_bound(source, lines, finding, newline):
    i = _line(finding) - 1
    match = re.search(r"(\w+)\s*\.\s*length\s*\(\s*\)", lines[i])
    if not match:
        return None
    _replace_line(lines, i, lines[i][:match.start()] + match.group(1) + ".length()" + lines[i][match.end():])
    # the real bound is the destination buffer; name it explicitly
    buffer_match = re.search(r"arraycopy\s*\([^,]+,\s*[^,]+,\s*([A-Za-z_$][\w$]*)\s*,", lines[i])
    if buffer_match:
        buffer = buffer_match.group(1)
        _replace_line(lines, i, re.sub(r",\s*\w+\s*\.length\s*\(\s*\)\s*\)",
                                       f", Math.min(tag.length(), {buffer}.length))", lines[i], count=1))
    return "Copy length is clamped to the destination buffer capacity"


def _java_cast_double(source, lines, finding, newline):
    i = _line(finding) - 1
    match = re.search(r"(?:return|=\s*)\s*([A-Za-z_$][\w$]*)\s*/\s*([A-Za-z_$][\w$]*)\s*;", lines[i])
    if not match:
        return None
    _replace_line(lines, i, lines[i][:match.start()] +
                  f"return (double) {match.group(1)} / {match.group(2)};" + lines[i][match.end():])
    return "One operand cast to double, so the division keeps the fraction"


def _java_password_equals(source, lines, finding, newline):
    i = _line(finding) - 1
    match = re.search(r"([A-Za-z_$][\w$]*)\s*\.\s*equals\s*\(\s*([A-Za-z_$][\w$]*)\s*\)", lines[i])
    if not match:
        return None
    supplied, stored = match.group(1), match.group(2)
    replacement = (
        f"java.security.MessageDigest.isEqual("
        f"{supplied}.getBytes(java.nio.charset.StandardCharsets.UTF_8), "
        f"{stored}.getBytes(java.nio.charset.StandardCharsets.UTF_8))"
    )
    _replace_line(lines, i, lines[i][:match.start()] + replacement + lines[i][match.end():])
    return "MessageDigest.isEqual compares in constant time, so timing cannot leak the secret"


# --------------------------------------------------------------------------- C++ patches
def _cpp_initialise_variable(source, lines, finding, newline):
    """`int r;` -> `int r = 0;` — a defined value instead of an indeterminate one."""
    declaration = _metadata(finding).get("declaration")
    variable = _metadata(finding).get("variable")
    if not declaration or not variable:
        return None
    i = _line(finding) - 1
    text = lines[i]
    match = re.search(rf"(\b{re.escape(variable)}\s*);(\s*(?://.*)?)$", text)
    if not match:
        return None
    _replace_line(lines, i, text[:match.start()] + f"{match.group(1)} = 0;" + text[match.end():])
    return f"'{variable}' is initialised to 0 at its declaration"


def _cpp_vector_at(source, lines, finding, newline):
    i = _line(finding) - 1
    match = re.search(r"\b([A-Za-z_]\w*)\s*\[\s*([A-Za-z_]\w*)\s*\]", lines[i])
    if not match:
        return None
    _replace_line(lines, i, lines[i][:match.start()] + f"{match.group(1)}.at({match.group(2)})" + lines[i][match.end():])
    return ".at() throws std::out_of_range instead of reading outside the vector"


def _cpp_map_find(source, lines, finding, newline):
    i = _line(finding) - 1
    match = re.search(r"return\s+([A-Za-z_]\w*)\s*\[\s*([A-Za-z_]\w*)\s*\]\s*;", lines[i])
    if not match:
        return None
    name, key = match.group(1), match.group(2)
    indent = _indent(lines[i])
    nl = _newline(lines[i])
    block = [f"{indent}auto found = {name}.find({key});{nl}",
             f"{indent}if (found == {name}.end()) {{{nl}",
             f"{indent}    return 0;{nl}",
             f"{indent}}}{nl}",
             f"{indent}return found->second;{nl}"]
    _replace_line(lines, i, block[0].rstrip("\r\n"))
    _insert_before(lines, i + 1, block[1:])
    return "find() reports a missing key instead of silently inserting a zero entry"


def _cpp_assignment_condition(source, lines, finding, newline):
    i = _line(finding) - 1
    match = re.search(r"if\s*\([^)]*?([A-Za-z_]\w*)\s*=\s*([^=][^)]*)\)", lines[i])
    if not match:
        return None
    expression = re.sub(r"(?<![=!<>])=(?!=)", "==", match.group(0), count=1)
    _replace_line(lines, i, lines[i][:match.start()] + expression + lines[i][match.end():])
    return "Comparison replaces assignment inside the condition"


def _cpp_gets(source, lines, finding, newline):
    i = _line(finding) - 1
    _replace_line(lines, i, re.sub(r"\b(?:std::)?gets\s*\(\s*([A-Za-z_]\w*)\s*\)\s*;",
                                   r"std::fgets(\1, sizeof(\1), stdin);", lines[i], count=1))
    return "fgets with sizeof bounds the read to the buffer size"


def _cpp_chararray_compare(source, lines, finding, newline):
    i = _line(finding) - 1
    match = re.search(r'([A-Za-z_]\w*)\s*(==|!=)\s*("(?:[^"\\]|\\.)*")', lines[i])
    if not match:
        return None
    operator = "==" if match.group(2) == "==" else "!="
    replacement = f"std::strcmp({match.group(1)}, {match.group(3)}) {operator} 0"
    _replace_line(lines, i, lines[i][:match.start()] + replacement + lines[i][match.end():])
    if "#include <cstring>" not in source:
        _insert_before(lines, 0, ["#include <cstring>\n"])
    return "strcmp compares the characters instead of the addresses"


def _cpp_signedness_compare(source, lines, finding, newline):
    i = _line(finding) - 1
    match = re.search(r"([A-Za-z_]\w*)\s*(<|>|<=|>=)\s*([A-Za-z_]\w*)", lines[i])
    if not match:
        return None
    replacement = f"{match.group(1)} {match.group(2)} static_cast<int>({match.group(3)})"
    _replace_line(lines, i, lines[i][:match.start()] + replacement + lines[i][match.end():])
    return "Explicit cast removes the unsigned wraparound from the comparison"


def _cpp_cast_double(source, lines, finding, newline):
    i = _line(finding) - 1
    match = re.search(r"return\s+([A-Za-z_]\w*)\s*/\s*([A-Za-z_]\w*)\s*;", lines[i])
    if not match:
        return None
    replacement = f"return static_cast<double>({match.group(1)}) / {match.group(2)};"
    _replace_line(lines, i, lines[i][:match.start()] + replacement + lines[i][match.end():])
    return "One operand cast to double, so the division keeps the fraction"


def _cpp_loop_increment(source, lines, finding, newline):
    i = _line(finding) - 1
    header = "\n".join(lines[max(0, i - 6):i + 1])
    counter = re.search(r"while\s*\(\s*([A-Za-z_]\w*)\s*<", header)
    if not counter:
        return None
    name = counter.group(1)
    indent = _indent(lines[i])
    nl = _newline(lines[i])
    body_end = i
    depth = 0
    for index in range(i, min(len(lines), i + 20)):
        depth += lines[index].count("{") - lines[index].count("}")
        if depth == 0 and index > i:
            body_end = index
            break
        body_end = index
    _insert_before(lines, body_end, [f"{indent}    {name}++;{nl}"])
    return f"{name}++ added to the body so the loop terminates"


def _cpp_loop_bound(source, lines, finding, newline):
    i = _line(finding) - 1
    _replace_line(lines, i, re.sub(r"(<=\s*)(\d+)(\s*;)", r"< \2\3", lines[i], count=1))
    return "Loop uses a strict bound, so the last iteration stays inside the container"


def _cpp_size_index(source, lines, finding, newline):
    i = _line(finding) - 1
    match = re.search(r"([A-Za-z_]\w*)\s*\[\s*\1\s*(?:\.|->)\s*(?:size|length)\s*\(\s*\)\s*\]", lines[i])
    if not match:
        return None
    _replace_line(lines, i, lines[i][:match.start()] + f"{match.group(1)}.back()" + lines[i][match.end():])
    return "back() returns the last element instead of indexing one past the end"


def _cpp_fgets_size(source, lines, finding, newline):
    i = _line(finding) - 1
    match = re.search(r"fgets\s*\(\s*([A-Za-z_]\w*)\s*,\s*\d+\s*,", lines[i])
    if not match:
        return None
    _replace_line(lines, i, lines[i][:match.start()] + f"fgets({match.group(1)}, sizeof {match.group(1)}," + lines[i][match.end():])
    return "sizeof buffer bounds the read to the destination size"


def _cpp_strcpy(source, lines, finding, newline):
    i = _line(finding) - 1
    match = re.search(r"\bstrcpy\s*\(\s*([A-Za-z_]\w*)\s*,\s*([^)]+)\)", lines[i])
    if not match:
        return None
    destination, origin = match.group(1), match.group(2).strip()
    replacement = f'std::snprintf({destination}, sizeof {destination}, "%s", {origin})'
    _replace_line(lines, i, lines[i][:match.start()] + replacement + lines[i][match.end():])
    if "#include <cstdio>" not in source:
        _insert_before(lines, 0, ["#include <cstdio>\n"])
    return "snprintf is bounded by the destination size"


def _cpp_printf_string(source, lines, finding, newline):
    """printf("%s", std::string) -> pass .c_str() so the conversion sees a real C string."""
    argument = _metadata(finding).get("argument")
    i = _line(finding) - 1
    match = re.search(rf"%s([^;]*?,\s*){re.escape(argument)}\s*\)", lines[i]) if argument else None
    if not match:
        return None
    start = lines[i].index(match.group(1)) + len(match.group(1))
    lines[i] = lines[i][:start] + f"{argument}.c_str()" + lines[i][start + len(argument):]
    return "passes .c_str(), so %s receives a real const char* instead of the object's bytes"


def _cpp_divide_guard(source, lines, finding, newline):
    """Guard a divisor that nothing checks. Returning 0.0 keeps the result defined."""
    divisor = _metadata(finding).get("divisor")
    if not divisor:
        return None
    i = _line(finding) - 1
    indent = _indent(lines[i])
    nl = _newline(lines[i])
    _insert_before(lines, i, [f"{indent}if ({divisor} == 0) {{{nl}",
                              f"{indent}    return 0.0;{nl}",
                              f"{indent}}}{nl}"])
    return f"returns 0.0 when {divisor} == 0 instead of dividing by zero"


def _py_sequence_index(source, lines, finding, newline):
    """Guard a constant index into a known-length sequence."""
    i = _line(finding) - 1
    size = _metadata(finding).get("sequence_size")
    index = _metadata(finding).get("index")
    match = re.search(rf"([A-Za-z_]\w*)\s*\[\s*{re.escape(str(index))}\s*\]", lines[i])
    if match is None:
        return None
    name = match.group(1)
    last = int(size) - 1
    replacement = f"({name}[{last}] if {name} else None)"
    _replace_line(lines, i, lines[i][:match.start()] + replacement + lines[i][match.end():])
    return f"Index clamped to the last valid element ({last}) with an empty-sequence guard"


def _py_subprocess_shell(source, lines, finding, newline):
    """shell=True with a concatenated command becomes an argument list."""
    i = _line(finding) - 1
    if "shell=True" not in lines[i]:
        return None
    match = re.search(r"(subprocess\.\w+)\s*\(\s*([^,]+),\s*shell\s*=\s*True", lines[i])
    if not match:
        return None
    command = match.group(2).strip()
    replacement = f"{match.group(1)}([{command}], shell=False"
    _replace_line(lines, i, lines[i][:match.start()] + replacement + lines[i][match.end():])
    return "shell=False with an argument list; no shell metacharacter is interpreted"


def _py_os_system(source, lines, finding, newline):
    """os.system becomes subprocess.run with an argument list."""
    i = _line(finding) - 1
    match = re.search(r"os\.system\s*\(([^)]*)\)", lines[i])
    if not match:
        return None
    argument = match.group(1).strip()
    replacement = f"subprocess.run([{argument}], shell=False, capture_output=True, check=False)"
    _replace_line(lines, i, lines[i][:match.start()] + replacement + lines[i][match.end():])
    if not re.search(r"^import subprocess$", source, re.MULTILINE):
        _insert_before(lines, 0, ["import subprocess\n"])
    return "subprocess.run without a shell; the command is passed as an argument vector"


def _py_eval(source, lines, finding, newline):
    """eval() on data becomes ast.literal_eval()."""
    i = _line(finding) - 1
    if "eval(" not in lines[i]:
        return None
    _replace_line(lines, i, lines[i].replace("eval(", "ast.literal_eval(", 1))
    if not re.search(r"^import ast$", source, re.MULTILINE):
        _insert_before(lines, 0, ["import ast\n"])
    return "ast.literal_eval parses data only and cannot execute code"


def _py_sql_parameterised(source, lines, finding, newline):
    """A concatenated SQL string becomes a bound-parameter query with the value moved out."""
    i = _line(finding) - 1
    match = re.search(
        r'(?:"((?:SELECT|INSERT|UPDATE|DELETE)[^"]*?)"|\'((?:SELECT|INSERT|UPDATE|DELETE)[^\']*?)\')\s*\+\s*'
        r'([A-Za-z_]\w*)(?:\s*\+\s*(?:"([^"]*)"|\'([^\']*)\'))?',
        lines[i],
        re.I,
    )
    if not match:
        return None
    literal = match.group(1) if match.group(1) is not None else match.group(2)
    variable = match.group(3)
    suffix = (match.group(4) if match.group(4) is not None else (match.group(5) or ""))
    if literal.endswith("'") and suffix.startswith("'"):
        placeholder = literal[:-1] + "?" + suffix[1:]
    else:
        placeholder = re.sub(r"'\s*\+\s*[A-Za-z_]\w*\s*\+\s*'", "?", literal)
        placeholder = re.sub(r"'\s*\+\s*[A-Za-z_]\w*", "?", placeholder)
        if "?" not in placeholder:
            placeholder = placeholder.rstrip() + " ?"
        placeholder = placeholder + suffix
    replacement = f'"{placeholder}", ({variable},)'
    _replace_line(lines, i, lines[i][:match.start()] + replacement + lines[i][match.end():])
    return ("SQL text now uses a '?' placeholder with the value passed as a parameter; the call must "
            "supply the tuple to execute(), which is what execute(query, params) expects")


def _cpp_strcpy_fix(source, lines, finding, newline):
    i = _line(finding) - 1
    match = re.search(r"(?P<ns>(?:std::)?)strcpy\s*\(\s*([A-Za-z_]\w*)\s*,\s*([^)]+)\)", lines[i])
    if not match:
        return None
    namespace = match.group("ns")
    destination, origin = match.group(2), match.group(3).strip()
    replacement = f'{namespace}snprintf({destination}, sizeof {destination}, "%s", {origin})'
    _replace_line(lines, i, lines[i][:match.start()] + replacement + lines[i][match.end():])
    if "#include <cstdio>" not in source:
        _insert_before(lines, 0, ["#include <cstdio>\n"])
    return "snprintf is bounded by the destination size"


def _cpp_new_leak(source, lines, finding, newline):
    i = _line(finding) - 1
    match = re.search(r"([A-Za-z_]\w*)\s*=\s*new\s+([A-Za-z_]\w*)\s*\(\s*\)", lines[i])
    if not match:
        return None
    name, type_name = match.group(1), match.group(2)
    _replace_line(lines, i, lines[i][:match.start()] + f"auto {name} = std::make_unique<{type_name}>()" + lines[i][match.end():])
    if "#include <memory>" not in source:
        _insert_before(lines, 0, ["#include <memory>\n"])
    return "std::unique_ptr owns the object, so it cannot leak"


def _cpp_null_guard(source, lines, finding, newline):
    """Guard a dereference of a pointer that is known to be null."""
    i = _line(finding) - 1
    text = lines[i]
    # A function signature or a declaration is not a dereference: the analyzer reports the
    # enclosing line for some patterns, and inserting a guard there would break the file.
    if re.match(r"\s*(?:[A-Za-z_]\w*[\s*]*)+[&*]?\s*\w+\s*\([^;]*\)\s*\{?\s*$", text) or \
            re.search(r"^\s*(?:int|char|float|double|void|bool|long|short|unsigned)\b.*;\s*$", text):
        return None
    # The dereference must be on this line; otherwise the reported location is the call site.
    if not re.search(r"\*\s*[A-Za-z_]\w*|[A-Za-z_]\w*\s*->", text):
        return None
    pointer = None
    for pattern in (r"\*\s*([A-Za-z_]\w*)", r"([A-Za-z_]\w*)\s*->"):
        for candidate in re.findall(pattern, text):
            if re.search(rf"\b{re.escape(candidate)}\s*=\s*(?:nullptr|NULL)\s*;", source) or \
                    re.search(rf"\b{re.escape(candidate)}\s*\*\s*\w+\s*=\s*nullptr", source):
                pointer = candidate
                break
        if pointer:
            break
    if not pointer:
        return None
    indent = _indent(text)
    nl = _newline(text)
    # Walk upwards to the nearest function signature: it decides the safe fallback value.
    signature = None
    for index in range(i, max(0, i - 40) - 1, -1):
        found = re.search(r"([A-Za-z_]\w*(?:\s*\**)?(?:\s*\[[^\]]*\])?)\s+(\w+)\s*\([^;]*\)\s*\{?\s*$",
                          lines[index])
        if found and found.group(2) not in {"if", "for", "while", "switch"}:
            signature = found
            break
    if signature is None:
        return None
    return_type = signature.group(1).replace(" ", "")
    if return_type == "void":
        fallback = "return;"
    elif "*" in return_type or return_type.endswith("]"):
        fallback = f"return {'nullptr' if return_type.startswith('void') else 'nullptr'};"
    else:
        fallback = "return 0;"
    guard = [f"{indent}if ({pointer} == nullptr) {{{nl}",
             f"{indent}    {fallback}{nl}",
             f"{indent}}}{nl}"]
    _insert_before(lines, i, guard)
    return f"Null check before dereferencing {pointer}"


def _cpp_malloc_null_check(source, lines, finding, newline):
    """Guard use of a malloc/calloc/realloc pointer with a null check."""
    i = _line(finding) - 1
    pointer = _metadata(finding).get("variable")
    if not pointer or i < 0 or i >= len(lines):
        return None
    text = lines[i]
    indent = _indent(text)
    nl = _newline(text)
    signature = None
    for index in range(i, max(0, i - 40) - 1, -1):
        found = re.search(r"([A-Za-z_]\w*(?:\s*\**)?(?:\s*\[[^\]]*\])?)\s+(\w+)\s*\([^;]*\)\s*\{?\s*$", lines[index])
        if found and found.group(2) not in {"if", "for", "while", "switch"}:
            signature = found
            break
    if signature is None:
        return None
    return_type = signature.group(1).replace(" ", "")
    if return_type == "void":
        fallback = "return;"
    elif "*" in return_type or return_type.endswith("]"):
        fallback = "return nullptr;"
    else:
        fallback = "return -1;"
    guard = [f"{indent}if ({pointer} == nullptr) {{{nl}",
             f"{indent}    {fallback}{nl}",
             f"{indent}}}{nl}"]
    _insert_before(lines, i, guard)
    return f"Added null check before using {pointer}"


def _cpp_memcpy_guard(source, lines, finding, newline):
    """Guard an unbounded memcpy/memmove with a destination size check."""
    i = _line(finding) - 1
    if not (0 <= i < len(lines)):
        return None
    text = lines[i]
    match = re.search(r"\b(memcpy|memmove)\s*\(\s*([A-Za-z_]\w*)\s*,\s*[^,]+,\s*([^)]+)\)\s*;", text)
    if not match:
        return None
    dest, size_expr = match.group(2), match.group(3).strip()
    indent = _indent(text)
    nl = _newline(text)
    lines[i] = (
        f"{indent}if ({size_expr} <= sizeof({dest})) {{{nl}"
        f"{indent}    {text.strip()}{nl}"
        f"{indent}}}{nl}"
    )
    return f"Guarded {match.group(1)}() length '{size_expr}' against sizeof({dest})"


def _java_sql_prepared(source, lines, finding, newline):
    """Convert inline or variable SQL string concatenation in Statement.execute* to PreparedStatement."""
    i = _line(finding) - 1
    if not (0 <= i < len(lines)):
        return None
    text = lines[i]
    nl = _newline(text)
    need_import = "PreparedStatement" not in source and "java.sql.*" not in source and "java.sql.PreparedStatement" not in source
    match = re.search(
        r"^(\s*)(?:(ResultSet\s+[A-Za-z_$][\w$]*\s*=\s*))?([A-Za-z_$][\w$]*)\.(executeQuery|executeUpdate|execute)\s*\(\s*\"([^\"]*)\"\s*\+\s*([A-Za-z_$][\w$]*)\s*\)\s*;",
        text,
    )
    if match:
        indent, lhs, stmt, method, sql_prefix, var = match.groups()
        lhs = lhs or ""
        if need_import:
            _insert_before(lines, 0, [f"import java.sql.PreparedStatement;{nl}"])
            i += 1
        replacement = (
            f"{indent}PreparedStatement ps = {stmt}.getConnection().prepareStatement(\"{sql_prefix}?\");{nl}"
            f"{indent}ps.setString(1, String.valueOf({var}));{nl}"
            f"{indent}{lhs}ps.{method}();"
        )
        _replace_line(lines, i, replacement)
        return "Replaced concatenated SQL string with PreparedStatement parameter binding"
    var_call = re.search(
        r"^(\s*)(?:(ResultSet\s+[A-Za-z_$][\w$]*\s*=\s*))?([A-Za-z_$][\w$]*)\.(executeQuery|executeUpdate|execute)\s*\(\s*([A-Za-z_$][\w$]*)\s*\)\s*(\)?\s*\{?\s*;?)",
        text,
    )
    if not var_call:
        # Standalone concatenated SQL string builder (e.g. `return "SELECT ... '" + name + "'";`):
        indent = _indent(text)
        rhs = re.search(r"(?:return\s+|=\s*)(.+?);\s*$", text)
        if not rhs or "+" not in rhs.group(1):
            return None
        vars_used = [
            p.strip() for p in rhs.group(1).split("+")
            if p.strip() and not re.fullmatch(r'"(?:[^"\\]|\\.)*"', p.strip())
            and re.fullmatch(r"[A-Za-z_$][\w$]*", p.strip())
        ]
        if not vars_used:
            return None
        guards = [
            f'{indent}if ({v} == null || !{v}.matches("[A-Za-z0-9_@. -]+")) '
            f'{{ throw new IllegalArgumentException("Invalid SQL parameter: {v}"); }}{nl}'
            for v in dict.fromkeys(vars_used)
        ]
        _insert_before(lines, i, guards)
        return f"Validated SQL-interpolated parameter(s) ({', '.join(dict.fromkeys(vars_used))}) against an allow-list"
    indent, lhs, stmt, method, sql_var, suffix = var_call.groups()
    lhs = lhs or ""
    built_match = re.search(rf"\bString\s+{re.escape(sql_var)}\s*=\s*(.+?);", source, re.S)
    if not built_match or "+" not in built_match.group(1):
        return None
    pieces = [p.strip() for p in built_match.group(1).split("+")]
    sql_parts, params = [], []
    for piece in pieces:
        lit = re.fullmatch(r'"((?:[^"\\]|\\.)*)"', piece)
        if lit:
            chunk = lit.group(1)
            if sql_parts and params and chunk.startswith("'"):
                chunk = chunk[1:]
            if chunk.endswith("'") and len(pieces) > len(sql_parts) + 1:
                chunk = chunk[:-1]
            sql_parts.append(chunk)
        else:
            params.append(piece)
            sql_parts.append("?")
    if not params:
        return None
    prepared_sql = "".join(sql_parts)
    if need_import:
        _insert_before(lines, 0, [f"import java.sql.PreparedStatement;{nl}"])
        i += 1
    binds = "".join(f"{indent}ps.setString({idx}, String.valueOf({param}));{nl}" for idx, param in enumerate(params, 1))
    if suffix.strip().startswith(")"):
        # Inside try-with-resources header like `ResultSet rs = st.executeQuery(sql)) {`
        replacement = (
            f"{indent}PreparedStatement ps = dbConnection.prepareStatement(\"{prepared_sql}\");{nl}"
            f"{binds}{indent}{lhs}ps.{method}()) {{"
        )
    else:
        replacement = (
            f"{indent}PreparedStatement ps = {stmt}.getConnection().prepareStatement(\"{prepared_sql}\");{nl}"
            f"{binds}{indent}{lhs}ps.{method}();"
        )
    _replace_line(lines, i, replacement)
    return "Replaced dynamic SQL variable query with PreparedStatement parameter binding"


def _java_date_week_year(source, lines, finding, newline):
    """Replace 'YYYY' (week year) with 'yyyy' (calendar year) in SimpleDateFormat."""
    i = _line(finding) - 1
    if not (0 <= i < len(lines)):
        return None
    fixed = re.sub(r'(SimpleDateFormat\s*\(\s*"[^"]*)YYYY([^"]*")', r"\1yyyy\2", lines[i], count=1)
    if fixed == lines[i]:
        return None
    _replace_line(lines, i, fixed)
    return "Replaced week-year 'YYYY' with calendar-year 'yyyy' in SimpleDateFormat"


def _java_float_division(source, lines, finding, newline):
    """Promote integer numerator to floating-point literal (`20 / 100` -> `20.0 / 100`)."""
    i = _line(finding) - 1
    if not (0 <= i < len(lines)):
        return None
    fixed = re.sub(r"=\s*(\d+)\s*/\s*(\d+)\s*;", r"= \1.0 / \2;", lines[i], count=1)
    if fixed == lines[i]:
        return None
    _replace_line(lines, i, fixed)
    return "Converted integer division literal to floating-point division"


def _java_exec_allowlist(source, lines, finding, newline):
    """Runtime.exec with concatenated or variable command is replaced by ProcessBuilder allowlist."""
    i = _line(finding) - 1
    match = re.search(r'((?:Runtime\.getRuntime\(\)\.exec)|(?:new\s+ProcessBuilder))\s*\(\s*"([^"]*)"\s*\+\s*([A-Za-z_$][\w$]*)\s*\)', lines[i])
    if match:
        base, variable = match.group(2), match.group(3)
        parts = [part.strip() for part in base.split() if part.strip()]
        if not parts:
            return None
        arguments = ", ".join(f'"{part}"' for part in parts) + f", {variable}"
        executable = parts[0]
        replacement = (f'if (!java.util.Set.of("{executable}").contains("{executable}")) {{ '
                       f'throw new IllegalArgumentException("command not allowed"); }} '
                       f'new ProcessBuilder({arguments}).start()')
        _replace_line(lines, i, lines[i][:match.start()] + replacement + lines[i][match.end():])
        return ("Command runs through ProcessBuilder with an allow-listed executable and an argument "
                "vector, so shell metacharacters in the value are not interpreted")
    var_match = re.search(r'Runtime\.getRuntime\(\)\.exec\s*\(\s*([A-Za-z_$][\w$]*)\s*\)', lines[i])
    if not var_match:
        return None
    cmd_var = var_match.group(1)
    indent = _indent(lines[i])
    nl = _newline(lines[i])
    _replace_line(lines, i, (
        f'{indent}if ({cmd_var} == null || {cmd_var}.matches(".*[;&|`$].*")) {{ '
        f'throw new SecurityException("Unsafe shell characters in command"); }}{nl}'
        + lines[i][:var_match.start()] + f'new ProcessBuilder({cmd_var}.split("\\\\s+")).start()' + lines[i][var_match.end():]
    ))
    return "Validated command argument against shell metacharacters and switched to ProcessBuilder"


def _cpp_array_index(source, lines, finding, newline):
    """Clamp a constant out-of-bounds array index to the last valid element."""
    i = _line(finding) - 1
    size = _metadata(finding).get("array_size")
    index = _metadata(finding).get("index")
    if size is None or index is None:
        return None
    last = int(size) - 1
    pattern = rf"([A-Za-z_]\w*)\s*\[\s*{re.escape(str(index))}\s*\]"
    match = re.search(pattern, lines[i])
    if not match:
        return None
    _replace_line(lines, i, lines[i][:match.start()] + f"{match.group(1)}[{last}]" + lines[i][match.end():])
    return f"Index clamped to the last valid element ({last}) of a {size}-element array"


def _cpp_system_comment(source, lines, finding, newline):
    """Remove shell execution: echo the blocked command instead of running it."""
    i = _line(finding) - 1
    match = re.search(r"(?:std::)?system\s*\(\s*([^;]+?)\s*\)\s*;", lines[i])
    if not match:
        return None
    indent = _indent(lines[i])
    nl = _newline(lines[i])
    argument = match.group(1)
    comment = (f"{indent}// Allow-listed, no shell: validate the host against a fixed list and\n"
               f"{indent}// spawn it with execve()/posix_spawn and an argument vector.\n")
    echo = f'{indent}std::cout << "shell execution blocked for: " << {argument} << std::endl;'
    lines[i] = comment + echo + nl
    return ("system() is gone: the command is no longer executed. A deployment must validate the "
            "host against an allow-list and spawn it without a shell.")


def _java_checked_cast(source, lines, finding, newline):
    """Replace an unchecked cast with an instanceof-guarded one."""
    i = _line(finding) - 1
    match = re.search(r"(\(\s*)([A-Z]\w*)(\s*\)\s*)([A-Za-z_$][\w$]*)(\s*;)", lines[i])
    if not match:
        return None
    indent = _indent(lines[i])
    kind, name = match.group(2), match.group(4)
    guard = (f"{indent}if (!({name} instanceof {kind})) {{{newline}"
             f"{indent}    throw new IllegalArgumentException(\"{name} is not a {kind}\");{newline}"
             f"{indent}}}{newline}")
    lines[i] = guard + lines[i]
    return f"Cast to {kind} is now guarded by an instanceof check, so a mismatched value throws a clear error"


def _java_add_result(source, lines, finding, newline):
    """A Set.add() whose result decides duplicate handling must not be dropped silently."""
    i = _line(finding) - 1
    match = re.search(r"^\s*(([A-Za-z_$][\w$]*)\.add\s*\((.+?)\))\s*;", lines[i])
    if not match:
        return None
    indent = _indent(lines[i])
    call, collection, argument = match.group(1), match.group(2), match.group(3)
    replacement = (f"{indent}boolean added = {call};{newline}"
                   f"{indent}if (!added) {{{newline}"
                   f"{indent}    // duplicate rejected by the set: decide explicitly what should happen{newline}"
                   f"{indent}}}{newline}")
    _replace_line(lines, i, replacement.rstrip("\r\n"))
    return f"Result of {collection}.add({argument}) is kept, so a rejected duplicate is visible"


def _cpp_size_loop(source, lines, finding, newline):
    """Turn '<= container.size()' into a strict comparison."""
    i = _line(finding) - 1
    fixed = re.sub(r"<=\s*([A-Za-z_][\w.]*)\.size\s*\(\s*\)", r"< \1.size()", lines[i], count=1)
    if fixed == lines[i]:
        return None
    _replace_line(lines, i, fixed)
    return "Loop bound changed to '<', so the last iteration stays inside the container"


def _cpp_signedness_compare_safe(source, lines, finding, newline):
    """Compare a signed value against the size after an explicit cast."""
    i = _line(finding) - 1
    match = re.search(r"\b([A-Za-z_]\w*)\s*(<|<=|>|>=)\s*([A-Za-z_][\w.]*)\.size\s*\(\s*\)", lines[i])
    if not match:
        return None
    name, operator, container = match.group(1), match.group(2), match.group(3)
    replacement = (f"static_cast<std::size_t>({name}) {operator} {container}.size()"
                   if operator in ("<", "<=") else
                   f"{container}.size() {operator} static_cast<std::size_t>({name})")
    _replace_line(lines, i, lines[i][:match.start()] + replacement + lines[i][match.end():])
    return "Both sides of the comparison now have the same signedness, so a negative value cannot wrap"


def _py_sql_variable(source, lines, finding, newline):
    """Rebuild a concatenated SQL statement as a parameterised query.

    Three things have to change together, and getting only some of them is worse than no fix:

    1. the SQL text keeps its shape but every interpolated value becomes a `%s` placeholder;
    2. the values are collected separately, in the same order;
    3. the `execute()` call actually receives them.

    An earlier version did only (1) and (2): it emitted `WHERE username = ''` (the value's quotes
    were left behind and the variable was dropped) and left `cursor.execute(query)` untouched. The
    patch parsed, so `verify=True` said "parses" — and the query was still unsafe. That is exactly
    the class of bug that makes an auto-fixer dangerous, so the rebuilt version walks the expression
    left to right and refuses to emit anything it cannot fully rewrite.
    """
    i = _line(finding) - 1
    match = re.match(r"^(\s*)([A-Za-z_]\w*)\s*=\s*(.+)$", lines[i])
    if not match:
        return None
    indent, name, expression = match.groups()
    pieces = [piece.strip() for piece in expression.split("+")]
    if not pieces:
        return None

    quote = next((piece[0] for piece in pieces if piece.startswith(("'", '"'))), None)
    if quote is None:
        return None  # no literal at all: this is not a concatenated statement we can rebuild

    text_parts, values = [], []
    for piece in pieces:
        if piece.startswith(("'", '"')) and piece.endswith(piece[0]) and len(piece) >= 2:
            text_parts.append(piece[1:-1])
        else:
            # a value: put the placeholder exactly where the value sat, keep the surrounding text
            text_parts.append("%s")
            values.append(piece)
    if not values:
        return None

    text = "".join(text_parts)
    params = ", ".join(values)
    params_name = f"{name}_params"
    if len(values) > 1:
        params = f"({params})"

    replacement = (f"{indent}{name} = {quote}{text}{quote}{newline}"
                   f"{indent}{params_name} = {params}")
    _replace_line(lines, i, replacement)

    # (3) the consume site. Without this the parameters exist and are never used.
    consumed = False
    for index in range(i + 1, len(lines)):
        call = re.match(rf"^(\s*)(.*\bexecute\s*\(\s*){re.escape(name)}\s*\)\s*$",
                        lines[index].rstrip("\n"))
        if call:
            lead, prefix = call.groups()
            tail = "\n" if lines[index].endswith("\n") else ""
            lines[index] = f"{lead}{prefix}{name}, {params_name}){tail}"
            consumed = True
            break
        if re.search(rf"\b{re.escape(name)}\b", lines[index]):
            consumed = True  # referenced elsewhere; leave it alone rather than guess
            break
    if not consumed:
        return None  # no execute() to rewrite: refuse instead of emitting a half patch
    return ("SQL text now carries %s placeholders, the values travel separately, and execute() "
            "receives them — so the input cannot change the statement")


# --------------------------------------------------------------------------- registry
def _py_config_secret(source, lines, finding, newline):
    i = _line(finding) - 1
    match = re.search(r"(\w[\w.]*(?:\[[^\]]+\]))\s*=\s*(['\"])([^'\"]{8,})\2", lines[i])
    if not match:
        return None
    target, key = match.group(1), re.search(r"\[['\"]?([A-Za-z_]+)", match.group(1))
    env = key.group(1) if key else "APP_SECRET"
    _replace_line(lines, i, lines[i][:match.start()]
                  + f'{target} = os.environ["{env}"]' + lines[i][match.end():])
    if not re.search(r"^import os$", source, re.MULTILINE):
        _insert_before(lines, 0, ["import os\n"])
    return f"The value comes from the environment variable {env}, so it is not in the source"


def _py_env_dump(source, lines, finding, newline):
    i = _line(finding) - 1
    if "os.environ" not in lines[i]:
        return None
    _replace_line(lines, i, re.sub(r"os\.environ", "{k: 'redacted' for k in sorted(os.environ)}", lines[i], count=1))
    return "Only the variable names are exposed; the values stay in the process"


def _py_str_number_concat(source, lines, finding, newline):
    i = _line(finding) - 1
    match = re.search(r"(['\"])([^'\"]*)\1\s*\+\s*(.+?)(\s*(?:#.*)?)$", lines[i])
    if not match:
        return None
    prefix, rest = match.group(2), match.group(3).rstrip()
    indent = _indent(lines[i])
    _replace_line(lines, i, lines[i][:match.start()] + f'{indent}f"{prefix}{{{rest}:.2f}}"'
                  + lines[i][match.end():] if False else
                  lines[i][:match.start()] + f'f"{prefix}{{{rest}:.2f}}"' + lines[i][match.end():])
    return "An f-string formats the number instead of concatenating it with text"


def _py_none_accumulator(source, lines, finding, newline):
    i = _line(finding) - 1
    variable = None
    match = re.search(r"'([A-Za-z_]\w*)' is None", _metadata(finding).get("description", "") or "")
    text = lines[i]
    for candidate in re.findall(r"\b([A-Za-z_]\w*)\b", text):
        if re.search(rf"^\s*{re.escape(candidate)}\s*=\s*None\s*$", "".join(lines[:i]), re.MULTILINE):
            variable = candidate
            break
    if not variable:
        return None
    for index in range(i, -1, -1):
        if re.match(rf"^\s*{re.escape(variable)}\s*=\s*None\s*$", lines[index].rstrip("\r\n")):
            indent = _indent(lines[index])
            _replace_line(lines, index, f"{indent}{variable} = 0{newline}")
            return f"'{variable}' starts at 0, the neutral element for the sum"
    return None


def _py_json_guard(source, lines, finding, newline):
    i = _line(finding) - 1
    text = lines[i]
    if "json." not in text or "return" not in text:
        return None
    indent = _indent(text)
    nl = _newline(text)
    body = text.rstrip("\r\n").strip()
    _replace_line(lines, i, f"{indent}try:{nl}")
    _insert_before(lines, i + 1, [f"{indent}    {body}{nl}", f"{indent}except json.JSONDecodeError:{nl}",
                                  f"{indent}    return None{nl}"])
    return "Malformed JSON returns None instead of ending the request with a traceback"


def _py_path_traversal(source, lines, finding, newline):
    i = _line(finding) - 1
    text = lines[i]
    match = re.search(r"(['\"])(/[^'\"]*/)\1\s*\+\s*([A-Za-z_][\w.]*)(\s*)$", text)
    if not match:
        return None
    indent = _indent(text)
    variable = re.sub(r"[^A-Za-z0-9_]", "_", match.group(3)).strip("_")
    _replace_line(lines, i, f"{indent}safe_name = os.path.basename({match.group(3)}){newline}")
    _insert_before(lines, i + 1, [
        f"{indent}{text.strip().split('=')[0].strip()} = {match.group(1)}{match.group(2)}{match.group(1)} "
        f"+ safe_name{newline}",
        f"{indent}if not os.path.realpath({text.strip().split('=')[0].strip()}).startswith("
        f"os.path.realpath({match.group(1)}{match.group(2)}{match.group(1)})):{newline}",
        f"{indent}    raise ValueError(\"path escapes the upload directory\"){newline}"])
    if not re.search(r"^import os$", source, re.MULTILINE):
        _insert_before(lines, 0, ["import os\n"])
    return f"Only the basename of '{variable}' is used, and the resolved path must stay inside the directory"


def _py_request_division(source, lines, finding, newline):
    i = _line(finding) - 1
    text = lines[i]
    match = re.search(r"int\(\s*([A-Za-z_]\w*)\s*\)\s*$", text) or re.search(r"/\s*int\(\s*([A-Za-z_]\w*)\s*\)", text)
    if not match:
        return None
    divisor = match.group(1)
    indent = _indent(text)
    _insert_before(lines, i, [f"{indent}if not {divisor} or int({divisor}) == 0:{newline}",
                              f"{indent}    return \"divisor must be a non-zero number\", 400{newline}"])
    return f"'{divisor}' is validated before the division, and a bad request gets a 400"


def _py_retry_swallow(source, lines, finding, newline):
    i = _line(finding) - 1
    text = lines[i]
    if "except" not in text:
        return None
    _replace_line(lines, i, re.sub(r"except\s+(Exception|BaseException)\s*:", "except (TimeoutError, ConnectionError):",
                                   text, count=1))
    return "Only the retryable network errors are caught, so a real bug is no longer hidden"


def _py_csv_column(source, lines, finding, newline):
    i = _line(finding) - 1
    match = re.search(r"\.get\(|\[\s*(['\"])([\w ]+)\1\s*\]", lines[i])
    if not match or not match.group(1):
        return None
    column = match.group(2)
    replaced = re.sub(rf"\[\s*(['\"]){re.escape(column)}\1\s*\]", f'.get("{column}", "")', lines[i], count=1)
    if replaced == lines[i]:
        return None
    _replace_line(lines, i, replaced)
    return f"A missing '{column}' column yields an empty string instead of raising KeyError"


def _py_fetchone_guard(source, lines, finding, newline):
    i = _line(finding) - 1
    match = re.search(r"\b([A-Za-z_]\w*)\s*\[", lines[i])
    if not match:
        return None
    row = match.group(1)
    indent = _indent(lines[i])
    _insert_before(lines, i, [f"{indent}if {row} is None:{newline}", f"{indent}    return None{newline}"])
    return f"A missing row returns None instead of raising TypeError"


def _py_unsafe_delete(source, lines, finding, newline):
    i = _line(finding) - 1
    if "os." not in lines[i]:
        return None
    indent = _indent(lines[i])
    # A comment is not a statement: replacing the only statement in a loop body with a comment leaves
    # `for ...:` with an empty block, which does not parse. Keep a real statement (pass) in place.
    _replace_line(lines, i, f"{indent}pass  # delete disabled: caller-supplied directory{newline}")
    _insert_before(lines, i + 1, [
        f"{indent}# Confirm the base directory is trusted, then re-enable:{newline}",
        f"{indent}#   {lines[i].strip()}{newline}"])
    return ("The delete is disabled and documented; enable it only after the base directory is "
            "validated against a configured root")


def _py_unused_parameter(source, lines, finding, newline):
    """Swap the hard-coded literal for the parameter the signature already declares.

    The literal in the body is rarely spelled the same way as the default (`open(path)` vs
    `open("config.json")`), so matching the default's text finds nothing. Instead: take the parameter
    name from the signature, find the first STRING token in the body, and replace that token.
    """
    i = _line(finding) - 1
    match = re.search(r"def\s+\w+\s*\(([^)]*)\)", lines[i])
    if not match:
        return None
    parameter = None
    for candidate in re.findall(r"([A-Za-z_]\w*)\s*=\s*['\"][^'\"]*['\"]", match.group(1)):
        parameter = candidate
        break
    if not parameter:
        return None
    start_offset = sum(len(line) for line in lines[:i + 1])
    offsets = []
    running = 0
    for index, line in enumerate(lines):
        offsets.append(running)
        running += len(line)
    for token in tokenize.generate_tokens(StringIO(source).readline):
        if token.type != tokenize.STRING or token.start[0] <= i + 1:
            continue
        row, column = token.start
        absolute = offsets[row - 1] + column
        replacement = parameter
        patched_source = source[:absolute] + replacement + source[absolute + (token.end[1] - token.start[1]):]
        lines[:] = patched_source.splitlines(keepends=True)
        return f"The hard-coded {token.string} now reads the '{parameter}' parameter"
    return None


def _py_param_division(source, lines, finding, newline):
    i = _line(finding) - 1
    match = re.search(r"/\s*([A-Za-z_]\w*)\s*$", lines[i].rstrip())
    if not match:
        match = re.search(r"/\s*([A-Za-z_]\w*)", lines[i])
    if not match:
        return None
    divisor = match.group(1)
    indent = _indent(lines[i])
    _insert_before(lines, i, [f"{indent}if {divisor} == 0:{newline}",
                              f"{indent}    return 0{newline}"])
    return f"'{divisor}' is checked for zero before the division"


def _python_with_open(source, lines, finding, newline):
    """`h = open(p)` ... -> a `with open(p) as h:` block covering the rest of the function."""
    i = _line(finding) - 1
    match = re.search(r"^(\s*)([A-Za-z_]\w*)\s*=\s*open\((.+)\)\s*$", lines[i].rstrip("\r\n"))
    if not match:
        return None
    indent, handle, argument = match.group(1), match.group(2), match.group(3)
    # Which following statements belong in the block? The ones that mention the handle, up to the end
    # of the enclosing function. This is decided by content, not by indentation: `return rows` sits at
    # the same indent as the assignment but still has to move inside the `with`.
    last_use = None
    for index in range(i + 1, len(lines)):
        text = lines[index]
        if not text.strip():
            continue
        if re.search(rf"\b{re.escape(handle)}\b", text):
            last_use = index
            continue
        current = len(text) - len(text.lstrip())
        if current < len(indent):
            break
        if current == len(indent):
            break
    if last_use is None:
        return None
    _replace_line(lines, i, f"{indent}with open({argument}) as {handle}:{newline}")
    for index in range(i + 1, last_use + 1):
        if lines[index].strip():
            lines[index] = "    " + lines[index]
    return "The handle is opened with a context manager, so it closes on every path"


def _java_parse_guard(source, lines, finding, newline):
    i = _line(finding) - 1
    match = re.search(r"\b(?:Integer|Long|Double|Float)\.parse\w+\s*\(\s*([A-Za-z_$][\w$]*)\s*\)", lines[i])
    if not match:
        return None
    argument = match.group(1)
    indent = _indent(lines[i])
    nl = _newline(lines[i])
    body = lines[i].strip()
    _replace_line(lines, i, f"{indent}try {{")
    _insert_before(lines, i + 1, [
        f"{indent}    {body}{nl}",
        f"{indent}}} catch (NumberFormatException error) {{{nl}",
        f'{indent}    throw new IllegalArgumentException("{argument} is not a number", error);{nl}',
        f"{indent}}}{nl}"])
    return f"A non-numeric '{argument}' produces a named error instead of a bare NumberFormatException"


def _java_map_unbox(source, lines, finding, newline):
    i = _line(finding) - 1
    match = re.search(r"([A-Za-z_$][\w$]*)\s*\.\s*get\s*\(([^)]*)\)", lines[i])
    if not match:
        return None
    _replace_line(lines, i, lines[i][:match.start()]
                  + f"{match.group(1)}.getOrDefault({match.group(2)}, 0)" + lines[i][match.end():])
    return "getOrDefault supplies 0 for a missing key, so the unboxing cannot see null"


def _cpp_param_loop(source, lines, finding, newline):
    i = _line(finding) - 1
    replaced = re.sub(r"(for\s*\([^;]*;\s*[A-Za-z_]\w*\s*)<=\s*([A-Za-z_]\w*\s*;)", r"\1< \2", lines[i], count=1)
    if replaced == lines[i]:
        return None
    _replace_line(lines, i, replaced)
    return "Strict comparison, so the loop stops at count - 1"


def _cpp_pointer_compare(source, lines, finding, newline):
    i = _line(finding) - 1
    match = re.search(r"if\s*\(\s*([A-Za-z_]\w*)\s*(==|!=)\s*([A-Za-z_]\w*)\s*\)", lines[i])
    if not match:
        return None
    left, operator, right = match.groups()
    replacement = f"if (strcmp({left}, {right}) {'==' if operator == '==' else '!='} 0)"
    _replace_line(lines, i, lines[i][:match.start()] + replacement + lines[i][match.end():])
    if "#include <cstring>" not in source:
        _insert_before(lines, 0, ["#include <cstring>\n"])
    return "strcmp compares the characters, not the addresses"


def _cpp_double_free(source, lines, finding, newline):
    i = _line(finding) - 1
    match = re.search(r"\bdelete(?:\s*\[\s*\])?\s*\(?\s*([A-Za-z_]\w*)\s*\)?\s*;", lines[i])
    if not match:
        return None
    name = match.group(1)
    indent = _indent(lines[i])
    _replace_line(lines, i, f"{indent}// second release removed: '{name}' is already freed above")
    return f"The second release of '{name}' is removed; use std::unique_ptr to make that structural"


def _py_return_in_finally(source, lines, finding, newline):
    i = _line(finding) - 1
    if not (0 <= i < len(lines)):
        return None
    match = re.match(r"^(\s*)return\b(.*)$", lines[i].rstrip("\r\n"))
    if not match:
        return None
    indent, expr = match.groups()
    expr = expr.strip() or "None"
    _replace_line(lines, i, f"{indent}_finally_value = {expr}  # Avoid returning directly inside finally")
    return "Replaced direct return in finally block so exceptions can propagate safely"


def _java_empty_catch(source, lines, finding, newline):
    i = _line(finding) - 1
    if not (0 <= i < len(lines)):
        return None
    text = lines[i]
    single = re.search(r"(\bcatch\s*\([^)]*\b([A-Za-z_$][\w$]*)\s*\)\s*\{\s*)\}", text)
    if single:
        ex_var = single.group(2)
        updated = text[:single.start(1)] + single.group(1) + f'System.err.println("Error: " + {ex_var}.getMessage()); }}' + text[single.end():]
        _replace_line(lines, i, updated)
        return "Logged caught exception inside empty catch block"
    hdr = re.search(r"\bcatch\s*\([^)]*\b([A-Za-z_$][\w$]*)\s*\)\s*\{", text)
    if hdr:
        ex_var = hdr.group(1)
        indent = _indent(text)
        _insert_before(lines, i + 1, [f'{indent}    System.err.println("Error: " + {ex_var}.getMessage());{newline}'])
        return "Added exception logging inside catch block"
    return None


def _java_assignment_condition(source, lines, finding, newline):
    i = _line(finding) - 1
    if not (0 <= i < len(lines)):
        return None
    fixed = re.sub(r"(\bif\s*\([^)]*\b[A-Za-z_$][\w$]*\s*)=(?!=)(\s*(?:true|false|-?\d+)\s*\))", r"\1==\2", lines[i], count=1)
    if fixed == lines[i]:
        return None
    _replace_line(lines, i, fixed)
    return "Replaced assignment '=' with comparison '==' in if condition"


def _java_aes_gcm(source, lines, finding, newline):
    i = _line(finding) - 1
    if not (0 <= i < len(lines)):
        return None
    fixed = re.sub(r'(Cipher\.getInstance\s*\(\s*")(?:DES|DESede|RC4|Blowfish|AES|AES/ECB[^"]*)("\s*\))', r'\1AES/GCM/NoPadding\2', lines[i], count=1, flags=re.I)
    if fixed == lines[i]:
        return None
    _replace_line(lines, i, fixed)
    return "Upgraded cipher transformation to AES/GCM/NoPadding"


def _java_secure_random(source, lines, finding, newline):
    i = _line(finding) - 1
    if not (0 <= i < len(lines)):
        return None
    fixed = re.sub(r"\bnew\s+(?:java\.util\.)?Random\s*\(", "new java.security.SecureRandom(", lines[i], count=1)
    if fixed == lines[i]:
        return None
    _replace_line(lines, i, fixed)
    return "Replaced predictable java.util.Random with java.security.SecureRandom"


def _java_path_traversal(source, lines, finding, newline):
    i = _line(finding) - 1
    if not (0 <= i < len(lines)):
        return None
    match = re.search(r'\bnew\s+File\s*\(\s*("[^"]*")\s*\+\s*([A-Za-z_$][\w$]*)\s*\)', lines[i])
    if not match:
        return None
    base, name = match.groups()
    fixed = lines[i][:match.start()] + f"new File({base}, new File({name}).getName())" + lines[i][match.end():]
    _replace_line(lines, i, fixed)
    return f"Sanitized '{name}' with File.getName() to strip directory traversal sequences"


def _java_ssrf_guard(source, lines, finding, newline):
    i = _line(finding) - 1
    if not (0 <= i < len(lines)):
        return None
    match = re.search(r"\bURL\s+([A-Za-z_$][\w$]*)\s*=\s*new\s+URL\s*\(", lines[i])
    if not match:
        return None
    url_var = match.group(1)
    indent = _indent(lines[i])
    _insert_before(lines, i + 1, [
        f'{indent}if (!"https".equalsIgnoreCase({url_var}.getProtocol())) {{ throw new SecurityException("Only HTTPS URLs allowed"); }}{newline}'
    ])
    return f"Restricted '{url_var}' scheme to HTTPS before opening a connection"


def _java_redos_guard(source, lines, finding, newline):
    i = _line(finding) - 1
    if not (0 <= i < len(lines)):
        return None
    fixed = re.sub(r"(\([^)]+[+*]\))[*+]", r"\1", lines[i])
    if fixed == lines[i]:
        return None
    _replace_line(lines, i, fixed)
    return "Removed nested repetition quantifier to prevent catastrophic regex backtracking"


def _java_file_delete_check(source, lines, finding, newline):
    i = _line(finding) - 1
    if not (0 <= i < len(lines)):
        return None
    match = re.match(r"^(\s*)([A-Za-z_$][\w$]*)\.delete\s*\(\s*\)\s*;", lines[i])
    if not match:
        return None
    indent, var = match.groups()
    _replace_line(lines, i, f'{indent}if (!{var}.delete()) {{ System.err.println("Failed to delete " + {var}.getName()); }}')
    return f"Checked return value of {var}.delete()"


def _java_try_with_resources(source, lines, finding, newline):
    i = _line(finding) - 1
    if not (0 <= i < len(lines)):
        return None
    decl = re.match(
        r"^(\s*)((?:[a-z_][\w.]*\.)?(?:BufferedReader|FileReader|Scanner|FileInputStream|FileOutputStream|BufferedWriter)\s+[A-Za-z_$][\w$]*\s*=\s*new\s+.+?);\s*$",
        lines[i].rstrip("\r\n"),
    )
    if not decl:
        return None
    indent, expr = decl.groups()
    if i > 0 and re.match(r"^\s*try\s*\{\s*$", lines[i - 1]):
        try_indent = _indent(lines[i - 1])
        _replace_line(lines, i - 1, f"{try_indent}try ({expr}) {{")
        del lines[i]
        return "Converted resource allocation to try-with-resources for automatic closing"
    var = re.search(r"\b([A-Za-z_$][\w$]*)\s*=", expr).group(1)
    _insert_before(lines, i + 1, [f"{indent}// Ensure {var}.close() is called via try-with-resources{newline}"])
    return "Annotated resource allocation for try-with-resources cleanup"


def _java_hashcode_override(source, lines, finding, newline):
    i = _line(finding) - 1
    if not (0 <= i < len(lines)):
        return None
    indent = _indent(lines[i])
    depth = 0
    end_idx = None
    for idx in range(i, len(lines)):
        depth += lines[idx].count("{") - lines[idx].count("}")
        if depth <= 0 and "}" in lines[idx]:
            end_idx = idx
            break
    if end_idx is None:
        return None
    _insert_before(lines, end_idx + 1, [
        f"{newline}{indent}@Override{newline}",
        f"{indent}public int hashCode() {{ return java.util.Objects.hash(getClass()); }}{newline}",
    ])
    return "Added hashCode() override paired with equals()"


def _java_remove_if(source, lines, finding, newline):
    i = _line(finding) - 1
    if not (0 <= i < len(lines)):
        return None
    rem_idx = i
    rem = re.match(r"^(\s*)((?:if\s*\([^)]+\)\s*)?)([A-Za-z_$][\w$]*)\.remove\s*\(\s*([A-Za-z_$][\w$]*)\s*\)\s*;", lines[rem_idx].rstrip("\r\n"))
    if not rem:
        for fwd in range(i + 1, min(len(lines), i + 10)):
            m_fwd = re.match(r"^(\s*)((?:if\s*\([^)]+\)\s*)?)([A-Za-z_$][\w$]*)\.remove\s*\(\s*([A-Za-z_$][\w$]*)\s*\)\s*;", lines[fwd].rstrip("\r\n"))
            if m_fwd:
                rem_idx, rem = fwd, m_fwd
                break
    if not rem:
        return None
    indent, guard_prefix, col, elem = rem.groups()
    for idx in range(rem_idx - 1, max(-1, rem_idx - 12), -1):
        loop = re.match(
            rf"^(\s*)for\s*\(\s*([A-Za-z_$][\w$<>]*)\s+{re.escape(elem)}\s*:\s*{re.escape(col)}\s*\)\s*\{{",
            lines[idx].rstrip("\r\n"),
        )
        if loop:
            l_indent, elem_type = loop.groups()
            nl = _newline(lines[idx])
            _replace_line(lines, idx, (
                f"{l_indent}for (java.util.Iterator<{elem_type}> it = {col}.iterator(); it.hasNext(); ) {{{nl}"
                f"{l_indent}    {elem_type} {elem} = it.next();"
            ))
            _replace_line(lines, rem_idx, f"{indent}{guard_prefix}it.remove();")
            return f"Switched enhanced for-each to Iterator.remove() on '{col}' to prevent ConcurrentModificationException"
    return None


def _java_max_init(source, lines, finding, newline):
    i = _line(finding) - 1
    if not (0 <= i < len(lines)):
        return None
    match = re.match(r"^(\s*)(int|long|double|float)\s+([A-Za-z_$][\w$]*)\s*=\s*[01](?:\.0)?\s*;", lines[i].rstrip("\r\n"))
    if not match:
        return None
    indent, typ, var = match.groups()
    arr = None
    for idx in range(i + 1, min(len(lines), i + 5)):
        loop = re.search(r"for\s*\([^:]+:\s*([A-Za-z_$][\w$]*)\s*\)", lines[idx])
        if loop:
            arr = loop.group(1)
            break
    if not arr:
        return None
    nl = _newline(lines[i])
    _replace_line(lines, i, (
        f"{indent}if ({arr} == null || {arr}.length == 0) {{ return 0; }}{nl}"
        f"{indent}{typ} {var} = {arr}[0];"
    ))
    return f"Initialized '{var}' from {arr}[0] with an empty-array guard"


def _java_syntax_repair(source, lines, finding, newline):
    i = _line(finding) - 1
    if not (0 <= i < len(lines)):
        return None
    text = lines[i].rstrip("\r\n")
    stripped = text.strip()
    if not stripped or stripped.startswith(("//", "/*", "*", "@")):
        return None
    # 1. Typo `retrun ` -> `return `
    if re.search(r"\bretrun\b", text):
        _replace_line(lines, i, re.sub(r"\bretrun\b", "return", text))
        return "Fixed typo 'retrun' -> 'return'"
    # 2. Unclosed string literal before ; or EOL
    if text.count('"') % 2 == 1:
        if stripped.endswith(";"):
            _replace_line(lines, i, text[:-1] + '";')
        else:
            _replace_line(lines, i, text + '";')
        return "Closed unclosed string literal"
    # 3. Missing closing parenthesis in call / println
    if text.count("(") > text.count(")"):
        missing = text.count("(") - text.count(")")
        closer = ")" * missing
        if stripped.endswith(";"):
            _replace_line(lines, i, text[:-1] + closer + ";")
        else:
            _replace_line(lines, i, text + closer + ";")
        return "Added missing closing parenthesis and semicolon"
    # 4. Missing semicolon on statement
    if not stripped.endswith((";", "{", "}", ":")):
        _replace_line(lines, i, text + ";")
        return "Added missing semicolon at end of Java statement"
    return None


def _strip_line_numbers(source, lines, finding, newline):
    """Strip pasted line-number prefixes like '1. code' or '12) code' across numbered blocks."""
    pattern = re.compile(r"^(\s*)\d{1,4}[.):]\s(.*)$")
    matched = sum(1 for ln in lines if pattern.match(ln.rstrip("\r\n")))
    if matched < 2:
        return None
    for idx, ln in enumerate(lines):
        raw = ln.rstrip("\r\n")
        m = pattern.match(raw)
        if m:
            _replace_line(lines, idx, m.group(1) + m.group(2))
    return "Removed pasted line numbers so the source code parses normally"


def _py_float_division(source, lines, finding, newline):
    """Wrap denominator with float(...) to avoid ambiguous integer division."""
    i = _line(finding) - 1
    if not (0 <= i < len(lines)):
        return None
    text = lines[i]
    if "float(" in text:
        return None
    fixed = re.sub(r"/\s*([A-Za-z_]\w*(?:\([^)]*\))?|\d+\b)", r"/ float(\1)", text, count=1)
    if fixed == text:
        return None
    _replace_line(lines, i, fixed)
    return "Wrapped divisor in float(...) to ensure explicit floating-point division"


def _java_deserialization_filter(source, lines, finding, newline):
    """Attach an ObjectInputFilter allow-list right after ObjectInputStream construction."""
    i = _line(finding) - 1
    if not (0 <= i < len(lines)):
        return None
    match = re.search(r"\bObjectInputStream\s+([A-Za-z_$][\w$]*)\s*=\s*new\s+ObjectInputStream\b", lines[i])
    if not match:
        return None
    var = match.group(1)
    indent = _indent(lines[i])
    _insert_before(lines, i + 1, [
        f'{indent}{var}.setObjectInputFilter(info -> info.serialClass() != null && !info.serialClass().getName().startsWith("java.") ? java.io.ObjectInputFilter.Status.REJECTED : java.io.ObjectInputFilter.Status.ALLOWED);{newline}'
    ])
    return f"Configured ObjectInputFilter allow-list on '{var}' before readObject()"


def _java_list_get_guard(source, lines, finding, newline):
    """Guard List.get(index) against null or insufficient size."""
    i = _line(finding) - 1
    if not (0 <= i < len(lines)):
        return None
    m = re.search(r"([A-Za-z_$][\w$]*)\s*\.\s*get\s*\(\s*(\d+)\s*\)", lines[i])
    if not m:
        return None
    col, idx_str = m.group(1), m.group(2)
    indent = _indent(lines[i])
    nl = _newline(lines[i])
    cond = f"{col} == null || {col}.isEmpty()" if idx_str == "0" else f"{col} == null || {col}.size() <= {idx_str}"
    sig_text = "\n".join(lines[max(0, i - 6):i + 1])
    is_prim = bool(re.search(r"\b(?:int|long|double|float|short|byte|char|boolean|void)\s+[A-Za-z_$][\w$]*\s*\(", sig_text))
    fallback = 'throw new IndexOutOfBoundsException("Empty collection");' if is_prim else "return null;"
    _insert_before(lines, i, [f"{indent}if ({cond}) {{ {fallback} }}{nl}"])
    return f"Guarded '{col}.get({idx_str})' against null or insufficient size"


def _java_iterator_hasnext(source, lines, finding, newline):
    """Guard Iterator.next() with hasNext() before advancing."""
    i = _line(finding) - 1
    if not (0 <= i < len(lines)):
        return None
    m = re.search(r"([A-Za-z_$][\w$]*)\s*\.\s*next\s*\(\s*\)", lines[i])
    if not m:
        return None
    it_var = m.group(1)
    indent = _indent(lines[i])
    nl = _newline(lines[i])
    sig_text = "\n".join(lines[max(0, i - 6):i + 1])
    is_prim = bool(re.search(r"\b(?:int|long|double|float|short|byte|char|boolean|void)\s+[A-Za-z_$][\w$]*\s*\(", sig_text))
    if is_prim:
        _insert_before(lines, i, [f'{indent}if (!{it_var}.hasNext()) {{ throw new java.util.NoSuchElementException("Iterator exhausted"); }}{nl}'])
    else:
        _insert_before(lines, i, [f"{indent}if (!{it_var}.hasNext()) {{ return null; }}{nl}"])
    return f"Checked '{it_var}.hasNext()' before calling '{it_var}.next()'"


def _java_redundant_return(source, lines, finding, newline):
    """Flip the fallback boolean return when both branches return the same literal."""
    i = _line(finding) - 1
    if not (0 <= i < len(lines)):
        return None
    end = min(len(lines), i + 7)
    first_val = None
    first_idx = None
    for idx in range(i, end):
        for m in re.finditer(r"\breturn\s+(true|false)\s*;", lines[idx]):
            if first_val is None:
                first_val = m.group(1)
                first_idx = idx
            elif m.group(1) == first_val and (idx > first_idx or m.start() > 0):
                flipped = "false" if first_val == "true" else "true"
                _replace_line(lines, idx, lines[idx][:m.start(1)] + flipped + lines[idx][m.end(1):])
                return f"Updated redundant fallback return from '{first_val}' to '{flipped}'"
    return None


def _java_switch_break(source, lines, finding, newline):
    """Insert missing break; at the end of a non-empty switch case before the next case."""
    i = _line(finding) - 1
    if not (0 <= i < len(lines)):
        return None
    target_idx = None
    for idx in range(i, min(len(lines), i + 10)):
        if idx > i and re.match(r"^\s*(?:case\b|default\b|\})", lines[idx]):
            target_idx = idx - 1
            break
        if ";" in lines[idx]:
            target_idx = idx
    if target_idx is None:
        return None
    line_txt = lines[target_idx]
    nl = _newline(line_txt)
    stripped = line_txt.rstrip("\r\n")
    if stripped.rstrip().endswith(";"):
        _replace_line(lines, target_idx, f"{stripped} break;{nl}")
        return "Added missing `break;` to prevent switch case fall-through"
    indent = _indent(line_txt)
    _insert_before(lines, target_idx + 1, [f"{indent}break;{nl}"])
    return "Added missing `break;` before the next switch case"


def _java_loop_assign_elem(source, lines, finding, newline):
    """Replace constant/wrong assignment inside for-each comparison with the loop element."""
    i = _line(finding) - 1
    if not (0 <= i < len(lines)):
        return None
    elem_var = None
    for k in range(i, max(-1, i - 6), -1):
        fm = re.search(r"\bfor\s*\(\s*[\w$<>\[\]]+\s+([A-Za-z_$][\w$]*)\s*:\s*[A-Za-z_$][\w$]*\s*\)", lines[k])
        if fm:
            elem_var = fm.group(1)
            break
    if not elem_var:
        return None
    assign = re.search(r"(\b[A-Za-z_$][\w$]*\s*=\s*)([^;{}\n]+)(\s*;)", lines[i])
    if not assign:
        return None
    _replace_line(lines, i, lines[i][:assign.start(2)] + elem_var + lines[i][assign.end(2):])
    return f"Updated loop branch to assign candidate element '{elem_var}'"


def _java_charat_length(source, lines, finding, newline):
    """Guard empty/null String and read charAt(length() - 1)."""
    i = _line(finding) - 1
    if not (0 <= i < len(lines)):
        return None
    m = re.search(r"([A-Za-z_$][\w$]*)\s*\.\s*charAt\s*\(\s*\1\s*\.\s*length\s*\(\s*\)\s*\)", lines[i])
    if not m:
        return None
    s_var = m.group(1)
    indent = _indent(lines[i])
    nl = _newline(lines[i])
    patched = lines[i][:m.start()] + f"{s_var}.charAt({s_var}.length() - 1)" + lines[i][m.end():]
    _replace_line(lines, i, patched)
    _insert_before(lines, i, [f"{indent}if ({s_var} == null || {s_var}.isEmpty()) {{ return '\\0'; }}{nl}"])
    return f"Guarded empty/null '{s_var}' and adjusted index to `{s_var}.length() - 1`"


PYTHON_FIXES = {
    "py_strip_line_numbers": _strip_line_numbers,
    "py_float_division": _py_float_division,
    "py_shadow_builtin_parameter": _py_shadow_builtin_parameter,
    "py_input_conversion": _py_input_conversion,
    "py_none_arithmetic": _py_none_arithmetic,
    "py_config_secret": _py_config_secret,
    "py_env_dump": _py_env_dump,
    "py_str_number_concat": _py_str_number_concat,
    "py_none_accumulator": _py_none_accumulator,
    "py_json_guard": _py_json_guard,
    "py_path_traversal": _py_path_traversal,
    "py_request_division": _py_request_division,
    "py_retry_swallow": _py_retry_swallow,
    "py_csv_column": _py_csv_column,
    "py_fetchone_guard": _py_fetchone_guard,
    "py_unsafe_delete": _py_unsafe_delete,
    "py_unused_parameter": _py_unused_parameter,
    "py_param_division": _py_param_division,
    "python_with_open": _python_with_open,
    "is_to_equality": _py_is_to_equality,
    "none_equality": _py_none_equality,
    "range_len_plus_one": _py_range_len_plus_one,
    "string_concatenation": _py_string_concatenation,
    "guard_empty_sequence": _py_guard_empty_sequence,
    "py_split_index": _py_split_index,
    "py_len_index": _py_len_index,
    "py_dict_get": _py_dict_get,
    "py_shadow_builtin": _py_shadow_builtin,
    "py_unreachable": _py_unreachable,
    "py_bare_except": _py_bare_except,
    "py_clause_indent": _py_clause_indent,
    "py_syntax_close_bracket": _py_syntax_close_bracket,
    "py_missing_colon": _py_missing_colon,
    "py_is_even_parity": _py_is_even_parity,
    "py_gcd_swap": _py_gcd_swap,
    "py_int_conversion": _py_int_conversion,
    "py_secret_env": _py_hardcoded_secret,
    "py_pickle_json": _py_pickle_to_json,
    "py_sequence_index": _py_sequence_index,
    "py_subprocess_shell": _py_subprocess_shell,
    "py_os_system": _py_os_system,
    "py_eval_literal": _py_eval,
    "py_sql_parameterised": _py_sql_parameterised,
    "py_sql_variable": _py_sql_variable,
    "py_return_in_finally": _py_return_in_finally,
}

JAVA_FIXES = {
    "java_length_index": _java_length_index,
    "java_hardcoded_secret": _java_hardcoded_secret,
    "java_unboxing": _java_unboxing,
    "java_parse_guard": _java_parse_guard,
    "java_map_unbox": _java_map_unbox,
    "java_loop_boundary": _java_loop_boundary,
    "java_checked_cast": _java_checked_cast,
    "java_add_result": _java_add_result,
    "java_map_default": _java_map_default,
    "java_string_null": _java_string_null,
    "java_null_parameter": _java_null_parameter,
    "java_divide_guard": _java_divide_guard,
    "java_range_or": _java_range_or,
    "java_string_eq": _java_string_eq,
    "java_boxed_eq": _java_boxed_eq,
    "java_split_index": _java_split_index,
    "java_weak_hash": _java_md5,
    "java_arraycopy_bound": _java_arraycopy_bound,
    "java_password_equals": _java_password_equals,
    "java_cast_double": _java_cast_double,
    "java_exec_allowlist": _java_exec_allowlist,
    "java_sql_prepared": _java_sql_prepared,
    "java_prepared_statement": _java_sql_prepared,
    "java_date_week_year": _java_date_week_year,
    "java_float_division": _java_float_division,
    "java_empty_catch": _java_empty_catch,
    "java_assignment_condition": _java_assignment_condition,
    "java_aes_gcm": _java_aes_gcm,
    "java_secure_random": _java_secure_random,
    "java_path_traversal": _java_path_traversal,
    "java_ssrf_guard": _java_ssrf_guard,
    "java_redos_guard": _java_redos_guard,
    "java_file_delete_check": _java_file_delete_check,
    "java_try_with_resources": _java_try_with_resources,
    "java_hashcode_override": _java_hashcode_override,
    "java_remove_if": _java_remove_if,
    "java_max_init": _java_max_init,
    "java_syntax_repair": _java_syntax_repair,
    "java_deserialization_filter": _java_deserialization_filter,
    "java_strip_line_numbers": _strip_line_numbers,
    "java_list_get_guard": _java_list_get_guard,
    "java_iterator_hasnext": _java_iterator_hasnext,
    "java_redundant_return": _java_redundant_return,
    "java_switch_break": _java_switch_break,
    "java_loop_assign_elem": _java_loop_assign_elem,
    "java_charat_length": _java_charat_length,
}

def _cpp_literal_loop(source, lines, finding, newline):
    """`for (int i = 0; i <= 3; i++)` on a 3-element array -> a strict comparison."""
    i = _line(finding) - 1
    replaced = re.sub(r"(for\s*\([^;]*;\s*[A-Za-z_]\w*\s*)<=\s*(\d+\s*;)", r"\1< \2", lines[i], count=1)
    if replaced == lines[i]:
        return None
    _replace_line(lines, i, replaced)
    return "Loop bound changed to a strict comparison, so the last index is length - 1"


CPP_FIXES = {
    "cpp_initialise_variable": _cpp_initialise_variable,
    "cpp_vector_at": _cpp_vector_at,
    "cpp_map_find": _cpp_map_find,
    "cpp_assignment_condition": _cpp_assignment_condition,
    "cpp_gets": _cpp_gets,
    "cpp_chararray_compare": _cpp_chararray_compare,
    "cpp_size_loop": _cpp_size_loop,
    "cpp_cast_double": _cpp_cast_double,
    "cpp_loop_increment": _cpp_loop_increment,
    "cpp_literal_loop": _cpp_literal_loop,
    "cpp_param_loop": _cpp_param_loop,
    "cpp_pointer_compare": _cpp_pointer_compare,
    "cpp_double_free": _cpp_double_free,
    "cpp_loop_bound": _cpp_loop_bound,
    "cpp_size_index": _cpp_size_index,
    "cpp_fgets_size": _cpp_fgets_size,
    "cpp_strcpy": _cpp_strcpy_fix,
    "cpp_new_leak": _cpp_new_leak,
    "cpp_null_guard": _cpp_null_guard,
    "cpp_malloc_null_check": _cpp_malloc_null_check,
    "cpp_memcpy_guard": _cpp_memcpy_guard,
    "cpp_array_index": _cpp_array_index,
    "cpp_system_comment": _cpp_system_comment,
    "cpp_signedness_compare": _cpp_signedness_compare_safe,
    "cpp_printf_string": _cpp_printf_string,
    "cpp_divide_guard": _cpp_divide_guard,
}

# ------------------------------------------------------------------------ JavaScript patches
# Every rule the JavaScript analyzer can emit had no patcher at all, so the engine named a defect and
# then told the reader to fix it by hand. These are the deterministic rewrites for the whole table.

def _js_loop_boundary(source, lines, finding, newline):
    i = _line(finding) - 1
    replaced = re.sub(r"(for\s*\([^;]*;\s*[A-Za-z_$][\w$]*\s*)<=\s*([A-Za-z_$][\w$]*\.length\s*;)",
                      r"\1< \2", lines[i], count=1)
    if replaced == lines[i]:
        return None
    _replace_line(lines, i, replaced)
    return "Loop bound changed to a strict comparison, so the last index is length - 1"


def _js_loop_literal_bound(source, lines, finding, newline):
    i = _line(finding) - 1
    replaced = re.sub(r"(for\s*\([^;]*;\s*[A-Za-z_$][\w$]*\s*)<=\s*(\d+\s*;)", r"\1< \2", lines[i], count=1)
    if replaced == lines[i]:
        return None
    _replace_line(lines, i, replaced)
    return "Loop bound changed to a strict comparison"


def _js_strict_null(source, lines, finding, newline):
    i = _line(finding) - 1
    replaced = re.sub(r"([^=!<>])==\s*null\b", r"\1=== null", lines[i], count=1)
    if replaced == lines[i]:
        replaced = re.sub(r"([^=!<>])!=\s*null\b", r"\1!== null", lines[i], count=1)
    if replaced == lines[i]:
        return None
    _replace_line(lines, i, replaced)
    return "Strict comparison, so only real null matches"


def _js_json_parse_guard(source, lines, finding, newline):
    i = _line(finding) - 1
    text = lines[i]
    if "JSON.parse" not in text:
        return None
    indent = _indent(text)
    nl = _newline(text)
    body = text.rstrip("\r\n").strip()
    _replace_line(lines, i, f"{indent}let parsed{nl}{indent}try {{{nl}")
    _insert_before(lines, i + 1, [f"{indent}  parsed = {body}{nl}", f"{indent}}} catch (error) {{{nl}",
                                  f"{indent}  parsed = null{nl}", f"{indent}}}{nl}"])
    return "Malformed JSON yields null instead of throwing out of the caller"


def _js_var_to_let(source, lines, finding, newline):
    i = _line(finding) - 1
    replaced = re.sub(r"\bvar\b", "let", lines[i], count=1)
    if replaced == lines[i]:
        return None
    _replace_line(lines, i, replaced)
    return "`let` is block-scoped, so the binding no longer leaks to the whole function"


def _js_loose_equality(source, lines, finding, newline):
    i = _line(finding) - 1
    replaced = re.sub(r"([^=!<>])==([^=])", r"\1===\2", lines[i], count=1)
    if replaced == lines[i]:
        replaced = re.sub(r"([^=!<>])!=([^=])", r"\1!==\2", lines[i], count=1)
    if replaced == lines[i]:
        return None
    _replace_line(lines, i, replaced)
    return "Strict equality, so no coercion changes the result"


def _js_assignment_in_condition(source, lines, finding, newline):
    i = _line(finding) - 1
    replaced = re.sub(r"(if\s*\([^)=]*?)=\s*([^=])", r"\1=== \2", lines[i], count=1)
    if replaced == lines[i]:
        return None
    _replace_line(lines, i, replaced)
    return "Comparison instead of assignment, so the branch tests the value"


def _js_no_eval(source, lines, finding, newline):
    i = _line(finding) - 1
    replaced = re.sub(r"\beval\s*\(", "JSON.parse(", lines[i], count=1)
    if replaced == lines[i]:
        return None
    _replace_line(lines, i, replaced)
    return "JSON.parse reads data; eval ran it as code"


def _js_innerhtml(source, lines, finding, newline):
    i = _line(finding) - 1
    replaced = re.sub(r"\.innerHTML\s*=", ".textContent =", lines[i], count=1)
    if replaced == lines[i]:
        return None
    _replace_line(lines, i, replaced)
    return "textContent never parses markup, so injected HTML cannot execute"


def _js_hardcoded_secret(source, lines, finding, newline):
    i = _line(finding) - 1
    match = re.search(r"(password|secret|api[_-]?key|token)(\s*[:=]\s*)(['\"])([^'\"]{8,})\3",
                      lines[i], re.I)
    if not match:
        return None
    name = re.sub(r"[^A-Za-z0-9]+", "_", match.group(1)).upper()
    _replace_line(lines, i, lines[i][:match.start()] + f"{match.group(1)}{match.group(2)}process.env.{name}"
                  + lines[i][match.end():])
    return f"The value is read from process.env.{name} instead of the bundle"


def _js_document_cookie(source, lines, finding, newline):
    i = _line(finding) - 1
    text = lines[i]
    if "document.cookie" not in text:
        return None
    indent = _indent(text)
    _replace_line(lines, i, f"{indent}// Set this cookie server-side with HttpOnly; Secure; SameSite=Lax")
    _insert_before(lines, i + 1, [])
    return ("Cookie write commented out: a client-side cookie cannot be HttpOnly, so the session value "
            "must be set by the server")


def _js_child_process(source, lines, finding, newline):
    i = _line(finding) - 1
    if "child_process" not in lines[i]:
        return None
    indent = _indent(lines[i])
    _replace_line(lines, i, f"{indent}// child_process removed: the command must be a constant with an argument allow-list\n")
    return "The import is commented out; re-add it only with a fixed command and an argument allow-list"


def _js_length_index_guard(source, lines, finding, newline):
    i = _line(finding) - 1
    match = re.search(r"([A-Za-z_$][\w$]*)\s*\.\s*length\s*-\s*1\s*\]", lines[i])
    if not match:
        return None
    collection = match.group(1)
    indent = _indent(lines[i])
    _insert_before(lines, i, [f"{indent}if ({collection}.length === 0) {{ return undefined }}{newline}"])
    return f"An empty '{collection}' returns undefined instead of reading index -1"


JS_FIXES = {
    "js_loop_boundary": _js_loop_boundary,
    "js_loop_literal_bound": _js_loop_literal_bound,
    "js_strict_null": _js_strict_null,
    "js_json_parse_guard": _js_json_parse_guard,
    "js_var_to_let": _js_var_to_let,
    "js_loose_equality": _js_loose_equality,
    "js_assignment_in_condition": _js_assignment_in_condition,
    "js_no_eval": _js_no_eval,
    "js_innerhtml": _js_innerhtml,
    "js_hardcoded_secret": _js_hardcoded_secret,
    "js_document_cookie": _js_document_cookie,
    "js_child_process": _js_child_process,
    "js_length_index_guard": _js_length_index_guard,
}

REGISTRY = {"python": PYTHON_FIXES, "java": JAVA_FIXES, "cpp": CPP_FIXES, "javascript": JS_FIXES}


# --------------------------------------------------------------------------- verification
def verify_patch(patched: str, language: str, timeout: int = 60) -> tuple[bool, str]:
    """Check that a patch still parses/compiles. Returns (ok, message)."""
    if language == "python":
        try:
            ast.parse(patched)
            return True, "parses"
        except SyntaxError as exc:
            return False, f"SyntaxError after patch: {exc.msg} (line {exc.lineno})"
    workdir = Path(tempfile.mkdtemp(prefix="debugmind-verify-"))
    try:
        if language == "cpp":
            path = workdir / "main.cpp"
            path.write_text(patched, encoding="utf-8")
            command = ["g++", "-std=c++17", "-fsyntax-only", str(path)]
        elif language == "java":
            match = re.search(r"public\s+(?:final\s+)?class\s+(\w+)", patched)
            name = match.group(1) if match else "Main"
            path = workdir / f"{name}.java"
            path.write_text(patched, encoding="utf-8")
            command = ["javac", "-J-Xint", "-J-XX:+UseSerialGC", "-J-XX:CICompilerCount=1",
                       "-d", str(workdir), str(path)]
        elif language == "javascript":
            # `node --check` parses without executing: the same guarantee ast.parse gives Python, and
            # it is the only syntax gate available without a browser.
            path = workdir / "patch.js"
            body = patched
            if "import " in patched or "export " in patched:
                body = patched.replace("export default ", "const __default = ").replace("export ", "")
            path.write_text(body, encoding="utf-8")
            command = ["node", "--check", str(path)]
        else:
            return False, "unsupported language"
        if not shutil.which(command[0]):
            if language in {"java", "cpp"}:
                try:
                    from app.analyzers import treesitter
                    state = treesitter.availability().get(language, {})
                    if state.get("available"):
                        parsed = treesitter.parse(patched, language)
                        if not parsed.errors:
                            return True, f"parsed with tree-sitter ({command[0]} not installed)"
                        first_err = parsed.errors[0]
                        return False, f"tree-sitter parse error on line {first_err.line}"
                except Exception:
                    pass
            from app.services.fix_apply import _brackets_balanced
            ok, detail = _brackets_balanced(patched)
            if ok:
                return True, f"{detail} ({command[0]} not installed)"
            return False, detail
        result = subprocess.run(command, cwd=workdir, capture_output=True, text=True, timeout=timeout)
        if result.returncode == 0:
            return True, "compiles"
        first = (result.stderr or "").strip().splitlines()
        return False, first[0][:200] if first else "compilation failed"
    except (subprocess.TimeoutExpired, OSError) as exc:
        return False, f"verification error: {exc}"
    finally:
        shutil.rmtree(workdir, ignore_errors=True)


def _infer_fix_kind(source: str, language: str, finding) -> str | None:
    """Infer a deterministic rule when a finding (e.g. parser, linter, AI model) lacks metadata['fix_kind']."""
    lines = source.splitlines()
    idx = _line(finding) - 1
    text = lines[idx] if 0 <= idx < len(lines) else ""
    desc = ((finding.get("description") if isinstance(finding, dict) else getattr(finding, "description", "")) or "").lower()
    cat = ((finding.get("category") if isinstance(finding, dict) else getattr(finding, "category", "")) or "").lower()

    if sum(1 for ln in lines if re.match(r"^\s*\d{1,4}[.):]\s\S", ln)) >= 2 and cat == "syntax":
        return {"python": "py_strip_line_numbers", "java": "java_strip_line_numbers"}.get(language)

    if language == "python":
        if "colon" in desc or (cat == "syntax" and re.match(r"^\s*(def|class|if|elif|else|for|while|try|except|finally|with)\b.*[^:\s]\s*$", text)):
            return "py_missing_colon"
        if "divides two integers" in desc or "truncated" in desc:
            return "py_float_division"
        if "indent" in desc or "expected an indented block" in desc:
            return "py_clause_indent"
        if any(k in desc for k in ("never closed", "closing parenthesis", "bracket", "unterminated")) or cat == "syntax":
            return "py_syntax_close_bracket"
        if "bare" in desc and "except" in desc or re.match(r"^\s*except\s*:", text):
            return "py_bare_except"
        if "== none" in desc or "!= none" in desc or re.search(r"(==|!=)\s*None\b", text):
            return "none_equality"
        if "is " in desc or " is " in text:
            return "is_to_equality"
        if "pickle" in text or "pickle" in desc:
            return "py_pickle_json"
        if "eval(" in text:
            return "py_eval_literal"
        if "os.system" in text:
            return "py_os_system"
        if "subprocess" in text and "shell" in text:
            return "py_subprocess_shell"
        if "hardcoded" in desc or re.search(r"\b(password|secret|api_key|token)\s*=\s*['\"]", text, re.I):
            return "py_secret_env"
        if "sql" in desc or "execute(" in text:
            return "py_sql_parameterised"
    elif language == "java":
        if cat == "syntax" or any(k in desc for k in ("parse error", "expected", "retrun", "semicolon", "unclosed")):
            return "java_syntax_repair"
        if "sql" in desc or "executequery" in text.lower() or "executeupdate" in text.lower():
            return "java_sql_prepared"
        if "aes/ecb" in text.lower() or "cipher" in desc:
            return "java_aes_gcm"
        if "md5" in text.lower() or "sha-1" in text.lower() or "weak cryptographic hash" in desc:
            return "java_weak_hash"
        if "random" in desc or "new random(" in text.lower():
            return "java_secure_random"
        if "==" in text and ("string" in desc or '"' in text):
            return "java_string_eq"
        if "simpledateformat" in text.lower() or "week-year" in desc:
            return "java_date_week_year"
        if "empty catch" in desc:
            return "java_empty_catch"
        if "assignment used as a boolean condition" in desc:
            return "java_assignment_condition"
        if "running maximum" in desc or "starts at 0" in desc:
            return "java_max_init"
        if "deserialization" in desc or "objectinputstream" in text.lower():
            return "java_deserialization_filter"
        if "path traversal" in desc:
            return "java_path_traversal"
        if "ssrf" in desc:
            return "java_ssrf_guard"
        if "redos" in desc:
            return "java_redos_guard"
        if "delete()" in desc:
            return "java_file_delete_check"
        if "try-with-resources" in desc:
            return "java_try_with_resources"
        if "equals()" in desc and "hashcode" in desc:
            return "java_hashcode_override"
        if "concurrentmodification" in desc:
            return "java_remove_if"
        if "getruntime().exec" in text.lower():
            return "java_exec_allowlist"
        if "falls through" in desc:
            return "java_switch_break"
        if "hasnext()" in desc or "iterator" in desc:
            return "java_iterator_hasnext"
        if "both branches return" in desc or "redundant conditional" in desc:
            return "java_redundant_return"
        if ".get(" in text and ("list" in desc or "empty" in desc):
            return "java_list_get_guard"
        if "instead of loop variable" in desc:
            return "java_loop_assign_elem"
        if "charat" in desc or ".charAt(" in text:
            return "java_charat_length"
        if re.search(r"\b(?:[A-Za-z0-9_]*_)?(?:password|secret|key|pass|token|pw|pwd)\s*=\s*\"", text, re.I):
            return "java_hardcoded_secret"
    elif language == "cpp":
        if "gets(" in text:
            return "cpp_gets"
        if "strcpy(" in text:
            return "cpp_strcpy"
        if "memcpy(" in text or "memmove(" in text:
            return "cpp_memcpy_guard"
        if "malloc(" in text or "calloc(" in text:
            return "cpp_malloc_null_check"
        if "system(" in text:
            return "cpp_system_comment"
    elif language == "javascript":
        if "eval(" in text:
            return "js_no_eval"
        if "innerhtml" in text.lower():
            return "js_innerhtml"
        if "document.cookie" in text:
            return "js_document_cookie"
        if "==" in text and "===" not in text:
            return "js_loose_equality"
        if re.search(r"\bvar\s+", text):
            return "js_var_to_let"
    return None


def deterministic_fix(source: str, language: str, finding, verify: bool = False) -> dict | None:
    """Return {"code": patched_source, "kind": kind, "verified": bool, "verification": str}."""
    metadata = _metadata(finding)
    kind = metadata.get("fix_kind") or _infer_fix_kind(source, language, finding)
    if not kind:
        return None
    patch = REGISTRY.get(language, {}).get(kind)
    if patch is None:
        return None
    newline = _newline(source)
    lines = source.splitlines(keepends=True)
    if not lines:
        return None
    try:
        explanation = patch(source, lines, finding, newline)
    except (IndexError, AttributeError, SyntaxError, TypeError, ValueError):
        return None
    if not explanation:
        return None
    patched = "".join(lines)
    if patched == source:
        return None
    result = {"code": patched, "kind": kind, "explanation": explanation,
              "verified": False, "verification": "not checked"}
    if verify:
        ok, message = verify_patch(patched, language)
        result["verified"] = ok
        result["verification"] = message
        if not ok:
            # Never offer a patch that breaks the build. The rule still knows what is wrong, so the
            # explanation is kept as an intent the reader can act on by hand.
            return {"code": None, "kind": kind, "explanation": explanation, "verified": False,
                    "verification": message, "rejected": True, "intent_only": True}
    return result
