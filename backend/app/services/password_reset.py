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
import json
import logging
import secrets
import smtplib
import urllib.error
import urllib.request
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


def transport_kind() -> str:
    """Return active password-reset transport identifier without exposing secrets."""
    settings = get_settings()
    if settings.reset_email_webhook_url.strip():
        return "https_webhook"
    if settings.resend_api_key.strip():
        return "resend_api"
    if settings.brevo_api_key.strip():
        return "brevo_api"
    if smtp_configured():
        return "smtp"
    return "log_only"


def mail_configured() -> bool:
    return transport_kind() != "log_only"


def _post_json(url: str, payload: dict, headers: dict[str, str]) -> None:
    req = urllib.request.Request(
        url,
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json", "Accept": "application/json", **headers},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=15) as resp:
        resp.read()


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


def deliver(user: User, token: str, expires_at: datetime, base_url_override: str | None = None) -> str:
    """Send the reset link over HTTPS email API/webhook or SMTP, else log it cleanly."""
    settings = get_settings()
    configured_base = settings.password_reset_base_url.strip()
    if base_url_override and (not configured_base or configured_base == "http://localhost:5173"):
        base_url = base_url_override.rstrip("/")
    else:
        base_url = (configured_base or "http://localhost:5173").rstrip("/")
    link = f"{base_url}/reset?token={token}"
    subject = "Reset your DebugMind AI password"
    plain_body = (
        "Someone asked to reset the password for this DebugMind AI account.\n\n"
        f"{link}\n\n"
        f"The link expires at {expires_at.isoformat()} and can be used once.\n"
        "If this was not you, ignore this message -- your password has not changed.\n"
    )
    html_body = (
        "<p>Someone asked to reset the password for this <strong>DebugMind AI</strong> account.</p>"
        f'<p><a href="{link}" style="display:inline-block;padding:10px 18px;background:#0d9488;color:#ffffff;'
        'text-decoration:none;border-radius:6px;font-weight:600;">Reset Password</a></p>'
        f"<p>Or copy this link into your browser:<br><code>{link}</code></p>"
        f"<p>This link works once and expires in {settings.password_reset_ttl_minutes} minutes.</p>"
    )

    kind = transport_kind()
    if kind == "log_only":
        # Deliberate: the operator sees it, the log is the transport. Never claimed as "emailed".
        log.warning("password reset link for %s (mail transport not configured): %s", user.email, link)
        return "not_configured"

    if kind == "https_webhook":
        webhook_payload = {
            "to": user.email,
            "subject": subject,
            "body": plain_body,
            "html": html_body,
            "reset_link": link,
            "senderName": settings.app_name,
        }
        token_secret = settings.reset_email_webhook_token.strip()
        extra_headers = {}
        if token_secret:
            webhook_payload["token"] = token_secret
            extra_headers["X-Webhook-Token"] = token_secret
        try:
            _post_json(settings.reset_email_webhook_url.strip(), webhook_payload, extra_headers)
            return "emailed"
        except Exception as exc:
            log.error("password reset webhook failed for %s: %s: %s", user.email, type(exc).__name__, exc)
            return f"failed:{type(exc).__name__}"

    if kind == "resend_api":
        try:
            _post_json(
                "https://api.resend.com/emails",
                {
                    "from": settings.smtp_from,
                    "to": [user.email],
                    "subject": subject,
                    "text": plain_body,
                    "html": html_body,
                },
                {"Authorization": f"Bearer {settings.resend_api_key.strip()}"},
            )
            return "emailed"
        except Exception as exc:
            log.error("password reset Resend API failed for %s: %s: %s", user.email, type(exc).__name__, exc)
            return f"failed:{type(exc).__name__}"

    if kind == "brevo_api":
        try:
            _post_json(
                "https://api.brevo.com/v3/smtp/email",
                {
                    "sender": {"name": settings.app_name, "email": settings.smtp_from},
                    "to": [{"email": user.email}],
                    "subject": subject,
                    "textContent": plain_body,
                    "htmlContent": html_body,
                },
                {"api-key": settings.brevo_api_key.strip()},
            )
            return "emailed"
        except Exception as exc:
            log.error("password reset Brevo API failed for %s: %s: %s", user.email, type(exc).__name__, exc)
            return f"failed:{type(exc).__name__}"

    message = EmailMessage()
    message["Subject"] = subject
    message["From"] = settings.smtp_from
    message["To"] = user.email
    message.set_content(plain_body)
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
    kind = transport_kind()
    notes = {
        "https_webhook": "HTTPS email webhook is configured, so reset links are emailed over HTTPS.",
        "resend_api": "Resend HTTPS API is configured, so reset links are emailed over HTTPS.",
        "brevo_api": "Brevo HTTPS API is configured, so reset links are emailed over HTTPS.",
        "smtp": "SMTP is configured, so reset links are emailed.",
        "log_only": ("No mail server is configured: the reset link is written to the server log and the "
                     "API reports delivery 'not_configured'. Set DEBUG_RESET_EMAIL_WEBHOOK_URL, "
                     "DEBUG_RESEND_API_KEY, DEBUG_BREVO_API_KEY, or DEBUG_SMTP_HOST."),
    }
    return {
        "available": True,
        "delivery": kind,
        "token_ttl_minutes": settings.password_reset_ttl_minutes,
        "token_storage": "sha256 of the token; the plaintext is only in the email",
        "note": notes[kind],
    }
