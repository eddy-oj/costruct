from __future__ import annotations

import ssl

import pytest

from app import account_email
from app.config import settings


class FakeSMTP:
    latest: "FakeSMTP | None" = None

    def __init__(self, host: str, port: int, timeout: int):
        self.host = host
        self.port = port
        self.timeout = timeout
        self.context: ssl.SSLContext | None = None
        self.logged_in = False
        self.sent = False
        FakeSMTP.latest = self

    def __enter__(self):
        return self

    def __exit__(self, *_args):
        return False

    def starttls(self, *, context: ssl.SSLContext):
        self.context = context

    def login(self, _username: str, _password: str):
        self.logged_in = True

    def send_message(self, _message):
        self.sent = True


def test_smtp_delivery_requires_verified_starttls(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(account_email.smtplib, "SMTP", FakeSMTP)
    monkeypatch.setattr(settings, "smtp_host", "smtp.example.com")
    monkeypatch.setattr(settings, "smtp_port", 587)
    monkeypatch.setattr(settings, "smtp_username", "mailer")
    monkeypatch.setattr(settings, "smtp_password", "secret")
    monkeypatch.setattr(settings, "smtp_from_address", "accounts@example.com")
    monkeypatch.setattr(settings, "smtp_starttls", True)

    account_email._send_smtp("person@example.com", "Security notice", "body")

    smtp = FakeSMTP.latest
    assert smtp is not None and smtp.sent and smtp.logged_in
    assert smtp.context is not None
    assert smtp.context.verify_mode == ssl.CERT_REQUIRED
    assert smtp.context.check_hostname is True

    monkeypatch.setattr(settings, "smtp_starttls", False)
    with pytest.raises(RuntimeError, match="requires STARTTLS"):
        account_email._send_smtp("person@example.com", "Security notice", "body")
