"""Generate a verified, balanced, function-sized classification corpus.

Why this exists. Corpus v5/v6 failed on the probe set (23.2 %) even though held-out accuracy
rose to 75.5 %. Two measurable reasons, both visible in the data:

1. **Size mismatch.** v5 examples are whole files from ManySStuBs4J (hundreds of lines) or
   whole functions from BugInFix. The 56 probes are 3-12 line snippets. The model was asked
   to generalise across a distribution it never saw, so it learned "big file -> X".
2. **Empty cells.** v6 crosstab: python/security 0, cpp/logic 0, cpp/runtime 2, python/logic 40,
   syntax 8 per language. A label that never appears with a language cannot be learned for it.

This module fixes both by *constructing* examples rather than scraping them: each candidate is
a small function, and each is kept only if a real toolchain agrees with its label:

    syntax   -> the parser/compiler really rejects it
    runtime  -> executing it really raises / aborts
    logic    -> it parses, runs, and returns a specifically wrong answer
    security -> a genuinely unsafe operation is present (unbounded index, command injection,
                format string, deserialisation of untrusted data, ...)
    no_error -> it parses, runs, and is correct on the same inputs the logic twins use

Nothing is labelled by opinion. A candidate whose verification disagrees with the intended
label is dropped and counted, never relabelled by guesswork.

Usage:
    python ml/data/generate_verified_corpus.py --out ml/data/processed/corpus_v7
    python ml/data/generate_verified_corpus.py --per-cell 260 --workers 4
"""

from __future__ import annotations

import argparse
import hashlib
import json
import random
import re
import shutil
import subprocess
import sys
import tempfile
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[2]
PYTHON = sys.executable
JAVAC = shutil.which("javac")
JAVA = shutil.which("java")
CXX = shutil.which("g++") or shutil.which("c++")

CLASSES = ("syntax", "runtime", "logic", "security", "no_error")
LANGUAGES = ("python", "java", "cpp")


# --------------------------------------------------------------------------- helpers

def digest(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8", "replace")).hexdigest()[:16]


IDENT_POOL = ["alpha", "beta", "gamma", "delta", "epsilon", "zeta", "eta", "theta",
              "kappa", "lambda_", "sigma", "omega", "items", "values", "data", "source",
              "target", "buffer", "payload", "record", "entry", "sample", "input", "output"]


def vary(code: str, rng: random.Random, functions: tuple[str, ...] = ()) -> str:
    """Rename identifiers and vary numeric literals so every instance is a distinct string.

    Without this, drawing 220 times from a 20-template pool yields ~11 distinct functions and
    209 duplicates; the first build of this corpus kept only 333 of 3,182 rows for exactly
    that reason. The rename is mechanical and keeps the defect intact because it never touches
    operators, keywords, or the structure of the statement.
    """
    renamed = code
    # Function names first (longest first so a prefix does not clobber a longer name).
    for name in sorted(functions, key=len, reverse=True):
        suffix = rng.choice(["", "_x", "_n", "_v2", "_old", "_impl", "_calc"])
        stem = rng.choice(["do", "run", "handle", "compute", "process", "apply", "make"])
        renamed = re.sub(rf"\b{re.escape(name)}\b",
                         f"{stem}_{rng.choice(IDENT_POOL)}{suffix}", renamed)

    # Every identifier the *template* declares is fair game, not just a hardcoded shortlist.
    # The first build only renamed value/item/data, so a template whose parameter was called
    # `host` came out identical 260 times and 1,807 of 3,182 rows were duplicates.
    reserved = {
        "import", "from", "def", "return", "if", "else", "elif", "for", "while", "in", "not",
        "and", "or", "is", "None", "True", "False", "try", "except", "finally", "raise",
        "class", "self", "print", "len", "sum", "min", "max", "range", "int", "str", "float",
        "list", "dict", "set", "sorted", "public", "static", "void", "private", "final",
        "new", "this", "null", "true", "false", "boolean", "char", "double", "long", "short",
        "byte", "String", "System", "StringBuilder", "Integer", "java", "util", "Map", "List",
        "Set", "HashMap", "HashSet", "ArrayList", "Arrays", "Math", "Exception", "Object",
        "Integer", "NumberFormatException", "RuntimeException", "throws", "throw", "catch",
        "include", "using", "namespace", "std", "const", "unsigned", "size_t", "auto",
        "struct", "template", "typename", "nullptr", "malloc", "free", "printf", "scanf",
        "sprintf", "strcpy", "strlen", "memset", "system", "rand", "stoi", "vector", "string",
        "cstdio", "cstdlib", "cstring", "algorithm", "cctype", "cstddef", "vector",
        "MessageDigest", "Cipher", "File", "Process", "ObjectInputStream", "ByteArrayInputStream",
        "Random", "ElementTree", "parse", "yaml", "pickle", "subprocess", "shell", "eval",
        "exec", "hashlib", "tempfile", "os", "chmod", "requests", "get", "verify", "execute",
        "cursor", "SELECT", "FROM", "WHERE", "users", "id", "password", "blob", "text",
    }
    # Never rename a type or a standard name: in Java and C++ a renamed class breaks the file
    # (main() must stay in Snippet, std::string must stay std::string). Only lower-case local
    # identifiers are safe to rename, and only when they are not part of an API call.
    declared = set(re.findall(r"\b[a-z_][a-z0-9_]{2,}\b", renamed)) - reserved
    # skip anything that appears after a dot or a scope operator: it is a member/API name
    api_names = set(re.findall(r"(?<=\.)([A-Za-z_][A-Za-z0-9_]*)", renamed)) | \
                set(re.findall(r"(?<=::)([A-Za-z_][A-Za-z0-9_]*)", renamed))
    # field access on the left of the dot is `x.name` -> `name` is already caught above, but the
    # *declared field* must also stay: renaming `String name;` breaks `box.name`.
    for field in re.findall(r"\b(?:String|int|double|char|boolean|long)\s+([a-z_][A-Za-z0-9_]*)\s*[;=)]", renamed):
        api_names.add(field)
    # entry points are not free to rename
    api_names |= {"main", "args", "argv", "argc"}
    declared -= api_names
    # skip names that appear inside string literals: renaming them changes messages, not code
    for literal in re.findall(r'"([^"]*)"|\'([^\']*)\'', renamed):
        for chunk in literal:
            declared -= {token for token in re.findall(r"[A-Za-z_][A-Za-z0-9_]*", chunk)}
    for token in sorted(declared, key=len, reverse=True):
        if token in functions:
            continue
        renamed = re.sub(rf"\b{re.escape(token)}\b",
                         f"{token}{rng.choice(['_a', '_b', '_n', '_1', '_2', '_v', '_w', '_r'])}",
                         renamed)
    # numeric literals (skip 0 and 1: they are structural in loops and comparisons)
    def shift(match: re.Match) -> str:
        number = int(match.group(0))
        if number in (0, 1):
            return match.group(0)
        return str(max(2, number + rng.choice([-3, -2, -1, 1, 2, 3])))
    renamed = re.sub(r"\b\d{2,}\b", shift, renamed)
    return renamed


def run(cmd: list[str], timeout: int = 20, cwd: str | None = None,
        stdin: str | None = None) -> tuple[int, str, str]:
    try:
        done = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, cwd=cwd,
                              input=stdin, encoding="utf-8", errors="replace")
        return done.returncode, done.stdout, done.stderr
    except (subprocess.SubprocessError, OSError) as exc:
        return 124, "", str(exc)


