"""Held-out evaluation and real Static / AI / Hybrid comparison."""
import argparse
from collections import Counter
import json
import os
from pathlib import Path
import sys

PROJECT_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(PROJECT_ROOT))

from ml.evaluation.metrics import classification_metrics, LABELS
from ml.training.dataset_loader import read_jsonl


def save_charts(metrics, history, output_dir):
    try:
        import matplotlib.pyplot as plt
        import numpy as np
    except ImportError:
        return
    matrix = np.array(metrics["confusion_matrix"])
    fig, ax = plt.subplots(figsize=(8, 6))
    image = ax.imshow(matrix, cmap="Blues")
    ax.set_xticks(range(len(LABELS)), LABELS, rotation=35, ha="right")
    ax.set_yticks(range(len(LABELS)), LABELS)
    ax.set_xlabel("Predicted"); ax.set_ylabel("Actual"); ax.set_title("CodeBERT held-out confusion matrix")
    for i in range(len(LABELS)):
        for j in range(len(LABELS)):
            ax.text(j, i, str(matrix[i, j]), ha="center", va="center")
    fig.colorbar(image); fig.tight_layout(); fig.savefig(output_dir / "confusion_matrix.png", dpi=160); plt.close(fig)
    if history:
        epochs = [item["epoch"] for item in history]
        fig, ax = plt.subplots(figsize=(8, 5))
        ax.plot(epochs, [item["train"]["loss"] for item in history], marker="o", label="Training loss")
        ax.plot(epochs, [item["validation"]["loss"] for item in history], marker="o", label="Validation loss")
        ax.set_xlabel("Epoch"); ax.set_ylabel("Loss"); ax.legend(); ax.grid(alpha=.25)
        fig.tight_layout(); fig.savefig(output_dir / "loss_curves.png", dpi=160); plt.close(fig)


def evaluate_codebert(records, checkpoint, batch_size=16):
    from ml.inference.inference import CodeBERTClassifier
    classifier = CodeBERTClassifier(checkpoint)
    predictions = []
    for start in range(0, len(records), batch_size):
        batch = records[start:start + batch_size]
        predictions.extend(item["label"] for item in classifier.predict([r["buggy_code"] for r in batch]))
    targets = [r["error_type"] for r in records]
    return classification_metrics(targets, predictions), predictions


def evaluate_repair(records, checkpoint, batch_size=4):
    from ml.inference.inference import CodeT5Repair
    import ast
    repair = CodeT5Repair(checkpoint)
    pairs = [r for r in records if r.get("fixed_code")]
    if not pairs:
        raise ValueError("No repair pairs in the held-out test split")
    exact, valid = 0, 0
    generations = []
    for record in pairs:
        generated = repair.repair(record["buggy_code"], record["language"], record.get("explanation", ""))
        exact += generated.strip() == record["fixed_code"].strip()
        if record["language"] == "python":
            try:
                ast.parse(generated); valid += 1
            except SyntaxError:
                pass
        generations.append({"source_id": record["source_id"], "generated": generated, "reference": record["fixed_code"]})
    return {"records": len(pairs), "exact_match": exact / len(pairs),
            "python_syntax_validity": valid / sum(r["language"] == "python" for r in pairs) if any(r["language"] == "python" for r in pairs) else None,
            "generations": generations}


def compare_systems(records, checkpoint):
    os.environ["DEBUG_AI_ENABLED"] = "true"
    os.environ["DEBUG_CODEBERT_CHECKPOINT"] = str(Path(checkpoint).resolve())
    sys.path.insert(0, str(PROJECT_ROOT / "backend"))
    from app.services.hybrid_engine import HybridDetectionEngine
    from ml.inference.inference import CodeBERTClassifier
    engine = HybridDetectionEngine()
    classifier = CodeBERTClassifier(checkpoint)
    targets, static_predictions, ai_predictions, hybrid_predictions = [], [], [], []
    for record in records:
        code, language = record["buggy_code"], "cpp" if record["language"] in {"c", "c++", "cpp"} else record["language"]
        if language not in {"python", "java", "cpp"}:
            continue
        static_report = engine.analyze(code, language, include_ai=False)
        hybrid_report = engine.analyze(code, language, include_ai=True)
        static_predictions.append(static_report["findings"][0]["category"] if static_report["findings"] else "no_error")
        hybrid_predictions.append(hybrid_report["findings"][0]["category"] if hybrid_report["findings"] else "no_error")
        ai_predictions.append(classifier.predict([code])[0]["label"])
        targets.append(record["error_type"])
    if not targets:
        raise ValueError("No supported Python/Java/C++ records available for system comparison")
    return {"method": "Top-ranked finding category; no finding maps to no_error",
            "systems": {"Static Rules Only": classification_metrics(targets, static_predictions),
                        "AI Models Only": classification_metrics(targets, ai_predictions),
                        "Hybrid System": classification_metrics(targets, hybrid_predictions)}}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--model-type", choices=["codebert", "codet5"], default="codebert")
    parser.add_argument("--data-dir", type=Path, required=True)
    parser.add_argument("--checkpoint", required=True)
    parser.add_argument("--output-dir", type=Path, default=PROJECT_ROOT / "reports" / "evaluation")
    parser.add_argument("--batch-size", type=int, default=16)
    parser.add_argument("--compare", action="store_true")
    args = parser.parse_args()
    records = read_jsonl(args.data_dir / "test.jsonl")
    if not records:
        raise ValueError("Held-out test.jsonl is empty; refusing to report metrics")
    args.output_dir.mkdir(parents=True, exist_ok=True)
    if args.model_type == "codebert":
        metrics, predictions = evaluate_codebert(records, args.checkpoint, args.batch_size)
        (args.output_dir / "codebert_metrics.json").write_text(json.dumps(metrics, indent=2))
        (args.output_dir / "predictions.json").write_text(json.dumps([{"source_id": r["source_id"], "actual": r["error_type"], "predicted": p} for r, p in zip(records, predictions)], indent=2))
        history_path = Path(args.checkpoint) / "training_history.json"
        history = json.loads(history_path.read_text()) if history_path.exists() else []
        save_charts(metrics, history, args.output_dir)
        print(json.dumps(metrics, indent=2))
        if args.compare:
            comparison = compare_systems(records, args.checkpoint)
            (args.output_dir / "comparison.json").write_text(json.dumps(comparison, indent=2))
    else:
        metrics = evaluate_repair(records, args.checkpoint, args.batch_size)
        generations = metrics.pop("generations")
        (args.output_dir / "codet5_metrics.json").write_text(json.dumps(metrics, indent=2))
        (args.output_dir / "repair_generations.json").write_text(json.dumps(generations, indent=2))
        print(json.dumps(metrics, indent=2))


if __name__ == "__main__":
    main()
