"""FR-10: password reset, end to end, including the parts that are usually got wrong.

The four rules this pins:

1. the request endpoint does not reveal whether an address has an account;
2. only a hash of the token is stored, so a database dump cannot mint working links;
3. a token is single use and expires;
4. delivery is reported honestly -- with no SMTP host the link goes to the log and the response says
   `delivery: "not_configured"` instead of claiming an email was sent.
"""
from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient


@pytest.fixture()
def client():
    from app.core.security import reset_limiter
    from app.main import app

    reset_limiter()
    with TestClient(app) as test_client:
        yield test_client


def _register(client: TestClient, password: str = "StrongPass123") -> tuple[str, dict]:
    email = f"reset-{uuid.uuid4().hex[:10]}@example.com"
    body = client.post("/api/auth/register", json={"email": email, "password": password}).json()
    return email, body


def _issue(client: TestClient, email: str) -> str:
    """Mint a token the way the service does, so the test does not depend on the log."""
    from app.database.models import User
    from app.database.session import SessionLocal
    from app.services import password_reset

    with SessionLocal() as db:
        user = db.query(User).filter(User.email == email).one()
        token, _expiry = password_reset.issue_token(db, user)
        return token


# ------------------------------------------------------------------ requesting a reset
def test_an_unknown_address_gets_the_same_answer_as_a_known_one(client):
    """Otherwise this endpoint becomes a way to discover registered emails."""
    email, _ = _register(client)
    known = client.post("/api/auth/forgot-password", json={"email": email})
    unknown = client.post("/api/auth/forgot-password", json={"email": "nobody-here@example.com"})
    assert known.status_code == unknown.status_code == 200
    assert known.json()["message"] == unknown.json()["message"]
    assert "account" not in unknown.json()["message"].lower() or "if" in unknown.json()["message"].lower()


def test_delivery_is_reported_as_not_configured_when_there_is_no_smtp(client):
    email, _ = _register(client)
    body = client.post("/api/auth/forgot-password", json={"email": email}).json()
    assert body["delivery"] == "not_configured"
    assert body["note"] and "log" in body["note"].lower()


def test_the_status_endpoint_describes_the_reset_mechanism(client):
    status = client.get("/api/auth/status").json()
    assert status["password_reset"]["available"] is True
    assert status["password_reset"]["token_storage"].startswith("sha256")
    assert status["password_reset"]["token_ttl_minutes"] > 0


# ------------------------------------------------------------------ storing the token
def test_only_a_hash_of_the_token_is_stored(client):
    from app.database.models import PasswordResetToken
    from app.database.session import SessionLocal

    email, _ = _register(client)
    token = _issue(client, email)
    with SessionLocal() as db:
        rows = db.query(PasswordResetToken).all()
        stored = {row.token_hash for row in rows}
    assert token not in stored, "the plaintext token must never be a stored value"
    assert len(token) > 30


def test_issuing_a_second_token_invalidates_the_first(client):
    """Two live reset links for one account is a footgun; the newest must win."""
    from app.database.session import SessionLocal
    from app.services import password_reset

    email, _ = _register(client)
    first = _issue(client, email)
    second = _issue(client, email)
    with SessionLocal() as db:
        assert password_reset.redeem(db, first, "pbkdf2_sha256$1$aa$bb") is False
    assert client.post("/api/auth/reset-password",
                       json={"token": second, "password": "SecondPass99"}).status_code == 200


# ------------------------------------------------------------------ redeeming
def test_a_valid_token_changes_the_password(client):
    email, _ = _register(client)
    token = _issue(client, email)
    response = client.post("/api/auth/reset-password", json={"token": token, "password": "BrandNewPass1"})
    assert response.status_code == 200 and response.json()["password_reset"] is True
    assert client.post("/api/auth/login", json={"email": email, "password": "StrongPass123"}).status_code == 401
    assert client.post("/api/auth/login", json={"email": email, "password": "BrandNewPass1"}).status_code == 200


def test_a_token_cannot_be_used_twice(client):
    email, _ = _register(client)
    token = _issue(client, email)
    assert client.post("/api/auth/reset-password",
                       json={"token": token, "password": "FirstNewPass1"}).status_code == 200
    second = client.post("/api/auth/reset-password", json={"token": token, "password": "SecondNewPass2"})
    assert second.status_code == 400
    # and the second attempt must not have changed the password again
    assert client.post("/api/auth/login", json={"email": email, "password": "SecondNewPass2"}).status_code == 401
    assert client.post("/api/auth/login", json={"email": email, "password": "FirstNewPass1"}).status_code == 200


def test_an_expired_token_is_refused(client):
    from app.database.models import PasswordResetToken
    from app.database.session import SessionLocal

    email, _ = _register(client)
    token = _issue(client, email)
    from app.services.password_reset import hash_token

    with SessionLocal() as db:
        row = db.get(PasswordResetToken, hash_token(token))
        row.expires_at = datetime.now(timezone.utc) - timedelta(minutes=1)
        db.commit()
    response = client.post("/api/auth/reset-password", json={"token": token, "password": "TooLatePass1"})
    assert response.status_code == 400


def test_a_made_up_token_is_refused(client):
    response = client.post("/api/auth/reset-password",
                           json={"token": "x" * 43, "password": "DoesNotMatter1"})
    assert response.status_code == 400


def test_a_short_password_is_rejected_by_validation(client):
    email, _ = _register(client)
    token = _issue(client, email)
    response = client.post("/api/auth/reset-password", json={"token": token, "password": "short"})
    assert response.status_code == 422


# ------------------------------------------------------------------ the DB-backed mechanisms
def test_logout_writes_a_revocation_row_that_survives_a_new_client(client):
    """FR-7: a restart used to forget logouts. The row is the proof it no longer can."""
    from app.database.models import RevokedToken
    from app.database.session import SessionLocal

    email, body = _register(client)
    headers = {"Authorization": f"Bearer {body['access_token']}"}
    client.post("/api/auth/logout", headers=headers)

    # Simulate "another worker": a brand new client against the same database.
    from app.main import app

    with TestClient(app) as second_process:
        assert second_process.get("/api/auth/me", headers=headers).status_code == 401
    with SessionLocal() as db:
        assert db.query(RevokedToken).count() >= 1


def test_rate_limit_counters_are_shared_and_cleared_by_reset(client):
    """NFR-4: the limiter must not be a per-process counter."""
    from app.core import security
    from app.database.models import RateLimitBucket
    from app.database.session import SessionLocal

    allowed, _remaining, _retry = security._check_persistent("unit-test-key", limit=2, window=60)
    assert allowed is True
    with SessionLocal() as db:
        assert db.query(RateLimitBucket).filter(RateLimitBucket.key == "unit-test-key").count() >= 1
    security.reset_limiter()
    with SessionLocal() as db:
        assert db.query(RateLimitBucket).filter(RateLimitBucket.key == "unit-test-key").count() == 0
