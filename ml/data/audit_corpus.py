"""Audit a classification corpus for the defects that make an accuracy number meaningless.

Checks, each of which has invalidated a result in this project before:

1. **Exact duplicates across splits** - the same snippet in train and test inflates accuracy.
2. **Near duplicates across splits** - whitespace/comment-normalised equality catches the
   copies that exact matching misses.
3. **Language/label confound** - if a label is 96 % one language, a model can score well by
   learning the language and never look at the defect. This is what produced "all clean
   Python files predicted as syntax".
4. **Label correctness spot check** - rows whose code does not parse must not be labelled
   `no_error`; rows labelled `syntax` should actually fail to parse.
5. **Label-source sanity** - every row must say where its label came from.

Usage:
    python ml/data/audit_corpus.py ml/data/processed/corpus_v5/classification
    python ml/data/audit_corpus.py <dir> --json reports/evaluation/corpus_audit.json
"""

from __future__ import annotations

import argparse
import ast
import collections
import hashlib
import json
import re
import sys
from pathlib import Path

CLASSES = ["syntax", "runtime", "logic", "security", "no_error"]
SPLITS = ["train", "validation", "test"]


def read_jsonl(path: Path) -> list[dict]:
    if not path.is_file():
        return []
    rows = []
    with path.open(encoding="utf-8") as handle:
        for line in handle:
            if line.strip():
                rows.append(json.loads(line))
    return rows


def normalise(code: str) -> str:
    """Whitespace- and comment-insensitive form, for near-duplicate detection."""
    text = code or ""
    text = re.sub(r"//[^\n]*", "", text)
    text = re.sub(r"/\*.*?\*/", "", text, flags=re.S)
    text = re.sub(r"#[^\n]*", "", text)
    text = re.sub(r"\s+", " ", text)
    return text.strip().lower()


