"""Fold the newly imported Big-Vul rows into a v6 classification corpus.

Why a separate, additive step instead of rebuilding corpus_v5: v5 is what the shipped model
was trained and evaluated on, and rewriting it would silently invalidate every number in the
phase-2 report. v6 is v5 plus what the new datasets contribute, and both stay on disk so the
report can compare them.

What Big-Vul adds, and what it deliberately does not:

  * 4,432 real C/C++ records from 348 projects, each with a CVE and, for 3,693 of them, a CWE.
    The `security` label is therefore grounded in a published advisory rather than a heuristic.
  * It adds **C++ security and C++ no_error only**. Big-Vul cannot supply syntax, runtime or
    logic labels, so it does not fix the class/language confound on its own — it widens the
    C++ side, which was the thinnest cell.
  * `no_error` rows are the pre-fix text of the *non-vulnerable* twin rows, not clean code in
    general. They are marked `label_source: bigvul-cve-cwe` with `cwe: ""` so a later audit can
    tell them apart from the parser-verified clean rows in v5.

Group key includes project + commit so the same file cannot land in train and test.
"""

from __future__ import annotations

import hashlib
import json
import random
from collections import Counter
from pathlib import Path

HERE = Path(__file__).resolve().parent
V5 = HERE / "processed" / "corpus_v5" / "classification"
OUT = HERE / "processed" / "corpus_v6" / "classification"
BIGVUL = HERE / "processed" / "repair_v6" / "bigvul_classification.jsonl"

MAX_CHARS = 6000
SEED = 42


def digest(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8", "replace")).hexdigest()[:16]


def read_jsonl(path: Path) -> list[dict]:
    if not path.is_file():
        return []
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def normalise_v5(row: dict) -> dict:
    return {
        "code": row.get("buggy_code") or row["code"],
        "language": row.get("language"),
        "label": row.get("error_type") or row["label"],
        "group": row.get("group") or f"v5:{digest(row['code'])}",
        "label_source": row.get("label_source", "corpus-v5"),
        "origin": "corpus_v5",
    }


def normalise_bigvul(row: dict) -> dict | None:
    code = (row.get("code") or "").strip()
    if len(code) < 20 or len(code) > MAX_CHARS:
        return None
    # A 40-character fragment with a CVE attached is a line, not a file. The classifier reads
    # whole units, so fragments are dropped rather than padded into something misleading.
    if len(code.splitlines()) < 3:
        return None
    return {
        "code": code,
        "language": "cpp",
        "label": row["label"],
        "group": row["group"],
        "label_source": "bigvul-cve-cwe",
        "origin": "bigvul",
        "cwe": row.get("cwe") or None,
    }


def main() -> int:
    OUT.mkdir(parents=True, exist_ok=True)

    combined: list[dict] = []
    for split in ("train", "validation", "test"):
        for row in read_jsonl(V5 / f"{split}.jsonl"):
            item = normalise_v5(row)
            item["split"] = split
            combined.append(item)
    v5_count = len(combined)

    bigvul_rows = [r for r in (normalise_bigvul(x) for x in read_jsonl(BIGVUL)) if r]
    bigvul_dropped = sum(1 for _ in read_jsonl(BIGVUL)) - len(bigvul_rows)

    # Deduplicate across everything by code text: a Big-Vul snippet that already exists in v5
    # must not be added twice, and must not leak across splits.
    seen = {digest(r["code"]) for r in combined}
    added = 0
    duplicates = 0
    for row in bigvul_rows:
        key = digest(row["code"])
        if key in seen:
            duplicates += 1
            continue
        seen.add(key)
        combined.append(row)
        added += 1

    # Big-Vul arrives without a split. Assign by group so a project cannot span splits.
    groups = sorted({r["group"] for r in combined if r.get("split") is None})
    random.Random(SEED).shuffle(groups)
    assignment = {}
    for index, group in enumerate(groups):
        assignment[group] = "train" if index % 10 < 8 else ("validation" if index % 10 == 8 else "test")
    for row in combined:
        if row.get("split") is None:
            row["split"] = assignment[row["group"]]

    splits = Counter(r["split"] for r in combined)
    for split in ("train", "validation", "test"):
        rows = [r for r in combined if r["split"] == split]
        random.Random(SEED).shuffle(rows)
        with (OUT / f"{split}.jsonl").open("w", encoding="utf-8") as handle:
            for row in rows:
                handle.write(json.dumps(row) + "\n")

    # Leakage check: identical code text must never appear in two splits.
    by_split: dict[str, set[str]] = {}
    for row in combined:
        by_split.setdefault(row["split"], set()).add(digest(row["code"]))
    overlaps = {
        "train_validation": len(by_split.get("train", set()) & by_split.get("validation", set())),
        "train_test": len(by_split.get("train", set()) & by_split.get("test", set())),
        "validation_test": len(by_split.get("validation", set()) & by_split.get("test", set())),
    }

    stats = {
        "base_corpus": "corpus_v5",
        "v5_records": v5_count,
        "bigvul_candidates": len(read_jsonl(BIGVUL)),
        "bigvul_dropped_fragment_or_size": bigvul_dropped,
        "bigvul_duplicates_removed": duplicates,
        "bigvul_added": added,
        "total": len(combined),
        "splits": dict(splits),
        "by_label": dict(Counter(r["label"] for r in combined)),
        "by_language": dict(Counter(r["language"] for r in combined)),
        "by_origin": dict(Counter(r["origin"] for r in combined)),
        "by_label_source": dict(Counter(r["label_source"] for r in combined)),
        "leakage": overlaps,
        "label_language_crosstab": {},
    }

    # The crosstab is the diagnosis from phase 2; it belongs in the stats so any future run
    # can see immediately whether the confound came back.
    for language in ("python", "java", "cpp"):
        stats["label_language_crosstab"][language] = {
            label: sum(1 for r in combined if r["language"] == language and r["label"] == label)
            for label in ("syntax", "runtime", "logic", "security", "no_error")
        }

    (OUT / "statistics.json").write_text(json.dumps(stats, indent=2), encoding="utf-8")

    print(f"v5 records      : {v5_count}")
    print(f"bigvul added    : {added} (dropped {bigvul_dropped} fragments, {duplicates} dupes)")
    print(f"total           : {len(combined)}  splits {dict(splits)}")
    print(f"leakage         : {overlaps}")
    print("\nlabel x language:")
    for language, counts in stats["label_language_crosstab"].items():
        print(f"  {language:<7} {counts}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
