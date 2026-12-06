#!/usr/bin/env python3
"""Audit a classification corpus and write a cleaned, leakage-free copy.

Three defects this fixes, all measured rather than assumed:

1. **Within-split duplicates.** Identical `buggy_code` repeated inside one split inflates the
   apparent size of a class and lets a model memorise rather than generalise.
2. **Cross-split leakage.** If a code hash appears in train *and* test, the test score is
   meaningless. Measured 0 such collisions in corpus_v3plus_verified, and this script keeps
   asserting that rather than trusting it.
3. **Label contradictions.** The same `buggy_code` carried both `security` and `no_error` from
   Devign, whose label is a binary dataset target. Identical code cannot be both, so the group
   is dropped instead of being silently assigned one of the two.

Usage
-----
    python3 ml/data/audit_and_clean_corpus.py \
        --input  ml/data/processed/corpus_v3plus_verified/classification \
        --output ml/data/processed/corpus_v3plus_clean/classification
"""
from __future__ import annotations

import argparse
import collections
import hashlib
import json
from pathlib import Path

SPLITS = ("train", "validation", "test")


def code_hash(record: dict) -> str:
    """Hash the buggy side only: the fixed side is missing for classification-only rows."""
    return hashlib.sha256((record.get("buggy_code") or "").strip().encode("utf-8")).hexdigest()


def read_split(path: Path) -> list[dict]:
    if not path.exists():
        return []
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def audit(splits: dict[str, list[dict]]) -> dict:
    """Measure every defect before any of them is repaired."""
    hashes = {name: [code_hash(r) for r in rows] for name, rows in splits.items()}
    counts = {name: collections.Counter(h) for name, h in hashes.items()}

    duplicates = {
        name: sum(v - 1 for v in counter.values())
        for name, counter in counts.items()
    }

    # Label contradictions are collected corpus-wide: a hash that means two different things in
    # train is just as unusable as one that does so in test.
    labels_by_hash: dict[str, set[str]] = collections.defaultdict(set)
    for rows in splits.values():
        for record in rows:
            labels_by_hash[code_hash(record)].add(record.get("error_type"))
    conflicting = {h for h, labels in labels_by_hash.items() if len(labels) > 1}

    def leaked(a: str, b: str) -> int:
        return len(set(hashes[a]) & set(hashes[b]))

    return {
        "rows": {name: len(rows) for name, rows in splits.items()},
        "unique_code": {name: len(c) for name, c in counts.items()},
        "duplicate_rows": duplicates,
        "label_conflicts": len(conflicting),
        "conflicting_hashes": sorted(conflicting),
        "leakage": {
            "train_test": leaked("train", "test"),
            "train_validation": leaked("train", "validation"),
            "validation_test": leaked("validation", "test"),
        },
        "class_counts": {
            name: dict(collections.Counter(r.get("error_type") for r in rows))
            for name, rows in splits.items()
        },
    }


def clean(splits: dict[str, list[dict]], conflicting: set[str]) -> tuple[dict[str, list[dict]], dict]:
    """Drop contradiction groups, then keep one row per code hash per split, order preserved."""
    kept: dict[str, list[dict]] = {}
    dropped = {"label_conflict": 0, "duplicate": 0}
    for name in SPLITS:
        seen: set[str] = set()
        out: list[dict] = []
        for record in splits.get(name, []):
            h = code_hash(record)
            if h in conflicting:
                dropped["label_conflict"] += 1
                continue
            if h in seen:
                dropped["duplicate"] += 1
                continue
            seen.add(h)
            out.append(record)
        kept[name] = out
    return kept, dropped


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--input", required=True)
    parser.add_argument("--output", required=True)
    args = parser.parse_args()

    source = Path(args.input)
    splits = {name: read_split(source / f"{name}.jsonl") for name in SPLITS}
    if not any(splits.values()):
        print(f"no splits found under {source}", flush=True)
        return 1

    before = audit(splits)
    print("=== BEFORE ===", flush=True)
    for name in SPLITS:
        print(f"  {name:11s} rows={before['rows'][name]:6d} unique={before['unique_code'][name]:6d} "
              f"dups={before['duplicate_rows'][name]:5d}", flush=True)
    print(f"  label conflicts (corpus-wide): {before['label_conflicts']}", flush=True)
    print(f"  leakage: {before['leakage']}", flush=True)

    conflicting = set(before["conflicting_hashes"])
    kept, dropped = clean(splits, conflicting)

    destination = Path(args.output)
    destination.mkdir(parents=True, exist_ok=True)
    for name in SPLITS:
        with (destination / f"{name}.jsonl").open("w", encoding="utf-8") as handle:
            for record in kept[name]:
                handle.write(json.dumps(record, ensure_ascii=False) + "\n")

    after = audit(kept)
    print("\n=== AFTER ===", flush=True)
    for name in SPLITS:
        print(f"  {name:11s} rows={after['rows'][name]:6d} unique={after['unique_code'][name]:6d} "
              f"dups={after['duplicate_rows'][name]:5d}", flush=True)
    print(f"  label conflicts: {after['label_conflicts']}", flush=True)
    print(f"  leakage: {after['leakage']}", flush=True)
    print(f"  dropped: {dropped}", flush=True)

    stats = {
        "source": str(source),
        "before": {k: v for k, v in before.items() if k != "conflicting_hashes"},
        "after": {k: v for k, v in after.items() if k != "conflicting_hashes"},
        "dropped": dropped,
        "totals": {name: after["rows"][name] for name in SPLITS},
        "total_records": sum(after["rows"].values()),
        "class_counts_after": after["class_counts"],
    }
    (destination.parent / "statistics.json").write_text(json.dumps(stats, indent=2), encoding="utf-8")
    print(f"\nwrote {destination} and {destination.parent / 'statistics.json'}", flush=True)

    # A clean corpus that still leaks is not clean; fail rather than report success.
    if any(after["leakage"].values()) or after["label_conflicts"] or any(after["duplicate_rows"].values()):
        print("STILL DIRTY after cleaning — refusing to report success", flush=True)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
