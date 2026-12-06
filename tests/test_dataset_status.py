"""Dataset status must reflect local files, never the registry's wishes.

The failure this guards against: a page that shows a dataset as available because it is
listed in `DATASETS`, while no files exist on disk.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from app.api.datasets import RAW_DIRECTORIES
from app.core.registry import DATASETS


def test_registry_has_the_eight_required_adapters():
    slugs = {dataset["slug"] for dataset in DATASETS}
    assert slugs == {
        "bugsinpy", "defects4j", "quixbugs", "juliet",
        "codexglue", "devign", "big-vul", "manysstubs4j",
    }


def test_every_registered_dataset_has_a_raw_directory_mapping():
    """Without this mapping the API would report another dataset's files as its own."""
    for dataset in DATASETS:
        assert dataset["slug"] in RAW_DIRECTORIES, dataset["slug"]


@pytest.mark.parametrize("slug", sorted(RAW_DIRECTORIES))
def test_raw_directory_mapping_points_at_the_adapter_location(slug):
    from ml.datasets.adapters import base  # noqa: F401  (import proves the package loads)

    directory = RAW_DIRECTORIES[slug]
    assert directory and "/" not in directory


def test_dataset_endpoint_reports_status_counts_and_raw_files(client):
    response = client.get("/api/datasets")
    assert response.status_code == 200
    payload = response.json()

    assert len(payload["items"]) == 8
    for item in payload["items"]:
        # Every row must carry the three facts a user needs to judge readiness.
        assert item["status"] in {"not_imported", "processed", "statistics_only", "preparing", "error"}
        assert "processed_rows" in item
        assert isinstance(item["raw_files_present"], int)
        assert isinstance(item["needs_download"], bool)

        if item["status"] == "processed":
            # A processed dataset must actually have rows on disk.
            assert item["processed_rows"], f"{item['slug']} claims processed with no rows"
        if item["status"] == "not_imported":
            assert item["processed_rows"] is None


def test_processed_dataset_matches_the_file_on_disk(client):
    root = Path(__file__).resolve().parents[1]
    response = client.get("/api/datasets")
    payload = response.json()

    processed = [item for item in payload["items"] if item["status"] == "processed"]
    for item in processed:
        rows = root / "ml" / "data" / "processed" / item["slug"] / "all.jsonl"
        assert rows.is_file(), f"{item['slug']} reported processed but all.jsonl is missing"
        actual = sum(1 for line in rows.open(encoding="utf-8") if line.strip())
        assert item["processed_rows"] == actual


def test_notice_states_that_registry_is_not_a_download_claim(client):
    payload = client.get("/api/datasets").json()
    notice = payload["notice"].lower()
    assert "local files" in notice
    assert "does not mean" in notice or "not mean" in notice


def test_dataset_samples_endpoint_refuses_when_nothing_is_processed(client):
    """A dataset with no rows must 404 with an explanation, not return empty samples."""
    root = Path(__file__).resolve().parents[1]
    missing = [item["slug"] for item in client.get("/api/datasets").json()["items"]
               if item["status"] == "not_imported"]
    if not missing:
        pytest.skip("every dataset is processed in this checkout")

    response = client.get(f"/api/datasets/{missing[0]}/samples")
    assert response.status_code == 404
    assert "processed" in response.json()["detail"].lower()


def test_unknown_dataset_is_404(client):
    assert client.get("/api/datasets/not-a-dataset/samples").status_code == 404
