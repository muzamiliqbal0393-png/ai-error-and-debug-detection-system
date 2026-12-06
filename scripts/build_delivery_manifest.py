#!/usr/bin/env python3
"""Regenerate DELIVERY_MANIFEST.json from measurements, never from memory.

The previous manifest was hand-written and drifted: it claimed 52 backend tests (there are 352),
said the model checkpoints were not included (real LoRA weights are in ``ml/checkpoints``), and
listed ``docker_execution`` / ``production_browser_e2e`` as verified on a machine with no Docker
binary and no browser. This script exists so that cannot happen again: every entry in
``verification`` is produced by actually running the thing, and everything that could not be run is
listed in ``not_verified_here`` with the reason.

    python3 scripts/build_delivery_manifest.py          # full run (~2.5 min, runs pytest + e2e)
    python3 scripts/build_delivery_manifest.py --fast    # skip the suites, reuse recorded results

Exit code is 0 even when suites fail -- the manifest records the failure. Read the file, do not
trust the exit code.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
MANIFEST = ROOT / "DELIVERY_MANIFEST.json"


def run(cmd: list[str], cwd: Path = ROOT, env: dict | None = None, timeout: int = 600) -> tuple[int, str]:
    merged = {**os.environ, "PYTHONPATH": f"{ROOT}:{ROOT / 'backend'}", **(env or {})}
    try:
        proc = subprocess.run(cmd, cwd=cwd, env=merged, capture_output=True, text=True, timeout=timeout)
        return proc.returncode, (proc.stdout or "") + (proc.stderr or "")
    except FileNotFoundError:
        return 127, f"{cmd[0]}: not installed"
    except subprocess.TimeoutExpired:
        return 124, f"timeout after {timeout}s"


def tail(text: str, lines: int = 3) -> str:
    return " | ".join(line.strip() for line in text.strip().splitlines()[-lines:] if line.strip())


def git(*args: str) -> str:
    code, out = run(["git", *args], timeout=60)
    return out.strip() if code == 0 else ""


# ----------------------------------------------------------------------------- individual checks
def check_pytest() -> dict:
    # No -q here: pytest.ini already sets it, and a second -q suppresses the "N passed" summary line
    # this parser depends on. That bug reported "0 passed, 0 failed" as a success once.
    # The two ML test files each peak near 900 MB RSS; running them in this process OOM-kills the
    # suite on a 2 GB machine (observed exit 137). They are measured by check_ml_inference() instead,
    # exactly as .github/workflows/ci.yml splits them into their own job.
    code, out = run([sys.executable, "-m", "pytest", "tests", "-p", "no:warnings",
                     "--deselect", "tests/test_ml_inference.py",
                     "--deselect", "tests/test_ai_through_api.py"], timeout=1500)
    match = re.search(r"(\d+) passed(?:, (\d+) skipped)?(?:, (\d+) failed)?", out)
    if not match:
        return {"name": "backend_test_suite", "ok": False, "command": "python -m pytest tests",
                "result": f"could not parse a result line; tail: {tail(out, 2)}",
                "counts": {"passed": 0, "skipped": 0, "failed": -1}}
    passed, skipped, failed = int(match.group(1)), int(match.group(2) or 0), int(match.group(3) or 0)
    return {"name": "backend_test_suite", "ok": code == 0 and failed == 0,
            "command": "python -m pytest tests", "result": f"{passed} passed, {skipped} skipped, {failed} failed",
            "counts": {"passed": passed, "skipped": skipped, "failed": failed}}


def check_e2e() -> dict:
    code, out = run([sys.executable, "scripts/qa_end_to_end.py"], timeout=600)
    match = re.search(r"(\d+) passed, (\d+) failed", out)
    passed, failed = (int(match.group(1)), int(match.group(2))) if match else (0, -1)
    return {"name": "end_to_end_acceptance_gate", "ok": code == 0 and failed == 0,
            "command": "PYTHONPATH=$PWD:$PWD/backend python3 scripts/qa_end_to_end.py",
            "result": f"{passed} passed, {failed} failed", "counts": {"passed": passed, "failed": failed}}


def check_extension() -> dict:
    ext = ROOT / "vscode-extension"
    if not (ext / "node_modules").exists():
        return {"name": "vscode_extension_smoke", "ok": False, "command": "node smoke.js",
                "result": "not run: node_modules absent (npm ci first), and smoke.js needs a live server"}
    code, out = run(["node", "smoke.js"], cwd=ext, timeout=300)
    match = re.search(r"(\d+) passed, (\d+) failed", out)
    passed, failed = (int(match.group(1)), int(match.group(2))) if match else (0, -1)
    return {"name": "vscode_extension_smoke", "ok": code == 0 and failed == 0,
            "command": "cd vscode-extension && node smoke.js", "result": f"{passed} passed, {failed} failed"}


def check_ml_inference() -> dict:
    """Run the ML tests on their own. Returns the honest reason when torch is absent."""
    env = os.environ.copy()
    code, out = run([sys.executable, "-m", "pytest", "tests/test_ml_inference.py",
                     "tests/test_ai_through_api.py", "-p", "no:warnings", "-o", "addopts="],
                    timeout=900)
    match = re.search(r"(\d+) passed(?:, (\d+) skipped)?(?:, (\d+) failed)?", out)
    skipped = re.search(r"skipped", out)
    if not match:
        return {"name": "ml_inference", "ok": False, "command": "pytest tests/test_ml_inference.py tests/test_ai_through_api.py",
                "result": f"could not parse: {tail(out, 2)}"}
    if skipped and skipped.group(0) and "torch not installed" in out:
        return {"name": "ml_inference", "ok": False, "command": "pytest tests/test_ml_inference.py tests/test_ai_through_api.py",
                "result": "not verified: torch not installed in this environment"}
    passed, failed = int(match.group(1)), int(match.group(3) or 0)
    return {"name": "ml_inference", "ok": code == 0 and failed == 0,
            "command": "pytest tests/test_ml_inference.py tests/test_ai_through_api.py",
            "result": f"{passed} passed, {failed} failed"}


def check_checkpoint_artifacts() -> dict:
    """Read the last verify_checkpoints.py run. Does not re-load models (that is check_ml_inference)."""
    path = ROOT / "reports" / "evaluation" / "checkpoint_load_verified.json"
    if not path.exists():
        return {"name": "checkpoint_load_verified", "ok": False, "command": "python3 scripts/verify_checkpoints.py",
                "result": "no artifact: run scripts/verify_checkpoints.py"}
    data = json.loads(path.read_text())
    summary = data.get("summary", {})
    loaded = summary.get("with_weights", 0)
    failed = summary.get("failed", 0)
    return {"name": "checkpoint_load_verified", "ok": loaded > 0 and failed == 0,
            "command": "python3 scripts/verify_checkpoints.py",
            "result": f"{loaded} adapters loaded_and_ran, {summary.get('without_weights', 0)} no_adapter, "
                      f"{failed} failed (verified_at {data.get('verified_at', '?')[:19]})",
            "counts": {"loaded": loaded, "failed": failed}}


def check_accessibility() -> dict:
    path = ROOT / "documentation" / "a11y-report.json"
    if not path.exists():
        return {"name": "accessibility_audit", "ok": False,
                "command": "node frontend/e2e/accessibility.mjs <url>",
                "result": "no report: run the axe audit"}
    data = json.loads(path.read_text())
    serious = data.get("serious_or_critical_violations") or []
    failed = data.get("checks_failed", 1)
    return {"name": "accessibility_audit", "ok": not serious and failed == 0,
            "command": "node frontend/e2e/accessibility.mjs <url>",
            "result": f"axe-core: {len(serious)} serious/critical across "
                      f"{len(data.get('audited_pages') or [])} pages, {data.get('checks_passed', 0)} checks passed",
            "counts": {"violations": len(serious), "passed": data.get("checks_passed", 0)}}


def check_deployment_config() -> dict:
    code, out = run([sys.executable, "-m", "pytest", "tests/test_deployment_checkpoints.py",
                     "tests/test_checkpoint_artifacts.py", "-p", "no:warnings", "-o", "addopts="], timeout=300)
    match = re.search(r"(\d+) passed", out)
    return {"name": "deployment_config_checks", "ok": code == 0,
            "command": "pytest tests/test_deployment_checkpoints.py tests/test_checkpoint_artifacts.py",
            "result": f"{match.group(1)} passed" if match else tail(out, 2)}


def check_frontend_build() -> dict:
    frontend = ROOT / "frontend"
    if not (frontend / "node_modules").exists():
        return {"name": "frontend_production_build", "ok": False, "command": "npm run build",
                "result": "not run: node_modules absent"}
    code, out = run(["npm", "run", "build"], cwd=frontend, timeout=900)
    size = ""
    match = re.search(r"(index-[A-Za-z0-9_-]+\.js)\s+([\d.]+) kB", out)
    if match:
        size = f", entry {match.group(1)} = {match.group(2)} kB"
    return {"name": "frontend_production_build", "ok": code == 0, "command": "cd frontend && npm run build",
            "result": ("success" + size) if code == 0 else tail(out)}


def check_openapi() -> dict:
    code, out = run([sys.executable, "-c",
                     "import json;from fastapi.testclient import TestClient;from app.main import app;"
                     "print(sum(1 for p in TestClient(app).get('/openapi.json').json()['paths'].values() "
                     "for m in p if m in ('get','post','put','delete','patch')))"], timeout=180)
    digits = re.findall(r"^\s*(\d+)\s*$", out, flags=re.MULTILINE)  # the deprecation warning pipes first
    count = int(digits[-1]) if code == 0 and digits else 0
    return {"name": "api_operations", "ok": count > 0, "command": "GET /openapi.json", "result": f"{count} operations",
            "count": count}


def inspect_checkpoints() -> dict:
    """What is actually on disk, in bytes -- not what a previous agent said."""
    result = {}
    root = ROOT / "ml" / "checkpoints"
    if not root.exists():
        return result
    for directory in sorted(p for p in root.iterdir() if p.is_dir()):
        weights = [f for f in directory.rglob("*")
                   if f.is_file() and f.suffix in {".safetensors", ".bin", ".pt", ".pth", ".gguf"}]
        total = sum(f.stat().st_size for f in weights)
        metrics = sorted(str(m.relative_to(ROOT)) for m in directory.rglob("*.json")
                         if "metric" in m.name or m.name in {"results.json", "label_map.json"})
        result[directory.name] = {
            "weights_present": bool(weights),
            "weight_files": len(weights),
            "weight_bytes": total,
            "files": metrics,
        }
    return result


def inspect_evaluation() -> dict:
    result = {}
    for path in sorted((ROOT / "reports" / "evaluation").glob("*.json")):
        try:
            data = json.loads(path.read_text())
        except json.JSONDecodeError:
            continue
        if isinstance(data, dict):
            interesting = {k: v for k, v in data.items()
                           if isinstance(v, (int, float)) and not isinstance(v, bool)}
            systems = data.get("systems") or data.get("models")
            if isinstance(systems, dict) or isinstance(systems, list):
                interesting["systems"] = systems
            result[path.name] = interesting
    return result


def missing_evaluation_inputs() -> list[str]:
    """Files the shipped PDF report reads. If one is absent, its numbers are unverifiable."""
    required = ["baseline_metrics.json", "full_test_tfidf", "full_test_codebert", "python_tfidf", "python"]
    base = ROOT / "reports" / "evaluation"
    return [name for name in required if not (base / name).exists()]


NOT_VERIFIED_REASONS = {
    "docker_execution": "no docker binary in this sandbox; Dockerfiles and compose are validated "
                        "statically only (build on a Docker host or in CI)",
    "production_browser_e2e": "no browser download available here; the build, serving contract and "
                              "every API the pages call are tested instead",
    "live_api_current_build": "the public URL serves a pre-session build: /api/auth/*, /api/analytics/*, "
                              "/api/projects, /api/issues, /api/reports answer 404 there",
}


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--fast", action="store_true", help="skip pytest/e2e/build; reuse recorded results")
    args = parser.parse_args()

    previous = {}
    if MANIFEST.exists():
        try:
            previous = json.loads(MANIFEST.read_text())
        except json.JSONDecodeError:
            previous = {}

    if args.fast:
        # Reused results are labelled stale so nobody reads a copied number as a fresh measurement.
        checks = [{**c, "stale": True} for c in previous.get("checks", [])]
    else:
        checks = [check_pytest(), check_ml_inference(), check_checkpoint_artifacts(), check_e2e(),
                  check_openapi(), check_accessibility(), check_deployment_config(),
                  check_extensions_safe(), check_frontend_build()]

    verification = [c["name"] for c in checks if c.get("ok")]
    failed = [c for c in checks if not c.get("ok")]

    manifest = {
        "project": "DebugMind AI - AI Software Debug and Detection System",
        "university": "University of Narowal - BS Computer Science - 5th Semester - Machine Learning",
        "manifest_generated_at": datetime.now(timezone.utc).isoformat(),
        "generated_by": "scripts/build_delivery_manifest.py (measures each claim; do not hand-edit)",
        "git": {"head": git("rev-parse", "HEAD")[:12],
                "dirty_files": len([l for l in git("status", "--porcelain").splitlines() if l.strip()])},
        "checks": checks,
        "verification": sorted(verification),
        "failing_checks": [{"name": c["name"], "result": c.get("result")} for c in failed],
        "not_verified_here": NOT_VERIFIED_REASONS,
        "model_checkpoints_on_disk": inspect_checkpoints(),
        "evaluation_artifacts": inspect_evaluation(),
        "unverifiable_evaluation_inputs": missing_evaluation_inputs(),
        "requirements": "documentation/REQUIREMENTS_COMPLETION_TABLE.md",
        "honesty_note": (
            "Numbers live in reports/evaluation/*.json and are reproduced here by reading those files. "
            "Where an evaluation input is missing (see unverifiable_evaluation_inputs), the "
            "corresponding figure is NOT claimed anywhere in this project. No accuracy figure is "
            "asserted without a stored artefact."
        ),
    }
    MANIFEST.write_text(json.dumps(manifest, indent=1) + "\n")

    # A small, stable summary other documents read so they never hard-code a test count.
    suite = next((c for c in checks if c["name"] == "backend_test_suite"), {})
    if suite.get("counts") and not suite.get("stale") and suite["counts"].get("passed"):
        (ROOT / "reports" / "evaluation" / "test_run_summary.json").write_text(json.dumps({
            "recorded_at": manifest["manifest_generated_at"],
            "commit": manifest["git"]["head"],
            "command": suite.get("command"),
            **suite["counts"],
        }, indent=1) + "\n")
    print(f"wrote {MANIFEST.relative_to(ROOT)}")
    print("  verified:", ", ".join(verification) or "(none)")
    for entry in failed:
        print(f"  FAILED   {entry['name']}: {entry.get('result')}")
    print("  not verified here:", ", ".join(NOT_VERIFIED_REASONS))
    if manifest["unverifiable_evaluation_inputs"]:
        print("  unverifiable evaluation inputs:", ", ".join(manifest["unverifiable_evaluation_inputs"]))
    return 0


def check_extensions_safe() -> dict:
    """smoke.js needs a live backend on :8000; report honestly instead of failing the run."""
    ext = ROOT / "vscode-extension"
    if not (ext / "node_modules").exists():
        return {"name": "vscode_extension_compiled", "ok": False, "command": "npm run compile",
                "result": "not run: node_modules absent"}
    code, out = run(["npm", "run", "compile"], cwd=ext, timeout=300)
    built = (ext / "out" / "extension.js").exists() and (ext / "out" / "client.js").exists()
    return {"name": "vscode_extension_compiled", "ok": code == 0 and built, "command": "npm run compile",
            "result": "out/extension.js and out/client.js built" if built else tail(out)}


if __name__ == "__main__":
    raise SystemExit(main())
