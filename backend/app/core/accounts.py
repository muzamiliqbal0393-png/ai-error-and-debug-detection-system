"""Student accounts: salted password hashing and a small HS256 JWT implementation.

Why hand-rolled instead of a library: the deployment target is a CPU-only academic host and the
dependency list is deliberately short, so the two pieces that actually matter are implemented and
tested here rather than assumed:

* **Passwords** use PBKDF2-HMAC-SHA256 with a per-password random salt and 310,000 iterations
  (the OWASP 2023 floor for this KDF). The encoded form is
  ``pbkdf2_sha256$<iterations>$<salt-b64>$<digest-b64>`` so the parameters travel with the hash.
* **Tokens** are compact JWTs signed with HMAC-SHA256. Only ``HS256`` is ever accepted: the
  ``alg`` field of the incoming header is compared against that allow-list, which is what stops
  the classic ``alg: none`` forgery. Every token carries a ``jti`` so two logins in the same
  second differ, and so a single token can be revoked without touching the others.

Nothing here claims more than it is: logout keeps the revoked ``jti`` values in a process-local
set (stated in the endpoint response), so a restarted or multi-worker deployment forgets them.
"""
from __future__ import annotations

import base64
import binascii
import hashlib
import hmac
import json
import os
import secrets
import time

PASSWORD_ALGORITHM = "pbkdf2_sha256"
PASSWORD_ITERATIONS = 310_000
SALT_BYTES = 16
TOKEN_TTL_SECONDS = 3600
JWT_ALGORITHM = "HS256"


# --------------------------------------------------------------------------- base64url helpers
def _b64url(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode("ascii")


def _b64url_decode(value: str) -> bytes:
    padding = "=" * (-len(value) % 4)
    return base64.urlsafe_b64decode(value + padding)


# --------------------------------------------------------------------------- passwords
def hash_password(password: str, iterations: int = PASSWORD_ITERATIONS) -> str:
    """Return a self-describing hash string; two calls for one password differ (random salt)."""
    salt = secrets.token_bytes(SALT_BYTES)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, iterations)
    return f"{PASSWORD_ALGORITHM}${iterations}${_b64url(salt)}${_b64url(digest)}"


def verify_password(password: str, encoded: str) -> bool:
    """Constant-time check. A malformed stored value returns False instead of raising."""
    try:
        algorithm, iterations, salt, digest = (encoded or "").split("$")
        if algorithm != PASSWORD_ALGORITHM:
            return False
        expected = _b64url_decode(digest)
        candidate = hashlib.pbkdf2_hmac("sha256", (password or "").encode("utf-8"),
                                        _b64url_decode(salt), int(iterations))
    except (ValueError, TypeError, binascii.Error):
        return False
    return hmac.compare_digest(candidate, expected)


# --------------------------------------------------------------------------- JWT (HS256 only)
_ephemeral_secret = secrets.token_urlsafe(48)


def jwt_secret() -> str:
    """The effective signing secret: the configured one, else this process's ephemeral key.

    With no `DEBUG_JWT_SECRET` set, tokens still work but die on restart, and `/api/health`
    reports `secret: "ephemeral"` so the limitation is visible instead of implied.
    """
    return os.environ.get("DEBUG_JWT_SECRET", "").strip() or _ephemeral_secret


def secret_source() -> str:
    return "configured" if os.environ.get("DEBUG_JWT_SECRET", "").strip() else "ephemeral"


def _signing_key() -> bytes:
    return jwt_secret().encode("utf-8")


def encode_hs256(claims: dict, secret: str | None = None) -> str:
    header = {"alg": JWT_ALGORITHM, "typ": "JWT"}
    key = secret.encode("utf-8") if secret is not None else _signing_key()
    body = f"{_b64url(json.dumps(header, separators=(',', ':')).encode())}." \
           f"{_b64url(json.dumps(claims, separators=(',', ':')).encode())}"
    signature = hmac.new(key, body.encode("ascii"), hashlib.sha256).digest()
    return f"{body}.{_b64url(signature)}"


class TokenError(ValueError):
    """Raised for any unreadable, unsigned, wrongly signed or expired token."""


def decode_token(token: str, *, verify_expiry: bool = True) -> dict:
    """Verify signature and expiry, then return the claims."""
    parts = (token or "").split(".")
    if len(parts) != 3:
        raise TokenError("Token is not a signed JWT.")
    header_part, claims_part, signature_part = parts
    try:
        header = json.loads(_b64url_decode(header_part))
        claims = json.loads(_b64url_decode(claims_part))
    except (ValueError, TypeError):
        raise TokenError("Token is not a signed JWT.")
    if header.get("alg") != JWT_ALGORITHM:
        # An unsigned `alg: none` token, or a different family: refuse before touching the body.
        raise TokenError(f"Unsupported token algorithm {header.get('alg')!r}; only {JWT_ALGORITHM} is accepted.")
    expected = hmac.new(_signing_key(), f"{header_part}.{claims_part}".encode("ascii"),
                        hashlib.sha256).digest()
    try:
        provided = _b64url_decode(signature_part)
    except (ValueError, TypeError):
        raise TokenError("Token signature is not decodable.")
    if not hmac.compare_digest(provided, expected):
        raise TokenError("Token signature is invalid.")
    if verify_expiry and float(claims.get("exp", 0)) < time.time():
        raise TokenError("Token has expired.")
    return claims


def issue_token(user_id: str, email: str, name: str) -> tuple[str, dict]:
    """Mint a token with a fresh `jti`; returns (token, claims)."""
    issued = int(time.time())
    claims = {
        "sub": user_id, "email": email, "name": name, "iat": issued,
        "exp": issued + TOKEN_TTL_SECONDS, "jti": secrets.token_urlsafe(16),
        "alg": JWT_ALGORITHM,
    }
    # `alg` above is informational; the header is what decode checks.
    return encode_hs256(claims), claims
