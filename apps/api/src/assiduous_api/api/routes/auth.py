"""Login. Returns a short-lived bearer token."""

from fastapi import APIRouter, HTTPException, status
from sqlalchemy import func, select

from assiduous_api.api.deps import SessionDep, SettingsDep
from assiduous_api.api.schemas import LoginRequest, TokenResponse
from assiduous_api.core.security import create_access_token, hash_password, verify_password
from assiduous_api.models import User

router = APIRouter(prefix="/auth", tags=["auth"])

# Verifying against a dummy hash when the user does not exist keeps response times equal,
# so the endpoint does not reveal which e-mails have accounts.
_DUMMY_HASH = hash_password("timing-equaliser")


@router.post("/login")
async def login(body: LoginRequest, session: SessionDep, settings: SettingsDep) -> TokenResponse:
    user = await session.scalar(select(User).where(func.lower(User.email) == body.email.lower()))
    valid = verify_password(body.password, user.hashed_password if user else _DUMMY_HASH)
    if user is None or not valid or not user.is_active:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Invalid e-mail or password")
    return TokenResponse(access_token=create_access_token(user.id, settings))