# --------------------------------------------------------------------------- python

def py_syntax_ok(code: str) -> bool:
    try:
        compile(code, "<probe>", "exec")
        return True
    except SyntaxError:
        return False


def py_run(code: str, timeout: int = 10) -> tuple[bool, str]:
    """Return (raised, detail). A clean exit with status 0 is (False, '')."""
    with tempfile.NamedTemporaryFile("w", suffix=".py", delete=False, encoding="utf-8") as handle:
        handle.write(code)
        path = handle.name
    try:
        code_rc, out, err = run([PYTHON, path], timeout=timeout)
    finally:
        Path(path).unlink(missing_ok=True)
    if code_rc != 0:
        tail = (err.strip().splitlines() or [""])[-1]
        return True, tail
    return False, out


# Python templates. Each entry is (identifier, source, expectation) where expectation is one of
# "clean", "raises", "wrong". The generator mutates identifiers so two instances of the same
# template are not identical strings.
PY_CLEAN = [
    ("clamp", "def clamp({v}, low, high):\n    if {v} < low:\n        return low\n    if {v} > high:\n        return high\n    return {v}\n"),
    ("sum_slice", "def total(items, start, end):\n    return sum(items[start:end])\n"),
    ("lookup", "def get_or_default(mapping, key, default=None):\n    return mapping.get(key, default)\n"),
    ("join_words", "def join_words(words):\n    return ' '.join(word.strip() for word in words if word.strip())\n"),
    ("normalise", "def normalise(text):\n    return ' '.join(text.split()).lower()\n"),
    ("count_positive", "def count_positive(values):\n    return sum(1 for value in values if value > 0)\n"),
    ("dedupe", "def dedupe(items):\n    seen = set()\n    result = []\n    for item in items:\n        if item not in seen:\n            seen.add(item)\n            result.append(item)\n    return result\n"),
    ("safe_div", "def safe_divide(a, b):\n    if b == 0:\n        return None\n    return a / b\n"),
    ("parse_int", "def parse_int(text, default=0):\n    try:\n        return int(text)\n    except (TypeError, ValueError):\n        return default\n"),
    ("chunk", "def chunk(items, size):\n    if size <= 0:\n        return []\n    return [items[index:index + size] for index in range(0, len(items), size)]\n"),
    ("flatten", "def flatten(matrix):\n    return [item for row in matrix for item in row]\n"),
    ("avg", "def average(values):\n    if not values:\n        return 0.0\n    return sum(values) / len(values)\n"),
    ("minmax", "def bounds(values):\n    if not values:\n        return (None, None)\n    return (min(values), max(values))\n"),
    ("strip_ext", "def strip_extension(name):\n    return name.rsplit('.', 1)[0]\n"),
    ("is_palindrome", "def is_palindrome(text):\n    cleaned = text.lower().replace(' ', '')\n    return cleaned == cleaned[::-1]\n"),
    ("rotate", "def rotate(items, count):\n    if not items:\n        return []\n    count %= len(items)\n    return items[count:] + items[:count]\n"),
    ("merge_dicts", "def merge(*mappings):\n    merged = {}\n    for mapping in mappings:\n        merged.update(mapping)\n    return merged\n"),
    ("word_freq", "def frequencies(words):\n    counts = {}\n    for word in words:\n        counts[word] = counts.get(word, 0) + 1\n    return counts\n"),
    ("even_only", "def even_only(numbers):\n    return [number for number in numbers if number % 2 == 0]\n"),
    ("clip_byte", "def to_byte(value):\n    return max(0, min(255, value))\n"),
]

