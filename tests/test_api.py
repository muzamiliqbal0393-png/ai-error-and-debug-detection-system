from pathlib import Path


def test_health_and_model_transparency(client):
    response = client.get("/api/health")
    assert response.status_code == 200
    data = response.json()
    assert data["database"] == "connected"
    # the UI renders this value, so it must be a real engine, not a hardcoded label
    assert data["database_engine"] == "SQLite"
    assert data["untrusted_code_execution"] is False
    assert data["runtime_mode"] == "persistent"
    assert data["limitations"] == []
    assert data["models"]["enabled"] is False
    assert data["models"]["models"]["codebert"]["state"] == "disabled"


def test_analyze_history_fix_and_feedback_workflow(client):
    source = "def average(nums):\n    return sum(nums) / len(nums)\n"
    response = client.post("/api/analyze", json={"code": source, "language": "python", "filename": "average.py"})
    assert response.status_code == 201, response.text
    report = response.json()
    assert report["summary"]["total"] >= 1
    assert report["model_status"]["models"]["codebert"]["state"] == "disabled"
    finding = next(item for item in report["findings"] if item["corrected_code"])
    detail = client.get(f"/api/history/{report['id']}")
    assert detail.status_code == 200
    assert detail.json()["source_code"] == source
    history = client.get("/api/history", params={"q": "average.py", "category": "runtime"})
    assert history.status_code == 200
    assert any(item["id"] == report["id"] for item in history.json()["items"])
    accepted = client.post("/api/feedback", json={"analysis_id": report["id"], "error_id": finding["id"], "action": "accepted", "original_code": source, "fixed_code": finding["corrected_code"], "error_type": "runtime"})
    assert accepted.status_code == 201
    assert accepted.json()["eligible_for_training"] is False
    feedback_id = accepted.json()["id"]
    reviewed = client.post(f"/api/feedback/{feedback_id}/review", json={"decision": "approve"})
    assert reviewed.status_code == 200
    assert reviewed.json()["eligible_for_training"] is True
    dashboard = client.get("/api/dashboard/summary").json()
    assert dashboard["totals"]["analyses"] >= 1
    assert dashboard["totals"]["fixed"] >= 1


def test_upload_validation_and_utf8(client):
    valid = client.post("/api/upload", files={"file": ("hello.py", b"print('hello')\n", "text/x-python")}, data={"language": "auto"})
    assert valid.status_code == 200
    assert valid.json()["language"] == "python"
    assert valid.json()["executed"] is False
    wrong_type = client.post("/api/upload", files={"file": ("payload.exe", b"MZ123", "application/octet-stream")})
    assert wrong_type.status_code == 415
    nul = client.post("/api/upload", files={"file": ("bad.py", b"print(1)\x00", "text/x-python")})
    assert nul.status_code == 400


def test_datasets_models_and_metrics_are_honest(client):
    datasets = client.get("/api/datasets")
    assert datasets.status_code == 200
    assert len(datasets.json()["items"]) == 8
    models = client.get("/api/models").json()
    assert {item["name"] for item in models["items"]} == {"codebert", "codet5", "starcoder"}
    assert models["runtime"]["models"]["codebert"]["state"] == "disabled"
    metrics = client.get("/api/metrics").json()
    assert metrics["status"] in {"not_evaluated", "evaluated"}


def test_analysis_input_validation(client):
    assert client.post("/api/analyze", json={"code": "   ", "language": "python"}).status_code == 422
    assert client.post("/api/analyze", json={"code": "print(1)\x00", "language": "python"}).status_code == 422
    assert client.post("/api/analyze", json={"code": "print(1)", "language": "ruby"}).status_code == 422


def test_python_format_endpoint_is_real(client):
    response = client.post("/api/format", json={"code": "def f( x ):return x\n", "language": "python"})
    assert response.status_code == 200, response.text
    assert response.json()["formatter"] == "black"
    assert response.json()["code"] == "def f(x):\n    return x\n"
    assert response.json()["executed"] is False


def test_openapi_contains_required_endpoints(client):
    paths = client.get("/openapi.json").json()["paths"]
    required = {"/api/analyze", "/api/upload", "/api/fix", "/api/explain", "/api/history", "/api/models", "/api/datasets", "/api/metrics", "/api/train", "/api/train/status", "/api/health"}
    assert required <= set(paths)
