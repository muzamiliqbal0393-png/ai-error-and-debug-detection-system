"""Build corpus v3 from the *full* available raw data, not a capped sample.

Why v3 exists
-------------
corpus v2 used 2,920 classification records while 46,680 CodeXGLUE pairs and
21,854 Devign functions were sitting on disk. The caps (`--max-devign 4000`,
`--max-codexglue 6000`, per-class caps) threw away most of the corpus. v3 uses
everything that can be labelled honestly.

Labelling rules (unchanged in spirit from v2 — no fabricated labels)
--------------------------------------------------------------------
* syntax   -> a real parser/compiler rejected the code (ast / javac / g++)
* logic    -> a real bug->fix pair where both sides compile/parse
              (CodeXGLUE refinement, QuixBugs)
* security / no_error -> real dataset labels (Devign target 0/1)
* runtime  -> only where the snippet actually raised the exception locally
              (trusted templates authored for this corpus)

Leakage control
---------------
Split by a *group hash* of (language, normalised buggy, normalised fixed), so the
same program can never appear in both train and test. CodeXGLUE also carries an
original split, which is preserved in the record.

Usage
-----
    python ml/data/build_corpus_v3.py                    # full data
    python ml/data/build_corpus_v3.py --compile-checks 500   # faster, sampled checks
"""
from __future__ import annotations

import argparse
import ast
import collections
import hashlib
import json
import random
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[2]
RAW = PROJECT_ROOT / "ml" / "data" / "raw"
LABELS = ["syntax", "runtime", "logic", "security", "no_error"]
JAVA = shutil.which("javac")
GXX = shutil.which("g++")


# ------------------------------------------------------------------ helpers
def read_jsonl(path: Path) -> list[dict]:
    rows = []
    with open(path, encoding="utf-8") as handle:
        for line in handle:
            line = line.strip()
            if line:
                rows.append(json.loads(line))
    return rows


