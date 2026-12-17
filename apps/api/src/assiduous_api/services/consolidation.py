"""Pick one value per line item and period across a company's documents."""

from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from agents.ingestion import DocumentType, VerifiedFact, reconcile
from agents.ingestion import ExtractedFact as FactSchema
from agents.ingestion.schemas import CanonicalKey, FactKind, Statement
from agents.ingestion.verify import SourcedFact
from assiduous_api.api.schemas import FactOut, ResolvedFact
from assiduous_api.models import Document, DocumentStatus, ExtractedFact
from docproc import Scale


def fact_schema(row: ExtractedFact) -> FactSchema:
    """The extraction schema of a stored fact, as the agents and verification use it."""
    return FactSchema(
        kind=FactKind(row.kind),
        statement=Statement(row.statement),
        canonical_key=CanonicalKey(row.canonical_key),
        label=row.label,
        period_end=row.period_end.isoformat() if row.period_end else None,
        period_months=row.period_months,
        value=row.printed_value,
        unit=row.unit,
        scale=Scale(row.scale),
        page_number=row.page_number,
        quote=row.quote,
        text=row.text,
    )


def _to_sourced(row: ExtractedFact, document_type: DocumentType) -> SourcedFact:
    schema = fact_schema(row)
    return SourcedFact(row.id, document_type, VerifiedFact(schema, row.verification, row.value))


async def consolidate(session: AsyncSession, company_id: UUID) -> list[ResolvedFact]:
    rows = (
        await session.execute(
            select(ExtractedFact, Document.document_type)
            .join(Document)
            .where(
                Document.company_id == company_id,
                Document.status == DocumentStatus.PROCESSED,
                Document.archived_at.is_(None),
                ExtractedFact.value.is_not(None),
            )
        )
    ).all()
    by_id = {fact.id: fact for fact, _ in rows}
    sourced = [_to_sourced(fact, doc_type or DocumentType.OTHER) for fact, doc_type in rows]
    resolved = []
    for r in reconcile(sourced):
        chosen = by_id[r.chosen.source_id]
        assert chosen.value is not None  # noqa: S101 - filtered in the query
        resolved.append(
            ResolvedFact(
                canonical_key=r.key.value,
                period_end=r.period_end,
                period_months=r.period_months,
                value=chosen.value,
                source=FactOut.model_validate(chosen),
                conflicts=[FactOut.model_validate(by_id[c.source_id]) for c in r.conflicting],
            )
        )
    return sorted(
        resolved, key=lambda x: (x.canonical_key, x.period_end or "", x.period_months or 0)
    )
