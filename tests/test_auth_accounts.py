"""Account auth: registration, login, JWT verification, and logout.

These tests drive the real endpoints through ``TestClient`` against the project's database, then
call the endpoints again with the token they receive. Nothing is mocked: the assertions are about
what the API actually returns.
"""
from __future__ import annotations

import uuid

import pytest
from fastapi.testclient import TestClient

from app.api import auth as auth_module
from app.core import accounts
from app.core.security import reset_limiter


@pytest.fixture()
def client():
    from app.main import app

    auth_module.reset_auth_state()
    # The request budget is per-process and shared with every other test file; these tests make a
    # lot of calls on purpose, so they clear it before and after themselves instead of spending
    # another test's allowance.
    reset_limiter()
    with TestClient(app) as test_client:
        yield test_client
    auth_module.reset_auth_state()
    reset_limiter()


def fresh_email() -> str:
    return f"user-{uuid.uuid4().hex[:12]}@example.com"


def register(client, email=None, password="CorrectHorse42", name="Test Student"):
    payload = {"email": email or fresh_email(), "password": password, "display_name": name}
    response = client.post("/api/auth/register", json=payload)
    assert response.status_code == 201, response.text
    return payload, response.json()


# ------------------------------------------------------------------ hashing primitives
def test_password_hash_is_salted_and_verifiable():
    first = accounts.hash_password("CorrectHorse42")
    second = accounts.hash_password("CorrectHorse42")
    assert first != second, "two hashes of the same password must differ (random salt)"
    assert first.startswith("pbkdf2_sha256$310000$")
    assert accounts.verify_password("CorrectHorse42", first)
    assert not accounts.verify_password("correcthorse42", first)


def test_verify_password_survives_a_malformed_hash():
    for bad in ("", "garbage", "md5$1$a$b", "pbkdf2_sha256$notanint$aa$bb"):
        assert accounts.verify_password("anything", bad) is False


# ------------------------------------------------------------------ register
def test_register_returns_a_signed_token_and_the_account(client):
    payload, body = register(client, name="Areesha Akram")
    assert body["token_type"] == "bearer"
    assert body["expires_in"] == accounts.TOKEN_TTL_SECONDS
    assert body["user"]["email"] == payload["email"]
    assert body["user"]["display_name"] == "Areesha Akram"
    assert body["user"]["id"]
    claims = accounts.decode_token(body["access_token"])
    assert claims["sub"] == body["user"]["id"]
    assert claims["email"] == payload["email"]


def test_register_rejects_a_duplicate_email(client):
    payload, _ = register(client)
    again = client.post("/api/auth/register", json={**payload, "password": "AnotherPass1"})
    assert again.status_code == 409
    assert "already exists" in again.json()["detail"]


def test_register_rejects_a_short_password_and_a_bad_email(client):
    short = client.post("/api/auth/register",
                        json={"email": fresh_email(), "password": "short", "display_name": "x"})
    assert short.status_code == 422
    bad_email = client.post("/api/auth/register",
                            json={"email": "not-an-email", "password": "CorrectHorse42"})
    assert bad_email.status_code == 422


def test_register_normalizes_the_email_and_defaults_the_display_name(client):
    raw = f"  MiXeD-{uuid.uuid4().hex[:8]}@Example.COM  "
    body = client.post("/api/auth/register",
                       json={"email": raw, "password": "CorrectHorse42"}).json()
    assert body["user"]["email"] == raw.strip().lower()
    assert body["user"]["display_name"] == raw.strip().lower().split("@")[0]


# ------------------------------------------------------------------ login
def test_login_with_the_right_password_issues_a_new_token(client):
    payload, registered = register(client)
    response = client.post("/api/auth/login",
                           json={"email": payload["email"], "password": payload["password"]})
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["user"]["id"] == registered["user"]["id"]
    assert accounts.decode_token(body["access_token"])["sub"] == registered["user"]["id"]


def test_login_is_case_insensitive_on_the_email(client):
    payload, _ = register(client)
    response = client.post("/api/auth/login",
                           json={"email": payload["email"].upper(), "password": payload["password"]})
    assert response.status_code == 200


def test_login_with_a_wrong_password_is_401_and_says_nothing_useful(client):
    payload, _ = register(client)
    wrong = client.post("/api/auth/login",
                        json={"email": payload["email"], "password": "WrongPassword1"})
    unknown = client.post("/api/auth/login",
                          json={"email": fresh_email(), "password": "WrongPassword1"})
    assert wrong.status_code == 401 and unknown.status_code == 401
    # Identical wording: the endpoint must not confirm which addresses exist.
    assert wrong.json()["detail"] == unknown.json()["detail"] == "Email or password is incorrect."


# ------------------------------------------------------------------ token auth
def test_me_resolves_the_token_to_the_account(client):
    payload, body = register(client)
    response = client.get("/api/auth/me",
                          headers={"Authorization": f"Bearer {body['access_token']}"})
    assert response.status_code == 200, response.text
    assert response.json()["email"] == payload["email"]


