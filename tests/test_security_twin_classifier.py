"""Pins the Juliet-twin security classifier: it must exist, be honestly labelled, and work.

The reason this model is tested at all is that it is the one learned component in the project that
actually beats chance on a confound-free task. If it silently stopped loading, every downstream
claim about "learned security detection" would become false, so the artifact and its metadata are
both asserted here.
"""
from __future__ import annotations

import json
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
MODEL = ROOT / "ml" / "checkpoints" / "security-twin-tfidf.pkl"
META = ROOT / "ml" / "checkpoints" / "security-twin-tfidf.json"
CORPUS = ROOT / "ml" / "data" / "processed" / "juliet_pairs"


def test_the_juliet_twin_corpus_exists_and_is_balanced():
    if not CORPUS.exists():
        pytest.skip("run ml/data/build_juliet_pairs.py to produce the corpus")
    stats = json.loads((CORPUS / "statistics.json").read_text())
    labels = stats["labels"]
    assert labels["security"] == labels["no_error"], f"twin corpus is unbalanced: {labels}"
    assert stats["total"] >= 200, f"corpus smaller than expected: {stats['total']}"


def test_the_corpus_does_not_leak_juliet_comment_labels():
    """Juliet marks its own halves with /* FLAW: ... */. If those survive, the classifier can read
    the answer instead of the code, and every score would be meaningless."""
    if not CORPUS.exists():
        pytest.skip("corpus not built")
    offenders = []
    for split in ("train", "validation", "test"):
        for line in (CORPUS / f"{split}.jsonl").read_text().splitlines():
            if not line.strip():
                continue
            row = json.loads(line)
            if "FLAW" in row["buggy_code"] or "POTENTIAL" in row["buggy_code"]:
                offenders.append(row["source_id"])
    assert offenders == [], f"{len(offenders)} records still carry Juliet's FLAW comments"


def test_no_twin_group_straddles_two_splits():
    if not CORPUS.exists():
        pytest.skip("corpus not built")
    seen: dict[str, str] = {}
    for split in ("train", "validation", "test"):
        for line in (CORPUS / f"{split}.jsonl").read_text().splitlines():
            if not line.strip():
                continue
            group = json.loads(line)["group"]
            if group in seen and seen[group] != split:
                pytest.fail(f"twin group {group} appears in {seen[group]} and {split}")
            seen[group] = split


def test_the_model_artifact_and_metadata_are_present():
    if not MODEL.exists():
        pytest.skip("run ml/training/train_security_twin_classifier.py")
    assert MODEL.stat().st_size < 5 * 1024 * 1024, "artifact should be a small sklearn pickle"
    meta = json.loads(META.read_text())
    assert meta["labels"] == ["no_error", "security"]
    assert meta["language"] == "java"


def test_metadata_reports_unseen_cwe_accuracy_above_chance():
    if not META.exists():
        pytest.skip("metadata not written")
    meta = json.loads(META.read_text())
    holdout = meta["metrics"]["unseen_cwe_holdout"]
    # Chance on balanced twin data is 0.5. A model at or below chance must not ship.
    assert holdout["accuracy"] > 0.70, (
        f"unseen-CWE accuracy {holdout['accuracy']} is too close to the 0.5 baseline to ship")
    assert holdout["held_out_cwes"], "no CWE categories were held out"


def test_the_metadata_does_not_overclaim_scope():
    if not META.exists():
        pytest.skip("metadata not written")
    meta = json.loads(META.read_text())
    scope = meta["scope"].lower()
    # The honest-scope sentence must survive edits.
    assert "java" in scope
    assert "does not cover" in scope
