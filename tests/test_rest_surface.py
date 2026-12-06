"""DELETE /api/history/{id}, /api/issues and /api/reports.

These are the REST endpoints the brief names. Each test creates real rows through /api/analyze and
then asserts on what the endpoint returns and on the database afterwards -- including the ownership
rule for deletion, which is the part most likely to be wrong.
"""
from __future__ import annotations

import uuid

import pytest
from fastapi.testclient import TestClient

# A literal divisor of 0 is what the runtime rules look for; `a / b` alone is not a finding.
BUGGY = "def ratio(a):\n    return a / 0\n"


@pytest.fixture()
def client():
    from app.main import app
    from app.core.security import reset_limiter

    reset_limiter()
    with TestClient(app) as test_client:
        yield test_client


def analyse(client, code=BUGGY, filename="ratio.py") -> dict:
    response = client.post("/api/analyze",
                           json={"code": code, "language": "python", "filename": filename})
    assert response.status_code == 201, response.text
    return response.json()


def register(client) -> str:
    email = f"rest-{uuid.uuid4().hex[:10]}@example.com"
    body = client.post("/api/auth/register",
                       json={"email": email, "password": "StrongPass123"}).json()
    return body["access_token"]


# ------------------------------------------------------------------ DELETE
def test_delete_removes_the_analysis_and_its_findings(client):
    report = analyse(client)
    assert client.get(f"/api/history/{report['id']}").status_code == 200

    deleted = client.delete(f"/api/history/{report['id']}")
    assert deleted.status_code == 200, deleted.text
    assert deleted.json()["deleted"] is True
    assert deleted.json()["id"] == report["id"]

    assert client.get(f"/api/history/{report['id']}").status_code == 404
    # The cascade must actually reach the findings, not just the parent row.
    issues = client.get("/api/issues", params={"limit": 500}).json()["items"]
    assert all(issue["analysis_id"] != report["id"] for issue in issues)


def test_delete_is_idempotent_in_the_sense_that_the_second_call_is_404(client):
    report = analyse(client)
    assert client.delete(f"/api/history/{report['id']}").status_code == 200
    assert client.delete(f"/api/history/{report['id']}").status_code == 404


def test_an_anonymous_caller_cannot_delete_an_accounts_analysis(client):
    token = register(client)
    created = client.post("/api/analyze",
                          json={"code": BUGGY, "language": "python", "filename": "owned.py"},
                          headers={"Authorization": f"Bearer {token}"})
    assert created.status_code == 201, created.text
    analysis_id = created.json()["id"]

    denied = client.delete(f"/api/history/{analysis_id}")
    assert denied.status_code == 403

    other = f"Bearer {register(client)}"
    assert client.delete(f"/api/history/{analysis_id}", headers={"Authorization": other}).status_code == 403

    owner = {"Authorization": f"Bearer {token}"}
    assert client.delete(f"/api/history/{analysis_id}", headers=owner).status_code == 200
    assert client.get(f"/api/history/{analysis_id}", headers=owner).status_code == 404


def test_the_owner_is_recorded_from_the_token(client):
    token = register(client)
    created = client.post("/api/analyze", json={"code": BUGGY, "language": "python"},
                          headers={"Authorization": f"Bearer {token}"}).json()
    from app.database.session import SessionLocal
    from app.database.models import Analysis

    with SessionLocal() as db:
        row = db.get(Analysis, created["id"])
        assert row.owner_id, "the analysis must be attributed to the signed-in account"
    client.delete(f"/api/history/{created['id']}", headers={"Authorization": f"Bearer {token}"})


def test_a_garbage_token_does_not_block_analysis_but_claims_no_owner(client):
    created = client.post("/api/analyze", json={"code": BUGGY, "language": "python"},
                          headers={"Authorization": "Bearer not-a-real-token"})
    assert created.status_code == 201
    from app.database.session import SessionLocal
    from app.database.models import Analysis

    with SessionLocal() as db:
        assert db.get(Analysis, created.json()["id"]).owner_id is None
    client.delete(f"/api/history/{created.json()['id']}")


# ------------------------------------------------------------------ issues
def test_issues_lists_findings_with_their_analysis(client):
    report = analyse(client)
    body = client.get("/api/issues", params={"limit": 200}).json()
    assert body["items"], "a divide-by-zero submission must produce at least one finding"
    mine = [item for item in body["items"] if item["analysis_id"] == report["id"]]
    assert mine
    first = mine[0]
    for key in ("id", "category", "severity", "line", "description", "suggestion", "source"):
        assert key in first
    assert first["report_url"] == f"/analysis/{report['id']}"
    assert body["note"].startswith("Flat view over detected_errors")


def test_issue_detail_includes_its_suggested_fixes(client):
    analyse(client)
    body = client.get("/api/issues", params={"limit": 200}).json()
    issue_id = body["items"][0]["id"]
    detail = client.get(f"/api/issues/{issue_id}")
    assert detail.status_code == 200
    payload = detail.json()
    assert payload["id"] == issue_id
    assert isinstance(payload["suggested_fixes"], list)
    for fix in payload["suggested_fixes"]:
        assert {"original_code", "fixed_code", "source", "status"} <= set(fix)


def test_issue_filters_and_404(client):
    analyse(client)
    for params in ({"severity": "critical"}, {"category": "security"}, {"language": "python"}):
        response = client.get("/api/issues", params=params)
        assert response.status_code == 200
        assert "items" in response.json()
    assert client.get("/api/issues/does-not-exist").status_code == 404


# ------------------------------------------------------------------ reports
def test_reports_lists_download_urls_for_real_analyses(client):
    report = analyse(client, filename="listed.py")
    body = client.get("/api/reports", params={"limit": 50}).json()
    assert body["storage"] == "generated_on_demand"
    entry = next((item for item in body["items"] if item["analysis_id"] == report["id"]), None)
    assert entry, "the analysis just created must appear in the report list"
    assert entry["filename"] == "listed.py"
    assert entry["pdf"] == f"/api/history/{report['id']}/report.pdf"
    assert entry["markdown"] == f"/api/history/{report['id']}/report.md"
    # The URL a client is handed must actually work.
    assert client.get(entry["pdf"]).status_code == 200
    assert client.get(entry["markdown"]).status_code == 200
    client.delete(f"/api/history/{report['id']}")
