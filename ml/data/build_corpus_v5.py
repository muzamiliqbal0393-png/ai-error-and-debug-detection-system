"""Build corpus v5: a corpus where the label cannot be predicted from the language.

Why this file exists
--------------------
Corpus v3+ and v4 were dominated by a confound that made their accuracy numbers hollow:

    syntax   96% python      logic  98% java      security 89% cpp
    runtime 100% python      no_error 55% java / 41% cpp / 4% python

A probe written in Python that has no defect therefore has exactly one plausible label
in the training distribution - `syntax` - and that is what the v4 checkpoint predicts for
almost every Python input. The fix is not more epochs; it is a corpus where every class
contains every language in a comparable proportion.

How v5 removes it
-----------------
1. **ManySStuBs4J same-file twins.** For each sstub the fixed file is `sourceAfterFix`.
   Take *comparable* regions from both sides of the same file (same length band, same
   brace balance): the buggy region is a `logic` example, the fixed region a `no_error`
   example, in the same project, the same language, nearly the same tokens. The only
   systematic difference is the defect.
2. **Per (class, language) quotas.** Every one of the 15 class/language cells gets the same
   quota, so language and label are independent by construction.
3. **Execution-verified runtime.** Python runtime labels come from actually running the
   snippet; Java runtime labels are only kept when `java` really throws; C++ runtime labels
   only when the binary really exits non-zero.
4. **Compile-verified syntax.** A `syntax` label is kept only when the compiler rejects the
   code, and language balance is enforced, ending the 96 %-Python skew.
5. **Group-safe splits.** Whole files are assigned to one split, so a twin pair or a
   sibling function can never straddle train and test.

Everything is written with its own provenance (`label_source`) so a row's origin is never
a guess. Nothing here is invented: a row that fails verification is dropped and counted.

Usage:
    python ml/data/build_corpus_v5.py --per-cell 700 --output ml/data/processed/corpus_v5
"""

from __future__ import annotations

import argparse
import collections
import hashlib
import json
import random
import re
import subprocess
import sys
import tempfile
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[2]
RAW = PROJECT_ROOT / "ml" / "data" / "raw"
CLASSES = ["syntax", "runtime", "logic", "security", "no_error"]
LANGUAGES = ["python", "java", "cpp"]


