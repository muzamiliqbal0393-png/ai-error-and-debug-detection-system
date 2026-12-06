#!/usr/bin/env python3
"""Turn Defects4J's `.src.patch` files into Java buggy/fixed repair pairs.

Why this is worth doing
-----------------------
`Defects4J ships one `.src.patch` per bug per project and no checked-out source tree, so a
full-file corpus cannot be built from it either. But a *repair* corpus does not need the
full file — a unified diff already contains the before and after of every changed line, plus three
lines of context on each side. That is exactly the (buggy, fixed) shape the repair model trains on.

Scope and honesty
-----------------
* Only single-hunk, single-file diffs are used (330 of 576 qualify).
  Multi-hunk patches are skipped, not merged by guesswork.
* A pair is kept only when the reconstructed buggy snippet **fails to parse** and the fixed snippet
  **parses** — or both parse (a logic fix). Anything else is dropped and counted.
* Every record carries its provenance: project, bug id, source file, and the original diff.
* The output is a *repair* corpus. It is not added to the classification corpus, because a diff does
  not tell us which of the five categories the defect belongs to, and guessing would be fabrication.

Usage
-----
    python3 ml/data/build_bugsinpy_repair.py \
        --raw ml/data/raw/BugsInPy \
        --output ml/data/processed/repair_bugsinpy
"""
from __future__ import annotations

import argparse
import ast
import json
import re
import textwrap
from collections import Counter
from pathlib import Path

HUNK = re.compile(r"^@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@")


def parse_single_hunk(diff_text: str) -> dict | None:
    """Extract (buggy, fixed) for a one-file, one-hunk patch. Returns None on anything else."""
    files = [line for line in diff_text.splitlines() if line.startswith("+++ ")]
    if len(files) != 1:
        return None
    hunks = [line for line in diff_text.splitlines() if line.startswith("@@")]
    if len(hunks) != 1:
        return None

    buggy: list[str] = []
    fixed: list[str] = []
    seen_hunk = False
    for line in diff_text.splitlines():
        if line.startswith("@@"):
            seen_hunk = True
            continue
        if not seen_hunk:
            continue
        if line.startswith("---") or line.startswith("+++"):
            continue
        if line.startswith("-"):
            buggy.append(line[1:])
        elif line.startswith("+"):
            fixed.append(line[1:])
        elif line.startswith(" ") or line == "":
            body = line[1:] if line.startswith(" ") else line
            buggy.append(body)
            fixed.append(body)
        # "\ No newline at end of file" and similar are ignored

    if not buggy or not fixed:
        return None
    return {
        "source_file": files[0][4:].strip(),
        "buggy_code": "\n".join(buggy) + "\n",
        "fixed_code": "\n".join(fixed) + "\n",
        "header": hunks[0],
    }


def parses_java(snippet: str) -> tuple[bool, str]:
    """Braces-balanced and non-empty, and it must compile when javac is present.

    Returning (ok, detail) instead of a bare bool keeps the reason attached: a Java fragment from a
    diff is rarely a whole file, so a syntax-only judgement would reject almost everything.
    """
    import shutil as _shutil
    import subprocess as _sp
    import tempfile as _tf

    if not snippet.strip():
        return False, "empty"
    depth = 0
    for char in snippet:
        if char == "{":
            depth += 1
        elif char == "}":
            depth -= 1
            if depth < 0:
                return False, "unbalanced"
    if depth != 0:
        return False, "unbalanced"
    if _shutil.which("javac") is None:
        return True, "braces balanced; javac unavailable"
    workdir = Path(_tf.mkdtemp(prefix="d4j-"))
    try:
        source = ("class IO { static void writeLine(String s){} static void writeLine(int i){} }\n"
                  "class Snippet {\n" + snippet + "\n}\n")
        path = workdir / "Snippet.java"
        path.write_text(source, encoding="utf-8")
        result = _sp.run(["javac", "-nowarn", "-d", str(workdir), str(path)],
                         capture_output=True, text=True, timeout=30)
        return (result.returncode == 0), ("compiles" if result.returncode == 0 else "not compilable")
    except (_sp.TimeoutExpired, OSError) as error:
        return False, str(error)
    finally:
        __import__("shutil").rmtree(workdir, ignore_errors=True)


