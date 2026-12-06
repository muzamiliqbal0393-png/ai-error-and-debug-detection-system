"""The review gate must hold at the exporter, not only at the API.

Any path that reaches `export_feedback.validate()` has to prove the fix was reviewed by
a human and accepted, and that the patch is real, different, and still compiles.
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT / "backend") not in sys.path:
    sys.path.insert(0, str(ROOT / "backend"))

from ml.training import export_feedback  # noqa: E402


def row(**overrides) -> dict:
    base = {
        "analysis_id": "a1",
        "original_code": "def g(a):\n    return a[9]\n",
        "fixed_code": "def g(a):\n    return a[0]\n",
        "error_type": "runtime",
        "language": "python",
        "reviewed": True,
        "action": "accepted",
        "eligible_for_training": True,
    }
    base.update(overrides)
    return base


def test_reviewed_accepted_real_fix_is_kept():
    kept, rejected = export_feedback.validate([row()])
    assert len(kept) == 1
    assert kept[0]["label_source"] == "reviewed_developer_feedback"
    assert kept[0]["buggy_code"] and kept[0]["fixed_code"]
    assert sum(rejected.values()) == 0


def test_unreviewed_fix_is_refused():
    kept, rejected = export_feedback.validate([row(reviewed=False)])
    assert kept == []
    assert rejected["unreviewed"] == 1


def test_missing_reviewed_flag_is_refused():
    """A --source file without the flag must not be trusted by default."""
    r = row()
    del r["reviewed"]
    kept, rejected = export_feedback.validate([r])
    assert kept == []
    assert rejected["unreviewed"] == 1


def test_rejected_action_is_refused():
    kept, rejected = export_feedback.validate([row(action="rejected")])
    assert kept == []
    assert rejected["not_accepted"] == 1


def test_unchanged_fix_is_refused():
    same = "def h(z):\n    return z\n"
    kept, rejected = export_feedback.validate([row(original_code=same, fixed_code=same)])
    assert kept == []
    assert rejected["unchanged"] == 1


def test_empty_fix_is_refused():
    kept, rejected = export_feedback.validate([row(fixed_code="   \n")])
    assert kept == []
    assert rejected["empty"] == 1


def test_fix_that_does_not_compile_is_refused():
    kept, rejected = export_feedback.validate([row(fixed_code="def g(a)\n    return a\n")])
    assert kept == []
    assert rejected["does_not_compile"] == 1


def test_mixed_batch_keeps_only_the_valid_approved_row():
    rows = [
        row(analysis_id="ok"),
        row(analysis_id="unreviewed", reviewed=False),
        row(analysis_id="rejected", action="rejected"),
        row(analysis_id="same", fixed_code="same"),
    ]
    rows[3]["original_code"] = "same"
    kept, rejected = export_feedback.validate(rows)
    assert len(kept) == 1
    assert kept[0]["source_id"] == "feedback/ok"
    assert rejected == {"unreviewed": 1, "not_accepted": 1, "unchanged": 1, "empty": 0,
                        "does_not_compile": 0, "unknown_language": 0}


def test_javascript_fix_is_refused():
    """JS is not a supported language, so it must never reach the corpus.

    Depending on how the snippet is guessed it is refused either as an unknown language
    or as code that does not parse as Python; both are correct, so the test asserts the
    rejection rather than the specific bucket.
    """
    kept, rejected = export_feedback.validate([
        row(language=None,
            original_code="function f(a){ return a[9] }",
            fixed_code="function f(a){ return a[0] }")])
    assert kept == []
    assert rejected["unknown_language"] + rejected["does_not_compile"] == 1


def test_export_writes_nothing_when_nothing_is_approved(tmp_path):
    result = export_feedback.export([row(reviewed=False)], tmp_path, dry_run=False)
    assert result["accepted_for_training"] == 0
    assert list(tmp_path.iterdir()) == [], "an empty corpus must not be written"


def test_export_writes_a_corpus_when_rows_are_approved(tmp_path):
    """export() writes into a timestamped subdirectory, not the root it is given."""
    rows = [row(analysis_id=f"a{i}") for i in range(6)]
    result = export_feedback.export(rows, tmp_path, dry_run=False)
    assert result["accepted_for_training"] == 6
    assert result["train"] + result["validation"] == 6

    out_dir = Path(result["output_dir"])
    assert out_dir.is_dir() and out_dir.parent == tmp_path
    assert (out_dir / "train.jsonl").exists()
    assert (out_dir / "validation.jsonl").exists()
    assert (out_dir / "statistics.json").exists()

    written = sum(1 for line in (out_dir / "train.jsonl").open(encoding="utf-8") if line.strip())
    assert written == result["train"]


def test_dry_run_writes_nothing(tmp_path):
    export_feedback.export([row()], tmp_path, dry_run=True)
    assert list(tmp_path.iterdir()) == []


def test_min_records_guard_refuses_a_tiny_corpus(tmp_path):
    """A handful of rows cannot retrain anything; the exporter says so instead of writing."""
    result = export_feedback.export([row()], tmp_path, dry_run=False, min_records=50)
    assert result["accepted_for_training"] == 1
    assert result.get("refused"), "the exporter must state why it wrote nothing"
    assert "50" in result["refused"]
    assert list(tmp_path.iterdir()) == [], "no partial corpus may be written"


def test_min_records_guard_counts_approved_rows_not_input_rows(tmp_path):
    """Ten rows where nine are rejected is one approved record, not ten."""
    rows = [row(analysis_id="ok")] + [row(analysis_id=f"x{i}", reviewed=False) for i in range(9)]
    result = export_feedback.export(rows, tmp_path, dry_run=False, min_records=5)
    assert result["input_records"] == 10
    assert result["accepted_for_training"] == 1
    assert result.get("refused")
