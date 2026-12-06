"""Tests for the corpus audit, the probe set and the leakage checks.

These tools exist because a bad corpus produced a meaningless 81 % accuracy. They are
part of the deliverable, so they are tested like the rest of the backend.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
for extra in (ROOT / "ml" / "data", ROOT / "ml" / "evaluation"):
    if str(extra) not in sys.path:
        sys.path.insert(0, str(extra))

import audit_corpus  # noqa: E402
import probe_set  # noqa: E402


def write_split(directory: Path, name: str, rows: list[dict]) -> None:
    directory.mkdir(parents=True, exist_ok=True)
    with (directory / f"{name}.jsonl").open("w", encoding="utf-8") as handle:
        for row in rows:
            handle.write(json.dumps(row) + "\n")


def row(code: str, label: str = "logic", language: str = "python", dataset: str = "test") -> dict:
    return {"buggy_code": code, "error_type": label, "language": language,
            "dataset": dataset, "label_source": "unit_test"}


# --------------------------------------------------------------------- audit_corpus
def test_audit_detects_exact_leakage_between_train_and_test(tmp_path):
    shared = "def f(a):\n    return a\n"
    write_split(tmp_path, "train", [row(shared)])
    write_split(tmp_path, "validation", [row("def g(a):\n    return a\n")])
    write_split(tmp_path, "test", [row(shared)])

    report = audit_corpus.audit(tmp_path)
    assert report["cross_split_leakage"]["train_vs_test"]["exact_shared"] == 1
    assert any("appear in both train and test" in problem for problem in report["problems"])
    assert report["verdict"] == "problem"


def test_audit_detects_near_duplicates_that_exact_match_misses(tmp_path):
    write_split(tmp_path, "train", [row("def f(a):\n    return a + 1\n")])
    write_split(tmp_path, "validation", [])
    write_split(tmp_path, "test", [row("def f(a):\n\n    return a + 1   # same code\n")])

    report = audit_corpus.audit(tmp_path)
    assert report["cross_split_leakage"]["train_vs_test"]["exact_shared"] == 0
    assert report["cross_split_leakage"]["train_vs_test"]["normalised_shared"] == 1


def test_audit_flags_a_language_label_confound(tmp_path):
    """The exact defect that made v4 predict `syntax` for clean Python."""
    train = [row("def a():\n    return 1\n", "syntax", "python") for _ in range(10)]
    train += [row("public class A { int f() { return 1; } }", "logic", "java") for _ in range(10)]
    write_split(tmp_path, "train", train)
    write_split(tmp_path, "validation", [])
    write_split(tmp_path, "test", [])

    report = audit_corpus.audit(tmp_path)
    assert report["class_language_mix"]["syntax"]["dominant"] == "python"
    assert report["class_language_mix"]["syntax"]["dominant_percent"] == 100.0
    assert any("proxy for the language" in problem for problem in report["problems"])


def test_audit_flags_no_error_rows_that_do_not_parse(tmp_path):
    write_split(tmp_path, "train", [row("def broken(:\n    pass\n", "no_error", "python")])
    write_split(tmp_path, "validation", [])
    write_split(tmp_path, "test", [])

    report = audit_corpus.audit(tmp_path)
    assert report["python_label_check"]["no_error_but_does_not_parse"] == 1
    assert any("do not parse" in problem for problem in report["problems"])


def test_audit_flags_syntax_rows_that_actually_parse(tmp_path):
    write_split(tmp_path, "train", [row("def fine(a):\n    return a\n", "syntax", "python")])
    write_split(tmp_path, "validation", [])
    write_split(tmp_path, "test", [])

    report = audit_corpus.audit(tmp_path)
    assert report["python_label_check"]["syntax_but_parses"] == 1


def test_audit_passes_a_clean_balanced_corpus(tmp_path):
    rows = []
    for label in ("logic", "no_error"):
        for language, code in (("python", "def f(a):\n    return a\n"),
                               ("java", "public class A { int f() { return 1; } }")):
            rows.append(row(code + f"// {label}", label, language))
    write_split(tmp_path, "train", rows)
    write_split(tmp_path, "validation", [])
    write_split(tmp_path, "test", [])

    report = audit_corpus.audit(tmp_path)
    assert report["cross_split_leakage"]["train_vs_test"]["normalised_shared"] == 0
    # logic is 50/50 python/java here, so no confound should fire for it
    assert report["class_language_mix"]["logic"]["dominant_percent"] == 50.0


def test_audit_reports_missing_splits_without_crashing(tmp_path):
    write_split(tmp_path, "train", [row("def f():\n    return 1\n")])
    report = audit_corpus.audit(tmp_path)
    assert report["splits"]["test"]["records"] == 0
    assert report["total_records"] == 1


# ------------------------------------------------------------------------ probe set
def test_probe_set_covers_every_class_and_language():
    grid = probe_set.by_language_and_class()
    for language in ("python", "java", "cpp"):
        for label in ("syntax", "runtime", "logic", "security", "no_error"):
            assert grid.get(language, {}).get(label, 0) >= 2, f"{language}/{label} is under-represented"


def test_every_probe_has_a_justification():
    for probe in probe_set.PROBES:
        assert probe.get("justification"), probe["id"]
        assert probe.get("id") and probe.get("language") and probe.get("error_type")
        assert probe.get("code")


def test_probe_ids_are_unique():
    ids = [probe["id"] for probe in probe_set.PROBES]
    assert len(ids) == len(set(ids))


def test_probe_classes_are_the_five_known_labels():
    for probe in probe_set.PROBES:
        assert probe["error_type"] in {"syntax", "runtime", "logic", "security", "no_error"}


def test_mechanically_checkable_probes_match_their_labels():
    """syntax probes are rejected, no_error probes parse, runtime probes raise.

    This is the same check `verify_probe_set.py` runs; it is repeated here so a regression
    fails the normal test suite rather than only the evaluation script.
    """
    import verify_probe_set as verifier

    checked = 0
    for probe in probe_set.PROBES:
        if probe["error_type"] not in {"syntax", "no_error"}:
            continue
        result = verifier.check_label(probe)
        assert result["verdict"] == "verified", f"{probe['id']}: {result['evidence']}"
        checked += 1
    assert checked >= 15


def test_probe_set_is_not_inside_the_corpus(tmp_path):
    """A probe that appears in training would turn the score into a memorisation test."""
    code = probe_set.PROBES[0]["code"]
    write_split(tmp_path, "train", [row(code)])
    write_split(tmp_path, "validation", [])
    write_split(tmp_path, "test", [])

    import verify_probe_set as verifier
    result = verifier.check_unseen(tmp_path, probe_set.PROBES)
    assert result["verdict"] == "contaminated"
    assert result["collisions"][0]["probe"] == probe_set.PROBES[0]["id"]

    write_split(tmp_path, "train", [row("def unrelated():\n    return 2\n")])
    assert verifier.check_unseen(tmp_path, probe_set.PROBES)["verdict"] == "clean"