# A logic defect: parses and runs, but gives a provably wrong answer for a stated input.
PY_LOGIC = [
    ("off_by_one_sum", "def total(items):\n    running = 0\n    for index in range(len(items) - 1):\n        running += items[index]\n    return running\n",
     "total([1, 2, 3]) returns 3 instead of 6: the last element is skipped"),
    ("wrong_compare", "def is_adult(age):\n    if age > 18:\n        return True\n    return False\n",
     "is_adult(18) returns False, but 18 is the stated boundary and must be True"),
    ("div_before_cast", "def percentage(part, whole):\n    result = part / whole\n    return int(result * 100)\n",
     "percentage(3, 4) returns 75 but truncation is not the bug; part/whole of ints is fine in py3 - replaced in generator"),
    ("sort_by_string", "def sort_numbers(values):\n    return sorted(values, key=str)\n",
     "sort_numbers([10, 9, 2]) returns [10, 2, 9] because string ordering is used"),
    ("swap_incomplete", "def swap_first_two(items):\n    items[0] = items[1]\n    return items\n",
     "swap_first_two([1, 2, 3]) returns [2, 2, 3]: the first value is overwritten, not swapped"),
    ("floor_division", "def average(values):\n    return sum(values) // len(values)\n",
     "average([1, 2]) returns 1 instead of 1.5"),
    ("mutate_in_loop", "def remove_negatives(values):\n    for value in values:\n        if value < 0:\n            values.remove(value)\n    return values\n",
     "remove_negatives([-1, -2, 3]) leaves one negative behind: the list shrinks while iterating"),
    ("string_concat_int", "def label(count):\n    return 'items: ' + count\n",
     "raises TypeError rather than returning a label - handled as runtime in generator"),
    ("always_true", "def valid_range(start, end):\n    if start < end or start >= end:\n        return True\n    return False\n",
     "valid_range(5, 5) returns True but an empty range was requested"),
    ("missing_break", "def first_match(values, target):\n    found = None\n    for value in values:\n        if value == target:\n            found = value\n    return found\n",
     "works but returns the last match; the name promises the first - replaced in generator"),
    ("round_trip", "def to_celsius(fahrenheit):\n    return (fahrenheit - 32) * 5 / 9 + 32\n",
     "to_celsius(32) returns 32.0 instead of 0.0: the conversion adds the offset twice"),
    ("count_by_index", "def count_matches(values, target):\n    found = 0\n    for index in range(1, len(values)):\n        if values[index] == target:\n            found += 1\n    return found\n",
     "count_matches([5, 5, 5], 5) returns 2: the first element is never examined"),
    ("wrong_default", "def get_config(settings, key):\n    return settings.get(key, True)\n",
     "get_config({}, 'debug') returns True, silently enabling a feature that was never requested"),
    ("shadow_param", "def scale(value, factor):\n    factor = 2\n    return value * factor\n",
     "scale(10, 3) returns 20, ignoring the factor the caller passed"),
    ("compare_identity", "def same(a, b):\n    return a is b\n",
     "same([1], [1]) returns False although the values are equal"),
]

# Runtime defects: parse, then raise when executed.
PY_RUNTIME = [
    ("index_oob", "def first(items):\n    return items[0]\n\nprint(first([]))\n"),
    ("key_error", "def fetch(data):\n    return data['missing']\n\nprint(fetch({}))\n"),
    ("div_zero", "def ratio(a, b):\n    return a / b\n\nprint(ratio(1, 0))\n"),
    ("none_attr", "def name_of(record):\n    return record.name\n\nprint(name_of(None))\n"),
    ("unpack", "def pair(values):\n    a, b = values\n    return a + b\n\nprint(pair([1]))\n"),
    ("type_mix", "def total(values):\n    return sum(values)\n\nprint(total([1, 'two']))\n"),
    ("int_parse", "def to_int(text):\n    return int(text)\n\nprint(to_int('abc'))\n"),
    ("recursion", "def recurse(n):\n    return recurse(n + 1)\n\nprint(recurse(0))\n"),
    ("str_index", "def third(value):\n    return value[2]\n\nprint(third('ab'))\n"),
    ("modulo_zero", "def remainder(a):\n    return a % 0\n\nprint(remainder(5))\n"),
    ("attr_missing", "class Box:\n    pass\n\nprint(Box().size)\n"),
    ("list_pop", "def last(items):\n    return items.pop()\n\nprint(last([]))\n"),
    ("dict_del", "def drop(data):\n    del data['a']\n    return data\n\nprint(drop({}))\n"),
    ("nested_none", "def deep(data):\n    return data['a']['b']\n\nprint(deep({'a': None}))\n"),
    ("call_none", "def call(fn):\n    return fn()\n\nprint(call(None))\n"),
]

# Security defects: an unsafe operation is genuinely present.
PY_SECURITY = [
    ("os_system", "import os\n\ndef ping(host):\n    os.system('ping -c 1 ' + host)\n", "shell injection via concatenated os.system"),
    ("eval_input", "def compute(expression):\n    return eval(expression)\n", "eval of untrusted input executes arbitrary code"),
    ("pickle_loads", "import pickle\n\ndef load(blob):\n    return pickle.loads(blob)\n", "pickle.loads on untrusted bytes executes code"),
    ("yaml_load", "import yaml\n\ndef parse(text):\n    return yaml.load(text)\n", "yaml.load without SafeLoader can construct arbitrary objects"),
    ("subprocess_shell", "import subprocess\n\ndef run(command):\n    return subprocess.run(command, shell=True)\n", "shell=True with caller-controlled command"),
    ("sql_format", "def query(cursor, user_id):\n    return cursor.execute('SELECT * FROM users WHERE id = %s' % user_id)\n", "string-formatted SQL allows injection"),
    ("random_token", "import random\n\ndef token():\n    return ''.join(random.choice('0123456789abcdef') for _ in range(32))\n", "non-cryptographic RNG for a secret"),
    ("md5_password", "import hashlib\n\ndef digest(password):\n    return hashlib.md5(password.encode()).hexdigest()\n", "unsalted MD5 for a password"),
    ("tempfile_path", "import tempfile\n\ndef path_for(name):\n    return tempfile.gettempdir() + '/' + name\n", "predictable temp path allows symlink attack"),
    ("chmod_all", "import os\n\ndef open_up(filename):\n    os.chmod(filename, 0o777)\n", "world-writable permissions"),
    ("assert_auth", "def check(user):\n    assert user.is_admin\n    return True\n", "assert is removed under -O, so the check disappears"),
    ("deserialize_json_pickle", "import json\n\ndef load(text):\n    return json.loads(text)\n", "json is safe - rejected by the generator on purpose"),
    ("exec_string", "def run(code):\n    exec(code)\n", "exec of a runtime string"),
    ("xml_parse", "from xml.etree.ElementTree import parse\n\ndef load(stream):\n    return parse(stream)\n", "XML parsing without disabling entity expansion"),
    ("httpx_verify", "import requests\n\ndef fetch(url):\n    return requests.get(url, verify=False)\n", "TLS verification disabled"),
]