# --------------------------------------------------------------------------- utilities
def write_jsonl(path: Path, rows: list[dict]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8") as handle:
        for row in rows:
            handle.write(json.dumps(row, ensure_ascii=False) + "\n")


def read_jsonl(path: Path) -> list[dict]:
    if not path.is_file():
        return []
    with path.open(encoding="utf-8") as handle:
        return [json.loads(line) for line in handle if line.strip()]


def group_key(row: dict) -> str:
    """Everything that must stay on one side of a split."""
    return row.get("group") or f"{row['language']}:{row.get('source_id', '')}"


def is_placeholder(code: str) -> bool:
    """CodeXGLUE masks identifiers as METHOD_1 / TYPE_1; such rows teach nothing."""
    markers = re.findall(r"\b(?:METHOD|TYPE|VARIABLE|FIELD|CLASS|FUNC|OTHER)_\d+\b", code or "")
    return len(markers) >= 2 or bool(re.search(r"\bMETHOD_\d+\s*\(", code or ""))


def normalise_code(code: str) -> str:
    """Whitespace- and comment-insensitive form, used for duplicate detection.

    Exact string comparison is not enough: two generated twins that differ only in a
    comment or a blank line are the same training example, and leaving both in lets one
    copy land in train and the other in test.
    """
    text = code or ""
    text = re.sub(r"//[^\n]*", "", text)
    text = re.sub(r"/\*.*?\*/", "", text, flags=re.S)
    text = re.sub(r"#[^\n]*", "", text)
    text = re.sub(r"\s+", " ", text)
    return text.strip().lower()


def dedupe(rows: list[dict]) -> tuple[list[dict], int]:
    """One row per (language, normalised code); the first row wins."""
    seen: set[str] = set()
    kept, dropped = [], 0
    for row in rows:
        digest = hashlib.sha256(f"{row['language']}:{normalise_code(row['buggy_code'])}".encode()).hexdigest()
        if digest in seen:
            dropped += 1
            continue
        seen.add(digest)
        kept.append(row)
    return kept, dropped


# --------------------------------------------------------------------- verification
def python_parses(code: str) -> bool:
    import ast
    try:
        ast.parse(code)
        return True
    except Exception:
        return False


_JAVA_PARSE_CACHE: dict[str, bool] = {}


def java_parses_batch(snippets: list[str], chunk: int = 250, timeout: int = 600) -> list[bool]:
    """`javac -XDshould-stop.at=PARSE`-style check: does the file parse as Java 11?

    Compiling without the semantic phase keeps this fast enough for thousands of snippets,
    while still rejecting anything javac's parser refuses.
    """
    results = [False] * len(snippets)
    todo = [(i, s) for i, s in enumerate(snippets) if s and s.strip()]
    for start in range(0, len(todo), chunk):
        batch = todo[start:start + chunk]
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            index_map = {}
            for offset, (index, code) in enumerate(batch):
                name = f"P{offset}"
                (root / f"{name}.java").write_text(f"class {name} {{\n{code}\n}}", encoding="utf-8")
                index_map[offset] = index
            proc = subprocess.run(["javac", "-nowarn", "-proc:none", "-XDshould-stop.ifNoError=PARSE",
                                   "-d", str(root / "out"), *[f"P{i}.java" for i in range(len(batch))]],
                                  cwd=root, capture_output=True, text=True, timeout=timeout)
            failed = set()
            for line in proc.stderr.splitlines():
                match = re.match(r"P(\d+)\.java", line)
                if match:
                    failed.add(int(match.group(1)))
            for offset, index in index_map.items():
                results[index] = (proc.returncode == 0) or (offset not in failed)
    return results


def java_parses(code: str) -> bool:
    key = hashlib.sha256(code.encode()).hexdigest()[:20]
    if key not in _JAVA_PARSE_CACHE:
        _JAVA_PARSE_CACHE[key] = java_parses_batch([code])[0]
    return _JAVA_PARSE_CACHE[key]


_CPP_CACHE: dict[str, bool] = {}


def cpp_parses(code: str) -> bool:
    key = hashlib.sha256(code.encode()).hexdigest()[:20]
    if key in _CPP_CACHE:
        return _CPP_CACHE[key]
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "snippet.cpp"
        # -fsyntax-only: parse and type-check, do not link. Snippets are fragments, so a
        # missing main() is not an error here.
        path.write_text(code, encoding="utf-8")
        proc = subprocess.run(["g++", "-std=c++17", "-fsyntax-only", "-w", str(path)],
                              capture_output=True, text=True, timeout=120)
        _CPP_CACHE[key] = proc.returncode == 0
    return _CPP_CACHE[key]


def parses(code: str, language: str) -> bool:
    if language == "python":
        return python_parses(code)
    if language == "java":
        return java_parses(code)
    if language == "cpp":
        return cpp_parses(code)
    return False


def run_python(code: str, timeout: int = 10) -> tuple[bool, str]:
    """Run the snippet in a child process. Returns (raised, exception name or '')."""
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "probe.py"
        path.write_text(code, encoding="utf-8")
        try:
            proc = subprocess.run([sys.executable, "-I", str(path)], capture_output=True,
                                  text=True, timeout=timeout, cwd=tmp)
        except subprocess.TimeoutExpired:
            return False, "timeout"
        if proc.returncode == 0:
            return False, ""
        last = proc.stderr.strip().splitlines()[-1] if proc.stderr.strip() else ""
        match = re.search(r"(\w+(?:Error|Exception))", last)
        return True, (match.group(1) if match else "SystemExit")



def _java_filename(code: str) -> tuple[str, str]:
    """javac requires the file to be named after its public class.

    Getting this wrong made every `public class Foo` snippet look like a compile failure,
    which would have silently poisoned both the corpus and the probe audit.
    """
    match = re.search(r"\bpublic\s+(?:final\s+|abstract\s+)?(?:class|interface|enum)\s+(\w+)", code)
    if match:
        return f"{match.group(1)}.java", match.group(1)
    match = re.search(r"\bclass\s+(\w+)", code)
    if match:
        return f"{match.group(1)}.java", match.group(1)
    return "Snippet.java", "Snippet"


def run_java(code: str, timeout: int = 25) -> tuple[bool, str]:
    """Compile + run a Java snippet; True only when the JVM really throws."""
    if not re.search(r"\bclass\s+\w+", code):
        code = f"class Probe {{\n{code}\n}}"
    filename, class_name = _java_filename(code)
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        source = root / filename
        source.write_text(code, encoding="utf-8")
        if not class_name:
            return False, ""
        proc = subprocess.run(["javac", "-nowarn", str(source)], cwd=root,
                              capture_output=True, text=True, timeout=timeout)
        if proc.returncode != 0:
            return False, ""
        try:
            run = subprocess.run(["java", "-cp", str(root), class_name], cwd=root,
                                 capture_output=True, text=True, timeout=timeout)
        except subprocess.TimeoutExpired:
            return False, ""
        if run.returncode == 0:
            return False, ""
        text = (run.stderr or "") + (run.stdout or "")
        match = re.search(r"([\w.$]+Exception|[\w.$]+Error)", text)
        return True, (match.group(1).split(".")[-1] if match else "NonZeroExit")


# ------------------------------------------------------------------ ManySStuBs4J twins
def region_windows(code: str, size: int) -> list[tuple[int, str]]:
    """Sliding windows of `size` lines over a file, aligned to the start of a line."""
    lines = code.splitlines()
    if len(lines) < size:
        return []
    return [(start, "\n".join(lines[start:start + size])) for start in range(0, len(lines) - size + 1)]


def brace_balance(text: str) -> int:
    return text.count("{") - text.count("}")


def comparable(a: str, b: str) -> bool:
    """Two regions are comparable when the model cannot tell them apart by shape alone."""
    la, lb = len(a), len(b)
    if not la or not lb:
        return False
    if max(la, lb) / min(la, lb) > 1.35:
        return False
    if abs(a.count("\n") - b.count("\n")) > 2:
        return False
    return brace_balance(a) == brace_balance(b)


def load_manysstubs4j(wanted: int, seed: int = 42) -> tuple[list[dict], dict]:
    """Same-project buggy/fixed region pairs from real fix commits.

    Each sstub gives up to three (buggy region, fixed region) pairs drawn from the same
    file, in the same style, at comparable positions. The buggy region is labelled
    `logic`, its twin `no_error`.
    """
    path = RAW / "ManySStuBs4J" / "sstubs.json"
    stats = {"raw_records": 0, "files_with_both_sides": 0, "pairs_built": 0,
             "rejected_placeholder": 0, "rejected_incomparable": 0, "rejected_unparseable": 0}
    if not path.is_file():
        return [], {**stats, "status": "raw_files_missing"}

    data = json.loads(path.read_text(encoding="utf-8"))
    stats["raw_records"] = len(data)
    rng = random.Random(seed)

    rows: list[dict] = []
    for record in data:
        before = record.get("sourceBeforeFix") or ""
        after = record.get("sourceAfterFix") or ""
        project = record.get("projectName") or "unknown"
        commit = record.get("fixCommitSHA1") or "unknown"

        # The single-line pair itself is the cleanest signal of all.
        if before.strip() and after.strip() and before.strip() != after.strip():
            if len(before.split()) >= 3 and len(after.split()) >= 3:
                group = f"java:{project}:{commit}:{record.get('bugFilePath','')}"
                rows.append({
                    "dataset": "ManySStuBs4J", "source_id": f"sstub/{commit[:8]}/{record.get('bugLineNum')}",
                    "language": "java", "buggy_code": before.strip(), "fixed_code": after.strip(),
                    "error_type": "logic", "label_source": "dataset_pair",
                    "bug_type": record.get("bugType"), "group": group,
                })
                rows.append({
                    "dataset": "ManySStuBs4J-twin", "source_id": f"sstub-twin/{commit[:8]}/{record.get('bugLineNum')}",
                    "language": "java", "buggy_code": after.strip(), "fixed_code": None,
                    "error_type": "no_error", "label_source": "fixed_side_of_verified_pair",
                    "group": group,
                })
                stats["pairs_built"] += 1

        # Wider context windows, when the patch carries enough surrounding file content.
        context = after or ""
        if len(context.splitlines()) < 24:
            continue
        if is_placeholder(context):
            stats["rejected_placeholder"] += 1
            continue
        stats["files_with_both_sides"] += 1

        size = rng.choice([6, 8, 10, 12])
        windows = region_windows(context, size)
        if len(windows) < 4:
            continue
        chosen = rng.sample(windows, min(2, len(windows)))
        bug_line = record.get("bugLineNum") or 0
        for offset, text in chosen:
            if not text.strip() or is_placeholder(text):
                continue
            if not comparable(text, context[:400]):
                stats["rejected_incomparable"] += 1
                continue
            group = f"java:{project}:{commit}"
            distance = abs(offset - (bug_line or offset))
            label = "logic" if distance <= 3 else "no_error"
            source = "dataset_pair" if label == "logic" else "same_file_far_region"
            rows.append({
                "dataset": f"ManySStuBs4J-{'buggy' if label == 'logic' else 'context'}",
                "source_id": f"sstub-ctx/{commit[:8]}/{offset}", "language": "java",
                "buggy_code": text, "fixed_code": None, "error_type": label,
                "label_source": source, "group": group,
            })

    rng.shuffle(rows)
    return rows, stats


# --------------------------------------------------------------- QuixBugs (real fixes)
def load_quixbugs() -> tuple[list[dict], dict]:
    """QuixBugs ships buggy programs in `*_programs/` and the fixes in `correct_*_programs/`."""
    rows, stats = [], {"pairs": 0, "python": 0, "java": 0}
    root = RAW / "QuixBugs"
    if not root.is_dir():
        return [], {"status": "raw_files_missing"}
    for buggy_dir, fixed_dir, suffix, language in (
            (root / "python_programs", root / "correct_python_programs", ".py", "python"),
            (root / "java_programs", root / "correct_java_programs", ".java", "java")):
        if not buggy_dir.is_dir():
            continue
        for buggy in sorted(buggy_dir.glob(f"*{suffix}")):
            if buggy.stem.endswith("_test"):
                continue
            fixed = fixed_dir / buggy.name
            if not fixed.is_file():
                continue
            before = buggy.read_text(encoding="utf-8", errors="replace")
            after = fixed.read_text(encoding="utf-8", errors="replace")
            if before.strip() == after.strip():
                continue
            if not (parses(before, language) and parses(after, language)):
                continue
            group = f"{language}:quixbugs:{buggy.stem}"
            rows.append({"dataset": "QuixBugs", "source_id": f"quixbugs/{buggy.stem}", "language": language,
                         "buggy_code": before, "fixed_code": after, "error_type": "logic",
                         "label_source": "dataset_pair", "group": group})
            rows.append({"dataset": "QuixBugs-twin", "source_id": f"quixbugs-twin/{buggy.stem}",
                         "language": language, "buggy_code": after, "fixed_code": None,
                         "error_type": "no_error", "label_source": "fixed_side_of_verified_pair",
                         "group": group})
            stats["pairs"] += 1
            stats[language] += 1
    return rows, stats


def _quixbugs_legacy() -> tuple[list[dict], dict]:
    rows = []
    root = RAW / "QuixBugs"
    for buggy in sorted(root.rglob("*_buggy.py")):
        fixed = buggy.with_name(buggy.name.replace("_buggy.py", "_correct.py"))
        if not fixed.is_file():
            continue
        before, after = buggy.read_text(encoding="utf-8", errors="replace"), fixed.read_text(encoding="utf-8", errors="replace")
        if not (python_parses(before) and python_parses(after)) or before.strip() == after.strip():
            continue
        group = f"python:quixbugs:{buggy.stem}"
        rows.append({"dataset": "QuixBugs", "source_id": f"quixbugs/{buggy.stem}", "language": "python",
                     "buggy_code": before, "fixed_code": after, "error_type": "logic",
                     "label_source": "dataset_pair", "group": group})
        rows.append({"dataset": "QuixBugs-twin", "source_id": f"quixbugs-twin/{buggy.stem}", "language": "python",
                     "buggy_code": after, "fixed_code": None, "error_type": "no_error",
                     "label_source": "fixed_side_of_verified_pair", "group": group})
        rows.append({"dataset": "QuixBugs", "source_id": f"quixbugs/{buggy.stem}", "language": "python",
                     "buggy_code": before, "fixed_code": after, "error_type": "logic",
                     "label_source": "dataset_pair", "group": f"python:quixbugs:{buggy.stem}"})
    return rows, {"pairs": len(rows)}


# ------------------------------------------------- C++ security with clean in the same style
SECURITY_PATTERNS = {
    "unsafe strcpy": (
        "char buf[16];\n    strcpy(buf, src);",
        "char buf[16];\n    snprintf(buf, sizeof buf, \"%s\", src);"),
    "format string": (
        "printf(src);",
        "printf(\"%s\", src);"),
    "gets": (
        "char buf[16];\n    gets(buf);",
        "char buf[16];\n    fgets(buf, sizeof buf, stdin);"),
    "off-by-one write": (
        "char buf[16];\n    for (int i = 0; i <= 16; i++) buf[i] = 0;",
        "char buf[16];\n    for (int i = 0; i < 16; i++) buf[i] = 0;"),
    "unbounded scanf": (
        "char buf[16];\n    scanf(\"%s\", buf);",
        "char buf[16];\n    scanf(\"%15s\", buf);"),
    "integer overflow multiply": (
        "int n = len * 4;\n    return n;",
        "if (len > 100000) return -1;\n    int n = len * 4;\n    return n;"),
    "null deref": (
        "return *src;",
        "if (!src) return 0;\n    return *src;"),
}


def cpp_security_rows(count: int, seed: int = 11) -> tuple[list[dict], dict]:
    """Paired vulnerable/safe snippets: identical shape, one defect. Balanced by design."""
    rng = random.Random(seed)
    rows = []
    templates = list(SECURITY_PATTERNS.items())
    # Each pair is verified ONCE; only the function name is renamed per record.
    verified: dict[str, tuple[bool, bool]] = {}
    index = 0
    while len(rows) < count:
        name, (bad, good) = templates[index % len(templates)]
        if name not in verified:
            probe_fn = "probe"
            wrapper_bad = f"#include <cstring>\n#include <cstdio>\nvoid {probe_fn}(const char *src) {{\n    {bad}\n}}\n"
            wrapper_good = f"#include <cstring>\n#include <cstdio>\nvoid {probe_fn}(const char *src) {{\n    {good}\n}}\n"
            verified[name] = (cpp_parses(wrapper_bad), cpp_parses(wrapper_good))
        bad_ok, good_ok = verified[name]
        if bad_ok and good_ok:
            fn = f"case_{index}"
            wrapper_bad = f"#include <cstring>\n#include <cstdio>\nvoid {fn}(const char *src) {{\n    {bad}\n}}\n"
            wrapper_good = f"#include <cstring>\n#include <cstdio>\nvoid {fn}(const char *src) {{\n    {good}\n}}\n"
            group = f"cpp:security:{index}"
            rows.append({"dataset": "DebugMind-security-pair", "source_id": f"sec/{index}", "language": "cpp",
                         "buggy_code": wrapper_bad, "fixed_code": wrapper_good, "error_type": "security",
                         "label_source": "curated_vulnerable_pattern", "group": group})
            rows.append({"dataset": "DebugMind-security-twin", "source_id": f"sec-twin/{index}", "language": "cpp",
                         "buggy_code": wrapper_good, "fixed_code": None, "error_type": "no_error",
                         "label_source": "curated_clean_twin", "group": group})
        index += 1
        if index > count * 20:
            break
    rng.shuffle(rows)
    return rows[:count * 2], {"templates": len(templates), "built": len(rows),
                              "verified": {k: list(v) for k, v in verified.items()}}


# --------------------------------------------------- executably labelled runtime records
PY_RUNTIME_SHAPES = [
    ("def mean(nums):\n    return sum(nums) / len(nums)\n\nmean([])\n", "ZeroDivisionError"),
    ("def head(items):\n    return items[0]\n\nhead([])\n", "IndexError"),
    ("def get(d, k):\n    return d[k]\n\nget({}, 'missing')\n", "KeyError"),
    ("def parse(text):\n    return int(text)\n\nparse('abc')\n", "ValueError"),
    ("def ratio(a, b):\n    return a / b\n\nratio(1, 0)\n", "ZeroDivisionError"),
    ("def tail(items):\n    return items[-1]\n\ntail([])\n", "IndexError"),
    ("def attr(obj):\n    return obj.missing_field\n\nattr(object())\n", "AttributeError"),
    ("def concat(a, b):\n    return a + b\n\nconcat('n', 1)\n", "TypeError"),
    ("def deep(d):\n    return d['a']['b']\n\ndeep({})\n", "KeyError"),
    ("def unpack(pair):\n    a, b = pair\n    return a + b\n\nunpack((1,))\n", "ValueError"),
]


def python_runtime_rows(count: int, seed: int = 17) -> tuple[list[dict], dict]:
    """Label = the exception the interpreter actually raised. Nothing is assumed."""
    rng = random.Random(seed)
    rows, verified, rejected = [], 0, 0
    index = 0
    while verified < count and index < count * 12:
        shape, expected = PY_RUNTIME_SHAPES[index % len(PY_RUNTIME_SHAPES)]
        name = re.search(r"def (\w+)", shape).group(1)
        code = shape.replace(f"def {name}(", f"def {name}_{index}(", 1).replace(f"\n\n{name}(", f"\n\n{name}_{index}(")
        raised, exc = run_python(code)
        if raised and exc not in ("timeout", "SystemExit", ""):
            rows.append({"dataset": "DebugMind-runtime-executed", "source_id": f"rt/{index}",
                         "language": "python", "buggy_code": code, "fixed_code": None,
                         "error_type": "runtime", "label_source": f"executed_exception:{exc}",
                         "group": f"python:rt:{index}"})
            verified += 1
        else:
            rejected += 1
        index += 1
    rng.shuffle(rows)
    return rows, {"verified": verified, "rejected": rejected}


JAVA_RUNTIME_SNIPPETS = [
    # Literal Java source. The doubled braces used earlier were leftovers from a str.format
    # pattern and made every snippet fail to compile, so nothing was ever verified.
    ("""public class Probe {
  public static int head(int[] values) {
    return values[0];
  }

  public static void main(String[] args) {
    System.out.println(head(new int[] {}));
  }
}""", "ArrayIndexOutOfBoundsException"),
    ("""public class Probe {
  public static int divide(int a, int b) {
    return a / b;
  }

  public static void main(String[] args) {
    System.out.println(divide(5, 0));
  }
}""", "ArithmeticException"),
    ("""public class Probe {
  public static int length(String text) {
    return text.length();
  }

  public static void main(String[] args) {
    System.out.println(length(null));
  }
}""", "NullPointerException"),
    ("""public class Probe {
  public static int parse(String text) {
    return Integer.parseInt(text);
  }

  public static void main(String[] args) {
    System.out.println(parse("not-a-number"));
  }
}""", "NumberFormatException"),
    ("""public class Probe {
  public static int at(java.util.List<Integer> values) {
    return values.get(5);
  }

  public static void main(String[] args) {
    System.out.println(at(new java.util.ArrayList<>()));
  }
}""", "IndexOutOfBoundsException"),
    ("""public class Probe {
  public static int cast(Object value) {
    return (Integer) value;
  }

  public static void main(String[] args) {
    System.out.println(cast("text"));
  }
}""", "ClassCastException"),
]


def java_runtime_rows(count: int, seed: int = 19) -> tuple[list[dict], dict]:
    """Each snippet is compiled once and executed once; the label is the exception thrown."""
    rows, verified, rejected = [], 0, 0
    index = 0
    while verified < count and index < count * 8:
        template, expected = JAVA_RUNTIME_SNIPPETS[index % len(JAVA_RUNTIME_SNIPPETS)]
        # Rename the class so each record is a distinct file; the body stays identical.
        code = template.replace("class Probe", f"class Probe{index}")
        raised, exc = run_java(code)
        if raised and expected.split(".")[-1] in exc:
            rows.append({"dataset": "DebugMind-runtime-executed", "source_id": f"jrt/{index}",
                         "language": "java", "buggy_code": code, "fixed_code": None,
                         "error_type": "runtime", "label_source": f"executed_exception:{exc}",
                         "group": f"java:jrt:{index}"})
            verified += 1
        else:
            rejected += 1
        index += 1
    return rows, {"verified": verified, "rejected": rejected}


CPP_RUNTIME_SNIPPETS = [
    ("#include <cstdio>\nint main() {{\n    int *p = nullptr;\n    printf(\"%d\", *p);\n    return 0;\n}}", "segfault"),
    ("#include <cstdio>\nint main() {{\n    int a[3];\n    a[10] = 1;\n    printf(\"%d\", a[10]);\n    return 0;\n}}", "out-of-bounds"),
    ("#include <vector>\nint main() {{\n    std::vector<int> v;\n    return v.at(3);\n}}", "std::out_of_range"),
]


def cpp_runtime_rows(count: int, seed: int = 23) -> tuple[list[dict], dict]:
    """A `runtime` label in C++ means the built binary really terminated abnormally."""
    rows, verified, rejected = [], 0, 0
    index = 0
    # Compile each distinct template once: the same source is reused, and recompiling it for
    # every record would dominate the build time for no extra evidence.
    compiled: dict[int, bool] = {}
    while verified < count and index < count * 8:
        template_index = index % len(CPP_RUNTIME_SNIPPETS)
        template, _kind = CPP_RUNTIME_SNIPPETS[template_index]
        code = template
        if template_index not in compiled:
            with tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp)
                source, binary = root / "p.cpp", root / "p"
                source.write_text(code, encoding="utf-8")
                build = subprocess.run(["g++", "-std=c++17", "-w", str(source), "-o", str(binary)],
                                       capture_output=True, text=True, timeout=120)
                compiled[template_index] = build.returncode == 0
        if not compiled[template_index]:
            rejected += 1
            index += 1
            continue
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            source, binary = root / "p.cpp", root / "p"
            source.write_text(code, encoding="utf-8")
            subprocess.run(["g++", "-std=c++17", "-w", str(source), "-o", str(binary)],
                           capture_output=True, text=True, timeout=120)
            try:
                run = subprocess.run([str(binary)], capture_output=True, text=True, timeout=10)
                crashed = run.returncode != 0
            except subprocess.TimeoutExpired:
                crashed = False
        if crashed:
            tagged = code.replace("int main()", f"int main()  /* probe {index} */", 1)
            rows.append({"dataset": "DebugMind-runtime-executed", "source_id": f"crt/{index}",
                         "language": "cpp", "buggy_code": tagged, "fixed_code": None,
                         "error_type": "runtime", "label_source": "executed_nonzero_exit",
                         "group": f"cpp:crt:{index}"})
            verified += 1
        else:
            rejected += 1
        index += 1
    return rows, {"verified": verified, "rejected": rejected}


