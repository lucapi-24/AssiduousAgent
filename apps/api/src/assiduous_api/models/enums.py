"""Enumerations shared by the data model."""

from enum import StrEnum

from agents import StageName

__all__ = [
    "DocumentStatus",
    "JobKind",
    "JobStatus",
    "RunStatus",
    "Scenario",
    "StageName",
    "UserRole",
    "VerificationPurpose",
]


class UserRole(StrEnum):
    ADMIN = "admin"  # manages the organisation and its users
    ANALYST = "analyst"  # runs pipelines, reviews and overrides
    VIEWER = "viewer"  # read-only (e.g. board member, investor)


class DocumentStatus(StrEnum):
    UPLOADED = "uploaded"
    PROCESSING = "processing"
    PROCESSED = "processed"
    DISCARDED = "discarded"  # classified as not relevant; can be restored by a person
    FAILED = "failed"


class JobKind(StrEnum):
    DOCUMENT = "document"  # read one uploaded PDF: minutes, and the memory-hungry one (OCR)
    STAGE = "stage"  # run one stage of a plan: seconds to a minute, mostly waiting for the model


class JobStatus(StrEnum):
    WAITING = "waiting"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"
    CANCELLED = "cancelled"  # superseded by a newer change before it finished


class RunStatus(StrEnum):
    PENDING = "pending"
    RUNNING = "running"
    AWAITING_REVIEW = "awaiting_review"
    APPROVED = "approved"
    FAILED = "failed"
    CANCELLED = "cancelled"
    STALE = "stale"  # an earlier stage changed after this one ran; it must run again


class Scenario(StrEnum):
    BASE = "base"
    UPSIDE = "upside"
    DOWNSIDE = "downside"


class VerificationPurpose(StrEnum):
    SIGNUP = "signup"  # prove ownership of an e-mail before an account is created
