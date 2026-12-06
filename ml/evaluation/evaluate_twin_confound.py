#!/usr/bin/env python3
"""Test whether a classifier can separate a vulnerability from its own corrected twin.

This is the fairest test in the project, and the hardest one to pass by accident.

Every earlier metric was inflated by class/language overlap: `security` was ~90 % C++, `no_error`
was ~90 % C++, so a model could score well by recognising C++ rather than by finding a defect.
Juliet removes that. Each record pair is the *same file, same template, same identifiers, same
surrounding code*, differing only in the defect:

    pair A:  System.loadLibrary(libraryName);              -> security
    pair B:  System.load(root + libraryName);              -> no_error

A bag-of-words model cannot separate those by vocabulary. A model that has learned what a
vulnerability is should.

Three models are scored on the identical 34 held-out twin pairs:
  * TF-IDF + logistic regression (trained on the Juliet train split)
  * CodeBERT `codebert-v8-clean`
  * the shipped static analyzer, as a reference point for what rules do here

Usage
-----
    python3 ml/evaluation/evaluate_twin_confound.py \
        --data-dir ml/data/processed/juliet_pairs \
        --output reports/evaluation/twin_confound.json
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[2]
LABELS = ["security", "no_error"]


def load(data_dir: Path, split: str) -> list[dict]:
    path = data_dir / f"{split}.jsonl"
    if not path.exists():
        return []
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def score(rows: list[dict], predictions: list[str]) -> dict:
    tp = sum(1 for r, p in zip(rows, predictions) if r["error_type"] == "security" and p == "security")
    tn = sum(1 for r, p in zip(rows, predictions) if r["error_type"] == "no_error" and p == "no_error")
    fp = sum(1 for r, p in zip(rows, predictions) if r["error_type"] == "no_error" and p == "security")
    fn = sum(1 for r, p in zip(rows, predictions) if r["error_type"] == "security" and p == "no_error")
    total = len(rows) or 1
    precision = tp / (tp + fp) if (tp + fp) else 0.0
    recall = tp / (tp + fn) if (tp + fn) else 0.0
    f1 = 2 * precision * recall / (precision + recall) if (precision + recall) else 0.0
    return {
        "records": len(rows),
        "accuracy": round((tp + tn) / total, 4),
        "precision_security": round(precision, 4),
        "recall_security": round(recall, 4),
        "f1_security": round(f1, 4),
        "confusion": {"tp": tp, "tn": tn, "fp": fp, "fn": fn},
        "majority_baseline": round(max(sum(1 for r in rows if r["error_type"] == l) for l in LABELS) / total, 4)
        if rows else 0.0,
    }


def tfidf_baseline(train: list[dict], test: list[dict]) -> tuple[list[str], dict]:
    from sklearn.feature_extraction.text import TfidfVectorizer
    from sklearn.linear_model import LogisticRegression
    from sklearn.pipeline import Pipeline

    pipeline = Pipeline([
        ("tfidf", TfidfVectorizer(max_features=20000, ngram_range=(1, 2), min_df=1,
                                  sublinear_tf=True,
                                  token_pattern=r"[A-Za-z_][A-Za-z0-9_]*|[^\sA-Za-z0-9_]")),
        ("clf", LogisticRegression(max_iter=2000, class_weight="balanced", random_state=42)),
    ])
    pipeline.fit([r["buggy_code"] for r in train], [r["error_type"] for r in train])
    return list(pipeline.predict([r["buggy_code"] for r in test])), {"fit_records": len(train)}


def codebert_predict(adapter: Path, rows: list[dict], max_length: int = 192) -> tuple[list[str], dict]:
    import torch
    from peft import PeftModel
    from transformers import AutoModelForSequenceClassification, AutoTokenizer

    # label_map.json is {"0": "syntax", ...}: keys are index strings, values are label names.
    label_map = json.loads((adapter / "label_map.json").read_text())
    index_to_label = {int(k): v for k, v in label_map.items()}

    base = "microsoft/codebert-base"
    tokenizer = AutoTokenizer.from_pretrained(adapter)
    model = AutoModelForSequenceClassification.from_pretrained(base, num_labels=len(index_to_label))
    model = PeftModel.from_pretrained(model, str(adapter))
    model.eval()

    predictions: list[str] = []
    with torch.no_grad():
        for row in rows:
            encoded = tokenizer(row["buggy_code"], truncation=True, max_length=max_length,
                                return_tensors="pt")
            logits = model(**encoded).logits
            predictions.append(index_to_label[int(logits.argmax(-1))])
    return predictions, {"adapter": str(adapter), "labels": sorted(index_to_label.values())}


def static_predict(rows: list[dict]) -> tuple[list[str], dict]:
    sys.path.insert(0, str(PROJECT_ROOT / "backend"))
    from app.analyzers.java_analyzer import JavaAnalyzer

    analyzer = JavaAnalyzer()
    predictions: list[str] = []
    fired = 0
    import contextlib
    with open("/dev/null", "w") as devnull:
        for row in rows:
            with contextlib.redirect_stdout(devnull), contextlib.redirect_stderr(devnull):
                result = analyzer.analyze(row["buggy_code"])
            findings = [f for f in result.findings if f.category == "security"]
            if findings:
                fired += 1
            predictions.append("security" if findings else "no_error")
    return predictions, {"security_rule_fired": fired}


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--data-dir", default="ml/data/processed/juliet_pairs")
    parser.add_argument("--adapter", default="ml/checkpoints/codebert-v8-clean/adapter")
    parser.add_argument("--output", default="reports/evaluation/twin_confound.json")
    parser.add_argument("--skip-codebert", action="store_true")
    parser.add_argument("--skip-static", action="store_true")
    args = parser.parse_args()

    data_dir = Path(args.data_dir)
    train = load(data_dir, "train")
    validation = load(data_dir, "validation")
    test = load(data_dir, "test")
    if not train or not test:
        print(f"no twin corpus under {data_dir}", flush=True)
        return 1

    print(f"twin pairs: train={len(train)} val={len(validation)} test={len(test)}", flush=True)
    result: dict = {
        "purpose": ("separate a vulnerability from its own corrected twin: same file, same template, "
                    "same identifiers, only the defect differs. Nothing but real defect knowledge "
                    "passes this."),
        "data_dir": str(data_dir),
        "counts": {"train": len(train), "validation": len(validation), "test": len(test)},
        "models": {},
    }

    predictions, meta = tfidf_baseline(train, test)
    result["models"]["tfidf"] = {"meta": meta, "test": score(test, predictions),
                                 "predictions": predictions}

    if not args.skip_static:
        predictions, meta = static_predict(test)
        result["models"]["static"] = {"meta": meta, "test": score(test, predictions),
                                      "predictions": predictions}

    if not args.skip_codebert:
        adapter = Path(args.adapter)
        if not (adapter / "adapter_model.safetensors").exists():
            result["models"]["codebert"] = {"error": f"no adapter at {adapter}"}
        else:
            predictions, meta = codebert_predict(adapter, test)
            result["models"]["codebert"] = {"meta": meta, "test": score(test, predictions),
                                            "predictions": predictions}

    for name, block in result["models"].items():
        if "test" in block:
            t = block["test"]
            print(f"  {name:9s} acc={t['accuracy']}  F1(security)={t['f1_security']}  "
                  f"confusion={t['confusion']}", flush=True)

    out = Path(args.output)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(result, indent=2), encoding="utf-8")
    print(f"wrote {out}", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
