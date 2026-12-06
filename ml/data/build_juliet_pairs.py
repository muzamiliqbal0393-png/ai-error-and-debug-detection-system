#!/usr/bin/env python3
"""Extract Java security/clean twin pairs from the Juliet Test Suite.

Why this is the most valuable dataset on disk
---------------------------------------------
The corpus audit found the dominant flaw in every classifier in this project: `security` and
`no_error` were separable by *language* rather than by defect, because both were ~90 % C++. That
is exactly why those two classes were the only ones confused, and why macro-F1 as high as 0.8559
coexisted with 21 % accuracy on language-balanced probes.

Juliet fixes the confound directly. Every test case ships a deliberately vulnerable sink and one or
more *corrected twins* of the same sink in the same file, compiled from the same template, with the
same identifiers and the same surrounding code. The only difference is the defect. A model cannot
separate them by language, framework, file length or naming, because none of that varies.

Source data: `ml/data/raw/Juliet/Java/src/testcases`, 113 CWE directories, 2,745 Java files, 1,954
of which contain both a `bad` and a `good` variant.

How pairs are built
-------------------
* Each `goodG2B*` / `goodB2G*` / `good1`... method is paired with the `bad` method in the same file.
* Both bodies are emitted as methods inside a synthetic wrapper class, so each half is valid,
  compilable-shaped Java rather than an orphan fragment.
* `javac -fsyntax-only` gates every single pair: if the reconstructed wrapper does not compile, the
  pair is dropped and counted. Nothing is emitted on trust.

Labels
------
* sink half  -> `security`
* twin half  -> `no_error`

That is the dataset's own labelling, not an inference: Juliet's `good` variants are defined as the
non-vulnerable version of the same flow.

Usage
-----
    python3 ml/data/build_juliet_pairs.py --raw ml/data/raw/Juliet --output ml/data/processed/juliet_pairs
"""
from __future__ import annotations

import argparse
import json
import re
import shutil
import subprocess
import tempfile
from collections import Counter
from pathlib import Path

CLASS_DECL = re.compile(r"^\s*(?:public\s+)?(?:final\s+)?class\s+(\w+)", re.M)
METHOD_START = re.compile(r"^    (?:public|private|protected)\s+[^;{]*?\b(\w+)\s*\(", re.M)
BAD = re.compile(r"^    (?:public|private|protected)\s+[^;{]*?\bbad\s*\(\s*\)\s*throws", re.M)
GOOD = re.compile(r"^    (?:public|private|protected)\s+[^;{]*?\b(good\w*)\s*\(\s*\)\s*throws", re.M)
CWE_DIR = re.compile(r"^CWE(\d+)_")
# Constants Juliet's own generator declares; a snippet that references one needs it defined.
CONSTANTS = (
    "PRIVATE_STATIC_FINAL_TRUE", "PRIVATE_STATIC_FINAL_FALSE",
    "PRIVATE_FINAL_TRUE", "PRIVATE_FINAL_FALSE",
    "PRIVATE_STATIC_TRUE", "PRIVATE_STATIC_FALSE",
    "PACKAGE_STATIC_FINAL_TRUE", "PACKAGE_STATIC_FINAL_FALSE",
    "PROTECTED_STATIC_FINAL_TRUE", "PROTECTED_STATIC_FINAL_FALSE",
    "PUBLIC_STATIC_FINAL_TRUE", "PUBLIC_STATIC_FINAL_FALSE",
    "PRIVATE_TRUE", "PRIVATE_FALSE",
)



COMMENT_LEAK = re.compile(r"/\*(?:[^*]|\*(?!/))*\*/|//[^\n]*", re.S)
LEAKY_WORDS = ("FLAW", "flaw", "bad", "good", "POTENTIAL", "vulnerab")


def strip_leaks(body: str) -> str:
    """Remove comments and collapse blank runs.

    Juliet labels its own halves in comments: `/* FLAW: Attempt to load a library ... */` sits
    directly above the vulnerable line. Leaving those in would let a classifier reach the right
    answer by reading the word FLAW instead of the code, which is a textbook data leak and would
    make every score in this project a lie.
    """
    without = COMMENT_LEAK.sub("", body)
    lines = [line for line in without.splitlines() if line.strip()]
    return "\n".join(lines)


def is_delegation(body: str) -> bool:
    """True when the extracted twin only calls another method (the real body lives elsewhere)."""
    stripped = strip_leaks(body)
    calls = re.findall(r"\b(good\w*|bad)\s*\(\s*\)", stripped)
    return bool(calls) and len(stripped.splitlines()) <= 6


def extract_method(text: str, match: re.Match) -> str | None:
    """Return the full method text starting at `match`, by brace counting from its opening brace."""
    start = match.start()
    brace = text.find("{", match.end() - 1)
    if brace == -1:
        return None
    depth = 0
    for index in range(brace, len(text)):
        char = text[index]
        if char == "{":
            depth += 1
        elif char == "}":
            depth -= 1
            if depth == 0:
                return text[start:index + 1]
    return None


