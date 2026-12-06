"""Tests for the four things a user checks first: plain explanation, severity ranking,
the feedback -> training-data loop, and the guards that keep bad fixes out of training."""
from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest

from app.analyzers.python_analyzer import PythonAnalyzer
from app.services.plain_explanation import explain_for_beginners, render_text

ROOT = Path(__file__).resolve().parents[1]


# ------------------------------------------------------------------ explain
def test_every_finding_carries_a_beginner_explanation():
    source = "def mean(nums):\n    return sum(nums) / len(nums)\n"
    finding = PythonAnalyzer().analyze(source).findings[0]
    payload = finding.to_dict()
    block = payload["explanation"]
    assert block is not None
    assert len(block["in_plain_words"]) > 40
    assert block["why_it_is_wrong"]
    assert block["what_to_change"]


def test_explanation_gives_a_concrete_example():
    """The user's own example: guarding an empty list before dividing."""
    source = "def mean(nums):\n    return sum(nums) / len(nums)\n"
    finding = PythonAnalyzer().analyze(source).findings[0]
    block = explain_for_beginners(finding, "python")
    assert block["example"] is not None
    assert "if not nums" in block["example"]["code"]


def test_explanation_avoids_bare_exception_jargon():
    source = "def mean(nums):\n    return sum(nums) / len(nums)\n"
    finding = PythonAnalyzer().analyze(source).findings[0]
    text = render_text(explain_for_beginners(finding, "python"))
    assert "ZeroDivisionError" not in text          # replaced with words a beginner understands
    assert "cannot divide by zero" in text.lower()


def test_explanation_text_is_renderable():
    source = "def mean(nums):\n    return sum(nums) / len(nums)\n"
    finding = PythonAnalyzer().analyze(source).findings[0]
    text = render_text(explain_for_beginners(finding, "python"))
    assert "Why it is wrong" in text and "What to change" in text


# ------------------------------------------------------------------ ranking
def test_findings_are_ranked_by_severity():
    from app.services.hybrid_engine import SEVERITY_RANK
    source = open(ROOT / "samples" / "verify_fresh" / "order_report.py").read()
    result = __import__("app.services.hybrid_engine", fromlist=["HybridDetectionEngine"])
    report = result.HybridDetectionEngine().analyze(source, "python", "order_report.py",
                                                    include_ai=False, verify_fixes=True)
    ranks = [SEVERITY_RANK[f["severity"]] for f in report["findings"]]
    assert ranks == sorted(ranks, reverse=True), "findings must be listed most severe first"
    assert all(f["severity"] in SEVERITY_RANK for f in report["findings"])


# ------------------------------------------------------------------ learning loop
def _export(tmp_path, rows):
    source = tmp_path / "rows.jsonl"
    source.write_text("\n".join(json.dumps(r) for r in rows), encoding="utf-8")
    result = subprocess.run([sys.executable, "ml/training/export_feedback.py",
                             "--source", str(source), "--output", str(tmp_path / "out")],
                            cwd=ROOT, capture_output=True, text=True, timeout=180)
    return result


def test_feedback_export_keeps_real_fixes(tmp_path):
    rows = [{"analysis_id": "ok", "error_type": "logic", "language": "python",
             "original_code": "def f(a):\n    return a + 1\n",
             "fixed_code": "def f(a):\n    return a + 2\n",
             "reviewed": True, "action": "accepted"}]
    result = _export(tmp_path, rows)
    assert result.returncode == 0, result.stderr
    stats = json.loads(result.stdout)
    assert stats["accepted_for_training"] == 1


@pytest.mark.parametrize("row,reason", [
    ({"analysis_id": "same", "error_type": "logic", "language": "python",
      "original_code": "def f(a):\n    return a\n", "fixed_code": "def f(a):\n    return a\n",
      "reviewed": True, "action": "accepted"}, "unchanged"),
    ({"analysis_id": "broken", "error_type": "syntax", "language": "python",
      "original_code": "def f():\n    return 1\n", "fixed_code": "def f(:\n    return 1\n",
      "reviewed": True, "action": "accepted"}, "does_not_compile"),
    ({"analysis_id": "empty", "error_type": "logic", "language": "python",
      "original_code": "def f(a):\n    return a\n", "fixed_code": "",
      "reviewed": True, "action": "accepted"}, "empty"),
])
def test_feedback_export_refuses_bad_fixes(tmp_path, row, reason):
    """A patch that teaches nothing, or breaks the build, must never enter training data."""
    result = _export(tmp_path, [row])
    stats = json.loads(result.stdout)
    assert stats["accepted_for_training"] == 0
    assert stats["rejected"][reason] == 1


def test_feedback_export_splits_train_and_validation(tmp_path):
    rows = [{"analysis_id": f"r{i}", "error_type": "logic", "language": "python",
             "original_code": "def f(a):\n    return a + 1\n",
             "fixed_code": f"def f(a):\n    return a + {i + 2}\n",
             "reviewed": True, "action": "accepted"} for i in range(10)]
    result = _export(tmp_path, rows)
    stats = json.loads(result.stdout)
    assert stats["train"] >= 1 and stats["validation"] >= 1
    assert stats["train"] + stats["validation"] == stats["accepted_for_training"]
