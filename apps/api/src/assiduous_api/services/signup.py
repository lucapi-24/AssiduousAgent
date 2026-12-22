"""Self-service sign-up: e-mail -> one-time code -> password -> account.

Security properties:

* The answer to "send me a code" never depends on whether the address has an account:
  registered addresses get an "you already have an account" e-mail instead of a code.
* Codes are random 6-digit numbers stored only as a keyed hash (HMAC), expire after
  ``signup_code_ttl_minutes`` and allow ``signup_code_max_attempts`` guesses. A new code
  supersedes the previous one.
* Sends are rate limited per address (cooldown and hourly cap) and per client IP.
* The right code yields a short-lived signup token, which creates one account only once.
"""

import asyncio
from dataclasses import dataclass
from datetime import datetime, timedelta
from uuid import uuid4

from sqlalchemy import func, select, text, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from assiduous_api.core.config import Settings
from assiduous_api.core.security import (
    InvalidTokenError,
    SignupClaims,
    check_password_policy,
    create_signup_token,
    decode_signup_token,
    generate_code,
    hash_code,
    hash_password,
    verify_code,
)
from assiduous_api.models import (
    EmailVerification,
    Organisation,
    User,
    UserRole,
    VerificationPurpose,
)
from assiduous_api.services.email import (
    OutgoingEmail,
    account_exists_email,
    signup_code_email,
)

# Never equal to a hex HMAC digest: rows for registered addresses can't be verified.
_UNMATCHABLE_HASH = "-"
_HOUR = timedelta(hours=1)


class SignupError(Exception):
    """Base class; ``str(error)`` is safe to show to the person signing up."""


class RateLimitedError(SignupError):
    def __init__(self, retry_after_seconds: int) -> None:
        super().__init__("Too many codes requested. Please wait before asking for another.")
        self.retry_after_seconds = max(1, retry_after_seconds)


class InvalidCodeError(SignupError):
    def __init__(self, attempts_left: int) -> None:
        message = (
            "That code is not right."
            if attempts_left > 0
            else "The code is invalid or has expired. Ask for a new one."
        )
        super().__init__(message)
        self.attempts_left = attempts_left


class InvalidSignupTokenError(SignupError):
    def __init__(self) -> None:
        super().__init__("Your sign-up session has expired. Please start again.")


class EmailTakenError(SignupError):
    def __init__(self) -> None:
        super().__init__("An account with this e-mail already exists. Please sign in.")


def normalise_email(email: str) -> str:
    return email.strip().lower()


def workspace_name(full_name: str) -> str:
    """Name of the organisation opened for a new person, within the column's 200 characters."""
    suffix = "'s workspace"
    return full_name.strip()[: 200 - len(suffix)] + suffix


@dataclass(frozen=True)
class CodeRequested:
    email: OutgoingEmail
    expires_in_seconds: int


async def _check_rate_limits(
    session: AsyncSession, settings: Settings, email: str, ip: str | None, now: datetime
) -> None:
    since = now - _HOUR
    by_email = select(EmailVerification.created_at).where(
        EmailVerification.email == email,
        EmailVerification.purpose == VerificationPurpose.SIGNUP,
        EmailVerification.created_at > since,
    )
    sent = sorted((await session.scalars(by_email)).all())
    if sent:
        cooldown_ends = sent[-1] + timedelta(seconds=settings.signup_resend_cooldown_seconds)
        if cooldown_ends > now:
            raise RateLimitedError(int((cooldown_ends - now).total_seconds()) + 1)
        if len(sent) >= settings.signup_max_codes_per_email_per_hour:
            raise RateLimitedError(int((sent[0] + _HOUR - now).total_seconds()) + 1)
    if ip:
        oldest_and_count = select(func.min(EmailVerification.created_at), func.count()).where(
            EmailVerification.requester_ip == ip, EmailVerification.created_at > since
        )
        oldest, count = (await session.execute(oldest_and_count)).one()
        if count >= settings.signup_max_codes_per_ip_per_hour:
            raise RateLimitedError(int((oldest + _HOUR - now).total_seconds()) + 1)


