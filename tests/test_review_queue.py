"""Tests for the reviewer screen's backend contract.

The page is only as honest as these fields: without the diff it cannot show what changes,
and without the eligibility rule it would let a no-op fix into the training corpus.
"""
from __future__ import annotations

SOURCE_BAD = """#include <cstring>
void copy_name(char *dst, const char *src) {
    strcpy(dst, src);
}
"""

SOURCE_GOOD = """#include <cstdio>
#include <cstring>
void copy_name(char *dst, const char *src) {
    snprintf(dst, sizeof dst, "%s", src);
}
"""


def _feedback(client, fixed=SOURCE_GOOD, action="accepted"):
    """Create one analysis + accepted feedback row, the way the Results page does."""
    report = client.post("/api/analyze", json={"code": SOURCE_BAD, "filename": "copy.cpp", "language": "cpp"}).json()
    finding = report["findings"][0]
    response = client.post("/api/feedback", json={
        "analysis_id": report["id"],
        "error_id": finding["id"],
        "action": action,
        "original_code": SOURCE_BAD,
        "fixed_code": fixed,
        "error_type": finding["category"],
    })
    assert response.status_code in (200, 201), response.text
    return response.json()


def test_queue_exposes_the_diff_a_reviewer_needs(client):
    record = _feedback(client)
    queue = client.get("/api/feedback", params={"reviewed": "false"}).json()["items"]
    item = next(row for row in queue if row["id"] == record["id"])

    # Everything the UI prints per fix.
    assert item["analysis_filename"] == "copy.cpp"
    assert item["language"] == "cpp"
    assert item["diff_lines"] > 0
    assert item["removed_lines"] and item["added_lines"]
    assert any("strcpy" in line for line in item["removed_lines"])
    assert item["reviewed"] is False
    assert item["eligible_for_training"] is False


def test_approving_a_real_fix_makes_it_training_data(client):
    record = _feedback(client)
    reviewed = client.post(f"/api/feedback/{record['id']}/review", json={"decision": "approve", "comment": "checked"}).json()
    assert reviewed["reviewed"] is True
    assert reviewed["eligible_for_training"] is True

    queue = client.get("/api/feedback", params={"reviewed": "false"}).json()["items"]
    assert record["id"] not in [row["id"] for row in queue]
    done = client.get("/api/feedback", params={"reviewed": "true"}).json()["items"]
    assert record["id"] in [row["id"] for row in done]


def test_approving_an_unchanged_patch_is_refused(client):
    """A no-op patch carries no signal; approving it must not make it eligible."""
    record = _feedback(client, fixed="  " + SOURCE_BAD.strip() + "\n")  # whitespace only differs
    reviewed = client.post(f"/api/feedback/{record['id']}/review", json={"decision": "approve"}).json()
    assert reviewed["reviewed"] is True
    assert reviewed["eligible_for_training"] is False


def test_rejecting_keeps_a_fix_out_of_training(client):
    record = _feedback(client)
    reviewed = client.post(f"/api/feedback/{record['id']}/review", json={"decision": "reject", "comment": "not a real fix"}).json()
    assert reviewed["reviewed"] is True
    assert reviewed["eligible_for_training"] is False


def test_review_note_is_stored_with_the_record(client):
    record = _feedback(client)
    client.post(f"/api/feedback/{record['id']}/review", json={"decision": "reject", "comment": "wrong direction"})
    done = client.get("/api/feedback", params={"reviewed": "true"}).json()["items"]
    # The reviewer's note is prefixed so it is distinguishable from the developer's own note.
    assert next(row for row in done if row["id"] == record["id"])["comment"] == "[review] wrong direction"
