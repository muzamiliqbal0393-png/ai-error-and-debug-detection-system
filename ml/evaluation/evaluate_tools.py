"""Per-tool precision/recall per language on an independent slice of corpus_v7 test.

R4 asked for the static tools' coverage. Until now only the pipeline score existed, and the
per-language static-only numbers in the docs are an aggregate over all tools. This script keeps
each finding's `source` field and reports, per tool:

  precision  share of that tool's findings whose category matches the row's label
  recall     share of rows of a label that this tool attributes to the right category
  clean FP   findings a tool raises on rows labelled no_error

It reads only the test split, which was never used while writing analyzer rules, so these numbers
are independent of the probe tuning disclosed in the docs.
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from collections import Counter, defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "backend"))

from app.analyzers.cpp_analyzer import CppAnalyzer  # noqa: E402
from app.analyzers.java_analyzer import JavaAnalyzer  # noqa: E402
from app.analyzers.python_analyzer import PythonAnalyzer  # noqa: E402

ENGINES = {"python": PythonAnalyzer(), "java": JavaAnalyzer(), "cpp": CppAnalyzer()}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data-dir", default=str(ROOT / "ml/data/processed/corpus_v7/classification"))
    parser.add_argument("--split", default="test")
    parser.add_argument("--limit-per-language", type=int, default=40)
    parser.add_argument("--output", default=str(ROOT / "logs/r4_per_tool_test.json"))
    args = parser.parse_args()

    rows = [json.loads(line) for line in
            (Path(args.data_dir) / f"{args.split}.jsonl").read_text(encoding="utf-8").splitlines() if line.strip()]
    taken = Counter()
    sampled = []
    for row in rows:
        if taken[row["language"]] >= args.limit_per_language:
            continue
        taken[row["language"]] += 1
        sampled.append(row)

    per_tool = defaultdict(lambda: {"emitted": 0, "correct": 0, "clean_fp": 0, "rows_fired": set()})
    per_tool_lang = defaultdict(lambda: defaultdict(lambda: {"emitted": 0, "correct": 0, "clean_fp": 0}))
    label_rows = Counter()
    label_caught = defaultdict(lambda: defaultdict(set))
    started = time.time()

    for index, row in enumerate(sampled):
        language, label = row["language"], row["label"]
        label_rows[(language, label)] += 1
        try:
            findings = ENGINES[language].analyze(row["code"]).findings
        except Exception:  # a tool crashing on one file must not abort the measurement
            findings = []
        seen_per_tool = set()
        for finding in findings:
            tool = finding.source or "unknown"
            correct = finding.category == label
            per_tool[tool]["emitted"] += 1
            per_tool[tool]["correct"] += int(correct)
            per_tool_lang[language][tool]["emitted"] += 1
            per_tool_lang[language][tool]["correct"] += int(correct)
            if label == "no_error":
                per_tool[tool]["clean_fp"] += 1
                per_tool_lang[language][tool]["clean_fp"] += 1
            if correct:
                label_caught[(language, label)][tool].add(index)

    report = {"split": args.split, "rows": len(sampled), "seconds": round(time.time() - started, 1),
              "by_language": dict(taken), "tools": {}, "by_language_tools": {}}
    for tool, stats in sorted(per_tool.items(), key=lambda item: -item[1]["emitted"]):
        emitted = stats["emitted"]
        report["tools"][tool] = {
            "findings": emitted,
            "correct_category": stats["correct"],
            "precision": round(stats["correct"] / emitted, 4) if emitted else None,
            "clean_rows_flagged": stats["clean_fp"],
        }
    for language, tools in per_tool_lang.items():
        report["by_language_tools"][language] = {
            tool: {
                "findings": s["emitted"],
                "precision": round(s["correct"] / s["emitted"], 4) if s["emitted"] else None,
                "clean_rows_flagged": s["clean_fp"],
            } for tool, s in sorted(tools.items(), key=lambda item: -item[1]["emitted"])
        }
    report["recall"] = {
        language: {
            label: {
                "rows": label_rows[(language, label)],
                "caught_by": {tool: len(indices) for tool, indices in sorted(tools.items())},
                "caught_any": len(set().union(*tools.values())) if tools else 0,
            } for (lang, label), tools in label_caught.items() if lang == language
        } for language in ("python", "java", "cpp")
    }
    Path(args.output).parent.mkdir(parents=True, exist_ok=True)
    Path(args.output).write_text(json.dumps(report, indent=2), encoding="utf-8")
    print(json.dumps(report, indent=2)[:4000])
    print(f"\nwrote {args.output}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
