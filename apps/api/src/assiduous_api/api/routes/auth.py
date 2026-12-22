"""Login and self-service sign-up (e-mail -> code -> password). Tokens are short-lived."""

import asyncio
from datetime import UTC, datetime
from typing import Annotated, NoReturn

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Request, status
from sqlalchemy import func, select

from assiduous_api.api.deps import LimiterDep, PasswordGate, SessionDep, SettingsDep
from assiduous_api.api.schemas import (
    LoginRequest,
    SignupCodeRequest,
    SignupCodeResponse,
    SignupCompleteRequest,
    SignupVerifyRequest,
    SignupVerifyResponse,
    TokenResponse,
)
from assiduous_api.core.config import Settings
from assiduous_api.core.security import (
    WeakPasswordError,
    create_access_token,
    hash_password,
    verify_password,
)
from assiduous_api.models import User
from assiduous_api.services import signup
from assiduous_api.services.email import EmailSender, get_email_sender, send_safely

router = APIRouter(prefix="/auth", tags=["auth"])

# Verifying against a dummy hash when the user does not exist keeps response times equal,
# so the endpoint does not reveal which e-mails have accounts.
_DUMMY_HASH = hash_password("timing-equaliser")
_LOGIN_WINDOW_S = 15 * 60


@router.post("/login")
async def login(  # noqa: PLR0917 - FastAPI dependencies
    body: LoginRequest,
    request: Request,
    session: SessionDep,
    settings: SettingsDep,
    limiter: LimiterDep,
    gate: PasswordGate,
) -> TokenResponse:
    ip = request.client.host if request.client else "unknown"
    # Per address and account together: guessing from elsewhere cannot lock the owner out.
    account = f"login:{ip}:{body.email.lower()}"
    await limiter.hit(
        f"login:{ip}", limit=settings.login_attempts_per_ip_per_15_minutes, window_s=_LOGIN_WINDOW_S
    )
    await limiter.hit(
        account, limit=settings.login_attempts_per_account_per_15_minutes, window_s=_LOGIN_WINDOW_S
    )
    user = await session.scalar(select(User).where(func.lower(User.email) == body.email.lower()))
    await session.commit()  # frees the connection during the check
    # Off the event loop: the check is slow on purpose and would hold up everybody else.
    async with gate.enter():
        valid = await asyncio.to_thread(
            verify_password, body.password, user.hashed_password if user else _DUMMY_HASH
        )
    if user is None or not valid or not user.is_active:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Invalid e-mail or password")
    await limiter.reset(account)
    return TokenResponse(access_token=create_access_token(user.id, settings))


# --- Sign-up ----------------------------------------------------------------------------------


def require_signup_enabled(settings: SettingsDep) -> Settings:
    if not settings.signup_enabled:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Not Found")
    return settings


SignupSettings = Annotated[Settings, Depends(require_signup_enabled)]


def email_sender(settings: SettingsDep) -> EmailSender:
    return get_email_sender(settings)


EmailSenderDep = Annotated[EmailSender, Depends(email_sender)]


def _fail(error: signup.SignupError) -> NoReturn:
    if isinstance(error, signup.RateLimitedError):
        raise HTTPException(
            status.HTTP_429_TOO_MANY_REQUESTS,
            str(error),
            headers={"Retry-After": str(error.retry_after_seconds)},
        ) from error
    if isinstance(error, signup.InvalidCodeError) and error.attempts_left > 0:
        left = error.attempts_left
        detail = f"{error} {left} attempt{'s' if left != 1 else ''} left."
        raise HTTPException(status.HTTP_400_BAD_REQUEST, detail) from error
    if isinstance(error, signup.EmailTakenError):
        raise HTTPException(status.HTTP_409_CONFLICT, str(error)) from error
    raise HTTPException(status.HTTP_400_BAD_REQUEST, str(error)) from error


@router.post("/signup/code", status_code=status.HTTP_202_ACCEPTED)
async def request_signup_code(  # noqa: PLR0917 - FastAPI dependencies
    body: SignupCodeRequest,
    request: Request,
    background: BackgroundTasks,
    session: SessionDep,
    settings: SignupSettings,
    sender: EmailSenderDep,
) -> SignupCodeResponse:
    """E-mail a 6-digit code. The answer is the same whether or not the address is taken."""
    ip = request.client.host if request.client else None
    try:
        result = await signup.request_code(session, settings, body.email, ip, datetime.now(UTC))
    except signup.SignupError as error:
        _fail(error)
    background.add_task(send_safely, sender, result.email)
    return SignupCodeResponse(
        expires_in_seconds=result.expires_in_seconds,
        resend_after_seconds=settings.signup_resend_cooldown_seconds,
    )


@router.post("/signup/verify")
async def verify_signup_code(
    body: SignupVerifyRequest, session: SessionDep, settings: SignupSettings
) -> SignupVerifyResponse:
    try:
        token = await signup.check_code(session, settings, body.email, body.code, datetime.now(UTC))
    except signup.SignupError as error:
        _fail(error)
    return SignupVerifyResponse(signup_token=token)


@router.post("/signup/complete", status_code=status.HTTP_201_CREATED)
async def complete_signup(
    body: SignupCompleteRequest,
    session: SessionDep,
    settings: SignupSettings,
    gate: PasswordGate,
) -> TokenResponse:
    """Set the password: creates the organisation and its first (admin) user, then signs in."""
    try:
        async with gate.enter():
            user = await signup.complete_signup(
                session,
                settings,
                token=body.signup_token,
                full_name=body.full_name,
                password=body.password,
                now=datetime.now(UTC),
            )
    except WeakPasswordError as error:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, str(error)) from error
    except signup.SignupError as error:
        _fail(error)
    return TokenResponse(access_token=create_access_token(user.id, settings))
