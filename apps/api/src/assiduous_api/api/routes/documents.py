"""Upload documents and review what the ingestion agents found."""

import asyncio
from datetime import UTC, datetime
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, File, HTTPException, Query, UploadFile, status
from pydantic import BaseModel
from sqlalchemy import select

from assiduous_api.api.deps import (
    CompanyDep,
    CurrentUser,
    EditorUser,
    QueueDep,
    SessionDep,
    SettingsDep,
    StorageDep,
)
from assiduous_api.api.schemas import DocumentDetail, DocumentOut, EventOut, FactOut, ResolvedFact
from assiduous_api.models import AgentEvent, Company, Document, DocumentStatus, ExtractedFact
from assiduous_api.services.consolidation import consolidate
from docproc import InvalidPdfError, inspect_pdf

router = APIRouter(tags=["documents"])

INGEST_JOB = "ingest_document"


async def get_document(document_id: UUID, user: CurrentUser, session: SessionDep) -> Document:
    document = await session.scalar(
        select(Document)
        .join(Company)
        .where(Document.id == document_id, Company.organisation_id == user.organisation_id)
    )
    if document is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Document not found")
    return document


DocumentDep = Annotated[Document, Depends(get_document)]


@router.post(
    "/companies/{company_id}/documents",
    status_code=status.HTTP_202_ACCEPTED,
    responses={409: {"description": "Same file already uploaded"}, 422: {"description": "Bad PDF"}},
)
async def upload_document(
    *,
    company: CompanyDep,
    user: EditorUser,
    session: SessionDep,
    settings: SettingsDep,
    storage: StorageDep,
    queue: QueueDep,
    file: Annotated[UploadFile, File()],
) -> DocumentOut:
    max_bytes = settings.max_upload_mb * 1024 * 1024
    data = await file.read(max_bytes + 1)
    try:
        info = await asyncio.to_thread(
            inspect_pdf, data, max_bytes=max_bytes, max_pages=settings.max_upload_pages
        )
    except InvalidPdfError as exc:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, str(exc)) from exc

    existing = await session.scalar(
        select(Document.id).where(Document.company_id == company.id, Document.sha256 == info.sha256)
    )
    if existing is not None:
        raise HTTPException(status.HTTP_409_CONFLICT, f"Already uploaded as document {existing}")

    key = storage.new_key(".pdf")
    await asyncio.to_thread(storage.save, key, data)
    document = Document(
        company_id=company.id,
        uploaded_by_id=user.id,
        filename=(file.filename or "document.pdf")[:255],
        content_type="application/pdf",
        size_bytes=info.size_bytes,
        sha256=info.sha256,
        storage_key=key,
        page_count=info.page_count,
        status=DocumentStatus.UPLOADED,
    )
    session.add(document)
    await session.commit()
    await queue.enqueue_job(INGEST_JOB, str(document.id))
    return DocumentOut.model_validate(document)


@router.get("/companies/{company_id}/documents")
async def list_documents(company: CompanyDep, session: SessionDep) -> list[DocumentOut]:
    rows = await session.scalars(
        select(Document).where(Document.company_id == company.id).order_by(Document.created_at)
    )
    return [DocumentOut.model_validate(d) for d in rows]


@router.get("/documents/{document_id}")
async def document_detail(document: DocumentDep) -> DocumentDetail:
    return DocumentDetail.model_validate(document)


@router.get("/documents/{document_id}/facts")
async def document_facts(document: DocumentDep, session: SessionDep) -> list[FactOut]:
    rows = await session.scalars(
        select(ExtractedFact)
        .where(ExtractedFact.document_id == document.id)
        .order_by(ExtractedFact.page_number, ExtractedFact.canonical_key)
    )
    return [FactOut.model_validate(f) for f in rows]


@router.get("/documents/{document_id}/events")
async def document_events(
    document: DocumentDep,
    session: SessionDep,
    after: Annotated[int, Query(ge=0, description="Return events with a larger id")] = 0,
) -> list[EventOut]:
    rows = await session.scalars(
        select(AgentEvent)
        .where(AgentEvent.document_id == document.id, AgentEvent.id > after)
        .order_by(AgentEvent.id)
        .limit(500)
    )
    return [EventOut.model_validate(e) for e in rows]


class ArchiveRequest(BaseModel):
    archived: bool


@router.put("/documents/{document_id}/archived")
async def archive_document(
    document: DocumentDep, body: ArchiveRequest, _user: EditorUser, session: SessionDep
) -> DocumentOut:
    """Set a document aside (or bring it back). Plans read only documents that are not set
    aside; stages that already ran keep their results until they run again."""
    if body.archived and document.archived_at is None:
        document.archived_at = datetime.now(UTC)
    elif not body.archived:
        document.archived_at = None
    await session.commit()
    return DocumentOut.model_validate(document)


class ReprocessRequest(BaseModel):
    force_relevant: bool = False


@router.post("/documents/{document_id}/reprocess", status_code=status.HTTP_202_ACCEPTED)
async def reprocess_document(
    document: DocumentDep,
    body: ReprocessRequest,
    _user: EditorUser,
    session: SessionDep,
    queue: QueueDep,
) -> DocumentOut:
    """Run ingestion again, e.g. to restore a document the classifier discarded."""
    if document.status in {DocumentStatus.UPLOADED, DocumentStatus.PROCESSING}:
        raise HTTPException(status.HTTP_409_CONFLICT, "Document is already being processed")
    document.status = DocumentStatus.UPLOADED
    document.error = None
    await session.commit()
    await queue.enqueue_job(INGEST_JOB, str(document.id), force_relevant=body.force_relevant)
    return DocumentOut.model_validate(document)


@router.get("/companies/{company_id}/facts")
async def company_facts(company: CompanyDep, session: SessionDep) -> list[ResolvedFact]:
    """One value per line item and period across all documents, with disagreements listed."""
    return await consolidate(session, company.id)
