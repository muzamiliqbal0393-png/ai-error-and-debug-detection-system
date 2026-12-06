#!/usr/bin/env python3
"""Run my own buggy fixtures through the real engine and print what it caught and what it missed.

Usage:
    PYTHONPATH=.:backend python3 scripts/self_audit.py            # report
    PYTHONPATH=.:backend python3 scripts/self_audit.py --json     # machine-readable

Scoring rules, written down because they decide the number:

* A planted defect counts as **caught** when the engine reports a finding in the expected category
  within +/-1 line of the planted line. The window is there because a rule may legitimately point at
  the statement that fails rather than the line that looks wrong.
* **Wrong category** counts as a miss for the expected category, but is reported separately — a
  `logic` bug reported as `runtime` is still useful to a student, and hiding that would be dishonest
  in the other direction.
* Extra findings that were not planted are listed, not counted against the score, so a noisy rule is
  visible without inflating the miss rate.

Exit status is 0 always: this is a measurement, not a gate. `tests/test_self_audit.py` turns it into
a gate at a floor that must not regress.
"""
from __future__ import annotations

import argparse
import json
import sys
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "backend"))
sys.path.insert(0, str(ROOT / "tests"))

from audit_fixtures import FIXTURES, PLANTED  # noqa: E402

WINDOW = 1


def analyze(name: str, source: str) -> list[dict]:
    """Call the same analyzer the API calls, not a reimplementation of it."""
    from app.services.language import detect_language

    language = detect_language(source, filename=name)
    if language == "javascript":
        from app.analyzers.javascript_analyzer import JavaScriptAnalyzer
        result = JavaScriptAnalyzer().analyze(source)
    elif language == "java":
        from app.analyzers.java_analyzer import JavaAnalyzer
        result = JavaAnalyzer().analyze(source)
    elif language == "cpp":
        from app.analyzers.cpp_analyzer import CppAnalyzer
        result = CppAnalyzer().analyze(source)
    else:
        from app.analyzers.python_analyzer import PythonAnalyzer
        result = PythonAnalyzer().analyze(source)
    return [{"line": f.line, "category": f.category, "severity": f.severity,
             "description": f.description} for f in result.findings]


def run() -> dict:
    report = {"files": {}, "totals": Counter(), "detail": []}
    for name, planted in PLANTED.items():
        source = FIXTURES[name]
        found = analyze(name, source)
        file_result = {"language": name.rsplit(".", 1)[-1], "findings": len(found),
                       "planted": len(planted), "caught": [], "missed": [], "wrong_category": [],
                       "extra": []}

        used_lines: set[int] = set()
        for defect in planted:
            near = [f for f in found
                    if abs(f["line"] - defect["line"]) <= WINDOW and f["line"] not in used_lines]
            exact = [f for f in near if f["category"] == defect["category"]]
            if exact:
                match = exact[0]
                used_lines.add(match["line"])
                file_result["caught"].append({**defect, "found_at": match["line"],
                                              "found_as": match["category"],
                                              "severity": match["severity"]})
                report["totals"]["caught"] += 1
                if match["line"] == defect["line"]:
                    report["totals"]["caught_exact"] += 1
            elif near:
                match = near[0]
                used_lines.add(match["line"])
                file_result["wrong_category"].append({**defect, "found_at": match["line"],
                                                      "found_as": match["category"]})
                report["totals"]["wrong_category"] += 1
                report["totals"]["missed"] += 1
            else:
                file_result["missed"].append(defect)
                report["totals"]["missed"] += 1

        file_result["extra"] = [f for f in found if f["line"] not in used_lines]
        report["totals"]["planted"] += len(planted)
        report["totals"]["findings"] += len(found)
        report["files"][name] = file_result
        report["detail"].append((name, file_result))

    totals = {key: report["totals"].get(key, 0)
              for key in ("planted", "caught", "wrong_category", "missed", "findings",
                          "caught_exact")}
    report["totals"] = totals
    total = totals["planted"] or 1
    # Two honest rates. `caught` already counts only right-category matches, so subtracting
    # wrong_category from it (the first version of this script did) understated the score by
    # double-counting a defect that was never in `caught` to begin with.
    report["caught_in_window"] = round(totals["caught"] / total, 4)   # +/-1 line window
    report["recall_strict"] = round(totals["caught_exact"] / total, 4)  # same defect line exactly
    return report


def render(report: dict) -> None:
    for name, data in report["detail"]:
        print(f"\n{'=' * 78}\n{name}  ({data['language']})   "
              f"planted {data['planted']} · engine reported {data['findings']} · "
              f"caught {len(data['caught'])}")
        for item in data["caught"]:
            print(f"  CAUGHT  line {item['line']:>2}  {item['category']:<8} "
                  f"{item['name']}  -> [{item['severity']}] {item['found_as']}")
        for item in data["wrong_category"]:
            print(f"  WRONG   line {item['line']:>2}  expected {item['category']:<8} "
                  f"got {item['found_as']:<8} | {item['name']}")
        for item in data["missed"]:
            print(f"  MISSED  line {item['line']:>2}  {item['category']:<8} {item['name']}")
        for item in data["extra"]:
            print(f"  extra   line {item['line']:>2}  {item['category']:<8} "
                  f"{item['description'][:60]}")

    t = report["totals"]
    print(f"\n{'=' * 78}")
    print(f"planted defects        : {t['planted']}")
    print(f"caught (right category): {t['caught']}   recall {report['caught_in_window'] * 100:.1f} %")
    print(f"wrong category         : {t['wrong_category']}")
    print(f"missed entirely        : {t['missed'] - t['wrong_category']}")
    print(f"total findings emitted : {t['findings']}")
    print(f"strict recall (exact line, right category): {report['recall_strict'] * 100:.1f} %")


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args()
    report = run()
    if args.json:
        print(json.dumps(report, indent=1))
    else:
        render(report)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