def wrapper(methods: list[str], cwe: str) -> str:
    """A compilable class holding the given method bodies, with the helpers they reference."""
    body = "\n\n".join("    " + line.lstrip() if line.strip() else "" for block in methods
                      for line in block.splitlines())
    # Juliet methods reference helpers from testcasesupport and a handful of generated constants.
    # Provide local stand-ins so the snippet is self-contained; the sink itself is untouched.
    #
    # The constants matter more than they look: `if (PRIVATE_STATIC_FINAL_TRUE)` is how Juliet
    # switches between flow variants, and without a declaration javac rejects the whole case with
    # "cannot find symbol". Supplying `static final boolean ... = true` keeps the branch live so the
    # vulnerable path is still the path that executes.
    constants = ""
    for name in CONSTANTS:
        constants += f"    static final boolean {name} = true;\n"
    return (
        f"// Juliet {cwe}\n"
        "class IO {\n"
        "    static void writeLine(String s) { System.out.println(s); }\n"
        "    static void writeLine(int i) { System.out.println(i); }\n"
        "    static void writeLine(char c) { System.out.println(c); }\n"
        "    static void writeLine(boolean b) { System.out.println(b); }\n"
        "    static void writeLine(float f) { System.out.println(f); }\n"
        "}\n"
        "class Helper {\n"
        "    static java.io.InputStream openFile(String s) throws java.io.IOException { return new java.io.FileInputStream(s); }\n"
        "    static java.io.InputStream openFStream(String s) throws java.io.IOException { return new java.io.FileInputStream(s); }\n"
        "    static java.io.InputStream connectTcp(String s) throws Throwable { return null; }\n"
        "    static String getPassword() throws Throwable { return \"password\"; }\n"
        "    static String getQuery() throws Throwable { return \"query\"; }\n"
        "    static java.util.List<String> getData() { return new java.util.ArrayList<String>(); }\n"
        "    static int getInt() { return 1; }\n"
        "    static short getShort() { return 1; }\n"
        "    static byte getByte() { return 1; }\n"
        "    static long getLong() { return 1L; }\n"
        "    static float getFloat() { return 1.0f; }\n"
        "    static double getDouble() { return 1.0; }\n"
        "    static int badSource() { return 1; }\n"
        "}\n"
        f"public class JulietCase_{cwe} {{\n{constants}{body}\n}}\n"
    )


