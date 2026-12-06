"""Evaluate a classifier the way a detector has to be evaluated.

`evaluate_v2.py` reported accuracy and a confusion matrix, which is how an 81 % accuracy
with 0 % clean-file recall passed as an improvement. This script refuses to hide that:

* per-class precision / recall / F1 (macro **and** weighted)
* specificity, i.e. how many clean files survive being called defective
* false-positive rate on `no_error` - the number that decides whether a detector is usable
* a per-dataset and per-language breakdown, so a dataset shortcut is visible
* Cohen's kappa, which falls to ~0 when the model just predicts the prior
* the confusion matrix, as counts and as row-normalised percentages
* a comparison against a majority-class baseline, computed on the same rows

Usage:
    python ml/evaluation/evaluate_classifier.py \
        --data-dir ml/data/processed/corpus_v5/classification \
        --adapter ml/checkpoints/codebert-v5/adapter \
        --output-dir reports/evaluation/v5 --split test
"""

from __future__ import annotations

import argparse
import collections
import json
import sys
from pathlib import Path

CLASSES = ["syntax", "runtime", "logic", "security", "no_error"]


def read_jsonl(path: Path) -> list[dict]:
    with path.open(encoding="utf-8") as handle:
        return [json.loads(line) for line in handle if line.strip()]


def metrics_from_pairs(pairs: list[tuple[str, str]]) -> dict:
    """All the numbers, computed from (actual, predicted) pairs only."""
    total = len(pairs)
    correct = sum(1 for a, p in pairs if a == p)
    labels = [c for c in CLASSES if any(a == c or p == c for a, p in pairs)]

    per_class = {}
    for label in labels:
        tp = sum(1 for a, p in pairs if a == label and p == label)
        fp = sum(1 for a, p in pairs if a != label and p == label)
        fn = sum(1 for a, p in pairs if a == label and p != label)
        precision = tp / (tp + fp) if tp + fp else 0.0
        recall = tp / (tp + fn) if tp + fn else 0.0
        f1 = 2 * precision * recall / (precision + recall) if precision + recall else 0.0
        per_class[label] = {"precision": round(precision, 4), "recall": round(recall, 4),
                            "f1": round(f1, 4), "support": sum(1 for a, _ in pairs if a == label),
                            "true_positives": tp, "false_positives": fp}

    def mean(values):
        return round(sum(values) / len(values), 4) if values else 0.0

    macro_p = mean([v["precision"] for v in per_class.values()])
    macro_r = mean([v["recall"] for v in per_class.values()])
    macro_f1 = mean([v["f1"] for v in per_class.values()])

    weighted_p = sum(v["precision"] * v["support"] for v in per_class.values()) / total if total else 0.0
    weighted_r = sum(v["recall"] * v["support"] for v in per_class.values()) / total if total else 0.0
    weighted_f1 = sum(v["f1"] * v["support"] for v in per_class.values()) / total if total else 0.0

    # Cohen's kappa: agreement above chance. A model that predicts one class always gets
    # 0 here even when its accuracy looks respectable.
    actual_counts = collections.Counter(a for a, _ in pairs)
    predicted_counts = collections.Counter(p for _, p in pairs)
    chance = sum((actual_counts[c] / total) * (predicted_counts[c] / total) for c in labels) if total else 0.0
    observed = correct / total if total else 0.0
    kappa = (observed - chance) / (1 - chance) if chance < 1 else 0.0

    confusion = {a: {p: 0 for p in CLASSES} for a in CLASSES}
    for actual, predicted in pairs:
        confusion.setdefault(actual, {p: 0 for p in CLASSES})
        confusion[actual][predicted] = confusion[actual].get(predicted, 0) + 1
    row_percent = {a: {p: (round(100 * v / max(1, sum(row.values())), 1) if sum(row.values()) else 0.0)
                       for p, v in row.items()} for a, row in confusion.items()}

    # Detector health: of the clean files, how many were left alone?
    clean_total = sum(1 for a, _ in pairs if a == "no_error")
    clean_kept = sum(1 for a, p in pairs if a == "no_error" and p == "no_error")
    defective_total = sum(1 for a, _ in pairs if a != "no_error")
    defective_flagged = sum(1 for a, p in pairs if a != "no_error" and p != "no_error")

    majority_label = actual_counts.most_common(1)[0][0] if actual_counts else None
    majority_accuracy = actual_counts.most_common(1)[0][1] / total if total else 0.0

    return {
        "records": total,
        "accuracy": round(observed, 4),
        "precision_macro": macro_p, "recall_macro": macro_r, "f1_macro": macro_f1,
        "precision_weighted": round(weighted_p, 4), "recall_weighted": round(weighted_r, 4),
        "f1_weighted": round(weighted_f1, 4),
        "cohens_kappa": round(kappa, 4),
        "per_class": per_class,
        "clean_specificity": round(clean_kept / clean_total, 4) if clean_total else None,
        "clean_false_positive_rate": round(1 - clean_kept / clean_total, 4) if clean_total else None,
        "defect_recall": round(defective_flagged / defective_total, 4) if defective_total else None,
        "majority_class_baseline": {"label": majority_label, "accuracy": round(majority_accuracy, 4)},
        "confusion_matrix": confusion,
        "confusion_matrix_percent": row_percent,
        "classes_present": labels,
    }


