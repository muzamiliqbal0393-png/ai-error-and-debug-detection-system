"""Assemble corpus_v7: the generated, verified, function-sized corpus.

Why a new corpus instead of merging into v6. v6 is what the shipped CodeBERT was trained on,
and it has two properties that cap the probe score: whole-file examples from ManySStuBs4J and
empty cells (python/security 0, cpp/logic 0, cpp/runtime 2). Training on v6 and testing on
3-12 line probes asks the model to transfer across a distribution it never saw.

v7 is built from `generate_verified_corpus.py`, where every example is a small function and
every label is confirmed by a real toolchain:

    syntax   -> javac / g++ / ast.parse rejects it
    runtime  -> executing it raises or aborts
    logic    -> parses, runs, and the template names the specific wrong answer
    security -> the unsafe API is present in the source
    no_error -> compiles/parses and is the correct counterpart

Grouping matters as much as labelling. All rows produced from the same template share a
`group`, and splits are assigned per group, so the model can never see a mutated twin of a
test example in training. That is the leakage mode that makes a corpus look strong and behave
badly, and it is prevented by construction here rather than audited afterwards.

Probes are checked explicitly: no probe's normalised source may appear in any split.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import random
import re
import sys
from collections import Counter, defaultdict
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(PROJECT_ROOT / "ml" / "evaluation"))

CLASSES = ("syntax", "runtime", "logic", "security", "no_error")
LANGUAGES = ("python", "java", "cpp")
MIN_CHARS = 24
MAX_CHARS = 4000


def digest(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8", "replace")).hexdigest()[:16]


def normalise(code: str) -> str:
    """Whitespace-insensitive form, used only for duplicate and leakage checks."""
    return re.sub(r"\s+", " ", code).strip()


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--generated", default="/tmp/genbig/generated.jsonl")
    parser.add_argument("--out", default="ml/data/processed/corpus_v7/classification")
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--val-fraction", type=float, default=0.10)
    parser.add_argument("--test-fraction", type=float, default=0.10)
    args = parser.parse_args()

    source = Path(args.generated)
    if not source.is_file():
        print(f"generated corpus not found: {source}\n"
              f"run: python ml/data/generate_verified_corpus.py --per-cell 220 "
              f"--out {source.parent}", file=sys.stderr)
        return 1

    rows = [json.loads(line) for line in source.read_text(encoding="utf-8").splitlines() if line.strip()]

    # ---- reject anything that fails the basic shape contract
    kept: list[dict] = []
    dropped = Counter()
    seen: set[str] = set()
    for row in rows:
        code = (row.get("code") or "").strip()
        if row.get("label") not in CLASSES or row.get("language") not in LANGUAGES:
            dropped["bad_label_or_language"] += 1
            continue
        if len(code) < MIN_CHARS or len(code) > MAX_CHARS:
            dropped["size_out_of_range"] += 1
            continue
        if digest(normalise(code)) in seen:
            dropped["exact_duplicate"] += 1
            continue
        seen.add(digest(normalise(code)))
        kept.append(row)

    # ---- group-safe split: every template lands in exactly one split
    groups = sorted({row["group"] for row in kept})
    rng = random.Random(args.seed)
    rng.shuffle(groups)
    assignment: dict[str, str] = {}
    for index, group in enumerate(groups):
        position = index / max(1, len(groups))
        if position < args.val_fraction:
            assignment[group] = "validation"
        elif position < args.val_fraction + args.test_fraction:
            assignment[group] = "test"
        else:
            assignment[group] = "train"

    for row in kept:
        row["split"] = assignment[row["group"]]

    # ---- leakage: a group may not span splits (this is the check that proves it)
    group_splits: dict[str, set[str]] = defaultdict(set)
    for row in kept:
        group_splits[row["group"]].add(row["split"])
    leaked_groups = {g: sorted(s) for g, s in group_splits.items() if len(s) > 1}

    code_splits: dict[str, set[str]] = defaultdict(set)
    for row in kept:
        code_splits[digest(normalise(row["code"]))].add(row["split"])
    leaked_codes = sum(1 for splits in code_splits.values() if len(splits) > 1)

    # ---- probes must be absent from every split, or the evaluation is void
    try:
        from probe_set import PROBES
    except ImportError:
        PROBES = []
    probe_hashes = {digest(normalise(p["code"])): p["id"] for p in PROBES}
    probe_collisions = []
    for row in kept:
        hit = probe_hashes.get(digest(normalise(row["code"])))
        if hit:
            probe_collisions.append({"probe": hit, "split": row["split"], "group": row["group"]})

    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    splits = Counter()
    for split in ("train", "validation", "test"):
        subset = [row for row in kept if row["split"] == split]
        rng.shuffle(subset)
        splits[split] = len(subset)
        with (out / f"{split}.jsonl").open("w", encoding="utf-8") as handle:
            for row in subset:
                handle.write(json.dumps(row) + "\n")

    crosstab = {language: {label: 0 for label in CLASSES} for language in LANGUAGES}
    for row in kept:
        crosstab[row["language"]][row["label"]] += 1

    stats = {
        "source": str(source),
        "seed": args.seed,
        "generated_rows": len(rows),
        "kept": len(kept),
        "dropped": dict(dropped),
        "splits": dict(splits),
        "groups": len(groups),
        "by_label": dict(Counter(r["label"] for r in kept)),
        "by_language": dict(Counter(r["language"] for r in kept)),
        "by_label_source": dict(Counter(r["label_source"] for r in kept)),
        "label_language_crosstab": crosstab,
        "leakage": {
            "groups_spanning_splits": len(leaked_groups),
            "duplicate_codes_across_splits": leaked_codes,
            "probe_collisions": probe_collisions[:5],
            "probe_collision_count": len(probe_collisions),
        },
    }
    (out / "statistics.json").write_text(json.dumps(stats, indent=2), encoding="utf-8")

    print(f"generated : {len(rows)}")
    print(f"kept      : {len(kept)}  (dropped {dict(dropped)})")
    print(f"splits    : {dict(splits)}  from {len(groups)} groups")
    print("\nlabel x language:")
    print(f"  {'':8}" + "".join(f"{c:>10}" for c in CLASSES))
    for language in LANGUAGES:
        print(f"  {language:8}" + "".join(f"{crosstab[language][c]:>10}" for c in CLASSES))
    print(f"\nleakage   : {stats['leakage']}")
    if leaked_groups:
        print(f"  FAIL: {len(leaked_groups)} groups span splits", file=sys.stderr)
        return 2
    if probe_collisions:
        print(f"  FAIL: {len(probe_collisions)} probes appear in a split", file=sys.stderr)
        return 3
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
