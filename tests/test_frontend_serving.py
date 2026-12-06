"""Single-URL mode: one process serves the built UI and the API on the same origin.

This suite exists because the feature's whole value is that a user opens one URL and gets the
product. A regression here is invisible to the API tests -- they would stay green while the app
became unusable -- so the behaviour is pinned explicitly.
"""
import re
from pathlib import Path

from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.main import mount_frontend

ROOT = Path(__file__).resolve().parents[1]


def _built_frontend(tmp_path: Path) -> Path:
    root = tmp_path / "dist"
    (root / "assets").mkdir(parents=True)
    (root / "index.html").write_text("<!doctype html><title>DebugMind</title><div id=root></div>")
    (root / "assets" / "app.js").write_text("console.log('bundle')")
    (root / "favicon.svg").write_text("<svg/>")
    return root


def _app_with(directory) -> FastAPI:
    app = FastAPI()

    @app.get("/api/health")
    def health():
        return {"status": "ok"}

    status = mount_frontend(app, str(directory))
    app.state.frontend_status = status
    return app


def test_root_serves_the_built_index(tmp_path):
    root = _built_frontend(tmp_path)
    client = TestClient(_app_with(root))
    response = client.get("/")
    assert response.status_code == 200
    assert "DebugMind" in response.text


def test_api_routes_are_not_swallowed_by_the_catch_all(tmp_path):
    """The catch-all is registered last; if that ever changes, /api/health would return HTML."""
    root = _built_frontend(tmp_path)
    client = TestClient(_app_with(root))
    response = client.get("/api/health")
    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


def test_assets_are_served_from_the_static_mount(tmp_path):
    root = _built_frontend(tmp_path)
    client = TestClient(_app_with(root))
    assert client.get("/assets/app.js").status_code == 200
    assert "bundle" in client.get("/assets/app.js").text


def test_real_files_win_over_the_spa_fallback(tmp_path):
    root = _built_frontend(tmp_path)
    client = TestClient(_app_with(root))
    response = client.get("/favicon.svg")
    assert response.status_code == 200
    assert "<svg" in response.text


def test_client_side_route_falls_back_to_index(tmp_path):
    """A refresh on /settings/deep must not 404 -- the browser has no server route for it."""
    root = _built_frontend(tmp_path)
    client = TestClient(_app_with(root))
    response = client.get("/settings/deep")
    assert response.status_code == 200
    assert "DebugMind" in response.text


def test_missing_build_is_reported_not_silently_served(tmp_path):
    missing = mount_frontend(FastAPI(), str(tmp_path / "nowhere"))
    assert missing.startswith("not_found:")


def test_disabled_when_no_directory_is_configured():
    assert mount_frontend(FastAPI(), "") == "disabled"


def test_health_reports_the_frontend_status(client):
    """A deployment serving no UI should say so, rather than look identical to a broken one."""
    body = client.get("/api/health").json()
    assert "frontend" in body
    assert body["frontend"] == "disabled"


def test_path_traversal_cannot_escape_the_frontend_root(tmp_path):
    """candidate.is_file() alone would serve /../../etc/passwd; the parent check must hold."""
    root = _built_frontend(tmp_path)
    secret = tmp_path / "secret.txt"
    secret.write_text("do not serve this")
    client = TestClient(_app_with(root))
    response = client.get("/%2e%2e/secret.txt")
    assert "do not serve this" not in response.text


def test_the_launcher_exports_the_env_var_the_settings_class_actually_reads():
    """`run_local.sh` once exported DEBUG_FRONTEND_DIR while Settings reads
    DEBUG_FRONTEND_DIST_DIR (env_prefix="DEBUG_" + field `frontend_dist_dir`). The variable was
    silently ignored, so the one-command launcher built the UI and then served API-only: GET /
    returned 404. This test pins the two names together.
    """
    from app.core.config import Settings

    script = (ROOT / "scripts" / "run_local.sh").read_text()
    exported = re.findall(r"export\s+(DEBUG_[A-Z_]*FRONTEND[A-Z_]*)", script)
    assert exported, "run_local.sh no longer exports a frontend path; update this test"

    # Verify against the real settings object rather than a hard-coded string.
    for name in exported:
        field = name.removeprefix("DEBUG_").lower()
        assert field in Settings.model_fields, (
            f"run_local.sh exports {name}, but Settings has no field `{field}`; "
            f"the variable would be silently ignored")


def test_the_launcher_turns_ai_on_when_the_checkpoints_are_present():
    """Running `scripts/run_local.sh` and then showing a judge "models: disabled" was a real
    failure: the adapters were on disk the whole time, but the launcher never exported
    DEBUG_AI_ENABLED or the checkpoint paths. This pins the behaviour.

    The check is deliberately against the real filesystem: if the shipped checkpoint names ever
    change, this fails instead of silently shipping a demo with the models switched off.
    """
    script = (ROOT / "scripts" / "run_local.sh").read_text()

    assert "DEBUG_AI_ENABLED=true" in script, "the launcher no longer enables the models"
    # Every checkpoint path the launcher advertises must exist in this tree.
    advertised = re.findall(r'ml/checkpoints/[A-Za-z0-9._-]+/adapter', script)
    assert advertised, "the launcher advertises no checkpoint paths"
    missing = [path for path in advertised if not (ROOT / path / "adapter_model.safetensors").is_file()]
    assert not missing, f"the launcher would enable a checkpoint that is not on disk: {missing}"


def test_the_launcher_allows_opting_out_of_the_models():
    """A host too small for a transformer must be able to say so, explicitly."""
    script = (ROOT / "scripts" / "run_local.sh").read_text()
    assert 'DEBUG_AI_ENABLED:-auto' in script or 'DEBUG_AI_ENABLED=false' in script
