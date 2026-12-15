"""Account endpoints: register, login, me, logout, and a truthful status report.

The rules that shape this file:

* authentication is **additive**. A request with no token still works exactly as before (the demo
  is usable anonymously) -- it simply is not attributed to an account;
* a *present but invalid* token is rejected, because silently ignoring it would hide expiry;
* login answers identically for "no such account" and "wrong password", so the endpoint does not
  confirm which addresses exist;
* failed attempts are throttled per window, in-process only (stated in the response), so a
  password cannot be brute-forced by hand at speed.
"""
from __future__ import annotations

import re
import secrets
import threading
import time
from collections import defaultdict, deque
from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException, Request, status
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core import accounts
from app.core.config import get_settings
from app.database.models import RevokedToken, User
from app.services import password_reset
from app.database.session import get_db

router = APIRouter(prefix="/api/auth", tags=["auth"])

LOGIN_ATTEMPT_LIMIT = 5
LOGIN_WINDOW_SECONDS = 300

EMAIL_PATTERN = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
MIN_PASSWORD_LENGTH = 8

# In-process only: the same honest limitation as the API rate limiter.
_failed_attempts: dict[str, deque[float]] = defaultdict(deque)
_revoked_tokens: set[str] = set()
_lock = threading.Lock()


def is_revoked(db: Session, jti: str | None) -> bool:
    """Is this token's `jti` on the revocation list?

    Looked up in the database so a restart and a second worker both see it. Expired rows are removed
    on the way past: a token whose `exp` has passed cannot be replayed, so keeping its row forever
    would only grow the table.
    """
    if not jti:
        return False
    row = db.get(RevokedToken, jti)
    if row is None:
        return False
    now = datetime.now(timezone.utc)
    if row.expires_at and row.expires_at.replace(tzinfo=row.expires_at.tzinfo or timezone.utc) < now:
        db.delete(row)
        db.commit()
        return False
    return True


def reset_auth_state() -> None:
    """Clear throttling and revocations. Used by tests and after a configuration change."""
    with _lock:
        _failed_attempts.clear()
        _revoked_tokens.clear()


class ForgotPasswordRequest(BaseModel):
    email: str = Field(min_length=3, max_length=320)


class ResetPasswordRequest(BaseModel):
    token: str = Field(min_length=16, max_length=256)
    password: str = Field(min_length=MIN_PASSWORD_LENGTH, max_length=256)


class RegisterRequest(BaseModel):
    email: str = Field(min_length=3, max_length=320)
    password: str = Field(min_length=MIN_PASSWORD_LENGTH, max_length=200)
    display_name: str | None = Field(default=None, max_length=120)


class LoginRequest(BaseModel):
    email: str = Field(min_length=3, max_length=320)
    password: str = Field(min_length=1, max_length=200)


def _public(user: User) -> dict:
    return {"id": user.id, "email": user.email, "display_name": user.display_name,
            "created_at": user.created_at.isoformat() if user.created_at else None}


def _session_payload(user: User) -> dict:
    token, claims = accounts.issue_token(user.id, user.email, user.display_name)
    return {"access_token": token, "token_type": "bearer",
            "expires_in": accounts.TOKEN_TTL_SECONDS,
            "issued_at": claims["iat"], "user": _public(user)}


def _normalize(email: str) -> str:
    return (email or "").strip().lower()


def _too_many_failures(key: str) -> bool:
    now = time.monotonic()
    with _lock:
        bucket = _failed_attempts[key]
        while bucket and now - bucket[0] > LOGIN_WINDOW_SECONDS:
            bucket.popleft()
        return len(bucket) >= LOGIN_ATTEMPT_LIMIT


def _record_failure(key: str) -> None:
    with _lock:
        _failed_attempts[key].append(time.monotonic())


def current_account(request: Request, db: Session) -> User | None:
    """Resolve an optional bearer token to an account.

    Returns None when no token was sent (anonymous use is allowed). Raises 401 when a token *was*
    sent but is invalid, expired or revoked -- never silently pretends the caller is anonymous.
    """
    header = request.headers.get("authorization", "")
    if not header.lower().startswith("bearer "):
        return None
    token = header[7:].strip()
    if not token:
        return None
    try:
        claims = accounts.decode_token(token)
    except accounts.TokenError as exc:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, str(exc),
                            headers={"WWW-Authenticate": "Bearer"})
    if is_revoked(db, claims.get("jti")):
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "This token was logged out.",
                            headers={"WWW-Authenticate": "Bearer"})
    user = db.get(User, claims.get("sub"))
    if user is None:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Token does not refer to an account.",
                            headers={"WWW-Authenticate": "Bearer"})
    return user


def optional_account(request: Request, db: Session) -> User | None:
    """Same as :func:`current_account` but a malformed token is treated as anonymous.

    Used by endpoints that must keep working for everybody (analysis, uploads): a stale token in a
    browser tab must not block a student from analysing code.
    """
    try:
        return current_account(request, db)
    except HTTPException:
        return None


@router.post("/register", status_code=201)
def register(payload: RegisterRequest, db: Session = Depends(get_db)):
    email = _normalize(payload.email)
    if not EMAIL_PATTERN.match(email):
        raise HTTPException(422, "Enter a valid email address.")
    if len(payload.password) < MIN_PASSWORD_LENGTH:
        raise HTTPException(422, f"Password must be at least {MIN_PASSWORD_LENGTH} characters.")
    existing = db.scalar(select(User).where(User.email == email))
    if existing is not None:
        raise HTTPException(409, "An account with this email already exists.")
    display_name = (payload.display_name or "").strip() or email.split("@")[0]
    user = User(email=email, display_name=display_name[:120],
                password_hash=accounts.hash_password(payload.password))
    db.add(user)
    db.commit()
    db.refresh(user)
    return _session_payload(user)


