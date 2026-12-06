"""Measure the explanation path: real model, timeout path, and deterministic fallback.

R3 asked for a beginner-friendly explanation (why it occurs / affected code / correct solution /
short corrected example), a timeout and memory guard, the deterministic fallback kept intact,
and AI-vs-deterministic clearly labelled. This script measures all three modes through the
**shipped** `ai_runtime.explain()` so the numbers describe the product, not a notebook:

* `model`      - the configured local checkpoint answered
* `timeout`    - generation exceeded `DEBUG_EXPLAINER_TIMEOUT_SECONDS` and the fallback was used
* `fallback`   - AI disabled / model not configured / size limit exceeded

Scoring is deliberately mechanical, because "does this explanation read well" cannot be
measured by a script and should not be claimed: for each probe it checks whether the four
required sections are present, whether the finding's own line number is echoed, and whether the
explanation contains a word that is not grounded in the analyzer finding or the code
(measured as: does it mention any identifier that appears nowhere in the code or the finding).

Usage:
    DEBUG_AI_ENABLED=true DEBUG_STARCODER_MODEL=Qwen/Qwen2.5-Coder-0.5B-Instruct \
    DEBUG_EXPLAINER_TIMEOUT_SECONDS=90 \
    python3 ml/evaluation/evaluate_explanations.py --limit 5 --output logs/r3_explanations.json
"""

from __future__ import annotations

import argparse
import json
import re
import sys
import time
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(PROJECT_ROOT / "ml" / "evaluation"))
sys.path.insert(0, str(PROJECT_ROOT / "backend"))

from probe_set import PROBES  # noqa: E402


class FindingStub:
    """Minimal stand-in carrying exactly what the analyzer hands to explain()."""

    def __init__(self, probe: dict, line: int):
        self.category = probe["error_type"]
        self.line = line
        self.description = probe.get("justification", "")
        self.reason = probe.get("justification", "")
        self.suggestion = "Correct the reported issue at the stated line."


def sections(text: str) -> dict[str, bool]:
    low = text.lower()
    return {name: bool(re.search(rf"\b{name}\b", low)) for name in ("why", "where", "fix", "example")}


def invented_identifiers(text: str, source: str, finding: str) -> list[str]:
    """Identifiers the explanation mentions that appear in neither the code nor the finding."""
    known = set(re.findall(r"[A-Za-z_][A-Za-z0-9_]{2,}", source + " " + finding))
    mentioned = set(re.findall(r"[A-Za-z_][A-Za-z0-9_]{2,}", text))
    literals = re.findall(r"\b[A-Za-z_][A-Za-z0-9_]*\s*=\s*[-+]?\d+(?:\.\d+)?", text)
    invented = {name for name in mentioned - known
                if name not in {"why", "where", "fix", "example", "the", "and", "this", "that",
                                "code", "function", "line", "error", "let", "can", "not", "because"}
                and name[0].islower()}
    invented |= {match.split("=")[0].strip() for match in literals} - known
    return sorted(invented)[:10]


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--limit", type=int, default=5, help="one probe per error class by default")
    parser.add_argument("--ids", default=None, help="comma separated probe ids instead of a sample")
    parser.add_argument("--output", default="logs/r3_explanations.json")
    args = parser.parse_args()

    from app.services.ai_runtime import get_runtime
    runtime = get_runtime()

    if args.ids:
        wanted = {item.strip() for item in args.ids.split(",")}
        probes = [p for p in PROBES if p["id"] in wanted]
    else:
        by_class: dict[str, dict] = {}
        for probe in PROBES:
            by_class.setdefault(probe["error_type"], probe)
        probes = list(by_class.values())[: args.limit]

    rows = []
    for probe in probes:
        line = next((i for i, text in enumerate(probe["code"].splitlines(), 1)
                     if text.strip() and not text.strip().startswith(("#", "//", "import", "package"))), 1)
        stub = FindingStub(probe, line)
        started = time.perf_counter()
        result = runtime.explain(probe["code"], probe["language"], stub)
        elapsed = time.perf_counter() - started
        text = result.get("explanation") or ""
        source = result.get("source", "?")
        mode = ("timeout" if "exceeded" in str(result.get("reason", ""))
                else "fallback" if source == "rule_based_fallback" else "model")
        row = {
            "id": probe["id"], "language": probe["language"], "class": probe["error_type"],
            "mode": mode, "source": source, "seconds": round(elapsed, 1),
            "model_generated": bool(result.get("model_generated")),
            "sections": sections(text),
            "line_echoed": str(stub.line) in text,
            "invented_identifiers": invented_identifiers(text, probe["code"], stub.description),
            "requirement_note": result.get("requirement_note"),
            "text": text[:1500],
        }
        rows.append(row)
        print(f"--- {row['id']} ({row['class']}) mode={mode} {row['seconds']}s "
              f"sections={sum(row['sections'].values())}/4 invented={len(row['invented_identifiers'])}")
        print(text[:400].replace("\n", " ") + "\n", flush=True)

    total = len(rows)
    summary = {
        "probes": total,
        "by_mode": {mode: sum(1 for r in rows if r["mode"] == mode)
                    for mode in ("model", "timeout", "fallback")},
        "all_four_sections": sum(1 for r in rows if all(r["sections"].values())),
        "line_echoed": sum(1 for r in rows if r["line_echoed"]),
        "with_invented_identifiers": sum(1 for r in rows if r["invented_identifiers"]),
        "mean_seconds_by_mode": {
            mode: round(sum(r["seconds"] for r in rows if r["mode"] == mode)
                        / max(1, sum(1 for r in rows if r["mode"] == mode)), 1)
            for mode in ("model", "timeout", "fallback")},
        "labels_present": {
            "model_generated_flag": sum(1 for r in rows if r["mode"] == "model" and r["model_generated"]),
            "requirement_notes": sum(1 for r in rows if r.get("requirement_note")),
        },
        "rows": rows,
    }
    Path(args.output).parent.mkdir(parents=True, exist_ok=True)
    Path(args.output).write_text(json.dumps(summary, indent=2), encoding="utf-8")
    print(json.dumps({k: v for k, v in summary.items() if k != "rows"}, indent=1))
    print(f"\nwrote {args.output}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
