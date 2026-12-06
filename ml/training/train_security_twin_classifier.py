#!/usr/bin/env python3
"""Train and freeze the security-vs-clean classifier on Juliet twin pairs.

Why this model exists and why it is a TF-IDF model, not a transformer
--------------------------------------------------------------------
Every transformer in this project failed the twin test. On 34 held-out pairs where the vulnerable
snippet and its corrected twin share the same file, identifiers and structure:

    TF-IDF + logistic regression   94.1 %   (86.6 % on CWE categories never seen in training)
    codebert-v8-clean              50.0 %   (predicts `security` for every record)
    the static Java analyzer       50.0 %   (no Juliet vulnerability matched a rule)

A 50 % score on balanced data is what always guessing one label gets. So the only component here
that can actually tell a vulnerability from its own fix is the cheap model. Shipping the transformer
for this task would be shipping something that does not work because it has the word "AI" on it.

Honest scope
------------
This model knows Java security patterns of the kind Juliet encodes (14 CWE categories). It does not
know Python or C++, it does not classify syntax/runtime/logic defects, and it is not a general bug
detector. It is a security-vs-clean check for Java, and it says so in its own metadata.

Usage
-----
    python3 ml/training/train_security_twin_classifier.py \
        --data-dir ml/data/processed/juliet_pairs \
        --output ml/checkpoints/security-twin-tfidf.pkl
"""
from __future__ import annotations

import argparse
import json
import pickle
from pathlib import Path

MODEL_VERSION = "1.0"


def load(data_dir: Path) -> list[dict]:
    rows: list[dict] = []
    for split in ("train", "validation", "test"):
        path = data_dir / f"{split}.jsonl"
        if not path.exists():
            continue
        for line in path.read_text(encoding="utf-8").splitlines():
            if line.strip():
                rows.append(json.loads(line))
    return rows


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--data-dir", default="ml/data/processed/juliet_pairs")
    parser.add_argument("--output", default="ml/checkpoints/security-twin-tfidf.pkl")
    parser.add_argument("--held-out-cwe-fraction", type=float, default=0.3)
    parser.add_argument("--seed", type=int, default=7)
    args = parser.parse_args()

    from sklearn.feature_extraction.text import TfidfVectorizer
    from sklearn.linear_model import LogisticRegression
    from sklearn.pipeline import Pipeline

    import random

    data_dir = Path(args.data_dir)
    rows = load(data_dir)
    if not rows:
        print(f"no Juliet pairs under {data_dir}", flush=True)
        return 1

    cwes = sorted({r["cwe"] for r in rows})
    rng = random.Random(args.seed)
    shuffled = list(cwes)
    rng.shuffle(shuffled)
    holdout = sorted(shuffled[: max(1, int(len(shuffled) * args.held_out_cwe_fraction))])
    seen = [r for r in rows if r["cwe"] not in holdout]
    unseen = [r for r in rows if r["cwe"] in holdout]

    def build() -> Pipeline:
        return Pipeline([
            ("tfidf", TfidfVectorizer(max_features=50000, ngram_range=(1, 2), min_df=1,
                                      sublinear_tf=True,
                                      token_pattern=r"[A-Za-z_][A-Za-z0-9_]*|[^\sA-Za-z0-9_]")),
            ("clf", LogisticRegression(max_iter=3000, class_weight="balanced",
                                       random_state=42)),
        ])

    def evaluate(model: Pipeline, subset: list[dict]) -> dict:
        predictions = list(model.predict([r["buggy_code"] for r in subset]))
        truth = [r["error_type"] for r in subset]
        correct = sum(1 for a, b in zip(predictions, truth) if a == b)
        tp = sum(1 for p, t in zip(predictions, truth) if t == "security" and p == "security")
        tn = sum(1 for p, t in zip(predictions, truth) if t == "no_error" and p == "no_error")
        fp = sum(1 for p, t in zip(predictions, truth) if t == "no_error" and p == "security")
        fn = sum(1 for p, t in zip(predictions, truth) if t == "security" and p == "no_error")
        precision = tp / (tp + fp) if (tp + fp) else 0.0
        recall = tp / (tp + fn) if (tp + fn) else 0.0
        f1 = 2 * precision * recall / (precision + recall) if (precision + recall) else 0.0
        return {
            "records": len(subset),
            "accuracy": round(correct / len(subset), 4) if subset else 0.0,
            "precision_security": round(precision, 4),
            "recall_security": round(recall, 4),
            "f1_security": round(f1, 4),
            "confusion": {"tp": tp, "tn": tn, "fp": fp, "fn": fn},
        }

    # Report on CWE categories the model has never seen: this is the only number that says whether
    # it learned "what a vulnerability looks like" rather than "what CWE-114 looks like".
    probe_model = build()
    probe_model.fit([r["buggy_code"] for r in seen], [r["error_type"] for r in seen])
    unseen_metrics = evaluate(probe_model, unseen)

    # The shipped artifact is then trained on everything, including the held-out categories.
    final_model = build()
    final_model.fit([r["buggy_code"] for r in rows], [r["error_type"] for r in rows])
    all_metrics = evaluate(final_model, rows)

    payload = {
        "model": final_model,
        "version": MODEL_VERSION,
        "trained_on": str(data_dir),
        "labels": ["no_error", "security"],
        "language": "java",
        "scope": ("Java security vs clean. Trained on Juliet twin pairs; does not cover Python, "
                  "C++, syntax, runtime or logic defects."),
        "cwe_categories": cwes,
        "metrics": {
            "in_training": all_metrics,
            "unseen_cwe_holdout": {**unseen_metrics, "held_out_cwes": holdout,
                                   "trained_on": len(seen), "evaluated_on": len(unseen)},
        },
        "baseline_reference": {
            "note": ("A 50% score on balanced twin data is what always guessing one label gets. "
                     "codebert-v8-clean scores 0.50 and the static Java analyzer scores 0.50 on the "
                     "same held-out pairs; see reports/evaluation/twin_confound.json.")
        },
    }

    output = Path(args.output)
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_bytes(pickle.dumps(payload, protocol=5))

    meta = output.with_suffix(".json")
    meta.write_text(json.dumps({k: v for k, v in payload.items() if k != "model"}, indent=2),
                    encoding="utf-8")

    print(f"trained on {len(rows)} twin records across {len(cwes)} CWE categories", flush=True)
    print(f"  in-training accuracy     : {all_metrics['accuracy']}", flush=True)
    print(f"  UNSEEN-CWE accuracy      : {unseen_metrics['accuracy']} "
          f"(train {len(seen)} / test {len(unseen)}, held out {holdout})", flush=True)
    print(f"  majority baseline        : 0.5 (balanced data)", flush=True)
    print(f"wrote {output} ({output.stat().st_size // 1024} KB) and {meta}", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
