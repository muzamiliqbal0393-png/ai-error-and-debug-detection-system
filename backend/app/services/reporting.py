"""Professional exports generated only from persisted analysis records."""
import csv
from datetime import datetime, timezone
import io
import re

from app.services.analysis_service import serialize_analysis


def download_stem(filename: str | None, fallback: str) -> str:
    value = re.sub(r"[^A-Za-z0-9._-]+", "-", filename or "").strip(".-_")
    return value[:80] or fallback


def csv_cell(value) -> str:
    text = "" if value is None else str(value)
    # Prevent spreadsheet formula execution when a user-controlled filename is opened.
    if text.startswith(("=", "+", "-", "@")):
        return "'" + text
    return text


def history_csv(analyses) -> str:
    output = io.StringIO(newline="")
    writer = csv.writer(output)
    writer.writerow([
        "analysis_id", "created_at", "filename", "language", "total_findings",
        "critical", "high", "medium", "low", "categories", "severities",
        "duration_ms", "report_path",
    ])
    for analysis in analyses:
        report = serialize_analysis(analysis, include_code=False)
        summary = report["summary"]
        severities = summary.get("by_severity", {})
        categories = summary.get("by_category", {})
        writer.writerow([csv_cell(value) for value in [
            report["id"], report["created_at"], report["filename"], report["language"],
            summary.get("total", 0), severities.get("critical", 0), severities.get("high", 0),
            severities.get("medium", 0), severities.get("low", 0),
            ", ".join(sorted(categories)), ", ".join(sorted(severities)),
            f'{report["duration_ms"]:.3f}', f'/analysis/{report["id"]}',
        ]])
    return output.getvalue()


def _indented_code(value: str | None) -> str:
    if not value:
        return "    (not available)"
    return "\n".join("    " + line for line in value.splitlines())


def analysis_markdown(analysis) -> str:
    report = serialize_analysis(analysis)
    summary = report["summary"]
    model_status = report.get("model_status", {})
    lines = [
        "# DebugMind AI Analysis Report", "",
        f"Generated from persisted analysis `{report['id']}` on {datetime.now(timezone.utc).isoformat()}.", "",
        "## Analysis metadata", "",
        f"- **Filename:** {report['filename'] or 'Untitled snippet'}",
        f"- **Language:** {report['language']}",
        f"- **Created:** {report['created_at']}",
        f"- **Status:** {report['status']}",
        f"- **Duration:** {report['duration_ms']:.3f} ms",
        f"- **Analysis mode:** {summary.get('analysis_mode', 'unknown').replace('_', ' ')}",
        f"- **Host execution:** disabled",
        f"- **Findings:** {summary.get('total', 0)}",
        f"- **Fixes available:** {summary.get('fixes_available', 0)}", "",
        "## Severity summary", "",
        "| Critical | High | Medium | Low |", "|---:|---:|---:|---:|",
        f"| {summary.get('by_severity', {}).get('critical', 0)} | {summary.get('by_severity', {}).get('high', 0)} | {summary.get('by_severity', {}).get('medium', 0)} | {summary.get('by_severity', {}).get('low', 0)} |", "",
        "## Runtime and model transparency", "",
    ]
    models = model_status.get("models", {})
    if models:
        for name, status in models.items():
            lines.append(f"- **{name}:** {status.get('state', 'unknown')} — {status.get('message', '')}")
    else:
        lines.append("- Model status was not recorded for this report.")
    tools = model_status.get("tools", [])
    if tools:
        lines.extend(["", "### Analyzer execution", ""])
        for tool in tools:
            lines.append(f"- **{tool.get('name', 'Analyzer')}:** {tool.get('status', 'unknown')} (available={tool.get('available')})")
    lines.extend(["", "## Findings", ""])
    if not report["findings"]:
        lines.append("No findings were produced by the enabled analyzers. This is not proof that the source is defect-free.")
    for index, finding in enumerate(report["findings"], 1):
        lines.extend([
            f"### {index}. {finding['description']}", "",
            f"- **Category:** {finding['category']}",
            f"- **Severity:** {finding['severity']}",
            f"- **Location:** line {finding['line']}" + (f", column {finding['column']}" if finding.get("column") else ""),
            f"- **Producer:** {finding['source']}",
            f"- **Confidence:** {finding['confidence']:.1%}", "",
            "**Problematic code:**", "", _indented_code(finding.get("code")), "",
            f"**Cause:** {finding['reason']}", "",
            f"**Recommendation:** {finding['suggestion']}", "",
        ])
        if finding.get("corrected_code"):
            lines.extend([f"**Suggested correction ({finding.get('fix_source') or 'unknown source'}):**", "", _indented_code(finding["corrected_code"]), ""])
    lines.extend(["", "## Original source", "", _indented_code(report.get("source_code")), ""])
    if report.get("corrected_code"):
        lines.extend(["", "## Accepted correction", "", _indented_code(report["corrected_code"]), ""])
    lines.extend([
        "## Interpretation and integrity", "",
        "Static findings identify potential defects without executing the submitted program. They are not proof of runtime reachability, and no model accuracy is implied by this report. Suggested patches require human review. Feedback becomes training-eligible only through the separate controlled-review workflow.",
    ])
    return "\n".join(lines) + "\n"
