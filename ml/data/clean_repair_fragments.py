#!/usr/bin/env python3
"""Strip diff artefacts from repair snippets so their syntax validity can be measured fairly.

The problem
-----------
A unified diff hunk starts wherever the change happens, which is often mid-comment or mid-expression.
The reconstruction in build_bugsinpy_repair.py / build_defects4j_repair.py keeps the three context
lines above and below, so a snippet can legitimately begin with `     */` or `        }`.

That snippet is a valid *fragment* of a program but is not a whole file, so scoring it with
`ast.parse` or `javac` reports "invalid" for a reason that has nothing to do with the model. Two
exact-match predictions in the last evaluation were marked `syntax_valid: False` purely because they
started inside a block comment.

What this does
--------------
* Drops leading lines that are comment continuations (`*/`, `* ...`) or unbalanced closers (`}`, `)`)
  before the first real statement.
* Drops trailing lines that leave a bracket or a string open.
* Rewrites both the buggy and fixed side of a pair, so training and evaluation agree.

It does **not** invent code, join hunks, or fabricate missing lines. A pair that cannot be cleaned
into a statement-aligned fragment is dropped and counted.

Usage
-----
    python3 ml/data/clean_repair_fragments.py \
        --input ml/data/processed/repair_v6_new \
        --output ml/data/processed/repair_v6_clean
"""
from __future__ import annotations

import argparse
import json
import re
from collections import Counter
from pathlib import Path

# A leading line that is only a comment tail, or only closing brackets.
COMMENT_TAIL = re.compile(r"^\s*(\*/|\*[^/]|\*/.*)$")
CLOSER_ONLY = re.compile(r"^\s*[}\])]+\s*[;,]?\s*$")


def strip_leading_artifacts(lines: list[str]) -> list[str]:
    index = 0
    while index < len(lines):
        line = lines[index]
        if not line.strip():
            index += 1
            continue
        if COMMENT_TAIL.match(line) or CLOSER_ONLY.match(line):
            index += 1
            continue
        break
    return lines[index:]


def balanced(lines: list[str]) -> bool:
    text = "\n".join(lines)
    if text.count("(") != text.count(")") or text.count("{") != text.count("}") \
            or text.count("[") != text.count("]"):
        return False
    if text.count('"') % 2:
        return False
    return True


def trim_trailing(lines: list[str]) -> list[str]:
    """Drop trailing lines until brackets balance, so the snippet ends at a statement boundary."""
    while lines and not balanced(lines):
        lines = lines[:-1]
    return lines


def clean(code: str) -> str | None:
    lines = code.splitlines()
    lines = strip_leading_artifacts(lines)
    lines = trim_trailing(lines)
    if not lines or len(lines) < 2:
        return None
    return "\n".join(lines) + "\n"


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--input", default="ml/data/processed/repair_v6_new")
    parser.add_argument("--output", default="ml/data/processed/repair_v6_clean")
    args = parser.parse_args()

    source = Path(args.input)
    output = Path(args.output)
    output.mkdir(parents=True, exist_ok=True)

    stats = Counter()
    counts = {}
    for split in ("train", "validation", "test"):
        path = source / f"{split}.jsonl"
        if not path.exists():
            continue
        kept = []
        for line in path.read_text(encoding="utf-8").splitlines():
            if not line.strip():
                continue
            row = json.loads(line)
            stats["seen"] += 1
            buggy = clean(row["buggy_code"])
            fixed = clean(row["fixed_code"])
            if buggy is None or fixed is None:
                stats["dropped_uncleanable"] += 1
                continue
            if buggy == fixed:
                stats["dropped_identical_after_clean"] += 1
                continue
            changed = sum(1 for a, b in zip(buggy.splitlines(), fixed.splitlines()) if a != b)
            if changed == 0:
                stats["dropped_no_line_difference"] += 1
                continue
            row["buggy_code"] = buggy
            row["fixed_code"] = fixed
            row["fragment_cleaned"] = True
            stats["kept"] += 1
            kept.append(row)
        with (output / f"{split}.jsonl").open("w", encoding="utf-8") as handle:
            for row in kept:
                handle.write(json.dumps(row, ensure_ascii=False) + "\n")
        counts[split] = len(kept)

    statistics = {
        "source": str(source),
        "counts": counts,
        "total": sum(counts.values()),
        "cleaning": dict(stats),
        "why": ("diff hunks start mid-comment or mid-block; scoring such a snippet with a whole-file "
                "parser reports 'invalid' for a reason unrelated to the model. Leading comment tails "
                "and unbalanced closers are removed, trailing lines are trimmed until brackets "
                "balance."),
        "guarantee": "no line is invented; a pair that cannot be cleaned is dropped and counted",
    }
    (output / "statistics.json").write_text(json.dumps(statistics, indent=2), encoding="utf-8")

    print(f"kept {counts}  (total {sum(counts.values())})")
    print(f"cleaning: {dict(stats)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
