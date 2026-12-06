"""Build a repair corpus from pairs that are real code, then judge it honestly.

The previous CodeT5 run trained on corpus v2's repair split, which was dominated by
CodeXGLUE rows whose identifiers are masked (`METHOD_1`, `VAR_2`). A model trained on those
learns to emit `TYPE_1 METHOD_1 ( ... )` - which is why `codet5-v2` reproduced its input
verbatim and `codet5-v3` duplicated a line instead of fixing it.

This builder keeps only pairs where both sides are real, parseable code, and it separates
the two very different jobs that were mixed together before:

* **refinement pairs** - buggy and fixed are nearly identical (1-3 edits). These are what a
  small seq2seq model can plausibly learn.
* **rewrite pairs** - fixed is a full reimplementation. Kept out of training, reported.

Every pair is verified with the same parser the product uses (`ast.parse`, `javac`,
`g++ -fsyntax-only`) so a "fix" that does not even parse never reaches the trainer.

Usage:
    python ml/data/build_repair_corpus.py --output ml/data/processed/repair_v5
"""

from __future__ import annotations

import argparse
import collections
import difflib
import hashlib
import json
import random
import re
import subprocess
import tempfile
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[2]
RAW = PROJECT_ROOT / "ml" / "data" / "raw"

PLACEHOLDER = re.compile(r"\b(?:METHOD|TYPE|VARIABLE|VAR|FIELD|CLASS|FUNC|OTHER)_\d+\b")

# The single-line sstub edit is wrapped in a method body so the fragment becomes a whole
# compilation unit. Both sides must compile or the pair is dropped.
# str.format needs doubled braces; keeping them single made every candidate raise
# ValueError and the builder silently keep zero pairs.
WRAPPER = ("class Wrapper {{\n  void m() {{\n    int value = 0; Object node = null; int count = 0;\n"
           "    Object aValue = null; Object result = null;\n    {}\n  }}\n}}")


