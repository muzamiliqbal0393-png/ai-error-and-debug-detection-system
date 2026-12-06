"""Deployment configs must point at checkpoints that actually exist.

Found while auditing the deployment config: `backend/Dockerfile.ml` set

    DEBUG_CODEBERT_CHECKPOINT=/app/ml/checkpoints/codebert-v7/adapter
    DEBUG_CODET5_CHECKPOINT=/app/ml/checkpoints/codet5-v7/adapter

and neither directory has an adapter. A workspace rollback deleted the v7 weights and left only a
`training_history.json` behind. The failure mode is nasty because it is silent: the image builds,
the container starts, `/api/health` returns 200, and the API quietly reports `models.enabled=false`
and serves the deterministic engine. Nothing errors -- the AI just is not there, and every screenshot
looks like the model was never integrated.

This test reads the shipped deployment files and asserts that every `DEBUG_*_CHECKPOINT` they set
points at a directory containing real adapter weights. It is a static check on purpose: Docker is not
installed in CI, so the alternative would be no check at all.
"""
from __future__ import annotations

import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
DEPLOYMENT_FILES = [
    ROOT / "backend" / "Dockerfile.ml",
    ROOT / "backend" / "Dockerfile",
    ROOT / "Dockerfile",
    ROOT / "docker-compose.yml",
    ROOT / ".github" / "workflows" / "ci.yml",
    ROOT / "vercel.json",
]

# (env var as the deployment files write it, attribute on Settings)
CHECKPOINT_KEYS = (
    ("DEBUG_CODEBERT_CHECKPOINT", "codebert_checkpoint"),
    ("DEBUG_CODET5_CHECKPOINT", "codet5_checkpoint"),
    ("DEBUG_STARCODER_MODEL", "starcoder_model"),
)

_WEIGHT_SUFFIXES = (".safetensors", ".bin", ".pt", ".ckpt")


def _deployment_texts() -> list[tuple[Path, str]]:
    return [(path, path.read_text(encoding="utf-8")) for path in DEPLOYMENT_FILES if path.exists()]


def _checkpoint_refs(text: str) -> list[str]:
    """Every value assigned to a checkpoint key, in any of the syntaxes these files use."""
    refs = []
    for key, _ in CHECKPOINT_KEYS:
        # VAR=value (Dockerfile ENV / compose environment) and "VAR": "value" (vercel.json)
        refs += re.findall(rf"{key}[=:]\s*[\"']?([^\"'\s\\]+)", text)
    return refs


def test_every_configured_checkpoint_directory_exists_and_has_weights():
    """A path in a deployment file must resolve to a directory with adapter weights inside."""
    broken = []
    checked = 0
    for path, text in _deployment_texts():
        for ref in _checkpoint_refs(text):
            # Container-internal absolute paths (/app/...) are resolved relative to the repo root.
            relative = re.sub(r"^/app/", "", ref)
            if not relative.startswith("ml/"):
                continue  # a Hugging Face id like Qwen/... is not a local path
            checked += 1
            target = ROOT / relative
            if not target.is_dir():
                broken.append(f"{path.name}: {ref} -> directory does not exist")
                continue
            weights = [f for f in target.rglob("*") if f.suffix in _WEIGHT_SUFFIXES]
            if not weights:
                broken.append(f"{path.name}: {ref} -> no adapter weights ({', '.join(sorted(p.name for p in target.iterdir()))})")
    assert checked, "no local checkpoint paths were configured anywhere -- did the deployment files change?"
    assert not broken, "deployment files point at checkpoints that cannot load:\n" + "\n".join(broken)


def test_the_v7_rollback_is_documented_where_it_matters():
    """The rollback is a real event; if the files are still referenced, the reason must be written down.

    Guards against someone "fixing" the test above by deleting the note while leaving a stale path.
    """
    dockerfile = (ROOT / "backend" / "Dockerfile.ml").read_text(encoding="utf-8")
    if "v7" in dockerfile:
        assert "rollback" in dockerfile.lower(), (
            "backend/Dockerfile.ml references a v7 checkpoint; the rollback that removed it must be "
            "explained in the file, not just in a changelog")
    # The delivery report is the canonical statement that those weights are gone.
    report = ROOT / "documentation" / "PHASE3_FINAL_DELIVERY_REPORT.md"
    assert report.exists(), "the rollback report is missing, so the missing weights are unexplained"
    text = report.read_text(encoding="utf-8").lower()
    assert "rollback" in text and "maujood nahi" in text, (
        "the delivery report no longer states that the v7 artifacts are absent from disk")


@pytest.mark.parametrize("env_var,attribute", CHECKPOINT_KEYS)
def test_checkpoint_keys_have_a_safe_default(env_var: str, attribute: str):
    """Unset must mean "use the deterministic engine", never "crash on import"."""
    from app.core.config import Settings

    field = Settings.model_fields.get(attribute)
    assert field is not None, f"{env_var} has no Settings field ({attribute})"
    # A local checkpoint must default to empty; a hub model id may default to a string.
    assert field.default == "" or field.default is None, (
        f"{env_var} default should be empty (no checkpoint), got {field.default!r}")
    settings = Settings()
    assert getattr(settings, attribute) in ("", None), (
        f"{env_var} resolved to {getattr(settings, attribute)!r}; unset must mean no checkpoint")


def test_heavy_ml_tests_are_gated_and_explain_why():
    """A skip must carry its reason, and the CI job that clears the gate must still exist.

    The ML test files skip without ~900 MB of headroom. If someone removes the gate the suite starts
    dying with exit 137 on small machines; if someone removes the CI job the tests stop running
    anywhere. Both are silent failures, so both are pinned here.
    """
    for name in ("test_ml_inference.py", "test_ai_through_api.py"):
        text = (ROOT / "tests" / name).read_text(encoding="utf-8")
        assert "DEBUGMIND_ALLOW_HEAVY_ML_TESTS" in text, f"{name} lost its memory gate"
        assert "allow_module_level=True" in text, f"{name} must skip at module level, not mid-run"
        assert "900 MB" in text or "1 GB" in text, f"{name} must state the memory it needs"

    ci = (ROOT / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")
    assert "ml-inference" in ci, "the CI job that actually runs the ML tests is gone"
    assert "DEBUGMIND_ALLOW_HEAVY_ML_TESTS" in ci, "the ml-inference job no longer clears the gate"
    assert "verify_checkpoints.py" in ci, "the job no longer regenerates the checkpoint artifact"


def test_the_acceptance_gate_runs_the_app_lifespan():
    """`TestClient(app)` without a context manager skips startup, so the schema is never created.

    This bit hard: on a developer machine `backend/debugmind.db` already existed from earlier runs, so
    scripts/qa_end_to_end.py passed 25/25. On a clean checkout the same script died with
    "no such table: users" -- the gate was green only because of a leftover file. Pin the fix.
    """
    script = (ROOT / "scripts" / "qa_end_to_end.py").read_text(encoding="utf-8")
    assert "c.__enter__()" in script or "with TestClient(app)" in script, (
        "qa_end_to_end.py constructs TestClient without entering its lifespan, so init_db() never "
        "runs and the gate only passes on a machine with a leftover database")