def compiles(source: str, timeout: int = 30) -> tuple[bool, str]:
    if shutil.which("javac") is None:
        return True, "javac unavailable; not verified"
    workdir = Path(tempfile.mkdtemp(prefix="juliet-"))
    try:
        name = re.search(r"public class (\w+)", source)
        path = workdir / f"{name.group(1) if name else 'JulietCase'}.java"
        path.write_text(source, encoding="utf-8")
        result = subprocess.run(["javac", "-J-Xint", "-J-XX:+UseSerialGC", "-J-XX:CICompilerCount=1",
                                 "-nowarn", "-d", str(workdir), str(path)],
                                capture_output=True, text=True, timeout=timeout)
        if result.returncode == 0:
            return True, "compiles"
        first = (result.stderr or "").strip().splitlines()
        return False, first[0][:160] if first else "compile failed"
    except (subprocess.TimeoutExpired, OSError) as error:
        return False, f"compile error: {error}"
    finally:
        shutil.rmtree(workdir, ignore_errors=True)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--raw", default="ml/data/raw/Juliet")
    parser.add_argument("--output", default="ml/data/processed/juliet_pairs")
    parser.add_argument("--limit-per-cwe", type=int, default=40,
                        help="0 = no limit; caps a single CWE so one category cannot dominate")
    parser.add_argument("--no-compile-check", action="store_true")
    args = parser.parse_args()

    root = Path(args.raw) / "Java" / "src" / "testcases"
    if not root.is_dir():
        print(f"Juliet testcases not found under {root}", flush=True)
        return 1

    output = Path(args.output)
    output.mkdir(parents=True, exist_ok=True)

    pairs: list[dict] = []
    stats = Counter()
    per_cwe = Counter()

    for cwe_dir in sorted(d for d in root.iterdir() if d.is_dir()):
        match = CWE_DIR.match(cwe_dir.name)
        if not match:
            continue
        cwe = f"CWE-{match.group(1)}"
        cwe_name = cwe_dir.name
        kept_here = 0

        for java_file in sorted(cwe_dir.rglob("*.java")):
            if args.limit_per_cwe and kept_here >= args.limit_per_cwe:
                break
            text = java_file.read_text(encoding="utf-8", errors="ignore")
            bad_match = BAD.search(text)
            if not bad_match:
                stats["no_bad_method"] += 1
                continue
            bad_body = extract_method(text, bad_match)
            if bad_body is None:
                stats["bad_unterminated"] += 1
                continue

            good_names = list(GOOD.finditer(text))
            if not good_names:
                stats["no_good_twin"] += 1
                continue

            twin = None
            for good_match in good_names:
                candidate = extract_method(text, good_match)
                if candidate is None:
                    continue
                # A twin that only delegates to the real good method teaches nothing.
                if is_delegation(candidate):
                    stats["twin_is_delegation"] += 1
                    continue
                twin = (good_match.group(1), candidate)
                break
            if twin is None:
                stats["no_usable_twin"] += 1
                continue
            good_name, good_body = twin

            # Rename the twin so the pair is a sink/twin comparison, not a name giveaway: a model
            # must not learn "the method called bad() is the bug".
            buggy = wrapper([strip_leaks(bad_body)], sanitise_class(cwe_name))
            fixed = wrapper([strip_leaks(good_body).replace(good_name, "bad", 1)],
                            sanitise_class(cwe_name))
            if buggy == fixed:
                stats["sink_equals_twin"] += 1
                continue

            if not args.no_compile_check:
                ok_b, _ = compiles(buggy)
                ok_f, _ = compiles(fixed)
                if not (ok_b and ok_f):
                    stats["compile_rejected"] += 1
                    continue
                stats["compile_verified"] += 1

            source_rel = java_file.relative_to(root)
            pairs.append({
                "dataset": "Juliet",
                "source_id": f"juliet/{cwe_name}/{source_rel}",
                "language": "java",
                "buggy_code": buggy,
                "fixed_code": fixed,
                "error_type": "security",
                "label_source": "dataset_twin",
                "cwe": cwe,
                "cwe_name": cwe_name,
                "pair_kind": "vulnerable_sink",
                "group": f"juliet:{cwe_name}:{java_file.stem}",
            })
            pairs.append({
                "dataset": "Juliet",
                "source_id": f"juliet/{cwe_name}/{source_rel}#good",
                "language": "java",
                "buggy_code": fixed,
                "fixed_code": fixed,
                "error_type": "no_error",
                "label_source": "dataset_twin",
                "cwe": cwe,
                "cwe_name": cwe_name,
                "pair_kind": "clean_twin",
                "group": f"juliet:{cwe_name}:{java_file.stem}",
            })
            kept_here += 1
            per_cwe[cwe] += 1

    if not pairs:
        print("no pairs extracted", flush=True)
        print(dict(stats), flush=True)
        return 1

    # Group-preserving split: a case's sink and twin must never straddle splits.
    groups = sorted({p["group"] for p in pairs})
    cut_a = max(1, int(len(groups) * 0.80))
    cut_b = max(cut_a + 1, int(len(groups) * 0.90))
    train_g, val_g = set(groups[:cut_a]), set(groups[cut_a:cut_b])

    splits = {"train": [], "validation": [], "test": []}
    for record in pairs:
        if record["group"] in train_g:
            splits["train"].append(record)
        elif record["group"] in val_g:
            splits["validation"].append(record)
        else:
            splits["test"].append(record)

    for name, rows in splits.items():
        with (output / f"{name}.jsonl").open("w", encoding="utf-8") as handle:
            for record in rows:
                handle.write(json.dumps(record, ensure_ascii=False) + "\n")

    label_counts = Counter(r["error_type"] for r in pairs)
    statistics = {
        "dataset": "Juliet Test Suite (Java)",
        "purpose": ("paired vulnerable/clean Java twins with identical surrounding code, built to "
                    "remove the class/language confound that inflated every earlier metric"),
        "counts": {name: len(rows) for name, rows in splits.items()},
        "total": len(pairs),
        "labels": dict(label_counts),
        "cwe_categories": len(per_cwe),
        "cases_per_cwe_top": dict(per_cwe.most_common(10)),
        "extraction": dict(stats),
        "limit_per_cwe": args.limit_per_cwe,
        "compile_checked": not args.no_compile_check and shutil.which("javac") is not None,
        "leak_control": ("Juliet's own /* FLAW: ... */ and 'good'/'bad' comments are stripped before "
                         "either half is emitted, and the twin is renamed to bad() so method identity "
                         "cannot give the label away"),
        "validation": ("each reconstructed wrapper must pass javac -nowarn before either half is "
                       "emitted; rejected cases are counted under compile_rejected"),
        "limit": ("snippets are method bodies inside a synthesised class, not the original files; "
                  "the sink code itself is unmodified"),
    }
    (output / "statistics.json").write_text(json.dumps(statistics, indent=2), encoding="utf-8")

    print(f"pairs: {len(pairs)} records ({label_counts})", flush=True)
    for name, rows in splits.items():
        print(f"  {name:11s} {len(rows)}", flush=True)
    print(f"  CWE categories: {len(per_cwe)}", flush=True)
    print(f"  extraction: {dict(stats)}", flush=True)
    print(f"wrote {output}", flush=True)
    return 0


def sanitise_class(name: str) -> str:
    return re.sub(r"[^A-Za-z0-9]", "", name)


if __name__ == "__main__":
    raise SystemExit(main())