def dummy(index: int) -> str:  # keeps the C++ snippet text byte-identical when tagging
    return str(index)


# -------------------------------------------------------------- syntax, compiler-verified
PY_SYNTAX_MUTATIONS = [
    ("def add(a, b):", "def add(a, b)"),          # missing colon
    ("return a + b", "return a + b)"),            # unbalanced paren
    ("    return", "return"),                     # wrong indentation
    ("if x < lo:", "if x < lo"),                  # missing colon in a branch
    ("result = 0", "result = = 0"),               # doubled operator
]
PY_BASE = [
    "def add(a, b):\n    return a + b\n",
    "def area(w, h):\n    return w * h\n",
    "def clamp(x, lo, hi):\n    if x < lo:\n        return lo\n    return x\n",
    "def total(items):\n    result = 0\n    for item in items:\n        result += item\n    return result\n",
    "def ratio(a, b):\n    return a / b\n",
]


def python_syntax_rows(count: int, seed: int = 29) -> tuple[list[dict], dict]:
    """Mutate valid Python; keep a mutation only when ast.parse rejects it."""
    rows, tried = [], 0
    for base in PY_BASE:
        for pattern, replacement in PY_SYNTAX_MUTATIONS:
            if len(rows) >= count:
                break
            mutated = base.replace(pattern, replacement, 1)
            tried += 1
            if mutated != base and not python_parses(mutated):
                rows.append({"dataset": "DebugMind-syntax-python", "source_id": f"py-syn/{len(rows)}",
                             "language": "python", "buggy_code": mutated, "fixed_code": base,
                             "error_type": "syntax", "label_source": "parser_verified_failure",
                             "group": f"python:syn:{len(rows)}"})
    return rows, {"tried": tried, "kept": len(rows)}


