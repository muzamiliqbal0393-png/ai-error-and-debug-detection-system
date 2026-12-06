"""Run the three 500-line benchmark files and report "this is the error, this is the fix".

Two modes:

    # measure against samples/multi_error/EXPECTED.md (plumbing check, not a benchmark)
    python tools/run_multi_error_check.py

    # show the user-facing report: every finding with why it fails and the corrected code
    python tools/run_multi_error_check.py --report

The distinction matters: the expected-line table was written by the same person who wrote the
rules, so its score is an upper bound. The independent held-out benchmark is in
documentation/ML_RESULTS_2.0.md.
"""
from __future__ import annotations

import argparse
import json
import re
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SAMPLES = ROOT / "samples" / "multi_error"

FILES = [
    ("java", "InventoryService.java"),
    ("java", "InventoryServiceSyntaxError.java"),
    ("python", "billing_service.py"),
    ("cpp", "warehouse.cpp"),
]


def analyze(base: str, code: str, language: str, execute: bool) -> dict:
    payload = json.dumps({"code": code, "language": language, "include_ai": True,
                          "execute_evidence": execute}).encode()
    request = urllib.request.Request(f"{base}/api/analyze", data=payload,
                                     headers={"Content-Type": "application/json"}, method="POST")
    with urllib.request.urlopen(request, timeout=600) as response:
        return json.loads(response.read())


def parse_expected(path: Path) -> dict[str, set[int]]:
    """Read EXPECTED.md and return {filename: {lines}} using the section headings."""
    expected: dict[str, set[int]] = {}
    current = None
    for raw in path.read_text(encoding="utf-8").splitlines():
        heading = re.match(r"^## (\S+)", raw)
        if heading:
            current = heading.group(1)
            expected[current] = set()
            continue
        if "[negative control]" in raw:
            continue  # correct code: a finding here would be a false positive
        row = re.match(r"^\| [A-Z]\d+ \| (\d+) \|", raw)
        if row and current:
            expected[current].add(int(row.group(1)))
    return expected


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--base", default="http://127.0.0.1:8000")
    parser.add_argument("--execute", action="store_true")
    parser.add_argument("--report", action="store_true")
    parser.add_argument("--json", type=Path, default=ROOT / "reports" / "evaluation" / "multi_error.json")
    args = parser.parse_args()

    expected = parse_expected(SAMPLES / "EXPECTED.md")
    summary_rows = []

    for language, filename in FILES:
        source = (SAMPLES / filename).read_text(encoding="utf-8")
        result = analyze(args.base, source, language, args.execute)
        findings = sorted(result["findings"], key=lambda item: item["line"])
        found_lines = {item["line"] for item in findings}
        want = expected.get(filename, set())
        hit = want & found_lines
        missed = sorted(want - found_lines)

        print(f"\n{'=' * 78}\n{filename}  ({len(source.splitlines())} lines, language={language})")
        print(f"findings reported: {len(findings)}   expected: {len(want)}   "
              f"hit: {len(hit)}   missed: {len(missed)}")
        if missed:
            print(f"missed lines: {missed}")

        if args.report:
            for item in findings:
                print(f"\n[{item['id'][:8]}] line {item['line']}  {item['category']}/{item['severity']}"
                      f"  source={item['source']}  confidence={item['confidence']}")
                print(f"  code : {item['code'][:110]}")
                print(f"  why  : {item['reason'][:300]}")
                print(f"  fix  : {item['suggestion'][:200]}")
                if item.get("corrected_code"):
                    first = item["corrected_code"].splitlines()[item["line"] - 1: item["line"] + 1]
                    print(f"  patch: {' / '.join(line.strip() for line in first)[:160]}")

        summary_rows.append({
            "file": filename, "language": language, "lines": len(source.splitlines()),
            "reported": len(findings), "expected": len(want), "hit": len(hit),
            "missed_lines": missed,
            "execution_confirmed": sum(1 for item in findings
                                       if item.get("metadata", {}).get("execution_confirmed")),
            "with_fix": sum(1 for item in findings if item.get("corrected_code")),
        })

    total_reported = sum(row["reported"] for row in summary_rows)
    total_expected = sum(row["expected"] for row in summary_rows)
    total_hit = sum(row["hit"] for row in summary_rows)
    print(f"\n{'=' * 78}")
    print(f"TOTAL reported {total_reported}  |  planted {total_expected}  |  "
          f"matched {total_hit} ({total_hit / max(total_expected, 1):.1%})")
    print("NOTE: the expected list was written alongside the rules, so this is a plumbing check "
          "and an upper bound, not an independent benchmark.")

    args.json.parent.mkdir(parents=True, exist_ok=True)
    args.json.write_text(json.dumps({
        "files": summary_rows, "total_reported": total_reported,
        "total_expected": total_expected, "total_matched": total_hit,
        "caveat": "expected-line table written with the rules; upper bound, not independent",
    }, indent=2))
    print(f"written: {args.json}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