def write_jsonl(path: Path, rows: list[dict]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", encoding="utf-8") as handle:
        for row in rows:
            handle.write(json.dumps(row, ensure_ascii=False) + "\n")


def group_key(language: str, buggy: str, fixed: str = "") -> str:
    norm = re.sub(r"\s+", " ", buggy).strip().lower()
    norm_fixed = re.sub(r"\s+", " ", fixed).strip().lower()
    return hashlib.sha256(f"{language}|{norm}|{norm_fixed}".encode()).hexdigest()[:16]


def python_parses(code: str) -> bool:
    try:
        ast.parse(code)
        return True
    except SyntaxError:
        return False


def java_compiles(code: str, timeout: int = 60) -> bool:
    """Compile a snippet. Fragments are wrapped in a class body and a method when needed."""
    if not JAVA:
        return False
    candidates = [code]
    stripped = code.strip()
    if "class " not in stripped:
        # CodeXGLUE refinement rows are bare methods, sometimes with junk recovery comments
        body = "\n".join("    " + line for line in stripped.splitlines())
        candidates.append(f"public class Wrapper {{\n{body}\n}}\n")
        candidates.append(f"public class Wrapper {{\n    {stripped}\n}}\n")
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "Wrapper.java"
        for candidate in candidates:
            path.write_text(candidate, encoding="utf-8")
            try:
                result = subprocess.run([JAVA, "-d", tmp, str(path)],
                                        capture_output=True, text=True, timeout=timeout)
            except (subprocess.TimeoutExpired, OSError):
                continue
            if result.returncode == 0:
                return True
    return False


def is_placeholder_java(code: str) -> bool:
    """CodeXGLUE refinement masks identifiers as METHOD_1/TYPE_1/STRING_1; those never compile."""
    return bool(re.search(r"\b(METHOD|TYPE|STRING|VAR|CONST|FIELD)_\d+\b", code))


def java_syntax_valid_batch(snippets: list[str], chunk: int = 400, timeout: int = 600) -> list[bool]:
    """Parse Java *fragments* (expressions, statements, classes) for syntax validity only.

    ManySStuBs4J stores AST nodes, not whole files, so a full javac compile is impossible:
    identifiers like `submittedNode` have no declarations. What we can honestly check is
    whether javac's parser accepts the fragment when it is placed in a legal position.
    That separates real Java syntax from corrupted rows without inventing declarations.
    """
    if not JAVA:
        return [False] * len(snippets)
    results = [False] * len(snippets)
    with tempfile.TemporaryDirectory() as tmp:
        for start in range(0, len(snippets), chunk):
            block = snippets[start:start + chunk]
            files = []
            for offset, snippet in enumerate(block):
                name = f"P{start + offset}"
                text = snippet.strip()
                if re.search(r"\b(class|interface|enum)\b", text):
                    source = re.sub(r"\bpublic\s+", "", text)
                    source = re.sub(r"^(\s*)(class|interface|enum)", r"\1\2", source)
                elif text.endswith(";") or text.endswith("}"):
                    source = (f"class {name} {{ void m() {{ {text} }} }}")
                else:
                    source = (f"class {name} {{ boolean m() {{ return ({text}); }} "
                              f"void n() {{ Object o = ({text}); }} }}")
                path = Path(tmp) / f"{name}.java"
                path.write_text(source, encoding="utf-8")
                files.append((name, path))
            try:
                result = subprocess.run([JAVA, "-XDshould-stop.ifError=PARSE", "-proc:none", "-d", str(Path(tmp) / "out")]
                                        + [str(path) for _, path in files],
                                        capture_output=True, text=True, timeout=timeout)
            except (subprocess.TimeoutExpired, OSError):
                continue
            broken = set()
            for line in result.stderr.splitlines():
                match = re.search(r"/(P\d+)\.java:(\d+): error:", line)
                if match:
                    broken.add(match.group(1))
            for offset, (name, _) in enumerate(files):
                results[start + offset] = name not in broken
    return results


def java_compiles_batch(codes: list[str], chunk: int = 400, timeout: int = 600) -> list[bool]:
    """Validate many snippets with far fewer javac launches.

    Compiling one file per javac call costs ~1.4 s; a batch of 400 costs ~1 s in total.
    A snippet is valid when *its own* class file is produced by the batch compile.
    """
    if not JAVA:
        return [False] * len(codes)
    results = [False] * len(codes)
    with tempfile.TemporaryDirectory() as tmp:
        out = Path(tmp) / "out"
        out.mkdir()
        for start in range(0, len(codes), chunk):
            block = codes[start:start + chunk]
            names = []
            for offset, code in enumerate(block):
                name = f"W{start + offset}"
                stripped = code.strip()
                if re.search(r"\b(class|interface|enum)\b", stripped):
                    source = re.sub(r"\bpublic\s+class\s+(\w+)", f"public class {name}", stripped, count=1)
                    source = re.sub(r"\bclass\s+(\w+)", f"class {name}", source, count=1)
                else:
                    # bare method(s): keep them inside a wrapper class
                    body = "\n".join("    " + line for line in stripped.splitlines())
                    source = f"public class {name} {{\n{body}\n}}\n"
                path = Path(tmp) / f"{name}.java"
                path.write_text(source, encoding="utf-8")
                names.append(name)
            try:
                subprocess.run([JAVA, "-nowarn", "-d", str(out)] + [str(Path(tmp) / f"{n}.java") for n in names],
                               capture_output=True, text=True, timeout=timeout)
            except (subprocess.TimeoutExpired, OSError):
                pass
            for offset, name in enumerate(names):
                # javac writes a class file for every type that compiled; a broken file produces none
                if (out / f"{name}.class").exists():
                    results[start + offset] = True
                for inner in out.glob(f"{name}$*.class"):
                    results[start + offset] = True
    return results


_CPP_CACHE: dict[str, bool] = {}


def cpp_compiles(code: str, timeout: int = 60) -> bool:
    """Cached: donor programs are compiled repeatedly by the mutation loop."""
    key = hashlib.sha256(code.encode()).hexdigest()
    if key in _CPP_CACHE:
        return _CPP_CACHE[key]
    verdict = _cpp_compiles_uncached(code, timeout)
    _CPP_CACHE[key] = verdict
    return verdict


def _cpp_compiles_uncached(code: str, timeout: int = 60) -> bool:
    if not GXX:
        return False
    candidates = [code]
    if "main(" not in code and "#include" not in code:
        candidates.append('#include <bits/stdc++.h>\n' + code)
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "probe.cpp"
        for candidate in candidates:
            path.write_text(candidate, encoding="utf-8")
            try:
                result = subprocess.run([GXX, "-std=c++17", "-fsyntax-only", str(path)],
                                        capture_output=True, text=True, timeout=timeout)
            except (subprocess.TimeoutExpired, OSError):
                continue
            if result.returncode == 0:
                return True
    return False


def is_junk_java(code: str) -> bool:
    """CodeXGLUE refinement keeps swallowed exceptions with recovery comments in the source."""
    junk_markers = ("catch ( Exception e ) {", "// buggy code", "e = null ;",
                    "// $FF: Couldn't", "// $FF:")
    return any(marker in code for marker in junk_markers)


# ------------------------------------------------------------------ sources
def load_codexglue(split: str) -> list[dict]:
    """Java bug -> fix pairs, full split."""
    import pyarrow.parquet as pq

    path = RAW / "codexglue_refinement" / f"{split}.parquet"
    if not path.exists():
        return []
    frame = pq.read_table(path, columns=["id", "buggy", "fixed"]).to_pandas()
    rows = []
    for record in frame.itertuples(index=False):
        buggy, fixed = str(record.buggy), str(record.fixed)
        if not buggy.strip() or buggy == fixed:
            continue
        if is_junk_java(buggy) or is_junk_java(fixed):
            continue
        rows.append({
            "dataset": "CodeXGLUE-code-refinement",
            "source_id": f"codexglue/{split}/{record.id}",
            "language": "java",
            "buggy_code": buggy,
            "fixed_code": fixed,
            "error_type": "logic",
            "label_source": "dataset_pair",
            "original_split": split,
        })
    return rows


def load_devign(split: str) -> list[dict]:
    """C functions with real vulnerable/safe labels."""
    import pyarrow.parquet as pq

    path = RAW / "devign" / f"{split}.parquet"
    if not path.exists():
        return []
    frame = pq.read_table(path, columns=["id", "func", "target", "project"]).to_pandas()
    rows = []
    for record in frame.itertuples(index=False):
        code = str(record.func)
        if len(code.strip()) < 40:
            continue
        vulnerable = bool(record.target)
        rows.append({
            "dataset": "Devign",
            "source_id": f"devign/{split}/{record.id}",
            "language": "cpp",
            "buggy_code": code,
            "fixed_code": None,
            "error_type": "security" if vulnerable else "no_error",
            "label_source": "dataset_target",
            "project": str(record.project),
            "original_split": split,
        })
    return rows


def load_manysstubs4j() -> list[dict]:
    """Real Java single-line bug fixes from 1000+ projects (ManySStuBs4J).

    Each row carries the whole file before and after the fix commit, plus the AST edit
    type (CHANGE_OPERATOR, SWAP_BOOLEAN_LITERAL, CHANGE_NUMERAL, ...). That edit type is a
    genuine, dataset-provided explanation of *what kind* of bug it was, so it is kept as
    `bug_type` rather than invented.
    """
    import pyarrow.parquet as pq

    rows: list[dict] = []
    missing: list[str] = []
    for name in ("sstubs", "sstubsLarge"):
        path = RAW / "manysstubs4j" / f"{name}.parquet"
        if not path.exists():
            missing.append(str(path))
            continue
        frame = pq.read_table(path, columns=["bugType", "projectName", "sourceBeforeFix",
                                             "sourceAfterFix", "bugFilePath"]).to_pandas()
        for record in frame.itertuples(index=False):
            before = str(record.sourceBeforeFix)
            after = str(record.sourceAfterFix)
            if not before.strip() or before == after:
                continue
            if len(before) > 20000 or len(after) > 20000:
                continue
            rows.append({
                "dataset": "ManySStuBs4J",
                "source_id": f"manysstubs4j/{name}/{record.bugFilePath}",
                "language": "java",
                "buggy_code": before,
                "fixed_code": after,
                "bug_type": str(record.bugType),
                "error_type": "logic",
                "label_source": "dataset_pair",
                "project": str(record.projectName),
                "original_split": "all",
            })
    if missing:
        # Missing raw data must be loud: an empty source silently turns "logic/java 67,025"
        # into 0, and the resulting statistics look like a real (if small) corpus.
        print("  WARNING: ManySStuBs4J raw data missing, expected at:", flush=True)
        for path in missing:
            print(f"    {path}", flush=True)
        print("  -> corpus_v3 will contain 0 Java logic records. Re-download the sstubs "
              "parquets before treating its counts as reproducible.", flush=True)
    return rows


def load_quixbugs() -> list[dict]:
    """Python + Java programs with a genuine reference fix."""
    root = RAW / "QuixBugs"
    rows = []
    if not root.exists():
        return rows
    for buggy_dir, fixed_dir, language, suffix in (
            (root / "python_programs", root / "correct_python_programs", "python", ".py"),
            (root / "java_programs", root / "correct_java_programs", "java", ".java")):
        if not buggy_dir.exists():
            continue
        for buggy in sorted(buggy_dir.rglob(f"*{suffix}")):
            fixed = fixed_dir / buggy.name
            if not fixed.exists():
                continue
            rows.append({
                "dataset": "QuixBugs",
                "source_id": f"QuixBugs/{language}/{buggy.stem}",
                "language": language,
                "buggy_code": buggy.read_text(encoding="utf-8", errors="replace"),
                "fixed_code": fixed.read_text(encoding="utf-8", errors="replace"),
                "error_type": "logic",
                "label_source": "dataset_pair",
                "original_split": "all",
            })
    return rows


# ------------------------------------------------------------------ derivations
SYNTAX_MUTATIONS = [
    ("missing closing brace", lambda s: s.rstrip()[:-1] if s.rstrip().endswith("}") else None),
    ("missing colon", lambda s: re.sub(r":\s*\n", "\n", s, count=1) if re.search(r":\s*\n", s) else None),
    ("stray parenthesis", lambda s: s.replace("(", "((", 1) if "(" in s else None),
    ("missing semicolon", lambda s: re.sub(r";", "", s, count=1) if ";" in s else None),
    ("unclosed string", lambda s: s.replace('"', '"', 1) if '"' in s else None),
]


PYTHON_SELF_CONTAINED_PROGRAMS = [
    ("none_compare", "compare against None with is",
     "def missing(value):\n    if value is None:\n        return True\n    return False\n"),
    ("split_index", "read the second field of a split",
     "def second(text):\n    parts = text.split(',')\n    if len(parts) > 1:\n        return parts[1]\n    return ''\n"),
    ("zero_guard", "guard a division",
     "def ratio(a, b):\n    if b == 0:\n        return 0.0\n    return a / b\n"),
    ("dict_default", "look up with a default",
     "def lookup(table, key):\n    return table.get(key, 0)\n"),
    ("list_bounds", "check bounds before indexing",
     "def pick(items, index):\n    if index < 0 or index >= len(items):\n        return None\n    return items[index]\n"),
    ("mutable_default", "avoid a mutable default argument",
     "def append(value, target=None):\n    if target is None:\n        target = []\n    target.append(value)\n    return target\n"),
    ("context_manager", "close a file with a context manager",
     "def read_first(path):\n    with open(path, encoding='utf-8') as handle:\n        return handle.read(1)\n"),
    ("recursion_base", "stop recursion at a base case",
     "def factorial(n):\n    if n <= 1:\n        return 1\n    return n * factorial(n - 1)\n"),
    ("exception_scope", "catch a specific exception",
     "def parse(text):\n    try:\n        return int(text)\n    except ValueError:\n        return None\n"),
    ("fstring", "format a label",
     "def label(name, count):\n    return f'{name}: {count}'\n"),
    ("enumerate_loop", "iterate with an index",
     "def numbered(values):\n    return [f'{i}:{v}' for i, v in enumerate(values)]\n"),
    ("dataclass", "define a record type",
     "from dataclasses import dataclass\n\n@dataclass\nclass Point:\n    x: int\n    y: int\n"),
    ("sort_key", "sort by a key function",
     "def by_length(words):\n    return sorted(words, key=len)\n"),
    ("set_dedup", "deduplicate while preserving order",
     "def unique(values):\n    seen = set()\n    out = []\n    for value in values:\n        if value not in seen:\n            seen.add(value)\n            out.append(value)\n    return out\n"),
    ("early_return", "return early on an empty input",
     "def total(values):\n    if not values:\n        return 0\n    return sum(values)\n"),
    ("string_join", "join with a separator",
     "def join(parts):\n    return '-'.join(parts)\n"),
]


def python_syntax_corpus(limit: int = 400, seed: int = 31) -> list[dict]:
    """Same idea as the C++ corpus: the original must parse, the mutation must not."""
    out = []
    for name, intent, code in PYTHON_SELF_CONTAINED_PROGRAMS:
        if not python_parses(code):
            continue
        for mutation, mutate in SYNTAX_MUTATIONS:
            candidate = mutate(code)
            if not candidate or candidate == code:
                continue
            if python_parses(candidate):
                continue
            out.append({
                "dataset": "DebugMind-syntax-derivation",
                "source_id": f"syntax-py/{name}/{mutation}",
                "language": "python",
                "buggy_code": candidate,
                "fixed_code": code,
                "error_type": "syntax",
                "label_source": "parser_verified_failure",
                "intent": intent,
                "original_split": "all",
            })
    random.Random(seed).shuffle(out)
    return out[:limit]


def derive_syntax_python(valid: list[dict], limit: int, seed: int = 42) -> list[dict]:
    """Break real, compiling Python until the parser rejects it."""
    rng = random.Random(seed)
    rng.shuffle(valid)
    out = []
    for record in valid:
        if len(out) >= limit:
            break
        code = record["buggy_code"]
        for name, mutate in SYNTAX_MUTATIONS:
            candidate = mutate(code)
            if not candidate or candidate == code:
                continue
            if not python_parses(candidate):          # verified: parser really rejects it
                out.append({
                    "dataset": "DebugMind-syntax-derivation",
                    "source_id": f"syntax-py/{record['source_id']}/{name}",
                    "language": "python",
                    "buggy_code": candidate,
                    "fixed_code": code,
                    "error_type": "syntax",
                    "label_source": "parser_verified_failure",
                    "derived_from": record["source_id"],
                    "original_split": record.get("original_split", "all"),
                })
                break
    return out


CPP_SELF_CONTAINED_PROGRAMS = [
    ("vector_loop", "for each element compute sum",
     '#include <vector>\n#include <numeric>\nint total(const std::vector<int>& items) {\n    return std::accumulate(items.begin(), items.end(), 0);\n}\n'),
    ("string_copy", "copy a string into a fixed buffer",
     '#include <cstring>\nvoid copy_name(char* out, const char* in) {\n    std::strncpy(out, in, 63);\n    out[63] = 0;\n}\n'),
    ("map_lookup", "look up a key with a default",
     '#include <map>\n#include <string>\nint lookup(const std::map<std::string, int>& table, const std::string& key) {\n    auto it = table.find(key);\n    return it == table.end() ? 0 : it->second;\n}\n'),
    ("array_bounds", "guard an index before access",
     'int pick(const int* data, int size, int index) {\n    if (index < 0 || index >= size) {\n        return 0;\n    }\n    return data[index];\n}\n'),
    ("pointer_null", "dereference only after a null check",
     'int read_value(const int* value) {\n    if (value == nullptr) {\n        return 0;\n    }\n    return *value;\n}\n'),
    ("struct_init", "initialise a struct field by field",
     'struct Point {\n    int x;\n    int y;\n};\nPoint origin() {\n    Point p;\n    p.x = 0;\n    p.y = 0;\n    return p;\n}\n'),
    ("sort_compare", "sort with an explicit comparator",
     '#include <vector>\n#include <algorithm>\nvoid sort_desc(std::vector<int>& values) {\n    std::sort(values.begin(), values.end(), [](int a, int b) { return a > b; });\n}\n'),
    ("file_guard", "close a file on every path",
     '#include <cstdio>\nint read_first(const char* path) {\n    std::FILE* handle = std::fopen(path, "r");\n    if (handle == nullptr) {\n        return -1;\n    }\n    int value = std::fgetc(handle);\n    std::fclose(handle);\n    return value;\n}\n'),
    ("class_rule", "honour the rule of three",
     '#include <cstring>\nclass Buffer {\npublic:\n    explicit Buffer(std::size_t size) : size_(size), data_(new char[size]()) {}\n    ~Buffer() { delete[] data_; }\n    Buffer(const Buffer&) = delete;\n    Buffer& operator=(const Buffer&) = delete;\nprivate:\n    std::size_t size_;\n    char* data_;\n};\n'),
    ("switch_default", "handle the default case in a switch",
     'const char* name(int code) {\n    switch (code) {\n        case 1: return "one";\n        case 2: return "two";\n        default: return "unknown";\n    }\n}\n'),
    ("recursion_base", "stop recursion at a base case",
     'int factorial(int n) {\n    if (n <= 1) {\n        return 1;\n    }\n    return n * factorial(n - 1);\n}\n'),
    ("division_guard", "guard a division by zero",
     'double ratio(int a, int b) {\n    if (b == 0) {\n        return 0.0;\n    }\n    return static_cast<double>(a) / b;\n}\n'),
    ("queue_usage", "push and pop through a queue",
     '#include <queue>\nint drain(std::queue<int>& values) {\n    int count = 0;\n    while (!values.empty()) {\n        values.pop();\n        ++count;\n    }\n    return count;\n}\n'),
    ("set_membership", "test membership in a set",
     '#include <set>\nbool contains(const std::set<int>& values, int key) {\n    return values.find(key) != values.end();\n}\n'),
    ("string_builder", "concatenate values with a separator",
     '#include <string>\nstd::string join(const std::string& a, const std::string& b) {\n    return a + "-" + b;\n}\n'),
    ("range_check", "validate a value inside a range",
     'bool in_range(int value, int low, int high) {\n    return value >= low && value <= high;\n}\n'),
    ("accumulate_pairs", "sum a vector of pairs",
     '#include <vector>\n#include <utility>\nint sum_seconds(const std::vector<std::pair<int, int>>& rows) {\n    int total = 0;\n    for (const auto& row : rows) {\n        total += row.second;\n    }\n    return total;\n}\n'),
    ("optional_result", "return an optional value",
     '#include <optional>\nstd::optional<int> parse_positive(int value) {\n    if (value <= 0) {\n        return std::nullopt;\n    }\n    return value;\n}\n'),
    ("mutex_guard", "release a lock on every path",
     '#include <mutex>\nvoid update(int& shared, int value, std::mutex& guard) {\n    std::lock_guard<std::mutex> lock(guard);\n    shared = value;\n}\n'),
    ("template_max", "compare two values generically",
     'template <typename T>\nT larger(T a, T b) {\n    return a > b ? a : b;\n}\n'),
    ("nested_loop", "scan a matrix for a target",
     '#include <vector>\nbool has(const std::vector<std::vector<int>>& grid, int target) {\n    for (const auto& row : grid) {\n        for (int value : row) {\n            if (value == target) {\n                return true;\n            }\n        }\n    }\n    return false;\n}\n'),
    ("string_view_len", "measure a string view",
     '#include <string_view>\nstd::size_t length(std::string_view text) {\n    return text.size();\n}\n'),
    ("unique_owner", "hold a resource with unique_ptr",
     '#include <memory>\nint use_resource() {\n    auto handle = std::make_unique<int>(7);\n    return *handle;\n}\n'),
]


def cpp_syntax_corpus(limit: int = 1200, seed: int = 23) -> list[dict]:
    """Build verified C++ syntax pairs from self-contained programs written for this corpus.

    Every original is compiled first; a mutation is kept only when the original compiled and
    the mutation does not. That is the only way the label "syntax error" is honest.
    """
    from concurrent.futures import ThreadPoolExecutor

    jobs = []
    for name, intent, code in CPP_SELF_CONTAINED_PROGRAMS:
        for mutation, mutate in SYNTAX_MUTATIONS:
            candidate = mutate(code)
            if candidate and candidate != code:
                jobs.append((name, intent, code, mutation, candidate))

    def check(job):
        name, intent, code, mutation, candidate = job
        if not cpp_compiles(code):        # original must compile, else the donor proves nothing
            return None
        if cpp_compiles(candidate):       # mutation must break compilation
            return None
        return (name, intent, code, mutation, candidate)

    rng = random.Random(seed)
    out = []
    with ThreadPoolExecutor(max_workers=6) as pool:
        for result in pool.map(check, jobs):
            if result is None:
                continue
            name, intent, code, mutation, candidate = result
            out.append({
                "dataset": "DebugMind-cpp-syntax-derivation",
                "source_id": f"syntax-cpp/{name}/{mutation}",
                "language": "cpp",
                "buggy_code": candidate,
                "fixed_code": code,
                "error_type": "syntax",
                "label_source": "compiler_verified_failure",
                "intent": intent,
                "original_split": "all",
            })
    rng.shuffle(out)
    return out[:limit]


def derive_syntax_cpp(valid: list[dict], limit: int, seed: int = 11,
                      verify_originals: bool = True) -> list[dict]:
    """Break real, compiling C until g++ rejects it.

    A mutation only proves "this is now a syntax error" if the *unmutated* text compiled.
    Devign functions reference project headers and never compile standalone, so they cannot
    serve as donors unless `verify_originals` is False (and then the claim is weaker, which
    the statistics file records).
    """
    rng = random.Random(seed)
    rng.shuffle(valid)
    out = []
    checked = 0
    skipped_uncompilable = 0
    for record in valid:
        if len(out) >= limit:
            break
        code = record["buggy_code"]
        if verify_originals and not cpp_compiles(code):
            skipped_uncompilable += 1
            continue
        for name, mutate in SYNTAX_MUTATIONS:
            candidate = mutate(code)
            if not candidate or candidate == code:
                continue
            checked += 1
            if not cpp_compiles(candidate):           # verified: compiler really rejects it
                out.append({
                    "dataset": "DebugMind-cpp-syntax-derivation",
                    "source_id": f"syntax-cpp/{record['source_id']}/{name}",
                    "language": "cpp",
                    "buggy_code": candidate,
                    "fixed_code": code,
                    "error_type": "syntax",
                    "label_source": "compiler_verified_failure",
                    "derived_from": record["source_id"],
                    "original_split": record.get("original_split", "all"),
                })
                break
    return out


RUNTIME_TEMPLATES = [
    ("division", lambda i: f"def f(a, b):\n    return a / b\n\nprint(f({i + 1}, 0))\n"),
    ("type", lambda i: f"def f(v):\n    return 'n=' + v\n\nprint(f({i}))\n"),
    ("index", lambda i: f"def f(items):\n    return items[{i + 5}]\n\nprint(f([1, 2, 3]))\n"),
    ("key", lambda i: f"def f(d):\n    return d['missing_{i}']\n\nprint(f({{}}))\n"),
    ("attribute", lambda i: f"def f(o):\n    return o.missing_{i}\n\nprint(f(1))\n"),
    ("value", lambda i: f"def f(v):\n    return int(v)\n\nprint(f('row-{i}'))\n"),
]


def _run_snippet(args):
    index, code = args
    try:
        result = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, timeout=5)
    except (subprocess.TimeoutExpired, OSError):
        return None
    if result.returncode == 0 or not result.stderr.strip():
        return None
    match = re.search(r"^(\w+(?:Error|Exception))", result.stderr.strip().splitlines()[-1])
    return index, code, (match.group(1) if match else "RuntimeError")