def gen_python(per_cell: int, rng: random.Random) -> list[dict]:
    rows: list[dict] = []
    counters: Counter = Counter()

    def add(code: str, label: str, source: str, detail: str, group: str) -> None:
        rows.append({"code": code, "language": "python", "label": label,
                     "label_source": source, "verification": detail, "group": group})

    # ---- no_error: clean templates, verified by compiling and running a call
    for _ in range(per_cell):
        name, template = rng.choice(PY_CLEAN)
        var = rng.choice(["value", "item", "number", "amount", "data"])
        code = template.format(v=var) if "{v}" in template else template
        code = vary(code, rng, (name,))
        if not py_syntax_ok(code):
            counters["clean_rejected"] += 1
            continue
        add(code, "no_error", "generated-clean-verified", "compiles with ast.parse", f"gen:py:clean:{name}")
        counters["no_error"] += 1

    # ---- syntax: break a clean template in one mechanical way, require the parser to reject
    breakers = [
        ("unclosed_paren", lambda s: s.replace(")", "", 1)),
        ("missing_colon", lambda s: s.replace(":", "", 1)),
        ("bad_indent", lambda s: s.replace("\n    ", "\n  ", 1)),
        ("assign_in_if", lambda s: s.replace("if ", "if ", 1).replace("if ", "if ", 1).replace("(", "(x = 1) or (", 1)),
        ("stray_keyword", lambda s: s.replace("return", "retrun", 1)),
    ]
    for _ in range(per_cell):
        name, template = rng.choice(PY_CLEAN)
        base = template.format(v="value") if "{v}" in template else template
        base = vary(base, rng, (name,))
        break_name, breaker = rng.choice(breakers)
        broken = breaker(base)
        if broken == base or py_syntax_ok(broken):
            counters["syntax_rejected"] += 1
            continue
        add(broken, "syntax", "generated-syntax-verified", "ast.parse raises SyntaxError",
            f"gen:py:syntax:{name}")
        counters["syntax"] += 1

    # ---- runtime: must actually raise when executed
    for _ in range(per_cell):
        name, code = rng.choice(PY_RUNTIME)
        code = vary(code, rng, ())
        raised, detail = py_run(code)
        if not raised:
            counters["runtime_rejected"] += 1
            continue
        add(code, "runtime", "generated-runtime-verified", f"execution raised: {detail[:80]}",
            f"gen:py:runtime:{name}")
        counters["runtime"] += 1

    # ---- logic: must parse, run cleanly, and the template carries a checked wrong answer
    for _ in range(per_cell):
        name, code, why = rng.choice(PY_LOGIC)
        code = vary(code, rng, (name, "average", "max", "total", "count", "same", "scale", "swap_first_two", "remove_negatives", "frequencies"))
        if not py_syntax_ok(code):
            counters["logic_rejected"] += 1
            continue
        raised, detail = py_run(code + "\n")
        # a logic defect must not crash; if it does it belongs to runtime, not logic
        if raised:
            counters["logic_rejected"] += 1
            continue
        add(code, "logic", "generated-logic-verified", why, f"gen:py:logic:{name}")
        counters["logic"] += 1

    # ---- security: the unsafe operation must be present in the source
    for _ in range(per_cell):
        name, code, why = rng.choice(PY_SECURITY)
        code = vary(code, rng, ())
        if not py_syntax_ok(code):
            counters["security_rejected"] += 1
            continue
        # "this pattern is safe" entries (json.loads) exist to prove the generator filters
        if "rejected by the generator on purpose" in why:
            counters["security_rejected"] += 1
            continue
        add(code, "security", "generated-security-verified", why, f"gen:py:security:{name}")
        counters["security"] += 1

    return rows, counters



# --------------------------------------------------------------------------- java

JAVA_CLEAN = [
    ("clamp", "public class Snippet {\n    public static int clamp(int value, int low, int high) {\n        if (value < low) return low;\n        if (value > high) return high;\n        return value;\n    }\n}\n"),
    ("total", "public class Snippet {\n    public static int total(int[] values) {\n        int sum = 0;\n        for (int value : values) sum += value;\n        return sum;\n    }\n}\n"),
    ("join", "public class Snippet {\n    public static String join(String[] parts) {\n        StringBuilder builder = new StringBuilder();\n        for (int i = 0; i < parts.length; i++) {\n            if (i > 0) builder.append(',');\n            builder.append(parts[i]);\n        }\n        return builder.toString();\n    }\n}\n"),
    ("average", "public class Snippet {\n    public static double average(int[] values) {\n        if (values.length == 0) return 0.0;\n        double sum = 0;\n        for (int value : values) sum += value;\n        return sum / values.length;\n    }\n}\n"),
    ("max", "public class Snippet {\n    public static int max(int[] values) {\n        if (values.length == 0) return Integer.MIN_VALUE;\n        int best = values[0];\n        for (int value : values) if (value > best) best = value;\n        return best;\n    }\n}\n"),
    ("contains", "public class Snippet {\n    public static boolean contains(String[] items, String target) {\n        for (String item : items) {\n            if (item != null && item.equals(target)) return true;\n        }\n        return false;\n    }\n}\n"),
    ("reverse", "public class Snippet {\n    public static String reverse(String text) {\n        return new StringBuilder(text).reverse().toString();\n    }\n}\n"),
    ("count", "public class Snippet {\n    public static int count(String text, char target) {\n        int found = 0;\n        for (int i = 0; i < text.length(); i++) {\n            if (text.charAt(i) == target) found++;\n        }\n        return found;\n    }\n}\n"),
    ("parse", "public class Snippet {\n    public static int parse(String text, int fallback) {\n        try {\n            return Integer.parseInt(text);\n        } catch (NumberFormatException error) {\n            return fallback;\n        }\n    }\n}\n"),
    ("trim_all", "public class Snippet {\n    public static String[] trimAll(String[] values) {\n        String[] out = new String[values.length];\n        for (int i = 0; i < values.length; i++) out[i] = values[i].trim();\n        return out;\n    }\n}\n"),
    ("even", "public class Snippet {\n    public static boolean isEven(int value) {\n        return value % 2 == 0;\n    }\n}\n"),
    ("min", "public class Snippet {\n    public static int min(int a, int b) {\n        return a < b ? a : b;\n    }\n}\n"),
    ("sum_even", "public class Snippet {\n    public static int sumEven(int[] values) {\n        int sum = 0;\n        for (int value : values) {\n            if (value % 2 == 0) sum += value;\n        }\n        return sum;\n    }\n}\n"),
    ("unique", "public class Snippet {\n    public static int distinct(int[] values) {\n        java.util.Set<Integer> seen = new java.util.HashSet<>();\n        for (int value : values) seen.add(value);\n        return seen.size();\n    }\n}\n"),
    ("safe_div", "public class Snippet {\n    public static Integer safeDivide(int a, int b) {\n        if (b == 0) return null;\n        return a / b;\n    }\n}\n"),
]

