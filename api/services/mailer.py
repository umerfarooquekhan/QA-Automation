"""api/services/mailer.py - sends the few emails the product needs (today: "confirm your email address").

Plain SMTP from the standard library, configured in .env (SMTP_HOST, SMTP_PORT, SMTP_USER, SMTP_PASSWORD,
SMTP_FROM). Port 465 uses TLS from the start, every other port upgrades with STARTTLS when the server offers it.
"""
from __future__ import annotations

import smtplib
from email.message import EmailMessage
from typing import Callable

from api.settings import ApiSettings

Mailer = Callable[[str, str, str], None]          # (to, subject, text)


class MailError(RuntimeError):
    pass


def smtp_mailer(settings: ApiSettings) -> Mailer:
    def send(to: str, subject: str, text: str) -> None:
        msg = EmailMessage()
        msg["From"], msg["To"], msg["Subject"] = settings.smtp_from or settings.smtp_user, to, subject
        msg.set_content(text)
        try:
            if settings.smtp_port == 465:
                server: smtplib.SMTP = smtplib.SMTP_SSL(settings.smtp_host, settings.smtp_port, timeout=20)
            else:
                server = smtplib.SMTP(settings.smtp_host, settings.smtp_port, timeout=20)
            with server:
                server.ehlo()
                if settings.smtp_port != 465 and server.has_extn("starttls"):
                    server.starttls()
                    server.ehlo()
                if settings.smtp_user:
                    server.login(settings.smtp_user, settings.smtp_password)
                server.send_message(msg)
        except Exception as exc:      # noqa: BLE001 - one message for every way sending can fail
            raise MailError(f"{type(exc).__name__}: {str(exc)[:200]}") from exc

    return send


def verification_email(app_url: str, token: str, free_credits: int) -> tuple[str, str]:
    link = f"{app_url.rstrip('/')}/verify-email?token={token}"
    credits = f" and get your {free_credits} free credits" if free_credits > 0 else ""
    return ("Confirm your email address for Proofrun",
            f"Welcome to Proofrun.\n\nOpen this link to confirm your email address{credits}:\n\n{link}\n\n"
            "The link works for 24 hours. If you did not create a Proofrun account, ignore this email.\n")
