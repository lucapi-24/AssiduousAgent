import smtplib
from typing import Any, ClassVar

import pytest

from assiduous_api.core.config import Settings
from assiduous_api.services import email as email_module
from assiduous_api.services.email import (
    ConsoleEmailSender,
    OutgoingEmail,
    SmtpEmailSender,
    account_exists_email,
    get_email_sender,
    send_safely,
    signup_code_email,
)


def smtp_settings(**overrides: Any) -> Settings:
    base: dict[str, Any] = {
        "environment": "test",
        "jwt_secret": "x" * 64,
        "email_backend": "smtp",
        "smtp_host": "smtp.example.com",
        "smtp_username": "user",
        "smtp_password": "pass",
        "email_from": "Assiduous <no-reply@assiduous.example>",
    }
    return Settings(**(base | overrides))


class FakeSMTP:
    instances: ClassVar[list["FakeSMTP"]] = []

    def __init__(self, host: str, port: int, **kwargs: Any) -> None:
        self.host, self.port, self.kwargs = host, port, kwargs
        self.calls: list[str] = []
        self.sent: list[Any] = []
        FakeSMTP.instances.append(self)

    def __enter__(self) -> "FakeSMTP":
        return self

    def __exit__(self, *args: object) -> None:
        self.calls.append("quit")

    def starttls(self, **kwargs: Any) -> None:
        self.calls.append("starttls")

    def login(self, user: str, password: str) -> None:
        self.calls.append(f"login:{user}:{password}")

    def send_message(self, message: Any) -> None:
        self.sent.append(message)


@pytest.fixture(autouse=True)
def fake_smtp(monkeypatch: pytest.MonkeyPatch) -> None:
    FakeSMTP.instances = []
    monkeypatch.setattr(email_module.smtplib, "SMTP", FakeSMTP)
    monkeypatch.setattr(email_module.smtplib, "SMTP_SSL", FakeSMTP)


def test_code_email_has_the_code_in_text_html_and_subject() -> None:
    message = signup_code_email("a@example.com", "042917", 15)
    assert "042917" in message.subject
    assert "042917" in message.text
    assert "042917" in message.html
    assert "15 minutes" in message.text


def test_account_exists_email_has_no_code() -> None:
    message = account_exists_email("a@example.com")
    assert not any(ch.isdigit() for ch in message.text)


async def test_smtp_starttls_login_and_multipart() -> None:
    sender = SmtpEmailSender(smtp_settings())
    await sender.send(signup_code_email("a@example.com", "123456", 15))
    (smtp,) = FakeSMTP.instances
    assert (smtp.host, smtp.port) == ("smtp.example.com", 587)
    assert smtp.calls == ["starttls", "login:user:pass", "quit"]
    (mail,) = smtp.sent
    assert mail["To"] == "a@example.com"
    assert mail["Message-ID"].endswith("@assiduous.example>")
    assert mail.is_multipart()


async def test_smtp_without_tls_or_login_for_local_catchers() -> None:
    settings = smtp_settings(smtp_security="none", smtp_username=None, smtp_password=None)
    await SmtpEmailSender(settings).send(account_exists_email("a@example.com"))
    assert FakeSMTP.instances[0].calls == ["quit"]


def test_backend_selection() -> None:
    assert isinstance(get_email_sender(smtp_settings()), SmtpEmailSender)
    assert isinstance(
        get_email_sender(Settings(environment="test", jwt_secret="x" * 64)),  # type: ignore[arg-type]
        ConsoleEmailSender,
    )
    with pytest.raises(ValueError, match="SMTP_HOST"):
        SmtpEmailSender(smtp_settings(smtp_host=None))


async def test_send_safely_swallows_provider_errors() -> None:
    class Broken:
        async def send(self, message: OutgoingEmail) -> None:
            raise smtplib.SMTPServerDisconnected("down")

    await send_safely(Broken(), account_exists_email("a@example.com"))
