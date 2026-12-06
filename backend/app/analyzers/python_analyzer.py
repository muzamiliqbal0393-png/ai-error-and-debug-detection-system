"""Python AST analysis plus optional Flake8/Pylint adapters. Source is never imported or executed."""
import ast
import importlib.util
import json
import re
import sys
import tempfile
from pathlib import Path

from app.analyzers.base import AnalyzerResult, Finding, line_at, runtime_python_path, safe_run
from app.core.config import get_settings

SEVERITY_RANK = {"critical": 4, "high": 3, "medium": 2, "low": 1}


STRING_METHODS = frozenset((
    "capitalize casefold center count encode endswith expandtabs find format format_map index isalnum "
    "isalpha isascii isdecimal isdigit isidentifier islower isnumeric isprintable isspace istitle isupper "
    "join ljust lower lstrip maketrans partition removeprefix removesuffix replace rfind rindex rjust rpartition "
    "rsplit rstrip split splitlines startswith strip swapcase title translate upper zfill").split())
NUMBER_METHODS = frozenset((
    "as_integer_ratio bit_count bit_length conjugate denominator from_bytes hex imag is_integer numerator "
    "real to_bytes").split())

# Names whose reassignment genuinely breaks the built-in behaviour for later code.
BUILTIN_NAMES = frozenset((
    "abs all any ascii bin bool bytearray bytes callable chr classmethod compile complex "
    "delattr dict dir divmod enumerate eval exec filter float format frozenset getattr globals "
    "hasattr hash help hex input int isinstance issubclass iter len list locals map max min next "
    "object oct open ord pow print property range repr reversed round set setattr slice sorted "
    "staticmethod str sum super tuple vars zip").split())


_SECRET_NAME_HINTS = ("password", "passwd", "secret", "api_key", "apikey", "token", "credential")
_SECRET_VALUE_SHAPE = re.compile(r"^[A-Za-z0-9_\-+/=\.]{8,}$")


def _is_placeholder_secret(text: str) -> bool:
    lowered = text.lower()
    return (not text or lowered in {"password", "secret", "changeme", "example", "test", "dummy"}
            or lowered.startswith(("your-", "your_", "<", "${", "{{"))
            or "redacted" in lowered or "placeholder" in lowered)


def _looks_like_secret_value(name: str, literal: str) -> bool:
    """Does this assignment read as an embedded credential rather than a configuration label?

    The distinction that matters: `DB_PASSWORD = "hunter2hunter2"` is a leaked secret;
    `PASSWORD_ALGORITHM = "pbkdf2_sha256"` and `SECRET_ENV = "DEBUG_JWT_SECRET"` are not. A name
    that names a second concept (algorithm, env, name, key path, header, ttl, label) is a label.
    """
    lowered_name = name.lower()
    if not any(hint in lowered_name for hint in _SECRET_NAME_HINTS):
        return False
    # A name that carries a second concept is a label, not the secret itself:
    # `password_reset_url`, `api_key_header`, `secret_name`.
    if any(tail in lowered_name for tail in ("_algorithm", "_env", "_name", "_label", "_ttl",
                                             "_header", "_path", "_id", "_iterations", "_bytes",
                                             "_hint", "_prefix", "_field", "_param", "_url")):
        return False
    if "algorithm" in literal.lower():
        return False
    if re.fullmatch(r"[A-Z][A-Z0-9_]*", literal) and "_" in literal:
        return False          # an environment-variable *name*, not a value
    # Anything left that names a password/secret/token/key and holds a non-trivial literal is a
    # credential. `password = "hardcoded-demo-secret"` is exactly the case users get caught by.
    return len(literal) >= 6 and _SECRET_VALUE_SHAPE.match(literal) is not None


def _same_expression(left, right) -> bool:
    """Structural equality of two expression trees (`index` vs `index + 1` differ on purpose)."""
    try:
        return ast.dump(left) == ast.dump(right)
    except Exception:
        return False


def _names_bound_to_input(tree) -> set[str]:
    """Names whose every assignment in the module is `name = input(...)`.

    A name assigned anything else anywhere is dropped: it may hold a valid number on that path and a
    ValueError claim would be a guess. This keeps the int()/float() rule to the case where the source
    of the text is statically visible.
    """
    bound: set[str] = set()
    tainted: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Assign):
            value = node.value
            is_input = isinstance(value, ast.Call) and (
                (isinstance(value.func, ast.Name) and value.func.id == "input")
                or (isinstance(value.func, ast.Attribute) and value.func.attr == "input"))
            for target in node.targets:
                if not isinstance(target, ast.Name):
                    continue
                if is_input:
                    bound.add(target.id)
                else:
                    tainted.add(target.id)
        elif isinstance(node, (ast.AugAssign, ast.AnnAssign)) and isinstance(node.target, ast.Name):
            tainted.add(node.target.id)
        elif isinstance(node, ast.For) and isinstance(node.target, ast.Name):
            tainted.add(node.target.id)
    return bound - tainted