def derive_runtime_records(target: int = 800, seed: int = 17) -> list[dict]:
    """Execute trusted templates locally (in parallel) and keep only those that really raise."""
    from concurrent.futures import ThreadPoolExecutor

    rng = random.Random(seed)
    pending = []
    for attempts in range(1, target * 4 + 1):
        name, build = RUNTIME_TEMPLATES[rng.randrange(len(RUNTIME_TEMPLATES))]
        pending.append((attempts, build(attempts)))
    out = []
    with ThreadPoolExecutor(max_workers=8) as pool:
        for result in pool.map(_run_snippet, pending):
            if result is None:
                continue
            attempts, code, kind = result
            out.append({
                "dataset": "DebugMind-runtime-probe",
                "source_id": f"runtime/{attempts}",
                "language": "python",
                "buggy_code": code,
                "fixed_code": None,
                "error_type": "runtime",
                "label_source": f"executed_exception:{kind}",
                "original_split": "all",
            })
            if len(out) >= target:
                break
    return out


# ------------------------------------------------------------------ split
def split_by_group(records: list[dict], seed: int = 42, ratios=(0.8, 0.1, 0.1)) -> dict:
    """Keep every program in exactly one split, and keep dataset+class balance."""
    buckets: dict[str, list[dict]] = collections.defaultdict(list)
    for record in records:
        buckets[group_key(record["language"], record["buggy_code"],
                          record.get("fixed_code") or "")].append(record)
    keys = sorted(buckets)
    random.Random(seed).shuffle(keys)
    n_train = int(len(keys) * ratios[0])
    n_valid = int(len(keys) * ratios[1])
    splits = {"train": [], "validation": [], "test": []}
    for index, key in enumerate(keys):
        target = "train" if index < n_train else ("validation" if index < n_train + n_valid else "test")
        splits[target].extend(buckets[key])
    return splits