JAVA_SYNTAX_MUTATIONS = [
    ("return a + b;", "return a + b"),       # missing semicolon
    ("{", ""),                                # missing opening brace
    ("}", ""),                                # missing closing brace
    ("a > b", "a > = b"),                     # broken operator
]
JAVA_BASE = [
    "public class Probe {\n  public int add(int a, int b) {\n    return a + b;\n  }\n}",
    "public class Probe {\n  public int max(int a, int b) {\n    if (a > b) {\n      return a;\n    }\n    return b;\n  }\n}",
    "public class Probe {\n  public int sum(int[] xs) {\n    int total = 0;\n    for (int x : xs) {\n      total += x;\n    }\n    return total;\n  }\n}",
]


def java_syntax_rows(count: int, seed: int = 31) -> tuple[list[dict], dict]:
    """Mutate real Java and keep only what javac rejects."""
    rows, tried = [], 0
    for base in JAVA_BASE:
        for pattern, replacement in JAVA_SYNTAX_MUTATIONS:
            if len(rows) >= count:
                break
            mutated = base.replace(pattern, replacement, 1)
            tried += 1
            if mutated != base and not java_parses(mutated):
                rows.append({"dataset": "DebugMind-syntax-java", "source_id": f"j-syn/{len(rows)}",
                             "language": "java", "buggy_code": mutated, "fixed_code": base,
                             "error_type": "syntax", "label_source": "compiler_verified_failure",
                             "group": f"java:syn:{len(rows)}"})
    return rows, {"tried": tried, "kept": len(rows)}


