"""Password reset (requirement FR-10): token issue, delivery, and single-use redemption.

The three rules that make this safe:

* **Only the hash is stored.** The plaintext token exists in the outbound email and nowhere else, so
  a database dump cannot be turned into working reset links.
* **The request endpoint answers identically whether or not the address exists.** Otherwise the
  endpoint becomes an account-enumeration oracle, which would undo the identical-401 rule the login
  endpoint already follows.
* **A token is single use and short lived.** `used_at` is set on redemption, and the row carries its
  own expiry.

Delivery is deliberately pluggable and honest: with SMTP configured the link is emailed; with no SMTP
configured the link is written to the application log and the API response says
`delivery: "not_configured"` instead of pretending an email went out.
"""
from __future__ import annotations

import hashlib
import logging
import secrets
import smtplib
from datetime import datetime, timedelta, timezone
from email.message import EmailMessage

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.database.models import PasswordResetToken, User

log = logging.getLogger("debugmind.password_reset")

TOKEN_BYTES = 32


def hash_token(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def smtp_configured() -> bool:
    return bool(get_settings().smtp_host.strip())


def issue_token(db: Session, user: User) -> tuple[str, datetime]:
    """Create a reset token for this account and return (plaintext, expiry).

    Any earlier unused token for the same account is invalidated first: two live reset links for one
    account is a footgun, and the user only ever has the newest one in their inbox.
    """
    settings = get_settings()
    now = datetime.now(timezone.utc)
    for stale in db.scalars(select(PasswordResetToken).where(
            PasswordResetToken.account_id == user.id,
            PasswordResetToken.used_at.is_(None))).all():
        db.delete(stale)
    token = secrets.token_urlsafe(TOKEN_BYTES)
    expires_at = now + timedelta(minutes=settings.password_reset_ttl_minutes)
    db.add(PasswordResetToken(token_hash=hash_token(token), account_id=user.id, expires_at=expires_at))
    db.commit()
    return token, expires_at


def deliver(user: User, token: str, expires_at: datetime) -> str:
    """Send the link, or log it when no SMTP host is configured. Returns the delivery mode."""
    settings = get_settings()
    link = f"{settings.password_reset_base_url.rstrip('/')}/reset?token={token}"
    if not smtp_configured():
        # Deliberate: the operator sees it, the log is the transport. Never claimed as "emailed".
        log.warning("password reset link for %s (SMTP not configured): %s", user.email, link)
        return "not_configured"

    message = EmailMessage()
    message["Subject"] = "Reset your DebugMind AI password"
    message["From"] = settings.smtp_from
    message["To"] = user.email
    message.set_content(
        "Someone asked to reset the password for this DebugMind AI account.\n\n"
        f"{link}\n\n"
        f"The link expires at {expires_at.isoformat()} and can be used once.\n"
        "If this was not you, ignore this message -- your password has not changed.\n"
    )
    try:
        with smtplib.SMTP(settings.smtp_host, settings.smtp_port, timeout=15) as server:
            if settings.smtp_use_tls:
                server.starttls()
            if settings.smtp_username:
                server.login(settings.smtp_username, settings.smtp_password)
            server.send_message(message)
        return "emailed"
    except Exception as exc:  # network, auth, TLS -- reported, not swallowed
        log.error("password reset email failed for %s: %s: %s", user.email, type(exc).__name__, exc)
        return f"failed:{type(exc).__name__}"


def redeem(db: Session, token: str, new_password_hash: str) -> bool:
    """Consume a token and install the new password hash. False if the token is not usable."""
    if not token:
        return False
    row = db.get(PasswordResetToken, hash_token(token))
    if row is None or row.used_at is not None:
        return False
    expires = row.expires_at
    if expires.tzinfo is None:
        expires = expires.replace(tzinfo=timezone.utc)
    if expires < datetime.now(timezone.utc):
        return False
    user = db.get(User, row.account_id)
    if user is None:
        return False
    user.password_hash = new_password_hash
    row.used_at = datetime.now(timezone.utc)
    db.commit()
    return True


def status() -> dict:
    """What the reset flow can actually do in this deployment -- read by /api/auth/status."""
    settings = get_settings()
    return {
        "available": True,
        "delivery": "smtp" if smtp_configured() else "log_only",
        "token_ttl_minutes": settings.password_reset_ttl_minutes,
        "token_storage": "sha256 of the token; the plaintext is only in the email",
        "note": ("SMTP is configured, so reset links are emailed."
                 if smtp_configured() else
                 "No SMTP host is configured: the reset link is written to the server log and the "
                 "API reports delivery 'not_configured'. Set DEBUG_SMTP_HOST to send it by email."),
    }
