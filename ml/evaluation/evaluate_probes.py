"""Score a classifier checkpoint on the 56 hand-written unseen probes.

Why this exists next to `evaluate_classifier.py`: the corpus metrics can improve while the
model gets no better at real code, and that is exactly what happened in this project. The
probe set is small, multi-language, manually justified and verified to be absent from every
training split, so it is the only number that says whether the classifier generalises.

It prints overall accuracy, a per-language and per-class breakdown, and every
misclassification with the label it should have produced.

Usage:
    python ml/evaluation/evaluate_probes.py --adapter ml/checkpoints/codebert-v5/adapter
    python ml/evaluation/evaluate_probes.py --adapter <dir> --output reports/.../probes.json
"""

from __future__ import annotations

import argparse
import json
import sys
from collections import Counter
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(PROJECT_ROOT / "ml" / "evaluation"))

from probe_set import PROBES  # noqa: E402

CLASSES = ["syntax", "runtime", "logic", "security", "no_error"]


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--adapter", required=True, help="PEFT adapter directory")
    parser.add_argument("--base-model", default=None)
    parser.add_argument("--output", default=None)
    parser.add_argument("--max-length", type=int, default=192)
    args = parser.parse_args()

    import torch
    from peft import PeftModel
    from transformers import AutoModelForSequenceClassification, AutoTokenizer

    adapter_dir = Path(args.adapter).resolve()
    label_map = json.loads((adapter_dir / "label_map.json").read_text(encoding="utf-8"))
    id_to_label = {int(k): v for k, v in label_map.items()}

    config = json.loads((adapter_dir / "adapter_config.json").read_text(encoding="utf-8"))
    base_name = args.base_model or config.get("base_model_name_or_path", "microsoft/codebert-base")

    # A tuned decision bias ships with the checkpoint; applying it keeps this score in line
    # with what the product would actually decide.
    from decision_rule import describe as describe_decision
    from decision_rule import load_decision, offsets_for
    decision = load_decision(adapter_dir)
    offsets = offsets_for(decision, id_to_label) if decision else {}

    tokenizer = AutoTokenizer.from_pretrained(str(adapter_dir))
    base = AutoModelForSequenceClassification.from_pretrained(base_name, num_labels=len(label_map))
    model = PeftModel.from_pretrained(base, str(adapter_dir)).eval()

    results = []
    with torch.no_grad():
        for probe in PROBES:
            encoded = tokenizer(probe["code"], return_tensors="pt", truncation=True,
                                max_length=args.max_length, padding=True)
            logits = model(**encoded).logits.clone()
            for index, value in offsets.items():
                logits[:, index] += value
            predicted = id_to_label[int(logits.argmax(-1))]
            results.append({"id": probe["id"], "language": probe["language"],
                            "expected": probe["error_type"], "predicted": predicted,
                            "correct": predicted == probe["error_type"]})

    correct = sum(1 for r in results if r["correct"])
    total = len(results)
    by_language = {}
    for language in ("python", "java", "cpp"):
        subset = [r for r in results if r["language"] == language]
        if subset:
            by_language[language] = {"correct": sum(r["correct"] for r in subset), "total": len(subset)}
    by_class = {}
    for label in CLASSES:
        subset = [r for r in results if r["expected"] == label]
        if subset:
            by_class[label] = {"correct": sum(r["correct"] for r in subset), "total": len(subset)}
    predicted_distribution = dict(Counter(r["predicted"] for r in results))

    report = {"adapter": str(adapter_dir), "base_model": base_name, "decision": decision,
              "probe_accuracy": round(correct / total, 4), "correct": correct, "total": total,
              "by_language": by_language, "by_class": by_class,
              "predicted_distribution": predicted_distribution, "results": results}

    print(f"adapter: {adapter_dir}")
    if decision:
        print(f"decision rule {describe_decision(decision)} "
              f"(tuned on {decision.get('tuned_on')})")
    print(f"\nprobe accuracy: {correct}/{total} = {correct / total:.3f}\n")
    print("by language:")
    for language, values in by_language.items():
        print(f"  {language:<7} {values['correct']}/{values['total']}")
    print("by expected class:")
    for label, values in by_class.items():
        print(f"  {label:<9} {values['correct']}/{values['total']}")
    print(f"predicted distribution: {predicted_distribution}")

    misses = [r for r in results if not r["correct"]]
    if misses:
        print(f"\n{len(misses)} misclassification(s):")
        for miss in misses:
            print(f"  {miss['id']:<10} {miss['language']:<7} "
                  f"expected={miss['expected']:<9} got={miss['predicted']}")

    if args.output:
        output = Path(args.output)
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_text(json.dumps(report, indent=2), encoding="utf-8")
        print(f"\nwrote {output}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
