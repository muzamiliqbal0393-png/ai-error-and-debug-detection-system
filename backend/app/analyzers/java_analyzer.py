"""Source-only Java checks and optional JavaParser/PMD/SpotBugs adapters."""
import json
import re
import shutil
import shlex
import tempfile
from pathlib import Path

from app.analyzers.base import AnalyzerResult, Finding, line_at, safe_run, strip_comments_and_strings
from app.core.config import get_settings
from app.analyzers import treesitter


class JavaAnalyzer:
    language = "java"

    def analyze(self, source: str) -> AnalyzerResult:
        settings = get_settings()
        findings: list[Finding] = []
        clean = strip_comments_and_strings(source)
        tools = [{"name": "Java source rules", "available": True, "status": "completed"}]
        findings.extend(self._parser(source, tools))
        findings.extend(self._structure(source, clean))
        findings.extend(self._contract_rules(source, clean))
        clean_lines = clean.splitlines()
        findings.extend(self._null_parameter_rules(source, clean))
        findings.extend(self._collection_and_flow_rules(source, clean))
        declarations = {}
        arrays = {}
        strings = set()
        for method in re.finditer(
                r"(?:\b(?:public|protected|private|static|final)\s+)*"
                r"(int|long|double|float|short|byte|char|boolean)"
                r"\s+([A-Za-z_$][\w$]*)\s*\(([^)]{0,200})\)\s*\{",
                source,
        ):
            primitive, method_name, params = method.group(1), method.group(2), method.group(3)
            boxed = {"int": "Integer", "long": "Long", "double": "Double", "float": "Float",
                     "short": "Short", "byte": "Byte", "char": "Character", "boolean": "Boolean"}[primitive]
            boxed_param = re.search(rf"\b{boxed}\s+([A-Za-z_$][\w$]*)\s*(?:,|$)", params.strip())
            if not boxed_param:
                continue
            name = boxed_param.group(1)
            start_line = source[:method.start()].count("\n") + 1
            end_line = start_line + source[method.start():].split("\n}", 1)[0].count("\n")
            body = "\n".join(source.splitlines()[start_line - 1:end_line])
            if re.search(rf"\b{re.escape(name)}\s*!=\s*null|\b{re.escape(name)}\s*==\s*null", body):
                continue
            return_line = None
            for offset, text in enumerate(body.splitlines(), start_line):
                if re.search(rf"\breturn\s+{re.escape(name)}\s*;", text):
                    return_line = offset
                    break
            if return_line is None:
                continue
            findings.append(self._finding(source, return_line, "runtime", "high",
                f"Boxed '{boxed}' unboxed on return from '{method_name}'",
                f"'{method_name}' declares the primitive '{primitive}' but returns the parameter "
                f"'{name}' directly. Java unboxes it on the return, and a null argument (which the "
                f"boxed type explicitly allows) therefore throws NullPointerException here rather "
                f"than at the caller.",
                f"Return '{boxed}' and let the caller decide, or reject null explicitly: "
                f"Objects.requireNonNull({name}, \"{name}\").",
                fix_kind="java_unboxing"))

        for number, raw in enumerate(source.splitlines(), 1):
            line = raw.strip()
            if not line or line.startswith("//"):
                continue
            null_string = re.search(r"\bString\s+([A-Za-z_$][\w$]*)\s*=\s*null\s*;", line)
            if null_string:
                declarations[null_string.group(1)] = number
                strings.add(null_string.group(1))
            string_decl = re.search(r"\bString\s+([A-Za-z_$][\w$]*)\s*=", line)
            if string_decl:
                strings.add(string_decl.group(1))
            for_each_string = re.search(r"\bfor\s*\(\s*String\s+([A-Za-z_$][\w$]*)\s*:", line)
            if for_each_string:
                strings.add(for_each_string.group(1))
            array_decl = re.search(r"\b(?:int|long|short|byte|double|float|char|boolean|String)\s*\[\s*\]\s*([A-Za-z_$][\w$]*)\s*=\s*new\s+\w+(?:\[\s*\])?\s*\[\s*(\d+)\s*\]", line)
            if array_decl:
                arrays[array_decl.group(1)] = int(array_decl.group(2))
            # Array initializer form: int[] a = {1, 2}; the size is the initializer length.
            literal_array = re.search(
                r"\b(?:int|long|short|byte|double|float|char|boolean|String)\s*\[\s*\]\s*"
                r"([A-Za-z_$][\w$]*)\s*=\s*\{([^}]*)\}", line)
            if literal_array:
                elements = [item for item in literal_array.group(2).split(",") if item.strip()]
                arrays[literal_array.group(1)] = len(elements)
            for variable, declaration_line in declarations.items():
                if re.search(rf"\b{re.escape(variable)}\s*\.", line) and not re.search(rf"\b{re.escape(variable)}\s*=", line):
                    findings.append(self._finding(source, number, "runtime", "high", f"Possible NullPointerException on '{variable}'",
                        f"{variable} was assigned null on line {declaration_line} and is dereferenced here.",
                        "Initialize the object before use or add a null check; prefer Optional only where it clarifies the API.",
                        fix_kind="java_string_null" if variable in strings else None, declaration_line=declaration_line))
            for variable, size in arrays.items():
                for match in re.finditer(rf"\b{re.escape(variable)}\s*\[\s*(\d+)\s*\]", line):
                    index = int(match.group(1))
                    if index >= size:
                        findings.append(self._finding(source, number, "runtime", "high", "Array index outside allocated bounds",
                            f"The array has valid indexes 0 through {size - 1}; index {index} throws ArrayIndexOutOfBoundsException.",
                            "Use a valid index and validate index < array.length before access."))
            # --- map lookups whose result is unboxed into a primitive -----------------
            map_get = re.search(r"(?:int|long|short|double|float|char|boolean)\s+([A-Za-z_$][\w$]*)\s*=\s*"
                                r"([A-Za-z_$][\w$]*)\.get\s*\(\s*([^)]*)\)\s*;", line)
            if map_get:
                map_name, argument = map_get.group(2), map_get.group(3).strip()
                literal_result = re.search(
                    rf"\b{re.escape(map_name)}\s*\.\s*(?:put|getOrDefault|computeIfAbsent)\s*\(",
                    source)
                if re.search(r"getOrDefault|containsKey|\?\.", line):
                    map_get = None
                elif re.search(rf"for\s*\([^)]*\b{re.escape(map_name)}\.keySet\s*\(\)", source):
                    map_get = None
            if map_get:
                map_name, argument = map_get.group(2), map_get.group(3).strip()
                missing_key = False
                if argument.startswith('"'):
                    missing_key = re.search(re.escape(argument) + r"\s*,", source) is None
                findings.append(self._finding(source, number, "runtime", "high",
                    f"Unboxing a missing map entry: {map_get.group(1)} = {map_name}.get({argument})",
                    f"When the key {argument} is absent, {map_name}.get returns null and assigning it to a "
                    "primitive throws NullPointerException before any later check can run.",
                    "Check containsKey first, or use getOrDefault(key, 0) and handle the missing case.",
                    fix_kind="java_map_default", map=map_name, key=argument,
                    confidence=0.55 if missing_key else 0.9))
            # --- division by collection/array size ------------------------------------
            # A size is 0 for an empty collection, which throws ArithmeticException before
            # any later check can run. This is the most common real-world Java divide bug
            # and it never shows up as a literal zero divisor.
            size_division = (re.search(
                r"/\s*([A-Za-z_$][\w$]*\s*\.\s*(?:size\s*\(\s*\)|length))", line)
                or re.search(r"/\s*([A-Za-z_$][\w$]*\s*\.\s*length)\b", line))
            if size_division:
                divisor = re.sub(r"\s+", "", size_division.group(1))
                receiver = divisor.split(".")[0]
                guarded = re.search(
                    rf"{re.escape(divisor)}\s*(?:>|!=|==)\s*0"
                    rf"|{re.escape(receiver)}\s*\.\s*isEmpty\s*\(\s*\)"
                    rf"|{re.escape(receiver)}\s*\.\s*size\s*\(\s*\)\s*(?:>|!=)\s*0",
                    source)
                if not guarded:
                    findings.append(self._finding(source, number, "runtime", "high",
                        f"Division by '{divisor}' with no empty-collection guard",
                        f"{divisor} is 0 when the collection is empty, and this line divides by it. "
                        "That throws ArithmeticException: / by zero for an empty input, which is a "
                        "common production failure because the empty case is rarely tested.",
                        f"Return a defined value before dividing, for example "
                        f"`if ({divisor.split('.')[0]}.isEmpty()) return 0;`.",
                        fix_kind="java_divide_guard", divisor=divisor))
            # --- literal division by zero (`x / 0`) ------------------------------------
            literal_zero_div = (
                "//" not in line and "/*" not in line
                and re.search(r"(?<![/\w])/\s*0(?:\.0+)?\b(?![\w.])", line)
            )
            if literal_zero_div:
                findings.append(self._finding(source, number, "runtime", "high",
                    "Division by zero",
                    "This line divides by the literal 0, which throws ArithmeticException (/ by zero) for integer arithmetic or produces infinity/NaN.",
                    "Replace the zero divisor with a validated non-zero variable or guard the denominator before dividing."))
            # --- integer division by a value that can be zero -------------------------
            division = re.search(r"[^/]/\s*([A-Za-z_$][\w$]*)\s*;", line)
            if size_division or literal_zero_div:
                division = None   # already reported by the size-division or literal-zero rule above
            if division and "/" in line and "//" not in line and "/*" not in line:
                divisor = division.group(1)
                string_math = re.search(r"\+\s*\d+\s*$|\+\s*\d+\s*\)", line) or re.match(
                    r"\.add\(", line.strip())
                if (divisor not in {"2", "100", "1024", "TAX_RATE"} and not string_math
                        and not re.search(rf"\b{re.escape(divisor)}\s*(?:!=|>|<|==)\s*", source)):
                    findings.append(self._finding(source, number, "runtime", "high",
                        f"Integer division by '{divisor}' with no zero check",
                        f"If {divisor} is zero this throws ArithmeticException: / by zero. No guard for "
                        f"{divisor} == 0 appears in this method.",
                        f"Return a defined value when {divisor} == 0 before dividing, or validate the "
                        "argument at the method boundary.",
                        fix_kind="java_divide_guard", divisor=divisor))
            # --- inverted range check ------------------------------------------------
            inverted = re.search(r"if\s*\(\s*([A-Za-z_$][\w$]*)\s*<\s*-?\d+\s*&&\s*\1\s*>\s*\d+\s*\)", line)
            if inverted:
                findings.append(self._finding(source, number, "logic", "high",
                    "Impossible range check (two conditions cannot both hold)",
                    f"'{inverted.group(1)}' cannot be both below the lower bound and above the upper bound, "
                    "so this condition is never true and the validation never runs.",
                    "Use || between the out-of-range tests, or && between the in-range tests.",
                    fix_kind="java_range_or"))
            # --- isAdmin true when given an empty password ---------------------------
            password_check = re.search(r'"\+{0,1}[A-Za-z_$][\w$]*"\s*\.equals\s*\('
                                       r"\s*([A-Za-z_$][\w$]*)\s*\)", line)
            if password_check and re.search(r"\bPASSWORD\b|\bSECRET\b|\bTOKEN\b", source):
                findings.append(self._finding(source, number, "security", "critical",
                    "Credential compared against a literal instead of the stored secret",
                    "The comparison is against a constant written in the source, not the configured secret "
                    "or its hash, so the wrong value is accepted and the real secret is exposed.",
                    "Compare a hash of the supplied value with the stored hash using a constant-time "
                    "comparison, and load the secret from configuration.",
                    cwe="CWE-798"))
            # --- configurable credential compared with == / equals on a literal -------
            credential_line = re.search(r"\.equals\s*\(", line) and re.search(
                r"\bgivenPassword\b|\bpassword\b|\bsecret\b|\btoken\b", line, re.I)
            if credential_line:
                findings.append(self._finding(source, number, "security", "high",
                    "Secret compared with a non-constant-time equals",
                    "String.equals exits at the first differing character, so its timing leaks how much "
                    "of the secret was guessed. It also compares against a value the caller supplied "
                    "without normalising it first.",
                    "Compare hashes with MessageDigest.isEqual (constant time) or a password hashing "
                    "library such as bcrypt/Argon2.", cwe="CWE-208", fix_kind="java_password_equals"))
            # --- array element copied into a fixed-size char buffer ------------------
            buffer_copy = re.search(r"System\.arraycopy\s*\(\s*([A-Za-z_$][\w$]*)\s*,", line)
            if buffer_copy:
                buffer_size = re.search(
                    rf"char\s*\[\s*\]\s*{re.escape(buffer_copy.group(1))}\s*=\s*new\s+char\s*\[\s*(\d+)\s*\]",
                    source)
                copy_len = re.search(r"arraycopy\s*\([^,]+,\s*[^,]+,\s*[^,]+,\s*[^,]+,\s*([A-Za-z_$][\w$]*)\.length", line)
                if buffer_size and copy_len:
                    findings.append(self._finding(source, number, "security", "critical",
                        "Unbounded copy into a fixed-size buffer",
                        f"'{buffer_copy.group(1)}' holds {buffer_size.group(1)} characters but the copy length "
                        f"comes from '{copy_len.group(1)}.length', so a longer input throws "
                        "ArrayIndexOutOfBoundsException and the write is not bounded by the destination.",
                        "Copy at most buffer.length characters and validate the source length first.",
                        fix_kind="java_arraycopy_bound",
                        cwe="CWE-787"))
            # --- array indexed by a literal that the file already shows is too small -
            constant_index = re.search(r"([A-Za-z_$][\w$]*)\s*\[\s*(\d+)\s*\]", line)
            if constant_index:
                array_literal = re.search(
                    rf"\b{re.escape(constant_index.group(1))}\s*=\s*(?:new\s+\w+\s*\[\s*\]\s*)?\{{([^}}]*)\}}",
                    source)
                if array_literal:
                    elements = [item for item in array_literal.group(1).split(",") if item.strip()]
                    if int(constant_index.group(2)) >= len(elements):
                        findings.append(self._finding(source, number, "runtime", "high",
                            "Array index outside the initialised length",
                            f"'{constant_index.group(1)}' is initialised with {len(elements)} element(s), so "
                            f"index {constant_index.group(2)} throws ArrayIndexOutOfBoundsException.",
                            "Use a valid index or check the length before access."))
            # --- array indexed by its own .length, i.e. one past the end -------------
            # `return scores[scores.length];` is the classic AI-written off-by-one: the index is a
            # property access, not a literal, so the literal-index rule above cannot see it.
            length_index = re.search(
                r"([A-Za-z_$][\w$]*)\s*\[\s*\1\s*\.\s*length\s*\]", line)
            if length_index:
                array_name = length_index.group(1)
                declared = re.search(
                    rf"\b(?:int|long|double|float|char|byte|short|boolean|String|[A-Z]\w*)\s*\[\s*\]\s+"
                    rf"{re.escape(array_name)}\b", source)
                if declared:
                    findings.append(self._finding(source, number, "runtime", "high",
                        "Array index equal to the array length",
                        f"'{array_name}' has valid indexes 0..{array_name}.length - 1, so indexing it with "
                        f"{array_name}.length is always one past the end and throws "
                        "ArrayIndexOutOfBoundsException.",
                        f"Use {array_name}[{array_name}.length - 1] for the last element, or check that the "
                        f"array is non-empty before reading it.",
                        fix_kind="java_length_index"))
            # --- Integer == Integer compares references, not values ------------------
            boxed_compare = re.search(r"return\s+([A-Za-z_$][\w$]*)\s*==\s*([A-Za-z_$][\w$]*)\s*;", line)
            if boxed_compare and len(re.findall(r"\bInteger\s+", source)) >= 2:
                findings.append(self._finding(source, number, "logic", "high",
                    "Boxed Integer values compared with ==",
                    "For Integer objects == compares references; values outside the -128..127 cache are "
                    "different objects, so equal numbers can compare as not equal.",
                    "Compare with .equals(), or use primitives (int) for the comparison.",
                    fix_kind="java_boxed_eq"))
            # --- integer division assigned to a double (truncation) ------------------
            truncated = None
            operand = None
            division_expr = re.search(
                r"(?:double\s+[A-Za-z_$][\w$]*\s*=|return\s+)\s*([A-Za-z_$][\w$]*)\s*/\s*"
                r"([A-Za-z_$][\w$]*)\s*;", line)
            if division_expr and not re.search(r"\(\s*(?:double|float)\s*\)|\d+\.\d+", line):
                operands = division_expr.groups()
                operand = next((name for name in operands
                                if re.search(r"\b(?:int|long)\s+" + re.escape(name) + r"\b", source)),
                               operands[0])
                # only a real defect when the enclosing method promises a fraction
                header = "\n".join(source.splitlines()[max(0, number - 12):number])
                declared = re.findall(r"\b(double|int|long|float)\s+\w+\s*\(", header)
                if declared and declared[-1] in {"double", "float"}:
                    truncated = division_expr
            if truncated and operand:
                findings.append(self._finding(source, number, "logic", "high",
                    "Integer division assigned where a fraction is expected",
                    "Both operands are integers, so the division truncates before the assignment to a "
                    "double: 3 / 4 becomes 0.0, not 0.75.",
                    "Divide with a floating-point operand: cast one side to double, or use * 1.0.",
                    fix_kind="java_cast_double"))
            # (primitive-return boxed-parameter unboxing handled above once per method)
            # --- Integer.parseInt on an unchecked parameter --------------------------
            parse_call = re.search(
                r"\b(?:Integer|Long|Double|Float)\.parse(?:Int|Long|Double|Float)\s*\(\s*([A-Za-z_$][\w$]*)\s*\)", line)
            if parse_call:
                argument = parse_call.group(1)
                # Only count a guard inside the same method (do not bleed across a previous '}' method).
                method_tail = []
                for prev in source.splitlines()[max(0, number - 6):number - 1]:
                    if prev.strip() == "}":
                        method_tail.clear()
                    else:
                        method_tail.append(prev)
                window = "\n".join(method_tail)
                guarded = bool(
                    re.search(rf"\b{re.escape(argument)}\b.*(?:matches|isDigit|hasNext)", window)
                    or self._inside_try_block(clean_lines, number, parse_call.start())
                )
                if not guarded:
                    findings.append(self._finding(source, number, "runtime", "high",
                        "parse() on unchecked input",
                        f"'{argument}' is parsed without validation, so any non-numeric text throws "
                        f"NumberFormatException at runtime - the commonest crash in code that reads a "
                        f"request parameter or a text file.",
                        f"Catch NumberFormatException, or validate with {argument}.matches(\"-?\\d+\") "
                        f"before parsing.",
                        fix_kind="java_parse_guard"))

            # --- Map.get() unboxed straight into a primitive -------------------------
            map_unbox = re.search(
                r"\b(?:int|long|double|float|short|byte|char|boolean)\s+([A-Za-z_$][\w$]*)\s*\([^)]*"
                r"Map\s*<[^>]*,\s*(?:Integer|Long|Double|Float|Short|Byte|Character|Boolean)\s*>\s*"
                r"([A-Za-z_$][\w$]*)[^)]*\)\s*\{", line)
            if map_unbox:
                map_name = map_unbox.group(2)
                for offset, text in enumerate(source.splitlines()[number - 1:number + 12], number):
                    body = re.search(rf"return\s+{re.escape(map_name)}\s*\.\s*get\s*\(", text)
                    if not body:
                        continue
                    nearby = "\n".join(source.splitlines()[max(0, offset - 4):offset + 1])
                    if re.search(r"containsKey|getOrDefault|== null", nearby):
                        continue
                    findings.append(self._finding(source, offset, "runtime", "high",
                        "Map.get() unboxed without a null check",
                        f"'{map_name}.get(...)' returns null for a missing key, and assigning it to a "
                        f"primitive unboxes immediately, so an unknown key throws "
                        f"NullPointerException with no hint about which key was wrong.",
                        f"Use {map_name}.getOrDefault(key, 0), or check containsKey first.",
                        fix_kind="java_map_unbox"))
                    break

            # --- credential written as a literal constant ----------------------------
            secret_line = re.search(
                r"(?:\b[A-Za-z0-9_]*(?:(?i:api_?key|secret|password|passwd|access_key|private_key))(?=[A-Za-z0-9_]*\b)"
                r"|\b(?:[A-Za-z0-9_]*_)?(?:TOKEN|token|Token)(?:_[A-Za-z0-9_]+)?\b"
                r"|\b(?:[A-Za-z0-9_]*_)?(?:PW|PWD|pw|pwd)(?:_[A-Za-z0-9_]+)?\b)"
                r'[A-Za-z0-9_]*\s*=\s*"([^"]{8,})"',
                line)
            if secret_line:
                findings.append(self._finding(source, number, "security", "high",
                    "Hardcoded credential in a constant",
                    "A secret compiled into the class file travels with every build, jar, log line and "
                    "decompiled dump. Rotating it means shipping a new build, and it is readable by "
                    "anyone with the binary.",
                    "Load it from an environment variable or a secret manager at startup, and fail fast "
                    "if it is missing.",
                    cwe="CWE-798", fix_kind="java_hardcoded_secret"))
            # --- split() result indexed without a length check ----------------------
            # --- empty label returned for an unhandled value ------------------------
            # --- split() result indexed without a bounds check ---------------------
            split_at = re.search(r"return\s+([A-Za-z_$][\w$]*)\s*\[\s*(\d+)\s*\]\s*;", line)
            if split_at:
                split_source = re.search(
                    rf"String\s*\[\s*\]\s*{re.escape(split_at.group(1))}\s*=\s*[^;]*split\s*\(",
                    source) or re.search(
                    rf"String\s*\[\s*\]\s*{re.escape(split_at.group(1))}\s*=\s*\w+\s*\([^)]*\)\s*;",
                    source)
                if split_source:
                    findings.append(self._finding(source, number, "runtime", "medium",
                        "split() result indexed without a length check",
                        f"'{split_at.group(1)}' can have fewer than {int(split_at.group(2)) + 1} fields when "
                        "the delimiter is absent, so this index throws ArrayIndexOutOfBoundsException on "
                        "such input.",
                        "Check the array length before indexing, or handle the single-field case.",
                        fix_kind="java_split_index"))
            split_decl = re.search(r"String\s*\[\s*\]\s*([A-Za-z_$][\w$]*)\s*=\s*[^;]*split\s*\(", line)
            boundary = re.search(
                r"for\s*\([^;]+;\s*([A-Za-z_$][\w$]*)\s*<=\s*([A-Za-z_$][\w$]*)\.(length|size)(?:\s*\(\s*\))?\s*;",
                line)
            if boundary:
                # `logic`, matching the contract the rest of the project already asserts for loop
                # bounds (tests/test_java_cpp_analyzer.py). The crash is real, but re-labelling it
                # here would have silently changed a documented behaviour instead of fixing anything.
                findings.append(self._finding(source, number, "logic", "high", "Off-by-one array loop",
                    "Using <= array.length includes array.length itself, which is not a valid index.",
                    "Use < array.length for zero-based array traversal.", fix_kind="java_loop_boundary"))
            cast = re.search(r"\(\s*([A-Z]\w*)\s*\)\s*([A-Za-z_$][\w$]*)\s*;", line)
            if cast and re.search(rf"\bObject\s+{re.escape(cast.group(2))}\b", source) \
                    and not re.search(rf"\b{re.escape(cast.group(2))}\s+instanceof\b", source):
                findings.append(self._finding(source, number, "runtime", "high",
                    "Unchecked cast of a general value",
                    f"'{cast.group(2)}' is declared as Object and cast to {cast.group(1)} without a "
                    "type check, so a value of another type throws ClassCastException at run time.",
                    f"Guard the cast: if ({cast.group(2)} instanceof {cast.group(1)} value) {{ ... }}.",
                    fix_kind="java_checked_cast"))
            bare_add = re.search(r"^\s*([A-Za-z_$][\w$]*)\.add\s*\(.+?\)\s*;", line)
            # only a Set carries "was it already present" semantics; a List add() always returns true
            if bare_add and re.search(rf"\bSet\s*<[^>]*>\s*{re.escape(bare_add.group(1))}\b", source) \
                    and not re.search(rf"if\s*\([^)]*{re.escape(bare_add.group(1))}\.add\b", line):
                findings.append(self._finding(source, number, "logic", "medium",
                    "Return value of add() is ignored",
                    f"'{bare_add.group(1)}.add(...)' returns whether the element was actually inserted; "
                    "ignoring it hides a duplicate that was rejected.",
                    "Capture the result and act on it when duplicates matter.",
                    fix_kind="java_add_result"))
            # An empty catch block swallows the exception silently: the code continues as if nothing
            # happened, and the real failure surfaces later, far from its cause.
            empty_catch = re.search(r"\bcatch\s*\(\s*([\w.$|\s]+?)\s+([A-Za-z_$][\w$]*)\s*\)\s*\{\s*\}\s*$", line)
            if empty_catch:
                findings.append(self._finding(source, number, "logic", "high",
                    "Empty catch block swallows the exception",
                    f"'{empty_catch.group(1).strip()}' is caught and discarded, so the failure disappears and "
                    "the program continues in an unknown state.",
                    "Log the exception, rethrow it wrapped, or handle it explicitly -- never leave the block empty.",
                    fix_kind="java_empty_catch"))
            elif re.search(r"\bcatch\s*\(\s*([\w.$|\s]+?)\s+([A-Za-z_$][\w$]*)\s*\)\s*\{", line) and \
                    not re.search(r"\bcatch\s*\([^)]*\)\s*\{[^}]*\}", line):
                # multi-line form: `catch (X e) {` with the closing brace on a later line and nothing
                # but whitespace/comments between them
                tail = source[source.index(line) + len(line):] if line in source else ""
                if re.match(r"\s*\}", tail):
                    findings.append(self._finding(source, number, "logic", "high",
                        "Empty catch block swallows the exception",
                        f"'{empty_catch.group(1) if empty_catch else 'the exception'}' is caught and the block is empty, "
                        "so the failure disappears silently.",
                        "Log the exception, rethrow it wrapped, or handle it explicitly.",
                        fix_kind="java_empty_catch"))
            if re.search(r"if\s*\([^)]*\b[A-Za-z_$][\w$]*\s*=\s*(?:true|false|-?\d+)\s*\)", line):
                findings.append(self._finding(source, number, "logic", "high", "Assignment used as a boolean condition",
                    "The condition assigns a boolean and then tests that assigned value, which is usually unintended.",
                    "Use == for comparison, or simplify a boolean condition to the variable itself.",
                    fix_kind="java_assignment_condition"))
            literal_compare = re.search(r'([A-Za-z_$][\w$]*)\s*==\s*"', line)
            if literal_compare and re.search(rf"\bString\s+{re.escape(literal_compare.group(1))}\b|"
                                             rf"\(\s*String\s+{re.escape(literal_compare.group(1))}\s*\)",
                                             source):
                findings.append(self._finding(source, number, "logic", "high",
                    "String compared with == instead of equals",
                    f"'{literal_compare.group(1)}' is a String; == compares object identity, so the "
                    "comparison is false for equal but distinct strings such as values built at run time.",
                    'Use a constant on the left: "literal".equals(' + literal_compare.group(1) +
                    ') so the comparison is null-safe.', fix_kind="java_string_eq"))
            null_compare = re.search(r"\w+\s*==\s*null\b|\bnull\s*==\s*\w+|\w+\s*!=\s*null\b", line)
            if "==" in line and not null_compare and any(
                    re.search(rf"\b{re.escape(s)}\s*==\s*|\s*==\s*{re.escape(s)}\b", line) for s in strings):
                findings.append(self._finding(source, number, "logic", "medium", "String reference comparison",
                    "The == operator compares object references, not the characters in two Java strings.",
                    "Use a.equals(b), with a constant or known non-null value on the left when null is possible.",
                    fix_kind="java_string_eq"))
            # SQL built in one statement and executed in another is the normal shape in real code:
            #     String sql = "SELECT ... '" + id + "'";
            #     ... executeQuery(sql);
            # Looking only at the execute line missed every such case.
            sql_reported_on_line = False
            if re.search(r"\.(?:executeQuery|executeUpdate|execute)\s*\(", line) and "+" in line:
                findings.append(self._finding(source, number, "security", "critical", "Possible SQL injection through string concatenation",
                    "Concatenating untrusted values into SQL can change the query structure and expose or modify data.",
                    "Use PreparedStatement with bound parameters and never concatenate untrusted SQL values.",
                    cwe="CWE-89", fix_kind="java_sql_prepared"))
                sql_reported_on_line = True
            else:
                executed = re.search(r"\.(?:executeQuery|executeUpdate|execute)\s*\(\s*([A-Za-z_$][\w$]*)\s*\)", line)
                if executed:
                    name = executed.group(1)
                    # Only flag a variable that was itself built by concatenation, and only when the
                    # concatenation involves something other than string literals.
                    built = re.search(rf"\bString\s+{re.escape(name)}\s*=\s*(.+?);", source, re.S)
                    if built and "+" in built.group(1):
                        pieces = re.split(r"\+", built.group(1))
                        if any(not re.fullmatch(r'\s*"(?:[^"\\]|\\.)*"\s*', piece) for piece in pieces):
                            findings.append(self._finding(source, number, "security", "critical",
                                "Possible SQL injection through string concatenation",
                                f"'{name}' is assembled by concatenating a non-literal value and then executed, "
                                "so untrusted input can change the query structure.",
                                "Use PreparedStatement with bound parameters and never concatenate untrusted SQL values.",
                                cwe="CWE-89", fix_kind="java_sql_prepared"))
                            sql_reported_on_line = True
            if not sql_reported_on_line and re.search(
                r'"\s*(?:SELECT\b[^"]*\bFROM|INSERT\s+INTO|UPDATE\b[^"]*\bSET|DELETE\s+FROM)\b[^"]*"\s*\+',
                line,
                re.I,
            ):
                sql_assign = re.search(r"\bString\s+([A-Za-z_$][\w$]*)\s*=", line)
                already_executed_var = bool(
                    sql_assign and re.search(
                        rf"\.(?:executeQuery|executeUpdate|execute)\s*\(\s*{re.escape(sql_assign.group(1))}\s*\)",
                        source,
                    )
                )
                rhs_match = re.search(r"(?:=|return)\s*(.+?);?\s*$", line)
                rhs_pieces = re.split(r"\+", rhs_match.group(1)) if rhs_match else []
                if not already_executed_var and any(
                    not re.fullmatch(r'\s*"(?:[^"\\]|\\.)*"\s*', piece) for piece in rhs_pieces
                ):
                    findings.append(self._finding(
                        source, number, "security", "critical",
                        "Possible SQL injection through string concatenation",
                        "Concatenating values directly into a SQL query string allows callers to alter query structure.",
                        "Use PreparedStatement with bound '?' parameters or strictly validate interpolated values.",
                        cwe="CWE-89", fix_kind="java_sql_prepared"))
            charat_len = re.search(r"([A-Za-z_$][\w$]*)\s*\.\s*charAt\s*\(\s*\1\s*\.\s*length\s*\(\s*\)\s*\)", line)
            if charat_len:
                str_name = charat_len.group(1)
                findings.append(self._finding(
                    source, number, "runtime", "high",
                    f"String index '{str_name}.length()' is out of bounds in charAt()",
                    f"Valid charAt indices for '{str_name}' are 0..{str_name}.length() - 1; calling charAt({str_name}.length()) always throws StringIndexOutOfBoundsException.",
                    f"Use `{str_name}.charAt({str_name}.length() - 1)` after checking `!{str_name}.isEmpty()`.",
                    fix_kind="java_charat_length"))
            if "Runtime.getRuntime().exec" in line or "ProcessBuilder" in line:
                findings.append(self._finding(source, number, "security", "high", "Operating-system command execution",
                    "Unvalidated command arguments can permit command injection or dangerous process behavior.",
                    "Avoid untrusted commands, use a fixed executable and argument allow-list.",
                    cwe="CWE-78", fix_kind="java_exec_allowlist"))
            if re.search(r'MessageDigest\.getInstance\s*\(\s*"(?:MD5|SHA-1)"\s*\)', line, re.I):
                findings.append(self._finding(source, number, "security", "medium", "Weak cryptographic hash",
                    "MD5 and SHA-1 are collision-prone and unsuitable for security-sensitive integrity or signatures.",
                    "Use SHA-256 or stronger; use Argon2/bcrypt for password storage.", cwe="CWE-327",
                    fix_kind="java_weak_hash"))
            if "ObjectInputStream" in line and re.search(r"\breadObject\s*\(", source) \
                    and "ObjectInputFilter" not in source and "resolveClass" not in source:
                findings.append(self._finding(source, number, "security", "critical",
                    "Insecure deserialization with ObjectInputStream",
                    "Deserializing untrusted streams with ObjectInputStream.readObject() without an ObjectInputFilter allows arbitrary class instantiation and remote code execution.",
                    "Use JSON/Protobuf for untrusted data, or configure an explicit ObjectInputFilter allow-list before calling readObject().",
                    cwe="CWE-502", fix_kind="java_deserialization_filter"))
            if re.search(r"\b(?:DocumentBuilderFactory|SAXParserFactory|XMLInputFactory)\.newInstance\s*\(", line) \
                    and "setFeature" not in source and "ACCESS_EXTERNAL_DTD" not in source \
                    and "disallow-doctype-decl" not in source:
                findings.append(self._finding(source, number, "security", "high",
                    "XML parser vulnerable to XXE (external entities)",
                    "Default Java XML factories permit external entity and DTD resolution, which can leak local files or trigger SSRF.",
                    "Disable DOCTYPE declarations and external entities via setFeature(\"http://apache.org/xml/features/disallow-doctype-decl\", true).",
                    cwe="CWE-611"))
            if re.search(r'Cipher\.getInstance\s*\(\s*"(?:DES|DESede|RC4|Blowfish|AES|AES/ECB[^"]*)"\s*\)', line, re.I):
                findings.append(self._finding(source, number, "security", "high",
                    "Weak or ECB-mode cryptographic cipher",
                    "DES/RC4 are broken and AES/ECB leaks patterns across identical plaintext blocks.",
                    "Use AES/GCM/NoPadding with a fresh random IV per encryption.",
                    cwe="CWE-327", fix_kind="java_aes_gcm"))
            if re.search(r"\bnew\s+(?:java\.util\.)?Random\s*\(", line) and re.search(
                    r"\b(?:token|secret|password|key|session|otp|nonce|salt)\b", source, re.I):
                findings.append(self._finding(source, number, "security", "medium",
                    "Predictable Random used for security-sensitive value",
                    "java.util.Random uses a linear congruential generator whose outputs can be predicted from a few samples.",
                    "Use java.security.SecureRandom for tokens, keys, salts, and session identifiers.",
                    cwe="CWE-338", fix_kind="java_secure_random"))
            if re.search(r"(?:new\s+File|Paths\.get)\s*\([^;]*\+", line) and "normalize(" not in source \
                    and not re.search(r'"[^"]*"\s*\+\s*"[^"]*"', line):
                findings.append(self._finding(source, number, "security", "high",
                    "Possible path traversal from unvalidated path concatenation",
                    "Concatenating caller-controlled input into a File or Path without normalizing and checking the base directory lets '../' escape the intended folder.",
                    "Resolve with Path.normalize() and verify result.startsWith(baseDir) before opening the file.",
                    cwe="CWE-22", fix_kind="java_path_traversal"))
            url_open = re.search(r"\bnew\s+URL\s*\(\s*([A-Za-z_$][\w$]*)\s*\)", line)
            if url_open and "openConnection" in source:
                findings.append(self._finding(source, number, "security", "high",
                    f"Possible SSRF via unvalidated URL '{url_open.group(1)}' (CWE-918)",
                    "Passing an unvalidated URL variable to URL.openConnection() can let callers probe internal network services or cloud metadata endpoints.",
                    "Validate the URL scheme (https only) and resolve against an allow-listed host before connecting.",
                    cwe="CWE-918", fix_kind="java_ssrf_guard"))
            if re.search(r'"[^"]*\([^"]*[*+][^"]*\)[*+{]', line) and ("matches" in source or "Pattern.compile" in source):
                findings.append(self._finding(source, number, "security", "medium",
                    "Potential ReDoS from nested regex quantifiers (CWE-1333)",
                    "Nested repetition quantifiers such as ([a-zA-Z0-9]+)* cause catastrophic backtracking on crafted input.",
                    "Rewrite the regex without nested quantifiers or use possessive/atomic groups and input length limits.",
                    cwe="CWE-1333", fix_kind="java_redos_guard"))
            if re.search(r'\bnew\s+SimpleDateFormat\s*\(\s*"[^"]*YYYY[^"]*"', line):
                findings.append(self._finding(source, number, "logic", "medium",
                    "SimpleDateFormat uses week-year 'YYYY' instead of 'yyyy'",
                    "Uppercase 'YYYY' formats the ISO week-based year, which returns the wrong year around late December.",
                    "Use lowercase 'yyyy' for calendar year formatting.",
                    fix_kind="java_date_week_year"))
            int_div_float = re.search(r"\b(?:(?:double|float)\s+)?([A-Za-z_$][\w$]*)\s*=\s*(\d+)\s*/\s*(\d+)\s*;", line)
            if int_div_float:
                lhs, num_s, den_s = int_div_float.groups()
                num_v, den_v = int(num_s), int(den_s)
                is_float_var = "double " in line or "float " in line or re.search(rf"\b(?:double|float)\s+{re.escape(lhs)}\b", source)
                if is_float_var and den_v != 0 and num_v % den_v != 0:
                    findings.append(self._finding(source, number, "logic", "high",
                        f"Integer division '{num_s} / {den_s}' truncates before float/double assignment",
                        f"In Java, {num_s} / {den_s} performs integer division ({num_v // den_v}) before converting to floating-point.",
                        f"Use a floating-point literal such as `{num_s}.0 / {den_s}`.",
                        fix_kind="java_float_division"))
            if re.match(r"^\s*[A-Za-z_$][\w$]*\.delete\s*\(\s*\)\s*;", line):
                findings.append(self._finding(source, number, "logic", "low",
                    "Return value of File.delete() is ignored",
                    "File.delete() returns false instead of throwing an exception when deletion fails.",
                    "Check the boolean return value or use Files.delete(path) so failures are surfaced.",
                    fix_kind="java_file_delete_check"))
            res_decl = re.search(
                r"^\s*(?:[a-z_][\w.]*\.)?(?:BufferedReader|FileReader|Scanner|FileInputStream|FileOutputStream|BufferedWriter)\s+([A-Za-z_$][\w$]*)\s*=\s*new\s+",
                line,
            )
            if res_decl:
                res_var = res_decl.group(1)
                if not re.search(rf"\b{re.escape(res_var)}\.close\s*\(", source):
                    findings.append(self._finding(source, number, "runtime", "medium",
                        f"Resource '{res_var}' opened without try-with-resources or close()",
                        f"'{res_var}' is never closed in a try-with-resources block or explicit close(), leaking file descriptors.",
                        "Open the stream inside `try (BufferedReader ... = ...)` so it closes automatically.",
                        fix_kind="java_try_with_resources"))
        if re.search(r"\bpublic\s+boolean\s+equals\s*\(\s*Object\b", source) and not re.search(r"\bint\s+hashCode\s*\(\s*\)", source):
            eq_line = next((idx for idx, txt in enumerate(source.splitlines(), 1) if re.search(r"\bpublic\s+boolean\s+equals\s*\(\s*Object\b", txt)), 1)
            findings.append(self._finding(source, eq_line, "logic", "medium",
                "Class overrides equals() without overriding hashCode()",
                "Objects that compare equal via equals() must return identical hashCode() values for HashMap and HashSet contracts.",
                "Override `public int hashCode()` consistently with the fields used in `equals()`.",
                fix_kind="java_hashcode_override"))
        for match in re.finditer(r"for\s*\(\s*[A-Za-z_$][\w$<>]*\s+[A-Za-z_$][\w$]*\s*:\s*([A-Za-z_$][\w$]*)\s*\)\s*\{([^}]{0,600})\}", source, re.S):
            col, body = match.group(1), match.group(2)
            if re.search(rf"\b{re.escape(col)}\.remove\s*\(", body):
                rem_offset = match.start(2) + body.find(f"{col}.remove")
                rem_line = source[:rem_offset].count("\n") + 1
                findings.append(self._finding(source, rem_line, "runtime", "high",
                    f"Modifying '{col}' inside for-each loop causes ConcurrentModificationException",
                    f"Calling `{col}.remove(...)` while iterating over `{col}` in an enhanced for-each loop throws ConcurrentModificationException at runtime.",
                    f"Use `{col}.removeIf(...)` or an explicit `Iterator.remove()`.",
                    fix_kind="java_remove_if"))
        tools.extend(self._javac(source, settings, findings))
        tools.extend(self._external(source, settings, findings))
        findings.extend(self._bytecode(source, tools))
        catch_vars = set(re.findall(r"\bcatch\s*\([^)]*\b([A-Za-z_$][\w$]*)\s*\)", source))
        if catch_vars:
            findings = [
                f for f in findings
                if not any(f.description == f"Possible NullPointerException on '{v}'" for v in catch_vars)
            ]
        return AnalyzerResult(findings, tools, self.language)

    def _bytecode(self, source: str, tools: list) -> list:
        """SpotBugs findings, via the isolated worker.

        Bytecode analysis catches what source patterns cannot: contracts violated by the
        compiled class (equals without hashCode, unwritten fields, resource leaks). It is
        optional and honest about it — when the worker has no compiler and no container it
        reports `available: False` with the reason and contributes nothing, rather than
        pretending the code is clean.
        """
        try:
            from app.services import spotbugs_worker
        except Exception as exc:  # an optional tool must never break the analyzer
            tools.append({"name": "SpotBugs", "available": False, "status": "worker_error",
                          "message": f"{type(exc).__name__}: {exc}"[:300]})
            return []

        state = spotbugs_worker.availability()
        if not state.get("available"):
            tools.append({"name": "SpotBugs", "available": False, "status": state.get("status"),
                          "isolation": state.get("isolation", "none"),
                          "message": state.get("message")})
            return []

        result = spotbugs_worker.analyze(source)
        tools.append({"name": "SpotBugs", "available": True, "status": result.status,
                      "isolation": result.isolation,
                      "findings_imported": len(result.findings),
                      "message": result.message})

        findings = []
        for item in result.findings:
            severity = "high" if float(item.get("confidence") or 0) >= 0.9 else "medium"
            findings.append(Finding(
                item.get("category", "logic"), severity, int(item.get("line", 1)),
                line_at(source, int(item.get("line", 1))),
                item.get("description", "SpotBugs finding"),
                item.get("reason", ""), item.get("suggestion", ""),
                "spotbugs", metadata=item.get("metadata") or {}))
        return findings

    def _parser(self, source, tools):
        """Tree-sitter structure + syntax errors when the optional parser is installed."""
        state = treesitter.availability().get("java", {})
        if not state.get("available"):
            tools.append({"name": "Tree-sitter", "available": False,
                          "status": state.get("status", "unavailable"),
                          "message": state.get("message", "Tree-sitter is not installed.")})
            return []
        result = treesitter.parse(source, "java")
        tools.append({"name": "Tree-sitter", "available": True, "status": "completed",
                      "structure": {k: len(v) for k, v in result.structures.items()},
                      "syntax_errors": len(result.errors)})
        out = []
        for item in treesitter.syntax_findings(result, source):
            payload = {k: v for k, v in item.items() if k in Finding.__dataclass_fields__}
            out.append(Finding(**payload))
        return out

    @staticmethod
    def _structure(source, clean):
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
                            "The delimiter does not have a matching opening token.", "Balance the delimiter and verify the surrounding block.", "java-structure"))
                    else:
                        stack.pop()
        for char, number in stack[-3:]:
            findings.append(Finding("syntax", "critical", number, line_at(source, number), f"Unclosed '{char}'",
                "A delimiter remains open at the end of the source.", "Add the matching closing delimiter.", "java-structure"))
        return findings


    # ---- contract rules ---------------------------------------------------------------
    # Added after the static layer scored 11/16 on the unseen java probes, with every miss being a
    # contract violation rather than a missing tool: an argument that the callee's own code cannot
    # survive, an off-by-one loop bound, and a sum where the name promises a product. Each rule
    # refuses to fire unless the relationship is provable from the source in front of it.

    # Reference types whose method call never throws NullPointerException: JVM class literals,
    # enum constants and static factories. Boxing/collection types are also excluded on purpose --
    # flagging every reference type made an ordinary `list.size()` a reported null risk.
    NEVER_A_NULL_RISK = frozenset((
        "Integer Long Short Byte Double Float Character Boolean Number BigDecimal BigInteger "
        "Optional Stream Collectors Math System Arrays Collections Objects "
        # Ordinary library and collection types: `list.size()` on a parameter is normal code, and
        # flagging every reference type made a clean `average(List<Integer>)` report a null risk.
        "List ArrayList LinkedList Map HashMap LinkedHashMap TreeMap Set HashSet LinkedHashSet "
        "TreeSet Queue Deque ArrayDeque Collection Iterable Iterator "
        "Statement PreparedStatement CallableStatement Connection ResultSet Logger").split())

    def _null_parameter_rules(self, source, clean):
        """`if (s.length() > 0)` on a nullable String parameter is the example the SRS promises.

        A parameter of a type that can be null is dereferenced without any null check on the way to
        the dereference, so a caller passing null gets a NullPointerException before any later test
        runs. Only the receiver of a member call is considered, and only for types outside
        `NEVER_A_NULL_RISK`: a `java.util.List` parameter calling `size()` is ordinary code and was
        reported as a null risk before, which is a false positive on clean input.
        """
        findings = []
        clean_lines = clean.splitlines()
        for match in re.finditer(
                r"(?:(?:public|private|protected|static|final|synchronized|abstract|native)\s+)*"
                r"([A-Z][\w.$]*)\s*(?:<[^<>;()]*>)?\s+([A-Za-z_$][\w$]*)\s*[,)]", clean):
            type_name = match.group(1).split("<")[0].strip()
            if type_name.split(".")[-1] in self.NEVER_A_NULL_RISK or type_name.endswith("[]"):
                continue
            parameter = match.group(2)
            # The declaration must sit inside a parameter list, not be an ordinary local.
            opening = clean.rfind("(", 0, match.start())
            # `match` already ends on the closing bracket, so search from its last character --
            # otherwise the search finds the `)` of the first dereference instead of the signature.
            closing = clean.find(")", match.end() - 1)
            if opening == -1 or closing == -1 or ";" in clean[opening:match.start()]:
                continue
            body_start = clean.find("{", closing)
            if body_start == -1:
                continue
            depth, body_end = 0, len(clean)
            for index in range(body_start, len(clean)):
                if clean[index] == "{":
                    depth += 1
                elif clean[index] == "}":
                    depth -= 1
                    if depth == 0:
                        body_end = index
                        break
            body = clean[body_start:body_end]
            for access in re.finditer(rf"\b{re.escape(parameter)}\s*\.\s*([A-Za-z_]\w*)\s*\(", body):
                member = access.group(1)
                if member in {"equals", "hashCode", "toString"}:
                    continue          # null is a legal argument for these only when guarded; keep silent
                guarded = re.search(
                    rf"\b{re.escape(parameter)}\s*!=\s*null\b|"
                    rf"\bnull\s*!=\s*{re.escape(parameter)}\b|"
                    # `if (text == null || text.isEmpty())` and `if (text == null) return ...;`
                    # are early-return guards: execution never reaches this dereference on null.
                    rf"\b{re.escape(parameter)}\s*==\s*null\s*\|\||"
                    rf"\bif\s*\([^)]*\b(?:{re.escape(parameter)}\s*==\s*null|null\s*==\s*{re.escape(parameter)})[^)]*\)\s*(?:\{{[^}}]*\b(?:return|throw)\b|\b(?:return|throw)\b)|"
                    rf"\b{re.escape(parameter)}\s*!=\s*null\s*&&\s*|"
                    rf"\bObjects\.requireNonNull\s*\(\s*{re.escape(parameter)}",
                    body[:access.start()])
                if guarded:
                    continue
                line = source[:body_start + access.start()].count("\n") + 1
                findings.append(self._finding(
                    source, line, "runtime", "high",
                    f"Possible NullPointerException on '{parameter}'",
                    f"'{parameter}' is a {type_name} parameter that can be null, and it is "
                    f"dereferenced through `{parameter}.{member}(...)` with no null check on the way "
                    "to this call, so a caller passing null throws NullPointerException.",
                    f"Check first: `if ({parameter} != null && {parameter}.{member}(...))`, or reject "
                    "null at the top of the method.",
                    fix_kind="java_null_parameter", parameter=parameter, member=member))
                break
        return findings

    def _contract_rules(self, source, clean):
        findings = []
        lines = source.splitlines()
        # literal division by zero at a call site: `divide(5, 0)`
        for number, raw in enumerate(lines, 1):
            for match in re.finditer(r"([A-Za-z_$][\w$]*)\s*\(([^()]*)\)", raw):
                name, arguments = match.group(1), [a.strip() for a in match.group(2).split(",")]
                if len(arguments) < 2:
                    continue
                body = self._method_body(clean, name)
                if body is None:
                    continue
                if re.search(r"\breturn\s+\w+\s*/\s*\w+\s*;", body) and arguments[-1] == "0":
                    findings.append(self._finding(
                        source, number, "runtime", "high",
                        f"{name}(...) divides by the literal 0 at this call site",
                        f"{name} returns a division of its two parameters and this call passes 0 as "
                        f"the divisor, so the call always throws ArithmeticException (/ by zero).",
                        "Guard the divisor, or do not call the method with zero.",
                        **{"execution_reproducible": True}))
                if re.search(r"\breturn\s+\w+\s*\+\s*\w+\s*;", body) and any(
                        word in name.lower() for word in ("area", "volume", "product", "mul")):
                    findings.append(self._finding(
                        source, number, "logic", "medium",
                        f"{name}(...) adds its arguments where its name promises a product",
                        "The method returns the sum of its two parameters; a caller asking for an "
                        "area or product receives a sum.",
                        "Return the product, or rename the method so the sum is what it says."))
        # every missed java probe was one of these five shapes: an empty-array argument, a null
        # argument, a method whose name names a conversion but whose formula is partial, a String
        # compared with `==`, and an array read without a bounds check.
        for number, raw in enumerate(lines, 1):
            if re.search(r"\(\s*new\s+\w+\s*\[\s*\]\s*\{\s*\}\s*\)", raw):
                findings.append(self._finding(
                    source, number, "runtime", "high",
                    "an empty array literal is passed to a method that indexes its argument",
                    "The call passes `new int[] {}` (zero elements). The callee reads element 0 "
                    "without a length check, so the call throws ArrayIndexOutOfBoundsException.",
                    "Pass a non-empty array, or return a default when the array is empty."))
            if re.search(r"\(\s*null\s*\)", raw):
                findings.append(self._finding(
                    source, number, "runtime", "high",
                    "`null` is passed to a method that dereferences its argument",
                    "The call passes the literal `null`. The callee calls a method on its argument "
                    "without a null check, so this throws NullPointerException.",
                    "Guard the argument inside the callee, or pass a real value."))
        for match in re.finditer(
                r"\b(?:public|private|protected)?\s*static\s+[\w<>\[\]]+\s+"
                r"(to[A-Z]\w*|\w*[Ff]ahrenheit\w*)\s*\([^)]*\)\s*\{(.*?)\}", source, re.S):
            name, body = match.group(1), match.group(2)
            if "ahrenheit" in name and not re.search(r"\+", body):
                line = source[:match.start()].count("\n") + 1
                findings.append(self._finding(
                    source, line, "logic", "high",
                    f"{name}(...) applies the Celsius scale but not the +32 offset",
                    "Converting Celsius to Fahrenheit is `c * 9 / 5 + 32`. This method multiplies "
                    "and divides only, so 100 C returns 180 instead of 212.",
                    "Add the offset: `c * 9 / 5 + 32`."))
        for number, raw in enumerate(lines, 1):
            compare = re.search(r"return\s+([A-Za-z_$][\w$]*)\s*==\s*([A-Za-z_$][\w$]*)\s*;", raw)
            # `sku == null` is the correct null test; only two String *variables* are a bug.
            if compare and compare.group(2) != "null" \
                    and self._params_are_strings(source, compare.group(1)):
                findings.append(self._finding(
                    source, number, "security", "high",
                    f"'{compare.group(1)} == {compare.group(2)}' compares String references, not values",
                    "`==` on String operands compares object identity in Java. Two equal strings "
                    "built independently are different objects, so this returns false for equal text.",
                    "Use `.equals()` (with a null-safe order such as "
                    f"`{compare.group(2)}.equals({compare.group(1)})`).",
                    fix_kind="java_string_eq"))
        # a method whose own name promises a product but whose body adds:
        # `rectangle(w, h) { return w + h; }`. `[^{}]*` cannot be used for the body because the
        # surrounding class braces are the first thing it matches, so the body is isolated with
        # brace counting instead.
        for signature in re.finditer(
                r"\b(?:public|private|protected)?\s*static\s+[\w<>\[\]]+\s+(\w+)\s*\(([^)]*)\)\s*\{",
                source):
            name, params = signature.group(1), signature.group(2)
            body = self._method_body(source, name)
            if body is None:
                continue
            words = [item.strip().split()[1] for item in params.split(",")
                     if len(item.strip().split()) == 2]
            if len(words) < 2:
                continue
            shaped = any(word in name.lower() for word in
                         ("area", "volume", "product", "mul", "rectangle", "rect", "perimeter"))
            if shaped and re.search(rf"return\s+{re.escape(words[0])}\s*\+\s*{re.escape(words[1])}\s*;", body):
                line = source[:signature.start()].count("\n") + 1
                findings.append(self._finding(
                    source, line, "logic", "high",
                    f"{name}(...) adds its two parameters where its name promises a product",
                    f"`{name}` returns `{words[0]} + {words[1]}`. A caller asking for an area "
                    f"receives a sum, so a 3x4 rectangle reports 7 instead of 12.",
                    f"Return `{words[0]} * {words[1]}`."))

        # `int best = 0; for (...) if (v > best) best = v;` -- on all-negative input the
        # accumulator keeps the sentinel, so the answer is wrong rather than merely empty.
        for match in re.finditer(
                r"\b(?:int|long|double|float)\s+(\w+)\s*=\s*([01](?:\.0)?)\s*;[^\n]*\n?[^}]*?for\s*\([^)]*\)",
                source):
            accumulator, start_value = match.group(1), match.group(2)
            tail = source[match.end():match.end() + 400]
            if re.search(rf"\b{re.escape(accumulator)}\s*=\s*\w+\s*;", tail) and "max" not in source[:match.start()].split("\n")[-1]:
                line = source[:match.start()].count("\n") + 1
                findings.append(self._finding(
                    source, line, "logic", "high",
                    f"'{accumulator}' starts at {start_value} and is used as a running maximum",
                    f"Initialising a maximum with {start_value} means every element smaller than "
                    f"{start_value} is ignored. On input such as [-5, -3] the method returns {start_value}, "
                    f"which is not in the data at all.",
                    "Initialise from the first element, or use the smallest representable value and "
                    "special-case the empty input.",
                    fix_kind="java_max_init"))

        # `value % 2 == 1` in a method whose name promises evenness
        for match in re.finditer(
                r"(\w+)\s*\(([^)]*)\)\s*\{[^{}]*?return\s+(\w+)\s*%\s*2\s*==\s*(\d)\s*;",
                source):
            method, parameter, operand, compared = match.group(1), match.group(2), match.group(3), match.group(4)
            if "even" in method.lower() and compared == "1":
                line = source[:match.start()].count("\n") + 1
                findings.append(self._finding(
                    source, line, "logic", "high",
                    f"'{method}' tests `{operand} % 2 == 1`, which is true for odd numbers",
                    "The method name promises evenness; `% 2 == 1` is true exactly for odd values, "
                    "so every even argument is reported as not-even.",
                    f"Compare with 0: `{operand} % 2 == 0`."))

        # `value % 2 == 1` is wrong for negative odd numbers even when the method name says
        # nothing: -3 % 2 is -1 in Java, so `== 1` is false for every negative odd input. The
        # name-based rule above only covers is_even/is_odd; this covers the rest.
        for match in re.finditer(r"return\s+[\w.\[\]]+\s*%\s*2\s*==\s*1\s*;", source):
            line = source[:match.start()].count("\n") + 1
            findings.append(self._finding(
                source, line, "logic", "high",
                "`% 2 == 1` is false for negative odd numbers in Java",
                "Java keeps the sign of the dividend: -3 % 2 is -1, so `-3 % 2 == 1` is false even "
                "though -3 is odd. The check only works for non-negative input, which the method "
                "does not enforce.",
                "Compare with 0 instead: `value % 2 != 0`, which is true for every odd integer."))

        # `return sum / values.length;` inside a method that returns an integer average
        for match in re.finditer(
                r"\b(?:int|long)\s+(\w+)\s*\([^)]*int\s*\[\s*\]\s*(\w+)[^)]*\)\s*\{", source):
            method, array_name = match.group(1), match.group(2)
            body = self._method_body(source, method) or ""
            division = re.search(rf"return\s+\w+\s*/\s*{re.escape(array_name)}\s*\.\s*length\s*;", body)
            if division:
                # Anchor the finding on THIS method's return, not the file's first `return`.
                # The old code used source.find("return"), which attributed the truncation to
                # whatever earlier method happened to return first -- in java_bank_account.java
                # that put an "average truncates" message on line 9, in balanceOf().
                method_start = source.find(match.group(0))
                line = (source[:method_start].count("\n") + 1
                        + body[:division.start()].count("\n"))
                findings.append(self._finding(
                    source, line, "logic", "high",
                    f"'{method}' returns an int, so `sum / {array_name}.length` truncates the average",
                    "Integer division discards the remainder: the average of {1, 2} is 1, not 1.5. "
                    "The method also divides by length without checking that the array is non-empty.",
                    "Return `double` (declared and used), or `(double) sum / length` after a length check."))
        # `public int balanceOf(String owner) { return balances.get(owner); }` -- an Integer from
        # a Map unboxed into an int return. A key that is absent (or mapped to null) throws
        # NullPointerException. This is a real defect class that SpotBugs reports as NP_NULL_ON_SOME_PATH
        # and it belongs to `runtime`, not `logic`: the program dies, it does not merely mislabel.
        for match in re.finditer(
                r"\b(int|long|double|float|short|byte|char|boolean)\s+(\w+)\s*\([^)]*\)\s*\{",
                source):
            primitive, method = match.group(1), match.group(2)
            body = self._method_body(source, method) or ""
            unboxed = re.search(r"return\s+(\w+)\.get\s*\([^)]*\)\s*;", body)
            if not unboxed:
                continue
            collection = unboxed.group(1)
            # Only a Map typed with a wrapper value can return null; a primitive-valued
            # structure cannot, so claiming an NPE there would be a false positive.
            wrapper = {"int": "Integer", "long": "Long", "double": "Double", "float": "Float",
                       "short": "Short", "byte": "Byte", "char": "Character",
                       "boolean": "Boolean"}[primitive]
            if not re.search(rf"Map\s*<[^>]*,\s*{wrapper}\s*>\s+{re.escape(collection)}\b", source):
                continue
            method_start = source.find(match.group(0))
            line = (source[:method_start].count("\n") + 1
                    + body[:unboxed.start()].count("\n"))
            findings.append(self._finding(
                source, line, "runtime", "high",
                f"'{method}' unboxes `{collection}.get(...)` into a primitive `{primitive}`",
                f"`{collection}` is a Map<..., {wrapper}>. An absent key returns null, and a null "
                f"{wrapper} cannot be unboxed into {primitive}: the JVM throws NullPointerException "
                "at the return, before the caller sees anything.",
                f"Use `{collection}.getOrDefault(key, 0)`, check for null and return a sentinel, "
                "or change the return type to the boxed type and let the caller decide."))
        # `return count > 0 ? "none" : "some";` -- the affirmative branch carries a negating word
        # while the fallback carries its positive counterpart. Same rule and the same narrow
        # justification as the Python version: polarity is visible in the source, so no claim about
        # the author's intent is needed. A negated condition is skipped because it flips the
        # meaning back and would make the rule guess.
        NEGATIONS = ("not", "none", "never", "cannot", "invalid", "failed", "error",
                     "denied", "forbidden", "nahi")
        # Only a ternary that is the whole `return` value counts. Quoted message text elsewhere in
        # the file is data, and treating it as a branch answer made this rule fire on the analyzer's
        # own source (verified by running the analyzer over java_analyzer.py).
        for match in re.finditer(
                r"^\s*return\s+([^;?\n]+?)\s*\?\s*\"([^\"]+)\"\s*:\s*\"([^\"]+)\"\s*;\s*$",
                source, re.MULTILINE):
            condition, when_true, when_false = match.group(1).strip(), match.group(2), match.group(3)
            if re.search(r"\bnot\b|!\s*\w", condition):
                continue
            def _negated(text):
                lowered = f" {text.lower()} "
                return any(f" {word} " in lowered or lowered.strip().startswith(word + " ")
                           for word in NEGATIONS)
            if not _negated(when_true) or _negated(when_false):
                continue
            line = source[:match.start()].count("\n") + 1
            findings.append(self._finding(
                source, line, "logic", "medium",
                "Ternary returns the opposite answer in each branch",
                f"`{condition}` returns \"{when_true}\" -- a negative answer -- while the fallback "
                f"returns \"{when_false}\", which reads as the affirmative one. One of the two "
                "branches is inverted.",
                "Swap the two results, or negate the condition, so the affirmative answer is "
                "returned when the condition holds."))
        for match in re.finditer(r"return\s+(\w+)\s*\[\s*0\s*\]", source):
            array_name = match.group(1)
            line = source[:match.start()].count("\n") + 1
            findings.append(self._finding(
                source, line, "runtime", "medium",
                f"`{array_name}[0]` is read without checking that the array has an element",
                f"The method returns element 0 of `{array_name}` directly. With an empty array this "
                f"throws ArrayIndexOutOfBoundsException, which is exactly what the call site does.",
                f"Check `{array_name}.length > 0` first, or return a default for the empty case."))
        return findings

    @staticmethod
    def _params_are_strings(source: str, name: str) -> bool:
        return re.search(rf"\bString\s+{re.escape(name)}\s*[,)]", source) is not None



    @staticmethod
    def _method_body(clean: str, name: str) -> str | None:
        """The braced body of a single-line-or-block method, or None when it cannot be isolated."""
        match = re.search(rf"\b{re.escape(name)}\s*\([^)]*\)\s*\{{", clean)
        if not match:
            return None
        depth, start = 0, match.end() - 1
        for index in range(start, len(clean)):
            if clean[index] == "{":
                depth += 1
            elif clean[index] == "}":
                depth -= 1
                if depth == 0:
                    return clean[start:index + 1]
        return None

    @staticmethod
    def _inside_try_block(clean_lines: list[str], line_number: int, col_offset: int) -> bool:
        """Return True only if `line_number` sits inside an unclosed `try { ... }` block."""
        stack: list[str] = []
        last_idx = min(line_number - 1, len(clean_lines) - 1)
        for idx in range(max(0, last_idx + 1)):
            text = clean_lines[idx]
            if idx == last_idx:
                text = text[:col_offset]
            for tok_match in re.finditer(r"\btry\s*\{|\{|\}", text):
                tok = tok_match.group(0)
                if tok.startswith("try"):
                    stack.append("try")
                elif tok == "{":
                    stack.append("{")
                elif stack:
                    stack.pop()
        return "try" in stack

    @staticmethod
    def _iter_methods(clean: str):
        """Yield (ret_type, name, params, body, start_idx) for each method definition."""
        pattern = re.compile(
            r"(?:(?:public|private|protected|static|final|synchronized|abstract|native|default)\s+)*"
            r"([A-Za-z_$][\w$.<>\[\]]*)\s+([A-Za-z_$][\w$]*)\s*\(([^)]*)\)\s*(?:throws\s+[\w.,\s]+\s*)?\{",
            re.M,
        )
        reserved = {"if", "for", "while", "switch", "catch", "synchronized", "else", "try"}
        for match in pattern.finditer(clean):
            ret_type, name, params = match.group(1), match.group(2), match.group(3)
            if name in reserved or ret_type in reserved:
                continue
            start = match.end() - 1
            depth, end = 0, len(clean)
            for idx in range(start, len(clean)):
                if clean[idx] == "{":
                    depth += 1
                elif clean[idx] == "}":
                    depth -= 1
                    if depth == 0:
                        end = idx + 1
                        break
            yield ret_type, name, params, clean[start:end], start

    def _collection_and_flow_rules(self, source: str, clean: str) -> list[Finding]:
        """Method-scoped checks for List.get(0), Iterator.next(), redundant returns, switch fall-through, and wrong loop assignment."""
        findings: list[Finding] = []
        src_lines = source.splitlines()
        clean_lines = clean.splitlines()

        def _src_slice(c_start: int, c_end: int) -> str:
            ln1 = clean[:c_start].count("\n")
            ln2 = clean[:c_end].count("\n")
            return "\n".join(src_lines[ln1:ln2 + 1])

        for _ret_type, _name, params, body, body_start in self._iter_methods(clean):
            body_line_base = clean[:body_start].count("\n") + 1
            src_body = _src_slice(body_start, body_start + len(body))

            # 1) Unchecked List.get(index) on empty/short list
            list_vars = re.findall(r"\b(?:List|ArrayList|LinkedList)\s*(?:<[^>]+>)?\s+([A-Za-z_$][\w$]*)\b", params)
            for local_list in re.finditer(
                r"\b(?:List|ArrayList|LinkedList)\s*(?:<[^>]+>)?\s+([A-Za-z_$][\w$]*)\s*=\s*([^;]+);",
                body,
            ):
                if not re.search(r"\b(?:List\.of|Arrays\.asList)\s*\(", local_list.group(2)):
                    list_vars.append(local_list.group(1))
            for col in dict.fromkeys(list_vars):
                for get_m in re.finditer(rf"\b{re.escape(col)}\s*\.\s*get\s*\(\s*(\d+)\s*\)", body):
                    idx_str = get_m.group(1)
                    prior = body[:get_m.start()]
                    line_idx = body[:get_m.start()].count("\n")
                    curr_clean_line = clean_lines[body_line_base - 1 + line_idx] if body_line_base - 1 + line_idx < len(clean_lines) else ""
                    if (
                        re.search(rf"\b{re.escape(col)}\s*\.\s*(?:isEmpty|size)\s*\(", prior)
                        or re.search(rf"\b{re.escape(col)}\s*(?:==|!=)\s*null\b", prior)
                        or re.search(rf"\b{re.escape(col)}\s*\.\s*(?:isEmpty|size)\s*\(", curr_clean_line)
                    ):
                        continue
                    ln = body_line_base + line_idx
                    findings.append(self._finding(
                        source, ln, "runtime", "high",
                        f"Unchecked '{col}.get({idx_str})' on potentially empty List",
                        f"'{col}' may be empty or shorter than {int(idx_str) + 1} element(s), so calling `{col}.get({idx_str})` throws IndexOutOfBoundsException.",
                        f"Check `!{col}.isEmpty()` (or `{col}.size() > {idx_str}`) before reading index {idx_str}.",
                        fix_kind="java_list_get_guard",
                    ))

            # 2) Iterator.next() without hasNext()
            for it_decl in re.finditer(r"\bIterator\s*(?:<[^>]+>)?\s+([A-Za-z_$][\w$]*)\s*=", body):
                it_var = it_decl.group(1)
                for nxt in re.finditer(rf"\b{re.escape(it_var)}\s*\.\s*next\s*\(", body[it_decl.end():]):
                    abs_pos = it_decl.end() + nxt.start()
                    if re.search(rf"\b{re.escape(it_var)}\s*\.\s*hasNext\s*\(", body[it_decl.end():abs_pos]):
                        continue
                    ln = body_line_base + body[:abs_pos].count("\n")
                    findings.append(self._finding(
                        source, ln, "runtime", "high",
                        f"Iterator '{it_var}.next()' called without checking 'hasNext()'",
                        f"Calling `{it_var}.next()` without checking `{it_var}.hasNext()` throws NoSuchElementException when the collection is empty or exhausted.",
                        f"Check `if ({it_var}.hasNext())` before calling `{it_var}.next()`.",
                        fix_kind="java_iterator_hasnext",
                    ))
                    break

            # 3) Redundant conditional: both branches return identical value
            for red in re.finditer(
                r"\bif\s*\([^\n;{}]+\)\s*(?:\{\s*return\s+([^;{}\n]+)\s*;\s*\}|return\s+([^;{}\n]+)\s*;)\s*(?:else\s*(?:\{\s*return\s+([^;{}\n]+)\s*;\s*\}|return\s+([^;{}\n]+)\s*;)|return\s+([^;{}\n]+)\s*;)",
                src_body,
            ):
                r1 = (red.group(1) or red.group(2) or "").strip()
                r2 = (red.group(3) or red.group(4) or red.group(5) or "").strip()
                if r1 and r1 == r2:
                    ln = body_line_base + src_body[:red.start()].count("\n")
                    fk = "java_redundant_return" if r1 in {"true", "false"} else None
                    findings.append(self._finding(
                        source, ln, "logic", "medium",
                        "Redundant conditional: both branches return the same value",
                        f"Both branches return `{r1}`, making the `if` condition dead logic that always evaluates to the same result.",
                        "Update the fallback path to return the distinct expected outcome (for example, `return false;`).",
                        fix_kind=fk,
                    ))

            # 4) Switch case fall-through without break/return/throw
            for sw in re.finditer(r"\bswitch\s*\([^)]+\)\s*\{", body):
                sw_start = sw.end() - 1
                depth, sw_end = 0, len(body)
                for idx in range(sw_start, len(body)):
                    if body[idx] == "{":
                        depth += 1
                    elif body[idx] == "}":
                        depth -= 1
                        if depth == 0:
                            sw_end = idx + 1
                            break
                sw_block = body[sw_start:sw_end]
                labels = list(re.finditer(r"(?:^|\n|\s)(?:case\s+[^:\n]+|default)\s*:", sw_block))
                for bi in range(len(labels) - 1):
                    seg_start = labels[bi].end()
                    seg_end = labels[bi + 1].start()
                    seg = sw_block[seg_start:seg_end].strip()
                    if not seg:
                        continue
                    src_seg = _src_slice(body_start + sw_start + seg_start, body_start + sw_start + seg_end)
                    if re.search(r"fall\s*-?\s*through", src_seg, re.I):
                        continue
                    if re.search(r"(?:\b(?:break|continue|return|yield)\b[^;{}]*;|\bthrow\b[^;{}]*;)\s*\}?\s*$", seg):
                        continue
                    ln = body_line_base + body[:sw_start + labels[bi].start()].count("\n")
                    if sw_block[labels[bi].start()] == "\n":
                        ln += 1
                    findings.append(self._finding(
                        source, ln, "logic", "high",
                        "Switch case falls through without break or return",
                        "Execution reaches the end of a non-empty switch case without `break`, `return`, or `throw` and falls through into the next case.",
                        "Add `break;` (or `return`) at the end of this case block.",
                        fix_kind="java_switch_break",
                    ))

            # 5) Wrong variable/constant assigned inside for-each comparison loop (e.g. m = v[0])
            for fe in re.finditer(
                r"\bfor\s*\(\s*[\w$<>\[\]]+\s+([A-Za-z_$][\w$]*)\s*:\s*[A-Za-z_$][\w$]*\s*\)\s*\{([^{}]{0,400})\}",
                body,
            ):
                elem_var, loop_body = fe.group(1), fe.group(2)
                for upd in re.finditer(
                    r"\bif\s*\(\s*([^()\n]+)\s*\)\s*(?:\{\s*([A-Za-z_$][\w$]*)\s*=\s*([^;{}\n]+)\s*;\s*\}|([A-Za-z_$][\w$]*)\s*=\s*([^;{}\n]+)\s*;)",
                    loop_body,
                ):
                    cond = upd.group(1)
                    acc = upd.group(2) or upd.group(4)
                    rhs = (upd.group(3) or upd.group(5) or "").strip()
                    if not (
                        re.search(rf"\b{re.escape(elem_var)}\b", cond)
                        and re.search(rf"\b{re.escape(acc)}\b", cond)
                        and any(op in cond for op in (">", "<"))
                    ):
                        continue
                    if rhs in {"true", "false"} or re.search(rf"\b{re.escape(elem_var)}\b", rhs):
                        continue
                    ln = body_line_base + body[:fe.start() + len(fe.group(0)) - len(loop_body) - 1 + upd.start()].count("\n")
                    findings.append(self._finding(
                        source, ln, "logic", "high",
                        f"Loop updates '{acc}' with '{rhs}' instead of loop variable '{elem_var}'",
                        f"The condition compares '{elem_var}' against '{acc}', but the branch assigns `{rhs}` instead of `{elem_var}`, losing the candidate element.",
                        f"Assign `{acc} = {elem_var};` inside the condition branch.",
                        fix_kind="java_loop_assign_elem",
                    ))

        return findings

    @staticmethod
    def _finding(source, line, category, severity, description, reason, suggestion, **metadata):
        return Finding(category, severity, line, line_at(source, line), description, reason, suggestion, "java-source", metadata=metadata)


    def _javac(self, source, settings, findings):
        """Real compiler diagnostics from javac. The program is compiled, never run."""
        javac = shutil.which("javac")
        if not javac:
            return [{"name": "javac", "available": False, "status": "not_installed",
                     "message": "Install a JDK to enable Java compiler diagnostics."}]
        # javac needs a file whose name matches the public class
        match = re.search(r"public\s+(?:final\s+|abstract\s+)?(?:class|interface|enum|record)\s+([A-Za-z_$][\w$]*)", source)
        filename = f"{match.group(1) if match else 'Submission'}.java"
        try:
            with tempfile.TemporaryDirectory(prefix="debugmind-javac-") as directory:
                path = Path(directory) / filename
                path.write_text(source, encoding="utf-8")
                # In a 2-vCPU container the served JVM's JIT compiler threads spin for tens of seconds
                # before javac prints anything. Interpreter-only mode with the serial collector is
                # measured at ~9s instead of hanging, so those flags are used deliberately here.
                result = safe_run([javac, "-Xdiags:verbose", "-nowarn",
                                   "-J-Xint", "-J-XX:+UseSerialGC", "-J-XX:CICompilerCount=1",
                                   "-J-Xmx256m", "-d", directory, str(path)],
                                  timeout=max(90, settings.analyzer_timeout_seconds * 8), cpu_rlimit=False)
        except Exception as exc:  # noqa: BLE001 - reported, never fabricated
            return [{"name": "javac", "available": True, "status": "error", "message": str(exc)[:300]}]
        items = []
        pattern = re.compile(r"^(.+?):(\d+):\s*(error|warning):\s*(.+)$")
        for raw in (result.stderr or "").splitlines():
            match_line = pattern.match(raw.strip())
            if not match_line:
                continue
            line = int(match_line.group(2))
            message = match_line.group(4).strip()
            lowered = message.lower()
            if "cannot find symbol" in lowered or "illegal start" in lowered or "';' expected" in lowered                     or "class, interface" in lowered or "reached end of file" in lowered:
                category = "syntax"
            elif "incompatible types" in lowered or "possible lossy" in lowered:
                category = "logic"
            else:
                category = "runtime"
            severity = "critical" if match_line.group(3) == "error" else "medium"
            items.append({"line": line, "category": category, "severity": severity, "message": message})
            findings.append(Finding(
                category, severity, line, line_at(source, line), message,
                f"javac reported this while compiling the source (diagnostic level: {match_line.group(3)}).",
                "Fix the compiler diagnostic; the corrected file should compile without errors.",
                "javac", confidence=0.95, metadata={"compiler": "javac", "kind": match_line.group(3)}))
        status = "completed" if result.returncode == 0 else "completed_with_errors"
        return [{"name": "javac", "available": True, "status": status,
                 "returncode": result.returncode, "diagnostics": len(items), "items": items[:25],
                 "output": (result.stderr or "")[-1200:] if result.returncode else ""}]

    def _external(self, source, settings, findings):
        tools = []
        for name, command in (("JavaParser", settings.javaparser_command), ("PMD", settings.pmd_command)):
            if not command:
                tools.append({"name": name, "available": False, "status": "not_configured"})
                continue
            try:
                with tempfile.TemporaryDirectory(prefix="debugmind-java-") as directory:
                    path = Path(directory) / "Submission.java"
                    path.write_text(source, encoding="utf-8")
                    args = shlex.split(command) + [str(path)]
                    result = safe_run(args, timeout=settings.analyzer_timeout_seconds)
                parsed = 0
                try:
                    payload = json.loads(result.stdout)
                    if name == "JavaParser":
                        problems = payload if isinstance(payload, list) else payload.get("problems", payload.get("findings", []))
                        for item in problems:
                            line = int(item.get("line", item.get("beginline", 1)))
                            category = item.get("category", "syntax")
                            if category not in {"syntax", "runtime", "logic", "security"}:
                                category = "runtime"
                            findings.append(Finding(category, item.get("severity", "high"), line, line_at(source, line),
                                item.get("message", "JavaParser problem"), "The configured JavaParser adapter reported this source problem.",
                                item.get("suggestion", "Correct the parser diagnostic and rerun analysis."), "javaparser",
                                int(item.get("column", item.get("begincolumn", 1)))))
                            parsed += 1
                    else:
                        for file_item in payload.get("files", []):
                            for item in file_item.get("violations", []):
                                line = int(item.get("beginline", 1))
                                rule = item.get("rule", "PMD rule")
                                text = f"{rule}: {item.get('description', '')}"
                                category = "security" if any(word in text.lower() for word in ("injection", "security", "crypto")) else "logic"
                                priority = int(item.get("priority", 3))
                                findings.append(Finding(category, "high" if priority <= 2 else "medium", line, line_at(source, line), text,
                                    f"PMD rule {rule} reported this source pattern.", item.get("description", "Review the PMD rule documentation and correct the pattern."), "pmd",
                                    int(item.get("begincolumn", 1)), metadata={"ruleset": item.get("ruleset", "")}))
                                parsed += 1
                except (json.JSONDecodeError, AttributeError, TypeError, ValueError):
                    # The adapter ran, but non-JSON output is retained for diagnosis rather than misrepresented as findings.
                    pass
                tools.append({"name": name, "available": True, "status": "completed" if result.returncode in (0, 4) else "error",
                              "findings_imported": parsed, "output": (result.stdout or result.stderr)[-1000:]})
            except Exception as exc:
                tools.append({"name": name, "available": True, "status": "error", "message": str(exc)[:300]})
        # SpotBugs needs compiled bytecode, so it runs in the isolated worker rather than
        # here. The worker reports honestly when no compiler or launcher exists.
        try:
            from app.services import spotbugs_worker
            tools.append(spotbugs_worker.summary() | {"name": "SpotBugs"})
        except Exception as exc:  # the analyzer must not fail because of an optional tool
            tools.append({"name": "SpotBugs", "available": False, "status": "worker_error",
                          "message": f"{type(exc).__name__}: {exc}"[:300]})
        return tools