def digest(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8", "replace")).hexdigest()[:16]


def parses_python(code: str) -> bool | None:
    try:
        ast.parse(code or "")
        return True
    except SyntaxError:
        return False
    except Exception:
        return None


def audit(directory: Path) -> dict:
    splits = {name: read_jsonl(directory / f"{name}.jsonl") for name in SPLITS}
    report: dict = {"directory": str(directory), "splits": {}, "problems": [], "warnings": []}

    for name in SPLITS:
        rows = splits[name]
        by_class = collections.Counter(r.get("error_type") for r in rows)
        by_lang = collections.Counter(r.get("language") for r in rows)
        by_source = collections.Counter(r.get("label_source") or r.get("dataset") for r in rows)
        report["splits"][name] = {"records": len(rows), "by_class": dict(by_class),
                                  "by_language": dict(by_lang), "by_source": dict(by_source)}

    # --- 1 & 2: duplicates within and across splits -------------------------------------
    exact_by_split = {name: collections.Counter(digest(r.get("buggy_code") or "") for r in splits[name])
                      for name in SPLITS}
    norm_by_split = {name: collections.Counter(digest(normalise(r.get("buggy_code"))) for r in splits[name])
                     for name in SPLITS}

    within = {name: sum(count - 1 for count in exact_by_split[name].values() if count > 1)
              for name in SPLITS}
    reported_within = {name: sum(count - 1 for count in norm_by_split[name].values() if count > 1)
                       for name in SPLITS}
    report["duplicates_within_split"] = {"exact": within, "normalised": reported_within}

    leakage = {}
    for a, b in (("train", "validation"), ("train", "test"), ("validation", "test")):
        overlap = set(exact_by_split[a]) & set(exact_by_split[b])
        near = set(norm_by_split[a]) & set(norm_by_split[b])
        leakage[f"{a}_vs_{b}"] = {"exact_shared": len(overlap), "normalised_shared": len(near)}
    report["cross_split_leakage"] = leakage

    for pair, counts in leakage.items():
        if counts["normalised_shared"] > 0:
            report["problems"].append(
                f"{counts['normalised_shared']} identical (normalised) snippets appear in both "
                f"{pair.split('_vs_')[0]} and {pair.split('_vs_')[1]}")

    # --- 3: language/label confound ----------------------------------------------------
    joint = collections.Counter((r.get("error_type"), r.get("language")) for name in SPLITS
                                for r in splits[name])
    mix = {}
    for label in CLASSES:
        total = sum(v for (c, _), v in joint.items() if c == label)
        if not total:
            mix[label] = {"total": 0, "note": "class absent from the corpus"}
            continue
        langs = {lang: round(100 * v / total, 1) for (c, lang), v in joint.items() if c == label}
        top_lang, top_share = max(langs.items(), key=lambda kv: kv[1])
        mix[label] = {"total": total, "languages": langs, "dominant": top_lang,
                      "dominant_percent": top_share}
        # 85 % is the point at which the label is a proxy for the language.
        if top_share >= 85:
            report["problems"].append(
                f"class '{label}' is {top_share}% {top_lang}: the label is a proxy for the language")
    report["class_language_mix"] = mix

    # --- 4: label correctness spot check ------------------------------------------------
    label_check = collections.Counter()
    examples: list[dict] = []
    for name in SPLITS:
        for row in splits[name]:
            if row.get("language") != "python":
                continue
            parsed = parses_python(row.get("buggy_code") or "")
            if parsed is None:
                label_check["unparseable_check"] += 1
                continue
            label = row.get("error_type")
            if label == "no_error" and not parsed:
                label_check["no_error_but_does_not_parse"] += 1
                if len(examples) < 5:
                    examples.append({"split": name, "label": label,
                                     "code": (row.get("buggy_code") or "")[:160]})
            elif label == "syntax" and parsed:
                label_check["syntax_but_parses"] += 1
                if len(examples) < 5:
                    examples.append({"split": name, "label": label,
                                     "code": (row.get("buggy_code") or "")[:160]})
            else:
                label_check["consistent"] += 1
    report["python_label_check"] = dict(label_check)
    report["mislabel_examples"] = examples
    if label_check["no_error_but_does_not_parse"]:
        report["problems"].append(
            f"{label_check['no_error_but_does_not_parse']} Python rows labelled no_error do not parse")
    if label_check["syntax_but_parses"]:
        report["problems"].append(
            f"{label_check['syntax_but_parses']} Python rows labelled syntax actually parse")

    # --- 5: label source presence ------------------------------------------------------
    missing_source = sum(1 for name in SPLITS for r in splits[name]
                         if not (r.get("label_source") or r.get("dataset")))
    if missing_source:
        report["warnings"].append(f"{missing_source} rows do not record a label source")
    report["rows_without_label_source"] = missing_source

    total = sum(len(splits[name]) for name in SPLITS)
    report["total_records"] = total
    report["verdict"] = "problem" if report["problems"] else "clean"
    return report


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("directory", type=Path)
    parser.add_argument("--json", type=Path, help="write the full report here")
    args = parser.parse_args()

    if not args.directory.is_dir():
        print(f"not a directory: {args.directory}", file=sys.stderr)
        return 2

    report = audit(args.directory)
    print(f"corpus: {report['directory']}")
    for name in SPLITS:
        info = report["splits"][name]
        print(f"  {name:<11} {info['records']:>7} records  {info['by_class']}")
    print()
    print("class / language mix")
    for label, info in report["class_language_mix"].items():
        if info.get("total"):
            print(f"  {label:<9} n={info['total']:<7} {info['languages']} "
                  f"-> dominant {info['dominant']} {info['dominant_percent']}%")
        else:
            print(f"  {label:<9} absent")
    print()
    print("duplicates within split:", report["duplicates_within_split"])
    print("cross-split leakage:  ", report["cross_split_leakage"])
    print("python label check:   ", report["python_label_check"])
    print()
    if report["problems"]:
        print(f"VERDICT: {len(report['problems'])} problem(s)")
        for problem in report["problems"]:
            print(f"  - {problem}")
    else:
        print("VERDICT: clean")
    for warning in report["warnings"]:
        print(f"  warning: {warning}")

    if args.json:
        args.json.parent.mkdir(parents=True, exist_ok=True)
        args.json.write_text(json.dumps(report, indent=2), encoding="utf-8")
        print(f"\nfull report: {args.json}")
    return 0 if not report["problems"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
