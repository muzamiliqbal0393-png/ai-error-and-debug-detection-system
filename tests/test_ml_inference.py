"""Tests the real trained CodeBERT adapter through the application runtime.

These tests are skipped when the ML stack or the trained checkpoint is absent, so the suite
stays honest: a skip means "not verified here", never "passed".
"""
import json
from pathlib import Path

import pytest

PROJECT_ROOT = Path(__file__).resolve().parents[1]
ADAPTER = PROJECT_ROOT / "ml" / "checkpoints" / "codebert-v2-balanced" / "adapter"

torch = pytest.importorskip("torch", reason="torch not installed; ML inference not verified")

# Memory gate. Measured on this project's 2 GB reference machine: loading the base CodeBERT (125 M
# params, fp32 = ~500 MB) plus the adapter plus the interpreter peaks around 900 MB RSS, and the
# kernel OOM-kills the process (exit 137) when anything else is resident -- reproducibly, three runs
# out of three. Rather than let the suite die mid-run, the file is opt-in and states the reason.
#   DEBUGMIND_ALLOW_HEAVY_ML_TESTS=1 python -m pytest tests/test_ml_inference.py
import os as _os_for_gate
if _os_for_gate.environ.get("DEBUGMIND_ALLOW_HEAVY_ML_TESTS") != "1":
    pytest.skip("needs ~900 MB free RAM to load CodeBERT; set DEBUGMIND_ALLOW_HEAVY_ML_TESTS=1 "
                "on a machine with that headroom (the ml-inference CI job does)",
                allow_module_level=True)
pytest.importorskip("transformers", reason="transformers not installed")

if not (ADAPTER / "adapter_model.safetensors").exists():
    pytest.skip("no trained CodeBERT adapter present; inference not verified", allow_module_level=True)

LABELS = {"syntax", "runtime", "logic", "security", "no_error"}


@pytest.fixture(scope="module")
def runtime():
    """Configure AI for this module and restore the environment afterwards.

    The teardown matters: this fixture sets process-wide env vars and the settings object is cached,
    so without cleanup a following test module (tests/test_ai_through_api.py) inherits a mutated
    Settings and fails with "DEBUG_AI_ENABLED did not reach the app" when the two files run in the
    same pytest process. That is a test-isolation bug, not a product bug.
    """
    import os
    from app.core.config import get_settings

    saved = {key: os.environ.get(key) for key in ("DEBUG_AI_ENABLED", "DEBUG_CODEBERT_CHECKPOINT")}
    get_settings.cache_clear()
    os.environ["DEBUG_AI_ENABLED"] = "true"
    os.environ["DEBUG_CODEBERT_CHECKPOINT"] = str(ADAPTER)
    get_settings.cache_clear()
    from app.services import ai_runtime

    yield ai_runtime.ModelRuntime()

    for key, value in saved.items():
        if value is None:
            os.environ.pop(key, None)
        else:
            os.environ[key] = value
    get_settings.cache_clear()


def test_checkpoint_is_a_lora_adapter_with_label_map():
    config = json.loads((ADAPTER / "adapter_config.json").read_text())
    assert config["base_model_name_or_path"] == "microsoft/codebert-base"
    assert config["r"] == 8
    labels = json.loads((ADAPTER / "label_map.json").read_text())
    assert set(labels.values()) == LABELS


def test_runtime_reports_the_adapter_it_loaded(runtime):
    status = runtime.status()
    assert status["enabled"] is True
    assert status["dependencies_installed"] is True
    assert status["models"]["codebert"]["state"] in {"configured_lazy", "load_error"}


def test_real_prediction_returns_a_valid_label_and_confidence(runtime):
    prediction = runtime.classify(["def f(a, b):\n    return a / b\n\nprint(f(1, 0))\n"])
    assert prediction is not None, "runtime refused to predict; check the checkpoint path"
    assert prediction[0]["label"] in LABELS
    assert 0.0 <= prediction[0]["confidence"] <= 1.0
    probabilities = prediction[0]["probabilities"]
    assert set(probabilities) == LABELS
    assert abs(sum(probabilities.values()) - 1.0) < 1e-4


def test_runtime_reports_loaded_checkpoint_kind(runtime):
    runtime.classify(["print(1)\n"])
    models = runtime.status()["models"]
    assert models["codebert"].get("checkpoint_kind", "").startswith("lora adapter on microsoft/codebert-base")


def test_ai_is_disabled_by_default_without_configuration():
    import os
    from app.core.config import Settings
    previous = os.environ.pop("DEBUG_AI_ENABLED", None)
    try:
        settings = Settings(_env_file=None)
        assert settings.ai_enabled is False
    finally:
        if previous is not None:
            os.environ["DEBUG_AI_ENABLED"] = previous
