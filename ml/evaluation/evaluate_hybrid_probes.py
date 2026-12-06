"""Score the *hybrid* decision on the unseen probe set: static gate first, model second.

Why a second probe script
-------------------------
`evaluate_probes.py` measures the classifier on its own. That is the right number for a
"does CodeBERT generalise" claim, but it is not the number that describes the product. In the
product (`backend/app/services/hybrid_engine.py`) a syntax error is found by a real parser, and
`findings_from_model` is explicitly forbidden from overriding a static finding. A classifier
that never predicts `syntax` can therefore still be right about syntax *in the product*.

This script applies the product's own rule, reusing the product's own analyzers, and reports
three numbers side by side so the gate's contribution can never be mistaken for model quality:

* **gate accuracy** - "if a parser rejects it, say syntax, otherwise ask the model". This is the
  upper bound of what the static layer can contribute.
* **engine accuracy** - the *shipped* rule, i.e. `hybrid_engine.analyze(include_ai=True,
  execute_evidence=True)`: static findings are kept, AI only adds a finding when it agrees with a
  static category or clears `ai_confidence_threshold`. This is the number the product delivers.
* **model accuracy** - the checkpoint with no static layer at all.

The classifier is never given credit for a probe it did not call correctly: a probe the gate
does not catch is still scored by the model's own label.

Usage:
    python ml/evaluation/evaluate_hybrid_probes.py --adapter ml/checkpoints/codebert-v7/adapter
"""

from __future__ import annotations

import argparse
import json
import sys
from collections import Counter
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(PROJECT_ROOT / "ml" / "evaluation"))
sys.path.insert(0, str(PROJECT_ROOT / "backend"))

from decision_rule import describe as describe_decision, load_decision, offsets_for  # noqa: E402
from probe_set import PROBES  # noqa: E402


def static_syntax_verdict(code: str, language: str) -> bool:
    """True when a real parser rejects the snippet.

    Python uses the same `ast.parse` the backend's analyzer uses. Java and C++ need a
    toolchain, and a fragment cannot be compiled on its own, so those two fall back to the
    delimiter/`javac`-independent check the analyzer performs for snippets it cannot wrap.
    """
    if language == "python":
        import ast
        try:
            ast.parse(code)
            return False
        except SyntaxError:
            return True
    from app.analyzers.base import Finding  # noqa: F401,E402  (import proves the package is importable)
    from app.analyzers.cpp_analyzer import CppAnalyzer  # noqa: E402
    from app.analyzers.java_analyzer import JavaAnalyzer  # noqa: E402
    analyzer = {"java": JavaAnalyzer, "cpp": CppAnalyzer}.get(language)
    if analyzer is None:
        return False
    analyzer = analyzer()
    try:
        findings = analyzer.analyze(code).findings
    except Exception:
        return False
    return any(getattr(f, "category", "") == "syntax" and getattr(f, "severity", "") in {"high", "critical"}
               for f in findings)


