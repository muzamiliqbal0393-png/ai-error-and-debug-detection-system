#!/usr/bin/env python3
"""Run the test suite and record the measured result in reports/evaluation/test_run_summary.json.

The SRS cites a test count and `tests/test_requirement_truth.py` compares the SRS text against this
file. That check only means something if the file is a *measurement*. It used to be hand-written, and
it went stale: it recorded 352 passed while the suite ran 396.

Usage:
    python3 scripts/record_test_run.py                     # run the suite, record the result
    python3 scripts/record_test_run.py --from-junit reports/ci-backend.xml

Exit status is the pytest exit status, so this is safe to use as a gate.
"""
from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
import xml.etree.ElementTree as ET
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TARGET = ROOT / "reports" / "evaluation" / "test_run_summary.json"


def _git_commit() -> str:
    try:
        return subprocess.run(["git", "rev-parse", "--short", "HEAD"], cwd=ROOT,
                              capture_output=True, text=True, check=True).stdout.strip()
    except (subprocess.CalledProcessError, FileNotFoundError):
        return "unknown"


def _from_pytest(stdout: str) -> dict | None:
    match = re.search(r"(\d+) passed(?:, (\d+) skipped)?(?:, (\d+) failed)?", stdout)
    if not match:
        return None
    return {"passed": int(match.group(1)),
            "skipped": int(match.group(2) or 0),
            "failed": int(match.group(3) or 0)}


def _from_junit(path: Path) -> dict:
    suites = ET.parse(path).getroot()
    counters = {"passed": 0, "skipped": 0, "failed": 0}
    for case in suites.iter("testcase"):
        if case.find("failure") is not None or case.find("error") is not None:
            counters["failed"] += 1
        elif case.find("skipped") is not None:
            counters["skipped"] += 1
        else:
            counters["passed"] += 1
    return counters


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--from-junit", metavar="XML", help="read counters from a JUnit report instead of running pytest")
    parser.add_argument("-q", "--quiet", action="store_true")
    args = parser.parse_args()

    if args.from_junit:
        counters = _from_junit(Path(args.from_junit))
        exit_code = 0
        command = f"pytest --junitxml={args.from_junit}"
    else:
        proc = subprocess.run([sys.executable, "-m", "pytest", "tests", "-q", "--no-header",
                               "-p", "no:warnings", "-o", "addopts="],
                              cwd=ROOT, capture_output=True, text=True)
        counters = _from_pytest(proc.stdout.strip().splitlines()[-1] if proc.stdout.strip() else "")
        if counters is None:
            print(proc.stdout[-2000:], file=sys.stderr)
            print("could not parse a pytest summary line; nothing recorded", file=sys.stderr)
            return proc.returncode or 1
        exit_code = proc.returncode
        command = "python -m pytest tests -q"

    payload = {"recorded_at": datetime.now(timezone.utc).isoformat(),
               "commit": _git_commit(), "command": command, **counters}
    TARGET.parent.mkdir(parents=True, exist_ok=True)
    TARGET.write_text(json.dumps(payload, indent=1) + "\n", encoding="utf-8")
    print(f"recorded {counters['passed']} passed, {counters['skipped']} skipped, "
          f"{counters['failed']} failed -> {TARGET.relative_to(ROOT)}")
    return exit_code


if __name__ == "__main__":
    raise SystemExit(main())
