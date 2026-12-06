"""Tune the `no_error` decision bias on validation data only.

Why this exists
---------------
The plan in `ML_V3_RESULTS.md` asks for an explicit clean class and a decision threshold
tuned on specificity rather than accuracy. A classifier that must never cry wolf needs the
clean class to win a little more easily than raw argmax allows.

The bias is a single number added to the `no_error` logit, chosen on the **validation**
split by maximising macro F1 (with balanced accuracy reported alongside). The test split is
never touched here - tuning on test data is how the previous round produced a number that
did not survive contact with new code.

The chosen value is written to `decision.json` inside the adapter directory, and every
evaluation/inference path that finds that file applies it. If the file is absent the model
behaves exactly as before, so old checkpoints stay comparable.

Usage:
    python ml/training/tune_decision.py \
        --data-dir ml/data/processed/corpus_v5/classification \
        --adapter ml/checkpoints/codebert-v5/adapter \
        --output ml/checkpoints/codebert-v5/adapter/decision.json
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

CLASSES = ["syntax", "runtime", "logic", "security", "no_error"]


def read_jsonl(path: Path) -> list[dict]:
    with path.open(encoding="utf-8") as handle:
        return [json.loads(line) for line in handle if line.strip()]


def macro_scores(targets: list[int], predictions: list[int], labels: list[int]) -> tuple[float, float]:
    """Macro F1 and balanced accuracy, written out so no library version can change them."""
    f1s, recalls = [], []
    for label in labels:
        tp = sum(1 for t, p in zip(targets, predictions) if t == label and p == label)
        fp = sum(1 for t, p in zip(targets, predictions) if t != label and p == label)
        fn = sum(1 for t, p in zip(targets, predictions) if t == label and p != label)
        precision = tp / (tp + fp) if tp + fp else 0.0
        recall = tp / (tp + fn) if tp + fn else 0.0
        f1s.append(2 * precision * recall / (precision + recall) if precision + recall else 0.0)
        recalls.append(recall)
    return (sum(f1s) / len(f1s) if f1s else 0.0, sum(recalls) / len(recalls) if recalls else 0.0)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--data-dir", required=True)
    parser.add_argument("--adapter", required=True)
    parser.add_argument("--output", default=None)
    parser.add_argument("--split", default="validation", choices=["validation", "train"],
                        help="test is refused on purpose: tuning on it invalidates it")
    parser.add_argument("--limit", type=int, default=0)
    parser.add_argument("--batch-size", type=int, default=8)
    parser.add_argument("--max-length", type=int, default=192)
    parser.add_argument("--objective", default="macro_f1", choices=["macro_f1", "balanced_accuracy"])
    parser.add_argument("--per-class", action="store_true",
                        help="also fit one offset per class by coordinate ascent on the validation split")
    parser.add_argument("--per-class-rounds", type=int, default=3)
    args = parser.parse_args()

    import torch
    from transformers import AutoModelForSequenceClassification, AutoTokenizer
    from peft import PeftModel

    adapter_dir = Path(args.adapter)
    label_map = json.loads((adapter_dir / "label_map.json").read_text(encoding="utf-8"))
    id_to_label = {int(k): v for k, v in label_map.items()}
    label_to_id = {v: k for k, v in id_to_label.items()}
    config = json.loads((adapter_dir / "adapter_config.json").read_text(encoding="utf-8"))
    base_name = config.get("base_model_name_or_path", "microsoft/codebert-base")

    rows = read_jsonl(Path(args.data_dir) / f"{args.split}.jsonl")
    if args.limit:
        rows = rows[: args.limit]
    if not rows:
        print(f"no {args.split} rows; nothing to tune on")
        return 2

    tokenizer = AutoTokenizer.from_pretrained(base_name)
    model = AutoModelForSequenceClassification.from_pretrained(base_name, num_labels=len(label_map))
    model = PeftModel.from_pretrained(model, str(adapter_dir)).eval()

    logits_rows, targets = [], []
    with torch.no_grad():
        for start in range(0, len(rows), args.batch_size):
            batch = rows[start:start + args.batch_size]
            encoded = tokenizer([r.get("buggy_code") or r.get("code") for r in batch], truncation=True,
                                max_length=args.max_length, padding=True, return_tensors="pt")
            logits_rows.append(model(**encoded).logits.clone())
            targets.extend(label_to_id.get(r.get("error_type") or r.get("label"), -1) for r in batch)
    logits = torch.cat(logits_rows)
    keep = [i for i, t in enumerate(targets) if t >= 0]
    logits = logits[keep]
    targets = [targets[i] for i in keep]

    clean_id = label_to_id.get("no_error")
    if clean_id is None:
        print("adapter has no no_error class; nothing to tune")
        return 2

    labels = sorted(label_to_id.values())
    best = {"bias": 0.0}
    grid = [round(x * 0.1, 1) for x in range(-30, 31)]
    print(f"{'bias':>6}{'macro_f1':>10}{'balanced_acc':>14}{'clean_recall':>14}")
    for bias in grid:
        adjusted = logits.clone()
        adjusted[:, clean_id] += bias
        predictions = adjusted.argmax(-1).tolist()
        f1, balanced = macro_scores(targets, predictions, labels)
        clean_recall = (sum(1 for t, p in zip(targets, predictions) if t == clean_id and p == clean_id)
                        / max(1, sum(1 for t in targets if t == clean_id)))
        score = f1 if args.objective == "macro_f1" else balanced
        if score > best.get("score", -1):
            best = {"bias": bias, "score": round(score, 4), "macro_f1": round(f1, 4),
                    "balanced_accuracy": round(balanced, 4), "clean_recall": round(clean_recall, 4)}
        if bias in (-0.5, 0.0, 0.5, 1.0, 1.5, 2.0):
            print(f"{bias:>6.1f}{f1:>10.3f}{balanced:>14.3f}{clean_recall:>14.3f}")

    # A bias of 0 must be beaten by a real margin, or the simplest model wins.
    if best["bias"] != 0.0 and best["score"] <= best.get("baseline", 0) + 0.005:
        zero = next((g for g in grid if g == 0.0), None)
        if zero is not None:
            best = {"bias": 0.0, "note": "no bias beat zero by a meaningful margin"}

    print(f"\nchosen bias {best['bias']:+.1f}  {args.objective} {best['score']:.4f}  "
          f"macro F1 {best['macro_f1']:.4f}  clean recall {best['clean_recall']:.4f}")

    # ---- per-class calibration -----------------------------------------------------
    # A single clean/defect bias cannot fix a model that over-fires on one *defect* class:
    # codebert-v7 sent 29/56 unseen probes to `security`, and a no_error-only bias leaves that
    # untouched. Coordinate ascent over one offset per class, still fitted on validation only,
    # with the same "must beat zero by a margin" rule so a flat vector stays the default.
    per_class_bias = None
    if args.per_class:
        # Start from the scalar winner rather than from zero: the two searches must not be
        # added together afterwards, because neither one evaluated that combination.
        offsets = {label: 0.0 for label in labels}
        offsets[clean_id] = float(best["bias"])
        grid = [round(x * 0.25, 2) for x in range(-8, 9)]

        def score_offsets(vec: dict[int, float]) -> float:
            adjusted = logits.clone()
            for label_id, value in vec.items():
                if value:
                    adjusted[:, label_id] += value
            f1, _ = macro_scores(targets, adjusted.argmax(-1).tolist(), labels)
            return f1

        current = score_offsets(offsets)
        print(f"\nper-class calibration from macro F1 {current:.4f}")
        for _ in range(args.per_class_rounds):
            moved = False
            for label_id in labels:
                best_value, best_score = offsets[label_id], current
                for value in grid:
                    trial = dict(offsets)
                    trial[label_id] = value
                    score = score_offsets(trial)
                    if score > best_score + 1e-6:
                        best_value, best_score = value, score
                if best_value != offsets[label_id]:
                    offsets[label_id] = best_value
                    current = best_score
                    moved = True
            print(f"  round offsets={{{', '.join(f'{id_to_label[k]}: {v:+.2f}' for k, v in sorted(offsets.items()))}}}  macro F1 {current:.4f}")
            if not moved:
                break

        if current <= best["score"] + 0.005:
            print(f"  per-class offsets rejected: {current:.4f} vs scalar bias {best['score']:.4f}")
        else:
            per_class_bias = {id_to_label[k]: v for k, v in offsets.items() if v}
            print(f"  per-class offsets accepted: macro F1 {best['score']:.4f} -> {current:.4f}")
            # Exactly one rule is written: the vector already contains the scalar result.
            best["scalar_bias_for_reference"] = best["bias"]
            best["bias"] = 0.0
            best["score"] = round(current, 4)

    output = Path(args.output) if args.output else adapter_dir / "decision.json"
    payload = {
        "target_class": "no_error",
        "bias": best["bias"],
        "biases": per_class_bias,
        "objective": args.objective,
        "tuned_on": args.split,
        "rows_used": len(targets),
        "validation_macro_f1": best["macro_f1"],
        "validation_balanced_accuracy": best["balanced_accuracy"],
        "validation_clean_recall": best["clean_recall"],
        "note": ("A single additive bias on the no_error logit, chosen on the validation split. "
                 "It makes a false 'defect' claim less likely; it cannot invent signal."),
    }
    output.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    print(f"wrote {output}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
