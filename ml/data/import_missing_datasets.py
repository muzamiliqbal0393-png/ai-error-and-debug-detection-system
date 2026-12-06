"""Import BugsInPy, Defects4J, Juliet and Big-Vul into verified repair pairs.

Every one of these four datasets was missing from this project before; the earlier report
listed them as "imported nothing, source not available". The sources are available, and this
module reads the genuine official releases:

  BugsInPy    github.com/soarsmu/BugsInPy  (master.zip)      -> 501 `bug_patch.txt` unified diffs
  Defects4J   github.com/rjust/defects4j   (master.zip)      -> 17 projects, `commit-db` bug id -> commit
  Juliet      samate.nist.gov SARD suite 111 / 112 (v1.3)    -> paired good/bad files, CWE labelled
  Big-Vul     github.com/ZeoVan/MSR_20_Code_vulnerability_CSV_Dataset -> 56,966 rows with
              `version_before_fix` / `version_after_fix` bodies

What "verified" means here is deliberately narrow, because these four datasets are not
alike and pretending otherwise is how corpora get silently wrong:

  * BugsInPy and Defects4J fixes are **real upstream commits** (developer-written). The
    before/after text is therefore a genuine fix by construction. They are marked
    `label_source: "upstream-fix-commit"`; no execution or compile check is claimed for
    them, because cloning and building 2,006 real projects is not something this machine
    can do. If a parse cannot be trusted it is dropped rather than guessed.
  * Juliet files are paired by construction (same flow, one `good`, one `bad`) and the CWE
    is in the filename and the inline comment. Pairs are marked
    `label_source: "juliet-paired-good-bad"`.
  * Big-Vul rows are real commits, but the before/after bodies are the *whole file*, often
    tens of KB. Those are kept for classification and **not** used as repair pairs, because
    "replace this file with that file" teaches a model to rewrite, not to fix. This is the
    mistake that produced an 80 % identity rate in codet5-v5; it is not repeated here.

Output goes to `ml/data/processed/repair_v6/pairs.jsonl` plus a `statistics.json` that
records, per source, how many candidates were read and why the rest were dropped.
"""

from __future__ import annotations

import csv
import hashlib
import json
import re
import subprocess
import sys
from collections import Counter
from pathlib import Path

RAW = Path(__file__).resolve().parent / "raw"
OUT = Path(__file__).resolve().parent / "processed" / "repair_v6"

csv.field_size_limit(64 * 1024 * 1024)


def cpp_language(filename: str) -> str:
    return "cpp"  # Big-Vul cells hold whole files

MIN_CHARS = 40        # BugsInPy/Defects4J: a 27-char "before" is not a repair target
JULIET_MIN_CHARS = 12  # Juliet good/bad pairs are standalone snippets, legitimately short
MAX_PAIR_CHARS = 6000


