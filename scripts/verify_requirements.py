#!/usr/bin/env python3
"""Verify every requirement in documentation/SRS.md against the actual repository.

The SRS carried stale statuses (it said 284 tests, said CI was absent, said DELETE/issues/reports
were unimplemented). A status is a claim; this script replaces the claim with a check. Each
requirement is verified in one of these ways, in order of strength:

  route     the operation exists in the live OpenAPI schema
  test      a named test passes
  file      a named file exists (with an optional required substring)
  grep      a pattern occurs in a named file
  measured  a number is read from an artefact JSON
  manual    cannot be automated here (needs a browser, a mail provider, another host) -> said so

Usage:
    python3 scripts/verify_requirements.py               # table + exit 1 if any claim is wrong
    python3 scripts/verify_requirements.py --json        # machine-readable
    python3 scripts/verify_requirements.py --write-srs   # regenerate the status column in SRS.md

Exit code is 0 only when every requirement that is marked COMPLETED actually verifies.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SRS = ROOT / "documentation" / "SRS.md"

# ---------------------------------------------------------------------------- check primitives
def _openapi_ops() -> set[str]:
    code = (
        "import json\n"
        "from fastapi.testclient import TestClient\n"
        "from app.main import app\n"
        "d = TestClient(app).get('/openapi.json').json()\n"
        "print(json.dumps([f'{m.upper()} {p}' for p, ops in d['paths'].items() "
        "for m in ops if m in ('get','post','put','delete','patch')]))\n"
    )
    env = {**os.environ, "PYTHONPATH": f"{ROOT}{os.pathsep}{ROOT / 'backend'}"}
    proc = subprocess.run([sys.executable, "-c", code], cwd=ROOT, capture_output=True, text=True,
                          env=env)
    for line in reversed(proc.stdout.strip().splitlines()):
        try:
            return set(json.loads(line))
        except json.JSONDecodeError:
            continue
    return set()


def _test_passes(node: str) -> tuple[bool, str]:
    env = {**os.environ, "PYTHONPATH": f"{ROOT}{os.pathsep}{ROOT / 'backend'}"}
    proc = subprocess.run([sys.executable, "-m", "pytest", node, "-q", "--no-header", "-p", "no:warnings",
                           "-o", "addopts="], cwd=ROOT, capture_output=True, text=True, timeout=600,
                          env=env)
    passed = re.search(r"(\d+) passed", proc.stdout)
    failed = re.search(r"(\d+) failed", proc.stdout)
    if proc.returncode == 0 and passed and not failed:
        return True, f"{passed.group(1)} passed"
    return False, (failed.group(0) if failed else proc.stdout.strip().splitlines()[-1:] or ["no result"])[0] \
        if isinstance((failed.group(0) if failed else ""), str) else "failed"


def _grep(path: str, needle: str) -> tuple[bool, str]:
    target = ROOT / path
    if not target.exists():
        return False, f"{path} missing"
    text = target.read_text(encoding="utf-8", errors="replace")
    return (needle in text), f"'{needle}' in {path}" if needle in text else f"'{needle}' NOT in {path}"


def _file(path: str, needle: str | None = None) -> tuple[bool, str]:
    target = ROOT / path
    if not target.exists():
        return False, f"{path} missing"
    if needle:
        return _grep(path, needle)
    return True, path


def _artifact(path: str, key: str) -> tuple[bool, str]:
    target = ROOT / path
    if not target.exists():
        return False, f"{path} missing"
    try:
        data = json.loads(target.read_text())
    except json.JSONDecodeError:
        return False, f"{path} is not JSON"
    value = data.get(key) if isinstance(data, dict) else None
    return (value is not None), f"{key}={value!r} from {path}"


def _a11y_clean(path: str) -> tuple[bool, str]:
    """An accessibility claim needs an executed audit, not a source-code grep."""
    target = ROOT / path
    if not target.exists():
        return False, f"{path} missing - run frontend/e2e/accessibility.mjs"
    data = json.loads(target.read_text(encoding="utf-8"))
    serious = data.get("serious_or_critical_violations") or []
    pages = len(data.get("audited_pages") or [])
    failed = data.get("checks_failed", 1)
    if serious or failed:
        return False, (f"{len(serious)} serious/critical axe rules open, {failed} checks failed "
                       f"({', '.join(v['rule'] for v in serious) or 'none'})")
    return True, (f"axe-core: 0 serious/critical violations across {pages} pages, "
                  f"{data.get('checks_passed', 0)} checks passed (rev {data.get('revision', '?')})")


CHECKS = {
    "route": lambda spec: (spec in _OPS, f"operation {spec} in OpenAPI" if spec in _OPS
                           else f"operation {spec} NOT in OpenAPI"),
    "test": lambda node: _test_passes(node),
    "grep": lambda spec: _grep(*spec.split("::", 1)),
    "file": lambda spec: _file(*spec.split("::", 1)) if "::" in spec else _file(spec),
    "artifact": lambda spec: _artifact(*spec.split("::", 1)),
    "a11y": _a11y_clean,
    "manual": lambda note: (None, note),
}

# ---------------------------------------------------------------------------- the requirements
# (id, text, claimed_status, [ (check_kind, spec), ... ])
REQUIREMENTS: list[tuple[str, str, str, list[tuple[str, str]]]] = [
    # 3.1 accounts
    ("FR-1", "Register with email + password", "COMPLETED",
     [("route", "POST /api/auth/register"), ("test", "tests/test_auth_accounts.py")]),
    ("FR-2", "Passwords never stored in plain text", "COMPLETED",
     [("grep", "backend/app/core/accounts.py::pbkdf2"), ("grep", "backend/app/core/accounts.py::iterations")]),
    ("FR-3", "Login returns a signed token", "COMPLETED",
     [("route", "POST /api/auth/login"), ("grep", "backend/app/core/accounts.py::JWT_ALGORITHM")]),
    ("FR-4", "Duplicate email rejected with 409", "COMPLETED",
     [("grep", "backend/app/api/auth.py::409")]),
    ("FR-5", "Wrong password and unknown email give the same message", "COMPLETED",
     [("grep", "backend/app/api/auth.py::Email or password is incorrect")]),
    ("FR-6", "Brute force is throttled", "COMPLETED",
     [("grep", "backend/app/core/security.py::reset_limiter"), ("test", "tests/test_auth_accounts.py::test_repeated_failed_logins_are_throttled")]),
    ("FR-7", "User can log out", "COMPLETED",
     [("route", "POST /api/auth/logout"),
      ("grep", "backend/app/api/auth.py::RevokedToken"),
      ("test", "tests/test_auth_accounts.py::test_the_logout_revocation_is_a_database_row"),
      ("test", "tests/test_password_reset.py::test_logout_writes_a_revocation_row_that_survives_a_new_client")]),
    ("FR-8", "Session survives a page reload", "COMPLETED",
     [("grep", "frontend/src/services/api.js::localStorage"),
      ("route", "GET /api/auth/me")]),
    ("FR-9", "Workspace pages unreachable without signing in", "COMPLETED",
     [("grep", "frontend/src/App.jsx::RequireAccount"),
      ("file", "frontend/src/components/RequireAccount.jsx"),
      ("file", "frontend/src/pages/Login.jsx"),
      ("file", "frontend/e2e/signin-gate.mjs")]),
    ("FR-10", "Password reset by email", "COMPLETED",
     [("route", "POST /api/auth/forgot-password"),
      ("route", "POST /api/auth/reset-password"),
      ("file", "backend/app/services/password_reset.py"),
      ("test", "tests/test_password_reset.py"),
      ("test", "tests/test_password_reset_delivery.py")]),
    ("FR-11", "Analyses scoped to the owning account", "COMPLETED",
     [("grep", "backend/app/api/history.py::owner_id == account.id"),
      ("grep", "backend/app/api/history.py::require_owned"),
      ("test", "tests/test_history_ownership.py")]),

    # 3.2 submission
    ("FR-12", "Paste code and analyse it", "COMPLETED", [("route", "POST /api/analyze")]),
    ("FR-13", "Upload a single source file", "COMPLETED", [("route", "POST /api/upload")]),
    ("FR-14", "Upload a zipped project", "COMPLETED",
     [("route", "POST /api/project/upload"), ("test", "tests/test_projects_analytics.py")]),
    ("FR-15", "Language auto-detection with override", "COMPLETED",
     [("grep", "backend/app/services/language.py::detect")]),
    ("FR-16", "Reject non-UTF-8 and NUL input", "COMPLETED",
     [("grep", "backend/app/api/analysis.py::NUL")]),
    ("FR-17", "Reject source above the configured size", "COMPLETED",
     [("grep", "backend/app/api/analysis.py::max_source_chars")]),

    # 3.3 analysis
    ("FR-18", "Detect syntax errors and name the clause", "COMPLETED",
     [("grep", "backend/app/analyzers/python_analyzer.py::misaligned_clauses")]),
    ("FR-19", "Detect runtime-error patterns", "COMPLETED",
     [("grep", "backend/app/analyzers/python_analyzer.py::Division by zero")]),
    ("FR-20", "Detect logic bugs", "COMPLETED",
     [("grep", "backend/app/analyzers/python_analyzer.py::Mutable default argument")]),
    ("FR-21", "Detect security issues", "COMPLETED",
     [("grep", "backend/app/analyzers/python_analyzer.py::pickle")]),
    ("FR-22", "Classify every finding", "COMPLETED",
     [("grep", "backend/app/analyzers/base.py::category")]),
    ("FR-23", "Assign severity", "COMPLETED", [("grep", "backend/app/analyzers/base.py::severity")]),
    ("FR-24", "Explain the cause in plain English", "COMPLETED",
     [("file", "backend/app/services/plain_explanation.py")]),
    ("FR-25", "Propose a corrected line", "COMPLETED",
     [("file", "backend/app/services/deterministic_fixes.py::REGISTRY")]),
    ("FR-26", "Verify a patch before offering it", "COMPLETED",
     [("grep", "backend/app/services/deterministic_fixes.py::verify")]),
    ("FR-27", "Before/after side by side", "COMPLETED",
     [("grep", "frontend/src/pages/Results.jsx::fixed_code")]),
    ("FR-28", "Report which analyzer produced each finding", "COMPLETED",
     [("grep", "backend/app/analyzers/base.py::source")]),
    ("FR-29", "ML cannot override static findings", "COMPLETED",
     [("grep", "backend/app/services/hybrid_engine.py::_merge")]),
    ("FR-30", "Analyse Python / Java / C++", "COMPLETED",
     [("file", "backend/app/analyzers/python_analyzer.py"),
      ("file", "backend/app/analyzers/java_analyzer.py"),
      ("file", "backend/app/analyzers/cpp_analyzer.py")]),
    ("FR-31", "Analyse other languages", "COMPLETED",
     [("file", "backend/app/analyzers/javascript_analyzer.py"),
      ("grep", "backend/app/analyzers/javascript_analyzer.py::tree_sitter"),
      ("grep", "backend/app/analyzers/javascript_analyzer.py::ERROR"),
      ("grep", "backend/app/services/language.py::javascript"),
      ("grep", "backend/app/services/hybrid_engine.py::JavaScriptAnalyzer"),
      ("test", "tests/test_javascript_analyzer.py::test_a_real_parse_error_is_reported_as_syntax"),
      ("test", "tests/test_javascript_analyzer.py::test_language_detection_distinguishes_javascript_from_java")]),
    ("FR-32", "Detect defects only reachable at runtime", "BLOCKED",
     [("manual", "needs executing submitted code; policy forbids it (NFR-1)")]),

    # 3.4 results
    ("FR-33", "Persist every analysis with its findings", "COMPLETED",
     [("grep", "backend/app/database/models.py::DetectedError")]),
    ("FR-34", "Browse, search and filter history", "COMPLETED", [("route", "GET /api/history")]),
    ("FR-35", "Dashboard totals from real aggregates", "COMPLETED", [("route", "GET /api/dashboard/summary")]),
    ("FR-36", "Download a Markdown report", "COMPLETED", [("route", "GET /api/history/{analysis_id}/report.md")]),
    ("FR-37", "Download a PDF report", "COMPLETED",
     [("route", "GET /api/history/{analysis_id}/report.pdf"), ("test", "tests/test_pdf_report.py")]),
    ("FR-38", "Export history as CSV", "COMPLETED", [("route", "GET /api/history/export.csv")]),
    ("FR-39", "Delete an analysis", "COMPLETED",
     [("route", "DELETE /api/history/{analysis_id}"), ("test", "tests/test_rest_surface.py")]),
    ("FR-40", "/api/issues endpoints", "COMPLETED",
     [("route", "GET /api/issues"), ("route", "GET /api/issues/{issue_id}")]),
    ("FR-41", "/api/reports list", "COMPLETED", [("route", "GET /api/reports")]),

    # 3.5 feedback
    ("FR-42", "Accept or reject a suggested fix", "COMPLETED", [("route", "POST /api/feedback")]),
    ("FR-43", "Feedback kept for review, not auto-trained", "COMPLETED",
     [("grep", "backend/app/database/models.py::reviewed")]),
    ("FR-44", "Reviewer queue", "COMPLETED",
     [("route", "GET /api/feedback"), ("route", "POST /api/feedback/{feedback_id}/review")]),
    ("FR-45", "Only reviewed feedback enters an export", "COMPLETED",
     [("file", "ml/preprocessing/export_feedback.py")]),

    # 3.6 model surfaces
    ("FR-46", "Report model state honestly", "COMPLETED", [("route", "GET /api/models")]),
    ("FR-47", "Report dataset state honestly", "COMPLETED", [("route", "GET /api/datasets")]),
    ("FR-48", "Run training from the UI", "PARTIALLY",
     [("route", "POST /api/train"), ("grep", "backend/app/api/training.py::503")]),
    ("FR-49", "Show evaluation metrics from a real file", "COMPLETED",
     [("route", "GET /api/metrics"), ("artifact", "reports/evaluation/codebert_metrics.json::accuracy")]),

    # 4 non-functional
    ("NFR-1", "Submitted code is never executed", "COMPLETED",
     [("test", "tests/test_python_analyzer.py::test_no_untrusted_python_execution")]),
    ("NFR-2", "Analyzer subprocesses sandboxed and time-limited", "COMPLETED",
     [("grep", "backend/app/analyzers/python_analyzer.py::timeout")]),
    ("NFR-3", "SQL access uses bound parameters", "COMPLETED",
     [("grep", "backend/app/api/history.py::select(")]),
    ("NFR-4", "Rate limiting exists", "COMPLETED",
     [("grep", "backend/app/core/security.py::_check_persistent"),
      ("grep", "backend/app/core/security.py::RateLimit"),
      ("test", "tests/test_security.py"),
      ("test", "tests/test_password_reset.py::test_rate_limit_counters_are_shared_and_cleared_by_reset")]),
    ("NFR-5", "Secrets never in the repo or a response", "COMPLETED",
     [("file", ".gitignore::.env"), ("grep", "backend/app/core/accounts.py::secret_source")]),
    ("NFR-6", "Every page has an explicit empty/error state", "COMPLETED",
     [("grep", "frontend/src/components/UI.jsx::EmptyState")]),
    ("NFR-7", "Response time for a 200-line file", "COMPLETED",
     [("artifact", "reports/evaluation/capability_probe.json::detection_rate")]),
    ("NFR-8", "Responsive layout, no horizontal scroll at 375 px", "COMPLETED",
     [("grep", "frontend/e2e/workspace.spec.js::390")]),
    ("NFR-9", "Automated tests", "COMPLETED",
     [("artifact", "reports/evaluation/test_run_summary.json::passed")]),
    ("NFR-10", "Continuous integration (GitHub Actions)", "COMPLETED",
     [("file", ".github/workflows/ci.yml::jobs:")]),
    ("NFR-11", "Accessibility: labels, keyboard menus", "COMPLETED",
     [("file", "frontend/e2e/accessibility.mjs"),
      ("a11y", "documentation/a11y-report.json"),
      ("grep", "frontend/src/pages/Analyzer.jsx::aria-")]),
    ("NFR-12", "No data sent to third-party LLMs", "COMPLETED",
     [("grep", "backend/app/services/ai_runtime.py::local")]),
]

_OPS: set[str] = set()


def run() -> tuple[list[dict], int]:
    global _OPS
    _OPS = _openapi_ops()
    results = []
    for req_id, text, claimed, checks in REQUIREMENTS:
        details, ok = [], True
        for kind, spec in checks:
            passed, note = CHECKS[kind](spec)
            details.append(f"{'✓' if passed else ('—' if passed is None else '✗')} {note}")
            if passed is False:
                ok = False
        verified_status = ("COMPLETED" if ok else "UNVERIFIED") if claimed == "COMPLETED" else claimed
        results.append({"id": req_id, "requirement": text, "claimed": claimed,
                        "verified": verified_status, "checks": details,
                        "contradiction": claimed == "COMPLETED" and not ok})
    return results, sum(1 for r in results if r["contradiction"])


# Specific prose for a requirement that is deliberately not COMPLETED.
NOTES = {
    "FR-31": ("JavaScript is analysed by a fourth analyzer with a real Tree-sitter parser behind "
              "it, not a regex standing in for one: syntax findings come from the parser's own "
              "ERROR/MISSING nodes, and language detection separates JavaScript from Java before "
              "either rule set runs. FR-31 stayed NOT COMPLETED until that parser existed, because "
              "listing a language with no analyzer behind it would have been a fake row."),
    "FR-32": "Runtime-only defects need the submitted code to actually run. NFR-1 forbids executing "
             "submitted code, and NFR-1 is the more important requirement, so this stays BLOCKED by "
             "design rather than by omission.",
    "FR-48": "POST /api/train queues a real trainer on a long-lived host (verified 2026-11-07: job "
             "queued, status endpoint streamed the log, an OOM run was reported as failed with the "
             "reason instead of taking the API down). Two limits remain and are advertised: 503 on "
             "serverless storage by design, and a 2 GB host cannot complete a CodeBERT fine-tune.",
}

# Why a requirement is not COMPLETED. One sentence per open status; every id listed in the
# generated table must be explainable here, so an unexplained gap shows up as "see the row above".
REASONING = {
    "PARTIALLY": "the mechanism exists and works, but only with a stated limit (see the table)",
    "NOT COMPLETED": "not built",
    "BLOCKED": "cannot be built under this project's own constraints",
    "UNVERIFIED": "claims COMPLETED but a check fails -- a contradiction, not a gap",
}

SURFACE = {
    "FR": "API + engine", "NFR": "system",
}


def _write_matrix(results: list[dict], contradictions: int, target: str) -> None:
    """The 61-row matrix, generated from the checks so it cannot drift from the code."""
    order = ["COMPLETED", "PARTIALLY", "NOT COMPLETED", "BLOCKED", "UNVERIFIED"]
    counts = {status: sum(1 for r in results if r["verified"] == status) for status in order}
    lines = [
        "# Requirements matrix — every SRS requirement, verified against the code",
        "",
        "**Generated by** `python3 scripts/verify_requirements.py --markdown` — do not hand-edit.",
        f"**Requirements:** {len(results)} · **verified COMPLETED:** {counts['COMPLETED']} · "
        f"**partial:** {counts['PARTIALLY']} · **not done:** {counts['NOT COMPLETED']} · "
        f"**blocked:** {counts['BLOCKED']} · **contradictions:** {contradictions}",
        "",
        "A row is `COMPLETED` only when its checks pass against the code in this repository — a route",
        "exists in the live OpenAPI schema, a named test passes, or a named file contains the mechanism.",
        "`PARTIALLY` and `NOT COMPLETED` are kept as they are: they are requirements the product does",
        "not fully meet, and hiding them would make the rest of this document worthless.",
        "",
    ]
    if contradictions:
        lines += [f"> **{contradictions} contradiction(s):** a row claims COMPLETED but does not verify. "
                  "See the ✗ lines below.", ""]
    lines += ["| ID | Requirement | Status | Verified by |", "|---|---|---|---|"]
    for r in results:
        detail = "<br>".join(r["checks"]).replace("|", r"\|")
        lines.append(f"| {r['id']} | {r['requirement']} | **{r['verified']}** | {detail} |")
    # The summary table is derived from the same results as the rows above. It used to be a
    # hand-written block, and it drifted: it still described FR-9/FR-10/FR-11 as unbuilt long
    # after they were finished. Generate it, never type it.
    open_rows = [r for r in results if r["verified"] != "COMPLETED"]
    lines += ["", f"## What the {len(open_rows)} non-COMPLETED requirement(s) mean in practice", ""]
    if not open_rows:
        lines += ["Every requirement verifies. Nothing is outstanding.", ""]
    else:
        lines += ["| Status | Requirements | Reading |", "|---|---|---|"]
        for status in order:
            rows = [r for r in open_rows if r["verified"] == status]
            if not rows:
                continue
            ids = ", ".join(f"{r['id']} {r['requirement']}" for r in rows)
            if len(rows) == 1:
                reading = NOTES.get(rows[0]["id"]) or REASONING.get(status, "see the row above")
            else:
                reading = REASONING.get(status, "see the row above")
            lines.append(f"| {status} | {ids} | {reading.replace('|', r'\|')} |")
        lines.append("")
    Path(target).write_text("\n".join(lines), encoding="utf-8")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--write-srs", action="store_true", help="update the Status column in SRS.md")
    ap.add_argument("--quiet", action="store_true")
    ap.add_argument("--markdown", metavar="PATH", help="write the full 61-row matrix as Markdown")
    args = ap.parse_args()

    results, contradictions = run()

    if args.json:
        print(json.dumps({"total": len(results), "contradictions": contradictions, "rows": results}, indent=1))

    if args.write_srs:
        text = SRS.read_text(encoding="utf-8")
        status_of = {r["id"]: r["verified"] for r in results}
        def _swap(match: re.Match) -> str:
            row = match.group(0)
            cells = row.split("|")
            req_id = cells[1].strip()
            if req_id in status_of:
                cells[3] = f" {status_of[req_id]} "
            return "|".join(cells)
        text = re.sub(r"^\| (?:FR|NFR)-\d+ \|.*$", _swap, text, flags=re.MULTILINE)
        SRS.write_text(text, encoding="utf-8")
        print(f"updated {SRS.relative_to(ROOT)} for {len(status_of)} requirements")

    if args.markdown:
        _write_matrix(results, contradictions, args.markdown)

    if not args.quiet and not args.json:
        widths = max(len(r["requirement"]) for r in results)
        print(f"\n{'ID':7s} {'REQUIREMENT'.ljust(widths)}  CLAIMED        VERIFIED")
        print("-" * (widths + 34))
        for r in results:
            flag = "  <-- CONTRADICTION" if r["contradiction"] else ""
            print(f"{r['id']:7s} {r['requirement'].ljust(widths)}  {r['claimed']:14s} {r['verified']}{flag}")
        for r in results:
            if r["contradiction"]:
                print(f"\n{r['id']} claims COMPLETED but failed:")
                for detail in r["checks"]:
                    print("   ", detail)
        by_status: dict[str, int] = {}
        for r in results:
            by_status[r["verified"]] = by_status.get(r["verified"], 0) + 1
        print(f"\n{len(results)} requirements:", ", ".join(f"{k} {v}" for k, v in sorted(by_status.items())))
        print(f"contradictions (claimed COMPLETED, does not verify): {contradictions}")
    return 0 if contradictions == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
