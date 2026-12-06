"""Nothing public may expose the host's filesystem layout.

Found by walking the live site: /api/metrics published the evaluation report's absolute
"/home/user/..." checkpoint and dataset paths, and finding metadata carried javac's temp directory
in its verification message. Neither is needed to read a report, and both reveal where the code runs.
"""
import re

from fastapi.testclient import TestClient

from app.api.models import _public_checkpoint_name
from app.main import app
from app.services.hybrid_engine import HybridDetectionEngine

LEAK = re.compile(r"/home/[a-z]+/|/Users/[^/]+/|/vercel/path0|/var/folders/")
TEMP = re.compile(r"debugmind-verify-[A-Za-z0-9_]+")


def test_checkpoint_paths_are_reduced_to_a_name():
    assert _public_checkpoint_name("/home/user/x/ml/checkpoints/codebert-v2/adapter") == "codebert-v2/adapter"
    assert _public_checkpoint_name("codebert-v3/adapter") == "codebert-v3/adapter"
    assert _public_checkpoint_name("/home/user/x/ml/data/processed/corpus_v2/test.jsonl") == "test.jsonl"
    assert _public_checkpoint_name(None) == ""


def test_metrics_endpoint_publishes_no_absolute_paths():
    body = TestClient(app).get("/api/metrics").text
    assert not LEAK.search(body), LEAK.search(body).group()
    assert not TEMP.search(body)


def test_verification_messages_hide_the_compiler_temp_file():
    engine = HybridDetectionEngine()
    raw = "/tmp/debugmind-verify-abc123/Main.java:2: error: illegal start of type"
    assert "debugmind-verify" not in engine._public_verification(raw)
    assert "illegal start of type" in engine._public_verification(raw)


def test_analysis_metadata_does_not_leak_a_temp_directory():
    engine = HybridDetectionEngine()
    result = engine.analyze("class B { int f(int a, int b){ return a / b; } }", "java")
    for finding in result["findings"]:
        text = str(finding.get("metadata"))
        assert not LEAK.search(text), text
        assert not TEMP.search(text), text