def write_jsonl(path: Path, rows: list[dict]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8") as handle:
        for row in rows:
            handle.write(json.dumps(row, ensure_ascii=False) + "\n")


# ------------------------------------------------------------------------ verification
def python_parses(code: str) -> bool:
    import ast
    try:
        ast.parse(code)
        return True
    except Exception:
        return False


_JAVA_CACHE: dict[str, tuple[bool, str]] = {}


def _java_filename(code: str) -> tuple[str, str]:
    """javac requires the file to be named after its public class.

    Getting this wrong made every `public class Foo` snippet look like a compile failure,
    which would have silently poisoned the corpus and the probe audit.
    """
    match = re.search(r"\bpublic\s+(?:final\s+|abstract\s+)?(?:class|interface|enum)\s+(\w+)", code)
    if match:
        return f"{match.group(1)}.java", match.group(1)
    match = re.search(r"\bclass\s+(\w+)", code)
    if match:
        return f"{match.group(1)}.java", match.group(1)
    return "Snippet.java", "Snippet"


def java_parses(code: str, timeout: int = 60) -> tuple[bool, str]:
    """Returns (parses, javac message). Cached: the same snippet appears many times."""
    key = hashlib.sha256(code.encode()).hexdigest()[:20]
    if key in _JAVA_CACHE:
        return _JAVA_CACHE[key]
    body = code if re.search(r"\bclass\s+\w+", code) else f"class Snippet {{\n{code}\n}}"
    filename, _class = _java_filename(body)
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / filename
        path.write_text(body, encoding="utf-8")
        proc = subprocess.run(["javac", "-nowarn", "-proc:none", "-d", str(Path(tmp) / "out"), str(path)],
                              capture_output=True, text=True, timeout=timeout)
        _JAVA_CACHE[key] = (proc.returncode == 0, proc.stderr.strip()[:300])
    return _JAVA_CACHE[key]


_CPP_CACHE: dict[str, bool] = {}


def cpp_parses(code: str, timeout: int = 60) -> bool:
    key = hashlib.sha256(code.encode()).hexdigest()[:20]
    if key in _CPP_CACHE:
        return _CPP_CACHE[key]
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "s.cpp"
        path.write_text(code, encoding="utf-8")
        proc = subprocess.run(["g++", "-std=c++17", "-fsyntax-only", "-w", str(path)],
                              capture_output=True, text=True, timeout=timeout)
        _CPP_CACHE[key] = proc.returncode == 0
    return _CPP_CACHE[key]


def java_parses_batch(snippets: list[str], offset: int = 0, timeout: int = 900) -> list[bool]:
    """Verify many Java snippets with a handful of javac invocations.

    One `javac` per candidate is ~1.5 s on this machine, which made a few thousand
    candidates take hours. javac accepts many files at once, so this compiles them in
    batches and reads the failures off stderr.
    """
    results = [False] * len(snippets)
    chunk = 150
    pending = [(i, text) for i, text in enumerate(snippets) if text and text.strip()]
    for start in range(0, len(pending), chunk):
        batch = pending[start:start + chunk]
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            names = {}
            for position, (index, text) in enumerate(batch):
                body = text if re.search(r"\bclass\s+\w+", text) else f"class Snippet {{\n{text}\n}}"
                # Unique file and class name so one candidate cannot answer for another.
                name = f"C{offset + index}"
                body = re.sub(r"\bclass\s+\w+", f"class {name}", body, count=1)
                (root / f"{name}.java").write_text(body, encoding="utf-8")
                names[name] = index
            proc = subprocess.run(["javac", "-nowarn", "-proc:none", "-d", str(root / "out"),
                                   *[f"{name}.java" for name in names]],
                                  cwd=root, capture_output=True, text=True, timeout=timeout)
            failed = set()
            for line in proc.stderr.splitlines():
                match = re.match(r"(C\d+)\.java", line)
                if match:
                    failed.add(match.group(1))
            for name, index in names.items():
                results[index] = proc.returncode == 0 or name not in failed
    return results


def parses(code: str, language: str) -> bool:
    if language == "java":
        return java_parses(code)[0]
    return {"python": python_parses, "cpp": cpp_parses}[language](code)


# ------------------------------------------------------------------------------ sources
def load_codexglue_pairs() -> tuple[list[dict], dict]:
    """Real (unmasked) CodeXGLUE refinement pairs and their javac status."""
    stats = {"raw_rows": 0, "placeholder_rows": 0, "real_rows": 0,
             "buggy_parses": 0, "fixed_parses": 0, "both_parse": 0}
    rows: list[dict] = []
    try:
        import pandas as pd
    except ImportError:
        return [], {**stats, "status": "pandas_missing"}
    root = RAW / "codexglue_refinement"
    if not root.is_dir():
        return [], {**stats, "status": "raw_files_missing"}

    for split in ("train", "validation", "test"):
        path = root / f"{split}.parquet"
        if not path.is_file():
            continue
        frame = pd.read_parquet(path)
        stats["raw_rows"] += len(frame)
        for _, record in frame.iterrows():
            buggy, fixed = str(record["buggy"] or ""), str(record["fixed"] or "")
            if not buggy.strip() or not fixed.strip():
                continue
            if PLACEHOLDER.search(buggy) or PLACEHOLDER.search(fixed):
                stats["placeholder_rows"] += 1
                continue
            stats["real_rows"] += 1
            buggy_ok, fixed_ok = java_parses(buggy)[0], java_parses(fixed)[0]
            stats["buggy_parses"] += int(buggy_ok)
            stats["fixed_parses"] += int(fixed_ok)
            if not (buggy_ok and fixed_ok):
                continue
            stats["both_parse"] += 1
            rows.append({"dataset": "CodeXGLUE-code-refinement", "source_id": f"{split}-{record['id']}",
                         "language": "java", "buggy_code": buggy, "fixed_code": fixed,
                         "label_source": "dataset_pair",
                         "group": f"java:codexglue:{record['id']}"})
    return rows, stats


def load_manysstubs4j_pairs() -> tuple[list[dict], dict]:
    """The masked single-line sstub pairs are still real bug fixes - but tiny.

    They are kept for the *repair* corpus only when wrapping them in a plausible method
    gives code both sides of which parse, so the trainer sees compilable pairs.
    """
    stats = {"raw_records": 0, "candidate_pairs": 0, "both_parse": 0}
    path = RAW / "ManySStuBs4J" / "sstubs.json"
    if not path.is_file():
        return [], {**stats, "status": "raw_files_missing"}
    data = json.loads(path.read_text(encoding="utf-8"))
    stats["raw_records"] = len(data)
    rows = []
    seen = set()
    candidates: list[tuple] = []
    for record in data:
        before = (record.get("sourceBeforeFix") or "").strip()
        after = (record.get("sourceAfterFix") or "").strip()
        if not before or not after or before == after:
            continue
        if len(before) > 300 or len(after) > 300:
            continue
        if PLACEHOLDER.search(before) or PLACEHOLDER.search(after):
            continue
        stats["candidate_pairs"] += 1
        try:
            wrapped_buggy = WRAPPER.format(before)
            wrapped_fixed = WRAPPER.format(after)
        except Exception:
            continue
        candidates.append((record, before, after, wrapped_buggy, wrapped_fixed))

    # Verify all candidates in batches, then keep the ones whose both sides compile.
    flat = []
    for _, _, _, wrapped_buggy, wrapped_fixed in candidates:
        flat.extend([wrapped_buggy, wrapped_fixed])
    verdicts = java_parses_batch(flat) if flat else []
    for position, (record, before, after, wrapped_buggy, wrapped_fixed) in enumerate(candidates):
        if not (verdicts[2 * position] and verdicts[2 * position + 1]):
            continue
        stats["both_parse"] += 1
        digest = hashlib.sha256(f"{wrapped_buggy}{wrapped_fixed}".encode()).hexdigest()[:16]
        if digest in seen:
            continue
        seen.add(digest)
        rows.append({"dataset": "ManySStuBs4J-line", "source_id": f"sstub-repair/{digest}",
                     "language": "java", "buggy_code": wrapped_buggy, "fixed_code": wrapped_fixed,
                     "label_source": "dataset_pair", "bug_type": record.get("bugType"),
                     "group": f"java:sstub:{digest}"})
    return rows, stats


def repair_kind(buggy: str, fixed: str) -> tuple[str, int]:
    """Classify a pair by how much of the code changed."""
    sm = difflib.SequenceMatcher(None, buggy.split(), fixed.split())
    edits = sum(max(i2 - i1, j2 - j1) for tag, i1, i2, j1, j2 in sm.get_opcodes() if tag != "equal")
    total = max(1, len(buggy.split()) + len(fixed.split()))
    if edits <= 3:
        return "refinement", edits
    if edits / total > 0.5:
        return "rewrite", edits
    return "refinement", edits


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--output", default="ml/data/processed/repair_v5")
    parser.add_argument("--seed", type=int, default=42)
    args = parser.parse_args()

    root = PROJECT_ROOT / args.output
    report: dict = {"sources": {}}

    print("== CodeXGLUE code refinement (unmasked pairs only)")
    codex, codex_stats = load_codexglue_pairs()
    report["sources"]["codexglue"] = codex_stats
    print(f"   kept {len(codex)} pairs  {codex_stats}")

    print("== ManySStuBs4J single-line fixes, wrapped so both sides compile")
    sstub, sstub_stats = load_manysstubs4j_pairs()
    report["sources"]["manysstubs4j"] = sstub_stats
    print(f"   kept {len(sstub)} pairs  {sstub_stats}")

    print("== QuixBugs (python + java real repairs)")
    quix: list[dict] = []
    quix_stats = collections.Counter()
    quix_root = RAW / "QuixBugs"
    if quix_root.is_dir():
        for language, suffix, buggy_name, fixed_name in (
                ("python", ".py", "python_programs", "correct_python_programs"),
                ("java", ".java", "java_programs", "correct_java_programs")):
            buggy_dir, fixed_dir = quix_root / buggy_name, quix_root / fixed_name
            if not buggy_dir.is_dir():
                continue
            for buggy_path in sorted(buggy_dir.glob(f"*{suffix}")):
                if buggy_path.stem.endswith("_test"):
                    continue
                fixed_path = fixed_dir / buggy_path.name
                if not fixed_path.is_file():
                    continue
                buggy = buggy_path.read_text(encoding="utf-8", errors="replace")
                fixed = fixed_path.read_text(encoding="utf-8", errors="replace")
                if buggy.strip() == fixed.strip() or not (parses(buggy, language) and parses(fixed, language)):
                    quix_stats["rejected"] += 1
                    continue
                quix.append({"dataset": "QuixBugs", "source_id": f"quixbugs-{language}/{buggy_path.stem}",
                             "language": language, "buggy_code": buggy, "fixed_code": fixed,
                             "label_source": "dataset_pair",
                             "group": f"{language}:quixbugs:{buggy_path.stem}"})
                quix_stats[language] += 1
    report["sources"]["quixbugs"] = dict(quix_stats)
    print(f"   kept {len(quix)} pairs  {dict(quix_stats)}")

    pool = codex + sstub + quix
    for row in pool:
        kind, edits = repair_kind(row["buggy_code"], row["fixed_code"])
        row["repair_kind"] = kind
        row["edit_distance"] = edits

    kinds = collections.Counter(row["repair_kind"] for row in pool)
    langs = collections.Counter(row["language"] for row in pool)
    print(f"\n== pool {len(pool)} verified pairs  kinds={dict(kinds)}  languages={dict(langs)}")

    # Only refinement pairs go to the trainer: a small seq2seq model cannot learn a
    # full reimplementation from a few thousand examples, and pretending it can produced
    # the identity-output checkpoints.
    trainable = [row for row in pool if row["repair_kind"] == "refinement"]
    random.Random(args.seed).shuffle(trainable)
    groups = sorted({row["group"] for row in trainable})
    random.Random(args.seed).shuffle(groups)
    n_train, n_valid = int(len(groups) * 0.8), int(len(groups) * 0.1)
    splits = {"train": [], "validation": [], "test": []}
    for index, group in enumerate(groups):
        target = "train" if index < n_train else ("validation" if index < n_train + n_valid else "test")
        splits[target].extend(row for row in trainable if row["group"] == group)

    for name, rows in splits.items():
        write_jsonl(root / f"{name}.jsonl", rows)

    report.update({
        "total_pairs": len(pool),
        "trainable_refinement_pairs": len(trainable),
        "kinds": dict(kinds), "languages": dict(langs),
        "splits": {name: len(rows) for name, rows in splits.items()},
        "train_split_languages": dict(collections.Counter(r["language"] for r in splits["train"])),
        "note": ("rewrite pairs are excluded from training and reported: a pair whose fixed "
                 "side is a different program teaches copying, not repair"),
        "seed": args.seed,
    })
    root.mkdir(parents=True, exist_ok=True)
    (root / "statistics.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
    print(f"splits: {report['splits']}")
    print(f"wrote {root}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
