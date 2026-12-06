"""Pins the BugsInPy repair corpus so its counts cannot silently drift or be mislabelled.

The first version of the builder reported 270 "syntax repairs". Every one of them was actually a
mid-function hunk that a bare `ast.parse` rejects whether or not a bug is present — the label was an
artifact of the parser, not a property of the data. These tests exist so that cannot come back.
"""
from __future__ import annotations

import ast
import json
import textwrap
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
CORPUS = ROOT / "ml" / "data" / "processed" / "repair_bugsinpy"
STATISTICS = CORPUS / "statistics.json"


def parses(snippet: str) -> bool:
    """Same three-wrapper rule the builder uses: a hunk is usually an indented body fragment."""
    candidates = [
        snippet,
        textwrap.dedent(snippet),
        "def _wrapped():\n" + textwrap.indent(textwrap.dedent(snippet), "    "),
    ]
    for candidate in candidates:
        try:
            ast.parse(candidate)
            return True
        except (SyntaxError, ValueError):
            continue
    return False


def records() -> list[dict]:
    if not CORPUS.exists():
        pytest.skip("run ml/data/build_bugsinpy_repair.py to produce the corpus")
    rows: list[dict] = []
    for split in ("train", "validation", "test"):
        path = CORPUS / f"{split}.jsonl"
        if path.exists():
            rows.extend(json.loads(line) for line in path.read_text().splitlines() if line.strip())
    return rows


def test_every_fixed_side_parses():
    rows = records()
    assert rows, "corpus is empty"
    broken = [r["source_id"] for r in rows if not parses(r["fixed_code"])]
    assert broken == [], f"{len(broken)} fixed sides do not parse: {broken[:5]}"


def test_no_pair_is_a_no_op():
    rows = records()
    identical = [r["source_id"] for r in rows if r["buggy_code"] == r["fixed_code"]]
    assert identical == [], f"{len(identical)} pairs have identical sides: {identical[:5]}"


def test_repair_kind_matches_reality():
    """A record labelled syntax_repair must have an unparseable buggy side; logic_change must not."""
    rows = records()
    mislabelled = []
    for record in rows:
        buggy_ok = parses(record["buggy_code"])
        kind = record["repair_kind"]
        if kind == "logic_change" and not buggy_ok:
            mislabelled.append((record["source_id"], kind, "buggy side does not parse"))
        elif kind == "syntax_repair" and buggy_ok:
            mislabelled.append((record["source_id"], kind, "buggy side parses fine"))
    assert mislabelled == [], f"{len(mislabelled)} mislabelled: {mislabelled[:5]}"


def test_statistics_match_the_files():
    if not STATISTICS.exists():
        pytest.skip("statistics.json not written yet")
    stats = json.loads(STATISTICS.read_text())
    counted = {split: sum(1 for _ in (CORPUS / f"{split}.jsonl").read_text().splitlines() if _.strip())
               for split in ("train", "validation", "test")}
    assert stats["counts"] == counted, f"statistics {stats['counts']} != files {counted}"
    assert stats["total"] == sum(counted.values())


def test_no_group_straddles_two_splits():
    """Split by group, so a project's bugs cannot leak between train and test."""
    rows = records()
    seen: dict[str, str] = {}
    for split in ("train", "validation", "test"):
        for row in (json.loads(line) for line in (CORPUS / f"{split}.jsonl").read_text().splitlines()
                    if line.strip()):
            group = row["group"]
            if group in seen and seen[group] != split:
                pytest.fail(f"group {group} appears in {seen[group]} and {split}")
            seen[group] = split


def test_records_declare_their_provenance():
    rows = records()
    for record in rows:
        assert record["dataset"] == "BugsInPy"
        assert record["language"] == "python"
        assert record["project"] and record["bug_id"]
        assert record["source_id"].startswith("bugsinpy/")
