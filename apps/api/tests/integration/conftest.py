"""Fixtures for tests against a real Postgres (migrated to head). Run: pytest -m integration."""

from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any
from uuid import uuid4

import httpx
import pytest
from pydantic import SecretStr
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

from assiduous_api.api.routes.auth import email_sender
from assiduous_api.core.config import Settings, get_settings
from assiduous_api.core.security import create_access_token, hash_password
from assiduous_api.db.session import get_session
from assiduous_api.main import create_app
from assiduous_api.models import Organisation, User, UserRole
from assiduous_api.services.email import OutgoingEmail

FIXTURES = Path(__file__).parents[4] / "packages" / "docproc" / "tests" / "fixtures"
PASSWORD = "a-long-test-password"  # noqa: S105


class FakeQueue:
    def __init__(self) -> None:
        self.jobs: list[tuple[str, tuple[Any, ...], dict[str, Any]]] = []

    async def enqueue_job(self, function: str, *args: Any, **kwargs: Any) -> None:
        self.jobs.append((function, args, kwargs))


@pytest.fixture
def settings(tmp_path: Path) -> Settings:
    base = get_settings()
    return base.model_copy(
        update={"environment": "test", "storage_dir": tmp_path, "jwt_secret": SecretStr("t" * 64)}
    )


@pytest.fixture
async def sessionmaker(settings: Settings) -> AsyncIterator[async_sessionmaker[AsyncSession]]:
    engine = create_async_engine(str(settings.database_url), poolclass=NullPool)
    maker = async_sessionmaker(engine, expire_on_commit=False)
    yield maker
    async with engine.begin() as conn:
        await conn.execute(
            text("TRUNCATE organisations, users, companies, documents, email_verifications CASCADE")
        )
    await engine.dispose()


class Outbox:
    """Collects e-mails instead of sending them."""

    def __init__(self) -> None:
        self.sent: list[OutgoingEmail] = []

    async def send(self, message: OutgoingEmail) -> None:
        self.sent.append(message)


@pytest.fixture
def outbox() -> Outbox:
    return Outbox()


@pytest.fixture
def queue() -> FakeQueue:
    return FakeQueue()


@pytest.fixture
async def client(
    settings: Settings,
    sessionmaker: async_sessionmaker[AsyncSession],
    queue: FakeQueue,
    outbox: Outbox,
) -> AsyncIterator[httpx.AsyncClient]:
    app = create_app(settings, queue=queue)
    app.state.queue = queue

    async def session_override() -> AsyncIterator[AsyncSession]:
        async with sessionmaker() as session:
            yield session

    app.dependency_overrides[get_session] = session_override
    app.dependency_overrides[get_settings] = lambda: settings
    app.dependency_overrides[email_sender] = lambda: outbox
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test/api/v1") as c:
        yield c


async def make_user(
    sessionmaker: async_sessionmaker[AsyncSession], role: UserRole = UserRole.ANALYST
) -> User:
    async with sessionmaker() as session:
        org = Organisation(name=f"Org {uuid4().hex[:6]}")
        session.add(org)
        await session.flush()
        user = User(
            organisation_id=org.id,
            email=f"{uuid4().hex[:8]}@example.com",
            full_name="Test User",
            role=role,
            hashed_password=hash_password(PASSWORD),
        )
        session.add(user)
        await session.commit()
        return user


def auth(user: User, settings: Settings) -> dict[str, str]:
    return {"Authorization": f"Bearer {create_access_token(user.id, settings)}"}
