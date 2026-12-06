"""FR-11: an account sees its own analyses and nobody else's.

Before this rule, `GET /api/history` returned the whole table. `DELETE` already enforced ownership,
which made the gap easy to miss: the dangerous half was the *read*. A signed-in user could list every
analysis anyone had ever submitted, including source code they never wrote.

The rule now: a signed-in account sees only rows whose `owner_id` is its own. Anonymous analyses
(`owner_id IS NULL`) are not attributed to anyone, so they are not listed to a signed-in user either —
there is no way to prove they were theirs. Anonymous callers keep the old whole-table view, because
that is the only scope they can meaningfully have and the API is usable without an account by design.
"""
from __future__ import annotations

import uuid

import pytest
from fastapi.testclient import TestClient

BUGGY = "def ratio(a):\n    return a / 0\n"


@pytest.fixture()
def client():
    from app.core.security import reset_limiter
    from app.main import app

    reset_limiter()
    with TestClient(app) as test_client:
        yield test_client


def _account(client: TestClient) -> dict[str, str]:
    email = f"own-{uuid.uuid4().hex[:10]}@example.com"
    token = client.post("/api/auth/register",
                        json={"email": email, "password": "StrongPass123"}).json()["access_token"]
    return {"Authorization": f"Bearer {token}"}


def _analyse(client: TestClient, headers: dict | None, filename: str) -> str:
    response = client.post("/api/analyze",
                           json={"code": BUGGY, "language": "python", "filename": filename},
                           headers=headers or {})
    assert response.status_code == 201, response.text
    return response.json()["id"]


def test_history_lists_only_the_callers_analyses(client):
    alice, bob = _account(client), _account(client)
    _analyse(client, alice, "alice-1.py")
    _analyse(client, alice, "alice-2.py")
    _analyse(client, bob, "bob-1.py")

    alice_items = client.get("/api/history", headers=alice).json()["items"]
    bob_items = client.get("/api/history", headers=bob).json()["items"]

    assert sorted(item["filename"] for item in alice_items) == ["alice-1.py", "alice-2.py"]
    assert [item["filename"] for item in bob_items] == ["bob-1.py"]


def test_the_response_says_which_scope_it_used(client):
    """A caller must be able to tell an account-scoped list from the anonymous one."""
    alice = _account(client)
    _analyse(client, alice, "scoped.py")
    assert client.get("/api/history", headers=alice).json()["scope"] == "account"
    assert client.get("/api/history").json()["scope"] == "anonymous"


def test_an_anonymous_analysis_is_not_listed_to_a_signed_in_account(client):
    """Anonymous rows cannot be attributed, so they must not appear in a personal history."""
    _analyse(client, None, "anonymous.py")
    alice = _account(client)
    _analyse(client, alice, "mine.py")
    filenames = [item["filename"] for item in client.get("/api/history", headers=alice).json()["items"]]
    assert "mine.py" in filenames
    assert "anonymous.py" not in filenames


def test_one_account_cannot_read_another_accounts_analysis_by_id(client):
    alice, bob = _account(client), _account(client)
    analysis_id = _analyse(client, alice, "private.py")
    assert client.get(f"/api/history/{analysis_id}", headers=bob).status_code == 403
    assert client.get(f"/api/history/{analysis_id}", headers=alice).status_code == 200


def test_csv_export_is_scoped_the_same_way(client):
    alice, bob = _account(client), _account(client)
    _analyse(client, alice, "alice-export.py")
    _analyse(client, bob, "bob-export.py")
    exported = client.get("/api/history/export.csv", headers=alice).text
    assert "alice-export.py" in exported
    assert "bob-export.py" not in exported


def test_dashboard_totals_are_per_account(client):
    """The dashboard must add up to the rows that same user can list."""
    alice, bob = _account(client), _account(client)
    _analyse(client, alice, "a1.py")
    _analyse(client, alice, "a2.py")
    _analyse(client, bob, "b1.py")
    alice_totals = client.get("/api/dashboard/summary", headers=alice).json()["totals"]
    bob_totals = client.get("/api/dashboard/summary", headers=bob).json()["totals"]
    assert alice_totals["analyses"] == 2
    assert bob_totals["analyses"] == 1
    assert alice_totals["bugs"] == 2


def test_a_garbage_token_does_not_widen_the_scope(client):
    """A broken token must not silently fall back to the anonymous whole-table view."""
    alice = _account(client)
    _analyse(client, alice, "kept-private.py")
    response = client.get("/api/history", headers={"Authorization": "Bearer obviously.not.valid"})
    # Either the token is rejected (401) or the caller is treated as anonymous; it must never
    # return the signed-in account's rows.
    if response.status_code == 200:
        filenames = [item["filename"] for item in response.json()["items"]]
        assert "kept-private.py" not in filenames
    else:
        assert response.status_code == 401