@router.post("/login")
def login(payload: LoginRequest, request: Request, db: Session = Depends(get_db)):
    email = _normalize(payload.email)
    client = request.client.host if request.client else "unknown"
    key = f"{client}:{email}"
    if _too_many_failures(key):
        raise HTTPException(status.HTTP_429_TOO_MANY_REQUESTS,
                            "Too many failed sign-in attempts. Wait a few minutes and try again.")
    user = db.scalar(select(User).where(User.email == email))
    # One code path, one message: the response must not reveal whether the address exists.
    if user is None or not accounts.verify_password(payload.password, user.password_hash or ""):
        _record_failure(key)
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Email or password is incorrect.")
    with _lock:
        _failed_attempts.pop(key, None)
    return _session_payload(user)


@router.get("/me")
def me(request: Request, db: Session = Depends(get_db)):
    user = current_account(request, db)
    if user is None:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Sign in to read your account.",
                            headers={"WWW-Authenticate": "Bearer"})
    return _public(user)


@router.post("/logout")
def logout(request: Request, db: Session = Depends(get_db)):
    user = current_account(request, db)
    if user is None:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "No token was presented to log out.",
                            headers={"WWW-Authenticate": "Bearer"})
    claims = accounts.decode_token(request.headers["authorization"][7:].strip())
    jti = claims.get("jti")
    expires_at = datetime.fromtimestamp(int(claims.get("exp", 0)), tz=timezone.utc)
    if jti and db.get(RevokedToken, jti) is None:
        db.add(RevokedToken(jti=jti, account_id=user.id, expires_at=expires_at))
        db.commit()
    return {"logged_out": True, "user_id": user.id,
            "revocation": "persisted",
            "expires_at": expires_at.isoformat(),
            "limitation": "The revocation is stored in the database, so it survives a restart and "
                          "is seen by every worker. It lives until the token's own expiry."}


def _trusted_frontend_origin(request: Request) -> str | None:
    """Allow request Origin as reset-link base only if it matches configured CORS origins."""
    origin = (request.headers.get("origin") or "").strip().rstrip("/")
    if not origin:
        return None
    settings = get_settings()
    allowed = [o.strip().rstrip("/") for o in settings.cors_origins.split(",") if o.strip()]
    if origin in allowed:
        return origin
    regex = (settings.cors_origin_regex or "").strip()
    if regex:
        if re.fullmatch(regex, origin):
            return origin
    return None


@router.post("/forgot-password")
def forgot_password(payload: ForgotPasswordRequest, request: Request, db: Session = Depends(get_db)):
    """Start a password reset.

    The response is identical whether or not the address exists -- the same reasoning as the
    identical 401 on login: this endpoint must not confirm which accounts exist. The one difference
    is `delivery`, which describes this deployment's email setup, not the account.
    """
    email = payload.email.strip().lower()
    user = db.scalar(select(User).where(User.email == email))
    delivery = "not_configured" if not password_reset.mail_configured() else "emailed"
    trusted_origin = _trusted_frontend_origin(request)
    if user is not None:
        token, expires_at = password_reset.issue_token(db, user)
        delivery = password_reset.deliver(user, token, expires_at, base_url_override=trusted_origin)
    else:
        # Same latency shape as the real path: hashing a throwaway token costs the same order of time.
        password_reset.hash_token(secrets.token_urlsafe(32))
    note = None
    if delivery == "not_configured":
        note = ("No mail transport is configured on this deployment: the link was written to the "
                "server log instead of being emailed.")
    elif delivery.startswith("failed:"):
        note = f"Mail delivery failed ({delivery}). Check backend mail provider configuration."
    return {
        "requested": True,
        "message": "If that address has an account, a reset link has been sent.",
        "delivery": delivery,
        "expires_in_minutes": get_settings().password_reset_ttl_minutes,
        "note": note,
    }


@router.post("/reset-password")
def reset_password(payload: ResetPasswordRequest, db: Session = Depends(get_db)):
    """Redeem a reset token. Single use, and the token is checked against its stored hash."""
    ok = password_reset.redeem(db, payload.token, accounts.hash_password(payload.password))
    if not ok:
        raise HTTPException(status.HTTP_400_BAD_REQUEST,
                            "This reset link is invalid, already used, or expired. Request a new one.")
    return {"password_reset": True,
            "note": "Every existing token for this account stays valid until it expires; log out on "
                    "other devices if the password was changed for that reason."}


@router.get("/status")
def auth_status_detail():
    return {
        "account_auth": True,
        "jwt_algorithm": accounts.JWT_ALGORITHM,
        "token_ttl_seconds": accounts.TOKEN_TTL_SECONDS,
        "secret": accounts.secret_source(),
        "password_hashing": f"PBKDF2-HMAC-SHA256, {accounts.PASSWORD_ITERATIONS} iterations, "
                            "16-byte random salt per password",
        "login_throttle": f"{LOGIN_ATTEMPT_LIMIT} failed attempts per {LOGIN_WINDOW_SECONDS}s per "
                          "client and email",
        "anonymous_use_allowed": True,
        "password_reset": password_reset.status(),
        "limitations": [
            "Logout writes a revocation row, so it survives a restart and spans workers; the row is pruned once the token expires.",
            "The login throttle is per process; the general API rate limiter is database-backed.",
            "Password reset works: a single-use token is issued, its SHA-256 is stored, and delivery is email when SMTP is configured (otherwise the link goes to the log and the response says delivery: not_configured). There is no email verification or refresh token.",
            "Accounts identify a student's own history; they are not a multi-tenant security "
            "boundary for the whole API.",
        ],
    }
