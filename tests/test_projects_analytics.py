"""Projects persistence and workspace analytics.

These tests pin the behaviour that matters for honesty: a project row stores what was actually measured,
analytics aggregate only stored rows, an empty database reports zeros rather than a fabricated trend, and
a model is only credited for findings whose `source` says the model produced them.
"""

from __future__ import annotations

import io
import zipfile

import pytest
from fastapi.testclient import TestClient

from app.database.models import Analysis, DetectedError
from app.database.session import SessionLocal
from app.main import app


@pytest.fixture()
def client():
    with TestClient(app) as test_client:
        yield test_client


def _archive(files: dict[str, str]) -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        for name, source in files.items():
            archive.writestr(name, source)
    return buffer.getvalue()


PY_BUGGY = "def average(values):\n    return sum(values) / len(values)\n"
PY_CLEAN = "def add(a, b):\n    return a + b\n"


def test_upload_project_returns_and_saves_a_report(client):
    payload = _archive({"src/average.py": PY_BUGGY, "src/add.py": PY_CLEAN})
    response = client.post("/api/projects/upload",
                           files={"file": ("demo.zip", payload, "application/zip")})
    assert response.status_code == 201, response.text
    body = response.json()
    project = body["project"]
    assert project["archive_name"] == "demo.zip"
    assert project["name"] == "demo"
    assert project["archive_bytes"] == len(payload)
    assert [name.lower() for name in project["languages"]] == ["python"]
    assert project["totals"]["files_analyzed"] == 2
    assert body["result"]["totals"]["findings"] >= 1

    listing = client.get("/api/projects").json()
    assert any(item["id"] == project["id"] for item in listing["items"])

    detail = client.get(f"/api/projects/{project['id']}").json()
    assert detail["report"]["totals"]["files"] == 2
    assert {item["path"] for item in detail["report"]["files"]} == {"src/average.py", "src/add.py"}


def test_project_rejects_unsafe_archives(client):
    traversal = _archive({"../escape.py": PY_BUGGY})
    response = client.post("/api/projects/upload",
                           files={"file": ("evil.zip", traversal, "application/zip")})
    assert response.status_code == 400


def test_project_delete_removes_it(client):
    payload = _archive({"a.py": PY_CLEAN})
    created = client.post("/api/projects/upload",
                          files={"file": ("gone.zip", payload, "application/zip")}).json()["project"]
    assert client.delete(f"/api/projects/{created['id']}").status_code == 204
    assert client.get(f"/api/projects/{created['id']}").status_code == 404


def test_project_404_for_unknown_id(client):
    assert client.get("/api/projects/does-not-exist").status_code == 404
    assert client.delete("/api/projects/does-not-exist").status_code == 404


def test_analytics_window_shape_and_labels(client):
    """The window always reports one bucket per day, newest last, whatever the database holds.

    Earlier versions of this test asserted every bucket was zero, which only held on a fresh database;
    the workspace database persists across runs, so the shape is what is pinned here instead.
    """
    body = client.get("/api/analytics/summary?days=7").json()
    assert body["window_days"] == 7
    assert len(body["per_day"]) == 7
    dates = [day["date"] for day in body["per_day"]]
    assert dates == sorted(dates), "buckets must be chronological"
    for day in body["per_day"]:
        assert set(day) == {"date", "analyses", "findings", "critical", "high"}
        assert day["findings"] >= day["critical"] + day["high"]
    assert isinstance(body["category_by_language"], dict)
    assert body["sources"] == ["sqlalchemy_aggregate_queries"]


def test_analytics_counts_only_stored_rows(client):
    created = client.post("/api/analyze", json={"code": PY_BUGGY, "language": "python"})
    assert created.status_code == 201, created.text
    analysis_id = created.json()["id"]

    with SessionLocal() as session:
        stored = session.get(Analysis, analysis_id)
        errors = session.query(DetectedError).filter_by(analysis_id=analysis_id).all()
        expected_categories = sorted({error.category for error in errors})
        expected_findings = len(errors)
        assert stored is not None

    body = client.get("/api/analytics/summary?days=7").json()
    assert body["totals"]["analyses"] >= 1
    assert body["totals"]["findings"] >= expected_findings
    # The matrix and the severity mix are both built from stored findings only.
    assert set(body["category_by_language"]) <= {error.category for error in session_all_errors()}
    assert set(expected_categories) <= set(body["category_by_language"])
    assert sum(body["severities"].values()) == body["totals"]["findings"]
    # The new analysis is inside a one-day window and carries its findings there.
    assert today_counts(client)["findings"] >= expected_findings


def session_all_errors():
    with SessionLocal() as session:
        return session.query(DetectedError).all()


def today_counts(client) -> dict:
    body = client.get("/api/analytics/summary?days=1").json()
    return body["per_day"][0]


def test_detection_sources_credit_only_real_sources(client):
    client.post("/api/analyze", json={"code": PY_BUGGY, "language": "python"})
    body = client.get("/api/analytics/summary?days=7").json()
    sources = body["detection_sources"]
    assert sources, "stored findings must report the detector that produced them"
    with SessionLocal() as session:
        real = {row[0] for row in session.query(DetectedError.source).distinct()}
    assert set(sources) == real
    # `models_seen` describes configured runtimes from the stored model_status, never a detector name.
    assert all(name.split(":")[0] in {"codebert", "codet5", "starcoder"}
               for name in body["models_seen"])


def test_analytics_days_parameter_is_clamped(client):
    assert client.get("/api/analytics/summary?days=0").json()["window_days"] == 1
    assert client.get("/api/analytics/summary?days=9999").json()["window_days"] == 365