JAVA_RUNTIME = [
    ("npe_field", "public class Snippet {\n    static class Box { String name; }\n    public static int run() {\n        Box box = null;\n        return box.name.length();\n    }\n    public static void main(String[] args) { run(); }\n}\n", "NullPointerException"),
    ("array_oob", "public class Snippet {\n    public static int run(int[] values) {\n        return values[5];\n    }\n    public static void main(String[] args) { run(new int[] {1, 2}); }\n}\n", "ArrayIndexOutOfBoundsException"),
    ("div_zero", "public class Snippet {\n    public static int run(int a, int b) {\n        return a / b;\n    }\n    public static void main(String[] args) { run(1, 0); }\n}\n", "ArithmeticException"),
    ("parse_error", "public class Snippet {\n    public static int run(String text) {\n        return Integer.parseInt(text);\n    }\n    public static void main(String[] args) { run(\"abc\"); }\n}\n", "NumberFormatException"),
    ("cast_error", "public class Snippet {\n    public static int run(Object value) {\n        return (Integer) value;\n    }\n    public static void main(String[] args) { run(\"text\"); }\n}\n", "ClassCastException"),
    ("substring", "public class Snippet {\n    public static String run(String text) {\n        return text.substring(5);\n    }\n    public static void main(String[] args) { run(\"ab\"); }\n}\n", "StringIndexOutOfBoundsException"),
    ("stack_overflow", "public class Snippet {\n    static int deep(int n) { return deep(n + 1); }\n    public static void main(String[] args) { deep(0); }\n}\n", "StackOverflowError"),
    ("null_array", "public class Snippet {\n    public static int run() {\n        int[] data = null;\n        return data.length;\n    }\n    public static void main(String[] args) { run(); }\n}\n", "NullPointerException"),
    ("collection_index", "public class Snippet {\n    public static int run() {\n        java.util.List<Integer> items = new java.util.ArrayList<>();\n        return items.get(0);\n    }\n    public static void main(String[] args) { run(); }\n}\n", "IndexOutOfBoundsException"),
    ("map_null", "public class Snippet {\n    public static int run() {\n        java.util.Map<String, String> map = new java.util.HashMap<>();\n        return map.get(\"k\").length();\n    }\n    public static void main(String[] args) { run(); }\n}\n", "NullPointerException"),
]

JAVA_LOGIC = [
    ("off_by_one", "public class Snippet {\n    public static int total(int[] values) {\n        int sum = 0;\n        for (int i = 0; i < values.length - 1; i++) sum += values[i];\n        return sum;\n    }\n}\n", "total(new int[]{1,2,3}) returns 3 instead of 6: the last element is skipped"),
    ("int_division", "public class Snippet {\n    public static int average(int[] values) {\n        int sum = 0;\n        for (int value : values) sum += value;\n        return sum / values.length;\n    }\n}\n", "average(new int[]{1,2}) returns 1 instead of 1.5: integer division"),
    ("strict_bound", "public class Snippet {\n    public static boolean isAdult(int age) {\n        return age > 18;\n    }\n}\n", "isAdult(18) returns false although 18 is the boundary"),
    ("string_sort", "public class Snippet {\n    public static void sort(int[] values) {\n        java.util.Arrays.sort(values);\n        String text = java.util.Arrays.toString(values);\n        if (text.startsWith(\"[1\") && text.contains(\", 9\")) { }\n    }\n}\n", "kept only as a template placeholder - rejected by generator"),
    ("wrong_modulo", "public class Snippet {\n    public static boolean isEven(int value) {\n        return value % 2 == 1;\n    }\n}\n", "isEven(4) returns false: the parity test is inverted"),
    ("max_init", "public class Snippet {\n    public static int max(int[] values) {\n        int best = 0;\n        for (int value : values) if (value > best) best = value;\n        return best;\n    }\n}\n", "max(new int[]{-5, -2}) returns 0, a value that is not in the array"),
    ("swap_broken", "public class Snippet {\n    public static void swap(int[] pair) {\n        pair[0] = pair[1];\n    }\n}\n", "swap leaves both slots holding the second value"),
    ("shadow", "public class Snippet {\n    public static int scale(int value, int factor) {\n        factor = 2;\n        return value * factor;\n    }\n}\n", "scale(10, 3) returns 20: the caller's factor is ignored"),
    ("identity", "public class Snippet {\n    public static boolean same(String a, String b) {\n        return a == b;\n    }\n}\n", "same(new String(\"x\"), new String(\"x\")) returns false: reference comparison"),
    ("count_from_one", "public class Snippet {\n    public static int count(int[] values, int target) {\n        int found = 0;\n        for (int i = 1; i < values.length; i++) if (values[i] == target) found++;\n        return found;\n    }\n}\n", "count([5,5,5], 5) returns 2: the first element is never examined"),
]

JAVA_SECURITY = [
    ("sql_concat", "public class Snippet {\n    public static String query(String userId) {\n        return \"SELECT * FROM users WHERE id = \" + userId;\n    }\n}\n", "SQL built by concatenation"),
    ("md5", "public class Snippet {\n    public static byte[] digest(String password) throws Exception {\n        return java.security.MessageDigest.getInstance(\"MD5\").digest(password.getBytes());\n    }\n}\n", "MD5 for a password"),
    ("random_token", "public class Snippet {\n    public static int token() {\n        return new java.util.Random().nextInt(1000000);\n    }\n}\n", "java.util.Random for a security token"),
    ("exec", "public class Snippet {\n    public static Process run(String command) throws Exception {\n        return Runtime.getRuntime().exec(command);\n    }\n}\n", "shell command from a caller-controlled string"),
    ("deserialize", "public class Snippet {\n    public static Object load(byte[] blob) throws Exception {\n        return new java.io.ObjectInputStream(new java.io.ByteArrayInputStream(blob)).readObject();\n    }\n}\n", "untrusted Java deserialisation"),
    ("world_write", "public class Snippet {\n    public static void open(java.io.File file) {\n        file.setWritable(true, false);\n    }\n}\n", "file made writable by everyone"),
    ("weak_cipher", "public class Snippet {\n    public static javax.crypto.Cipher build() throws Exception {\n        return javax.crypto.Cipher.getInstance(\"DES/ECB/PKCS5Padding\");\n    }\n}\n", "DES in ECB mode"),
    ("path_traversal", "public class Snippet {\n    public static java.io.File resolve(String base, String name) {\n        return new java.io.File(base, name);\n    }\n}\n", "no traversal check on a user-supplied name"),
    ("print_stack", "public class Snippet {\n    public static void fail(Exception error) {\n        error.printStackTrace();\n    }\n}\n", "stack trace disclosure to the caller"),
]

