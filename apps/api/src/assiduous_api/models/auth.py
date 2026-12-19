"""One-time e-mail codes that prove a person controls an address."""

from datetime import datetime

from sqlalchemy import CheckConstraint, DateTime, Index, SmallInteger, String
from sqlalchemy.orm import Mapped, mapped_column

from assiduous_api.db.base import Base, Timestamps, UUIDPrimaryKey
from assiduous_api.models._types import pg_enum
from assiduous_api.models.enums import VerificationPurpose


class EmailVerification(UUIDPrimaryKey, Timestamps, Base):
    """A code sent to ``email``. Only a keyed hash of the code is stored.

    Lifecycle: created (code sent) -> ``verified_at`` (right code entered) -> ``consumed_at``
    (account created). A newer code for the same address supersedes older ones. Rows also
    serve as the send log that rate limits are counted on.
    """

    __tablename__ = "email_verifications"
    __table_args__ = (
        CheckConstraint("attempts >= 0", name="attempts_non_negative"),
        CheckConstraint("email = lower(email)", name="email_lowercase"),
        Index("ix_email_verifications_email_created", "email", "created_at"),
        Index("ix_email_verifications_ip_created", "requester_ip", "created_at"),
    )

    email: Mapped[str] = mapped_column(String(320))
    purpose: Mapped[VerificationPurpose] = mapped_column(
        pg_enum(VerificationPurpose, "verification_purpose")
    )
    code_hash: Mapped[str] = mapped_column(String(64))
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    attempts: Mapped[int] = mapped_column(SmallInteger, default=0)
    verified_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    consumed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # IPv6 text form is at most 45 characters.
    requester_ip: Mapped[str | None] = mapped_column(String(45))
