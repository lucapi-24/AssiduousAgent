"""Run the ingestion pipeline for one stored document and persist everything it produced."""

import asyncio
from collections.abc import Awaitable, Callable
from dataclasses import asdict
from datetime import UTC, date, datetime
from typing import Any
from uuid import UUID

import structlog
from sqlalchemy import delete
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from agents.ingestion import (
    EXTRACTION_VERSION,
    IngestionConfig,
    IngestionResult,
    ingest_document,
)
from agents.llm import StructuredLLM
from assiduous_api.models import (
    AgentEvent,
    Document,
    DocumentPage,
    DocumentStatus,
    ExtractedFact,
)
from assiduous_api.services.storage import Storage

log = structlog.get_logger()
MAX_ERROR_CHARS = 2000


def _date(value: str | None) -> date | None:
    try:
        return date.fromisoformat(value) if value else None
    except ValueError:
        return None


def _persist(session: AsyncSession, document: Document, result: IngestionResult) -> None:
    labels = {p.page_number: p for p in result.triage.pages} if result.triage else {}
    for page in result.pages:
        label = labels.get(page.page_number)
        session.add(
            DocumentPage(
                document_id=document.id,
                page_number=page.page_number,
                text=page.text,
                has_text_layer=page.has_text_layer,
                ocr_used=page.ocr_used,
                categories=[c.value for c in label.categories] if label else [],
                parent_company_only=label.parent_company_only if label else False,
            )
        )
    for vf in result.facts:
        f = vf.fact
        session.add(
            ExtractedFact(
                document_id=document.id,
                page_number=f.page_number,
                kind=f.kind.value,
                statement=f.statement.value,
                canonical_key=f.canonical_key.value,
                label=f.label,
                period_end=_date(f.period_end),
                period_months=f.period_months,
                printed_value=f.value[:50] if f.value else None,
                value=vf.amount,
                unit=f.unit[:10],
                scale=f.scale.value,
                quote=f.quote,
                text=f.text,
                verification=vf.status,
            )
        )
    c = result.classification
    document.document_type = c.document_type
    document.classification = c.model_dump(mode="json")
    document.checks = [
        {**asdict(check), "difference": str(check.difference)} for check in result.checks
    ]
    document.llm_usage = [asdict(u) for u in result.usage]
    document.status = DocumentStatus.DISCARDED if result.discarded else DocumentStatus.PROCESSED
    document.processed_at = datetime.now(UTC)
    document.extraction_version = EXTRACTION_VERSION


async def _nothing(_session: AsyncSession) -> None:
    """Used when a document is read outside the queue (tests)."""


async def run_ingestion(
    document_id: UUID,
    *,
    sessionmaker: async_sessionmaker[AsyncSession],
    storage: Storage,
    llm: StructuredLLM,
    config: IngestionConfig,
    force_relevant: bool = False,
    finish: Callable[[AsyncSession], Awaitable[None]] = _nothing,
) -> None:
    """Read one document. ``finish`` closes its job in the transaction that saves the result."""
    async with sessionmaker() as session:
        document = await session.get(Document, document_id)
        if document is None:
            log.warning("ingestion.document_missing", document_id=str(document_id))
            return
        bound = log.bind(document_id=str(document_id))
        document.status = DocumentStatus.PROCESSING
        document.error = None
        # A re-run replaces earlier output; the event log keeps the history.
        await session.execute(delete(DocumentPage).where(DocumentPage.document_id == document_id))
        await session.execute(delete(ExtractedFact).where(ExtractedFact.document_id == document_id))
        await session.commit()

        async def on_event(kind: str, payload: dict[str, Any]) -> None:
            session.add(AgentEvent(document_id=document_id, type=kind, payload=payload))
            await session.commit()
            bound.info(f"ingestion.{kind}", **payload)

        await on_event("started", {"force_relevant": force_relevant})
        try:
            pdf = await asyncio.to_thread(storage.read, document.storage_key)
            result = await ingest_document(
                pdf, llm, config, on_event, force_relevant=force_relevant
            )
        except Exception as exc:
            await session.rollback()
            await finish(session)
            document.status = DocumentStatus.FAILED
            document.error = f"{type(exc).__name__}: {exc}"[:MAX_ERROR_CHARS]
            session.add(
                AgentEvent(
                    document_id=document_id, type="failed", payload={"error": document.error}
                )
            )
            await session.commit()
            bound.exception("ingestion.failed")
            return

        await finish(session)
        _persist(session, document, result)
        session.add(
            AgentEvent(
                document_id=document_id, type="completed", payload={"status": document.status.value}
            )
        )
        await session.commit()