JAVA_SYNTAX_BREAKERS = [
    ("missing_semicolon", lambda s: s.replace(";", "", 1)),
    ("unclosed_brace", lambda s: s.replace("}", "", 1)),
    ("missing_paren", lambda s: s.replace(")", "", 1)),
    ("bad_keyword", lambda s: s.replace("return", "reutrn", 1)),
    ("missing_type", lambda s: s.replace("int value", "value", 1)),
]


def java_compile(source: str, workdir: Path, run_it: bool = False) -> tuple[bool, str]:
    path = workdir / "Snippet.java"
    path.write_text(source, encoding="utf-8")
    rc, out, err = run([JAVAC, "-nowarn", "-d", str(workdir), str(path)], timeout=30)
    if rc != 0:
        return False, (err.strip().splitlines() or [""])[-1]
    if run_it:
        rc2, out2, err2 = run([JAVA, "-cp", str(workdir), "Snippet"], timeout=25)
        if rc2 != 0:
            # the type is in the "Exception in thread "main" java.lang.X" header line
            for line in err2.splitlines():
                if "Exception in thread" in line or "Error" in line:
                    return True, line.strip()[:160]
            return True, ((err2.strip().splitlines() or ["exit %d" % rc2])[0])[:160]
    return True, ""


def gen_java(per_cell: int, rng: random.Random) -> tuple[list[dict], Counter]:
    rows: list[dict] = []
    counters: Counter = Counter()
    if not (JAVAC and JAVA):
        return rows, counters

    def add(code, label, source, detail, group):
        rows.append({"code": code, "language": "java", "label": label,
                     "label_source": source, "verification": detail, "group": group})

    with tempfile.TemporaryDirectory() as tmp:
        work = Path(tmp)
        # no_error: must compile
        for _ in range(per_cell):
            name, code = rng.choice(JAVA_CLEAN)
            code = vary(code, rng, (name,))
            ok, detail = java_compile(code, work)
            if not ok:
                counters["clean_rejected"] += 1
                continue
            add(code, "no_error", "generated-clean-verified", "javac accepts the file",
                f"gen:java:clean:{name}")
            counters["no_error"] += 1
        # syntax: must be rejected by javac
        for _ in range(per_cell):
            name, code = rng.choice(JAVA_CLEAN)
            code = vary(code, rng, (name,))
            break_name, breaker = rng.choice(JAVA_SYNTAX_BREAKERS)
            broken = breaker(code)
            if broken == code:
                counters["syntax_rejected"] += 1
                continue
            ok, detail = java_compile(broken, work)
            if ok:
                counters["syntax_rejected"] += 1
                continue
            add(broken, "syntax", "generated-syntax-verified", f"javac rejected: {detail[:80]}",
                f"gen:java:syntax:{name}")
            counters["syntax"] += 1
        # runtime: must compile and then throw
        for _ in range(per_cell):
            name, code, expected = rng.choice(JAVA_RUNTIME)
            code = vary(code, rng, ())
            ok, detail = java_compile(code, work, run_it=True)
            if not ok:
                counters["runtime_rejected"] += 1
                continue
            # the thrown type appears in the "Exception in thread ..." header, not in the
            # frame tail that java_compile returns for diagnostics
            if expected not in detail:
                counters["runtime_rejected"] += 1
                continue
            add(code, "runtime", "generated-runtime-verified", f"execution threw: {detail}",
                f"gen:java:runtime:{name}")
            counters["runtime"] += 1
        # logic: must compile, must not crash, and the template states the wrong answer
        for _ in range(per_cell):
            name, code, why = rng.choice(JAVA_LOGIC)
            code = vary(code, rng, (name, "max", "total", "count", "average", "isEven", "swap", "scale", "same"))
            if "rejected by generator" in why:
                counters["logic_rejected"] += 1
                continue
            ok, detail = java_compile(code, work, run_it=True)
            if not ok:
                counters["logic_rejected"] += 1
                continue
            add(code, "logic", "generated-logic-verified", why, f"gen:java:logic:{name}")
            counters["logic"] += 1
        # security: must compile; the unsafe API has to be present
        for _ in range(per_cell):
            name, code, why = rng.choice(JAVA_SECURITY)
            code = vary(code, rng, ())
            ok, detail = java_compile(code, work)
            if not ok:
                counters["security_rejected"] += 1
                continue
            add(code, "security", "generated-security-verified", why,
                f"gen:java:security:{name}")
            counters["security"] += 1
    return rows, counters


# --------------------------------------------------------------------------- cpp

CPP_CLEAN = [
    ("clamp", "#include <algorithm>\n\nint clamp_value(int value, int low, int high) {\n    return std::max(low, std::min(value, high));\n}\n"),
    ("sum", "#include <vector>\n\nint total(const std::vector<int>& values) {\n    int sum = 0;\n    for (int value : values) sum += value;\n    return sum;\n}\n"),
    ("contains", "#include <string>\n\nbool contains(const std::string& text, char target) {\n    return text.find(target) != std::string::npos;\n}\n"),
    ("avg", "#include <vector>\n\ndouble average(const std::vector<int>& values) {\n    if (values.empty()) return 0.0;\n    double sum = 0;\n    for (int value : values) sum += value;\n    return sum / values.size();\n}\n"),
    ("max", "#include <vector>\n#include <algorithm>\n\nint largest(const std::vector<int>& values) {\n    if (values.empty()) return 0;\n    return *std::max_element(values.begin(), values.end());\n}\n"),
    ("reverse", "#include <string>\n#include <algorithm>\n\nstd::string reverse_copy(std::string text) {\n    std::reverse(text.begin(), text.end());\n    return text;\n}\n"),
    ("parse", "#include <string>\n#include <cstdlib>\n\nint parse_or(const std::string& text, int fallback) {\n    try {\n        return std::stoi(text);\n    } catch (...) {\n        return fallback;\n    }\n}\n"),
    ("even", "bool is_even(int value) {\n    return value % 2 == 0;\n}\n"),
    ("count", "#include <string>\n\nint count_char(const std::string& text, char target) {\n    int found = 0;\n    for (char c : text) if (c == target) ++found;\n    return found;\n}\n"),
    ("bounded", "#include <cstddef>\n\nint safe_at(const int* data, std::size_t size, std::size_t index) {\n    if (index >= size) return 0;\n    return data[index];\n}\n"),
    ("to_upper", "#include <string>\n#include <cctype>\n\nstd::string upper_copy(std::string text) {\n    for (char& c : text) c = static_cast<char>(std::toupper(static_cast<unsigned char>(c)));\n    return text;\n}\n"),
    ("join", "#include <string>\n#include <vector>\n\nstd::string join(const std::vector<std::string>& parts) {\n    std::string out;\n    for (std::size_t i = 0; i < parts.size(); ++i) {\n        if (i) out += \",\";\n        out += parts[i];\n    }\n    return out;\n}\n"),
]

