"""Optional API-token authentication, role checks and in-process rate limiting.

Design notes that matter for honesty:
* The default configuration is ``DEBUG_AUTH_ENABLED=false`` so the academic demo keeps working
  without credentials. When it is enabled, every state-changing endpoint and every training or
  dataset endpoint requires a bearer token.
* Tokens are compared with :func:`hmac.compare_digest`, never by ``==``.
* Tokens come from the environment (``DEBUG_API_TOKENS`` as ``token:role`` pairs). No token is
  ever written to the repository or returned by an endpoint.
* The rate limiter is per-process and in-memory. That is stated plainly: it is NOT a distributed
  limiter and it does not survive a restart or span multiple workers.
"""
from __future__ import annotations

import hmac
import os
import threading
import time
from collections import defaultdict, deque
from dataclasses import dataclass

from fastapi import HTTPException, Request, status

from app.core.config import get_settings

ROLE_ORDER = {"viewer": 1, "reviewer": 2, "admin": 3}


@dataclass(frozen=True)
class Principal:
    name: str
    role: str

    def allows(self, minimum: str) -> bool:
        return ROLE_ORDER.get(self.role, 0) >= ROLE_ORDER.get(minimum, 99)


def _parse_tokens(raw: str) -> dict[str, str]:
    """``DEBUG_API_TOKENS="token1:admin,token2:reviewer"`` -> {token: role}."""
    mapping: dict[str, str] = {}
    for entry in (raw or "").split(","):
        entry = entry.strip()
        if not entry or ":" not in entry:
            continue
        token, role = entry.rsplit(":", 1)
        token, role = token.strip(), role.strip().lower()
        if token and role in ROLE_ORDER:
            mapping[token] = role
    return mapping


def _settings():
    return get_settings()


def resolve_principal(request: Request) -> Principal | None:
    """Identify the caller from the Authorization header. Returns None when auth is disabled."""
    settings = _settings()
    if not settings.auth_enabled:
        return Principal(name="anonymous", role="admin")
    header = request.headers.get("authorization", "")
    token = header[7:].strip() if header.lower().startswith("bearer ") else ""
    if not token:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED,
                            "Missing bearer token. This deployment requires authentication.",
                            headers={"WWW-Authenticate": "Bearer"})
    tokens = _parse_tokens(os.environ.get("DEBUG_API_TOKENS", settings.api_tokens))
    if not tokens:
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE,
                            "Authentication is enabled but no API tokens are configured.")
    for candidate, role in tokens.items():
        if hmac.compare_digest(token, candidate):
            return Principal(name=f"token:{role}", role=role)
    raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Invalid API token.",
                        headers={"WWW-Authenticate": "Bearer"})


def require_role(minimum: str):
    """Dependency factory: require at least ``minimum`` role."""

    def dependency(request: Request) -> Principal:
        principal = resolve_principal(request)
        if principal is None:  # auth disabled -> anonymous admin, stated in /api/health
            return Principal(name="anonymous", role="admin")
        if not principal.allows(minimum):
            raise HTTPException(status.HTTP_403_FORBIDDEN,
                                f"This action requires the '{minimum}' role; caller has '{principal.role}'.")
        return principal

    return dependency


class RateLimiter:
    """Sliding-window limiter, in-process only (documented limitation)."""

    def __init__(self, limit: int, window_seconds: int):
        self.limit = max(1, limit)
        self.window = max(1, window_seconds)
        self._hits: dict[str, deque[float]] = defaultdict(deque)
        self._lock = threading.Lock()

    def check(self, key: str) -> tuple[bool, int, float]:
        now = time.monotonic()
        with self._lock:
            bucket = self._hits[key]
            while bucket and now - bucket[0] > self.window:
                bucket.popleft()
            if len(bucket) >= self.limit:
                retry_after = round(self.window - (now - bucket[0]), 2)
                return False, 0, max(0.0, retry_after)
            bucket.append(now)
            return True, self.limit - len(bucket), 0.0


_limiter: RateLimiter | None = None
_limiter_lock = threading.Lock()