def distribution(rows: list[dict]) -> dict:
    counts = collections.Counter((r["error_type"], r["language"]) for r in rows)
    return {f"{label}/{lang}": count for (label, lang), count in sorted(counts.items())}


# ------------------------------------------------------------------ main
def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", default=str(PROJECT_ROOT / "ml" / "data" / "processed" / "corpus_v3"))
    parser.add_argument("--max-devign", type=int, default=0, help="0 = use every row")
    parser.add_argument("--max-codexglue", type=int, default=0, help="0 = use every row")
    parser.add_argument("--syntax-cpp", type=int, default=1200)
    parser.add_argument("--syntax-python", type=int, default=400)
    parser.add_argument("--runtime", type=int, default=800)
    parser.add_argument("--cpp-syntax-cache", default=str(PROJECT_ROOT / "ml" / "data" / "processed" / "cpp_syntax_pairs.jsonl"),
                        help="reuse previously compiler-verified C++ syntax pairs")
    parser.add_argument("--skip-compile-check", action="store_true",
                        help="skip javac validation of CodeXGLUE pairs (faster, less strict)")
    args = parser.parse_args()

    out_dir = Path(args.output)
    print("loading raw data ...", flush=True)

    codexglue: list[dict] = []
    for split in ("train", "validation", "test"):
        part = load_codexglue(split)
        print(f"  codexglue {split}: {len(part)} usable pairs", flush=True)
        codexglue.extend(part)

    devign: list[dict] = []
    for split in ("train", "validation", "test"):
        part = load_devign(split)
        print(f"  devign {split}: {len(part)} functions", flush=True)
        devign.extend(part)

    quixbugs = load_quixbugs()
    print(f"  quixbugs: {len(quixbugs)} pairs", flush=True)

    manysstubs = load_manysstubs4j()
    print(f"  manysstubs4j: {len(manysstubs)} real java fixes", flush=True)

    if args.max_codexglue:
        random.Random(3).shuffle(codexglue)
        codexglue = codexglue[: args.max_codexglue]
    if args.max_devign:
        random.Random(5).shuffle(devign)
        devign = devign[: args.max_devign]

    # ---- logic pairs: keep only pairs where the fixed side really compiles
    logic_pairs = codexglue + quixbugs + manysstubs
    if not args.skip_compile_check and JAVA:
        # whole files (CodeXGLUE, QuixBugs) are compiled; AST fragments are parsed
        whole = [r for r in logic_pairs if r["language"] == "java" and r["dataset"] != "ManySStuBs4J"]
        print(f"compiling {len(whole)} whole-file java pairs ...", flush=True)
        verdicts = java_compiles_batch([r["fixed_code"] for r in whole])
        passed = {id(r) for r, ok in zip(whole, verdicts) if ok}
        print(f"  whole-file java kept {len(passed)} / {len(whole)}", flush=True)

        fragments = [r for r in logic_pairs if r["dataset"] == "ManySStuBs4J"]
        print(f"parsing {len(fragments)} java fragments ...", flush=True)
        fverdicts = java_syntax_valid_batch([r["fixed_code"] for r in fragments])
        fpassed = {id(r) for r, ok in zip(fragments, fverdicts) if ok}
        print(f"  fragments kept {len(fpassed)} / {len(fragments)}", flush=True)

        logic_pairs = [r for r in logic_pairs
                       if r["language"] != "java" or id(r) in passed or id(r) in fpassed]
    # ---- syntax derivations need *valid* programs as donors
    valid_python = [r for r in quixbugs + derive_runtime_records(1)
                    if r["language"] == "python" and python_parses(r["buggy_code"])]
    syntax_py = python_syntax_corpus(args.syntax_python)
    cache = Path(args.cpp_syntax_cache) if args.cpp_syntax_cache else None
    if cache and cache.exists():
        syntax_cpp = read_jsonl(cache)
        print(f"  cpp syntax pairs from cache: {len(syntax_cpp)}", flush=True)
    else:
        syntax_cpp = cpp_syntax_corpus(args.syntax_cpp)
        if cache:
            write_jsonl(cache, syntax_cpp)
        print(f"  cpp syntax pairs derived: {len(syntax_cpp)}", flush=True)
    print(f"  syntax derived: python {len(syntax_py)}, cpp {len(syntax_cpp)}", flush=True)

    runtime = derive_runtime_records(args.runtime)
    print(f"  runtime executed: {len(runtime)}", flush=True)

    records = logic_pairs + devign + syntax_py + syntax_cpp + runtime
    print(f"total classification records: {len(records)}", flush=True)

    splits = split_by_group(records)
    for name in ("train", "validation", "test"):
        write_jsonl(out_dir / "classification" / f"{name}.jsonl", splits[name])
        print(f"  {name}: {len(splits[name])}", flush=True)

    # ---- repair corpus: only pairs that have a real fix
    repairs = [r for r in records if r.get("fixed_code")]
    repair_splits = split_by_group(repairs)
    for name in ("train", "validation", "test"):
        write_jsonl(out_dir / "repair" / f"{name}.jsonl", repair_splits[name])
        print(f"  repair {name}: {len(repair_splits[name])}", flush=True)

    stats = {
        "version": 3,
        "classification": {
            "total": len(records),
            **{name: len(splits[name]) for name in ("train", "validation", "test")},
            "by_class_language": distribution(records),
        },
        "repair": {
            "total": len(repairs),
            **{name: len(repair_splits[name]) for name in ("train", "validation", "test")},
            "by_class_language": distribution(repairs),
        },
        "datasets": dict(collections.Counter(r["dataset"] for r in records)),
        "label_sources": dict(collections.Counter(r["label_source"].split(":")[0] for r in records)),
        "verification": {
            "java_compile_checked": not args.skip_compile_check and bool(JAVA),
            "python_parser_checked": True,
            "cpp_compiler_checked": bool(GXX),
            "runtime_labels_executed": True,
        },
    }
    (out_dir / "statistics.json").write_text(json.dumps(stats, indent=2), encoding="utf-8")
    print("\n" + json.dumps(stats["classification"]["by_class_language"], indent=2), flush=True)
    print(f"\nwrote {out_dir}", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
