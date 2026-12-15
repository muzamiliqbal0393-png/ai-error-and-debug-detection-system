"""FR-10, the delivery half: the reset link actually travels over SMTP.

`tests/test_password_reset.py` proves the token rules (hashing, single use, expiry, enumeration).
This file proves the part that a token-only test cannot: that with an SMTP host configured the
service opens a real connection, speaks SMTP, and puts a usable link in a message addressed to the
account. A local catcher stands in for the mail server, so no network and no credentials are needed
and the assertion is on the bytes that would have left the process.

What is *not* proven here: an actual mailbox receiving the mail from a production provider. That
needs real SMTP credentials and is the one part of FR-10 an operator must confirm.
"""
from __future__ import annotations

import re
import socket
import socketserver
import threading
from email import message_from_bytes
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.core.config import get_settings
from app.main import app


class _Catcher(socketserver.StreamRequestHandler):
    """A one-connection SMTP sink that records raw messages on the server instance."""

    def handle(self) -> None:
        stream = self.connection.makefile("rwb", buffering=0)

        def reply(line: str) -> None:
            stream.write(f"{line}\r\n".encode())

        reply("220 catcher ESMTP")
        buffer: list[bytes] = []
        in_data = False
        while True:
            line = stream.readline()
            if not line:
                break
            if in_data:
                if line.strip() == b".":
                    self.server.inbox.append(b"".join(buffer))
                    buffer, in_data = [], False
                    reply("250 OK queued")
                else:
                    buffer.append(line)
                continue
            command = line.decode("utf-8", "replace").strip().upper()
            if command.startswith("EHLO"):
                reply("250-catcher")
                reply("250 OK")
            elif command.startswith(("HELO", "MAIL", "RCPT")):
                reply("250 OK")
            elif command == "DATA":
                reply("354 End data with <CR><LF>.<CR><LF>")
                in_data = True
            elif command == "QUIT":
                reply("221 Bye")
                break
            else:  # NOOP, RSET, ...
                reply("250 OK")
        self.connection.close()


@pytest.fixture()
def catcher(monkeypatch):
    probe = socket.socket()
    probe.bind(("127.0.0.1", 0))
    port = probe.getsockname()[1]
    probe.close()

    server = socketserver.ThreadingTCPServer(("127.0.0.1", port), _Catcher)
    server.daemon_threads = True
    server.inbox = []
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()

    settings = get_settings()
    monkeypatch.setattr(settings, "smtp_host", "127.0.0.1", raising=False)
    monkeypatch.setattr(settings, "smtp_port", port, raising=False)
    monkeypatch.setattr(settings, "smtp_from", "noreply@debugmind.test", raising=False)
    monkeypatch.setattr(settings, "smtp_username", "", raising=False)
    monkeypatch.setattr(settings, "smtp_password", "", raising=False)
    monkeypatch.setattr(settings, "smtp_use_tls", False, raising=False)
    monkeypatch.setattr(settings, "password_reset_base_url", "http://localhost:5173", raising=False)

    yield server

    server.shutdown()
    server.server_close()
    thread.join(timeout=5)


def _register(client: TestClient, email: str, password: str = "StrongPass123") -> None:
    response = client.post("/api/auth/register",
                           json={"email": email, "password": password, "display_name": "SMTP"})
    assert response.status_code == 201, response.text


def test_the_reset_link_is_delivered_over_smtp(catcher):
    with TestClient(app) as client:
        _register(client, "smtp-delivered@example.com")
        response = client.post("/api/auth/forgot-password", json={"email": "smtp-delivered@example.com"})

    assert response.status_code == 200, response.text
    assert response.json()["delivery"] == "emailed"
    assert len(catcher.inbox) == 1, "the service must open exactly one SMTP transaction"

    message = message_from_bytes(catcher.inbox[0])
    assert message["Subject"] == "Reset your DebugMind AI password"
    assert message["To"] == "smtp-delivered@example.com"
    assert message["From"] == "noreply@debugmind.test"

    body = catcher.inbox[0].decode("utf-8", "replace")
    assert "can be used once" in body
    assert re.search(r"http://localhost:5173/reset\?token=[A-Za-z0-9_-]+", body)


