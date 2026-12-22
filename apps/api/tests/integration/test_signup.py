"""Sign-up end to end against Postgres: e-mail -> code -> password -> signed in."""

import re
from datetime import UTC, datetime, timedelta

import httpx
import pytest
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from assiduous_api.core.config import Settings
from assiduous_api.models import EmailVerification, Organisation, User, UserRole

from .conftest import PASSWORD, Outbox, make_user

pytestmark = pytest.mark.integration

EMAIL = "New.Person@Example.com"
NEW_PASSWORD = "a long and unusual passphrase"  # noqa: S105


def code_in(outbox: Outbox) -> str:
    match = re.search(r"\b(\d{6})\b", outbox.sent[-1].text)
    assert match, outbox.sent[-1].text
    return match.group(1)


def wrong(code: str) -> str:
    return f"{(int(code) + 1) % 1_000_000:06d}"


async def start(client: httpx.AsyncClient, email: str = EMAIL) -> httpx.Response:
    return await client.post("/auth/signup/code", json={"email": email})


async def expire_cooldown(sessionmaker: async_sessionmaker[AsyncSession]) -> None:
    """Move every code two minutes into the past (past the resend cooldown)."""
    async with sessionmaker() as session:
        await session.execute(
            update(EmailVerification).values(
                created_at=EmailVerification.created_at - timedelta(minutes=2)
            )
        )
        await session.commit()


async def test_full_signup_creates_admin_in_new_organisation(
    client: httpx.AsyncClient,
    outbox: Outbox,
    sessionmaker: async_sessionmaker[AsyncSession],
) -> None:
    started = await start(client)
    assert started.status_code == 202
    assert started.json()["expires_in_seconds"] == 15 * 60
    assert outbox.sent[-1].to == EMAIL.lower()
    code = code_in(outbox)

    # The code is stored only as a keyed hash.
    async with sessionmaker() as session:
        row = await session.scalar(select(EmailVerification))
        assert row is not None
        assert code not in row.code_hash
        assert len(row.code_hash) == 64

    verified = await client.post("/auth/signup/verify", json={"email": EMAIL, "code": code})
    assert verified.status_code == 200
    token = verified.json()["signup_token"]

    done = await client.post(
        "/auth/signup/complete",
        json={
            "signup_token": token,
            "full_name": "New Person",
            "password": NEW_PASSWORD,
        },
    )
    assert done.status_code == 201
    me = {"Authorization": f"Bearer {done.json()['access_token']}"}
    assert (await client.get("/companies", headers=me)).status_code == 200

    async with sessionmaker() as session:
        user = await session.scalar(select(User))
        assert user is not None
        assert user.email == EMAIL.lower()
        assert user.role == UserRole.ADMIN
        organisation = await session.get(Organisation, user.organisation_id)
        assert organisation is not None
        assert organisation.name == "New Person's workspace"

    login = await client.post("/auth/login", json={"email": EMAIL, "password": NEW_PASSWORD})
    assert login.status_code == 200

    # The signup token works once.
    again = await client.post(
        "/auth/signup/complete",
        json={
            "signup_token": token,
            "full_name": "Someone Else",
            "password": NEW_PASSWORD,
        },
    )
    assert again.status_code == 400


async def test_registered_address_gets_same_answer_but_no_code(
    client: httpx.AsyncClient, outbox: Outbox, sessionmaker: async_sessionmaker[AsyncSession]
) -> None:
    user = await make_user(sessionmaker)
    started = await start(client, user.email)
    assert started.status_code == 202
    assert "already have an" in outbox.sent[-1].subject
    assert not re.search(r"\b\d{6}\b", outbox.sent[-1].text)
    # No code can verify it.
    for code in ("000000", "123456"):
        response = await client.post(
            "/auth/signup/verify", json={"email": user.email, "code": code}
        )
        assert response.status_code == 400
    # And the existing password still works.
    login = await client.post("/auth/login", json={"email": user.email, "password": PASSWORD})
    assert login.status_code == 200


