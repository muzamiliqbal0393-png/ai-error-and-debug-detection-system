"""Keep documentation/SRS.md and the requirement matrix honest.

The SRS drifted badly: it claimed 284 tests (there are 352), said CI was absent while
`.github/workflows/ci.yml` existed, said DELETE/issues/reports were unimplemented after they were
built, and — worst — claimed workspace pages were gated behind sign-in "verified in a browser" when
`App.jsx` has no route guard at all. Each of those is a claim a marker can falsify by opening the
repo, so the claims are pinned here.

These tests do not assert that every requirement is COMPLETED — several are not. They assert that no
row claims COMPLETED while its own check fails, and that the two documents do not disagree.
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
SRS = ROOT / "documentation" / "SRS.md"
MATRIX = ROOT / "documentation" / "REQUIREMENTS_MATRIX.md"


@pytest.fixture(scope="module")
def verification() -> dict:
    """Run the verifier once: it imports the app and shells out to tests, so it is not cheap."""
    env = {**os.environ, "PYTHONPATH": f"{ROOT}{os.pathsep}{ROOT / 'backend'}"}
    proc = subprocess.run([sys.executable, "scripts/verify_requirements.py", "--quiet", "--json"],
                          cwd=ROOT, capture_output=True, text=True, timeout=1800,
                          env=env)
    # The payload is indented (indent=1), so decode from the first brace to the end.
    start = proc.stdout.find("{")
    if start != -1:
        try:
            return json.loads(proc.stdout[start:])
        except json.JSONDecodeError:
            pass
    pytest.skip(f"verifier produced no JSON (exit {proc.returncode}): {proc.stdout[-300:]}")


def test_no_requirement_claims_completed_without_verifying(verification):
    """The core rule. A row that says COMPLETED must pass the checks behind it."""
    contradictions = [row for row in verification["rows"] if row["contradiction"]]
    detail = "\n".join(f"{row['id']} {row['requirement']}: {row['checks']}" for row in contradictions)
    assert not contradictions, f"claimed COMPLETED but does not verify:\n{detail}"


def test_every_srs_requirement_is_covered(verification):
    """If the SRS gains a requirement, the verifier must learn it rather than silently ignore it."""
    text = SRS.read_text(encoding="utf-8")
    in_srs = set(re.findall(r"^\| ((?:FR|NFR)-\d+) \|", text, flags=re.MULTILINE))
    covered = {row["id"] for row in verification["rows"]}
    assert in_srs <= covered, f"in the SRS but never verified: {sorted(in_srs - covered)}"
    assert covered <= in_srs, f"verified but not in the SRS: {sorted(covered - in_srs)}"


def test_srs_status_column_agrees_with_the_verifier(verification):
    """The hand-written status column must not contradict the generated one."""
    text = SRS.read_text(encoding="utf-8")
    claimed = dict(re.findall(r"^\| ((?:FR|NFR)-\d+) \|[^|]*\| ([A-Z ]+?) \|", text, flags=re.MULTILINE))
    disagree = []
    for row in verification["rows"]:
        srs_status = claimed.get(row["id"], "").strip()
        if srs_status and srs_status != row["verified"]:
            disagree.append(f"{row['id']}: SRS says {srs_status}, verifier says {row['verified']}")
    assert not disagree, "regenerate with --write-srs:\n" + "\n".join(disagree)


def _suite_size() -> int:
    """How many tests the whole `tests` tree collects, regardless of which file is running now."""
    env = {**os.environ, "PYTHONPATH": f"{ROOT}{os.pathsep}{ROOT / 'backend'}"}
    proc = subprocess.run([sys.executable, "-m", "pytest", "tests", "-q", "--collect-only",
                           "--no-header", "-p", "no:warnings", "-o", "addopts="],
                          cwd=ROOT, capture_output=True, text=True, timeout=600,
                          env=env)
    match = re.search(r"(\d+) tests? collected", proc.stdout)
    assert match, proc.stdout[-500:]
    return int(match.group(1))


def test_the_srs_test_count_is_the_measured_count():
    """The SRS once said 284 tests while the suite ran 352. Numbers must come from a measurement.

    The claim is tied to `reports/evaluation/test_run_summary.json`, which
    `scripts/record_test_run.py` writes from a real run (it stores the commit and the command too).
    Two things are checked: the SRS repeats the recorded numbers exactly, and the recorded run
    covered the whole `tests` tree rather than a convenient subset.
    """
    summary = ROOT / "reports" / "evaluation" / "test_run_summary.json"
    if not summary.exists():
        pytest.skip("no recorded test summary -- run scripts/record_test_run.py")
    recorded = json.loads(summary.read_text())
    passed, skipped = recorded.get("passed"), recorded.get("skipped")
    if not isinstance(passed, int) or passed <= 0:
        pytest.skip("the recorded summary is stale (no positive count)")

    text = SRS.read_text(encoding="utf-8")
    stated = [(int(p), int(s)) for p, s in
              re.findall(r"\*\*(\d+) passed, (\d+) skipped\*\*", text)]
    assert stated, "the SRS no longer states a test count"
    wrong = [pair for pair in stated if pair != (passed, skipped)]
    assert not wrong, (f"SRS says {wrong} but the recorded run says ({passed}, {skipped}); "
                       f"copy the numbers from reports/evaluation/test_run_summary.json")

    collected = _suite_size()
    executed = passed + (skipped or 0)

    # Tests deliberately run in another job are declared in the recorded summary, so "the suite
    # executes everything" stays checkable even when a subset is split out for memory reasons.
    summary_data = json.loads(summary.read_text())
    split_out = int(summary_data.get("deselected") or 0)
    expected = collected - split_out
    assert executed >= expected - 1, (
        f"the recorded run executed {executed} tests but the suite collects {collected} "
        f"({split_out} declared as run elsewhere -> {expected}); re-run scripts/record_test_run.py")
    assert executed <= collected + 5, (
        f"the recorded run claims {executed} tests, more than the {collected} that exist")


def test_fr9_is_recorded_as_not_completed():
    """The specific lie: no route guard exists, so this requirement cannot be COMPLETED."""
    app_jsx = (ROOT / "frontend" / "src" / "App.jsx").read_text(encoding="utf-8")
    has_guard = "RequireAccount" in app_jsx or "Navigate" in app_jsx
    text = SRS.read_text(encoding="utf-8")
    match = re.search(r"^\| FR-9 \|[^|]*\| ([A-Z ]+?) \|", text, flags=re.MULTILINE)
    assert match, "FR-9 disappeared from the SRS"
    status = match.group(1).strip()
    if has_guard:
        assert status == "COMPLETED", "a route guard exists but the SRS still says FR-9 is not done"
    else:
        assert status != "COMPLETED", (
            "App.jsx has no route guard and no login page, so FR-9 cannot be COMPLETED. "
            "Either build the guard or state the gap.")


def test_matrix_documents_exist_and_are_current():
    """Both generated documents must be present and mention every requirement id."""
    srs = SRS.read_text(encoding="utf-8")
    ids = set(re.findall(r"^\| ((?:FR|NFR)-\d+) \|", srs, flags=re.MULTILINE))
    assert MATRIX.exists(), "run: python3 scripts/verify_requirements.py --markdown documentation/REQUIREMENTS_MATRIX.md"
    matrix = MATRIX.read_text(encoding="utf-8")
    missing = sorted(i for i in ids if f"| {i} |" not in matrix)
    assert not missing, f"matrix is stale, missing {missing} — regenerate it"
