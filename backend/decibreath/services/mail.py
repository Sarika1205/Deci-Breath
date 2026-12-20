"""Transactional email. In development, Mailpit (docker compose) catches everything at :8025."""

import logging
import smtplib
from email.message import EmailMessage

from decibreath.config import get_settings

log = logging.getLogger(__name__)


def send(to: str, subject: str, body: str) -> None:
    s = get_settings()
    if not s.smtp_host:
        log.warning("SMTP not configured; email to %s not sent: %s", to, subject)
        return
    msg = EmailMessage()
    msg["From"], msg["To"], msg["Subject"] = s.smtp_from, to, subject
    msg.set_content(body)
    with smtplib.SMTP(s.smtp_host, s.smtp_port, timeout=10) as smtp:
        if s.smtp_starttls:
            smtp.starttls()
        if s.smtp_user and s.smtp_password:
            smtp.login(s.smtp_user, s.smtp_password.get_secret_value())
        smtp.send_message(msg)


def send_verification(to: str, name: str, token: str) -> None:
    url = f"{get_settings().public_web_url}/verify?token={token}"
    send(
        to,
        "Confirm your email for Deci-Breath",
        f"Hello {name},\n\nConfirm this address to file complaints and contribute readings:\n{url}\n\n"
        "The link works for 24 hours. If you did not sign up, ignore this email.\n\n— Deci-Breath",
    )


def send_reset(to: str, token: str) -> None:
    url = f"{get_settings().public_web_url}/reset?token={token}"
    send(
        to,
        "Reset your Deci-Breath password",
        f"Someone asked to reset the password for this address.\n\nChoose a new one here (valid 30 minutes):\n{url}\n\n"
        "If it wasn't you, ignore this email; nothing has changed.\n\n— Deci-Breath",
    )