async def test_wrong_codes_lock_the_code(client: httpx.AsyncClient, outbox: Outbox) -> None:
    await start(client)
    code = code_in(outbox)
    for left in (4, 3, 2, 1):
        response = await client.post(
            "/auth/signup/verify", json={"email": EMAIL, "code": wrong(code)}
        )
        assert response.status_code == 400
        assert f"{left} attempt" in response.json()["detail"]
    last = await client.post("/auth/signup/verify", json={"email": EMAIL, "code": wrong(code)})
    assert "Ask for a new one" in last.json()["detail"]
    # Even the right code is refused now.
    right = await client.post("/auth/signup/verify", json={"email": EMAIL, "code": code})
    assert right.status_code == 400


async def test_expired_code_is_refused(
    client: httpx.AsyncClient, outbox: Outbox, sessionmaker: async_sessionmaker[AsyncSession]
) -> None:
    await start(client)
    async with sessionmaker() as session:
        await session.execute(
            update(EmailVerification).values(expires_at=datetime.now(UTC) - timedelta(seconds=1))
        )
        await session.commit()
    response = await client.post(
        "/auth/signup/verify", json={"email": EMAIL, "code": code_in(outbox)}
    )
    assert response.status_code == 400


async def test_new_code_supersedes_old_one(
    client: httpx.AsyncClient, outbox: Outbox, sessionmaker: async_sessionmaker[AsyncSession]
) -> None:
    await start(client)
    first = code_in(outbox)
    await expire_cooldown(sessionmaker)
    assert (await start(client)).status_code == 202
    second = code_in(outbox)
    if first != second:
        old = await client.post("/auth/signup/verify", json={"email": EMAIL, "code": first})
        assert old.status_code == 400
    new = await client.post("/auth/signup/verify", json={"email": EMAIL, "code": second})
    assert new.status_code == 200


async def test_resend_cooldown_and_hourly_cap(
    client: httpx.AsyncClient,
    outbox: Outbox,
    sessionmaker: async_sessionmaker[AsyncSession],
    settings: Settings,
) -> None:
    assert (await start(client)).status_code == 202
    too_soon = await start(client)
    assert too_soon.status_code == 429
    assert 0 < int(too_soon.headers["Retry-After"]) <= settings.signup_resend_cooldown_seconds + 1

    for _ in range(settings.signup_max_codes_per_email_per_hour - 1):
        await expire_cooldown(sessionmaker)
        assert (await start(client)).status_code == 202
    await expire_cooldown(sessionmaker)
    capped = await start(client)
    assert capped.status_code == 429
    assert len(outbox.sent) == settings.signup_max_codes_per_email_per_hour


async def test_per_ip_cap(client: httpx.AsyncClient, settings: Settings, outbox: Outbox) -> None:
    for i in range(settings.signup_max_codes_per_ip_per_hour):
        assert (await start(client, f"person{i}@example.com")).status_code == 202
    assert (await start(client, "one-more@example.com")).status_code == 429
    assert len(outbox.sent) == settings.signup_max_codes_per_ip_per_hour


async def test_weak_password_can_be_retried(client: httpx.AsyncClient, outbox: Outbox) -> None:
    await start(client)
    verified = await client.post(
        "/auth/signup/verify", json={"email": EMAIL, "code": code_in(outbox)}
    )
    token = verified.json()["signup_token"]
    body = {"signup_token": token, "full_name": "N P"}
    weak = await client.post("/auth/signup/complete", json={**body, "password": "short"})
    assert weak.status_code == 422
    assert "at least 12" in weak.json()["detail"]
    ok = await client.post("/auth/signup/complete", json={**body, "password": NEW_PASSWORD})
    assert ok.status_code == 201


async def test_signup_can_be_disabled(client: httpx.AsyncClient, settings: Settings) -> None:
    settings.signup_enabled = False
    assert (await start(client)).status_code == 404


@pytest.mark.parametrize(
    "body",
    [
        {"email": "not-an-email"},
        {"email": "a@b"},
        {"email": "x" * 250 + "@example.com"},
    ],
)
async def test_malformed_email_rejected(client: httpx.AsyncClient, body: dict[str, str]) -> None:
    assert (await client.post("/auth/signup/code", json=body)).status_code == 422
