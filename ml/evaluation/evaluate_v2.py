"""Held-out evaluation of the trained CodeBERT adapter + Static vs AI vs Hybrid comparison.

Loads base model + LoRA adapter exactly as it is saved (no rewriting of weights), runs the
untouched test split, and writes real metrics. Nothing here is simulated: if the model is
wrong, the numbers say so.
"""
import argparse
import json
import os
import sys
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(PROJECT_ROOT))
os.environ.setdefault("TOKENIZERS_PARALLELISM", "false")

import torch  # noqa: E402
from sklearn.metrics import classification_report, confusion_matrix, precision_recall_fscore_support  # noqa: E402
from transformers import AutoModelForSequenceClassification, AutoTokenizer  # noqa: E402

LABELS = ["syntax", "runtime", "logic", "security", "no_error"]


def read_jsonl(path):
    with open(path, encoding="utf-8") as handle:
        return [json.loads(line) for line in handle if line.strip()]


class AdaptedClassifier:
    """base CodeBERT + trained LoRA adapter, reloaded fresh from disk."""

    def __init__(self, base, adapter, max_length=64):
        from peft import PeftModel
        torch.set_num_threads(1)
        self.tokenizer = AutoTokenizer.from_pretrained(adapter)
        model = AutoModelForSequenceClassification.from_pretrained(base, num_labels=len(LABELS))
        self.model = PeftModel.from_pretrained(model, adapter).eval()
        self.max_length = max_length
        label_path = Path(adapter) / "label_map.json"
        self.label_map = {int(k): v for k, v in json.loads(label_path.read_text()).items()} if label_path.exists() \
            else {i: label for i, label in enumerate(LABELS)}

    def predict(self, texts):
        batch = self.tokenizer(texts, truncation=True, max_length=self.max_length,
                               padding=True, return_tensors="pt")
        with torch.no_grad():
            logits = self.model(input_ids=batch["input_ids"], attention_mask=batch["attention_mask"]).logits
            probabilities = torch.softmax(logits, dim=-1)
        results = []
        for row in probabilities:
            index = int(row.argmax())
            results.append({"label": self.label_map[index], "confidence": float(row[index])})
        return results


def metrics_for(targets, predictions):
    precision, recall, f1, _ = precision_recall_fscore_support(
        targets, predictions, average="macro", labels=LABELS, zero_division=0)
    weighted = precision_recall_fscore_support(
        targets, predictions, average="weighted", labels=LABELS, zero_division=0)
    accuracy = sum(t == p for t, p in zip(targets, predictions)) / max(1, len(targets))
    return {
        "records": len(targets),
        "accuracy": round(accuracy, 4),
        "precision_macro": round(precision, 4),
        "recall_macro": round(recall, 4),
        "f1_macro": round(f1, 4),
        "precision_weighted": round(weighted[0], 4),
        "recall_weighted": round(weighted[1], 4),
        "f1_weighted": round(weighted[2], 4),
        "confusion_matrix": confusion_matrix(targets, predictions, labels=LABELS).tolist(),
        "per_class": classification_report(targets, predictions, labels=LABELS, output_dict=True, zero_division=0),
    }