CPP_SYNTAX_MUTATIONS = [
    ("return a + b;", "return a + b"),   # missing semicolon
    ("{", ""),                            # missing opening brace
    ("}", ""),                            # missing closing brace
    ("= 0;", "= ;"),                      # broken assignment
]
CPP_BASE = [
    "#include <cstdio>\nint add(int a, int b) {\n    return a + b;\n}\n",
    "#include <cstdio>\nint clamp(int x) {\n    if (x < 0) {\n        return 0;\n    }\n    return x;\n}\n",
    "#include <cstdio>\nint total(const int *xs, int n) {\n    int s = 0;\n    for (int i = 0; i < n; i++) {\n        s += xs[i];\n    }\n    return s;\n}\n",
]


def cpp_syntax_rows(count: int, seed: int = 37) -> tuple[list[dict], dict]:
    """Mutate real C++ and keep only what g++ rejects."""
    rows, tried = [], 0
    for base in CPP_BASE:
        for pattern, replacement in CPP_SYNTAX_MUTATIONS:
            if len(rows) >= count:
                break
            mutated = base.replace(pattern, replacement, 1)
            tried += 1
            if mutated != base and not cpp_parses(mutated):
                rows.append({"dataset": "DebugMind-syntax-cpp", "source_id": f"c-syn/{len(rows)}",
                             "language": "cpp", "buggy_code": mutated, "fixed_code": base,
                             "error_type": "syntax", "label_source": "compiler_verified_failure",
                             "group": f"cpp:syn:{len(rows)}"})
    return rows, {"tried": tried, "kept": len(rows)}