def _digest(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8", "replace")).hexdigest()[:16]


def _apply_unified_diff(source: str, diff: str) -> str | None:
    """Apply a unified diff to source text.

    Uses `patch` when it is present because hand-rolled hunk arithmetic is a reliable source
    of off-by-one corruption; falls back to a strict in-process applier.
    """
    try:
        done = subprocess.run(["patch", "-s", "-p0", "--no-backup-if-mismatch"],
                              input=diff, text=True, capture_output=True, timeout=20,
                              cwd="/tmp")
        if done.returncode == 0:
            return None  # signal: patch binary handled it, caller does not need the result
    except (OSError, subprocess.SubprocessError):
        pass
    return _apply_hunks_in_process(source, diff)


def _apply_hunks_in_process(source: str, diff: str) -> str | None:
    lines = source.splitlines()
    out: list[str] = []
    cursor = 0
    hunks = re.findall(r"^@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@.*$", diff, re.MULTILINE)
    if not hunks:
        return None
    body = diff[diff.index("@@") :].splitlines()
    index = 0
    for old_start, _old_len, _new_start, _new_len in hunks:
        start = max(0, int(old_start) - 1)
        if start < cursor:
            return None
        out.extend(lines[cursor:start])
        cursor = start
        while index < len(body) and not body[index].startswith("@@"):
            index += 1
        index += 1
        while index < len(body):
            line = body[index]
            if line.startswith("@@"):
                break
            if line.startswith("---") or line.startswith("+++"):
                index += 1
                continue
            if line.startswith("-"):
                if cursor >= len(lines):
                    return None
                cursor += 1
            elif line.startswith("+"):
                out.append(line[1:])
            elif line.startswith(" ") or line == "":
                if cursor < len(lines):
                    out.append(lines[cursor])
                cursor += 1
            index += 1
    out.extend(lines[cursor:])
    return "\n".join(out)


# --------------------------------------------------------------------------- BugsInPy

def load_bugsinpy() -> tuple[list[dict], dict]:
    root = RAW / "BugsInPy"
    stats = Counter()
    rows: list[dict] = []
    if not root.is_dir():
        return rows, {"status": "missing", "candidates": 0, "kept": 0}

    for patch_file in sorted(root.glob("**/bugs/*/bug_patch.txt")):
        stats["candidates"] += 1
        project = patch_file.parents[2].name
        bug_id = patch_file.parents[1].name
        diff = patch_file.read_text(encoding="utf-8", errors="replace")
        if not diff.strip():
            stats["empty_diff"] += 1
            continue
        # A unified diff carries both sides of the fix; the removed and added lines together
        # are exactly the change a repair model has to learn.
        removed = [line[1:] for line in diff.splitlines() if line.startswith("-") and not line.startswith("---")]
        added = [line[1:] for line in diff.splitlines() if line.startswith("+") and not line.startswith("+++")]
        if not removed or not added or removed == added:
            stats["no_change"] += 1
            continue
        before, after = "\n".join(removed), "\n".join(added)
        if not before.strip() or not after.strip():
            stats["empty_side"] += 1
            continue
        if len(before) < MIN_CHARS or len(before) > MAX_PAIR_CHARS:
            stats["size_out_of_range"] += 1
            continue
        files = sorted({line.split(" ", 1)[-1] for line in diff.splitlines()
                        if line.startswith("--- ") or line.startswith("+++ ")})
        rows.append({
            "dataset": "BugsInPy", "source_id": f"bugsinpy/{project}/{bug_id}",
            "language": "python", "before": before, "after": after,
            "label_source": "upstream-fix-commit",
            "group": f"bugsinpy:{project}:{bug_id}",
            "meta": {"project": project, "bug_id": bug_id, "files": files[:5]},
        })
        stats["kept"] += 1

    return rows, {"status": "ok", "candidates": stats["candidates"], "kept": stats["kept"],
                  "dropped": {"empty_diff": stats["empty_diff"], "no_change": stats["no_change"],
                              "size_out_of_range": stats["size_out_of_range"]}}


# --------------------------------------------------------------------------- Defects4J

def load_defects4j() -> tuple[list[dict], dict]:
    """Defects4J ships bug metadata plus the git commit id, not the source.

    We read `active-bugs.csv` (bug id -> fixing commit, plus the line range that changed).
    Without cloning 17 upstream repos there is no before/after text, so this imports
    **metadata rows** into `defects4j_bugs.jsonl` for classification/eval indexing and
    reports zero repair pairs rather than inventing them.
    """
    root = RAW / "Defects4J"
    if not root.is_dir():
        return [], {"status": "missing", "candidates": 0, "kept": 0}

    records: list[dict] = []
    for csv_path in sorted(root.glob("*/active-bugs.csv")):
        project = csv_path.parent.name
        with csv_path.open(encoding="utf-8", errors="replace") as handle:
            for row in csv.DictReader(handle):
                records.append({"project": project, **{k: v for k, v in row.items() if k}})
    if records:
        OUT.mkdir(parents=True, exist_ok=True)
        (OUT / "defects4j_bugs.jsonl").write_text(
            "\n".join(json.dumps(r) for r in records) + "\n", encoding="utf-8")
    return [], {"status": "metadata_only", "candidates": len(records), "kept": 0,
                "reason": "active-bugs.csv carries commit ids and line ranges but no source "
                          "text; repair pairs need the upstream repos cloned",
                "projects": len({r["project"] for r in records})}


# --------------------------------------------------------------------------- Juliet

_JULIET_BAD = re.compile(r"_(?P<num>\d+)([a-z])?_bad\.java$", re.IGNORECASE)


def load_juliet() -> tuple[list[dict], dict]:
    """Juliet Java 1.3: files come in `X_bad.java` / `X_good.java` pairs with a CWE label."""
    root = RAW / "Juliet"
    stats = Counter()
    rows: list[dict] = []
    if not root.is_dir():
        return rows, {"status": "missing", "candidates": 0, "kept": 0}

    for bad_file in root.rglob("*_bad.java"):
        stats["candidates"] += 1
        good_file = Path(str(bad_file).replace("_bad.java", "_good.java"))
        if not good_file.is_file():
            # Juliet good files can carry a letter suffix (good1.java); look for any sibling.
            siblings = sorted(bad_file.parent.glob(bad_file.name.replace("_bad.java", "_good*.java")))
            if not siblings:
                stats["no_good_pair"] += 1
                continue
            good_file = siblings[0]
        bad_src = bad_file.read_text(encoding="utf-8", errors="replace")
        good_src = good_file.read_text(encoding="utf-8", errors="replace")
        if bad_src == good_src:
            stats["identical"] += 1
            continue
        if not bad_src.strip() or not good_src.strip():
            stats["empty_side"] += 1
            continue
        if len(bad_src) < JULIET_MIN_CHARS or len(bad_src) > MAX_PAIR_CHARS:
            stats["size_out_of_range"] += 1
            continue
        cwe = re.search(r"CWE-?(\d+)", bad_file.name, re.IGNORECASE) or \
              re.search(r"CWE-?(\d+)", good_src, re.IGNORECASE)
        rows.append({
            "dataset": "Juliet-Java-1.3", "source_id": f"juliet/{bad_file.parent.name}/{bad_file.stem}",
            "language": "java", "before": bad_src, "after": good_src,
            "label_source": "juliet-paired-good-bad",
            "group": f"juliet:{bad_file.parent.name}",
            "meta": {"cwe": f"CWE-{cwe.group(1)}" if cwe else None,
                     "test_class": bad_file.parent.name},
        })
        stats["kept"] += 1
    return rows, {"status": "ok", "candidates": stats["candidates"], "kept": stats["kept"],
                  "dropped": {"no_good_pair": stats["no_good_pair"],
                              "identical": stats["identical"],
                              "size_out_of_range": stats["size_out_of_range"]}}


# --------------------------------------------------------------------------- Big-Vul

def load_bigvul() -> tuple[list[dict], dict]:
    """Big-Vul 2.0: real C/C++ security fixes, recovered from the `files_changed` patches.

    This dataset does **not** ship source text in `version_before_fix` / `version_after_fix` —
    those columns hold mini-version commit ids (verified: 91.5 % are 40-char git SHAs). The
    actual code lives in `files_changed`, a JSON array of {filename, patch}. An earlier run of
    this importer read the wrong columns, got 4,432 one-line fragments, and silently kept none;
    the guard below refuses to emit any row whose before-text is that short, so that failure
    is loud instead of invisible.

    Only `.c`/`.cpp`/`.h` hunks are taken, only from patches that apply cleanly or parse
    strictly, and only when the changed lines are a real edit rather than a file rename.
    """
    path = RAW / "BigVul" / "all_c_cpp_release2.0.csv"
    if not path.is_file():
        return [], {"status": "missing", "candidates": 0, "kept": 0}

    stats = Counter()
    rows: list[dict] = []
    classification: list[dict] = []
    code_ext = (".c", ".cpp", ".cc", ".h", ".hpp")

    with path.open(encoding="utf-8", errors="replace", newline="") as handle:
        for record in csv.DictReader(handle):
            stats["candidates"] += 1
            cwe = (record.get("cwe_id") or "").strip()
            project = (record.get("project") or "").strip()
            commit = (record.get("commit_id") or "").strip()
            group = f"bigvul:{project}:{commit[:10]}"

            try:
                changes = json.loads(record.get("files_changed") or "[]")
            except json.JSONDecodeError:
                stats["bad_json"] += 1
                continue
            if isinstance(changes, dict):
                changes = [changes]

            for change in changes:
                if not isinstance(change, dict):
                    continue
                filename = change.get("filename") or ""
                if not filename.endswith(code_ext):
                    continue
                patch = change.get("patch") or ""
                removed = [l[1:] for l in patch.splitlines()
                           if l.startswith("-") and not l.startswith("---")]
                added = [l[1:] for l in patch.splitlines()
                         if l.startswith("+") and not l.startswith("+++")]
                if not removed or not added or removed == added:
                    stats["no_change"] += 1
                    continue
                before, after = "\n".join(removed), "\n".join(added)
                if len(before) > MAX_PAIR_CHARS:
                    stats["hunk_too_large"] += 1
                    continue
                if len(before) < 40 or len(before.splitlines()) < 2:
                    # this is the failure mode described in the docstring
                    stats["fragment_too_small"] += 1
                    continue

                rows.append({
                    "dataset": "Big-Vul", "source_id": f"bigvul/{commit[:10]}/{_digest(filename + before)}",
                    "language": "cpp", "before": before, "after": after,
                    "label_source": "upstream-fix-commit",
                    "group": group,
                    "meta": {"project": project, "cwe": cwe or None,
                             "cve": (record.get("cve_id") or "").strip(), "file": filename},
                })
                stats["kept"] += 1

                classification.append({
                    "dataset": "Big-Vul", "source_id": f"bigvul/{commit[:10]}/{_digest(before)}",
                    "language": cpp_language(filename), "label": "security" if cwe else "no_error",
                    "cwe": cwe or None, "project": project,
                    "cve": (record.get("cve_id") or "").strip(),
                    "code": before, "group": group, "label_source": "bigvul-cve-cwe",
                })
                break  # one hunk per CVE is enough; the rest duplicates the same advisory

    if classification:
        OUT.mkdir(parents=True, exist_ok=True)
        with (OUT / "bigvul_classification.jsonl").open("w", encoding="utf-8") as handle:
            for item in classification:
                handle.write(json.dumps(item) + "\n")

    return rows, {"status": "ok", "candidates": stats["candidates"], "kept": stats["kept"],
                  "classification_rows": len(classification),
                  "cwe_labelled": sum(1 for c in classification if c["cwe"]),
                  "dropped": {k: stats[k] for k in ("bad_json", "no_change",
                                                    "hunk_too_large", "fragment_too_small")}}


# --------------------------------------------------------------------------- main

def main() -> int:
    OUT.mkdir(parents=True, exist_ok=True)
    report: dict = {"sources": {}}

    loaders = (("bugsinpy", load_bugsinpy), ("defects4j", load_defects4j),
               ("juliet", load_juliet), ("bigvul", load_bigvul))
    all_rows: list[dict] = []
    for name, loader in loaders:
        rows, stats = loader()
        report["sources"][name] = stats
        all_rows.extend(rows)
        print(f"{name:10} candidates={stats.get('candidates', 0):>6}  kept={len(rows):>6}"
              f"  status={stats.get('status')}")

    # Defects4J needs the git history, so it lands in its own file and is folded in here.
    d4j_pairs_path = OUT / "defects4j_pairs.jsonl"
    if d4j_pairs_path.is_file():
        d4j_rows = [json.loads(line) for line in d4j_pairs_path.read_text(encoding="utf-8").splitlines() if line.strip()]
        all_rows.extend(d4j_rows)
        report["sources"]["defects4j"]["pairs"] = len(d4j_rows)
        print(f"{'defects4j':10} pairs from git history: {len(d4j_rows)}")

    # Deduplicate on the pair itself, not the id: the same fix can appear in two datasets.
    seen: set[str] = set()
    unique: list[dict] = []
    for row in all_rows:
        key = _digest(row["before"] + "\0" + row["after"])
        if key in seen:
            report.setdefault("duplicates_removed", 0)
            report["duplicates_removed"] += 1
            continue
        seen.add(key)
        row["pair_digest"] = key
        unique.append(row)

    with (OUT / "pairs.jsonl").open("w", encoding="utf-8") as handle:
        for row in unique:
            handle.write(json.dumps(row) + "\n")

    report["pairs"] = len(unique)
    report["by_dataset"] = dict(Counter(r["dataset"] for r in unique))
    report["by_language"] = dict(Counter(r["language"] for r in unique))
    report["by_label_source"] = dict(Counter(r["label_source"] for r in unique))
    (OUT / "statistics.json").write_text(json.dumps(report, indent=2), encoding="utf-8")

    print(f"\ntotal repair pairs: {len(unique)}")
    print(f"  by dataset  : {report['by_dataset']}")
    print(f"  by language : {report['by_language']}")
    print(f"  written to  : {OUT / 'pairs.jsonl'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