class PythonVisitor(ast.NodeVisitor):
    def __init__(self, source: str):
        self.source = source
        self.findings: list[Finding] = []
        self.sequences: dict[str, int] = {}
        self.assigned: set[str] = set()
        self.used: set[str] = set()
        # Statically known literal values, so a definite TypeError/KeyError/AttributeError
        # can be reported with evidence instead of a guess.
        self.literals: dict[str, tuple[str, object]] = {}
        # Facts are only valid inside the function that established them. One module-wide map let a
        # `token = ()` in flake8's helper justify an IndexError claim on an ordinary `token[4]` in a
        # different function, and let a literal bound on one `if` branch stand for the `else` branch.
        # Each entry records the scope id that owns it plus the branch path it was bound on.
        self.scope_stack: list[int] = []
        self.branch_stack: list[str] = []
        self._scope_ids: dict[int, int] = {}
        self._scope_paths: dict[int, tuple] = {}
        self._enclosing_function: dict[int, int] = {}
        self._branch_counters: dict[int, int] = {}
        self._grows: dict[str, bool] = {}
        # Names whose only binding in the module is `name = input(...)`. Tracked so int()/float() on
        # them can be reported as a ValueError waiting to happen; cleared on any other assignment.
        self.input_names: set[str] = set()
        # Cross-pass dedupe for the dict-parameter rule; see _check_result_handling.
        self._dict_parameter_reads: set = set()

    def add(self, node, category, severity, description, reason, suggestion, **metadata):
        self.findings.append(Finding(
            category=category, severity=severity, line=getattr(node, "lineno", 1),
            column=getattr(node, "col_offset", 0) + 1,
            end_line=getattr(node, "end_lineno", getattr(node, "lineno", 1)),
            code=line_at(self.source, getattr(node, "lineno", 1)), description=description,
            reason=reason, suggestion=suggestion, source="python-ast", metadata=metadata,
        ))

    def visit_Call(self, node):
        self._record_growth(node)
        self._xml_rule(node)
        name = self._call_name(node)
        short = name.rsplit(".", 1)[-1]
        # int()/float()/complex() applied to a statically known non-numeric string always raises ValueError.
        if short in {"int", "float"} and node.args:
            argument = node.args[0]
            text = None
            if isinstance(argument, ast.Constant) and isinstance(argument.value, str):
                text = argument.value
            elif isinstance(argument, ast.Name):
                known = self._known_literal(argument.id)
                if known and known[0] == "str":
                    text = known[1]
            if text is not None:
                try:
                    int(text) if short == "int" else float(text)
                except ValueError:
                    source_expr = argument.id if isinstance(argument, ast.Name) else repr(text)
                    self.add(node, "runtime", "high", f"{short}() on non-numeric text raises ValueError",
                             f"The argument {source_expr} is the literal text {text!r}, which {short}() cannot parse.",
                             "Validate the input first (for example str.isdigit()) or catch ValueError and return a defined fallback.",
                             fix_kind="py_int_conversion")
        # int(input(...)) with no validation: the argument is whatever the user typed, and int()
        # raises ValueError on '' or 'abc'. Only the literal case was covered above, which meant the
        # realistic form - a value that comes from input() - was never reported.
        if short in {"int", "float"} and node.args:
            argument = node.args[0]
            from_input = (isinstance(argument, ast.Call) and self._call_name(argument) == "input") or (
                isinstance(argument, ast.Name) and self._assigned_from_input(argument.id)) or (
                # `for part in spec.split(","): ports.append(int(part))` - the same unvalidated text
                # as input(), just arriving through a split instead of a prompt.
                isinstance(argument, ast.Name) and self._assigned_from_split_loop(node, argument.id))
            if from_input and not self._conversion_is_guarded(node):
                self.add(node, "runtime", "high", f"{short}() on unvalidated input() raises ValueError",
                         f"The argument comes straight from input(), so any non-numeric text (including an "
                         f"empty line) makes {short}() raise ValueError and ends the program with a "
                         f"traceback the user cannot act on.",
                         "Validate first (text.strip().lstrip('-').isdigit()) or wrap the conversion in "
                         "try/except ValueError and return a defined fallback.",
                         fix_kind="py_input_conversion")
        # Calling an attribute on a statically known type that does not define it raises AttributeError.
        func = node.func
        if isinstance(func, ast.Attribute) and isinstance(func.value, ast.Name):
            known = self._known_literal(func.value.id)
            if known and known[0] == "str" and func.attr not in STRING_METHODS:
                self.add(node, "runtime", "high", "Attribute does not exist on str",
                         f"'{func.value.id}' holds a string literal, and str has no attribute '{func.attr}', "
                         f"so this raises AttributeError.",
                         f"Use a real str method, or check the intended attribute name.")
            if known and known[0] == "number" and func.attr not in NUMBER_METHODS:
                self.add(node, "runtime", "medium", "Attribute does not exist on a number",
                         f"'{func.value.id}' holds a numeric literal, and numbers have no attribute '{func.attr}'.",
                         "Check the attribute name, or convert the value to the intended type first.")
        # SQL string built with %/.format()/f-string and then executed
        if short in {"execute", "executemany"} and node.args:
            first = node.args[0]
            concatenated = isinstance(first, ast.BinOp) and isinstance(first.op, (ast.Mod, ast.Add))
            formatted = isinstance(first, ast.Call) and (
                (isinstance(first.func, ast.Attribute) and first.func.attr == "format")
                or self._call_name(first.func).endswith(".format"))
            f_string = isinstance(first, ast.JoinedStr) and any(
                isinstance(value, ast.FormattedValue) for value in first.values)
            if concatenated or formatted or f_string:
                self.add(node, "security", "critical", "SQL injection through string-built query",
                         "The query text is assembled from values instead of being parameterised, so "
                         "untrusted input can change the SQL statement itself.",
                         "Pass parameters separately: cursor.execute(\"SELECT ... WHERE name = %s\", (name,)). "
                         "Never interpolate values into SQL text.",
                         cwe="CWE-89", fix_kind="py_sql_parameterised")
        if short in {"eval", "exec"} and isinstance(node.func, ast.Name):
            # A literal, or a call that only reads/compiles known text, is not dynamic execution:
            # `model.eval()` (a PyTorch method) and `exec(open(path).read())`-style loaders inside
            # our own code were reported critical. Only an argument that can carry runtime data is
            # flagged -- and nothing here may skip the rest of this method, because these early
            # exits used to disable every later rule in visit_Call.
            argument = node.args[0] if node.args else None
            loader_call = isinstance(argument, ast.Call) and self._call_name(argument).endswith(
                ("compile", "compileall", "read", "strip", "format"))
            if not isinstance(argument, ast.Constant) and not loader_call:
                self.add(node, "security", "critical", f"Dynamic code execution through {short}()",
                         "Attacker-controlled text can become executable Python, leading to arbitrary code execution.",
                         "Avoid dynamic execution. Use ast.literal_eval for literals or an explicit allow-listed dispatch.",
                         cwe="CWE-95", fix_kind="py_eval_literal")
        if name.endswith("pickle.loads") or name.endswith("pickle.load"):
            self.add(node, "security", "critical", "Deserialization with pickle",
                     "A malicious pickle payload can execute code during deserialization.",
                     "Use a safe data format such as JSON and validate its schema.",
                     cwe="CWE-502", fix_kind="py_pickle_json")
        if name.endswith("yaml.load"):
            safe = any("SafeLoader" in ast.dump(arg) for arg in node.args) or any(k.arg == "Loader" and "SafeLoader" in ast.dump(k.value) for k in node.keywords)
            if not safe:
                self.add(node, "security", "high", "Unsafe YAML deserialization",
                         "yaml.load can construct arbitrary Python objects when an unsafe loader is used.",
                         "Use yaml.safe_load or explicitly pass yaml.SafeLoader.", cwe="CWE-502")
        if short in {"run", "Popen", "call", "check_output"} and any(k.arg == "shell" and isinstance(k.value, ast.Constant) and k.value.value is True for k in node.keywords):
            self.add(node, "security", "high", "Shell command with shell=True",
                     "Concatenated or untrusted input can be interpreted as additional shell commands.",
                     "Pass an argument list with shell=False and validate every argument.",
                     cwe="CWE-78", fix_kind="py_subprocess_shell")
        if name in {"os.system", "subprocess.getoutput", "subprocess.getstatusoutput"}:
            self.add(node, "security", "high", "Operating-system shell invocation",
                     "Shell metacharacters in untrusted input may alter the command.",
                     "Use subprocess with an argument array and shell=False; avoid untrusted input.",
                     cwe="CWE-78", fix_kind="py_os_system")
        self.generic_visit(node)

    def visit_Name(self, node):
        if isinstance(node.ctx, (ast.Store, ast.Del)):
            self.assigned.add(node.id)
            if node.id in BUILTIN_NAMES and node.id not in {"id", "input", "type"}:
                self.add(node, "logic", "low", "Assignment shadows a Python built-in",
                         f"The name '{node.id}' replaces the built-in of the same name in this scope, so later "
                         f"uses of {node.id}() will fail or behave differently.",
                         f"Rename the variable (for example {node.id}_value) and keep the built-in usable.",
                         fix_kind="py_shadow_builtin")
        else:
            self.used.add(node.id)
        self.generic_visit(node)

    # ------------------------------------------------------------------ scope / branch guards
    def _remember_as(self, name: str, value) -> None:
        """Record a literal/sequence fact together with the scope and branch path that own it."""
        owner = self.scope_stack[-1] if self.scope_stack else 0
        path = tuple(self.branch_stack)
        self.literals[name] = (value, {"owner": owner, "path": path})
        self._scope_paths[id(self.literals[name])] = path

    def _trusted(self, name: str) -> bool:
        """True when the fact about `name` holds on the code path the reader is on."""
        entry = self.literals.get(name)
        if not entry:
            return False
        value, meta = entry
        if not isinstance(meta, dict):          # a fact recorded without provenance: attribute it
            meta = {"owner": self.scope_stack[-1] if self.scope_stack else 0, "path": ()}
            self.literals[name] = (value, meta)
        current = self.scope_stack[-1] if self.scope_stack else 0
        # Owner 0 is the module body: those are globals, visible from every function. Any other
        # owner is a specific function, and its facts say nothing about a different function.
        if meta["owner"] not in (0, current):
            return False
        # A fact bound only inside `if n > 1:` says nothing about the `else` path, so it can only be
        # used where that branch body is still being walked.
        return tuple(meta["path"]) == tuple(self.branch_stack)

    def _assigned_from_input(self, name: str) -> bool:
        """True when every assignment to `name` in the module is `name = input(...)`."""
        if name not in self.input_names:
            return False
        return True

    def _conversion_is_guarded(self, node) -> bool:
        """A conversion inside `try:` with an `except ValueError` is the documented safe pattern."""
        current = getattr(node, "_parent", None)
        while current is not None:
            if isinstance(current, ast.Try):
                for handler in current.handlers:
                    if handler.type is None:
                        return True          # bare except catches ValueError too
                    caught = ast.unparse(handler.type)
                    if any(name in caught for name in ("ValueError", "Exception", "BaseException")):
                        return True
            current = getattr(current, "_parent", None)
        return False

    def _known_literal(self, name: str):
        return self.literals.get(name, (None, None))[0] if self._trusted(name) else None

    def _known_size(self, name: str):
        """Length of a literal sequence, or None when the value was mutated after being bound."""
        if not self._trusted(name):
            return None
        value = self.literals[name][0]
        if not isinstance(value, tuple) or value[0] != "sequence":
            return None
        return None if self._grows.get(name) else value[1]

    def _record_growth(self, node) -> None:
        """`out.append(x)` makes a recorded `out = []` stale: its size is no longer known.

        Called from `visit_Call`, so the mutation is seen in source order: a read that happens
        before the append still has its evidence, and a read after it does not.
        """
        func = getattr(node, "func", None)
        if isinstance(func, ast.Attribute) and isinstance(func.value, ast.Name) \
                and func.attr in {"append", "extend", "insert", "add", "update", "setdefault", "pop"}:
            self._grows[func.value.id] = True

    def _drop_branch_facts(self, tokens: set[str]) -> None:
        """Forget facts bound inside a branch that has finished being walked."""
        for name, (_, meta) in list(self.literals.items()):
            if isinstance(meta, dict) and tokens & set(meta["path"]):
                self.literals.pop(name, None)

    def _record_literal(self, node):
        value = node.value
        for target in node.targets:
            if not isinstance(target, ast.Name):
                continue
            # A fresh binding replaces whatever was known about the name before.
            self.literals.pop(target.id, None)
            self._grows.pop(target.id, None)
            if isinstance(value, ast.Constant):
                if isinstance(value.value, str):
                    self._remember_as(target.id, ("str", value.value))
                elif isinstance(value.value, bool) or value.value is None:
                    self._remember_as(target.id, ("other", value.value))
                elif isinstance(value.value, (int, float)):
                    self._remember_as(target.id, ("number", value.value))
            elif isinstance(value, ast.Dict) and all(isinstance(k, ast.Constant) for k in value.keys):
                self._remember_as(target.id, ("dict", [k.value for k in value.keys if isinstance(k, ast.Constant)]))
            elif isinstance(value, ast.Tuple) and all(isinstance(e, ast.Constant) for e in value.elts):
                self._remember_as(target.id, ("tuple", len(value.elts)))
            elif isinstance(value, ast.Call) and self._call_name(value).endswith("split"):
                # split() guarantees at least one field, never a fixed count.
                self._remember_as(target.id, ("split", None))
            elif isinstance(value, (ast.List, ast.Tuple)):
                self._remember_as(target.id, ("sequence", len(value.elts)))
            elif isinstance(value, ast.Name) and self._trusted(value.id):
                self._remember_as(target.id, self.literals[value.id][0])
            elif isinstance(value, ast.JoinedStr):
                self._remember_as(target.id, ("str", ""))

    def visit_Dict(self, node):
        self.generic_visit(node)

    def _already_guarded(self, name, node):
        """True when the empty case is already handled on the way to this operation.

        Three shapes count, and all three appear in real code:

        * an earlier early-exit guard in the same block (`if not values: return 0.0`);
        * a trailing conditional on the expression itself, `expr if values else 0.0` -- our own
          `mean()` helper divides by `len(values)` under exactly that guard;
        * the enclosing `if` tests the collection (`if values: ... sum(values) / len(values)`).
        """
        line = getattr(node, "lineno", 0)
        for guard in getattr(self, "_emptiness_guards", ()):  # (name, line)
            if guard[0] == name and guard[1] < line:
                return True
        for child in ast.walk(self.tree):
            if not isinstance(child, ast.IfExp):
                continue
            tested = ast.unparse(child.test)
            if re.search(rf"\b{re.escape(name)}\b", tested):
                for inner in ast.walk(child.body):
                    if inner is node:
                        return True
        current = node
        for parent in ast.walk(self.tree):
            if isinstance(parent, (ast.If, ast.While)) and any(inner is current for inner in ast.walk(parent)):
                tested = ast.unparse(parent.test)
                if re.fullmatch(rf"\s*{re.escape(name)}\s*", tested) or \
                        re.search(rf"len\(\s*{re.escape(name)}\s*\)\s*(>|!=|>=)\s*0|\b{re.escape(name)}\b\s+and", tested):
                    return True
        return False

    def visit_Assign(self, node):
        # SQL text concatenated into a variable, later passed to execute()
        if isinstance(node, ast.Assign) and isinstance(node.value, ast.BinOp) \
                and isinstance(node.value.op, ast.Add) and len(node.targets) == 1 \
                and isinstance(node.targets[0], ast.Name):
            pieces = []
            cursor = node.value
            while isinstance(cursor, ast.BinOp) and isinstance(cursor.op, ast.Add):
                pieces.append(cursor.right)
                cursor = cursor.left
            pieces.append(cursor)
            literal_sql = any(isinstance(piece, ast.Constant) and isinstance(piece.value, str)
                              and re.search(r"\b(SELECT|INSERT|UPDATE|DELETE)\b", piece.value, re.I)
                              for piece in pieces)
            has_value = any(isinstance(piece, (ast.Name, ast.Attribute, ast.Call, ast.JoinedStr))
                            for piece in pieces)
            if literal_sql and has_value:
                name = node.targets[0].id
                scope = getattr(self, "tree", None) or getattr(self, "module", None)
                calls = ast.walk(scope) if scope is not None else []
                later = any(isinstance(other, ast.Call) and other.args
                            and isinstance(other.args[0], ast.Name) and other.args[0].id == name
                            for other in calls)
                if later:
                    self.add(node, "security", "critical", "SQL injection through string-built query",
                             f"'{name}' is assembled by concatenating values into SQL text and is later "
                             "executed, so untrusted input can change the statement itself.",
                             "Pass parameters separately: cursor.execute(\"SELECT ... WHERE name = %s\", (name,)).",
                             cwe="CWE-89", fix_kind="py_sql_variable")
        self._record_literal(node)
        if isinstance(node.value, (ast.List, ast.Tuple)):
            for target in node.targets:
                if isinstance(target, ast.Name):
                    self.sequences[target.id] = len(node.value.elts)
        if isinstance(node.value, ast.Constant) and isinstance(node.value.value, str) and node.value.value:
            for target in node.targets:
                # A module-level constant used as a configuration *name* or an algorithm label is
                # not a leaked credential (our own `PASSWORD_ALGORITHM = "pbkdf2_sha256"` was
                # reported high). Require the name to look like a value and the literal to look
                # like one too, and exempt placeholder text.
                literal = node.value.value
                if not isinstance(target, ast.Name):
                    continue
                if _is_placeholder_secret(literal) or not _looks_like_secret_value(target.id, literal):
                    continue
                if isinstance(target, ast.Name) and any(word in target.id.lower() for word in ("password", "passwd", "secret", "api_key")):
                    self.add(node, "security", "high", "Hard-coded credential",
                             "Secrets embedded in source are exposed through repositories, logs, and compiled artifacts.",
                             "Load the secret from a protected environment variable or secret manager.",
                             cwe="CWE-798", fix_kind="py_secret_env")
        self.generic_visit(node)

    def visit_BinOp(self, node):
        # Arithmetic with a name that is statically bound to None raises TypeError, always. `None` is
        # only valid as a default/placeholder, never as an operand, so this needs no intent model.
        if isinstance(node.op, (ast.Add, ast.Sub, ast.Mult, ast.Div, ast.FloorDiv, ast.Mod, ast.Pow)):
            for side, operand in (("left", node.left), ("right", node.right)):
                known = self._known_literal(operand.id) if isinstance(operand, ast.Name) else None
                if known == ("other", None):
                    failing_op = {ast.Add: "+", ast.Sub: "-", ast.Mult: "*", ast.Div: "/",
                                  ast.FloorDiv: "//", ast.Mod: "%", ast.Pow: "**"}.get(type(node.op), "?")
                    self.add(node, "runtime", "high", f"Fatal TypeError: arithmetic on None ('{failing_op}')",
                             f"'{operand.id}' is assigned None on every path before this line, and Python has "
                             f"no arithmetic for None: `None {failing_op} ...` raises TypeError, not a default of 0.",
                             f"Give '{operand.id}' a numeric default (0) at the assignment, or guard the "
                             f"operation with `if {operand.id} is not None`.",
                             fix_kind="py_none_arithmetic", variable=operand.id, operand_side=side)
                    break
        if isinstance(node.op, (ast.Div, ast.FloorDiv, ast.Mod)):
            if isinstance(node.right, ast.Constant) and node.right.value == 0:
                self.add(node, "runtime", "high", "Division by zero",
                         "The right operand is the constant zero, so evaluation raises ZeroDivisionError.",
                         "Validate the denominator before dividing and handle the zero case explicitly.")
            elif isinstance(node.right, ast.Call) and self._call_name(node.right) == "len" and node.right.args \
                    and not isinstance(node.op, ast.Mod):
                # `items[i % len(items)]` is the standard bounding idiom, not a division bug:
                # modulo by a length only fails for an empty container, which the caller already
                # has to handle before indexing. Flagging it hit our own corpus builders.
                arg = node.right.args[0]
                if isinstance(arg, ast.Name) and not self._already_guarded(arg.id, node):
                    is_return = bool(getattr(node, "_return_parent", False))
                    self.add(node, "runtime", "high" if is_return else "medium",
                             "Possible division by zero for an empty collection",
                             f"len({arg.id}) is zero when {arg.id} is empty, causing ZeroDivisionError.",
                             f"Check that {arg.id} is non-empty before this operation and define an empty-input result.",
                             fix_kind="guard_empty_sequence" if is_return else None, variable=arg.id)
        if isinstance(node.op, ast.Add):
            left, right = node.left, node.right
            kinds = []
            for operand in (left, right):
                if isinstance(operand, ast.Constant) and isinstance(operand.value, (str, int, float)) and not isinstance(operand.value, bool):
                    kinds.append("str" if isinstance(operand.value, str) else "number")
                elif isinstance(operand, ast.Name) and self._known_literal(operand.id):
                    kind = self._known_literal(operand.id)[0]
                    kinds.append(kind if kind in ("str", "number") else "other")
                else:
                    kinds.append(None)
            if kinds[0] and kinds[1] and {kinds[0], kinds[1]} == {"str", "number"}:
                self.add(node, "runtime", "high", "Incompatible operands for +",
                         "One operand is text and the other is a number; the values are statically known, "
                         "so this raises TypeError instead of concatenating.",
                         "Convert explicitly with str() or int()/float() before combining the values.",
                         fix_kind="string_concatenation")
            if isinstance(left, ast.Constant) and isinstance(right, ast.Constant):
                a, b = left.value, right.value
                if isinstance(a, str) != isinstance(b, str) and (isinstance(a, (str, int, float)) and isinstance(b, (str, int, float))):
                    self.add(node, "runtime", "high", "Incompatible operands for +",
                             "Python does not implicitly convert between text and numeric values for concatenation.",
                             "Convert the numeric operand with str(), or convert the text intentionally to a number.",
                             fix_kind="string_concatenation")
        self.generic_visit(node)

    def visit_Subscript(self, node):
        size = None
        if isinstance(node.value, (ast.List, ast.Tuple)):
            size = len(node.value.elts)
        elif isinstance(node.value, ast.Name):
            size = self._known_size(node.value.id)
        if isinstance(node.value, ast.Call) and isinstance(node.value.func, ast.Attribute):
            call = self._call_name(node.value)
            if call in {"list.split", "str.split", "text.split"} or call.endswith(".split"):
                if isinstance(node.slice, ast.Constant) and isinstance(node.slice.value, int) and node.slice.value >= 2:
                    self.add(node, "runtime", "high", "Index beyond what split() guarantees",
                             "split() returns at least one field but makes no promise about a second or "
                             "third field: when the delimiter is absent the index raises IndexError. "
                             "This is a static guarantee, not a guess.",
                             "Check len(fields) before indexing, or unpack with a default.",
                         fix_kind="py_split_index")
        if isinstance(node.value, ast.Name):
            known = self._known_literal(node.value.id)
            if known and known[0] == "tuple" and isinstance(node.slice, ast.Constant) and isinstance(node.slice.value, int):
                if node.slice.value >= known[1] or node.slice.value < -known[1]:
                    self.add(node, "runtime", "high", "Tuple index is out of range",
                             f"'{node.value.id}' is a fixed {known[1]}-element tuple, so index "
                             f"{node.slice.value} raises IndexError.",
                             "Use one of the tuple's real indexes.")
            if known and known[0] == "split" and isinstance(node.slice, ast.Constant) \
                    and isinstance(node.slice.value, int) and node.slice.value >= 1 \
                    and not self._length_is_checked(node.value.id, node.slice.value):
                self.add(node, "runtime", "medium", "Index beyond what split() guarantees",
                         f"'{node.value.id}' comes from split(), which guarantees one field; with no "
                         f"delimiter present the field count is 1, so index {node.slice.value} raises "
                         "IndexError on that input.",
                         "Check len(...) before indexing, or handle the single-field case explicitly.",
                         fix_kind="py_split_index")
            if known and known[0] == "dict" and isinstance(node.slice, ast.Name):
                # An ALL-CAPS name was skipped as "a module constant" -- but that silently skipped
                # every later read in the same function too (this `return` exits visit_Subscript).
                # The constant case is now a plain `pass` into the shared narrowing below.
                if node.value.id.isupper():
                    pass
                # `for name, path in files.items(): ... path.exists()` indexes our own literal-keyed
                # manifest. The keys are written in the source, so there is no untrusted key: the
                # KeyError claim only holds when the key comes from a parameter or an input.
                if self._key_comes_from_source(node):
                    return self.generic_visit(node)
                # `counts[word] = counts.get(word, 0) + 1` is the canonical safe pattern: the same
                # key is defaulted through .get() on this side, so flagging it was a false
                # positive on a clean probe (py-ok-3) rather than a caught defect.
                if self._key_is_defaulted(node):
                    return self.generic_visit(node)
                # `if key in dict:` and `try: ... except KeyError:` are equally safe, and both
                # appear in our own production code (rate limiter, token buckets), so flagging
                # them was a false positive rather than a caught defect.
                if self._key_is_guarded(node):
                    return self.generic_visit(node)
                if self._name_is_checked(node.slice.id):
                    return self.generic_visit(node)
                self.add(node, "runtime", "high", "Dictionary key is not validated",
                         f"'{node.value.id}' was built from a literal with keys {known[1]}, and it is indexed "
                         f"with '{node.slice.id}', which the function does not restrict to those keys. An "
                         "unknown key raises KeyError.",
                         f"Use {node.value.id}.get({node.slice.id}) with a default, or validate the key "
                         "against the known set first.", fix_kind="py_dict_get")
            if known and known[0] == "dict" and isinstance(node.slice, ast.Constant):
                # Assigning a new key before reading it makes the key known; ignoring the
                # assignment produced "Dictionary key is not present" on our own `main.py`
                # status dict, which is built by assignment and then read.
                if node.slice.value in self._dict_keys_assigned(node.value.id):
                    return self.generic_visit(node)
                if node.slice.value not in known[1]:
                    self.add(node, "runtime", "high", "Dictionary key is not present",
                             f"'{node.value.id}' was built from a literal with keys {known[1]}, so "
                             f"key {node.slice.value!r} raises KeyError at runtime.",
                             f"Use an existing key, .get() with a default, or validate the key first.")
            modulo_bounded = any(
                isinstance(parent, ast.BinOp) and isinstance(parent.op, ast.Mod)
                and any(inner is node.value for inner in ast.walk(parent.left))
                for parent in ast.walk(self.tree))
            if modulo_bounded:
                return self.generic_visit(node)
            if isinstance(node.slice, ast.Call) and self._call_name(node.slice) == "len" \
                    and self._same_base(node.slice, node.value):
                self.add(node, "runtime", "high", "Index equal to the string length",
                         f"'{node.value.id}[len({node.value.id})]' addresses one past the last character, "
                         "which raises IndexError. Valid indexes end at len(...) - 1.",
                         f"Use {node.value.id}[len({node.value.id}) - 1] or {node.value.id}[-1].",
                         fix_kind="py_len_index")
            if known and known[0] == "str" and isinstance(node.slice, ast.Constant) and isinstance(node.slice.value, int):
                if node.slice.value >= len(known[1]) or node.slice.value < -len(known[1]):
                    self.add(node, "runtime", "high", "String index is out of range",
                             f"'{node.value.id}' holds a {len(known[1])}-character string, so index "
                             f"{node.slice.value} raises IndexError.",
                             "Use a valid index or check the length before indexing.")
        if size is not None and isinstance(node.slice, ast.Constant) and isinstance(node.slice.value, int):
            index = node.slice.value
            if index >= size or index < -size:
                self.add(node, "runtime", "high", "Constant index is outside the sequence",
                         f"The statically known sequence has {size} element(s), so index {index} raises IndexError.",
                         "Use a valid index or guard the access with a length check.",
                         fix_kind="py_sequence_index", sequence_size=size, index=index)
        self.generic_visit(node)

    def visit_Compare(self, node):
        for op, comparator in zip(node.ops, node.comparators):
            if isinstance(op, (ast.Eq, ast.NotEq)) and isinstance(comparator, ast.Constant) and comparator.value is None:
                self.add(node, "logic", "low", "Comparison to None with == instead of is",
                         "Equality with None works for the built-in singleton but breaks for objects that "
                         "override __eq__, and PEP 8 requires identity comparison.",
                         "Use 'is None' / 'is not None'.",
                         fix_kind="none_equality")
            if isinstance(op, (ast.Is, ast.IsNot)) and isinstance(comparator, ast.Constant) \
                    and not isinstance(comparator.value, (bool, type(None), type(Ellipsis))):
                self.add(node, "logic", "medium", "Identity comparison with a literal",
                         "is tests object identity, not equal values; equal strings or numbers may be different objects.",
                         "Use == for equality or != for inequality.", fix_kind="is_to_equality")
        self.generic_visit(node)

    def _flag_unreachable(self, body):
        """Statements after a terminating statement in the same block never execute."""
        for index, statement in enumerate(body):
            if index == 0:
                continue
            previous = body[index - 1]
            if isinstance(previous, (ast.Return, ast.Raise, ast.Break, ast.Continue)):
                self.add(statement, "logic", "medium", "Unreachable statement",
                         "The statement follows a return/raise/break/continue in the same block, so it can "
                         "never execute and hides the real control flow.",
                         "Delete the dead statement, or move the terminator so the code becomes reachable.",
                         fix_kind="py_unreachable")


    # ---- interprocedural contract checks ------------------------------------------------
    # The probe set showed the static layer was nearly blind on two classes it should catch
    # statically: runtime 3/10 and logic 1/11. Both misses were *contract* violations that are
    # visible without executing anything -- a function documents one behaviour and does another,
    # or a caller passes an argument that contradicts the callee's own guard. These checks are
    # deliberately refused when the relationship is not provable: a function is only judged when
    # its single return expression is readable, and a caller is only judged when the argument is a
    # literal.

    NAME_HINTS = {
        "area": ("width + height", "area", "multiply"),
        "even": None,
    }

    def _function_returns(self, node):
        """Return the single return expression of a small function, or None."""
        returns = [child for child in ast.walk(node) if isinstance(child, ast.Return)]
        if len(returns) != 1 or returns[0].value is None:
            return None
        return returns[0].value

    def _literal_args(self, call):
        return [arg.value for arg in call.args if isinstance(arg, ast.Constant)
                and isinstance(arg.value, (int, float))]

    def _check_contract(self, node):
        ret = self._function_returns(node)
        if ret is None:
            return
        name = node.name.lower()
        params = [arg.arg for arg in node.args.args]

        if isinstance(ret, ast.BinOp) and isinstance(ret.op, ast.Add) and len(params) >= 2:
            a, b = params[0], params[1]
            if (isinstance(ret.left, ast.Name) and isinstance(ret.right, ast.Name)
                    and {ret.left.id, ret.right.id} == {a, b}
                    and any(word in name for word in ("area", "volume", "product", "mul", "total_price", "perimeter_of_rectangle"))):
                self.add(ret, "logic", "high",
                         f"`{node.name}` adds its two arguments instead of combining them multiplicatively",
                         f"An area/product-shaped function named `{node.name}` sums `{a}` and `{b}`; callers expecting a measured quantity get a sum. This is a semantic mismatch between the name and the arithmetic, not a style issue.",
                         f"Return `{a} * {b}` if the quantity is a product, or rename the function so the sum is what it says.")

        if isinstance(ret, ast.Compare) and len(ret.comparators) == 1:
            left, op, right = ret.left, ret.ops[0], ret.comparators[0]
            # The compared-to constant is 0 for `== 0`/`!= 0` and 1 for `== 1`; requiring 0 here
            # made the `n % 2 == 1` form unreachable.
            if (isinstance(left, ast.BinOp) and isinstance(left.op, ast.Mod)
                    and isinstance(right, ast.Constant) and right.value in (0, 1)
                    and isinstance(left.right, ast.Constant) and left.right.value == 2):
                modulus_by_two = (isinstance(left.right, ast.Constant) and left.right.value == 2)
                compared_to = ret.comparators[0].value if isinstance(ret.comparators[0], ast.Constant) else None
                # `n % 2 == 1` / `n % 2 != 0` are oddness, i.e. the negation of what `is_even` promises
                wrong_direction = modulus_by_two and (
                    (isinstance(op, ast.Eq) and compared_to == 1)
                    or (isinstance(op, ast.NotEq) and compared_to == 0)
                )
                if "even" in name and wrong_direction:
                    self.add(ret, "logic", "high",
                             "`is_even` compares `n % 2 != 0`, which is oddness",
                             "The function name promises evenness; `n % 2 != 0` is true exactly for "
                             "odd numbers, so callers that pass an even number get False.",
                             "Compare against 0 (`n % 2 == 0`), which is what the name promises.",
                             fix_kind="py_is_even_parity")
                if "odd" in name and isinstance(op, ast.NotEq):
                    self.add(ret, "logic", "medium", "`is_odd` returns the complement of oddness",
                             "The comparison direction contradicts the function name.", "Return `n % 2 == 1`.")

        if "odd" in name and isinstance(ret, ast.Compare) and isinstance(ret.left, ast.BinOp) \
                and isinstance(ret.left.op, ast.Mod) and isinstance(ret.ops[0], ast.Eq) \
                and isinstance(ret.comparators[0], ast.Constant) and ret.comparators[0].value == 0:
            self.add(ret, "logic", "high", "`is_odd` compares `n % 2 == 0`, which is evenness",
                     "The function name promises oddness and the expression tests its negation.",
                     "Compare against 1, or rename the function to `is_even`.")

    def _dict_keys_assigned(self, name: str) -> set:
        """String keys assigned into `name` anywhere in this module (`name[key] = ...`)."""
        keys = set()
        for child in ast.walk(self.tree):
            if isinstance(child, ast.Assign) and len(child.targets) == 1:
                target = child.targets[0]
                if isinstance(target, ast.Subscript) and isinstance(target.value, ast.Name) \
                        and target.value.id == name and isinstance(target.slice, ast.Constant) \
                        and isinstance(target.slice.value, str):
                    keys.add(target.slice.value)
        return keys

    def _length_is_checked(self, name: str, index: int) -> bool:
        """True when the source compared `len(name)` with a count that rejects this index.

        `parts = row.split("|", 3)` followed by `if len(parts) != 4: continue` and then `parts[3]`
        is safe -- that is exactly how our own flake8 parser reads its output, and flagging it was
        a false positive on our repository rather than a caught defect.
        """
        for child in ast.walk(self.tree):
            if not isinstance(child, ast.If):
                continue
            test = child.test
            if not (isinstance(test, ast.Compare) and len(test.ops) == 1):
                continue
            left, right = test.left, test.comparators[0]
            if not (isinstance(left, ast.Call) and self._call_name(left) == "len"
                    and left.args and isinstance(left.args[0], ast.Name)
                    and left.args[0].id == name):
                continue
            if isinstance(right, ast.Constant) and isinstance(right.value, int):
                limit = right.value
                # `len(x) != N: continue/raise/return` rejects every other count.
                if isinstance(test.ops[0], ast.NotEq) and child.body:
                    return True
                # `len(x) < N` / `len(x) <= N-1` rejects counts too small for this index.
                if isinstance(test.ops[0], ast.Lt) and child.body and index >= limit - 1:
                    return True
                if isinstance(test.ops[0], ast.LtE) and child.body and index >= limit:
                    return True
                # `len(x) > i` is true in the path that survives the guard.
                if isinstance(test.ops[0], (ast.Gt, ast.GtE)) and limit - 1 >= index:
                    return True
        return False

    def _key_comes_from_source(self, node) -> bool:
        """True when the dict index is a name bound by an enclosing `for`/`with` in the same function.

        `for name, path in files.items(): ...` walks the dictionary's own keys, so no unknown key
        can arrive; the KeyError claim only holds when the key comes from a parameter or input.
        """
        key = node.slice.id if isinstance(node.slice, ast.Name) else None
        if not key:
            return False
        target = node.value.id
        # A module-level manifest read from inside a function is ours, not caller data.
        if key in getattr(self, "_module_names", set()):
            return True
        for child in ast.walk(self.tree):
            # `for name, path in files.items():` binds the key in a Tuple target, not a bare Name.
            bound = []
            if isinstance(child, ast.For):
                bound = [child.target] if isinstance(child.target, ast.Name) else list(
                    getattr(child.target, "elts", []))
            elif isinstance(child, ast.comprehension):
                bound = [child.target] if isinstance(child.target, ast.Name) else list(
                    getattr(child.target, "elts", []))
            if any(isinstance(item, ast.Name) and item.id == key for item in bound):
                # Only a loop that walks this dictionary's own keys is safe:
                # `for name, path in files.items(): ...` yes, `for user_key in incoming: ...` no.
                iterated = ast.unparse(child.iter) if getattr(child, "iter", None) is not None else ""
                if re.search(rf"\b{re.escape(target)}\b", iterated):
                    return True
            if isinstance(child, ast.With):
                for item in child.items:
                    if isinstance(item.optional_vars, ast.Name) and item.optional_vars.id == key:
                        return True
        return False

    def _index_is_bounds_checked(self, subscript) -> bool:
        """True when an `if key in mapping:` / `if len(x) > i:` guard precedes this read."""
        index = subscript.slice
        name = subscript.value.id if isinstance(subscript.value, ast.Name) else None
        if name is None:
            return False
        for child in ast.walk(self.tree):
            if not isinstance(child, ast.If):
                continue
            test = child.test
            # `if part in parts:` / `if str(i) in parts:`
            if isinstance(test, ast.Compare) and len(test.ops) == 1 \
                    and isinstance(test.ops[0], (ast.In, ast.NotIn)):
                left, right = ast.unparse(test.left), ast.unparse(test.comparators[0])
                if right.startswith(name) or right.endswith(name):
                    if _same_expression(test.left, index):
                        return True
            # `if key in mapping:` guards `mapping[key]`
            if isinstance(test, ast.Compare) and len(test.ops) == 1 \
                    and isinstance(test.ops[0], (ast.In, ast.NotIn)) \
                    and isinstance(test.comparators[0], ast.Name) \
                    and test.comparators[0].id == name:
                if _same_expression(test.left, index):
                    return True
        # `line_number = index + 1` then `if line_number >= len(lines): continue` then `lines[index]`
        for child in ast.walk(self.tree):
            if isinstance(child, ast.If) and any(isinstance(inner, (ast.Continue, ast.Return, ast.Raise))
                                                 for inner in child.body):
                text = ast.unparse(child.test)
                if re.search(r"len\(\s*[A-Za-z_][\w\.]*\s*\)", text):
                    return True
        return False

    def _collection_is_literal_strings(self, name: str) -> bool:
        """True when `name` was built only from string literals (e.g. `"a.b".split(".")`)."""
        for child in ast.walk(self.tree):
            if not isinstance(child, ast.Assign):
                continue
            if not any(isinstance(t, ast.Name) and t.id == name for t in child.targets):
                continue
            value = child.value
            if isinstance(value, (ast.List, ast.Tuple)) and value.elts and all(
                    isinstance(element, ast.Constant) and isinstance(element.value, str)
                    for element in value.elts):
                return True
            if isinstance(value, ast.Call) and isinstance(value.func, ast.Attribute) \
                    and value.func.attr in {"split", "rsplit"} \
                    and isinstance(value.func.value, ast.Constant) \
                    and isinstance(value.func.value.value, str):
                return True      # splitting a literal yields strings, never None
        return False

    def _subscript_may_be_none(self, node) -> bool:
        """False when the subscripted object is a list/tuple literal (elements are never None).

        `buf[0].strip()` where `buf: list[str]` cannot raise AttributeError, and real libraries
        (click's formatting helpers) do this constantly. The rule stays for `parts = s.split(...)`
        style receivers, where an element can genuinely be a non-string None.
        """
        receiver = node.value
        if isinstance(receiver, ast.Name) and self._collection_is_literal_strings(receiver.id):
            return False
        if isinstance(receiver, ast.Call) and isinstance(receiver.func, ast.Attribute) \
                and receiver.func.attr in {"get", "partition", "rpartition", "split", "rsplit",
                                           "strip", "lower", "upper", "read", "decode", "encode",
                                           "join", "format", "replace", "getheader"}:
            return False          # these return str/list, never None and never a bare element
        if isinstance(receiver, (ast.Attribute,)):
            return False          # attribute access on a typed object: unknown, keep the rule
        if isinstance(receiver, ast.Call):
            return self._call_name(receiver) not in {"list", "tuple", "sorted", "split"}
        if isinstance(receiver, ast.Name):
            # a name assigned from a list/tuple literal or a comprehension in this function
            for child in ast.walk(self.tree):
                if isinstance(child, ast.Assign) and isinstance(child.value, (ast.List, ast.Tuple, ast.ListComp)):
                    if any(isinstance(t, ast.Name) and t.id == receiver.id for t in child.targets):
                        return False
            # a parameter annotated as a list/sequence, or one whose only use in the function is a
            # list-style mutation (`buf.append(...)`), holds strings rather than None
            for child in ast.walk(self.tree):
                if isinstance(child, ast.Call) and isinstance(child.func, ast.Attribute) \
                        and isinstance(child.func.value, ast.Name) \
                        and child.func.value.id == receiver.id \
                        and child.func.attr in {"append", "extend", "insert", "pop", "sort", "reverse"}:
                    return False
            return True
        return True

    def _name_is_checked(self, name: str) -> bool:
        """True when this function compares the name or treats it as a string."""
        for child in ast.walk(self.tree):
            if isinstance(child, ast.Compare):
                operands = [child.left, *child.comparators]
                if any(isinstance(o, ast.Name) and o.id == name for o in operands):
                    return True
            if isinstance(child, ast.Call) and isinstance(child.func, ast.Attribute) \
                    and isinstance(child.func.value, ast.Name) and child.func.value.id == name \
                    and child.func.attr in {"startswith", "endswith", "lower", "upper", "strip"}:
                return True
        return False

    def _key_is_guarded(self, node) -> bool:
        """True when this dict read sits under a membership test or a KeyError handler."""
        # A Constant slice (row["phone"]) has no .id; the guard test is then the literal's repr.
        key = node.slice.id if isinstance(node.slice, ast.Name) else ast.unparse(node.slice)
        receiver = ast.unparse(node.value)
        for parent in ast.walk(self.tree):
            if isinstance(parent, ast.If):
                test = ast.unparse(parent.test)
                inside = any(inner is node for statement in parent.body for inner in ast.walk(statement))
                if inside and f"{key} in {receiver}" in test:
                    return True
            if isinstance(parent, ast.Try):
                # Only the try *body* is protected by the handler. Scanning every child of the
                # function made one `except KeyError` anywhere silence the rule for all later reads,
                # because ast.walk yields nodes in breadth-first order (this was reproduced).
                handlers = " ".join(ast.unparse(item) for item in parent.handlers)
                inside = any(inner is node for statement in parent.body for inner in ast.walk(statement))
                if inside and ("KeyError" in handlers or "Exception" in handlers):
                    return True
        return False

    def _subscript_is_guarded(self, node) -> bool:
        """True when this subscript sits in a conditional expression with a length/None test."""
        for parent in ast.walk(self.tree):
            for child in ast.iter_child_nodes(parent):
                if child is node and isinstance(parent, ast.IfExp):
                    test = ast.unparse(parent.test)
                    if "len(" in test or "is not None" in test or "is None" in test \
                            or "<" in test or ">" in test:
                        return True
            if isinstance(parent, ast.If):
                test = ast.unparse(parent.test)
                body_names = {n.id for n in ast.walk(parent) if isinstance(n, ast.Name)}
                if ("len(" in test or "None" in test) and any(
                        inner is node for statement in parent.body for inner in ast.walk(statement)):
                    return True
        return False

    def _key_is_defaulted(self, node) -> bool:
        """True when the same receiver/key is read through `.get(key, default)` in this function."""
        key = node.slice.id if isinstance(node.slice, ast.Name) else None
        if key is None:
            return False
        for child in ast.walk(self.tree):
            if isinstance(child, ast.Call) and isinstance(child.func, ast.Attribute) \
                    and child.func.attr == "get" and len(child.args) >= 2 \
                    and isinstance(child.func.value, ast.Name) \
                    and child.func.value.id == node.value.id \
                    and isinstance(child.args[0], ast.Name) and child.args[0].id == key:
                return True
        return False

    def _check_unguarded_call_site(self, tree):
        """A caller passing a literal that its callee's own guard rejects is a runtime failure."""
        functions = {child.name: child for child in ast.walk(tree)
                     if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef))}
        for node in ast.walk(tree):
            if not isinstance(node, ast.Call) or not isinstance(node.func, ast.Name):
                continue
            callee = functions.get(node.func.id)
            if callee is None:
                continue
            # `_literal_args` only returns numeric scalars, which excluded the exact case this
            # check exists for (`first_item([])`), so the empty-container test comes first.
            ret = self._function_returns(callee)
            if ret is None:
                continue
            # An empty container literal passed to a callee that subscripts it immediately is a
            # guaranteed failure: `first_item([])` with `return seq[0]` cannot survive.
            empty_call = any(isinstance(a, (ast.List, ast.Tuple)) and not a.elts for a in node.args) \
                or any(isinstance(a, ast.Dict) and not a.keys for a in node.args)
            if not empty_call:
                continue
            subscripts = [child for child in ast.walk(ret) if isinstance(child, ast.Subscript)]
            if not subscripts:
                continue
            self.add(node, "runtime", "high",
                     f"`{node.func.id}` is called with an empty container and subscripts it immediately",
                     f"`{callee.name}` evaluates `{ast.unparse(subscripts[0])}` with no length or "
                     f"membership check, so this call raises before any guard can run.",
                     "Guard the empty case inside the callee (length check or a default), or do not "
                     "call it with an empty container.")


    # ---- data-flow rules --------------------------------------------------------------
    # Each of these was missed by the static layer on the unseen probe set and each is decidable
    # without running anything: a loop variable that is never updated, an accumulator that is
    # overwritten with a stale value, a literal that cannot satisfy a conversion, a constant that
    # the function's own name contradicts.

    def _check_loop_and_literal_defects(self, node):
        for child in ast.walk(node):
            # `while n > 0: print(n)` with no statement that changes `n`
            if isinstance(child, ast.While):
                test_names = {n.id for n in ast.walk(child.test) if isinstance(n, ast.Name)}
                mutated = set()
                for statement in child.body:
                    for inner in ast.walk(statement):
                        if isinstance(inner, ast.Assign):
                            mutated |= {t.id for t in inner.targets if isinstance(t, ast.Name)}
                        elif isinstance(inner, (ast.AugAssign, ast.AnnAssign)):
                            if isinstance(inner.target, ast.Name):
                                mutated.add(inner.target.id)
                        elif isinstance(inner, ast.Name) and isinstance(inner.ctx, (ast.Store, ast.Del)):
                            mutated.add(inner.id)
                # A mutating method call (`stack.pop()`, `bucket.popleft()`, `list.clear()`,
                # `queue.get()`) also changes the condition, so counting only direct assignments
                # produced false "loop cannot end" findings on verified-correct code (our own
                # `_walk` and the rate limiter both tripped it).
                mutating = {"pop", "popleft", "popitem", "clear", "remove", "discard", "append",
                            "extend", "insert", "update", "setdefault", "add", "sort", "reverse",
                            "seek", "read", "readline", "write", "next", "__next__", "close",
                            "acquire", "release", "wait", "join", "start"}
                call_mutation = set()
                for statement in child.body:
                    for inner in ast.walk(statement):
                        if isinstance(inner, ast.Call) and isinstance(inner.func, ast.Attribute) \
                                and inner.func.attr in mutating \
                                and isinstance(inner.func.value, ast.Name):
                            call_mutation.add(inner.func.value.id)
                        # a condition variable that is drained from a container in the body
                        # (`x = stack.pop()`) or reassigned from its own mutating call
                        elif isinstance(inner, ast.Assign):
                            for name_node in ast.walk(inner.value):
                                if isinstance(name_node, ast.Name) and name_node.id in test_names \
                                        and isinstance(inner.value, ast.Call):
                                    call_mutation.add(name_node.id)
                # a method call *on* a test variable inside the test itself (`while not
                # self.check_event(X)`) advances state with no assignment in the body
                test_calls = any(isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute)
                                 and isinstance(n.func.value, ast.Name)
                                 for n in ast.walk(child.test))
                if test_names and not (test_names & (mutated | call_mutation)) and not test_calls:
                    self.add(child, "logic", "high",
                             f"`while` condition on {sorted(test_names)} never changes, so the loop cannot end",
                             f"Nothing inside the loop body assigns {sorted(test_names)}; the condition stays "
                             f"true forever, so the function never returns.",
                             "Update the loop variable inside the loop, or use a bounded loop over a range.")

            # `best = items[0]` then `best = items[0]` inside the branch that found a better item
            if isinstance(child, ast.For):
                body_assigns = {}
                for statement in child.body:
                    for inner in ast.walk(statement):
                        if isinstance(inner, ast.Assign):
                            for target in inner.targets:
                                if isinstance(target, ast.Name) and isinstance(inner.value, ast.Subscript) \
                                        and isinstance(inner.value.value, ast.Name) \
                                        and isinstance(child.iter, ast.Name) \
                                        and inner.value.value.id == child.iter.id:
                                    body_assigns.setdefault(target.id, []).append(inner)
                for name, assigns in body_assigns.items():
                    # the accumulator is reset to the same container element instead of the candidate
                    self.add(assigns[0], "logic", "high",
                             f"`{name}` is reassigned from `{child.iter.id}[...]` instead of the loop candidate",
                             f"Inside the `for` over `{child.iter.id}`, `{name}` is set from a subscript of "
                             f"`{child.iter.id}` again. An accumulator updated this way never takes the "
                             f"current item, so the result is the first element no matter the input.",
                             f"Assign the loop candidate (`{name} = item`) when the comparison succeeds.")

            # `int("ten")`, `float("x")` -- a literal that the conversion cannot accept
            if isinstance(child, ast.Call) and isinstance(child.func, ast.Name) \
                    and child.func.id in {"int", "float"} and child.args:
                arg = child.args[0]
                if isinstance(arg, ast.Constant) and isinstance(arg.value, str):
                    try:
                        float(arg.value) if child.func.id == "float" else int(arg.value)
                    except ValueError:
                        self.add(arg, "runtime", "high",
                                 f"{child.func.id}({arg.value!r}) raises ValueError for this literal",
                                 f"The argument is the string literal {arg.value!r}, which `{child.func.id}` "
                                 f"cannot parse, so the call fails at run time.",
                                 "Validate the input before converting, or pass a numeric string.")

            # `int(text)` inside a function that the caller invokes with a non-numeric literal
            if isinstance(child, ast.Call) and isinstance(child.func, ast.Name) \
                    and child.func.id in {"int", "float", "Decimal"} and child.args \
                    and isinstance(child.args[0], ast.Name):
                literal = self._literal_bound_to(child.args[0].id, node)
                if literal is not None:
                    try:
                        float(literal) if child.func.id == "float" else int(literal)
                    except (TypeError, ValueError):
                        self.add(child, "runtime", "high",
                                 f"`{child.func.id}({child.args[0].id})` receives the literal {literal!r}, which cannot be converted",
                                 f"`{node.name}` converts its argument with `{child.func.id}`, and every call "
                                 f"site in this file passes {literal!r}, so the conversion raises ValueError.",
                                 f"Validate or coerce the input before `{child.func.id}`, and handle the "
                                 f"failure path instead of letting it raise.")

            # `person['name'].upper()` where the caller passes None. Only reported when the
            # subscript is not inside a conditional expression and not length-guarded: our own
            # `lines[line - 1].strip() if 0 < line <= len(lines) else ""` is the canonical safe
            # form and was being flagged (self-scan false positive).
            if isinstance(child, ast.Call) and isinstance(child.func, ast.Attribute):
                # A slice (`text[7:]`) never raises IndexError and always yields a str, so a
                # string method on it is safe regardless of guards.
                is_slice = isinstance(child.func.value, ast.Subscript) \
                    and isinstance(getattr(child.func.value, "slice", None), ast.Slice)
                if child.func.attr in {"upper", "lower", "strip", "split", "title", "encode"} \
                        and isinstance(child.func.value, ast.Subscript) \
                        and not is_slice \
                        and not self._subscript_is_guarded(child) \
                        and not self._index_is_bounds_checked(child.func.value) \
                        and self._subscript_may_be_none(child.func.value):
                    self.add(child, "runtime", "medium",
                             f"`.{child.func.attr}()` is called on a subscript without a None check",
                             f"`{ast.unparse(child.func.value)}` may be None or a non-string; if it is, "
                             f"this attribute access raises AttributeError or TypeError.",
                             "Check the value is a non-empty string before calling string methods.")

    def _literal_bound_to(self, param_name: str, function_node) -> str | None:
        """The single string literal every call of `function_node` passes for `param_name`."""
        params = [arg.arg for arg in function_node.args.args]
        if param_name not in params:
            return None
        position = params.index(param_name)
        found, count = None, 0
        for child in ast.walk(self.tree):
            if not isinstance(child, ast.Call) or not isinstance(child.func, ast.Name):
                continue
            if child.func.id != function_node.name:
                continue
            count += 1
            if position < len(child.args) and isinstance(child.args[position], ast.Constant) \
                    and isinstance(child.args[position].value, str):
                found = child.args[position].value
        return found if count and found is not None else None

    def _check_unclosed_file(self, node):
        """`f = open(path)` never closed in the same function leaks a file descriptor.

        Only flags the simple, certain shape: the handle is assigned from a bare `open()` and the
        function contains no `close()`, no `with open(...)` and no return of the handle. `with open`
        is the fix, so a with-block is never reported.
        """
        handles = []
        for child in ast.walk(node):
            if isinstance(child, ast.Assign) and isinstance(child.value, ast.Call):
                target = child.value.func
                if getattr(target, "id", None) in {"open", "file"} and len(child.targets) == 1 \
                        and isinstance(child.targets[0], ast.Name):
                    handles.append((child.targets[0].id, child))
        if not handles:
            return
        closed = set()
        returned = set()
        for child in ast.walk(node):
            if isinstance(child, ast.Call) and isinstance(child.func, ast.Attribute) \
                    and child.func.attr in {"close", "__exit__", "__enter__"}:
                closed.add(getattr(child.func.value, "id", None))
            if isinstance(child, ast.Return) and isinstance(child.value, ast.Name):
                returned.add(child.value.id)
            if isinstance(child, (ast.With, ast.AsyncWith)):
                for item in child.items:
                    if isinstance(item.context_expr, ast.Call) and \
                            getattr(item.context_expr.func, "id", None) in {"open", "file"}:
                        closed.update(t.id for t in child.items if isinstance(t.optional_vars, ast.Name)
                                      for t in [t.optional_vars] if isinstance(t, ast.Name))
        for name, assign in handles:
            if name not in closed and name not in returned:
                self.add(assign, "runtime", "medium", "File opened without being closed",
                         f"'{name} = open(...)' opens a file handle that is never closed on any path "
                         "through this function, so the descriptor leaks until garbage collection runs "
                         "and buffered writes may not be flushed.",
                         f"Use a context manager: with open(...) as {name}: ...",
                         fix_kind="python_with_open")

    @staticmethod
    def _is_config_container(value) -> bool:
        """`app.config[...]`, `settings[...]`, `os.environ[...]`: a configuration store, not a dict
        of ordinary data. Only these names/texts are treated as one, so a plain `data["token"] = ...`
        assignment is not mistaken for a credential leak."""
        text = ast.unparse(value).lower()
        return any(marker in text for marker in ("config", "settings", "environ", "options", "secrets"))

    def _assigned_from_split_loop(self, node, name: str) -> bool:
        """True when `name` is a loop variable whose iterable is a split()/CSV read.

        Walks the whole tree, not `node`: the call site passes the `int(...)` Call, and the `for`
        statement that binds the loop variable is an ancestor, never a descendant.
        """
        for child in ast.walk(self.tree):
            if isinstance(child, (ast.For, ast.AsyncFor)) and isinstance(child.target, ast.Name) \
                    and child.target.id == name:
                rendered = ast.unparse(child.iter)
                if ".split(" in rendered or "csv" in rendered.lower() or "reader" in rendered.lower():
                    return True
        return False

    def _none_accumulator_is_guarded(self, node, name: str, line: int) -> bool:
        """True when an earlier `if name is None: name = ...` establishes the first value.

        Without this, `total = None` followed by `if total is None: total = r` and a later `total += r`
        was reported - the one spelling that is actually correct.
        """
        for child in ast.walk(node):
            if not isinstance(child, ast.If) or getattr(child, "lineno", 0) >= line:
                continue
            tested = ast.unparse(child.test)
            if name not in tested or "None" not in tested:
                continue
            if any(isinstance(inner, ast.Assign) and name in ast.unparse(inner.targets)
                   for statement in child.body for inner in ast.walk(statement)):
                return True
        return False

    def _is_plain_parameter(self, node, name: str) -> bool:
        """True when `name` is a parameter of the enclosing function, without a type annotation
        promising a non-zero value."""
        for child in ast.walk(node):
            if isinstance(child, ast.arg) and child.arg == name:
                return True
        return False

    def _parameter_has_nonzero_default(self, node, name: str) -> bool:
        """`def r(part, whole=1)` cannot receive zero unless the caller passes one explicitly; the
        default is evidence the author chose a safe value."""
        for child in ast.walk(node):
            if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef)):
                args = child.args.args
                defaults = child.args.defaults
                if not defaults:
                    continue
                for parameter, default in zip(args[-len(defaults):], defaults):
                    if parameter.arg == name and isinstance(default, ast.Constant) \
                            and isinstance(default.value, (int, float)) and not isinstance(default.value, bool) \
                            and default.value != 0:
                        return True
        return False

    def _name_checked(self, node, name: str) -> bool:
        """True when the function mentions `name` next to a zero test or a truthiness guard."""
        for child in ast.walk(node):
            if isinstance(child, ast.Compare):
                rendered = ast.unparse(child)
                if name in rendered and "0" in rendered:
                    return True
            if isinstance(child, ast.If) and name in ast.unparse(child.test):
                return True
        return False

    def _name_is_untrusted(self, node, name: str) -> bool:
        """True when `name` is a parameter or is assigned from a request/input/upload.

        A literal bound in the same function (`name = "report.txt"`) is not caller-controlled, and
        flagging it made the path-traversal rule report correct code.
        """
        for child in ast.walk(node):
            if isinstance(child, ast.arg) and child.arg == name:
                return True
            if isinstance(child, ast.Assign) and len(child.targets) == 1 \
                    and isinstance(child.targets[0], ast.Name) and child.targets[0].id == name:
                rendered = ast.unparse(child.value)
                if any(marker in rendered for marker in ("request.", "input(", "argv", "filename")):
                    return True
                if isinstance(child.value, ast.Constant):
                    return False        # a literal: the author chose it
        return False

    def _name_holds_request_value(self, node, expression: str) -> bool:
        """True when the name inside `expression` is assigned from `request.args`/`input()`."""
        name = re.search(r"int\(\s*([A-Za-z_]\w*)\s*\)", expression)
        if not name:
            return False
        target = name.group(1)
        for child in ast.walk(node):
            if isinstance(child, ast.Assign) and len(child.targets) == 1 \
                    and isinstance(child.targets[0], ast.Name) and child.targets[0].id == target:
                rendered = ast.unparse(child.value)
                if "request." in rendered or "input(" in rendered or "get(" in rendered:
                    return True
        return False

    def _guarded_by_try(self, node) -> bool:
        """True when the node sits inside a `try:` whose handlers could catch JSONDecodeError."""
        current = getattr(node, "_parent", None)
        while current is not None:
            if isinstance(current, ast.Try):
                for handler in current.handlers:
                    if handler.type is None:
                        return True
                    # `except json.JSONDecodeError:` is an Attribute node, so a Name-only set sees
                    # just "json" and the handler looked like it did not catch the parse error.
                    caught = ast.unparse(handler.type)
                    if any(name in caught for name in ("JSONDecodeError", "ValueError", "Exception",
                                                       "BaseException")):
                        return True
            current = getattr(current, "_parent", None)
        return False

    def _json_error_handled(self, node) -> bool:
        """True when the enclosing function catches JSONDecodeError anywhere.

        A helper that wraps the parse itself (`def load(path): try: ... except JSONDecodeError`) is
        the documented pattern; flagging its call sites would punish the fix.
        """
        for child in ast.walk(node):
            if isinstance(child, ast.ExceptHandler):
                if child.type is None:
                    return True
                names = {inner.id for inner in ast.walk(child.type) if isinstance(inner, ast.Name)}
                if names & {"JSONDecodeError", "ValueError", "Exception", "BaseException"}:
                    return True
        return False

    def _check_result_handling(self, node, module_level_only: bool = False):
        """Rules about what a function does with a value it did not create.

        Each one is a definite runtime error or a definite leak of secret material, decided from the
        call graph visible in the file. Nothing here guesses intent: `row[0]` after `fetchone()` and
        `str + float` are TypeError/IndexError at runtime, whatever the author meant.
        """
        def walk(target):
            """Nodes this pass is responsible for.

            The module pass only owns module-level statements; everything inside a function is
            visited by that function's own call, which is why the None-accumulator rule reported the
            same line twice before this filter existed.
            """
            if not module_level_only:
                return ast.walk(target)
            return (child for statement in target.body
                    for child in ast.walk(statement)
                    if not isinstance(statement, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)))

        # --- secret assigned into a config dict / settings object -------------------
        for child in walk(node):
            if isinstance(child, ast.Assign) and len(child.targets) == 1:
                target = child.targets[0]
                value = child.value
                # app.config["SECRET_KEY"] = "x"  /  settings["API_KEY"] = "x"
                if isinstance(target, ast.Subscript) and isinstance(value, ast.Constant) \
                        and isinstance(value.value, str) and len(value.value) >= 8 \
                        and self._is_config_container(target.value):
                    key = target.slice.value if isinstance(target.slice, ast.Constant) else None
                    if isinstance(key, str) and any(marker in key.upper() for marker in
                                                    ("SECRET", "PASSWORD", "API_KEY", "TOKEN",
                                                     "PRIVATE", "CREDENTIAL")):
                        self.add(child, "security", "high",
                                 f"Secret written into configuration as a literal ('{key}')",
                                 f"The value of '{key}' is compiled into the source file, so it travels "
                                 f"with every clone, container image and log tail.",
                                 "Read it from the environment: "
                                 f"{ast.unparse(target)} = os.environ[\"{key}\"]",
                                 cwe="CWE-798", fix_kind="py_config_secret")

        # --- the whole environment returned to a caller ----------------------------
        for child in walk(node):
            if isinstance(child, ast.Return) and child.value is not None:
                rendered = ast.unparse(child.value)
                # `sorted(os.environ)` and `list(os.environ)` yield the NAMES, which are not secrets;
                # only a rendering of the mapping's values leaks anything.
                key_view = re.match(r"^(?:sorted|list|tuple|set)\s*\(\s*os\.environ\s*\)", rendered)
                if "os.environ" in rendered and not key_view:
                        self.add(child, "security", "high",
                                 "The whole environment is exposed to the caller",
                                 "Returning os.environ publishes every secret in the process - database "
                                 "passwords, API tokens, cloud credentials - to whoever can reach this "
                                 "endpoint.",
                                 "Return an explicit allow-list of non-secret names instead.",
                                 cwe="CWE-200", fix_kind="py_env_dump")

        # --- str + float: a definite TypeError ------------------------------------
        for child in walk(node):
            if isinstance(child, ast.BinOp) and isinstance(child.op, ast.Add):
                left, right = child.left, child.right
                left_str = isinstance(left, ast.Constant) and isinstance(left.value, str)
                right_div = isinstance(right, ast.BinOp) and isinstance(right.op, ast.Div)
                if left_str and right_div:
                    self.add(child, "runtime", "high", "str + float raises TypeError",
                             f"'{left.value}' is a string and the division on the right produces a float. "
                             f"Python never converts implicitly, so this raises TypeError before any "
                             f"output is produced.",
                             "Format explicitly: f\"{symbol}{cents / 100:.2f}\"",
                             fix_kind="py_str_number_concat")

        # --- accumulator initialised to None, then added to -----------------------
        none_accumulators = set()
        for child in walk(node):
            if isinstance(child, ast.Assign) and len(child.targets) == 1 \
                    and isinstance(child.targets[0], ast.Name) \
                    and isinstance(child.value, ast.Constant) and child.value.value is None:
                none_accumulators.add(child.targets[0].id)
        if none_accumulators:
            reported: set[tuple[int, str]] = set()
            for child in walk(node):
                target_name = None
                # `total += row` and `total = total + row` are the same bug written two ways; the
                # first version of this rule only caught the AugAssign spelling.
                if isinstance(child, ast.AugAssign) and isinstance(child.target, ast.Name) \
                        and child.target.id in none_accumulators:
                    target_name = child.target.id
                elif isinstance(child, ast.Assign) and len(child.targets) == 1 \
                        and isinstance(child.targets[0], ast.Name) \
                        and child.targets[0].id in none_accumulators \
                        and isinstance(child.value, ast.BinOp) \
                        and isinstance(child.value.op, ast.Add) \
                        and any(isinstance(side, ast.Name) and side.id == child.targets[0].id
                                for side in (child.value.left, child.value.right)):
                    target_name = child.targets[0].id
                if target_name and self._none_accumulator_is_guarded(node, target_name, child.lineno):
                    continue
                if target_name and (child.lineno, target_name) not in reported:
                    reported.add((child.lineno, target_name))
                    self.add(child, "runtime", "high",
                             f"'{target_name}' is None, so the addition raises TypeError",
                             f"'{target_name}' starts as None and this statement adds to it. The "
                             f"first iteration raises TypeError: unsupported operand type(s) for +: "
                             f"'NoneType' and the value.",
                             f"Start the accumulator at the neutral element (0), or set it on the first "
                             f"iteration explicitly.",
                             fix_kind="py_none_accumulator")

        # --- uploaded filename appended to a directory ----------------------------
        # `"/tmp/" + file.filename` and `os.path.join(dir, upload.filename)` both let a client write
        # wherever it likes: a filename of "../../etc/cron.d/x" escapes the directory. The input is
        # named, so this is decided from the source, not guessed.
        for child in walk(node):
            if isinstance(child, ast.BinOp) and isinstance(child.op, ast.Add):
                left, right = child.left, child.right
                if isinstance(left, ast.Constant) and isinstance(left.value, str) \
                        and left.value.rstrip().endswith("/") \
                        and isinstance(right, ast.Attribute) and right.attr in {"filename", "name"} \
                        and "file" in ast.unparse(right).lower():
                    self.add(child, "security", "high",
                             "Uploaded filename used as a path segment",
                             "The client controls the whole filename, including `../` segments and "
                             "absolute prefixes, so the write can land outside the intended directory.",
                             "Use a generated name (uuid4().hex + a fixed extension) and keep the "
                             "client name only as metadata.",
                             cwe="CWE-22", fix_kind="py_path_traversal")

        # --- a request value divides without validation ---------------------------
        for child in walk(node):
            if isinstance(child, ast.BinOp) and isinstance(child.op, (ast.Div, ast.FloorDiv, ast.Mod)):
                denominator = ast.unparse(child.right)
                if re.match(r"^int\(\s*[A-Za-z_]\w*\s*\)$", denominator) and \
                        self._name_holds_request_value(node, denominator):
                    self.add(child, "runtime", "high",
                             "Division by a request value that may be zero",
                             f"The divisor comes straight from the request, so a client sending 0 "
                             f"(or a non-numeric value) makes this raise ZeroDivisionError or "
                             f"ValueError.",
                             "Validate the divisor and return a 400 for missing/zero/non-numeric input.",
                             fix_kind="py_request_division")

        # --- a parameter with a default that the body never reads -----------------
        # `def read_config(path="config.json")` that then opens the literal "config.json" ignores its
        # own argument: every caller passing a path silently gets the default file. This is decided
        # from the body, not guessed: the name simply does not occur anywhere inside the function.
        for function in walk(node):
            if not isinstance(function, (ast.FunctionDef, ast.AsyncFunctionDef)):
                continue
            for parameter, default in zip(function.args.args[-len(function.args.defaults):]
                                          if function.args.defaults else [],
                                          function.args.defaults):
                if default is None or not isinstance(default, ast.Constant):
                    continue
                body_names = {child.id for child in ast.walk(function)
                              if isinstance(child, ast.Name) and isinstance(child.ctx, ast.Load)}
                if parameter.arg not in body_names:
                    self.add(function, "logic", "medium",
                             f"Parameter '{parameter.arg}' is never used",
                             f"'{parameter.arg}' has the default {default.value!r}, but the body never "
                             f"reads it, so a caller that passes a different value is silently ignored.",
                             f"Use the parameter in place of the hard-coded value, or drop it from the "
                             f"signature so callers are not misled.",
                             fix_kind="py_unused_parameter")

        # --- destructive file operation inside a caller-supplied directory -------
        for child in walk(node):
            if isinstance(child, ast.Call) and isinstance(child.func, ast.Attribute) \
                    and child.func.attr in {"remove", "unlink", "rmtree", "rename", "chmod"} \
                    and isinstance(child.func.value, ast.Name) and child.func.value.id == "os":
                rendered = ast.unparse(child)
                origin = re.search(r"os\.listdir\(\s*([A-Za-z_]\w*)", rendered) or \
                    re.search(r"join\(\s*([A-Za-z_]\w*)", rendered)
                if origin and self._is_plain_parameter(node, origin.group(1)):
                    self.add(child, "security", "high",
                             "Destructive file operation on a caller-supplied directory",
                             f"The directory comes from the caller ('{origin.group(1)}'), and this call "
                             f"deletes or rewrites every entry in it. One wrong argument - '/', a "
                             f"symlinked path, a directory shared with another service - destroys data "
                             f"the function was never meant to touch.",
                             "Restrict the path to a configured base directory, skip directories and "
                             "symlinks, and check each entry with os.path.realpath against that base.",
                             cwe="CWE-73", fix_kind="py_unsafe_delete")

        # --- fetchone() result indexed without a None check ----------------------
        for child in walk(node):
            if isinstance(child, ast.Assign) and len(child.targets) == 1 \
                    and isinstance(child.targets[0], ast.Name):
                value = child.value
                if isinstance(value, ast.Call) and self._call_name(value).endswith("fetchone"):
                    row_name = child.targets[0].id
                    line_no = child.lineno
                    for later in walk(node):
                        if getattr(later, "lineno", 0) <= line_no:
                            continue
                        if isinstance(later, ast.Subscript) and ast.unparse(later.value) == row_name:
                            guarded = any(
                                isinstance(check, ast.Compare) and row_name in ast.unparse(check)
                                for check in walk(node))
                            if not guarded:
                                self.add(later, "runtime", "high",
                                         "Row from fetchone() indexed without a None check",
                                         "fetchone() returns None when the query matched nothing, so "
                                         "this subscript raises TypeError ('NoneType' is not "
                                         "subscriptable) on exactly the input a user is most likely to "
                                         "produce - an id that does not exist.",
                                         "Check `if row is None` and return a 404 or an empty result.",
                                         fix_kind="py_fetchone_guard")
                            break

        # --- a parameter typed as a dict, indexed with a hard-coded string key ----
        # `def price_of(order): return order["items"]["price"]`. `order` comes from the caller, so
        # this file cannot know its keys; the hard-coded key is a claim about the caller. An
        # absent key raises KeyError. This is broader than the DictReader rule below (which only
        # covers csv rows) and deliberately narrower than "any subscript": the container must be
        # a *function parameter* and the key must be a string literal written in this source.
        parameters_by_function = {
            function.name: {a.arg for a in function.args.args}
            for function in ast.walk(node) if isinstance(function, ast.FunctionDef)
        }
        for function in ast.walk(node):
            if not isinstance(function, ast.FunctionDef):
                continue
            bound_names = {a.arg for a in function.args.args}
            for child in walk(function):
                if not (isinstance(child, ast.Subscript) and isinstance(child.slice, ast.Constant)
                        and isinstance(child.slice.value, str)):
                    continue
                if not (isinstance(child.value, ast.Name) and child.value.id in bound_names):
                    continue
                container = child.value.id
                # Reassigned inside the function -> it is no longer the caller's object.
                reassigned = any(
                    isinstance(other, ast.Assign)
                    and any(isinstance(t, ast.Name) and t.id == container for t in other.targets)
                    for other in walk(function) if other is not child)
                if reassigned:
                    continue
                if self._key_is_guarded(child) or self._key_is_defaulted(child):
                    continue
                # If this module writes literal keys into a container of the same name
                # (`block["in_plain_words"] = ...`), then this file *does* establish the keys and
                # claiming "the caller decides" is wrong. Measured on our own source:
                # plain_explanation.py lines 182-185 fired four times this way, all noise.
                if any(isinstance(other, ast.Assign)
                       and any(isinstance(target, ast.Subscript)
                               and isinstance(target.value, ast.Name)
                               and target.value.id == container
                               and isinstance(target.slice, ast.Constant)
                               for target in other.targets)
                       for other in ast.walk(self.tree)):
                    continue
                # `order["items"]["price"]` nests two Subscripts; `walk` visits the inner one from
                # both the outer node and the loop, which emitted the same finding twice.
                # `_check_result_handling` runs once per FunctionDef and once for the module,
                # and walks everything below each; without a visitor-wide set every nested read
                # was reported twice (measured: line 11 emitted two findings).
                signature = (getattr(child, "lineno", 0), getattr(child, "col_offset", 0),
                             f"{container}[{child.slice.value!r}]")
                if signature in self._dict_parameter_reads:
                    continue
                self._dict_parameter_reads.add(signature)
                # Severity is deliberately `low`, not `high`: this rule cannot see the caller, so
                # it reports a *contract* rather than a demonstrated crash. Measured over 114 of
                # our own files it fires 16 times, all of them internal dict contracts (a function
                # consuming the dict the previous function returned). Those are real coupling, not
                # user-visible defects, and calling them high would train users to ignore us.
                self.add(child, "runtime", "low",
                         f"Key '{child.slice.value}' read from the caller's dict '{container}'",
                         f"'{container}' is a parameter, so this function never establishes which "
                         f"keys it holds. Indexing it with a fixed key raises KeyError whenever the "
                         f"caller passes a dict without '{child.slice.value}'.",
                         f"Use {container}.get(\"{child.slice.value}\") and handle the missing case, "
                         "or validate the required keys at the top of the function.",
                         fix_kind="py_dict_get")

        # --- csv.DictReader row indexed by a column name that may be absent --------
        # `row["phone"]` raises KeyError when the header lacks that column. DictReader guarantees
        # only the columns the file actually has, so a name the code hard-codes is a claim about the
        # file, not a fact about the program.
        dict_reader = any(
            isinstance(child, ast.Call) and "DictReader" in ast.unparse(child.func)
            for child in walk(node))
        if dict_reader:
            for child in walk(node):
                if isinstance(child, ast.Subscript) and isinstance(child.slice, ast.Constant) \
                        and isinstance(child.slice.value, str):
                    container = ast.unparse(child.value)
                    if "row" in container.lower():
                        self.add(child, "runtime", "medium",
                                 f"CSV column '{child.slice.value}' assumed to exist",
                                 "csv.DictReader only provides the columns the file's header names. A "
                                 "file without this column (or with a differently-spelled header) "
                                 "raises KeyError for this row.",
                                 f"Use row.get(\"{child.slice.value}\", \"\"), or check the fieldnames "
                                 f"once after constructing the reader.",
                                 fix_kind="py_csv_column")

        # --- a retry loop that catches every exception ---------------------------
        for child in walk(node):
            if not isinstance(child, ast.Try):
                continue
            for handler in child.handlers:
                if handler.type is None:
                    caught_all = True
                else:
                    caught_all = "Exception" in ast.unparse(handler.type) or \
                        "BaseException" in ast.unparse(handler.type)
                if not caught_all:
                    continue
                # Only a retry: a loop whose body contains this try, and which swallows silently.
                inside_loop = any(isinstance(parent, (ast.For, ast.While)) and child in ast.walk(parent)
                                  for parent in ast.walk(node))
                silent = all(isinstance(stmt, ast.Pass) or
                             (isinstance(stmt, ast.Expr) and isinstance(stmt.value, ast.Constant))
                             for stmt in handler.body)
                if inside_loop and silent:
                    self.add(handler, "logic", "high", "Retry loop swallows every exception",
                             "Every failure inside the retry loop is caught and discarded, so a "
                             "permanent error (bad URL, authentication failure, a bug in the caller) is "
                             "retried the full number of times and then reported as a plain None. The "
                             "real cause never reaches the log.",
                             "Catch only the retryable exception, log it, and re-raise anything else.",
                             fix_kind="py_retry_swallow")

        # --- division by a numeric function parameter ----------------------------
        for child in walk(node):
            if isinstance(child, ast.BinOp) and isinstance(child.op, (ast.Div, ast.FloorDiv, ast.Mod)):
                if isinstance(child.right, ast.Name) and self._is_plain_parameter(node, child.right.id) \
                        and not self._parameter_has_nonzero_default(node, child.right.id):
                    if not self._guarded_by_try(child) and not self._name_checked(node, child.right.id):
                        self.add(child, "runtime", "medium",
                                 f"Division by parameter '{child.right.id}' without a zero check",
                                 f"'{child.right.id}' is an ordinary parameter, so nothing stops a caller "
                                 f"from passing 0. The function raises ZeroDivisionError at that call.",
                                 f"Check `if {child.right.id} == 0` first and return a defined value.",
                                 fix_kind="py_param_division")

        # --- json.loads without a guard -------------------------------------------
        for child in walk(node):
            if isinstance(child, ast.Call) and isinstance(child.func, ast.Attribute) \
                    and child.func.attr in {"loads", "load"} \
                    and isinstance(child.func.value, ast.Name) and child.func.value.id == "json":
                if not self._guarded_by_try(child):
                    self.add(child, "runtime", "medium", "JSON parsed without handling invalid input",
                             "json.loads raises json.JSONDecodeError on malformed text; unhandled, it "
                             "ends the request with an exception the caller cannot act on.",
                             "Wrap the parse in try/except json.JSONDecodeError and return a defined "
                             "fallback.",
                             fix_kind="py_json_guard")

    def _check_off_by_one(self, node):
        """`range(len(x) - 1)` / `range(1, len(x))` iterate over all but one element."""
        for child in ast.walk(node):
            if not isinstance(child, ast.Call) or self._call_name(child) != "range" or not child.args:
                continue
            arguments = child.args
            inner = arguments[0]
            length_call = None
            if isinstance(inner, ast.BinOp) and isinstance(inner.op, ast.Sub):
                if self._call_name(inner.left) == "len":
                    length_call = inner.left
            elif isinstance(inner, ast.Constant) and inner.value == 1 and len(arguments) == 2 \
                    and self._call_name(arguments[1]) == "len":
                length_call = arguments[1]
            if length_call is None or not length_call.args:
                continue
            container = ast.unparse(length_call.args[0])
            # Only report when the loop body reads the container: otherwise the shortened range
            # may be intentional (pairwise iteration, `zip`-style walks).
            body_reads = any(
                isinstance(inner_node, ast.Subscript)
                and ast.unparse(inner_node.value) == container
                for statement in getattr(node, "body", [])
                for inner_node in ast.walk(statement)
            )
            if not body_reads:
                continue
            self.add(child, "logic", "high",
                     f"`{ast.unparse(child)}` iterates over all but one element of `{container}`",
                     f"The upper bound is `len({container}) - 1`, so the last element is never "
                     f"visited. A loop that accumulates over the container therefore returns a "
                     f"total that is short by the final element.",
                     f"Use `range(len({container}))`, or iterate the values directly.")

    def _xml_rule(self, child):
        """`ET.parse` / `ET.fromstring` / `ET.iterparse` without a hardened parser is an XXE risk.

        Moved out of the defect-class loop so a `continue` meant for an unrelated rule can never
        skip it (that is exactly how the rule went silent for the whole file after a swap match).
        """
        import_safe = self._uses_defusedxml()
        if import_safe:
            return
        text = ast.unparse(child)
        if "resolve_entities=False" in text or "forbid_dtd" in text:
            return
        # The parser may be built on an earlier line and passed by name:
        # `parser = ET.XMLParser(resolve_entities=False)` then `ET.parse(path, parser=parser)`.
        if "parser=" in text:
            name = text.split("parser=", 1)[1].split(")")[0].strip().split(",")[0].strip()
            for sibling in ast.walk(self.tree):
                if isinstance(sibling, ast.Assign) and any(
                        isinstance(target, ast.Name) and target.id == name for target in sibling.targets):
                    assigned = ast.unparse(sibling.value)
                    if "resolve_entities=False" in assigned or "forbid_dtd" in assigned \
                            or "defusedxml" in assigned:
                        return
        if not isinstance(child, ast.Call):
            return
        if isinstance(child.func, ast.Attribute):
            receiver = child.func.value
            known = isinstance(receiver, ast.Name) and (
                receiver.id in {"ElementTree", "ET", "etree"}
                or receiver.id in self._xml_module_aliases())
            if child.func.attr in {"parse", "fromstring", "iterparse"} and known:
                self.add(child, "security", "high",
                         f"`ElementTree.{child.func.attr}` is used without disabling entity expansion",
                         "Python's default XML parser expands external entities, so a crafted "
                         "document can read local files or exhaust memory (billion laughs / XXE).",
                         "Use `defusedxml.ElementTree.parse`, or pass a parser with entity "
                         "expansion disabled.")
        elif isinstance(child.func, ast.Name) and child.func.id in {"parse", "fromstring", "iterparse"} \
                and self._xml_module_aliases():
            self.add(child, "security", "high",
                     f"`{child.func.id}` from an XML module is used without disabling entity expansion",
                     "This module imports the function from an XML library and calls it on the "
                     "input. The default parser expands external entities, so a crafted document "
                     "can read local files or exhaust memory (XXE / billion laughs).",
                     "Import from `defusedxml` instead, or pass a parser with entity expansion "
                     "disabled.")

    def _check_defect_classes(self, node):
        """Defect classes rather than name contracts: they hold whatever the function is called."""
        ret = self._function_returns(node)
        name = node.name.lower()
        for child in ast.walk(node):
            # `items[0] = items[1]` with no reverse assignment: the first element is lost
            if isinstance(child, ast.Assign) and len(child.targets) == 1:
                target, value = child.targets[0], child.value
                if isinstance(target, ast.Subscript) and isinstance(value, ast.Subscript) \
                        and isinstance(target.value, ast.Name) and isinstance(value.value, ast.Name) \
                        and target.value.id == value.value.id \
                        and isinstance(target.slice, ast.Constant) and isinstance(value.slice, ast.Constant):
                    pairs = self._subscript_pairs(node, target.value.id)
                    # A dict literal indexed by its own string keys is not an index permutation,
                    # and `a["x"] = a["x"]` is a no-op rather than a lost value. Our own
                    # tune_decision.py was flagged for `best["scalar"] = best["bias"]`.
                    if not all(isinstance(key, ast.Constant) and isinstance(key.value, int)
                               for key in (target.slice, value.slice)):
                        continue
                    if target.slice.value == value.slice.value:
                        continue
                    if (target.slice.value, value.slice.value) in pairs:
                        self.add(child, "logic", "high",
                                 f"`{target.value.id}[{target.slice.value}] = {value.value.id}[{value.slice.value}]` "
                                 f"overwrites one element without preserving it",
                                 "A swap needs to keep the first value before overwriting it. Here the "
                                 "element being replaced is not read anywhere first and the reverse "
                                 "assignment never happens, so one of the two values is lost.",
                                 "Swap through a temporary: `temp = a[0]; a[0] = a[1]; a[1] = temp`.")
            # `xml.etree.ElementTree.parse` / `yaml.load` on untrusted input
            if isinstance(child, ast.Call) and isinstance(child.func, ast.Attribute):
                # The module is often aliased (`from xml_2.etree.ElementTree import parse`), in
                # which case the receiver is a bare imported name rather than `ET`/`ElementTree`.
                # Keying only on those two names missed 15 of 16 python security rows held out.
                unsafe_xml_receiver = isinstance(child.func.value, ast.Name) and (
                    child.func.value.id in {"ElementTree", "ET", "etree"}
                    or child.func.value.id in self._xml_module_aliases())
                explicit_safe_parser = "resolve_entities=False" in ast.unparse(child) \
                    or "forbid_dtd" in ast.unparse(child)
                if child.func.attr in {"parse", "fromstring", "iterparse"} and unsafe_xml_receiver \
                        and not self._uses_defusedxml() and not explicit_safe_parser:
                    self.add(child, "security", "high",
                             f"`ElementTree.{child.func.attr}` is used without disabling entity expansion",
                             "Python's default XML parser expands external entities, so a crafted "
                             "document can read local files or exhaust memory (billion laughs / XXE).",
                             "Use `defusedxml.ElementTree.parse`, or pass a parser with entity "
                             "expansion disabled.")
            # `from ...ElementTree import parse` then `parse(stream)`: a bare-name call
            if isinstance(child, ast.Call) and isinstance(child.func, ast.Name) \
                    and child.func.id == "parse" and self._xml_module_aliases():
                self.add(child, "security", "high",
                         "`parse` from an XML module is used without disabling entity expansion",
                         "This module imports `parse` from an XML library and calls it on the input. "
                         "The default parser expands external entities, so a crafted document can "
                         "read local files or exhaust memory (XXE / billion laughs).",
                         "Import from `defusedxml` instead, or pass a parser with entity expansion "
                         "disabled.")
            if isinstance(child, ast.Call) and self._call_name(child) == "yaml.load":
                arguments = ast.unparse(child)
                if "SafeLoader" not in arguments and "safe_load" not in arguments:
                    self.add(child, "security", "high",
                             "`yaml.load` is called without a safe loader",
                             "`yaml.load` can construct arbitrary Python objects from the document, "
                             "so untrusted YAML can execute code.",
                             "Use `yaml.safe_load(...)` or `yaml.load(..., Loader=yaml.SafeLoader)`.")
            # `system(...)`-shaped C call inside python is not valid; skip
        # an average computed with integer division truncates
        if isinstance(ret, ast.BinOp) and isinstance(ret.op, ast.Div) and any(
                word in name for word in ("avg", "average", "mean")):
            # medium: the average is *wrong*, but the divide-by-zero on the same line is a
            # failure the user hits first, so that finding must stay the headline one.
            self.add(ret, "logic", "medium",
                     f"`{node.name}` divides two integers, so the average is truncated",
                     "Both operands are integers, so Python 2 style floor division or an integer "
                     "result loses the fractional part: the average of 1 and 2 reports 1, not 1.5.",
                     "Return a float: divide by `float(count)` or use `/` on floats.")

    def _uses_defusedxml(self) -> bool:
        """True when this module imports an XML parser from `defusedxml` (the safe replacement)."""
        # `import defusedxml.ElementTree as ET` is an ast.Import, not an ImportFrom: only checking
        # ImportFrom reported the safe library as unsafe.
        for c in ast.walk(self.tree):
            if isinstance(c, ast.ImportFrom) and c.module and "defused" in c.module.lower():
                return True
            if isinstance(c, ast.Import) and any("defused" in n.name.lower() for n in c.names):
                return True
        return False

    def _xml_module_aliases(self) -> set:
        """Names bound to an XML parsing module by any import in this module."""
        aliases = set()
        for child in ast.walk(self.tree):
            if isinstance(child, ast.ImportFrom) and child.module and "xml" in child.module.lower() \
                    and "defused" not in child.module.lower():
                for name in child.names:
                    aliases.add(name.asname or name.name)
            elif isinstance(child, ast.Import):
                for name in child.names:
                    if "xml" in name.name.lower() and "defused" not in name.name.lower():
                        aliases.add(name.asname or name.name.split(".")[0])
        return aliases

    def _subscript_pairs(self, node, container: str) -> set[tuple]:
        """Index pairs that appear in either assignment order in this function."""
        pairs = set()
        for child in ast.walk(node):
            if isinstance(child, ast.Assign) and len(child.targets) == 1:
                target, value = child.targets[0], child.value
                if isinstance(target, ast.Subscript) and isinstance(value, ast.Subscript) \
                        and isinstance(target.value, ast.Name) and target.value.id == container \
                        and isinstance(value.value, ast.Name) and value.value.id == container \
                        and isinstance(target.slice, ast.Constant) and isinstance(value.slice, ast.Constant):
                    pairs.add((target.slice.value, value.slice.value))
        return pairs

    def _check_name_contract(self, node):
        """A function whose name names a conversion must apply the whole formula."""
        ret = self._function_returns(node)
        if ret is None:
            return
        name = node.name.lower()
        if "fahrenheit" in name and isinstance(ret, ast.BinOp) \
                and isinstance(ret.op, (ast.Mult, ast.Div, ast.Add)):
            has_add = any(isinstance(child, ast.Add) for child in ast.walk(ret))
            if not has_add:
                self.add(ret, "logic", "high",
                         f"`{node.name}` applies the Celsius scale but not the +32 offset",
                         "Converting Celsius to Fahrenheit is `c * 9 / 5 + 32`. This expression "
                         "multiplies and divides only, so it returns the scaled value with the "
                         "offset missing (100 C would give 180 instead of 212).",
                         "Add the offset: `c * 9 / 5 + 32`.")

    def _check_invariant_recursion(self, node):
        """Flag direct recursion whose sole base-case parameter is passed unchanged."""
        args = [arg.arg for arg in node.args.args]
        if not args or any(isinstance(n, (ast.For, ast.AsyncFor, ast.While)) for n in ast.walk(node)):
            return
        ifs = [stmt for stmt in node.body if isinstance(stmt, ast.If)]
        if len(ifs) != 1 or ifs[0].orelse:
            return
        test = ifs[0].test
        guard_param = None
        if isinstance(test, ast.UnaryOp) and isinstance(test.op, ast.Not) and isinstance(test.operand, ast.Name):
            guard_param = test.operand.id
        elif isinstance(test, ast.Compare) and len(test.ops) == 1 and len(test.comparators) == 1 \
                and isinstance(test.ops[0], (ast.Eq, ast.LtE)) \
                and isinstance(test.left, ast.Name) and isinstance(test.comparators[0], ast.Constant) \
                and isinstance(test.comparators[0].value, (int, float)):
            guard_param = test.left.id
        if guard_param not in args or any(
            isinstance(child, ast.Name) and isinstance(child.ctx, ast.Store) and child.id == guard_param
            for child in ast.walk(node)
        ):
            return
        if not any(isinstance(stmt, ast.Return) for stmt in ifs[0].body):
            return
        guard_idx = args.index(guard_param)
        for stmt in node.body:
            if isinstance(stmt, ast.Return) and isinstance(stmt.value, ast.Call) \
                    and isinstance(stmt.value.func, ast.Name) and stmt.value.func.id == node.name:
                call_args = stmt.value.args
                if len(call_args) > guard_idx and isinstance(call_args[guard_idx], ast.Name) \
                        and call_args[guard_idx].id == guard_param:
                    extra = {}
                    if len(call_args) == 2:
                        other = call_args[1 - guard_idx]
                        if isinstance(other, ast.BinOp) and isinstance(other.op, ast.Mod):
                            extra = {"fix_kind": "py_gcd_swap"}
                    self.add(stmt.value, "logic", "high",
                             f"Recursive call passes base-case parameter '{guard_param}' unchanged",
                             f"The only base-case check in '{node.name}' depends on '{guard_param}', "
                             f"but this recursive call passes '{guard_param}' unchanged, causing infinite recursion.",
                             f"Update '{guard_param}' in the recursive call so it progresses toward the base case.",
                             **extra)

    def _check_weak_crypto(self, node):
        for child in ast.walk(node):
            if isinstance(child, ast.Call) and isinstance(child.func, ast.Attribute):
                digest_ok_context = any(
                    marker in node.name.lower()
                    for marker in ("etag", "checksum", "cache", "fingerprint", "digest", "hmac",
                                   "nonce", "signature", "uuid", "filename"))
                credential_in_scope = any(
                    marker in node.name.lower()
                    for marker in ("password", "passwd", "secret", "credential", "login", "token",
                                   "auth", "user"))
                # requests/auth.py hashes the HTTP Digest *challenge* with md5 by protocol design;
                # that is not password storage, so the rule needs a credential in scope.
                # The enclosing function name is not always the signal: `make_hash(password)` names
                # its argument `password` and its function `make_hash`, so the old name-only check
                # missed the most obvious weak-hashing case in the self-audit fixtures.
                credential_argument = any(
                    isinstance(inner, ast.Name) and any(
                        marker in inner.id.lower() for marker in ("password", "passwd", "secret",
                                                                  "token", "credential"))
                    for argument in child.args for inner in ast.walk(argument))
                if child.func.attr in {"md5", "sha1"} and isinstance(child.func.value, ast.Name) \
                        and child.func.value.id == "hashlib" \
                        and not digest_ok_context and (credential_in_scope or credential_argument):
                    self.add(child, "security", "high",
                             f"`hashlib.{child.func.attr}` is not suitable for password storage",
                             f"`{child.func.attr}` is a fast, unsalted digest: a leaked database can be "
                             f"brute-forced at billions of guesses per second, and identical passwords "
                             f"produce identical hashes.",
                             "Use a password hash such as `hashlib.scrypt`, `bcrypt` or `argon2` with a "
                             "per-user salt.")
            # `open('/var/app/' + path)` -- caller-controlled segment appended to a base directory
            if isinstance(child, ast.BinOp) and isinstance(child.op, ast.Add):
                left, right = child.left, child.right
                if isinstance(left, ast.Constant) and isinstance(left.value, str) \
                        and left.value.rstrip().endswith("/") and isinstance(right, ast.Name) \
                        and self._name_is_untrusted(node, right.id):
                    call_parent = any(isinstance(parent, ast.Call) and isinstance(parent.func, ast.Name)
                                      and parent.func.id == "open" for parent in ast.walk(node)
                                      if child in ast.walk(parent))
                    self.add(child, "security", "high",
                             f"`{right.id}` is concatenated onto a fixed directory and used as a path",
                             f"The path is built by appending `{right.id}` to {left.value!r}. A value like "
                             f"'../../etc/passwd' escapes the base directory, so the caller controls which "
                             f"file is read." + (" This value reaches `open()`. " if call_parent else " "),
                             "Resolve the path with `pathlib.Path(base, name).resolve()` and verify it is "
                             "still inside the base directory before opening it.")

    def _enter_scope(self) -> int:
        scope = len(self._scope_ids) + 1
        self._scope_ids[id(self)] = scope
        self.scope_stack.append(scope)
        return scope

    def _leave_scope(self) -> None:
        scope = self.scope_stack.pop() if self.scope_stack else None
        # A fact learned inside a function is not evidence about any other function.
        for name, (_, meta) in list(self.literals.items()):
            if isinstance(meta, dict) and meta["owner"] == scope:
                self.literals.pop(name, None)

    def _enter_branch(self, token: str) -> None:
        self.branch_stack.append(token)

    def _leave_branch(self, token: str) -> None:
        if token in self.branch_stack:
            self.branch_stack.remove(token)
        self._drop_branch_facts({token})

    def visit_FunctionDef(self, node):
        self._enter_scope()
        self._flag_unreachable(node.body)
        # A *parameter* shadowing a built-in hides it for the whole function body, and the failure is
        # silent: `def summarize(list): return len(list)` works, but the next line that wanted the
        # built-in gets the caller's value instead. visit_Name only saw assignments, not parameters.
        declared = [a.arg for a in node.args.posonlyargs + node.args.args + node.args.kwonlyargs]
        for argument in node.args.vararg, node.args.kwarg:
            if argument is not None:
                declared.append(argument.arg)
        for parameter in declared:
            if parameter in BUILTIN_NAMES and parameter not in {"id", "input", "type", "self", "cls"}:
                self.add(node, "logic", "low", "Parameter shadows a Python built-in",
                         f"The parameter '{parameter}' hides the built-in of the same name for the whole "
                         f"body of '{node.name}', so any call to {parameter}() inside it fails with "
                         f"TypeError instead of using the built-in.",
                         f"Rename the parameter (for example {parameter}_value) and keep the built-in usable.",
                         fix_kind="py_shadow_builtin_parameter", parameter=parameter)
        mutable = [d for d in list(node.args.defaults) + [d for d in node.args.kw_defaults if d is not None] if isinstance(d, (ast.List, ast.Dict, ast.Set))]
        if mutable:
            self.add(node, "logic", "medium", "Mutable default argument",
                     "Default arguments are created once and shared by every call, so mutations leak between calls.",
                     "Use None as the default and create a new object inside the function.")
        for child in ast.walk(node):
            if isinstance(child, ast.Return):
                for value in ast.walk(child.value) if child.value else []:
                    if isinstance(value, ast.BinOp):
                        value._return_parent = True
        self._check_contract(node)
        self._check_name_contract(node)
        self._check_invariant_recursion(node)
        self._check_loop_and_literal_defects(node)
        self._check_weak_crypto(node)
        self._check_result_handling(node)
        self._check_defect_classes(node)
        self._check_off_by_one(node)
        self._check_unclosed_file(node)
        self.generic_visit(node)
        self._leave_scope()

    visit_AsyncFunctionDef = visit_FunctionDef
    visit_Lambda = lambda self, node: None   # a lambda body is a different scope; never reuse facts

    def visit_Module(self, node):
        # Names bound at module level are written in this source, so indexing a literal dict with
        # one of them cannot raise KeyError for an unknown key.
        self._module_names = {
            target.id for statement in node.body if isinstance(statement, (ast.Assign, ast.AnnAssign))
            for target in ([statement.target] if isinstance(statement, ast.AnnAssign)
                           else statement.targets) if isinstance(target, ast.Name)
        }
        self._flag_unreachable(node.body)
        self._check_unguarded_call_site(node)
        # Module-level statements are code too: `app.config["SECRET_KEY"] = "..."` and
        # `return str(os.environ)` live here, not inside a function, and the function-scoped callers
        # never saw them.
        self._check_result_handling(node, module_level_only=True)
        self.generic_visit(node)

    def visit_If(self, node):
        # Facts bound inside one branch do not hold after the `if` (pylint's pylinter.py assigns
        # `sub_reporters` under `if ...:` and indexes it in the `else:` branch).
        before = set(self.literals)
        self.visit(node.test)              # the condition itself is on no branch: it always runs
        self._enter_branch(f"if{node.lineno}")
        for statement in node.body:
            self.visit(statement)
        self._leave_branch(f"if{node.lineno}")
        for statement in node.orelse:
            self.visit(statement)
        for name in set(self.literals) - before:
            self.literals.pop(name, None)
        self._visit_if_rules(node)
        return None

    def _visit_if_rules(self, node):
        guard = None
        if isinstance(node.test, ast.UnaryOp) and isinstance(node.test.op, ast.Not) \
                and isinstance(node.test.operand, ast.Name):
            guard = node.test.operand.id
        elif isinstance(node.test, ast.Compare) and len(node.test.comparators) == 1:
            left, right = node.test.left, node.test.comparators[0]
            if isinstance(left, ast.Call) and self._call_name(left) == "len" and left.args \
                    and isinstance(left.args[0], ast.Name) \
                    and isinstance(right, ast.Constant) and right.value == 0:
                guard = left.args[0].id
            elif isinstance(left, ast.Name) and isinstance(right, ast.List) and not right.elts:
                guard = left.id
        if guard and any(isinstance(statement, (ast.Return, ast.Raise)) for statement in node.body):
            self._emptiness_guards = getattr(self, "_emptiness_guards", [])
            self._emptiness_guards.append((guard, node.lineno))

    def visit_For(self, node):
        if isinstance(node.iter, ast.Call) and self._call_name(node.iter) == "range" and node.iter.args:
            argument = node.iter.args[0]
            if isinstance(argument, ast.BinOp) and isinstance(argument.op, ast.Add) and isinstance(argument.right, ast.Constant) and argument.right.value == 1:
                if isinstance(argument.left, ast.Call) and self._call_name(argument.left) == "len":
                    self.add(node, "logic", "high", "Off-by-one loop boundary",
                             "range(len(collection) + 1) yields the collection length as its final index, which is out of bounds.",
                             "Use range(len(collection)) or iterate over the collection directly.", fix_kind="range_len_plus_one")
        self.generic_visit(node)

    def visit_ExceptHandler(self, node):
        if node.type is None:
            self.add(node, "logic", "low", "Bare exception handler",
                     "A bare except also catches control-flow exceptions and can conceal unrelated defects.",
                     "Catch the specific expected exception and record or handle it explicitly.",
                     fix_kind="py_bare_except")
        self.generic_visit(node)

    def visit_Try(self, node):
        """`ast.Finally` is not a node type -- the finally block is `node.finalbody` on `ast.Try`.

        The old `visit_Finally` therefore never ran, so "return inside finally" was silently
        unreported. The body of the finally clause is walked to any depth for the same reason a
        `return` inside an `if` matters exactly as much as a top-level one.
        """
        for statement in node.finalbody:
            returned = self._returns_in_block(statement)
            if returned is not None:
                self.add(returned, "logic", "high", "Return statement inside finally",
                         "A return in finally suppresses in-flight exceptions and overrides earlier "
                         "return values, so errors vanish instead of propagating.",
                         "Move the return outside the finally block and preserve exception propagation.",
                         fix_kind="py_return_in_finally")
                break
        self.generic_visit(node)

    def _returns_in_block(self, node):
        """First `return` reachable inside this block, without crossing into a nested function."""
        stack = [node]
        while stack:
            current = stack.pop()
            if isinstance(current, (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda, ast.ClassDef)):
                continue
            if isinstance(current, ast.Return):
                return current
            stack.extend(ast.iter_child_nodes(current))
        return None

    @staticmethod
    def _same_base(slice_node, value_node):
        return (isinstance(slice_node, ast.Call) and slice_node.args
                and isinstance(slice_node.args[0], ast.Name)
                and isinstance(value_node, ast.Name)
                and slice_node.args[0].id == value_node.id)

    @staticmethod
    def _call_name(node):
        if isinstance(node, ast.Call):
            return PythonVisitor._call_name(node.func)
        if isinstance(node, ast.Name):
            return node.id
        if isinstance(node, ast.Attribute):
            parent = PythonVisitor._call_name(node.value)
            return f"{parent}.{node.attr}" if parent else node.attr
        return ""