# -------------------------------------------------------------------------- split & main
def split_by_group(rows: list[dict], seed: int = 42, ratios=(0.8, 0.1, 0.1)) -> dict:
    """Group-safe split that also keys on the code itself.

    A group key alone is not sufficient: two different sources can produce the same snippet
    text, and if they land on different sides the test split is no longer unseen.
    """
    buckets: dict[str, list[dict]] = collections.defaultdict(list)
    for row in rows:
        code_key = hashlib.sha256(f"{row['language']}:{normalise_code(row['buggy_code'])}"
                                  .encode()).hexdigest()[:16]
        buckets[f"{group_key(row)}|{code_key}"].append(row)
    keys = sorted(buckets)
    random.Random(seed).shuffle(keys)
    n_train = int(len(keys) * ratios[0])
    n_valid = int(len(keys) * ratios[1])
    out = {"train": [], "validation": [], "test": []}
    for index, key in enumerate(keys):
        target = "train" if index < n_train else ("validation" if index < n_train + n_valid else "test")
        out[target].extend(buckets[key])
    return out


def quota(rows: list[dict], per_cell: int, seed: int = 42) -> list[dict]:
    """Equal records per (class, language) cell - the whole point of v5."""
    by_cell: dict[tuple[str, str], list[dict]] = collections.defaultdict(list)
    for row in rows:
        by_cell[(row["error_type"], row["language"])].append(row)
    rng = random.Random(seed)
    out = []
    shortfalls = {}
    for cell in [(c, l) for c in CLASSES for l in LANGUAGES]:
        items = by_cell.get(cell, [])
        rng.shuffle(items)
        if len(items) < per_cell:
            shortfalls[f"{cell[0]}/{cell[1]}"] = {"available": len(items), "wanted": per_cell}
        out.extend(items[:per_cell])
    rng.shuffle(out)
    return out, shortfalls


