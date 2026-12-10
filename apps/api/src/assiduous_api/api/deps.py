"""Shared FastAPI dependencies: settings, DB session, current user, storage and job queue."""

from typing import Annotated, Any, Protocol
from uuid import UUID

from fastapi import Depends, HTTPException, Request, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy.ext.asyncio import AsyncSession

from assiduous_api.core.config import Settings, get_settings
from assiduous_api.core.security import InvalidTokenError, decode_access_token
from assiduous_api.db.session import get_session
from assiduous_api.models import Company, User, UserRole
from assiduous_api.services.storage import LocalStorage, Storage

SessionDep = Annotated[AsyncSession, Depends(get_session)]
SettingsDep = Annotated[Settings, Depends(get_settings)]

_bearer = HTTPBearer(auto_error=False)
_UNAUTHORIZED = HTTPException(
    status.HTTP_401_UNAUTHORIZED,
    "Not authenticated",
    headers={"WWW-Authenticate": "Bearer"},
)


async def get_current_user(
    session: SessionDep,
    settings: SettingsDep,
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(_bearer)],
) -> User:
    if credentials is None:
        raise _UNAUTHORIZED
    try:
        user_id = decode_access_token(credentials.credentials, settings)
    except InvalidTokenError as exc:
        raise _UNAUTHORIZED from exc
    user = await session.get(User, user_id)
    if user is None or not user.is_active:
        raise _UNAUTHORIZED
    return user


CurrentUser = Annotated[User, Depends(get_current_user)]


async def require_editor(user: CurrentUser) -> User:
    """Viewers can read; only analysts and admins can upload or change data."""
    if user.role not in {UserRole.ADMIN, UserRole.ANALYST}:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Read-only account")
    return user


EditorUser = Annotated[User, Depends(require_editor)]


async def get_company(company_id: UUID, user: CurrentUser, session: SessionDep) -> Company:
    """Load a company the caller's organisation owns. Other tenants' ids look like 404s."""
    company = await session.get(Company, company_id)
    if company is None or company.organisation_id != user.organisation_id:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Company not found")
    return company


CompanyDep = Annotated[Company, Depends(get_company)]


def get_storage(settings: SettingsDep) -> Storage:
    return LocalStorage(settings.storage_dir)


StorageDep = Annotated[Storage, Depends(get_storage)]


class JobQueue(Protocol):
    async def enqueue_job(self, function: str, *args: Any, **kwargs: Any) -> Any: ...


def get_queue(request: Request) -> JobQueue:
    queue: JobQueue = request.app.state.queue
    return queue


QueueDep = Annotated[JobQueue, Depends(get_queue)]
