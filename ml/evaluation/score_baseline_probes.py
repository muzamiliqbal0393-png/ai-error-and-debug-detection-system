#!/usr/bin/env python3
"""Score the TF-IDF baseline on the same 56 hand-written probes used for CodeBERT.

Why: the corpus macro-F1 of 0.8559 is inflated by class/language overlap (see
documentation/MODEL_COMPARISON.md §4). The probe set is language-balanced and hand-justified,
so it is the one number that compares the two model families fairly. Scoring only CodeBERT on
the probes and the baseline on the corpus would be a rigged comparison.

Usage:
    python3 ml/evaluation/score_baseline_probes.py \
        --train-dir ml/data/processed/corpus_v3plus_clean/classification \
        --output reports/evaluation/tfidf_probes.json
"""
from __future__ import annotations

import argparse
import collections
import json
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(PROJECT_ROOT / "ml" / "evaluation"))

from probe_set import PROBES  # noqa: E402

LABELS = ["syntax", "runtime", "logic", "security", "no_error"]


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--train-dir", default="ml/data/processed/corpus_v3plus_clean/classification")
    parser.add_argument("--output", default="reports/evaluation/tfidf_probes.json")
    args = parser.parse_args()

    from sklearn.feature_extraction.text import TfidfVectorizer
    from sklearn.linear_model import LogisticRegression
    from sklearn.pipeline import Pipeline

    train_dir = Path(args.train_dir)
    texts, labels = [], []
    for line in (train_dir / "train.jsonl").read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        row = json.loads(line)
        code = row.get("buggy_code") or row.get("code") or ""
        label = row.get("error_type") or row.get("label")
        if label in LABELS and code.strip():
            texts.append(code)
            labels.append(label)

    pipeline = Pipeline([
        ("tfidf", TfidfVectorizer(max_features=50000, ngram_range=(1, 2), min_df=2,
                                  sublinear_tf=True,
                                  token_pattern=r"[A-Za-z_][A-Za-z0-9_]*|[^\sA-Za-z0-9_]")),
        ("clf", LogisticRegression(max_iter=2000, class_weight="balanced", random_state=42)),
    ])
    pipeline.fit(texts, labels)

    rows = []
    for probe in PROBES:
        predicted = str(pipeline.predict([probe["code"]])[0])
        rows.append({
            "id": probe["id"],
            "language": probe["language"],
            "expected": probe["error_type"],
            "predicted": predicted,
            "correct": predicted == probe["error_type"],
            "justification": probe.get("justification", ""),
        })

    total = len(rows)
    correct = sum(1 for r in rows if r["correct"])
    by_language = {}
    for language in sorted({r["language"] for r in rows}):
        subset = [r for r in rows if r["language"] == language]
        hits = sum(1 for r in subset if r["correct"])
        by_language[language] = {"correct": hits, "total": len(subset),
                                 "accuracy": round(hits / len(subset), 4)}

    by_class = {}
    for label in LABELS:
        subset = [r for r in rows if r["expected"] == label]
        if not subset:
            continue
        hits = sum(1 for r in subset if r["correct"])
        by_class[label] = {"correct": hits, "total": len(subset),
                           "accuracy": round(hits / len(subset), 4)}

    result = {
        "model": "TF-IDF (1-2 grams) + logistic regression, class_weight=balanced",
        "trained_on": str(train_dir / "train.jsonl"),
        "probe_count": total,
        "correct": correct,
        "accuracy": round(correct / total, 4),
        "by_language": by_language,
        "by_class": by_class,
        "predictions": rows,
    }
    out = Path(args.output)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(result, indent=2), encoding="utf-8")

    print(f"probes: {total}  correct: {correct}  accuracy: {result['accuracy']}")
    for language, block in by_language.items():
        print(f"  {language:8s} {block['correct']}/{block['total']}")
    for label, block in by_class.items():
        print(f"  {label:10s} {block['correct']}/{block['total']}")
    print(f"wrote {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