def test_me_rejects_a_missing_tampered_and_foreign_token(client):
    payload, body = register(client)
    token = body["access_token"]
    header, claims, signature = token.split(".")

    assert client.get("/api/auth/me").status_code == 401
    tampered_claims = accounts._b64url(
        accounts._b64url_decode(claims).replace(b'"name"', b'"namf"'))
    tampered = client.get("/api/auth/me",
                          headers={"Authorization": f"Bearer {header}.{tampered_claims}.{signature}"})
    assert tampered.status_code == 401
    foreign = accounts.encode_hs256(accounts.decode_token(token), "some-other-secret")
    assert client.get("/api/auth/me",
                      headers={"Authorization": f"Bearer {foreign}"}).status_code == 401


def test_expired_token_is_rejected(client):
    payload, body = register(client)
    claims = accounts.decode_token(body["access_token"])
    expired = accounts.encode_hs256({**claims, "exp": 1000}, accounts.jwt_secret())
    response = client.get("/api/auth/me", headers={"Authorization": f"Bearer {expired}"})
    assert response.status_code == 401
    assert "expired" in response.json()["detail"].lower()


def test_alg_none_token_is_rejected(client):
    """A classic JWT attack: unsigned token with alg=none. Only HS256 is accepted."""
    import json

    header = accounts._b64url(json.dumps({"alg": "none", "typ": "JWT"}).encode())
    claims = accounts._b64url(json.dumps({"sub": "someone", "exp": 9999999999}).encode())
    response = client.get("/api/auth/me", headers={"Authorization": f"Bearer {header}.{claims}."})
    assert response.status_code == 401
    assert "algorithm" in response.json()["detail"].lower()


# ------------------------------------------------------------------ logout
def test_logout_invalidates_the_token(client):
    """FR-7: after logout the token is dead, and the revocation is persisted.

    The old assertion required the response to say "in memory" -- that was the limitation being
    documented. Logout is now stored in the database, so the honest assertion is the opposite one:
    the response must claim persistence, and the row must actually exist.
    """
    _, body = register(client)
    headers = {"Authorization": f"Bearer {body['access_token']}"}
    out = client.post("/api/auth/logout", headers=headers)
    assert out.status_code == 200
    assert out.json()["logged_out"] is True
    assert out.json()["revocation"] == "persisted"
    assert "in memory" not in out.json()["limitation"]
    assert client.get("/api/auth/me", headers=headers).status_code == 401


def test_the_logout_revocation_is_a_database_row(client):
    """A restart must not forget a logout, so the revocation cannot live in a process set."""
    from app.database.models import RevokedToken
    from app.database.session import SessionLocal

    _, body = register(client)
    token = body["access_token"]
    client.post("/api/auth/logout", headers={"Authorization": f"Bearer {token}"})
    jti = accounts.decode_token(token)["jti"]
    with SessionLocal() as db:
        row = db.get(RevokedToken, jti)
        assert row is not None, "logout must write a revocation row"
        assert row.expires_at is not None


def test_two_logins_in_the_same_second_get_different_tokens(client):
    """HS256 is deterministic; the jti claim is what keeps tokens distinct and revocable."""
    payload, registered = register(client)
    login = lambda: client.post("/api/auth/login", json={"email": payload["email"],
                                                         "password": payload["password"]}).json()
    first, second = login(), login()
    assert first["access_token"] != second["access_token"]
    assert registered["access_token"] != first["access_token"]
    client.post("/api/auth/logout", headers={"Authorization": f"Bearer {first['access_token']}"})
    assert client.get("/api/auth/me",
                      headers={"Authorization": f"Bearer {second['access_token']}"}).status_code == 200


def test_logout_still_allows_a_freshly_issued_token(client):
    payload, body = register(client)
    client.post("/api/auth/logout", headers={"Authorization": f"Bearer {body['access_token']}"})
    fresh = client.post("/api/auth/login",
                        json={"email": payload["email"], "password": payload["password"]}).json()
    response = client.get("/api/auth/me",
                          headers={"Authorization": f"Bearer {fresh['access_token']}"})
    assert response.status_code == 200


# ------------------------------------------------------------------ throttle + reporting
def test_repeated_failed_logins_are_throttled(client):
    payload, _ = register(client)
    auth_module.reset_auth_state()  # the registration above spent one attempt of the same window
    codes = [client.post("/api/auth/login",
                         json={"email": payload["email"], "password": "nope-nope-nope"}).status_code
             for _ in range(auth_module.LOGIN_ATTEMPT_LIMIT + 1)]
    assert codes[-1] == 429
    assert codes.count(401) == auth_module.LOGIN_ATTEMPT_LIMIT
    auth_module.reset_auth_state()


def test_status_reports_the_real_mechanism(client):
    body = client.get("/api/auth/status").json()
    assert body["account_auth"] is True
    assert body["jwt_algorithm"] == "HS256"
    assert "PBKDF2-HMAC-SHA256" in body["password_hashing"]
    assert body["limitations"], "limitations must be stated, not omitted"


def test_health_reports_the_account_mechanism(client):
    body = client.get("/api/health").json()
    assert body["accounts"]["jwt_algorithm"] == "HS256"
    assert body["accounts"]["secret"] in {"ephemeral", "configured"}


def test_users_table_gains_the_password_column_idempotently():
    from sqlalchemy import inspect

    from app.database.session import engine, ensure_user_columns

    ensure_user_columns()
    assert ensure_user_columns() == [], "a second migration run must be a no-op"
    columns = {column["name"] for column in inspect(engine).get_columns("users")}
    assert "password_hash" in columns
