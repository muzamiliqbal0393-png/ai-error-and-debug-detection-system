#!/usr/bin/env python3
"""Train and score a TF-IDF + logistic-regression baseline for bug classification.

Purpose: give the CodeBERT adapter something honest to be compared against. A 26k-record
CPU training run on a 1 GB box cannot reach a transformer's ceiling, so "macro-F1 0.44" means
nothing without knowing what a bag-of-words model gets on the same split. This baseline is
cheap (seconds, no torch), reproducible (fixed seed), and deliberately simple.

The baseline is NOT a delivered model. It exists to be reported next to CodeBERT in
documentation/MODEL_COMPARISON.md and nowhere else.

Usage
-----
    python3 ml/evaluation/train_tfidf_baseline.py \
        --data-dir ml/data/processed/corpus_v3plus_clean/classification \
        --output reports/evaluation/tfidf_baseline.json
"""
from __future__ import annotations

import argparse
import collections
import json
import time
from pathlib import Path

import numpy as np

LABELS = ["syntax", "runtime", "logic", "security", "no_error"]


def read_split(data_dir: Path, name: str) -> tuple[list[str], list[str]]:
    texts, labels = [], []
    path = data_dir / f"{name}.jsonl"
    if not path.exists():
        return texts, labels
    for line in path.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        row = json.loads(line)
        code = row.get("buggy_code") or row.get("code") or ""
        label = row.get("error_type") or row.get("label")
        if label in LABELS and code.strip():
            texts.append(code)
            labels.append(label)
    return texts, labels


def metrics(y_true: list[str], y_pred: list[str], labels: list[str]) -> dict:
    """Per-class precision/recall/F1 plus macro and weighted aggregates, computed by hand so
    the arithmetic is inspectable rather than delegated to a library call."""
    matrix = {a: {b: 0 for b in labels} for a in labels}
    for t, p in zip(y_true, y_pred):
        matrix[t][p] += 1

    per_class = {}
    for label in labels:
        tp = matrix[label][label]
        fp = sum(matrix[other][label] for other in labels if other != label)
        fn = sum(matrix[label][other] for other in labels if other != label)
        support = tp + fn
        precision = tp / (tp + fp) if (tp + fp) else 0.0
        recall = tp / (tp + fn) if (tp + fn) else 0.0
        f1 = 2 * precision * recall / (precision + recall) if (precision + recall) else 0.0
        per_class[label] = {
            "precision": round(precision, 4),
            "recall": round(recall, 4),
            "f1": round(f1, 4),
            "support": support,
        }

    total = sum(per_class[label]["support"] for label in labels) or 1
    macro = {k: round(sum(per_class[l][k] for l in labels) / len(labels), 4)
             for k in ("precision", "recall", "f1")}
    weighted = {k: round(sum(per_class[l][k] * per_class[l]["support"] for l in labels) / total, 4)
                for k in ("precision", "recall", "f1")}
    correct = sum(matrix[l][l] for l in labels)
    return {
        "records": len(y_true),
        "accuracy": round(correct / total, 4),
        "precision_macro": macro["precision"],
        "recall_macro": macro["recall"],
        "f1_macro": macro["f1"],
        "precision_weighted": weighted["precision"],
        "recall_weighted": weighted["recall"],
        "f1_weighted": weighted["f1"],
        "confusion_matrix": [[matrix[a][b] for b in labels] for a in labels],
        "labels": labels,
        "per_class": per_class,
    }


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--data-dir", required=True)
    parser.add_argument("--output", default="reports/evaluation/tfidf_baseline.json")
    parser.add_argument("--max-features", type=int, default=50000)
    parser.add_argument("--seed", type=int, default=42)
    args = parser.parse_args()

    from sklearn.feature_extraction.text import TfidfVectorizer
    from sklearn.linear_model import LogisticRegression
    from sklearn.pipeline import Pipeline

    data_dir = Path(args.data_dir)
    x_train, y_train = read_split(data_dir, "train")
    x_val, y_val = read_split(data_dir, "validation")
    x_test, y_test = read_split(data_dir, "test")
    if not x_train or not y_train:
        print(f"no training rows under {data_dir}", flush=True)
        return 1

    print(f"train={len(x_train)} val={len(x_val)} test={len(x_test)}", flush=True)
    print(f"train class counts: {dict(collections.Counter(y_train))}", flush=True)

    pipeline = Pipeline([
        ("tfidf", TfidfVectorizer(
            max_features=args.max_features,
            ngram_range=(1, 2),
            min_df=2,
            sublinear_tf=True,
            token_pattern=r"[A-Za-z_][A-Za-z0-9_]*|[^\sA-Za-z0-9_]",
        )),
        # class_weight balanced: the corpus is 67% no_error/security, so an unweighted fit would
        # simply predict the majority class and look respectable on accuracy alone.
        ("clf", LogisticRegression(max_iter=2000, class_weight="balanced", random_state=args.seed)),
    ])

    started = time.time()
    pipeline.fit(x_train, y_train)
    fit_seconds = round(time.time() - started, 1)

    result = {
        "method": "TF-IDF (1-2 grams, sublinear) + logistic regression, class_weight=balanced",
        "data_dir": str(data_dir),
        "seed": args.seed,
        "fit_seconds": fit_seconds,
        "train": {"records": len(x_train), "class_counts": dict(collections.Counter(y_train))},
        "validation": metrics(y_val, list(pipeline.predict(x_val)), LABELS) if x_val else None,
        "test": metrics(y_test, list(pipeline.predict(x_test)), LABELS) if x_test else None,
    }

    for split in ("validation", "test"):
        block = result[split]
        if block:
            print(f"{split:11s} accuracy={block['accuracy']} macro-F1={block['f1_macro']} "
                  f"weighted-F1={block['f1_weighted']}", flush=True)

    out = Path(args.output)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(result, indent=2), encoding="utf-8")
    print(f"wrote {out}", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
