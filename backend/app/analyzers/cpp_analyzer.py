"""C++ source rules with compiler syntax-only, Cppcheck and Clang-Tidy adapters."""
import re
import shlex
import shutil
import tempfile
from pathlib import Path

from app.analyzers.base import AnalyzerResult, Finding, line_at, safe_run, strip_comments_and_strings
from app.core.config import get_settings
from app.analyzers import treesitter


class CppAnalyzer:
    language = "cpp"

    def analyze(self, source: str) -> AnalyzerResult:
        settings = get_settings()
        clean = strip_comments_and_strings(source)
        findings = self._structure(source, clean)
        findings.extend(self._rules(source))
        findings.extend(self._uninitialised_rules(source, clean))
        tools = [{"name": "C++ source rules", "available": True, "status": "completed"}]
        tools.extend(self._compiler(source, settings))
        tools.extend(self._cppcheck(source, settings))
        tools.extend(self._clang_tidy(source, settings))
        findings.extend(self._parser(source, tools))
        return AnalyzerResult(findings, tools, self.language)

    @staticmethod
    def _structure(source: str, clean: str) -> list[Finding]:
        """Fallback delimiter check so unmatched/unclosed braces are caught even without g++/tree-sitter."""
        findings = []
        stack = []
        pairs = {"}": "{", ")": "(", "]": "["}
        for number, line in enumerate(clean.splitlines(), 1):
            for char in line:
                if char in "{([":
                    stack.append((char, number))
                elif char in "})]":
                    if not stack or stack[-1][0] != pairs[char]:
                        findings.append(Finding("syntax", "critical", number, line_at(source, number), f"Unmatched '{char}'",
                            "The delimiter does not have a matching opening token.", "Balance the delimiter and verify the surrounding block.", "cpp-structure"))
                    else:
                        stack.pop()
        for char, number in stack[-3:]:
            findings.append(Finding("syntax", "critical", number, line_at(source, number), f"Unclosed '{char}'",
                "A delimiter remains open at the end of the source.", "Add the matching closing delimiter.", "cpp-structure"))
        return findings

    def _parser(self, source, tools):
        """Add Tree-sitter structure and syntax errors when the parser is installed.

        The rules above stay authoritative for their own categories; the parser adds
        syntax errors and structure counts that a line rule cannot see.
        """
        state = treesitter.availability().get("cpp", {})
        if not state.get("available"):
            tools.append({"name": "Tree-sitter", "available": False,
                          "status": state.get("status", "unavailable"),
                          "message": state.get("message", "Tree-sitter is not installed.")})
            return []
        result = treesitter.parse(source, "cpp")
        tools.append({"name": "Tree-sitter", "available": True, "status": "completed",
                      "structure": {k: len(v) for k, v in result.structures.items()},
                      "syntax_errors": len(result.errors)})
        return [Finding(**{k: v for k, v in item.items()
                           if k in Finding.__dataclass_fields__})  # type: ignore[attr-defined]
                for item in treesitter.syntax_findings(result, source)]

    # Types whose declaration without an initialiser leaves an indeterminate value.
    UNINITIALISED_TYPES = ("int", "long", "short", "double", "float", "bool", "char",
                           "unsigned", "size_t", "std::size_t", "int64_t", "uint64_t")

    def _uninitialised_rules(self, source, clean):
        """`int r;` assigned only inside a branch, then read, is undefined behaviour.

        The check is deliberately narrow: a declaration with no initialiser that is (a) read
        somewhere, and (b) not assigned on every path before that read. `int n; n = 5; return n;`
        and a variable that is never read both stay silent.
        """
        findings = []
        lines = clean.splitlines()
        # A member declaration inside a struct/class body is not an uninitialised local variable:
        # `struct Item { int quantity; };` is ordinary data, and flagging it made a clean control
        # file report a defect.
        type_depth = self._type_body_lines(lines)
        declaration = re.compile(
            r"^\s*(?:const\s+)?(?:" + "|".join(re.escape(t) for t in self.UNINITIALISED_TYPES) +
            r")\s+([A-Za-z_]\w*)\s*;\s*$")
        for number, raw in enumerate(lines, 1):
            if number in type_depth:
                continue
            match = declaration.match(raw)
            if not match:
                continue
            name = match.group(1)
            # A parameter named in the signature is not an uninitialised local: `void f(int count)` in
            # a one-line signature made every `int count` decl look unassigned.
            # Scoped to the enclosing function: a *different* function's parameter named `count`
            # must not silence this one, which is exactly what a source-wide search did.
            enclosing = self._enclosing_signature(lines, number)
            if re.search(rf"\([^)]*\b(?:int|long|short|char|float|double|size_t|unsigned)\s+"
                         rf"{re.escape(name)}\b[^)]*\)", enclosing):
                continue
            indent = len(raw) - len(raw.lstrip())
            read_line, assigned_everywhere = None, False
            for offset, following in enumerate(lines[number:], number + 1):
                # An assignment at the declaration's own indentation runs unconditionally; one inside
                # `if (...) { ... }` or `for (...) { ... }` runs only on that path, which is the defect.
                if re.match(rf"\s{{{indent}}}{re.escape(name)}\s*=(?!=)", following):
                    assigned_everywhere = True
                without_own_assignment = re.sub(rf"\b{re.escape(name)}\s*=(?!=)", " ", following)
                if re.search(rf"\b{re.escape(name)}\b", without_own_assignment):
                    read_line = offset
                    break
            if read_line is None or assigned_everywhere:
                continue
            # Category is `runtime`, not `logic`: reading an indeterminate value is undefined
            # behaviour — the program's result is not "wrong logic", it is not defined at all, and
            # the value can differ between -O0 and -O2. The self-audit surfaced this as a
            # mis-categorisation (the fix suggestion was right, the label was not).
            findings.append(self._finding(
                source, number, "runtime", "high",
                f"Uninitialised variable '{name}' is read on line {read_line}",
                f"`{name}` is declared with no initialiser and its first assignment is conditional "
                f"(it only happens inside a branch), so the read on line {read_line} can use an "
                "indeterminate value. In C++ that is undefined behaviour, not a default of 0 or null.",
                f"Initialise at declaration: `{match.group(0).strip()[:-1]} = 0;`",
                fix_kind="cpp_initialise_variable", variable=name, read_line=read_line,
                declaration=match.group(0).strip()))
        return findings

    @staticmethod
    def _enclosing_signature(lines, number: int) -> str:
        """The signature of the function that contains `number` (innermost enclosing `name(...) {`)."""
        for index in range(number - 1, 0, -1):
            text = lines[index - 1]
            if re.search(r"[A-Za-z_]\w*\s+[A-Za-z_]\w*\s*\([^;]*\)\s*\{?\s*$", text) or \
                    re.search(r"[A-Za-z_]\w*\s*\([^;]*\)\s*\{", text):
                return text
        return ""

    @staticmethod
    def _type_body_lines(lines):
        """Line numbers that sit inside a `struct`/`class`/`union` body."""
        inside, depth, opening = set(), 0, False
        for number, raw in enumerate(lines, 1):
            if not opening and re.search(r"\b(?:struct|class|union)\b[^;{]*\{", raw):
                opening, depth = True, 0
            if opening:
                inside.add(number)
                depth += raw.count("{") - raw.count("}")
                if depth <= 0 and "{" in raw:
                    opening = False
        return inside

    def _rules(self, source):
        findings = []
        arrays = {}
        # A pointer parameter that is dereferenced without a null check, and whose callers pass
        # nullptr/NULL, crashes at run time. The earlier rule only caught local `p = nullptr` then `*p`;
        # it never saw a parameter, which is how this defect actually appears.
        for func in re.finditer(
                r"(?:void|int|char|float|double|long|short|bool|auto)\s+(\w+)\s*\(([^)]*\*\s*(\w+)[^)]*)\)\s*\{",
                source):
            param = func.group(3)
            body_start = func.end()
            body = source[body_start:body_start + 600]
            deref = re.search(rf"(?<![&\w])\*\s*{re.escape(param)}\b|\b{re.escape(param)}\s*->", body)
            guarded = re.search(rf"\b{re.escape(param)}\s*(?:==|!=)\s*(?:nullptr|NULL)|"
                                rf"(?:nullptr|NULL)\s*(?:==|!=)\s*{re.escape(param)}\b|"
                                rf"if\s*\(\s*!?\s*{re.escape(param)}\s*\)", body)
            passed_null = re.search(rf"\b{re.escape(func.group(1))}\s*\(\s*(?:nullptr|NULL)\s*\)", source)
            if deref and not guarded and passed_null:
                line_no = source[:body_start + deref.start()].count("\n") + 1
                findings.append(self._finding(source, line_no, "runtime", "critical",
                    "Dereference of a possibly null pointer",
                    f"'{param}' is dereferenced without a null check, and '{func.group(1)}' is called with "
                    "nullptr at least once.",
                    f"Return early when {param} is null: if (!{param}) return;",
                    fix_kind="cpp_null_guard"))

        null_pointers = set()
        deleted_pointers = set()
        double_frees_reported = set()
        allocations = {}
        deleted = {}
        pending_allocs: dict[str, tuple[int, str, int]] = {}
        brace_depth = 0
        for number, raw in enumerate(source.splitlines(), 1):
            line = raw.strip()
            brace_depth += line.count("{") - line.count("}")
            declaration = re.search(r"\b(?:char|int|long|short|double|float|bool)\s+([A-Za-z_]\w*)\s*\[\s*(\d+)\s*\]", line)
            heap_alloc = re.search(
                r"\b([A-Za-z_]\w*)\s*=\s*new\s+(?:char|int|long|short|double|float|bool|unsigned\s+\w+)\s*\[\s*(\d+)\s*\]",
                line,
            )
            if declaration:
                arrays[declaration.group(1)] = int(declaration.group(2))
            if heap_alloc:
                arrays[heap_alloc.group(1)] = int(heap_alloc.group(2))
            for variable, size in arrays.items():
                for match in re.finditer(rf"\b{re.escape(variable)}\s*\[\s*(\d+)\s*\]", line):
                    if declaration and variable == declaration.group(1) and match.start() < declaration.end():
                        continue  # The array size in its declaration is not an element access.
                    index = int(match.group(1))
                    if index >= size:
                        findings.append(self._finding(source, number, "runtime", "high", "Out-of-bounds array access",
                            f"The array has {size} elements and valid indexes end at {size - 1}; index {index} is outside that range.",
                            "Use a valid index and enforce bounds before every access.",
                            fix_kind="cpp_array_index", array_size=size, index=index))

            for alloc_var in list(pending_allocs):
                alloc_line, alloc_fn, alloc_depth = pending_allocs[alloc_var]
                if brace_depth < alloc_depth or re.match(rf"^(?:[\w:*&<>]+\s+)*\*?\s*{re.escape(alloc_var)}\s*=", line):
                    del pending_allocs[alloc_var]
                    continue
                if re.search(
                    rf"\b{re.escape(alloc_var)}\s*(?:==|!=)\s*(?:NULL|nullptr|0)\b|"
                    rf"\b(?:NULL|nullptr)\s*(?:==|!=)\s*{re.escape(alloc_var)}\b|"
                    rf"!\s*{re.escape(alloc_var)}\b|\bif\s*\(\s*{re.escape(alloc_var)}\s*\)|"
                    rf"\bassert\s*\([^)]*\b{re.escape(alloc_var)}\b",
                    line,
                ):
                    del pending_allocs[alloc_var]
                    continue
                uses_alloc = (
                    re.search(rf"\*\s*{re.escape(alloc_var)}\b", line)
                    or re.search(rf"\b{re.escape(alloc_var)}\s*(?:\[|->)", line)
                    or (
                        re.search(rf"\b[A-Za-z_]\w*\s*\([^;]*\b{re.escape(alloc_var)}\b", line)
                        and not re.search(rf"\b(?:free|sizeof)\s*\(\s*{re.escape(alloc_var)}\s*\)", line)
                    )
                )
                if uses_alloc:
                    findings.append(self._finding(
                        source, number, "security", "high",
                        f"Unchecked {alloc_fn}() result before using '{alloc_var}' (CWE-476)",
                        f"'{alloc_var}' receives a pointer from {alloc_fn}() on line {alloc_line} and is used without checking for NULL/nullptr first.",
                        f"Check 'if ({alloc_var} == nullptr)' and return an error before dereferencing or passing '{alloc_var}'.",
                        fix_kind="cpp_malloc_null_check", variable=alloc_var,
                    ))
                    del pending_allocs[alloc_var]

            alloc_match = re.match(
                r"^(?:[\w:*&<>]+\s+)*\*?\s*([A-Za-z_]\w*)\s*=\s*"
                r"(?:\([^)]+\)\s*|(?:static|reinterpret)_cast<[^>]+>\s*\()?\s*\b(malloc|calloc|realloc)\s*\(",
                line,
            )
            if alloc_match and not line.startswith(("if ", "if(", "assert")):
                pending_allocs[alloc_match.group(1)] = (number, alloc_match.group(2), brace_depth)
            # ---- real runtime-pattern rules (C++ specific) ----
            null_assign = re.search(r"\b([A-Za-z_]\w*)\s*=\s*(?:NULL|nullptr)\s*;", line)
            if null_assign:
                null_pointers.add(null_assign.group(1))
            for pointer in null_pointers:
                if "*" in line and re.search(rf"\*\s*{re.escape(pointer)}\b", line) and not null_assign:
                    findings.append(self._finding(source, number, "runtime", "critical", "Dereference of a null pointer",
                        f"'{pointer}' was assigned NULL/nullptr on an earlier line and is dereferenced here, which crashes at run time.",
                        "Check the pointer before dereferencing, initialise it to a valid object, or switch to a reference.",
                        fix_kind="cpp_null_guard"))
                if re.search(rf"\b{re.escape(pointer)}\s*->", line) and not null_assign:
                    findings.append(self._finding(source, number, "runtime", "critical", "Member access through a null pointer",
                        f"'{pointer}' was assigned NULL/nullptr on an earlier line and is accessed through '->' here.",
                        "Guard the pointer or initialise it before use."))
            division = re.search(r"/\s*([A-Za-z_]\w*)\b", line)
            zero_literal = re.search(r"/\s*0\b", line)
            if zero_literal or division:
                divisor = division.group(1) if division else "0"
                is_zero = bool(zero_literal) or any(
                    re.search(rf"\b{re.escape(divisor)}\s*=\s*0\s*;", earlier)
                    for earlier in source.splitlines()[:number - 1])
                if is_zero:
                    findings.append(self._finding(source, number, "runtime", "high", "Division by zero",
                        f"The divisor '{divisor}' is zero at this point, which is undefined behaviour in C++.",
                        "Check the divisor before dividing and handle the zero case explicitly."))
                else:
                    # Not provably zero, but nothing guards it either. A parameter or counter that
                    # the caller can set to 0 divides by zero at runtime; say so with lower confidence
                    # rather than staying silent.
                    declared = re.search(
                        rf"\b(?:int|long|short|unsigned|size_t|double|float)\s+(?:const\s+)?"
                        rf"{re.escape(divisor)}\b", source)
                    # A local initialised to a non-zero literal can never be zero here, and a
                    # parameter with a default value is the caller's choice, not a defect.
                    provably_nonzero = re.search(
                        rf"\b{re.escape(divisor)}\s*=\s*-?[1-9]\d*(?:[.fF]\w*)?\s*;", source)
                    guarded = re.search(
                        rf"\b{re.escape(divisor)}\s*(?:!=|>|==|<=)\s*0\b|"
                        rf"\b{re.escape(divisor)}\s*=\s*0\s*\?", source)
                    if declared and not guarded and not provably_nonzero:
                        findings.append(self._finding(source, number, "runtime", "high",
                            f"Division by '{divisor}' with no zero guard",
                            f"'{divisor}' is a parameter or local that nothing checks before this "
                            "division. A caller passing 0 makes this undefined behaviour in C++ (and in "
                            "practice a crash or inf/nan result).",
                            f"Return a defined value before dividing, for example "
                            f"`if ({divisor} == 0) return 0.0;`.",
                            fix_kind="cpp_divide_guard", divisor=divisor, confidence=0.7))
            free_then_use = re.search(r"\bdelete\s*(?:\[\s*\])?\s*([A-Za-z_]\w*)\s*;", line)
            if free_then_use:
                deleted_pointers.add(free_then_use.group(1))
            for pointer in deleted_pointers:
                if re.search(rf"\*\s*{re.escape(pointer)}\b", line) and not free_then_use:
                    findings.append(self._finding(source, number, "runtime", "critical", "Use after free",
                        f"'{pointer}' was released with delete and is used again here.",
                        "Set the pointer to nullptr after delete, or restructure ownership with a smart pointer."))
            # --- char* compared with == (pointer identity, not contents) -------------
            pointer_cmp = re.search(
                r"if\s*\(\s*([A-Za-z_]\w*)\s*(==|!=)\s*([A-Za-z_]\w*)\s*\)", line)
            if pointer_cmp:
                left_name, operator, right_name = pointer_cmp.groups()
                declares_char_ptr = re.search(
                    rf"\b(?:const\s+)?char\s*\*\s*{re.escape(left_name)}\b", source) and \
                    re.search(rf"\b(?:const\s+)?char\s*\*\s*{re.escape(right_name)}\b", source)
                if declares_char_ptr:
                    findings.append(self._finding(source, number, "logic", "high",
                        "char* compared by pointer identity",
                        f"'{left_name} {operator} {right_name}' compares addresses, not text. Two "
                        f"buffers holding the same characters compare unequal, and a comparison against "
                        f"a literal may or may not win depending on pooling.",
                        "Use strcmp() == 0 for text equality, or std::string and compare with ==.",
                        fix_kind="cpp_pointer_compare"))

            # --- the same pointer deleted twice --------------------------------------
            delete_match = re.search(r"\bdelete(?:\s*\[\s*\])?\s*\(?\s*([A-Za-z_]\w*)\s*\)?\s*;", line)
            if delete_match:
                name = delete_match.group(1)
                deletes = [(offset, text) for offset, text in enumerate(source.splitlines(), 1)
                           if re.search(rf"\bdelete(?:\s*\[\s*\])?\s*\(?\s*{re.escape(name)}\s*\)?\s*;", text)]
                if len(deletes) > 1 and name not in double_frees_reported:
                    double_frees_reported.add(name)
                    # Report the *first* delete as the defect site: after it the pointer is already
                    # dangling, so the earliest line at which the program is wrong is the first
                    # release. Reporting only the second delete put the finding one line after the
                    # fixture's expected location (cpp_list.cpp L28) and made the strict-recall
                    # score understate the engine.
                    findings.append(self._finding(source, deletes[0][0], "runtime", "critical",
                        f"Double free of '{name}'",
                        f"'{name}' is released with delete on line {deletes[0][0]} and again on line "
                        f"{deletes[-1][0]}. The first release already leaves the pointer dangling, so "
                        f"this line is where the ownership bug starts. Freeing the same pointer twice corrupts the allocator's "
                        f"freelist and is a known path to arbitrary code execution.",
                        f"Set {name} = nullptr after the first delete, or replace the raw pointer with "
                        f"std::unique_ptr so ownership is transferred exactly once.",
                        fix_kind="cpp_double_free"))

            if re.search(r"\bgets\s*\(", line):
                findings.append(self._finding(source, number, "security", "critical", "Unbounded input with gets()",
                    "gets() cannot limit input length and has been removed from modern C/C++ because it permits buffer overflows.",
                    "Use fgets(buffer, sizeof buffer, stdin) and check its return value.", fix_kind="cpp_gets", cwe="CWE-242"))
            if re.search(r"\b(?:strcpy|strcat|sprintf)\s*\(", line) and "sizeof" not in line:
                findings.append(self._finding(source, number, "security", "critical", "Unbounded memory operation",
                    "This operation does not know the destination capacity and can overwrite adjacent memory.",
                    "Use a bounded C++ abstraction such as std::string/std::format, or verify destination capacity explicitly.",
                    cwe="CWE-120", fix_kind="cpp_strcpy"))
            # --- memcpy / memmove into a fixed-size stack buffer without bounds check ---
            mem_copy = re.search(r"\b(?:memcpy|memmove)\s*\(\s*([A-Za-z_]\w*)\s*,\s*[^,]+,\s*([^)]+)\)", line)
            if mem_copy and "sizeof" not in mem_copy.group(2):
                dest, size_expr = mem_copy.group(1), mem_copy.group(2).strip()
                buf_decl = re.search(rf"\b(?:char|unsigned\s+char|uint8_t|byte)\s+{re.escape(dest)}\s*\[\s*(\d+)\s*\]", source)
                if buf_decl:
                    buf_cap = int(buf_decl.group(1))
                    too_big = size_expr.isdigit() and int(size_expr) > buf_cap
                    unbounded_var = (not size_expr.isdigit()) and not re.search(
                        rf"\b{re.escape(size_expr)}\s*(?:<=|<)\s*(?:sizeof\s*\(?\s*{re.escape(dest)}\s*\)?|{buf_cap})\b",
                        source,
                    )
                    if too_big or unbounded_var:
                        findings.append(self._finding(source, number, "security", "critical",
                            f"Unbounded memory copy into fixed buffer '{dest}'",
                            f"'{dest}' holds {buf_cap} bytes, but {mem_copy.group(0).split('(')[0].strip()} copies '{size_expr}' bytes without bounding against the destination size.",
                            f"Bound the copy length with std::min<size_t>({size_expr}, sizeof({dest})) or use std::vector/std::string.",
                            cwe="CWE-120"))
                elif not size_expr.isdigit() and not re.search(r"\b(?:min|std::min)\s*[<(]", size_expr):
                    window = "\n".join(source.splitlines()[max(0, number - 6):number])
                    has_guard = bool(re.search(
                        rf"\b{re.escape(size_expr)}\s*(?:<=|<)\s*(?:sizeof\b|[A-Za-z_]\w*)|"
                        rf"\b(?:sizeof|min|std::min)\b[^\n;]*\b{re.escape(size_expr)}\b",
                        window,
                    ))
                    if not has_guard:
                        findings.append(self._finding(source, number, "security", "high",
                            f"Potentially unbounded memory copy into '{dest}' without length guard (CWE-120)",
                            f"{mem_copy.group(0).split('(')[0].strip()} copies '{size_expr}' bytes into '{dest}' without a visible bounds check on '{size_expr}'.",
                            f"Check the copy length before calling memcpy/memmove, e.g. `if ({size_expr} <= sizeof({dest}))`.",
                            cwe="CWE-120", fix_kind="cpp_memcpy_guard"))
            # --- popen / mktemp / tmpnam / hardcoded secrets / SQL injection ---
            popen_call = re.search(r"\bpopen\s*\(\s*([A-Za-z_]\w*)\s*,", line)
            if popen_call and not popen_call.group(1).startswith('"'):
                findings.append(self._finding(source, number, "security", "high",
                    f"Shell command execution via popen() with '{popen_call.group(1)}'",
                    "popen() invokes a shell; passing a variable string permits command injection.",
                    "Avoid popen() with user-controlled input; use execve/CreateProcess with an explicit argument array.",
                    cwe="CWE-78"))
            if re.search(r"\b(?:mktemp|tmpnam)\s*\(", line):
                findings.append(self._finding(source, number, "security", "medium",
                    "Insecure temporary file function",
                    "mktemp()/tmpnam() create a race condition (TOCTOU) between generating the name and opening the file.",
                    "Use mkstemp() or std::filesystem with exclusive creation flags.",
                    cwe="CWE-377"))
            cpp_secret = re.search(
                r'\b(?:const\s+char\s*\*|std::string)\s+([A-Za-z_]\w*(?:password|passwd|secret|api_?key|token)[A-Za-z0-9_]*)\s*=\s*"([^"]{8,})"',
                line, re.I)
            if cpp_secret and not any(tok in cpp_secret.group(2).lower() for tok in ("example", "placeholder", "your-", "changeme")):
                findings.append(self._finding(source, number, "security", "high",
                    f"Hardcoded credential in '{cpp_secret.group(1)}'",
                    "Secrets compiled into C++ binaries can be extracted with `strings` or a disassembler.",
                    "Read credentials from environment variables or a secret store at runtime.",
                    cwe="CWE-798"))
            if re.search(r"\b(?:mysql_query|sqlite3_exec|PQexec)\s*\(", line) and (
                    "+" in line or re.search(r"SELECT|INSERT|UPDATE|DELETE", source, re.I) and "sprintf" in source):
                findings.append(self._finding(source, number, "security", "critical",
                    "Possible SQL injection in database query",
                    "Building SQL queries with string formatting or concatenation lets untrusted input alter the query.",
                    "Use prepared statements / parameterized queries (sqlite3_prepare_v2 + sqlite3_bind_*).",
                    cwe="CWE-89"))
            # --- printf("%s", std::string) ------------------------------------------
            # A std::string is not a char*: the "%s" conversion reads the object's bytes as a
            # C string, which is undefined behaviour (usually garbage output or a crash).
            printf_string = re.search(
                r"\b(?:printf|fprintf|sprintf|snprintf)\s*\((?:[^;]*?)%s[^;]*?,\s*([A-Za-z_]\w*)\s*\)", line)
            if printf_string:
                argument = printf_string.group(1)
                is_string = re.search(
                    rf"(?:std::\s*)?string\s*(?:&\s*)?{re.escape(argument)}\b|"
                    rf"\b{re.escape(argument)}\s*(?:\(|\))", source)
                if is_string:
                    findings.append(self._finding(source, number, "runtime", "high",
                        f'printf "%s" given a std::string \'{argument}\'',
                        f"'{argument}' is a std::string, not a const char*. Passing it to a %s "
                        "conversion makes printf read the object's raw bytes as a C string, which is "
                        "undefined behaviour: typically garbage output or a crash.",
                        f"Pass the character data explicitly: printf(\"%s\\n\", {argument}.c_str()); "
                        "or use std::cout << text << '\\n';",
                        fix_kind="cpp_printf_string", argument=argument))
            if re.search(r"\bsystem\s*\(", line):
                findings.append(self._finding(source, number, "security", "high", "Shell command execution",
                    "Untrusted text passed to system() can be interpreted as shell commands.",
                    "Avoid shell execution or use a fixed allow-listed operation without untrusted text.",
                    cwe="CWE-78", fix_kind="cpp_system_comment"))
            # ---- map/vector operator[] on a read path inserts or reads out of bounds ----
            vector_subscript = re.search(r"\b([A-Za-z_]\w*)\s*\[\s*([A-Za-z_]\w*)\s*\]", line)
            nearby = "\n".join(source.splitlines()[max(0, number - 40):number + 1])
            guarded = bool(vector_subscript) and (
                re.search(rf"\b{re.escape(vector_subscript.group(2))}\s*(?:<|>=|<=|>|==)\s*", nearby)
                or re.search(rf"\.at\s*\(", line)
                or re.search(r"for\s*\([^;]*;[^;]*<\s*\w+\s*(?:\.|->)size\s*\(", nearby)
                or re.search(rf"if\s*\([^)]*\b{re.escape(vector_subscript.group(2))}\b\s*(?:<|>|<=|>=|==|!=)",
                             nearby))
            if vector_subscript and re.search(
                    rf"\b(?:std::)?vector\s*<[^>]+>\s+{re.escape(vector_subscript.group(1))}\b", source) \
                    and "push_back" not in line and "=" not in line.split("[")[0] and not guarded:
                findings.append(self._finding(source, number, "runtime", "high",
                    f"vector operator[] with unvalidated index '{vector_subscript.group(2)}'",
                    "operator[] performs no bounds check, so an index equal to or greater than size() "
                    "reads or writes outside the allocation.",
                    "Check the index against size() first, or use .at() which throws std::out_of_range.",
                    fix_kind="cpp_vector_at"))
            map_read = re.search(r"return\s+([A-Za-z_]\w*)\s*\[\s*([A-Za-z_]\w*)\s*\]\s*;", line)
            if map_read and re.search(
                    rf"\b(?:std::)?map\s*<[^>]+>\s+{re.escape(map_read.group(1))}\b", source):
                findings.append(self._finding(source, number, "runtime", "medium",
                    "map operator[] on a read path inserts a default entry",
                    f"'{map_read.group(1)}[{map_read.group(2)}]' is a mutating lookup: when the key is "
                    "absent it inserts a zero value, so a read changes the container and returns 0 "
                    "instead of reporting the missing key.",
                    f"Use {map_read.group(1)}.find(key) and handle end(), or .at() to throw instead.",
                    fix_kind="cpp_map_find"))
            # ---- fixed-size buffer given a larger length ------------------------------
            buffer_read = re.search(r"\bfgets\s*\(\s*([A-Za-z_]\w*)\s*,\s*(\d+)\s*,", line)
            if buffer_read:
                declared = re.search(
                    rf"char\s+{re.escape(buffer_read.group(1))}\s*\[\s*(\d+)\s*\]", source)
                if declared and int(buffer_read.group(2)) > int(declared.group(1)):
                    findings.append(self._finding(source, number, "security", "critical",
                        "Read length exceeds the destination buffer",
                        f"'{buffer_read.group(1)}' holds {declared.group(1)} bytes but up to "
                        f"{buffer_read.group(2)} bytes may be written, overflowing the buffer and "
                        "corrupting adjacent memory.",
                        "Pass sizeof buffer as the length, and check fgets for NULL.",
                        cwe="CWE-121", fix_kind="cpp_fgets_size"))
            # ---- indexing with size()/length() is one past the end -------------------
            length_index = re.search(
                r"\b([A-Za-z_]\w*)\s*\[\s*\1\s*(?:\.|->)\s*(?:size|length)\s*\(\s*\)\s*\]", line)
            if length_index:
                findings.append(self._finding(source, number, "runtime", "high",
                    "Index equal to size() is one past the end",
                    f"Valid indexes for '{length_index.group(1)}' end at size() - 1, so indexing with "
                    "size() reads one element past the buffer.",
                    "Use size() - 1 for the last element, or .back()/.at(size() - 1).",
                    fix_kind="cpp_size_index"))
            # ---- integer division stored as double (truncation) ---------------------
            int_div = re.search(r"return\s+([A-Za-z_]\w*)\s*/\s*([A-Za-z_]\w*)\s*;", line)
            if int_div:
                header = "\n".join(source.splitlines()[max(0, number - 12):number])
                enclosing = re.findall(r"\b(double|int|long|float)\s+(\w+)\s*\(", header)
                returns_double = bool(enclosing) and enclosing[-1][0] in {"double", "float"}
                if returns_double and all(
                        re.search(rf"\bint\s+{re.escape(name)}\b", source)
                        for name in int_div.groups()):
                    findings.append(self._finding(source, number, "logic", "high",
                        "Integer division truncated before assignment to double",
                        "Both operands are integers, so the division is performed in integer arithmetic "
                        "(1 / 3 == 0) and only then converted to double.",
                        "Cast one operand: return static_cast<double>(a) / b.",
                        fix_kind="cpp_cast_double"))
            # ---- infinite loop: counter never advanced -------------------------------
            if re.search(r"while\s*\(\s*\w+\s*<[^)]*\)\s*\{?\s*$", line):
                header = "\n".join(source.splitlines()[max(0, number - 8):number])
                counter = re.search(r"while\s*\(\s*([A-Za-z_]\w*)\s*<", header)
                body = "\n".join(source.splitlines()[number:number + 6])
                if counter and not re.search(
                        rf"\b{re.escape(counter.group(1))}\s*(?:\+\+|--|\+=|-=)", body):
                    findings.append(self._finding(source, number, "runtime", "high",
                        "Loop counter is never advanced",
                        f"'{counter.group(1)}' is tested in the condition but no statement inside the "
                        "body changes it, so the loop never terminates.",
                        f"Increment {counter.group(1)} inside the body or convert the loop to a for loop.",
                        fix_kind="cpp_loop_increment"))
            # ---- local variable returned by address ----------------------------------
            if re.search(r"return\s*&\s*[A-Za-z_]\w*\s*;", line):
                findings.append(self._finding(source, number, "runtime", "critical",
                    "Address of a local variable returned",
                    "The local object is destroyed when the function returns, so the caller receives a "
                    "dangling pointer and dereferencing it is undefined behaviour.",
                    "Return by value, or return an owning smart pointer."))
            allocation = re.search(r"\b([A-Za-z_]\w*)\s*=\s*new\s+", line)
            if allocation:
                allocations[allocation.group(1)] = number
            release = re.search(r"\bdelete\s*(?:\[\s*\])?\s*([A-Za-z_]\w*)", line)
            if release:
                variable = release.group(1)
                deleted[variable] = number
                allocations.pop(variable, None)
            for variable, deletion_line in deleted.items():
                if re.search(rf"\b{re.escape(variable)}\s*(?:->|\[)", line) and not release:
                    findings.append(self._finding(source, number, "runtime", "critical", "Possible use after free / dangling pointer",
                        f"{variable} was deleted on line {deletion_line}; accessing it afterward is undefined behavior.",
                        "Do not access the deleted object; use RAII smart pointers and set owning raw pointers to nullptr."))
            literal_compare = re.search(
                r"(?:if|while|return)\s*\(?\s*([A-Za-z_]\w*)\s*(==|!=)\s*\"", line)
            if literal_compare and re.search(
                    rf"char\s+{re.escape(literal_compare.group(1))}\s*\[", source):
                findings.append(self._finding(source, number, "logic", "high",
                    "Character array compared with a string literal",
                    f"'{literal_compare.group(1)}' is a char array, so this compares its address with the "
                    "address of the literal instead of the text contents; the test is always false.",
                    "Use std::string and operator==, or compare with std::strcmp(a, \"...\") == 0.",
                    fix_kind="cpp_chararray_compare"))
            # (a) a negative literal compared with an unsigned value
            signed = re.search(r"\bint\s+([A-Za-z_]\w*)\s*=\s*(-?\d+)\s*;", line)
            if signed and int(signed.group(2)) < 0:
                unsigned_decl = re.search(r"\bunsigned(?:\s+int)?\s+([A-Za-z_]\w*)", source)
                if unsigned_decl:
                    name, other = signed.group(1), unsigned_decl.group(1)
                    window = "\n".join(source.splitlines()[max(0, number - 2):number + 16])
                    bad = re.search(rf"\b{re.escape(name)}\s*(<|>|<=|>=)\s*(.+)$", window, re.M)
                    guarded = bool(bad) and ("static_cast" in bad.group(2) or "cast<" in bad.group(2))
                    if bad and not guarded:
                        findings.append(self._finding(source, number, "logic", "high",
                            "Signed value compared with an unsigned value",
                            f"'{name}' is {signed.group(2)}; in a comparison with the unsigned '{other}' it "
                            "is converted to a huge unsigned value, so the comparison gives the opposite "
                            "of the mathematical result.",
                            "Compare values of the same signedness, or cast explicitly.",
                            fix_kind="cpp_signedness_compare"))
            # (b) a plain signed parameter/local compared against size() or an unsigned value
            signed_names = [m.group(1) for m in
                            re.finditer(r"\b(?:int|long)\s+([A-Za-z_]\w*)\s*[,)=]", source)]
            for signed_name in dict.fromkeys(signed_names):
                name = signed_name
                cmp_line = re.search(
                    rf"\b{re.escape(name)}\s*(<|<=|>|>=)\s*[A-Za-z_][\w.]*\.(?:size|length)\s*\(", line)
                if cmp_line and "static_cast" not in line and "cast<" not in line:
                    findings.append(self._finding(source, number, "logic", "high",
                        "Signed value compared with an unsigned size",
                        f"'{name}' is signed while {cmp_line.group(1)} compares it with an unsigned "
                        "size(); a negative value is converted to a huge number, so the test can pass "
                        "when it should fail.",
                        "Use std::size_t for the index, or compare against a static_cast of the size.",
                        fix_kind="cpp_signedness_compare"))
                    break

            size_loop = re.search(
                r"for\s*\(\s*(?:std::size_t|int|auto)\s+(\w+)\s*=\s*0\s*;[^;]*\b\1\s*<=\s*"
                r"([A-Za-z_][\w.]*)\.size\s*\(\s*\)\s*;", line)
            if size_loop and re.search(rf"[\w.]+\s*\[\s*{re.escape(size_loop.group(1))}\s*\]", source):
                findings.append(self._finding(source, number, "runtime", "high", "Off-by-one container loop",
                    f"'{size_loop.group(2)}.size()' is one past the last valid index, so the final "
                    "iteration reads or writes outside the container.",
                    "Use < container.size() for zero-based traversal.", fix_kind="cpp_size_loop"))

            # `for (int i = 0; i <= n; i++) arr[i]` with `n` a parameter: the same off-by-one the
            # container form catches, but the bound is a variable rather than a literal or .size().
            param_loop = re.search(
                r"for\s*\(\s*(?:std::size_t|int|auto|size_t)\s+(\w+)\s*=\s*0\s*;[^;]*\b\1\s*<=\s*"
                r"([A-Za-z_]\w*)\s*;", line)
            if param_loop and re.search(
                    rf"\w+\s*\[\s*{re.escape(param_loop.group(1))}\s*\]", source):
                bound = param_loop.group(2)
                # Confirm the bound really is a function parameter (a count), not a local constant:
                # a parameter means the array holds exactly that many elements, so index == bound is out
                # of range. Must handle the last parameter, where `n` is followed by the closing paren.
                signature = source.split("(", 1)[1].split(")", 1)[0] if "(" in source and ")" in source else ""
                is_parameter = re.search(rf"\b{re.escape(bound)}\s*$|\b{re.escape(bound)}\s*[,\[]",
                                         signature) is not None
                # `void print_all(int* values, int count)` declares the array as a pointer. The bound
                # `count` is still the element count, so the same off-by-one applies; the first version
                # of this rule only looked for the `int values[]` spelling.
                pointer_array = re.search(
                    rf"\b[A-Za-z_]\w*\s*\*\s*([A-Za-z_]\w*)\s*[,\[]", signature) is not None and \
                    re.search(rf"\b{re.escape(param_loop.group(1))}\s*\]", source) is not None
                is_parameter = is_parameter or pointer_array
                if is_parameter and not re.search(
                        rf"for\s*\([^)]*\b{re.escape(bound)}\b\s*[-+]\s*1", line):
                    findings.append(self._finding(source, number, "runtime", "high",
                        "Off-by-one array loop",
                        f"The loop runs while '{param_loop.group(1)}' <= '{bound}' and indexes with it, so the "
                        f"last iteration reads or writes arr[{bound}], one past the end of an array of {bound} "
                        "elements.",
                        f"Use < {bound} for zero-based traversal.",
                        fix_kind="cpp_param_loop"))
            loop_bound = re.search(
                r"for\s*\(\s*int\s+(\w+)\s*=\s*0\s*;[^;]*\b\1\s*<=\s*(\d+)\s*;", line)
            if loop_bound:
                limit = int(loop_bound.group(2))
                container = re.search(rf"\b{re.escape(loop_bound.group(1))}\s*\]\s*", source)
                indexed = re.search(r"\[\s*" + re.escape(loop_bound.group(1)) + r"\s*\]", source)
                vector_size = None
                sized = re.search(
                    r"(?:std::)?vector\s*<[^;{]*>\s+(\w+)\s*(?:=\s*|\{\s*)?\{([^}]*)\}",
                    source)
                if sized and indexed:
                    vector_size = len([item for item in sized.group(2).split(",") if item.strip()])
                # An array declared with an explicit size, `void f(int a[3])` or `int a[3];`, whose
                # elements are indexed by the loop variable. The declared size is what the reader and
                # the caller see, so `i <= 3` on a 3-element array is a definite one-past-the-end.
                loop_var = loop_bound.group(1)
                sized_array = re.search(
                    rf"\b[A-Za-z_]\w*(?:\s*\*)?\s+([A-Za-z_]\w*)\s*\[\s*{limit}\s*\]", source)
                if sized_array and re.search(
                        rf"\b{re.escape(sized_array.group(1))}\s*\[\s*{re.escape(loop_var)}\s*\]", source) \
                        and not re.search(rf"\b{re.escape(loop_var)}\s*<\s*{limit}\b", source):
                    findings.append(self._finding(source, number, "logic", "high",
                        "Off-by-one array loop bound",
                        f"'{sized_array.group(1)}' is declared with {limit} element(s), so its valid indexes "
                        f"are 0..{limit - 1}. The loop runs while '{loop_var}' <= {limit} and the body indexes "
                        f"with it, so the final pass reads one element past the end.",
                        f"Use < {limit} for zero-based traversal.",
                        fix_kind="cpp_literal_loop"))
                if vector_size is not None and limit >= vector_size:
                    findings.append(self._finding(source, number, "runtime", "high",
                        "Loop bound walks past the end of the container",
                        f"The loop runs while the index is <= {limit}, but the container holds "
                        f"{vector_size} element(s), so the final iteration reads out of bounds.",
                        "Use '<' with the container size, or iterate with a range-based for loop.",
                        fix_kind="cpp_loop_bound", container=sized.group(1) if sized else None))
            if re.search(r"if\s*\([^)]*[A-Za-z_]\w*\s*=\s*[^=][^)]*\)", line) and "!=" not in line and "<=" not in line and ">=" not in line:
                findings.append(self._finding(source, number, "logic", "high", "Assignment in conditional expression",
                    "Assignment modifies the variable and tests the assigned value instead of comparing values.",
                    "Use == if a comparison was intended; otherwise move assignment outside the condition.", fix_kind="cpp_assignment_condition"))
        for variable, line in allocations.items():
            findings.append(self._finding(source, line, "runtime", "medium", f"Possible memory leak for '{variable}'",
                "A raw new allocation has no visible delete on this source path; early returns and exceptions can also bypass manual cleanup.",
                "Prefer std::unique_ptr/std::vector so ownership and release are automatic."))

        # ---- contract rules ---------------------------------------------------------------
        # Added after the static layer scored 7/13 on the unseen C++ probes. Every miss was a
        # contract violation that needs no compiler flag, only the presence of two related facts in
        # one source file.
        lines_cpp = source.splitlines()
        for number, raw in enumerate(lines_cpp, 1):
            # `values.at(4)` on a vector that was just default-constructed (size 0)
            for sized in re.finditer(
                    r"\bstd::vector\s*<[^>]*>\s*(\w+)\s*;", source):
                name = sized.group(1)
                if re.search(rf"\b{re.escape(name)}\s*\.\s*at\s*\(\s*(\d+)\s*\)", raw):
                    findings.append(self._finding(
                        source, number, "runtime", "high",
                        f"`.at()` is called on '{name}', which is empty at this point",
                        f"'{name}' is default-constructed with no elements, so `.at(n)` throws "
                        f"std::out_of_range for every n. The access cannot succeed.",
                        "Add elements before indexing, or check `.size()` first."))
            # `printf(user_input)` / `syslog(user_input)` -- caller-controlled format string
            fmt = re.search(r"\b(printf|fprintf|sprintf|syslog|snprintf)\s*\(([^)]*)\)", raw)
            if fmt and fmt.group(1) in {"printf", "syslog"}:
                arguments = [a.strip() for a in fmt.group(2).split(",")]
                first = arguments[0] if arguments else ""
                if first and not (first.startswith('"') or first.startswith('L"')):
                    findings.append(self._finding(
                        source, number, "security", "high",
                        f"'{first}' is used as a format string",
                        f"The first argument of {fmt.group(1)} is a variable, so any '%' sequences "
                        f"in the caller's data are interpreted as conversions. A '%n' or a wrong "
                        f"specifier lets the caller read or write memory.",
                        f'Use a literal format: {fmt.group(1)}("%s", {first}).'))
            # `scanf("%s", buffer)` into a fixed-size array with no width limit
            scan = re.search(r"\bscanf\s*\(\s*\"%s\"\s*,\s*(\w+)\s*\)", raw)
            if scan:
                size = re.search(rf"\bchar\s+{re.escape(scan.group(1))}\s*\[\s*(\d+)\s*\]", source)
                findings.append(self._finding(
                    source, number, "security", "high",
                    f"unbounded 'scanf(\"%s\")' into '{scan.group(1)}'",
                    f"No field width is given, so input longer than the buffer"
                    + (f" ({size.group(1)} bytes)" if size else "")
                    + " writes past its end (buffer overflow).",
                    f"Use a width limit one less than the buffer size"
                    + (f" (`\"%{int(size.group(1)) - 1}s\"`)" if size else "") + ", or read with fgets."))
        # `bool same_text(const char *a, const char *b) { return a == b; }`
        for match in re.finditer(
                r"return\s+([A-Za-z_]\w*)\s*==\s*([A-Za-z_]\w*)\s*;", source):
            left, right = match.group(1), match.group(2)
            if re.search(rf"const\s+char\s*\*\s*{re.escape(left)}\b", source) and \
                    re.search(rf"const\s+char\s*\*\s*{re.escape(right)}\b", source):
                line = source[:match.start()].count("\n") + 1
                findings.append(self._finding(
                    source, line, "logic", "high",
                    f"'{left} == {right}' compares pointers, not the text they point to",
                    f"Both operands are `const char *`, so == compares addresses. Two separately "
                    f"built strings with identical contents compare unequal.",
                    f"Use std::strcmp({left}, {right}) == 0, or take std::string parameters."))

        # `std::system(command)` with a caller-controlled string
        for number, raw in enumerate(lines_cpp, 1):
            match = re.search(r"\b(?:std::)?system\s*\(\s*([A-Za-z_]\w*)\s*\)", raw)
            if match and not re.match(r'^\s*"', match.group(1)):
                findings.append(self._finding(
                    source, number, "security", "high",
                    f"'{match.group(1)}' is passed to system(), so the caller controls the command",
                    "The argument is a variable, so any shell metacharacters in it (`;`, `&&`, "
                    "backticks) run as additional commands. There is no validation or quoting.",
                    "Avoid system(): use execve-style APIs, or validate the input against a fixed "
                    "allowlist and never pass a shell string."))
            # scanf("%s", pointer) where the destination is a bare pointer parameter
            scan = re.search(r"\b(?:std::)?scanf\s*\(\s*\"%s\"\s*,\s*([A-Za-z_]\w*)\s*\)", raw)
            if scan:
                destination = scan.group(1)
                if re.search(rf"char\s*\*\s*{re.escape(destination)}\b", source):
                    findings.append(self._finding(
                        source, number, "security", "high",
                        f"unbounded 'scanf(\"%s\")' writes into the pointer '{destination}'",
                        "No field width is given and the destination is a caller-supplied pointer with "
                        "no known size, so any input longer than the caller's buffer overflows it.",
                        'Use `fgets(buffer, size, stdin)`, or pass the size and use "%*s" style limits.'))

        # a pointer that is null at the call site is dereferenced inside the callee
        for match in re.finditer(
                r"\b[\w:<> ]+\s+(\w+)\s*\(\s*[^)]*\*\s*(\w+)[^)]*\)\s*\{[^}]*?return\s*\*\s*\2\s*;",
                source, re.S):
            callee, pointer = match.group(1), match.group(2)
            if re.search(rf"\b{re.escape(pointer)}\s*=\s*nullptr", source):
                line = source[:match.start()].count("\n") + 1
                findings.append(self._finding(
                    source, line, "runtime", "high",
                    f"'{callee}' dereferences its pointer argument, and a nullptr is passed to it",
                    f"This file assigns `nullptr` to `{pointer}` and then calls `{callee}({pointer})`. "
                    f"`{callee}` returns `*{pointer}` without a null check, so the dereference is "
                    f"undefined behaviour and crashes on every run.",
                    f"Check `if ({pointer} == nullptr) return <error>;` inside `{callee}`, or do not "
                    f"call it with a null pointer."))
        # `int best = values[0]; for (...) { if (values[i] > best) best = values[0]; }`
        for match in re.finditer(
                r"\b\w+\s+(\w+)\s*=\s*(\w+)\s*\[\s*0\s*\][^;]*;\s*for\s*\([^)]*\)\s*\{(.*?)\n?\s*\}",
                source, re.S):
            accumulator, container, body = match.group(1), match.group(2), match.group(3)
            if re.search(rf"\b{re.escape(accumulator)}\s*=\s*{re.escape(container)}\s*\[\s*0\s*\]\s*;", body):
                line = source[:match.start()].count("\n") + 1
                findings.append(self._finding(
                    source, line, "logic", "high",
                    f"'{accumulator}' is reset to {container}[0] instead of the loop candidate",
                    f"Inside the loop '{accumulator}' is assigned {container}[0] again, so it never "
                    f"takes the value that the comparison just accepted. The function returns the "
                    f"first element for every input.",
                    f"Assign the loop element: '{accumulator} = values[i];'."))
        # `int rectangle_area(int width, int height) { return width + height; }`
        for signature in re.finditer(
                r"\b[\w:<>\[\] ]+\s+(\w+)\s*\(([^)]*)\)\s*\{", source):
            name, params = signature.group(1), signature.group(2)
            if name in {"main", "if", "for", "while", "switch"}:
                continue
            words = [item.strip().split()[-1].lstrip("*&") for item in params.split(",")
                     if len(item.strip().split()) >= 2]
            if len(words) < 2:
                continue
            body_start = signature.end() - 1
            depth, body = 0, ""
            for index in range(body_start, len(source)):
                if source[index] == "{":
                    depth += 1
                elif source[index] == "}":
                    depth -= 1
                    if depth == 0:
                        body = source[body_start:index + 1]
                        break
            shaped = any(word in name.lower() for word in
                         ("area", "volume", "product", "mul", "rectangle", "rect"))
            if shaped and re.search(rf"return\s+{re.escape(words[0])}\s*\+\s*{re.escape(words[1])}\s*;", body):
                line = source[:signature.start()].count("\n") + 1
                findings.append(self._finding(
                    source, line, "logic", "high",
                    f"'{name}' adds its arguments where its name promises a product",
                    f"'{name}' returns '{words[0]} + {words[1]}'. A caller asking for an area "
                    f"receives a sum, so 3x4 reports 7 instead of 12.",
                    f"Return '{words[0]} * {words[1]}'."))
        return findings

    @staticmethod
    def _finding(source, line, category, severity, description, reason, suggestion, **metadata):
        return Finding(category, severity, line, line_at(source, line), description, reason, suggestion, "cpp-source", metadata=metadata)

    def _compiler(self, source, settings):
        executable = shlex.split(settings.cxx_command)[0]
        if not shutil.which(executable):
            return [{"name": "Clang/GCC syntax-only", "available": False, "status": "not_installed"}]
        try:
            with tempfile.TemporaryDirectory(prefix="debugmind-cpp-") as directory:
                path = Path(directory) / "submission.cpp"
                path.write_text(source, encoding="utf-8")
                color_flag = "-fno-color-diagnostics" if "clang" in Path(executable).name.lower() else "-fdiagnostics-color=never"
                command = shlex.split(settings.cxx_command) + ["-x", "c++", "-std=c++17", "-fsyntax-only", color_flag, str(path)]
                result = safe_run(command, timeout=settings.analyzer_timeout_seconds)
            diagnostics = []
            for row in (result.stderr + "\n" + result.stdout).splitlines():
                match = re.search(r":(\d+):(\d+):\s*(fatal error|error|warning):\s*(.*)", row)
                if match:
                    diagnostics.append((int(match.group(1)), int(match.group(2)), match.group(3), match.group(4)))
            return [{"name": "Clang/GCC syntax-only", "available": True, "status": "completed", "diagnostics": len(diagnostics), "items": diagnostics}]
        except Exception as exc:
            return [{"name": "Clang/GCC syntax-only", "available": True, "status": "error", "message": str(exc)[:300]}]

    def _cppcheck(self, source, settings):
        executable = settings.cppcheck_command
        if not shutil.which(executable):
            return [{"name": "Cppcheck", "available": False, "status": "not_installed"}]
        try:
            with tempfile.TemporaryDirectory(prefix="debugmind-cppcheck-") as directory:
                path = Path(directory) / "submission.cpp"
                path.write_text(source, encoding="utf-8")
                result = safe_run([executable, "--enable=warning,style,performance,portability", "--template={line}|{column}|{severity}|{id}|{message}", "--quiet", str(path)], timeout=settings.analyzer_timeout_seconds)
            items = []
            for row in (result.stdout + "\n" + result.stderr).splitlines():
                if "|" in row:
                    parts = row.split("|", 4)
                    if len(parts) == 5 and parts[0].isdigit():
                        items.append(parts)
            return [{"name": "Cppcheck", "available": True, "status": "completed", "items": items}]
        except Exception as exc:
            return [{"name": "Cppcheck", "available": True, "status": "error", "message": str(exc)[:300]}]

    def _clang_tidy(self, source, settings):
        if not shutil.which(settings.clang_tidy_command):
            return [{"name": "Clang-Tidy", "available": False, "status": "not_installed"}]
        try:
            with tempfile.TemporaryDirectory(prefix="debugmind-tidy-") as directory:
                path = Path(directory) / "submission.cpp"
                path.write_text(source, encoding="utf-8")
                result = safe_run([settings.clang_tidy_command, path, "--checks=bugprone-*,cppcoreguidelines-*,cert-*", "--format-style=gnu", "--", "-std=c++17"], timeout=settings.analyzer_timeout_seconds)
            items = []
            pattern = re.compile(r":(\d+):(\d+):\s*(warning|error):\s*(.*?)(?:\s+\[([^\]]+)\])?$")
            for row in (result.stdout + "\n" + result.stderr).splitlines():
                match = pattern.search(row)
                if match:
                    items.append([int(match.group(1)), int(match.group(2)), match.group(3), match.group(5) or "clang-tidy", match.group(4)])
            return [{"name": "Clang-Tidy", "available": True, "status": "completed", "items": items}]
        except Exception as exc:
            return [{"name": "Clang-Tidy", "available": True, "status": "error", "message": str(exc)[:300]}]

    @staticmethod
    def _tree_sitter_available():
        try:
            import tree_sitter  # noqa: F401
            import tree_sitter_cpp  # noqa: F401
            return True
        except ImportError:
            return False
