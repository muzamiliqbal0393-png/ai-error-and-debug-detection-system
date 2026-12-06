"""Authentication, role enforcement and rate limiting.

Each test restores the environment it changed so the rest of the suite keeps running with the
default (auth disabled) configuration that the academic demo uses.
"""
import os

import pytest
from fastapi.testclient import TestClient

from app.core import security
from app.core.config import get_settings


@pytest.fixture()
def auth_enabled(monkeypatch):
    monkeypatch.setenv("DEBUG_AUTH_ENABLED", "true")
    monkeypatch.setenv("DEBUG_API_TOKENS", "admin-token-123:admin,review-token-456:reviewer,view-token-789:viewer")
    get_settings.cache_clear()
    security.reset_limiter()
    yield
    get_settings.cache_clear()
    security.reset_limiter()


@pytest.fixture()
def client_auth():
    from app.main import app
    return TestClient(app)


def test_health_reports_security_state(client):
    body = client.get("/api/health").json()
    assert "security" in body
    security_block = body["security"]
    assert security_block["authentication_enabled"] is False  # default demo mode, stated openly
    assert "limitation" in security_block


def test_auth_disabled_allows_anonymous_use(client):
    assert client.get("/api/models").status_code == 200


def test_missing_token_is_rejected_when_enabled(auth_enabled, client_auth):
    response = client_auth.get("/api/models")
    assert response.status_code == 401
    assert "bearer" in response.text.lower()


def test_invalid_token_is_rejected(auth_enabled, client_auth):
    response = client_auth.get("/api/models", headers={"Authorization": "Bearer wrong-token"})
    assert response.status_code == 401


def test_valid_token_is_accepted(auth_enabled, client_auth):
    response = client_auth.get("/api/models", headers={"Authorization": "Bearer view-token-789"})
    assert response.status_code == 200


def test_viewer_cannot_start_training(auth_enabled, client_auth):
    response = client_auth.post("/api/train", json={"model": "codebert", "dataset": "quixbugs"},
                                headers={"Authorization": "Bearer view-token-789"})
    assert response.status_code == 403
    assert "admin" in response.text


def test_reviewer_can_review_but_not_train(auth_enabled, client_auth):
    review = client_auth.post("/api/feedback/999999/review", json={"decision": "approve"},
                              headers={"Authorization": "Bearer review-token-456"})
    assert review.status_code == 404  # authenticated and authorised, record simply absent
    train = client_auth.post("/api/train", json={"model": "codebert", "dataset": "quixbugs"},
                             headers={"Authorization": "Bearer review-token-456"})
    assert train.status_code == 403


def test_admin_passes_the_training_role_check(auth_enabled, client_auth):
    response = client_auth.post("/api/train", json={"model": "codebert", "dataset": "quixbugs"},
                                headers={"Authorization": "Bearer admin-token-123"})
    # serverless mode returns 503 and a local run would accept the job; either way the role passed
    assert response.status_code in {202, 409, 422, 503}
    assert response.status_code != 403


def test_rate_limiter_counts_and_blocks(monkeypatch):
    limiter = security.RateLimiter(limit=3, window_seconds=60)
    assert limiter.check("a")[0] is True
    assert limiter.check("a")[0] is True
    assert limiter.check("a")[0] is True
    allowed, remaining, retry_after = limiter.check("a")
    assert allowed is False and remaining == 0 and retry_after > 0
    # a different key is unaffected
    assert limiter.check("b")[0] is True


def test_rate_limiter_window_expires(monkeypatch):
    limiter = security.RateLimiter(limit=1, window_seconds=1)
    assert limiter.check("k")[0] is True
    assert limiter.check("k")[0] is False
    import time
    time.sleep(1.05)
    assert limiter.check("k")[0] is True


def test_rate_limit_returns_429_when_budget_is_exhausted(monkeypatch):
    monkeypatch.setenv("DEBUG_RATE_LIMIT_REQUESTS", "2")
    monkeypatch.setenv("DEBUG_RATE_LIMIT_WINDOW_SECONDS", "60")
    get_settings.cache_clear()
    security.reset_limiter()
    from app.main import app
    try:
        with TestClient(app) as client:
            first = client.get("/api/models")
            second = client.get("/api/models")
            third = client.get("/api/models")
        assert first.status_code == 200 and second.status_code == 200
        assert third.status_code == 429
        assert "retry-after" in {key.lower() for key in third.headers}
    finally:
        get_settings.cache_clear()
        security.reset_limiter()


def test_tokens_are_never_exposed(monkeypatch):
    monkeypatch.setenv("DEBUG_AUTH_ENABLED", "true")
    monkeypatch.setenv("DEBUG_API_TOKENS", "super-secret-token:admin")
    get_settings.cache_clear()
    try:
        from app.main import app
        with TestClient(app) as client:
            body = client.get("/api/health").text
        assert "super-secret-token" not in body
        assert "configured_tokens" in body
    finally:
        get_settings.cache_clear()
