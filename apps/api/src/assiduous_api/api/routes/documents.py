"""Upload documents and review what the ingestion agents found."""

import asyncio
from datetime import UTC, datetime
from typing import Annotated
from uuid import UUID

from fastapi import (
    APIRouter,
    Depends,
    File,
    HTTPException,
    Path,
    Query,
    Response,
    UploadFile,
    status,
)
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from assiduous_api.api.deps import (
    CompanyDep,
    CurrentUser,
    EditorUser,
    HeavyGate,
    QueueDep,
    SessionDep,
    SettingsDep,
    StorageDep,
)
from assiduous_api.api.schemas import DocumentDetail, DocumentOut, EventOut, FactOut, ResolvedFact
from assiduous_api.models import AgentEvent, Company, Document, DocumentStatus, ExtractedFact
from assiduous_api.services import jobs
from assiduous_api.services.consolidation import consolidate
from docproc import InvalidPdfError, highlighted_page, inspect_pdf

router = APIRouter(tags=["documents"])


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
    gate: HeavyGate,
    file: Annotated[UploadFile, File()],
) -> DocumentOut:
    max_bytes = settings.max_upload_mb * 1024 * 1024
    await jobs.check_room(session, user.organisation_id, settings.max_waiting_jobs_per_organisation)
    await session.commit()  # frees the connection while the file is read
    # The upload is on disk until here; only the files inside the gate are in memory.
    async with gate.enter():
        data = await file.read(max_bytes + 1)
        try:
            info = await asyncio.to_thread(
                inspect_pdf, data, max_bytes=max_bytes, max_pages=settings.max_upload_pages
            )
        except InvalidPdfError as exc:
            raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, str(exc)) from exc

        existing = await session.scalar(
            select(Document.id).where(
                Document.company_id == company.id, Document.sha256 == info.sha256
            )
        )
        if existing is not None:
            raise _already_uploaded()
        key = storage.new_key(".pdf")
        await asyncio.to_thread(storage.save, key, data)
        del data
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
    try:
        await session.flush()
    except IntegrityError as exc:  # the same file, uploaded by two people at once
        await session.rollback()
        await asyncio.to_thread(storage.delete, key)
        raise _already_uploaded() from exc
    await jobs.submit(session, user.organisation_id, document_id=document.id)
    await session.commit()
    await jobs.ring(queue)
    return DocumentOut.model_validate(document)


def _already_uploaded() -> HTTPException:
    return HTTPException(status.HTTP_409_CONFLICT, "This file is already uploaded")


@router.get("/companies/{company_id}/documents")
async def list_documents(company: CompanyDep, session: SessionDep) -> list[DocumentOut]:
    rows = await session.scalars(
        select(Document).where(Document.company_id == company.id).order_by(Document.created_at)
    )
    documents = [DocumentOut.model_validate(d) for d in rows]
    if any(d.status is DocumentStatus.UPLOADED for d in documents):
        ahead = await jobs.jobs_ahead(session)
        for d in documents:
            d.jobs_ahead = ahead.get(d.id)
    return documents


@router.get("/documents/{document_id}")
async def document_detail(document: DocumentDep) -> DocumentDetail:
    return DocumentDetail.model_validate(document)


_PDF = "application/pdf"
_PNG = "image/png"
# Private: the browser may reuse a page image while the reviewer clicks between sources.
_PRIVATE_CACHE = "private, max-age=300"


def _ascii_filename(name: str) -> str:
    safe = "".join(
        ch if ch.isascii() and ch.isprintable() and ch not in '"\\' else "_" for ch in name
    )
    return safe or "document.pdf"


@router.get(
    "/documents/{document_id}/file",
    response_class=Response,
    responses={200: {"content": {_PDF: {}}, "description": "The uploaded PDF"}},
)
async def document_file(document: DocumentDep, storage: StorageDep) -> Response:
    """The original PDF, shown inline so a citation can open it at its page (``#page=N``)."""
    data = await asyncio.to_thread(storage.read, document.storage_key)
    return Response(
        content=data,
        media_type=_PDF,
        headers={
            "Content-Disposition": f'inline; filename="{_ascii_filename(document.filename)}"',
            "Cache-Control": _PRIVATE_CACHE,
        },
    )


@router.get(
    "/documents/{document_id}/pages/{page}/preview",
    response_class=Response,
    responses={
        200: {"content": {_PNG: {}}, "description": "The page with the quoted row marked"},
        404: {"description": "No such page"},
    },
)
async def page_preview(  # noqa: PLR0917 - FastAPI dependencies
    document: DocumentDep,
    session: SessionDep,
    storage: StorageDep,
    gate: HeavyGate,
    page: Annotated[int, Path(ge=1)],
    quote: Annotated[str, Query(max_length=2000)] = "",
) -> Response:
    """One page as an image, with the row a cited figure was read from marked in yellow.

    Scanned pages are OCR'd on the fly to find the row, which takes a second or two.
    """
    if document.page_count is None or page > document.page_count:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Page not found")
    await session.commit()  # frees the connection while the page is drawn
    async with gate.enter():
        data = await asyncio.to_thread(storage.read, document.storage_key)
        png, found = await asyncio.to_thread(highlighted_page, data, page, quote)
    return Response(
        content=png,
        media_type=_PNG,
        headers={"Cache-Control": _PRIVATE_CACHE, "X-Quote-Found": "true" if found else "false"},
    )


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
async def reprocess_document(  # noqa: PLR0917 - FastAPI dependencies
    document: DocumentDep,
    body: ReprocessRequest,
    user: EditorUser,
    session: SessionDep,
    settings: SettingsDep,
    queue: QueueDep,
) -> DocumentOut:
    """Run ingestion again, e.g. to restore a document the classifier discarded."""
    await session.refresh(document, with_for_update=True)  # two people may click at once
    if document.status in {DocumentStatus.UPLOADED, DocumentStatus.PROCESSING}:
        raise HTTPException(status.HTTP_409_CONFLICT, "Document is already being processed")
    await jobs.check_room(session, user.organisation_id, settings.max_waiting_jobs_per_organisation)
    document.status = DocumentStatus.UPLOADED
    document.error = None
    await jobs.submit(
        session,
        user.organisation_id,
        document_id=document.id,
        options={"force_relevant": body.force_relevant},
    )
    await session.commit()
    await jobs.ring(queue)
    return DocumentOut.model_validate(document)


@router.get("/companies/{company_id}/facts")
async def company_facts(company: CompanyDep, session: SessionDep) -> list[ResolvedFact]:
    """One value per line item and period across all documents, with disagreements listed."""
    return await consolidate(session, company.id)
