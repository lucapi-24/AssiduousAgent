"""Outgoing e-mail behind a small interface, so the provider is a configuration choice.

* ``ConsoleEmailSender`` logs the message instead of sending it (local development, tests).
* ``SmtpEmailSender`` speaks SMTP, which every provider offers, free ones included
  (Brevo's free plan, Gmail with an app password, or Mailpit as a local catcher).
"""

import asyncio
import smtplib
import ssl
from dataclasses import dataclass
from email.message import EmailMessage
from email.utils import make_msgid, parseaddr
from html import escape
from typing import Protocol

import structlog

from assiduous_api.core.config import Settings

log = structlog.get_logger()


@dataclass(frozen=True)
class OutgoingEmail:
    to: str
    subject: str
    text: str
    html: str


class EmailSender(Protocol):
    async def send(self, message: OutgoingEmail) -> None: ...


class ConsoleEmailSender:
    """Development only (refused by the settings when deployed): the body, codes included,
    goes to the log."""

    async def send(self, message: OutgoingEmail) -> None:
        log.info("email.console", to=message.to, subject=message.subject, body=message.text)


class SmtpEmailSender:
    def __init__(self, settings: Settings) -> None:
        if not settings.smtp_host:
            msg = "SMTP_HOST is required when EMAIL_BACKEND=smtp"
            raise ValueError(msg)
        self._settings = settings
        self._host = settings.smtp_host

    def build(self, message: OutgoingEmail) -> EmailMessage:
        mail = EmailMessage()
        mail["From"] = self._settings.email_from
        mail["To"] = message.to
        mail["Subject"] = message.subject
        sender_domain = parseaddr(self._settings.email_from)[1].rpartition("@")[2]
        mail["Message-ID"] = make_msgid(domain=sender_domain or None)
        mail.set_content(message.text)
        mail.add_alternative(message.html, subtype="html")
        return mail

    def _send_blocking(self, mail: EmailMessage) -> None:
        s = self._settings
        context = ssl.create_default_context()
        smtp: smtplib.SMTP
        if s.smtp_security == "ssl":
            smtp = smtplib.SMTP_SSL(
                self._host, s.smtp_port, timeout=s.smtp_timeout_seconds, context=context
            )
        else:
            smtp = smtplib.SMTP(self._host, s.smtp_port, timeout=s.smtp_timeout_seconds)
        with smtp:
            if s.smtp_security == "starttls":
                smtp.starttls(context=context)
            if s.smtp_username and s.smtp_password:
                smtp.login(s.smtp_username, s.smtp_password.get_secret_value())
            smtp.send_message(mail)

    async def send(self, message: OutgoingEmail) -> None:
        # smtplib is blocking; a worker thread keeps the event loop free.
        await asyncio.to_thread(self._send_blocking, self.build(message))
        log.info("email.sent", subject=message.subject)


def get_email_sender(settings: Settings) -> EmailSender:
    if settings.email_backend == "smtp":
        return SmtpEmailSender(settings)
    return ConsoleEmailSender()


async def send_safely(sender: EmailSender, message: OutgoingEmail) -> None:
    """Run after the response: a provider outage is logged, never shown to the requester
    (whose answer must not depend on whether the address has an account)."""
    try:
        await sender.send(message)
    except Exception:
        log.exception("email.failed", subject=message.subject)


# --- Templates --------------------------------------------------------------------------------

_HTML = """<!doctype html><html><body style="font-family:Arial,sans-serif;color:#1b2333">
<p style="font-size:15px;font-weight:bold;letter-spacing:.08em">ASSIDUOUS</p>
{body}
<p style="color:#6b7280;font-size:12px">If you did not ask for this, you can ignore this e-mail.
Nobody from Assiduous will ever ask you for this code.</p>
</body></html>"""


def signup_code_email(to: str, code: str, ttl_minutes: int) -> OutgoingEmail:
    text = (
        f"Your Assiduous verification code is {code}\n\n"
        f"Enter it on the sign-up page to confirm your e-mail. It expires in {ttl_minutes} "
        "minutes.\n\nIf you did not ask for this, you can ignore this e-mail. Nobody from "
        "Assiduous will ever ask you for this code.\n"
    )
    body = (
        "<p>Enter this code on the sign-up page to confirm your e-mail:</p>"
        f'<p style="font-size:28px;font-weight:bold;letter-spacing:.3em">{escape(code)}</p>'
        f"<p>It expires in {ttl_minutes} minutes.</p>"
    )
    return OutgoingEmail(
        to=to,
        subject=f"{code} is your Assiduous verification code",
        text=text,
        html=_HTML.format(body=body),
    )


def account_exists_email(to: str) -> OutgoingEmail:
    """Sent instead of a code when the address already has an account, so the sign-up form
    never reveals which addresses are registered."""
    text = (
        "Someone (probably you) tried to create an Assiduous account with this e-mail, "
        "but it already has one. Sign in with your password instead.\n\n"
        "If you did not ask for this, you can ignore this e-mail.\n"
    )
    body = (
        "<p>Someone (probably you) tried to create an Assiduous account with this e-mail, "
        "but it already has one. Sign in with your password instead.</p>"
    )
    return OutgoingEmail(
        to=to,
        subject="You already have an Assiduous account",
        text=text,
        html=_HTML.format(body=body),
    )