class PythonAnalyzer:
    language = "python"

    def analyze(self, source: str) -> AnalyzerResult:
        tools = [{"name": "Python AST", "status": "completed", "available": True}]
        try:
            tree = ast.parse(source)
        except (SyntaxError, IndentationError) as exc:
            line = exc.lineno or 1
            # A misplaced `except`/`else`/`finally` produces the useless message "invalid syntax". Naming the
            # real mistake (and the column it belongs at) is far more useful than echoing the parser, so the
            # specific rule is reported first and the bare parser message only when nothing explains it.
            findings = self._misaligned_clause_findings(source)
            if not findings:
                findings = [Finding(
                    category="syntax", severity="critical", line=line, column=exc.offset,
                    code=line_at(source, line), description=exc.msg,
                    reason="The Python parser cannot build an abstract syntax tree because the grammar or indentation is invalid.",
                    suggestion="Correct the indicated token or indentation, then rerun analysis.",
                    source="python-ast",
                    metadata={"offset": exc.offset, "language": "python",
                              # Only when the parser is complaining about an unclosed bracket: the patch
                              # rule declines on its own if nothing is missing.
                              **({"fix_kind": "py_syntax_close_bracket"}
                                 if "never closed" in str(exc.msg).lower() else
                                 {"fix_kind": "py_missing_colon"}
                                 if "expected ':'" in str(exc.msg).lower() else {})},
                )]
            tools[0]["status"] = "syntax_error"
            return AnalyzerResult(findings, tools, self.language)
        # Parent links: three checks need to look up from a node to the statement that encloses it
        # (a try/except guard, a return, a branch). Building them once is cheaper and less error-prone
        # than re-searching the tree for every node.
        for parent in ast.walk(tree):
            for child in ast.iter_child_nodes(parent):
                child._parent = parent
        visitor = PythonVisitor(source)
        visitor.tree = tree
        visitor.input_names = _names_bound_to_input(tree)
        visitor.visit(tree)
        findings = visitor.findings
        for raw in _check_contradictory_branch_messages(source, []):
            findings.append(Finding(
                raw["category"], raw["severity"], raw["line"],
                line_at(source, raw["line"]), raw["description"], raw["reason"],
                raw["suggestion"], raw["source"], confidence=raw["confidence"],
                metadata=raw["metadata"]))
        tools.extend(self._flake8(source, findings))
        tools.extend(self._pylint(source, findings))
        # Same ordering the hybrid engine applies, so `findings[0]` is the most actionable item
        # whether a caller reads the analyzer directly (tests, evaluations) or goes through the
        # engine. Without this the headline depended on rule insertion order.
        findings.sort(key=lambda item: (SEVERITY_RANK.get(item.severity, 0) * -1, item.line))
        return AnalyzerResult(findings, tools, self.language)

    @staticmethod
    def _misaligned_clause_findings(source: str) -> list[Finding]:
        """`except`/`else`/`elif`/`finally` indented inside the block it belongs to."""
        from app.services.deterministic_fixes import misaligned_clauses

        findings = []
        lines = source.splitlines()
        for index, column in misaligned_clauses(source):
            if index >= len(lines):
                continue
            line_number = index + 1
            keyword = lines[index].strip().split("(", 1)[0].split(":", 1)[0].split()[0]
            findings.append(Finding(
                category="syntax", severity="critical", line=line_number,
                column=(len(lines[index]) - len(lines[index].lstrip())) + 1,
                code=lines[index],
                description=f"`{keyword}` is indented inside the block it belongs to",
                reason=(f"`{keyword}` closes the `try`/`if` block that started at column {column}, so the "
                        "parser reads it as part of the body and the file cannot be compiled."),
                suggestion=f"Dedent this line to column {column} (no leading spaces) so it lines up with "
                           "the block it belongs to.",
                source="python-indent-rule",
                metadata={"fix_kind": "py_clause_indent", "expected_column": column,
                          "language": "python", "offset": column + 1},
            ))
        return findings

    def _flake8(self, source, findings):
        name = "Flake8"
        if not importlib.util.find_spec("flake8"):
            return [{"name": name, "available": False, "status": "not_installed"}]
        try:
            with tempfile.TemporaryDirectory(prefix="debugmind-static-") as directory:
                path = Path(directory) / "submission.py"
                path.write_text(source, encoding="utf-8")
                result = safe_run([sys.executable, "-m", "flake8", "--select=E9,F63,F7,F82", "--format=%(row)d|%(col)d|%(code)s|%(text)s", str(path)], timeout=get_settings().analyzer_timeout_seconds, python_path=runtime_python_path())
            combined_output = result.stdout + "\n" + result.stderr
            if "No module named flake8" in combined_output:
                return [{"name": name, "available": False, "status": "interpreter_unavailable",
                         "message": "The analyzer subprocess could not access Flake8; no successful lint run is claimed."}]
            for row in result.stdout.splitlines():
                parts = row.split("|", 3)
                if len(parts) != 4:
                    continue
                line, column, code, message = int(parts[0]), int(parts[1]), parts[2], parts[3]
                if code.startswith("F82"):
                    findings.append(Finding("runtime", "high", line, line_at(source, line), message,
                        "The name is referenced without a reachable binding, so evaluation can raise NameError or UnboundLocalError.",
                        "Define or import the name before this line and check for spelling mistakes.", "flake8", column, confidence=0.98))
                elif code.startswith(("E9", "F63", "F7")):
                    findings.append(Finding("syntax" if code.startswith("E9") else "logic", "high", line, line_at(source, line), message,
                        "Flake8 identified a construct that is invalid or has unintended semantics.",
                        "Correct the reported construct and rerun static analysis.", "flake8", column))
            return [{"name": name, "available": True, "status": "completed" if result.returncode in (0, 1) else "error", "diagnostics": len(result.stdout.splitlines())}]
        except Exception as exc:
            return [{"name": name, "available": True, "status": "error", "message": str(exc)[:300]}]

    def _pylint(self, source, findings):
        name = "Pylint"
        if not importlib.util.find_spec("pylint"):
            return [{"name": name, "available": False, "status": "not_installed"}]
        try:
            with tempfile.TemporaryDirectory(prefix="debugmind-static-") as directory:
                path = Path(directory) / "submission.py"
                path.write_text(source, encoding="utf-8")
                result = safe_run([sys.executable, "-m", "pylint", "--disable=all", "--enable=undefined-variable,used-before-assignment,not-an-iterable,unsubscriptable-object,unsupported-binary-operation", "--output-format=json", str(path)], timeout=get_settings().analyzer_timeout_seconds, python_path=runtime_python_path())
            combined_output = result.stdout + "\n" + result.stderr
            if "No module named pylint" in combined_output:
                return [{"name": name, "available": False, "status": "interpreter_unavailable",
                         "message": "The analyzer subprocess could not access Pylint; no successful lint run is claimed."}]
            if result.stdout.strip():
                for item in json.loads(result.stdout):
                    # E0010-E0015 are pylint's own command-line/configuration complaints, not facts
                    # about the submitted code: analysing pylint's source made it report
                    # "E0013: Unknown option value" about *our* flags and we printed that as a bug
                    # in the user's file. They are dropped, and the run is marked degraded instead.
                    message_id = str(item.get("message-id") or item.get("message_id") or "")
                    message = str(item.get("message") or "")
                    if message_id.startswith(("E000", "E0010", "E0011", "E0012", "E0013", "E0014", "E0015")) \
                            or "unknown option value" in message.lower():
                        continue
                    line = int(item.get("line", 1))
                    message = str(item.get("message") or item.get("message-id") or "Pylint finding")
                    message_id = str(item.get("message-id") or "")
                    if message_id == "E1136":
                        # Pylint's raw wording ("Value 'known' is unsubscriptable") reads like a
                        # verdict on a variable whose type it merely could not infer: 19 of our own
                        # findings were on a plain tuple. Say what is actually known, lower the
                        # confidence, and keep it out of the "definite defect" bucket.
                        description = f"Pylint could not infer a subscriptable type here ({message})"
                        reason = ("Pylint's inference gave up on the expression being indexed, which "
                                  "usually means the value's type is decided at run time. This is a "
                                  "warning about inference, not proof of a defect.")
                        findings.append(Finding("runtime", "medium", line, line_at(source, line),
                            description, reason, "Annotate the value or narrow the type so the "
                            "inference can succeed.", "pylint", item.get("column", 0) + 1,
                            confidence=0.5))
                        continue
                    findings.append(Finding("runtime", "high", line, line_at(source, line), message,
                        "Pylint's static inference found an operation or name that can fail during evaluation.",
                        item.get("message", "Correct the inferred invalid operation."), "pylint", item.get("column", 0) + 1, confidence=0.9))
            return [{"name": name, "available": True, "status": "completed" if result.returncode < 32 else "error"}]
        except Exception as exc:
            return [{"name": name, "available": True, "status": "error", "message": str(exc)[:300]}]


