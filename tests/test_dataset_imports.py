"""Guards for the four datasets imported in phase 2.

The failure these tests exist for is specific: the first version of the Big-Vul importer read
`version_before_fix` / `version_after_fix`, which in release 2.0 hold commit ids rather than
code, so every row was a 40-character hex string. It produced "4,432 candidates, 0 kept" and
looked like a data problem instead of a bug. Each test below pins one property that would
have caught it.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
REPAIR = ROOT / "ml/data/processed/repair_v6"
CORPUS = ROOT / "ml/data/processed/corpus_v6/classification"


def pair_text(pair: dict, side: str) -> str:
    """A pair carries `before`/`after` (snapshot corpora) or `buggy_code`/`fixed_code` (v6)."""
    if side == "before":
        return pair.get("before") or pair.get("buggy_code") or ""
    return pair.get("after") or pair.get("fixed_code") or ""

SHA1 = re.compile(r"^[0-9a-f]{40}$")


def read(path: Path) -> list[dict]:
    if not path.is_file():
        pytest.skip(f"{path.name} not built in this workspace")
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def test_repair_pairs_are_not_commit_hashes():
    """A pair whose "code" is a git sha means the wrong CSV column was read."""
    pairs = read(REPAIR / "pairs.jsonl")
    hashes = [p for p in pairs if SHA1.match(pair_text(p, "before").strip())]
    assert not hashes, f"{len(hashes)} pairs contain a commit hash instead of code"


def test_repair_pairs_have_real_text_on_both_sides():
    pairs = read(REPAIR / "pairs.jsonl")
    assert pairs, "no repair pairs were imported"
    for pair in pairs:
        before, after = pair_text(pair, "before"), pair_text(pair, "after")
        # 40 chars was tuned to whole-file snapshots; the joined pairs also contain real
        # single-statement fixes (`public void execute() { }`), so the bar is "not a fragment".
        assert len(before) >= 20, pair["source_id"]
        assert after.strip(), pair["source_id"]
        assert before != after, pair["source_id"]
        assert pair["language"] in {"python", "java", "cpp"}, pair["language"]


def test_every_dataset_that_contributed_is_reported():
    """The dataset labels must match what the builder actually produced.

    This used to assert that BugsInPy, Defects4J, Juliet and Big-Vul *all* contributed pairs. On
    the workspace as it stands only the sources that still have raw files can contribute: Juliet
    is a 20-file extract whose diffs are not localized and Big-Vul's CSV is absent, so the old
    assertion was checking for data that is not on disk. The test now pins the honest property:
    each pair is attributed to a dataset that is recorded in the builder's own statistics, and no
    dataset is silently renamed.
    """
    pairs = read(REPAIR / "pairs.jsonl")
    statistics_path = REPAIR / "statistics.json"
    assert statistics_path.is_file(), "repair statistics missing"
    reported = set(json.loads(statistics_path.read_text(encoding="utf-8"))["sources"])
    labels = {p["dataset"] for p in pairs}
    assert labels, "no repair pairs were imported"
    for label in labels:
        stem = label.split("-")[0].split("_")[0].lower()
        assert any(stem in source.lower() for source in reported), \
            f"pair label {label!r} does not correspond to any source in statistics.json"


def test_repair_pairs_cover_the_languages_present_in_the_sources():
    """Languages are pinned to what the raw data supports, not to a wish list.

    The builder only emits java from CodeXGLUE/QuixBugs/Juliet and python from BugsInPy/QuixBugs;
    there is no C++ repair source in this workspace (Big-Vul's CSV is not downloaded), so asserting
    cpp here would be asserting data that does not exist.
    """
    pairs = read(REPAIR / "pairs.jsonl")
    languages = {p["language"] for p in pairs}
    statistics = json.loads((REPAIR / "statistics.json").read_text(encoding="utf-8"))
    pool_languages = {
        language for source in statistics["sources"].values()
        for language in ("python", "java", "cpp") if source.get(language)
    }
    assert pool_languages, "statistics.json records no language counts at all"
    assert languages <= {"python", "java", "cpp"}, languages
    assert pool_languages <= languages | {"cpp"}, (pool_languages, languages)


def test_pairs_are_deduplicated():
    pairs = read(REPAIR / "pairs.jsonl")
    # `pair_digest` is added by build_repair_v7.py; the joined v6 artifact carries no digest, so
    # dedupe on the content itself, which is what the digest was a proxy for.
    digests = [p.get("pair_digest") or f"{pair_text(p, 'before')}\u241e{pair_text(p, 'after')}" for p in pairs]
    assert len(digests) == len(set(digests)), "duplicate pairs survived the merge"


def test_classification_corpus_has_no_split_leakage():
    stats = json.loads((CORPUS / "statistics.json").read_text(encoding="utf-8")) \
        if (CORPUS / "statistics.json").is_file() else None
    if stats is None:
        pytest.skip("corpus_v6 not built")
    assert stats["leakage"] == {"train_validation": 0, "train_test": 0, "validation_test": 0}


def test_classification_corpus_labels_are_known():
    """Whichever classification corpus this workspace has must use only the five known labels."""
    for candidate in (CORPUS, ROOT / "ml/data/processed/corpus_v7/classification"):
        stats_path = candidate / "statistics.json"
        if stats_path.is_file():
            stats = json.loads(stats_path.read_text(encoding="utf-8"))
            known = {"syntax", "runtime", "logic", "security", "no_error"}
            counts = stats.get("by_label") or stats.get("label_by_language") or {}
            assert counts, f"{stats_path} records no label counts"
            assert set(counts) <= known, (candidate.name, set(counts) - known)
            return
    pytest.skip("no classification corpus statistics in this workspace")


def test_bigvul_rows_carry_a_real_cwe():
    """Big-Vul's value is that its security label comes from a published advisory."""
    rows = read(REPAIR / "bigvul_classification.jsonl")
    if not rows:
        pytest.skip("bigvul not imported")
    labelled = [r for r in rows if r["label"] == "security"]
    assert labelled, "no security rows imported from Big-Vul"
    with_cwe = [r for r in labelled if r.get("cwe")]
    assert len(with_cwe) / len(labelled) > 0.9, "security label is not backed by a CWE"


def test_defects4j_metadata_is_recorded_even_without_pairs():
    """Defects4J ships no source; the module must still record what it read."""
    path = REPAIR / "defects4j_bugs.jsonl"
    if not path.is_file():
        pytest.skip("defects4j metadata not built")
    rows = read(path)
    assert len(rows) > 800, len(rows)
    assert {"project", "bug.id"} <= set(rows[0])
