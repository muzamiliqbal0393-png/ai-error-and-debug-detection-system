import csv
import io


def create_analysis(client, filename="average.py"):
    source = "def average(nums):\n    return sum(nums) / len(nums)\n"
    response = client.post("/api/analyze", json={
        "code": source, "language": "python", "filename": filename, "include_ai": False,
    })
    assert response.status_code == 201, response.text
    return response.json()


def test_markdown_report_is_generated_from_persisted_findings(client):
    report = create_analysis(client)
    response = client.get(f"/api/history/{report['id']}/report.md")
    assert response.status_code == 200, response.text
    assert response.headers["content-type"].startswith("text/markdown")
    assert ".md" in response.headers["content-disposition"]
    document = response.text
    assert report["id"] in document
    assert "Possible division by zero for an empty collection" in document
    assert "line 2" in document
    assert "if not nums:" in document
    assert "Host execution:** disabled" in document
    assert "no model accuracy is implied" in document


def test_filtered_history_csv_and_severity_filter(client):
    report = create_analysis(client)
    history = client.get("/api/history", params={"severity": "medium", "q": "average.py"})
    assert history.status_code == 200
    assert any(item["id"] == report["id"] for item in history.json()["items"])
    response = client.get("/api/history/export.csv", params={
        "language": "python", "category": "runtime", "severity": "medium", "q": "average.py",
    })
    assert response.status_code == 200, response.text
    assert response.headers["content-type"].startswith("text/csv")
    rows = list(csv.DictReader(io.StringIO(response.text)))
    assert any(row["analysis_id"] == report["id"] for row in rows)
    assert any(row["filename"] == "average.py" for row in rows)
    excluded = client.get("/api/history/export.csv", params={"category": "security", "q": "average.py"})
    assert report["id"] not in excluded.text


def test_csv_export_neutralizes_spreadsheet_formulas(client):
    report = create_analysis(client, filename="=formula.py")
    response = client.get("/api/history/export.csv", params={"q": "formula.py"})
    assert response.status_code == 200
    rows = list(csv.DictReader(io.StringIO(response.text)))
    row = next(item for item in rows if item["analysis_id"] == report["id"])
    assert row["filename"] == "'=formula.py"