def test_the_emailed_token_completes_a_real_reset(catcher):
    email = "smtp-roundtrip@example.com"
    with TestClient(app) as client:
        _register(client, email)
        client.post("/api/auth/forgot-password", json={"email": email})
        token = re.search(r"token=([A-Za-z0-9_-]+)",
                          catcher.inbox[0].decode("utf-8", "replace")).group(1)

        reset = client.post("/api/auth/reset-password", json={"token": token, "password": "BrandNewPass456"})
        new_login = client.post("/api/auth/login", json={"email": email, "password": "BrandNewPass456"})
        old_login = client.post("/api/auth/login", json={"email": email, "password": "StrongPass123"})

    assert reset.status_code == 200, reset.text
    assert new_login.status_code == 200
    assert old_login.status_code == 401


def test_the_emailed_token_is_never_written_to_the_database(catcher):
    email = "smtp-hash@example.com"
    with TestClient(app) as client:
        _register(client, email)
        client.post("/api/auth/forgot-password", json={"email": email})
        token = re.search(r"token=([A-Za-z0-9_-]+)",
                          catcher.inbox[0].decode("utf-8", "replace")).group(1)

        database = Path(str(get_settings().database_url).split("///", 1)[1])
        payload = database.read_bytes().decode("latin-1")
        assert token not in payload, "a database dump must not yield a working reset link"
        assert token.encode()[:16].hex() not in payload


def test_a_broken_mail_server_is_reported_not_hidden(monkeypatch):
    """If SMTP is configured but unreachable, the response must say so -- never claim 'emailed'."""
    probe = socket.socket()
    probe.bind(("127.0.0.1", 0))
    dead_port = probe.getsockname()[1]
    probe.close()  # nothing is listening on this port now

    settings = get_settings()
    monkeypatch.setattr(settings, "smtp_host", "127.0.0.1", raising=False)
    monkeypatch.setattr(settings, "smtp_port", dead_port, raising=False)
    monkeypatch.setattr(settings, "smtp_from", "noreply@debugmind.test", raising=False)

    with TestClient(app) as client:
        _register(client, "smtp-broken@example.com")
        response = client.post("/api/auth/forgot-password", json={"email": "smtp-broken@example.com"})

    assert response.status_code == 200
    delivery = response.json()["delivery"]
    assert delivery.startswith("failed:"), delivery


def test_https_webhook_delivers_reset_link_and_respects_trusted_origin(monkeypatch):
    """Render free tier blocks SMTP ports, so HTTPS email webhooks must work with trusted CORS origins."""
    import json
    from http.server import BaseHTTPRequestHandler, HTTPServer

    received = []

    class _WebhookHandler(BaseHTTPRequestHandler):
        def do_POST(self):
            length = int(self.headers.get("Content-Length", "0"))
            raw = self.rfile.read(length)
            received.append((self.headers.get("X-Webhook-Token"), json.loads(raw.decode("utf-8"))))
            self.send_response(200)
            self.end_headers()
            self.wfile.write(b'{"status":"success"}')

        def log_message(self, *_args):
            return

    server = HTTPServer(("127.0.0.1", 0), _WebhookHandler)
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()

    try:
        settings = get_settings()
        monkeypatch.setattr(settings, "smtp_host", "", raising=False)
        monkeypatch.setattr(settings, "reset_email_webhook_url", f"http://127.0.0.1:{port}/send", raising=False)
        monkeypatch.setattr(settings, "reset_email_webhook_token", "hook-secret-123", raising=False)
        monkeypatch.setattr(settings, "password_reset_base_url", "http://localhost:5173", raising=False)

        with TestClient(app) as client:
            _register(client, "webhook-user@example.com")
            resp = client.post(
                "/api/auth/forgot-password",
                json={"email": "webhook-user@example.com"},
                headers={"Origin": "https://ai-error-and-debug-detection-system.vercel.app"},
            )
            assert resp.status_code == 200
            assert resp.json()["delivery"] == "emailed"
            assert len(received) == 1
            header_tok, body = received[0]
            assert header_tok == "hook-secret-123"
            assert body["token"] == "hook-secret-123"
            assert body["reset_link"].startswith("https://ai-error-and-debug-detection-system.vercel.app/reset?token=")

            # Untrusted origins must NOT poison the emailed reset URL
            resp_evil = client.post(
                "/api/auth/forgot-password",
                json={"email": "webhook-user@example.com"},
                headers={"Origin": "https://evil-phishing.example"},
            )
            assert resp_evil.status_code == 200
            assert received[1][1]["reset_link"].startswith("http://localhost:5173/reset?token=")

            token = received[1][1]["reset_link"].split("token=")[1]
            reset = client.post("/api/auth/reset-password", json={"token": token, "password": "WebhookPass123"})
            assert reset.status_code == 200
            assert client.post("/api/auth/login", json={"email": "webhook-user@example.com", "password": "WebhookPass123"}).status_code == 200
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)