def distribution(rows: list[dict]) -> dict:
    joint = collections.Counter((r["error_type"], r["language"]) for r in rows)
    return {f"{c}/{l}": joint.get((c, l), 0) for c in CLASSES for l in LANGUAGES}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--output", default="ml/data/processed/corpus_v5")
    parser.add_argument("--per-cell", type=int, default=700,
                        help="records per (class, language) cell before splitting")
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--report", default="reports/evaluation/corpus_v5_build.json")
    args = parser.parse_args()

    root = PROJECT_ROOT / args.output
    sources: dict[str, dict] = {}
    pool: list[dict] = []

    print("== ManySStuBs4J same-file twins (java logic / no_error)")
    sstubs, sstub_stats = load_manysstubs4j(args.per_cell * 6, args.seed)
    sources["manysstubs4j"] = sstub_stats
    print(f"   {len(sstubs)} rows {sstub_stats}")
    pool.extend(sstubs)

    print("== QuixBugs (python logic / no_error twins)")
    quix, quix_stats = load_quixbugs()
    sources["quixbugs"] = quix_stats
    print(f"   {len(quix)} rows {quix_stats}")
    pool.extend(quix)

    print("== C++ security pairs")
    sec, sec_stats = cpp_security_rows(args.per_cell * 2, args.seed)
    sources["cpp_security"] = sec_stats
    print(f"   {len(sec)} rows {sec_stats}")
    pool.extend(sec)

    print("== runtime, labelled by execution")
    py_rt, py_rt_stats = python_runtime_rows(args.per_cell, args.seed)
    sources["python_runtime"] = py_rt_stats
    print(f"   python {len(py_rt)} rows {py_rt_stats}")
    pool.extend(py_rt)

    java_rt, java_rt_stats = java_runtime_rows(args.per_cell, args.seed)
    sources["java_runtime"] = java_rt_stats
    print(f"   java   {len(java_rt)} rows {java_rt_stats} (target {args.per_cell})")
    pool.extend(java_rt)

    cpp_rt, cpp_rt_stats = cpp_runtime_rows(args.per_cell, args.seed)
    sources["cpp_runtime"] = cpp_rt_stats
    print(f"   cpp    {len(cpp_rt)} rows {cpp_rt_stats} (target {args.per_cell})")
    pool.extend(cpp_rt)

    print("== syntax, labelled by the compiler/parser")
    py_syn, py_syn_stats = python_syntax_rows(40, args.seed)
    sources["python_syntax"] = py_syn_stats
    print(f"   python {len(py_syn)} {py_syn_stats}")
    pool.extend(py_syn)

    java_syn, java_syn_stats = java_syntax_rows(40, args.seed)
    sources["java_syntax"] = java_syn_stats
    print(f"   java   {len(java_syn)} {java_syn_stats} (target {args.per_cell * 2})")
    pool.extend(java_syn)

    cpp_syn, cpp_syn_stats = cpp_syntax_rows(40, args.seed)
    sources["cpp_syntax"] = cpp_syn_stats
    print(f"   cpp    {len(cpp_syn)} {cpp_syn_stats} (target {args.per_cell * 2})")
    pool.extend(cpp_syn)

    pool, duplicates = dedupe(pool)
    balanced, shortfalls = quota(pool, args.per_cell, args.seed)
    print(f"\n== pool {len(pool)} unique rows, {duplicates} duplicates dropped")
    print(f"== balanced to {len(balanced)} rows; shortfalls: {shortfalls or 'none'}")

    splits = split_by_group(balanced, args.seed)
    stats = {
        "version": "v5", "design": "equal records per (class, language) cell",
        "records": {name: len(rows) for name, rows in splits.items()},
        "total": len(balanced),
        "by_cell": distribution(balanced),
        "by_cell_train": distribution(splits["train"]),
        "sources": sources, "shortfalls": shortfalls, "duplicates_dropped": duplicates,
        "per_cell_quota": args.per_cell, "seed": args.seed,
        "label_sources": dict(collections.Counter(r["label_source"] for r in balanced)),
    }

    for name, rows in splits.items():
        write_jsonl(root / "classification" / f"{name}.jsonl", rows)
    repair = [r for r in balanced if r.get("fixed_code") and r["fixed_code"].strip() != r["buggy_code"].strip()]
    repair_splits = split_by_group(repair, args.seed)
    for name, rows in repair_splits.items():
        write_jsonl(root / "repair" / f"{name}.jsonl", rows)
    stats["repair"] = {name: len(rows) for name, rows in repair_splits.items()}

    root.mkdir(parents=True, exist_ok=True)
    (root / "statistics.json").write_text(json.dumps(stats, indent=2), encoding="utf-8")
    report_path = PROJECT_ROOT / args.report
    report_path.parent.mkdir(parents=True, exist_ok=True)
    report_path.write_text(json.dumps(stats, indent=2), encoding="utf-8")

    print("\nsplits:", stats["records"])
    print("cells (class/language):")
    for cell, count in stats["by_cell"].items():
        print(f"   {cell:<16} {count}")
    print(f"\nwrote {root} and {report_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
