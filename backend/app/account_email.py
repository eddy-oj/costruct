from __future__ import annotations

import asyncio
import logging
import smtplib
import ssl
from email.message import EmailMessage

from .config import settings

logger = logging.getLogger(__name__)


def _send_smtp(recipient: str, subject: str, text: str) -> None:
    message = EmailMessage()
    message["To"] = recipient
    message["From"] = settings.smtp_from_address
    message["Subject"] = subject
    message.set_content(text)
    with smtplib.SMTP(settings.smtp_host, settings.smtp_port, timeout=15) as client:
        if not settings.smtp_starttls:
            raise RuntimeError("SMTP delivery requires STARTTLS")
        client.starttls(context=ssl.create_default_context())
        if settings.smtp_username:
            client.login(settings.smtp_username, settings.smtp_password or "")
        client.send_message(message)


async def send_account_email(recipient: str, subject: str, text: str) -> None:
    """Deliver account mail without blocking the event loop.

    Local development intentionally has a no-delivery adapter. It reports the
    recipient and subject, never the secret-bearing body. Production startup
    refuses to run without an SMTP destination.
    """
    if not settings.smtp_host or not settings.smtp_from_address:
        logger.info("Account email not delivered in local mode: recipient=%s subject=%s", recipient, subject)
        return
    await asyncio.to_thread(_send_smtp, recipient, subject, text)