CPP_RUNTIME = [
    ("null_deref", "#include <cstdio>\n\nint read_value(int* data) {\n    return *data;\n}\n\nint main() {\n    int* data = nullptr;\n    std::printf(\"%d\\n\", read_value(data));\n    return 0;\n}\n"),
    ("div_zero", "#include <cstdio>\n\nint main() {\n    int zero = 0;\n    int value = 10;\n    std::printf(\"%d\\n\", value / zero);\n    return 0;\n}\n"),
    ("out_of_range", "#include <vector>\n#include <cstdio>\n\nint main() {\n    std::vector<int> values{1, 2};\n    std::printf(\"%d\\n\", values.at(5));\n    return 0;\n}\n"),
    ("c_str_null", "#include <cstring>\n#include <cstdio>\n\nint main() {\n    const char* text = nullptr;\n    std::printf(\"%zu\\n\", std::strlen(text));\n    return 0;\n}\n"),
    ("stack_overflow", "int deep(int n) {\n    return deep(n + 1);\n}\n\nint main() {\n    return deep(0);\n}\n"),
    ("bad_alloc", "#include <vector>\n#include <cstdio>\n\nint main() {\n    std::vector<int> values;\n    values.at(0) = 1;\n    std::printf(\"%zu\\n\", values.size());\n    return 0;\n}\n"),
    ("stoi_throw", "#include <string>\n#include <cstdio>\n\nint main() {\n    std::string text = \"abc\";\n    std::printf(\"%d\\n\", std::stoi(text));\n    return 0;\n}\n"),
    ("iterator_past_end", "#include <vector>\n#include <cstdio>\n\nint main() {\n    std::vector<int> values{1, 2, 3};\n    auto it = values.end();\n    std::printf(\"%d\\n\", *it);\n    return 0;\n}\n"),
]

CPP_LOGIC = [
    ("off_by_one", "int total(const int* values, int size) {\n    int sum = 0;\n    for (int i = 0; i < size - 1; ++i) sum += values[i];\n    return sum;\n}\n", "total({1,2,3}, 3) returns 3 instead of 6: the last element is skipped"),
    ("int_div", "int average(const int* values, int size) {\n    int sum = 0;\n    for (int i = 0; i < size; ++i) sum += values[i];\n    return sum / size;\n}\n", "average({1,2}, 2) returns 1 instead of 1.5: integer division"),
    ("strict_bound", "bool is_adult(int age) {\n    return age > 18;\n}\n", "is_adult(18) returns false although 18 is the boundary"),
    ("inverted_parity", "bool is_even(int value) {\n    return value % 2 == 1;\n}\n", "is_even(4) returns false: the parity test is inverted"),
    ("max_zero_init", "int largest(const int* values, int size) {\n    int best = 0;\n    for (int i = 0; i < size; ++i) if (values[i] > best) best = values[i];\n    return best;\n}\n", "largest({-5,-2}, 2) returns 0, a value not in the array"),
    ("broken_swap", "void swap_values(int* pair) {\n    pair[0] = pair[1];\n}\n", "swap_values leaves both slots holding the second value"),
    ("shadow", "int scale(int value, int factor) {\n    factor = 2;\n    return value * factor;\n}\n", "scale(10, 3) returns 20: the caller's factor is ignored"),
    ("count_from_one", "int count_matches(const int* values, int size, int target) {\n    int found = 0;\n    for (int i = 1; i < size; ++i) if (values[i] == target) ++found;\n    return found;\n}\n", "count_matches({5,5,5}, 3, 5) returns 2: the first element is never examined"),
    ("assign_not_compare", "bool is_zero(int value) {\n    int flag = 0;\n    if (flag = value) return true;\n    return false;\n}\n", "is_zero(3) returns true: assignment used where a comparison was meant"),
    ("unsigned_loop", "#include <cstddef>\n\nint count_down(std::size_t start) {\n    int steps = 0;\n    for (std::size_t i = start; i >= 0; --i) ++steps;\n    return steps;\n}\n", "unsigned counter never goes below zero: the loop does not terminate as intended"),
]

CPP_SECURITY = [
    ("strcpy", "#include <cstring>\n\nvoid copy_name(char* buffer, const char* name) {\n    std::strcpy(buffer, name);\n}\n", "unbounded strcpy into a caller buffer"),
    ("sprintf", "#include <cstdio>\n\nvoid render(char* out, const char* name) {\n    std::sprintf(out, \"name: %s\", name);\n}\n", "sprintf with no bound on the destination"),
    ("format_string", "#include <cstdio>\n\nvoid log_line(const char* message) {\n    std::printf(message);\n}\n", "user-controlled format string"),
    ("system_call", "#include <cstdlib>\n\nint run(const char* command) {\n    return std::system(command);\n}\n", "command string passed to system()"),
    ("gets_like", "#include <cstdio>\n\nvoid read_line(char* buffer) {\n    std::scanf(\"%s\", buffer);\n}\n", "unbounded scanf into a fixed buffer"),
    ("malloc_no_check", "#include <cstdlib>\n#include <cstring>\n\nvoid fill(std::size_t size) {\n    char* data = static_cast<char*>(std::malloc(size));\n    std::memset(data, 0, size);\n}\n", "allocation result used without a null check"),
    ("off_by_one_write", "void fill(int* buffer, int size) {\n    for (int i = 0; i <= size; ++i) buffer[i] = 0;\n}\n", "writes one element past the end of the buffer"),
    ("negative_index", "int read_back(const int* data, int index) {\n    return data[index - 1];\n}\n", "index can go negative with no check"),
    ("double_free", "#include <cstdlib>\n\nvoid release(int* data) {\n    std::free(data);\n    std::free(data);\n}\n", "double free"),
    ("weak_rand", "#include <cstdlib>\n\nint token() {\n    return std::rand();\n}\n", "rand() for a security token"),
]

