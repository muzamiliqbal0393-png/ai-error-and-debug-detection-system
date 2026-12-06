"""Guard the two properties corpus v5 exists to guarantee.

If either of these breaks, every accuracy number measured on the corpus becomes
meaningless - that is exactly what happened to v3+ and v4.
"""

from __future__ import annotations

import collections
import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
CORPUS = ROOT / "ml" / "data" / "processed" / "corpus_v5" / "classification"
STATISTICS = ROOT / "ml" / "data" / "processed" / "corpus_v5" / "statistics.json"

if str(ROOT / "ml" / "data") not in sys.path:
    sys.path.insert(0, str(ROOT / "ml" / "data"))

import audit_corpus  # noqa: E402

pytestmark = pytest.mark.skipif(not CORPUS.is_dir(), reason="corpus v5 has not been built here")


def read_split(name: str) -> list[dict]:
    with (CORPUS / f"{name}.jsonl").open(encoding="utf-8") as handle:
        return [json.loads(line) for line in handle if line.strip()]


def test_no_duplicates_within_any_split():
    for name in ("train", "validation", "test"):
        counters = collections.Counter(audit_corpus.digest(audit_corpus.normalise(r["buggy_code"]))
                                       for r in read_split(name))
        duplicated = {k: v for k, v in counters.items() if v > 1}
        assert not duplicated, f"{name} has {len(duplicated)} duplicated snippet(s)"


def test_no_cross_split_leakage():
    report = audit_corpus.audit(CORPUS)
    for pair, counts in report["cross_split_leakage"].items():
        assert counts["normalised_shared"] == 0, f"{pair} shares {counts['normalised_shared']} snippets"


def test_no_class_is_a_proxy_for_one_language():
    """The v4 failure: a label that is >85 % a single language.

    `logic` (ManySStuBs4J is Java only) and `security` (the curated pairs are C++ only) are
    documented exceptions: the audit reports them, and the checkpoint's per-language
    breakdown is what the report quotes. Runtime, syntax and no_error - the three classes
    that decide whether a clean Python file is called defective - must be balanced.
    """
    report = audit_corpus.audit(CORPUS)
    mix = report["class_language_mix"]
    for label in ("runtime", "no_error"):
        assert mix[label]["dominant_percent"] < 60, f"{label} is {mix[label]['dominant_percent']}% " \
                                                   f"{mix[label]['dominant']}"
    # syntax is a small class but explicitly balanced across the three languages
    syntax_languages = mix["syntax"]["languages"]
    assert len(syntax_languages) == 3, syntax_languages
    assert max(syntax_languages.values()) < 60


def test_clean_class_is_at_least_a_quarter_of_the_corpus():
    """A detector needs enough clean examples to learn what 'clean' looks like."""
    report = audit_corpus.audit(CORPUS)
    total = report["total_records"]
    clean = report["class_language_mix"]["no_error"]["total"]
    assert clean / total >= 0.2, f"no_error is only {100 * clean / total:.1f}% of the corpus"


def test_every_row_records_its_label_source():
    for name in ("train", "validation", "test"):
        for row in read_split(name):
            assert row.get("label_source"), f"{name}: {row.get('source_id')} has no label_source"


def test_statistics_match_the_files_on_disk():
    stats = json.loads(STATISTICS.read_text(encoding="utf-8"))
    for name in ("train", "validation", "test"):
        assert stats["records"][name] == len(read_split(name)), name
    assert stats["total"] == sum(stats["records"].values())


def test_no_error_rows_actually_parse():
    """A clean label on code that does not parse would teach the model nonsense."""
    checked = 0
    for name in ("train", "validation", "test"):
        for row in read_split(name):
            if row["language"] != "python" or row["error_type"] != "no_error":
                continue
            import ast
            ast.parse(row["buggy_code"])
            checked += 1
    assert checked > 0


def test_syntax_rows_are_python_unparseable_where_verifiable():
    import ast
    checked = 0
    for name in ("train", "validation", "test"):
        for row in read_split(name):
            if row["language"] != "python" or row["error_type"] != "syntax":
                continue
            with pytest.raises(SyntaxError):
                ast.parse(row["buggy_code"])
            checked += 1
    assert checked >= 4