def group_breakdown(pairs_with_meta: list[dict], key: str) -> dict:
    buckets: dict[str, list[tuple[str, str]]] = collections.defaultdict(list)
    for row in pairs_with_meta:
        buckets[str(row.get(key, "unknown"))].append((row["actual"], row["predicted"]))
    out = {}
    for name, pairs in sorted(buckets.items(), key=lambda kv: -len(kv[1])):
        correct = sum(1 for a, p in pairs if a == p)
        clean = [(a, p) for a, p in pairs if a == "no_error"]
        out[name] = {
            "records": len(pairs),
            "accuracy": round(correct / len(pairs), 4),
            "clean_specificity": (round(sum(1 for a, p in clean if a == p) / len(clean), 4)
                                  if clean else None),
        }
    return out


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--data-dir", required=True)
    parser.add_argument("--adapter", required=True, help="PEFT adapter directory")
    parser.add_argument("--base-model", default=None)
    parser.add_argument("--output-dir", default="reports/evaluation/run")
    parser.add_argument("--split", default="test", choices=["train", "validation", "test"])
    parser.add_argument("--limit", type=int, default=0)
    parser.add_argument("--batch-size", type=int, default=8)
    parser.add_argument("--max-length", type=int, default=192)
    args = parser.parse_args()

    import torch
    from transformers import AutoModelForSequenceClassification, AutoTokenizer
    from peft import PeftModel

    data_dir, adapter_dir = Path(args.data_dir), Path(args.adapter)
    label_map = json.loads((adapter_dir / "label_map.json").read_text(encoding="utf-8"))
    id_to_label = {int(k): v for k, v in label_map.items()}

    base_name = args.base_model
    if not base_name:
        config = json.loads((adapter_dir / "adapter_config.json").read_text(encoding="utf-8"))
        base_name = config.get("base_model_name_or_path", "microsoft/codebert-base")

    rows = read_jsonl(data_dir / f"{args.split}.jsonl")
    if args.limit:
        rows = rows[: args.limit]
    if not rows:
        print(f"no rows in {data_dir / f'{args.split}.jsonl'}", file=sys.stderr)
        return 2
    print(f"evaluating {len(rows)} {args.split} rows from {data_dir}")

    # A decision bias tuned on validation (tune_decision.py) is part of the checkpoint.
    # Applying it here keeps evaluation and production on the same decision rule.
    decision_path = adapter_dir / "decision.json"
    decision = json.loads(decision_path.read_text(encoding="utf-8")) if decision_path.is_file() else None
    bias_index, bias = None, 0.0
    if decision:
        target = decision.get("target_class", "no_error")
        bias = float(decision.get("bias", 0.0))
        bias_index = next((int(k) for k, v in label_map.items() if v == target), None)
        print(f"decision.json: {bias:+.2f} applied to '{target}' (tuned on {decision.get('tuned_on')})")

    tokenizer = AutoTokenizer.from_pretrained(base_name)
    model = AutoModelForSequenceClassification.from_pretrained(base_name, num_labels=len(label_map))
    model = PeftModel.from_pretrained(model, str(adapter_dir)).eval()

    meta_rows = []
    with torch.no_grad():
        for start in range(0, len(rows), args.batch_size):
            batch = rows[start:start + args.batch_size]
            encoded = tokenizer([r.get("buggy_code") or r.get("code") for r in batch], truncation=True,
                                max_length=args.max_length, padding=True, return_tensors="pt")
            logits = model(**encoded).logits
            if bias_index is not None:
                logits = logits.clone()
                logits[:, bias_index] += bias
            for row, index in zip(batch, logits.argmax(-1).tolist()):
                meta_rows.append({"actual": row.get("error_type") or row.get("label"), "predicted": id_to_label.get(index, f"<{index}>"),
                                  "dataset": row.get("dataset", "unknown"),
                                  "language": row.get("language", "unknown"),
                                  "source": row.get("label_source", "unknown")})

    pairs = [(r["actual"], r["predicted"]) for r in meta_rows]
    report = metrics_from_pairs(pairs)
    report.update({
        "split": args.split,
        "data_dir": str(data_dir),
        "adapter": str(adapter_dir),
        "base_model": base_name,
        "by_dataset": group_breakdown(meta_rows, "dataset"),
        "by_language": group_breakdown(meta_rows, "language"),
        "by_label_source": group_breakdown(meta_rows, "source"),
        "decision": decision,
    })

    out_dir = Path(args.output_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / f"metrics_{args.split}.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
    with (out_dir / f"predictions_{args.split}.jsonl").open("w", encoding="utf-8") as handle:
        for row in meta_rows:
            handle.write(json.dumps(row) + "\n")

    print(f"\naccuracy {report['accuracy']:.4f}   macro F1 {report['f1_macro']:.4f}   "
          f"weighted F1 {report['f1_weighted']:.4f}   kappa {report['cohens_kappa']:.4f}")
    baseline = report["majority_class_baseline"]
    lift = report["accuracy"] - baseline["accuracy"]
    print(f"majority baseline ({baseline['label']}) {baseline['accuracy']:.4f}  ->  lift {lift:+.4f}")
    if report["clean_specificity"] is not None:
        print(f"clean specificity {report['clean_specificity']:.4f}  "
              f"false-positive rate {report['clean_false_positive_rate']:.4f}")
    if report["defect_recall"] is not None:
        print(f"defect recall {report['defect_recall']:.4f}")
    print(f"\n{'class':<10}{'precision':>10}{'recall':>9}{'f1':>8}{'support':>9}")
    for label, values in report["per_class"].items():
        print(f"{label:<10}{values['precision']:>10.3f}{values['recall']:>9.3f}"
              f"{values['f1']:>8.3f}{values['support']:>9}")
    print("\nconfusion matrix (rows = actual)")
    print("           " + "".join(f"{c[:7]:>9}" for c in CLASSES))
    for actual in CLASSES:
        row = report["confusion_matrix"].get(actual, {})
        if not sum(row.values()):
            continue
        print(f"{actual:<11}" + "".join(f"{row.get(c, 0):>9}" for c in CLASSES))
    print("\nby language:")
    for name, values in report["by_language"].items():
        clean = values["clean_specificity"]
        print(f"  {name:<8} n={values['records']:<5} acc={values['accuracy']:.3f}"
              + (f" clean_specificity={clean:.3f}" if clean is not None else ""))
    print(f"\nwrote {out_dir}/metrics_{args.split}.json")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