def engine_verdict(code: str, language: str) -> tuple[str, str, float]:
    """Run the shipped engine and read back its decision.

    `hybrid_engine` reports findings, not a single label. The decision is reconstructed exactly
    the way the product presents it: the highest-severity finding wins, and `no_error` means the
    pipeline reported nothing.
    """
    from app.services.hybrid_engine import CATEGORY_RANK, HybridDetectionEngine, SEVERITY_RANK
    result = HybridDetectionEngine().analyze(code, language=language, include_ai=True,
                                             execute_evidence=True)
    findings = result["findings"]
    if not findings:
        return "no_error", "none", 0.0
    # AI-only findings are low severity by design, so they never win this ranking. That is the
    # point: an uncorroborated model claim must not become the product's verdict.
    # Severity first, then category rank, then confidence. The previous key compared category rank
    # before severity, so a medium `logic` note outranked a high `runtime` failure on the same line
    # (probe py-rt-1: ZeroDivisionError beaten by an integer-truncation remark) and the harness
    # under-reported the engine. This now matches the product's own ordering in
    # `HybridDetectionEngine._merge` and `PythonAnalyzer.analyze`.
    top = max(findings, key=lambda f: (
        SEVERITY_RANK.get(f.get("severity"), 0),
        CATEGORY_RANK.get(f.get("category"), 1),
        (f.get("metadata") or {}).get("category_rank", CATEGORY_RANK.get(f.get("category"), 1)),
        f.get("confidence") or 0.0))
    return top["category"], top.get("source") or "static", float(top.get("confidence") or 0.0)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--adapter", required=True)
    parser.add_argument("--max-length", type=int, default=192)
    parser.add_argument("--output", default=None)
    args = parser.parse_args()

    adapter_dir = Path(args.adapter).resolve()
    # The classifier is loaded ONCE, through the shared runtime, and the engine reuses the same
    # instance. Loading a second PeftModel here for the model-only score cost ~1.27 GB and the
    # OOM killer ended the run (dmesg: anon-rss 1,276,740 kB on a 1,982 MB host).
    from app.services.ai_runtime import get_runtime
    runtime = get_runtime()
    labels = {int(k): v for k, v in json.loads(
        (adapter_dir / "label_map.json").read_text(encoding="utf-8")).items()}
    decision = load_decision(adapter_dir)
    if not runtime.classify(["x = 1"]):
        print("classifier is not available: set DEBUG_AI_ENABLED=true and "
              "DEBUG_CODEBERT_CHECKPOINT to the adapter directory")
        return 2

    rows = []
    if True:  # keep the diff small; the loop body used to sit inside `with torch.no_grad()`
        for probe in PROBES:
            prediction = (runtime.classify([probe["code"]]) or [None])[0]
            model_label = prediction["label"] if prediction else "unavailable"
            gated = static_syntax_verdict(probe["code"], probe["language"])
            gate_label = "syntax" if gated else model_label
            try:
                engine_label, engine_source, engine_confidence = engine_verdict(
                    probe["code"], probe["language"])
            except Exception as exc:  # the product path must never be silently skipped
                engine_label, engine_source, engine_confidence = f"error:{type(exc).__name__}", "error", 0.0
            rows.append({
                "id": probe["id"], "language": probe["language"],
                "expected": probe["error_type"], "model": model_label,
                "hybrid": gate_label, "engine": engine_label,
                "engine_source": engine_source,
                "static_gate_fired": gated,
                "model_correct": model_label == probe["error_type"],
                "hybrid_correct": gate_label == probe["error_type"],
                "engine_correct": engine_label == probe["error_type"],
            })

    total = len(rows)
    model_correct = sum(r["model_correct"] for r in rows)
    hybrid_correct = sum(r["hybrid_correct"] for r in rows)
    engine_correct = sum(r["engine_correct"] for r in rows)
    gated_count = sum(r["static_gate_fired"] for r in rows)

    def breakdown(key: str) -> dict:
        result: dict[str, dict[str, int]] = {}
        for row in rows:
            bucket = result.setdefault(row[key], {"correct": 0, "total": 0})
            bucket["total"] += 1
            bucket["correct"] += int(row["hybrid_correct"])
        return result

    print(f"adapter      : {adapter_dir}")
    if decision:
        print(f"decision rule: {describe_decision(decision) or 'none'}")
    print(f"probes       : {total}   static syntax gate fired on {gated_count}")
    print(f"model only   : {model_correct}/{total} = {model_correct / total:.3f}")
    print(f"hybrid gate  : {hybrid_correct}/{total} = {hybrid_correct / total:.3f}")
    print(f"SHIPPED engine: {engine_correct}/{total} = {engine_correct / total:.3f}")
    print(f"gate delta   : {hybrid_correct - model_correct:+d} probes; "
          f"engine delta vs model {engine_correct - model_correct:+d}\n")
    print("hybrid by expected class:")
    for label in ("syntax", "runtime", "logic", "security", "no_error"):
        values = breakdown("expected").get(label)
        if values:
            print(f"  {label:<9} {values['correct']}/{values['total']}")
    print("hybrid by language:")
    for label, values in breakdown("language").items():
        print(f"  {label:<7} {values['correct']}/{values['total']}")
    print("engine by expected class:")
    engine_by_class: dict[str, dict[str, int]] = {}
    for row in rows:
        bucket = engine_by_class.setdefault(row["expected"], {"correct": 0, "total": 0})
        bucket["total"] += 1
        bucket["correct"] += int(row["engine_correct"])
    for label in ("syntax", "runtime", "logic", "security", "no_error"):
        if label in engine_by_class:
            values = engine_by_class[label]
            print(f"  {label:<9} {values['correct']}/{values['total']}")
    wrong = [r for r in rows if not r["hybrid_correct"]]
    print(f"\n{len(wrong)} hybrid misclassification(s):")
    for row in wrong:
        print(f"  {row['id']:<10} {row['language']:<7} expected={row['expected']:<9} "
              f"hybrid={row['hybrid']:<9} model={row['model']:<9} engine={row['engine']}")

    payload = {
        "adapter": str(adapter_dir), "probes": total, "static_gate_fired": gated_count,
        "model_only": {"correct": model_correct, "accuracy": round(model_correct / total, 4)},
        "hybrid": {"correct": hybrid_correct, "accuracy": round(hybrid_correct / total, 4)},
        "engine": {"correct": engine_correct, "accuracy": round(engine_correct / total, 4)},
        "engine_by_class": engine_by_class,
        "hybrid_by_class": breakdown("expected"), "hybrid_by_language": breakdown("language"),
        "decision_rule": decision or None, "predictions": rows,
    }
    if args.output:
        Path(args.output).parent.mkdir(parents=True, exist_ok=True)
        Path(args.output).write_text(json.dumps(payload, indent=2), encoding="utf-8")
        print(f"\nwrote {args.output}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