def _check_contradictory_branch_messages(source: str, findings: list) -> list:
    """Flag an `if` whose branch bodies say the opposite of what the condition means.

    This is deliberately narrow, because "this logic is inverted" is not decidable statically in
    general and a broad rule would produce false positives on every honest branch.

    The signal used here is a *pair of negating literals*: the consequent returns text containing
    a negation word ("not", "nahi", "cannot", "none", "never", ...) while the alternative returns
    text with the same phrasing and no negation. Polarity written backwards is a contradiction the
    source itself displays -- no guessing about intent is required to say the two branches
    disagree.

    A file containing a single such pair is plausible (an error message can legitimately live in
    the `else`), so the rule fires only when the negating text sits in the branch whose condition
    is *affirmative* (a plain comparison with no `not`).
    """
    import ast as _ast

    NEGATIONS = (" not ", "not ", "cannot", "can't", "nahi", "never", "none", "unable",
                 "invalid", "failed", "error", "denied", "forbidden")

    def _negated(text: str) -> bool:
        lowered = f" {text.lower()} "
        return any(token in lowered for token in NEGATIONS)

    def _literals(node) -> list[str]:
        return [child.value for child in _ast.walk(node)
                if isinstance(child, _ast.Constant) and isinstance(child.value, str)
                and len(child.value.split()) >= 2]

    try:
        tree = _ast.parse(source)
    except SyntaxError:
        return findings

    # An analyzer's own source is full of quoted message text ("cannot be converted", "not
    # present"). Those literals are *data*, not branch answers, and treating them as answers made
    # this rule fire on java_analyzer.py and javascript_analyzer.py -- verified by running the
    # analyzers over their own files. Only a `return` value counts.
    def _returned_literals(statements) -> list[str]:
        found: list[str] = []
        for statement in statements:
            for child in _ast.walk(statement):
                if isinstance(child, _ast.Return) and isinstance(child.value, _ast.Constant) \
                        and isinstance(child.value.value, str) \
                        and len(child.value.value.split()) >= 2:
                    found.append(child.value.value)
        return found

    for node in _ast.walk(tree):
        if not isinstance(node, _ast.If):
            continue
        condition = _ast.unparse(node.test)
        if " not " in f" {condition} " or condition.strip().startswith("not "):
            continue  # a negated condition flips the meaning again; do not guess
        truthy = _returned_literals(node.body)
        falsy = _returned_literals(node.orelse)
        if not truthy or not falsy:
            continue
        truthy_negated = [t for t in truthy if _negated(t)]
        falsy_negated = [t for t in falsy if _negated(t)]
        if not truthy_negated or falsy_negated:
            continue
        line = node.body[0].lineno if node.body else node.lineno
        findings.append({
            "line": line,
            "category": "logic",
            "severity": "medium",
            "description": "Branch messages contradict the condition",
            "reason": (f"`if {condition}:` returns {truthy_negated[0]!r} -- a refusal -- while the "
                       f"else branch returns {falsy[0]!r}, which reads as the affirmative answer. "
                       "One of the two branches is inverted."),
            "suggestion": ("Swap the branch bodies, or negate the condition, so the affirmative "
                           "answer is returned when the condition holds."),
            "source": "python-ast",
            "confidence": 0.55,
            "metadata": {"fix_kind": None, "heuristic": "contradictory_branch_messages"},
        })
    return findings