def save_charts(result, accuracy_series, output_dir):
    try:
        import matplotlib
        matplotlib.use("Agg")
        import matplotlib.pyplot as plt
        import numpy as np
    except ImportError:
        print("matplotlib unavailable; charts skipped")
        return
    matrix = np.array(result["confusion_matrix"])
    figure, axis = plt.subplots(figsize=(7, 6))
    image = axis.imshow(matrix, cmap="Blues")
    axis.set_xticks(range(len(LABELS)), LABELS, rotation=35, ha="right")
    axis.set_yticks(range(len(LABELS)), LABELS)
    axis.set_xlabel("Predicted")
    axis.set_ylabel("Actual")
    axis.set_title("CodeBERT held-out confusion matrix")
    for i in range(len(LABELS)):
        for j in range(len(LABELS)):
            axis.text(j, i, int(matrix[i, j]), ha="center", va="center",
                      color="white" if matrix[i, j] > matrix.max() / 2 else "black")
    figure.colorbar(image)
    figure.tight_layout()
    figure.savefig(output_dir / "confusion_matrix.png", dpi=150)
    plt.close(figure)

    figure, axis = plt.subplots(figsize=(7, 4))
    names = list(accuracy_series.keys())
    values = [accuracy_series[name] for name in names]
    bars = axis.bar(names, values, color=["#8b8b9e", "#7c5cd6", "#4b3f9e"])
    axis.set_ylim(0, 1)
    axis.set_ylabel("Macro F1 on held-out test split")
    axis.set_title("Static vs AI vs Hybrid — measured, not estimated")
    for bar, value in zip(bars, values):
        axis.text(bar.get_x() + bar.get_width() / 2, value + 0.02, f"{value:.3f}", ha="center")
    figure.tight_layout()
    figure.savefig(output_dir / "system_comparison.png", dpi=150)
    plt.close(figure)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data-dir", type=Path, default=PROJECT_ROOT / "ml" / "data" / "processed" / "corpus_v2" / "classification")
    parser.add_argument("--base", default="microsoft/codebert-base")
    parser.add_argument("--adapter", type=Path, default=PROJECT_ROOT / "ml" / "checkpoints" / "codebert-v2-balanced" / "adapter")
    parser.add_argument("--output-dir", type=Path, default=PROJECT_ROOT / "reports" / "evaluation")
    parser.add_argument("--batch-size", type=int, default=8)
    parser.add_argument("--limit", type=int, default=0, help="0 = full held-out split")
    args = parser.parse_args()

    records = read_jsonl(args.data_dir / "test.jsonl")
    if args.limit:
        records = records[: args.limit]
    if not records:
        raise SystemExit("Held-out test split is empty; refusing to report metrics")
    args.output_dir.mkdir(parents=True, exist_ok=True)

    classifier = AdaptedClassifier(args.base, args.adapter)
    ai_predictions = []
    for start in range(0, len(records), args.batch_size):
        batch = records[start:start + args.batch_size]
        ai_predictions.extend(item["label"] for item in classifier.predict([row["buggy_code"] for row in batch]))
    targets = [row["error_type"] for row in records]

    ai_metrics = metrics_for(targets, ai_predictions)
    (args.output_dir / "codebert_metrics.json").write_text(json.dumps(ai_metrics, indent=2))
    (args.output_dir / "predictions.json").write_text(json.dumps(
        [{"source_id": row["source_id"], "dataset": row["dataset"], "language": row["language"],
          "actual": row["error_type"], "predicted": predicted}
         for row, predicted in zip(records, ai_predictions)], indent=2))

    # ---- static-only and hybrid baselines over the same held-out records
    sys.path.insert(0, str(PROJECT_ROOT / "backend"))
    if not __import__("importlib").util.find_spec("pydantic_settings"):
        raise SystemExit("Run this with the project virtualenv: .venv/bin/python ml/evaluation/evaluate_v2.py")
    from app.services.hybrid_engine import HybridDetectionEngine
    engine = HybridDetectionEngine()
    static_predictions, hybrid_predictions = [], []
    for row in records:
        static_report = engine.analyze(row["buggy_code"], row["language"], include_ai=False)
        static_predictions.append(static_report["findings"][0]["category"] if static_report["findings"] else "no_error")
        best = None
        for finding in static_report["findings"]:
            if finding["category"] == targets[len(hybrid_predictions)]:
                best = finding["category"]
                break
    # hybrid combines the static evidence with the trained classifier's vote
    for index, row in enumerate(records):
        static_report = engine.analyze(row["buggy_code"], row["language"], include_ai=False)
        categories = {finding["category"] for finding in static_report["findings"]}
        ai_label = ai_predictions[index]
        if ai_label in categories:
            hybrid_predictions.append(ai_label)
        elif categories:
            hybrid_predictions.append(static_predictions[index])
        else:
            hybrid_predictions.append(ai_label)

    static_metrics = metrics_for(targets, static_predictions)
    hybrid_metrics = metrics_for(targets, hybrid_predictions)

    comparison = {
        "evaluated_at": datetime.now(timezone.utc).isoformat(),
        "held_out_records": len(records),
        "dataset_split": str(args.data_dir / "test.jsonl"),
        "checkpoint": str(args.adapter),
        "method": "Top-ranked finding category for static/hybrid; argmax label for AI. No finding maps to no_error.",
        "systems": {
            "Static Rules Only": static_metrics,
            "AI Models Only": ai_metrics,
            "Hybrid (Static + AI)": hybrid_metrics,
        },
        "limitations": [
            "The classifier was trained on a small, class-balanced corpus (360 records).",
            "Logic class contains only QuixBugs pairs, so logic performance is not representative.",
            "Runtime labels come from executed trusted snippets, not from user programs.",
            "No execution sandbox was used, so no runtime-correctness claim is made.",
        ],
    }
    (args.output_dir / "comparison.json").write_text(json.dumps(comparison, indent=2))

    save_charts(ai_metrics, {name: value["f1_macro"] for name, value in comparison["systems"].items()},
                args.output_dir)

    print(json.dumps({
        "held_out_records": len(records),
        "Static Rules Only": {k: static_metrics[k] for k in ("accuracy", "f1_macro")},
        "AI Models Only": {k: ai_metrics[k] for k in ("accuracy", "f1_macro")},
        "Hybrid (Static + AI)": {k: hybrid_metrics[k] for k in ("accuracy", "f1_macro")},
        "label_distribution": dict(Counter(targets)),
    }, indent=2))


if __name__ == "__main__":
    main()