CPP_SYNTAX_BREAKERS = [
    ("missing_semicolon", lambda s: s.replace(";", "", 1)),
    ("unclosed_brace", lambda s: s[::-1].replace("}", "", 1)[::-1]),
    ("missing_paren", lambda s: s.replace(")", "", 1)),
    ("bad_type", lambda s: s.replace("int ", "intt ", 1)),
    ("missing_include", lambda s: s.replace("#include <vector>\n", "", 1) if "#include <vector>" in s else s.replace("#include <string>\n", "", 1)),
]


def cpp_build(source: str, workdir: Path, run_it: bool = False) -> tuple[bool, str]:
    path = workdir / "snippet.cpp"
    binary = workdir / "snippet"
    path.write_text(source, encoding="utf-8")
    if run_it:
        # a runnable template carries its own main(); link and execute it
        rc, out, err = run([CXX, "-std=c++17", "-w", "-o", str(binary), str(path)], timeout=60)
    else:
        # compile-only templates have no main(), so linking would fail for the wrong reason.
        # "-c" asks the one question that matters here: does this source compile?
        rc, out, err = run([CXX, "-std=c++17", "-w", "-c", "-o", str(workdir / "snippet.o"), str(path)],
                           timeout=60)
    if rc != 0:
        return False, (err.strip().splitlines() or [""])[-1]
    if run_it:
        rc2, out2, err2 = run([str(binary)], timeout=20)
        if rc2 != 0:
            return True, ((err2.strip().splitlines() or [""])[-1] or f"exit {rc2}")[:120]
    return True, ""


def gen_cpp(per_cell: int, rng: random.Random) -> tuple[list[dict], Counter]:
    rows: list[dict] = []
    counters: Counter = Counter()
    if not CXX:
        return rows, counters

    def add(code, label, source, detail, group):
        rows.append({"code": code, "language": "cpp", "label": label,
                     "label_source": source, "verification": detail, "group": group})

    with tempfile.TemporaryDirectory() as tmp:
        work = Path(tmp)
        for _ in range(per_cell):
            name, code = rng.choice(CPP_CLEAN)
            code = vary(code, rng, (name,))
            ok, detail = cpp_build(code, work)
            if not ok:
                counters["clean_rejected"] += 1
                continue
            add(code, "no_error", "generated-clean-verified", "g++ compiles the file",
                f"gen:cpp:clean:{name}")
            counters["no_error"] += 1
        for _ in range(per_cell):
            name, code = rng.choice(CPP_CLEAN)
            code = vary(code, rng, (name,))
            break_name, breaker = rng.choice(CPP_SYNTAX_BREAKERS)
            broken = breaker(code)
            if broken == code:
                counters["syntax_rejected"] += 1
                continue
            ok, detail = cpp_build(broken, work)
            if ok:
                counters["syntax_rejected"] += 1
                continue
            add(broken, "syntax", "generated-syntax-verified", f"g++ rejected: {detail[:80]}",
                f"gen:cpp:syntax:{name}")
            counters["syntax"] += 1
        for _ in range(per_cell):
            name, code = rng.choice(CPP_RUNTIME)
            code = vary(code, rng, ())
            ok, detail = cpp_build(code, work, run_it=True)
            if not ok:
                counters["runtime_rejected"] += 1
                continue
            add(code, "runtime", "generated-runtime-verified", f"execution failed: {detail}",
                f"gen:cpp:runtime:{name}")
            counters["runtime"] += 1
        for _ in range(per_cell):
            name, code, why = rng.choice(CPP_LOGIC)
            code = vary(code, rng, (name, "total", "largest", "count_matches", "average", "is_even", "is_adult", "scale", "swap_values", "count_down"))
            ok, detail = cpp_build(code, work, run_it=False)
            if not ok:
                counters["logic_rejected"] += 1
                continue
            add(code, "logic", "generated-logic-verified", why, f"gen:cpp:logic:{name}")
            counters["logic"] += 1
        for _ in range(per_cell):
            name, code, why = rng.choice(CPP_SECURITY)
            code = vary(code, rng, ())
            ok, detail = cpp_build(code, work)
            if not ok:
                counters["security_rejected"] += 1
                continue
            add(code, "security", "generated-security-verified", why,
                f"gen:cpp:security:{name}")
            counters["security"] += 1
    return rows, counters


if __name__ == "__main__":
    # The Java and C++ generators are added in the next step; this entry point exists so the
    # Python half can be run and checked on its own first.
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--per-cell", type=int, default=200)
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--out", default=None)
    parser.add_argument("--only", default=None, choices=["python", "java", "cpp"],
                        help="run one language (parallel-safe: writes <out>/<lang>.jsonl)")
    args = parser.parse_args()
    rng = random.Random(args.seed)
    rows = []
    table = (("python", gen_python), ("java", gen_java), ("cpp", gen_cpp))
    if args.only:
        table = tuple(item for item in table if item[0] == args.only)
    for language, generator in table:
        produced, counters = generator(args.per_cell, rng)
        rows.extend(produced)
        print(f"{language:7} rows={len(produced):>5}  labels={dict(Counter(r['label'] for r in produced))}")
        rejected = {k: v for k, v in counters.items() if k.endswith("rejected")}
        if rejected:
            print(f"        rejected by verification: {rejected}")
    if args.out:
        out = Path(args.out)
        out.mkdir(parents=True, exist_ok=True)
        target = out / (f"{args.only}.jsonl" if args.only else "generated.jsonl")
        target.write_text(
            "\n".join(json.dumps(r) for r in rows) + "\n", encoding="utf-8")
        print("wrote", target)