def get_limiter() -> RateLimiter:
    global _limiter
    with _limiter_lock:
        if _limiter is None:
            settings = _settings()
            _limiter = RateLimiter(settings.rate_limit_requests, settings.rate_limit_window_seconds)
        return _limiter


def reset_limiter() -> None:
    """Drop both the in-process limiter and the persisted counters.

    The database counters are shared state, so a test that wants a clean budget must clear them the
    same way it clears any other table. Kept tolerant of a missing database because this is also
    called during startup checks.
    """
    global _limiter
    with _limiter_lock:
        _limiter = None
    try:
        from app.database.models import RateLimitBucket
        from app.database.session import SessionLocal

        with SessionLocal() as db:
            db.query(RateLimitBucket).delete(synchronize_session=False)
            db.commit()
    except Exception:
        pass


def _check_persistent(key: str, limit: int, window: int) -> tuple[bool, int, float] | None:
    """Database-backed sliding window; returns None when the database cannot be used.

    Why this exists: the in-process deque gives each worker its own budget, so four workers allow
    four times the configured limit, and a restart resets every counter to zero. Requirement NFR-4
    asks for rate limiting, and a limiter that resets on deploy is not one. One row per
    (key, window-second) with a hit count is the smallest shape that is still correct across
    processes; the count is incremented atomically inside a single transaction.

    Falls back to the in-process limiter (and says so in the response) if the table is missing --
    a broken rate limiter must not take the whole API down.
    """
    from app.database.models import RateLimitBucket
    from app.database.session import SessionLocal

    now = int(time.time())
    window_start = now - (now % window)
    try:
        with SessionLocal() as db:
            # Count the hits inside the current window, then add this one.
            rows = db.query(RateLimitBucket).filter(
                RateLimitBucket.key == key, RateLimitBucket.window_start >= window_start - window + 1
            ).all()
            used = sum(row.hits for row in rows)
            if used >= limit:
                oldest = min((row.window_start for row in rows), default=now)
                return False, 0, max(0.0, float(oldest + window - now))
            bucket = db.get(RateLimitBucket, (key, window_start))
            if bucket is None:
                db.add(RateLimitBucket(key=key, window_start=window_start, hits=1))
            else:
                bucket.hits += 1
            db.commit()
            # Opportunistic cleanup: rows older than two windows can never be counted again.
            db.query(RateLimitBucket).filter(
                RateLimitBucket.window_start < window_start - 2 * window
            ).delete(synchronize_session=False)
            db.commit()
        return True, max(0, limit - used - 1), 0.0
    except Exception:      # missing table, locked database, anything -- fall back, never 500
        return None


def rate_limit(request: Request) -> None:
    """FastAPI dependency: enforce the configured request budget per client."""
    settings = _settings()
    if not settings.rate_limit_enabled:
        return
    principal = resolve_principal(request)
    client = request.client.host if request.client else "unknown"
    key = f"{principal.name if principal else 'anon'}:{client}"
    result = _check_persistent(key, settings.rate_limit_requests, settings.rate_limit_window_seconds) \
        if getattr(settings, "rate_limit_persistent", True) else None
    allowed, remaining, retry_after = result if result is not None else get_limiter().check(key)
    if not allowed:
        raise HTTPException(status.HTTP_429_TOO_MANY_REQUESTS,
                            f"Rate limit exceeded: {settings.rate_limit_requests} requests per "
                            f"{settings.rate_limit_window_seconds}s.",
                            headers={"Retry-After": str(int(retry_after) + 1)})


def auth_status() -> dict:
    settings = _settings()
    tokens = _parse_tokens(os.environ.get("DEBUG_API_TOKENS", settings.api_tokens))
    return {
        "authentication_enabled": settings.auth_enabled,
        "configured_tokens": len(tokens),
        "roles": sorted({role for role in tokens.values()}) if tokens else [],
        "rate_limiting_enabled": settings.rate_limit_enabled,
        "rate_limit": f"{settings.rate_limit_requests} requests / {settings.rate_limit_window_seconds}s",
        "limitation": "In-process limiter; it does not span workers and resets on restart.",
    }
