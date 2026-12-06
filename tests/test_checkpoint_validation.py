"""Checkpoint validation must reject anything it cannot verify.

These tests build synthetic checkpoint directories so they run without torch or a
downloaded base model: the validator's job is to inspect files, not to load weights.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from ml.training.validate_checkpoint import (
    CLASSIFICATION_CLASSES,
    MIN_WEIGHT_BYTES,
    validate,
    validate_all,
    write_integrity_manifest,
)


def make_checkpoint(root: Path, *, weights_bytes: int = MIN_WEIGHT_BYTES + 4096,
                    label_map: dict | None = None, metrics: dict | None = None,
                    base: str = "microsoft/codebert-base", tokenizer: bool = True) -> Path:
    root.mkdir(parents=True, exist_ok=True)
    (root / "adapter_config.json").write_text(json.dumps({
        "base_model_name_or_path": base, "peft_type": "LORA", "r": 4,
    }), encoding="utf-8")
    (root / "adapter_model.safetensors").write_bytes(b"\x00" * weights_bytes)
    if tokenizer:
        (root / "tokenizer.json").write_text("{}", encoding="utf-8")
        (root / "tokenizer_config.json").write_text("{}", encoding="utf-8")
    if label_map is not None:
        (root / "label_map.json").write_text(json.dumps(label_map), encoding="utf-8")
    if metrics is not None:
        (root / "metrics.json").write_text(json.dumps(metrics), encoding="utf-8")
    return root


FULL_LABELS = {str(i): name for i, name in enumerate(CLASSIFICATION_CLASSES)}
GOOD_METRICS = {"accuracy": 0.729, "f1_macro": 0.6584, "precision_macro": 0.6, "recall_macro": 0.55}


def test_complete_checkpoint_is_valid(tmp_path):
    ckpt = make_checkpoint(tmp_path / "ok", label_map=FULL_LABELS, metrics=GOOD_METRICS)
    report = validate(ckpt)
    assert report.valid, report.problems
    assert report.class_count == 5
    assert report.weights_bytes > MIN_WEIGHT_BYTES
    assert report.kind.startswith("lora:")
    assert report.metrics_present is True


def test_missing_directory_is_reported_not_raised(tmp_path):
    report = validate(tmp_path / "does-not-exist")
    assert report.valid is False
    assert "does not exist" in report.problems[0]


def test_missing_adapter_config_is_invalid(tmp_path):
    ckpt = make_checkpoint(tmp_path / "c")
    (ckpt / "adapter_config.json").unlink()
    report = validate(ckpt)
    assert report.valid is False
    assert any("adapter_config.json" in p for p in report.problems)


def test_truncated_weights_are_invalid(tmp_path):
    """A 50 KB 'adapter' is what a failed download or an empty LFS pointer looks like."""
    ckpt = make_checkpoint(tmp_path / "c", weights_bytes=50_000)
    report = validate(ckpt)
    assert report.valid is False
    assert any("truncated or placeholder" in p for p in report.problems)


def test_missing_tokenizer_is_invalid(tmp_path):
    ckpt = make_checkpoint(tmp_path / "c", tokenizer=False)
    report = validate(ckpt)
    assert report.valid is False
    assert any("tokenizer" in p for p in report.problems)


def test_label_map_missing_class_fails(tmp_path):
    ckpt = make_checkpoint(tmp_path / "c", label_map={"0": "syntax", "1": "runtime"})
    report = validate(ckpt)
    assert report.valid is False
    assert any("missing classes" in p for p in report.problems)


def test_label_map_required_when_metrics_required(tmp_path):
    ckpt = make_checkpoint(tmp_path / "c", label_map=None)
    report = validate(ckpt, require_metrics=True)
    assert report.valid is False
    assert any("label_map.json is missing" in p for p in report.problems)


def test_metrics_required_after_training(tmp_path):
    ckpt = make_checkpoint(tmp_path / "c", label_map=FULL_LABELS)
    report = validate(ckpt, require_metrics=True)
    assert report.valid is False
    assert any("metrics.json is missing" in p for p in report.problems)


@pytest.mark.parametrize("bad_metrics", [
    {"accuracy": 1.7, "f1_macro": 0.5},
    {"accuracy": float("nan"), "f1_macro": 0.5},
    {"accuracy": "0.8", "f1_macro": 0.5},
])
def test_impossible_metrics_are_rejected(tmp_path, bad_metrics):
    ckpt = make_checkpoint(tmp_path / "c", label_map=FULL_LABELS, metrics=bad_metrics)
    report = validate(ckpt)
    assert report.valid is False


def test_zero_accuracy_is_a_warning_not_a_pass_hidden(tmp_path):
    ckpt = make_checkpoint(tmp_path / "c", label_map=FULL_LABELS,
                           metrics={"accuracy": 0.0, "f1_macro": 0.0})
    report = validate(ckpt)
    assert report.valid is True  # the files are intact...
    assert any("not useful as a detector" in w for w in report.warnings)  # ...but it says so


def test_integrity_manifest_detects_tampering(tmp_path):
    ckpt = make_checkpoint(tmp_path / "c", label_map=FULL_LABELS, metrics=GOOD_METRICS)
    write_integrity_manifest(ckpt)
    assert validate(ckpt).integrity_matches is True

    # Flip one byte: the size stays the same, so only the hash can catch this.
    weights = ckpt / "adapter_model.safetensors"
    data = bytearray(weights.read_bytes())
    data[10] ^= 0xFF
    weights.write_bytes(bytes(data))

    report = validate(ckpt)
    assert report.valid is False
    assert report.integrity_matches is False
    assert any("hash changed" in p for p in report.problems)


def test_validate_all_walks_every_adapter(tmp_path):
    make_checkpoint(tmp_path / "a" / "adapter", label_map=FULL_LABELS)
    make_checkpoint(tmp_path / "b" / "adapter", label_map=FULL_LABELS, weights_bytes=10)
    reports = validate_all(tmp_path)
    assert len(reports) == 2
    assert sum(1 for r in reports if r.valid) == 1


def test_base_model_identifier_required(tmp_path):
    ckpt = make_checkpoint(tmp_path / "c", label_map=FULL_LABELS, base="not-a-model-id")
    report = validate(ckpt)
    assert report.valid is False
    assert any("base_model_name_or_path" in p for p in report.problems)


def test_real_repository_checkpoints_are_valid():
    """Every adapter that ships with the project must pass the validator.

    Directories that hold no weights are excluded *and reported*, not silently ignored: a run that
    died before saving (codet5-v7c hit the 5,400 s timeout after epoch 10) leaves a
    `training_history.json` with no `adapter_config.json`, and counting that as a shipped adapter
    would overstate what is on disk. The experiment itself stays in the repository; only the claim
    that it is a usable checkpoint is removed.
    """
    root = Path(__file__).resolve().parents[1] / "ml" / "checkpoints"
    if not root.exists():
        pytest.skip("no checkpoints directory in this checkout")
    reports = validate_all(root)
    if not reports:
        pytest.skip("no adapter directories present")
    shipped, incomplete = [], []
    for report in reports:
        # Two layouts exist in this repository: weights directly in `<name>/adapter/`, and the
        # nested `<name>/adapter/adapter/` written by the newer LowMem trainer. Both are real.
        base = Path(report.path)
        has_weights = any((base / sub / "adapter_model.safetensors").is_file()
                          for sub in ("", "adapter"))
        (shipped if has_weights else incomplete).append(report)
    broken = [r for r in shipped if not r.valid]
    assert not broken, [(r.path, r.problems) for r in broken]
    for report in incomplete:
        # the only acceptable reason to have no weights is that the directory is not an adapter
        assert not report.valid, f"{report.path} claims to be valid without adapter weights"


def test_models_endpoint_reports_real_checkpoints(client):
    """/api/models used to scan for config.json and report zero checkpoints.

    A PEFT adapter directory contains adapter_config.json; if that is not what the
    endpoint looks for, the UI shows 'nothing trained' while six adapters sit on disk.
    """
    root = Path(__file__).resolve().parents[1]
    adapters = [path for path in (root / "ml" / "checkpoints").glob("*/adapter")
                if any((path / sub / "adapter_model.safetensors").is_file() for sub in ("", "adapter"))]
    if not adapters:
        pytest.skip("no checkpoint directories in this checkout")

    response = client.get("/api/models")
    assert response.status_code == 200
    payload = response.json()
    checkpoints = payload["checkpoints"]
    assert len(checkpoints) == len(adapters)

    for entry in checkpoints:
        # Every reported checkpoint must carry a real validation verdict, not just a path.
        assert "valid" in entry and isinstance(entry["valid"], bool)
        assert entry["weights_bytes"] > 0
        assert entry["path"].endswith("/adapter")


def test_smoke_inference_reports_unverifiable_rather_than_passing(tmp_path, monkeypatch):
    """When torch is absent the smoke test must say so, not print a fabricated pass."""
    from ml.training import smoke_inference

    ckpt = make_checkpoint(tmp_path / "c", label_map=FULL_LABELS, metrics=GOOD_METRICS)
    monkeypatch.setattr(smoke_inference, "dependencies", lambda: (False, "missing dependencies: torch"))

    result = smoke_inference.run(ckpt, verbose=False)
    assert result["status"] == "unverifiable_here"
    assert result["matches"] == 0
    assert any("torch" in p for p in result["problems"])


def test_smoke_inference_rejects_checkpoint_before_loading(tmp_path):
    """An invalid checkpoint must never reach the loader."""
    from ml.training import smoke_inference

    ckpt = make_checkpoint(tmp_path / "c", weights_bytes=1000, label_map=FULL_LABELS)
    result = smoke_inference.run(ckpt, verbose=False)
    assert result["status"] == "checkpoint_invalid"
    assert result["matches"] == 0
    assert result["problems"]


def test_adapter_task_reads_task_type_from_config(tmp_path):
    import json as _json

    from ml.training.smoke_inference import adapter_task

    seq2seq = make_checkpoint(tmp_path / "s")
    (_json.loads("{}"),)
    (seq2seq / "adapter_config.json").write_text(_json.dumps({
        "base_model_name_or_path": "Salesforce/codet5-small", "task_type": "SEQ_2_SEQ_LM"}))
    assert adapter_task(seq2seq) == "repair"

    classifier = make_checkpoint(tmp_path / "k")
    assert adapter_task(classifier) == "classification"