async def request_code(
    session: AsyncSession, settings: Settings, email: str, ip: str | None, now: datetime
) -> CodeRequested:
    """Record a new code for ``email`` and return the e-mail to send (after the response)."""
    email = normalise_email(email)
    # Serialise requests for one address so concurrent calls can't skip the rate limits.
    await session.execute(text("SELECT pg_advisory_xact_lock(hashtext(:key))"), {"key": email})
    await _check_rate_limits(session, settings, email, ip, now)

    await session.execute(
        update(EmailVerification)
        .where(
            EmailVerification.email == email,
            EmailVerification.purpose == VerificationPurpose.SIGNUP,
            EmailVerification.consumed_at.is_(None),
        )
        .values(consumed_at=now)
    )
    registered = await session.scalar(select(User.id).where(func.lower(User.email) == email))
    verification_id = uuid4()
    ttl = timedelta(minutes=settings.signup_code_ttl_minutes)
    if registered:
        code_hash = _UNMATCHABLE_HASH
        message = account_exists_email(email)
    else:
        code = generate_code()
        code_hash = hash_code(code, salt=str(verification_id), settings=settings)
        message = signup_code_email(email, code, settings.signup_code_ttl_minutes)
    session.add(
        EmailVerification(
            id=verification_id,
            email=email,
            purpose=VerificationPurpose.SIGNUP,
            code_hash=code_hash,
            expires_at=now + ttl,
            attempts=0,
            requester_ip=ip,
            created_at=now,
            updated_at=now,
        )
    )
    await session.commit()
    return CodeRequested(email=message, expires_in_seconds=int(ttl.total_seconds()))


async def check_code(
    session: AsyncSession, settings: Settings, email: str, code: str, now: datetime
) -> str:
    """Return a signup token if ``code`` is the live code for ``email``."""
    email = normalise_email(email)
    verification = await session.scalar(
        select(EmailVerification)
        .where(
            EmailVerification.email == email,
            EmailVerification.purpose == VerificationPurpose.SIGNUP,
            EmailVerification.consumed_at.is_(None),
            EmailVerification.verified_at.is_(None),
        )
        .order_by(EmailVerification.created_at.desc())
        .limit(1)
        .with_for_update()
    )
    max_attempts = settings.signup_code_max_attempts
    if (
        verification is None
        or verification.expires_at <= now
        or verification.attempts >= max_attempts
    ):
        await session.rollback()
        raise InvalidCodeError(attempts_left=0)

    verification.attempts += 1
    if not verify_code(code, verification.code_hash, salt=str(verification.id), settings=settings):
        await session.commit()
        raise InvalidCodeError(attempts_left=max_attempts - verification.attempts)

    verification.verified_at = now
    await session.commit()
    claims = SignupClaims(verification_id=verification.id, email=email)
    return create_signup_token(claims, settings, now=now)


async def complete_signup(
    session: AsyncSession,
    settings: Settings,
    *,
    token: str,
    full_name: str,
    password: str,
    now: datetime,
) -> User:
    """Create the person's own organisation and its admin user. The token works once.

    The organisation is only the tenant that owns the data, so nobody is asked for it: the
    companies to model are added inside the app, as many as needed.
    """
    try:
        claims = decode_signup_token(token, settings)
    except InvalidTokenError as exc:
        raise InvalidSignupTokenError from exc
    verification = await session.get(
        EmailVerification, claims.verification_id, with_for_update=True
    )
    if (
        verification is None
        or verification.email != claims.email
        or verification.verified_at is None
        or verification.consumed_at is not None
    ):
        await session.rollback()
        raise InvalidSignupTokenError

    check_password_policy(password, email=claims.email)  # raises WeakPasswordError
    if await session.scalar(select(User.id).where(func.lower(User.email) == claims.email)):
        await session.rollback()
        raise EmailTakenError

    organisation = Organisation(name=workspace_name(full_name))
    session.add(organisation)
    await session.flush()
    user = User(
        organisation_id=organisation.id,
        email=claims.email,
        full_name=full_name.strip(),
        role=UserRole.ADMIN,
        hashed_password=await asyncio.to_thread(hash_password, password),
    )
    session.add(user)
    verification.consumed_at = now
    try:
        await session.commit()
    except IntegrityError as exc:  # the same address signed up concurrently
        await session.rollback()
        raise EmailTakenError from exc
    return user