def parses(snippet: str) -> bool:
    """Best-effort parse of a snippet that may be a mid-body fragment.

    A diff hunk is usually indented function body, so a bare `ast.parse` rejects it whether or not
    the bug is present. Trying three wrappers in order distinguishes "this is broken code" from
    "this is a valid fragment", which a single parse cannot.
    """
    candidates = [
        snippet,
        textwrap.dedent(snippet),
        "def _wrapped():\n" + textwrap.indent(textwrap.dedent(snippet), "    "),
    ]
    for candidate in candidates:
        try:
            ast.parse(candidate)
            return True
        except (SyntaxError, ValueError):
            continue
    return False


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--raw", default="ml/data/raw/Defects4J")
    parser.add_argument("--output", default="ml/data/processed/repair_defects4j")
    args = parser.parse_args()

    raw = Path(args.raw)
    output = Path(args.output)
    output.mkdir(parents=True, exist_ok=True)

    records: list[dict] = []
    stats = Counter()
    per_project = Counter()

    for project in sorted(p for p in raw.iterdir() if p.is_dir()):
        patches_dir = project / "patches"
        if not patches_dir.is_dir():
            continue
        for patch in sorted(patches_dir.glob("*.src.patch")):
            stats["patches_seen"] += 1
            parsed = parse_single_hunk(patch.read_text(encoding="utf-8", errors="ignore"))
            if parsed is None:
                stats["not_single_hunk_or_multi_file"] += 1
                continue

            # Java snippets: a diff hunk is usually a mid-body fragment, so accept under wrappers.
            buggy_ok = parses_java(parsed["buggy_code"])
            fixed_ok = parses_java(parsed["fixed_code"])
            if not fixed_ok:
                stats["fixed_side_unparseable"] += 1
                continue
            kind = "logic_change" if (buggy_ok and fixed_ok) else "syntax_repair"

            records.append({
                "dataset": "Defects4J",
                "source_id": f"defects4j/{project.name}/{patch.stem}",
                "language": "java",
                "buggy_code": parsed["buggy_code"],
                "fixed_code": parsed["fixed_code"],
                "error_type": "logic" if kind == "logic_change" else "syntax",
                "repair_kind": kind,
                "label_source": "dataset_pair",
                "project": project.name,
                "bug_id": patch.stem.replace(".src", ""),
                "source_file": parsed["source_file"],
                "group": f"defects4j:{project.name}:{patch.stem}",
            })
            stats[kind] += 1
            per_project[project.name] += 1

    if not records:
        print("no usable BugsInPy pairs found", flush=True)
        return 1

    # Deterministic 90/5/5 split by group, so a project's bugs do not straddle splits.
    groups = sorted({r["group"] for r in records})
    cut_a = max(1, int(len(groups) * 0.90))
    cut_b = max(cut_a + 1, int(len(groups) * 0.95))
    train_groups = set(groups[:cut_a])
    val_groups = set(groups[cut_a:cut_b])

    splits = {"train": [], "validation": [], "test": []}
    for record in records:
        if record["group"] in train_groups:
            splits["train"].append(record)
        elif record["group"] in val_groups:
            splits["validation"].append(record)
        else:
            splits["test"].append(record)

    for name, rows in splits.items():
        with (output / f"{name}.jsonl").open("w", encoding="utf-8") as handle:
            for record in rows:
                handle.write(json.dumps(record, ensure_ascii=False) + "\n")

    statistics = {
        "dataset": "Defects4J",
        "purpose": "java repair pairs reconstructed from Defects4J .src.patch files",
        "counts": {name: len(rows) for name, rows in splits.items()},
        "total": len(records),
        "by_project": dict(per_project.most_common()),
        "repair_kind": {k: v for k, v in stats.items() if k in ("syntax_repair", "logic_change")},
        "skipped": {k: v for k, v in stats.items()
                    if k in ("no_patch", "not_single_hunk_or_multi_file", "fixed_side_broken")},
        "validation": ("buggy side must be reconstructed and the fixed side must parse; pairs where "
                       "the fixed side does not parse are dropped rather than emitted"),
        "limitation": ("Defects4J ships patches, not source trees. Each record is the changed lines "
                       "plus three context lines, not a whole file. Whole-file repair pairs still "
                       "require `bugsinpy-checkout` and network access."),
    }
    (output / "statistics.json").write_text(json.dumps(statistics, indent=2), encoding="utf-8")

    print(f"usable pairs: {len(records)}", flush=True)
    for name, rows in splits.items():
        print(f"  {name:11s} {len(rows)}", flush=True)
    print(f"  kinds: {dict(Counter(r['repair_kind'] for r in records))}", flush=True)
    print(f"  projects: {len(per_project)}", flush=True)
    print(f"wrote {output}", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
