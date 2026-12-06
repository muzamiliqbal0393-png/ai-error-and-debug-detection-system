import os
import tempfile
import uuid
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "backend"))

# Every pytest process gets its own database file. A shared fixed path broke twice:
#
#  1. the session client fixture used to unlink it lazily, so a module that built its own
#     TestClient first pulled the file out from under SQLAlchemy's pooled connections and every
#     later write failed with "attempt to write a readonly database";
#  2. even after moving the unlink to sessionstart, a *nested* pytest run (tests that shell out to
#     `scripts/verify_requirements.py`, which itself runs pytest for named tests) inherited the same
#     path and wiped the parent's database mid-suite -- 14 unrelated tests failed.
#
# A per-process filename fixes both without any test needing to know about it.
_DB_PATH = Path(tempfile.gettempdir()) / f"debugmind-pytest-{os.getpid()}-{uuid.uuid4().hex[:8]}.db"
os.environ["DEBUG_DATABASE_URL"] = f"sqlite:///{_DB_PATH}"
os.environ["DEBUG_AI_ENABLED"] = "false"
os.environ["DEBUG_PYLINT_COMMAND"] = ""

import pytest
from fastapi.testclient import TestClient
from app.main import app


def pytest_sessionstart(session):  # noqa: ARG001 - pytest hook signature
    """Start from an empty database, before any fixture or import touches the engine."""
    _DB_PATH.unlink(missing_ok=True)


@pytest.fixture(scope="session")
def client():
    with TestClient(app) as test_client:
        yield test_client


def pytest_sessionfinish(session, exitstatus):  # noqa: ARG001 - pytest hook signature
    try:
        from app.database.session import engine
        engine.dispose()
    except Exception:
        pass
    try:
        _DB_PATH.unlink(missing_ok=True)
    except OSError:
        pass
