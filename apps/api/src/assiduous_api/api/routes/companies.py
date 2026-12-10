"""Companies being modelled, scoped to the caller's organisation."""

from fastapi import APIRouter, status
from sqlalchemy import select

from assiduous_api.api.deps import CompanyDep, CurrentUser, EditorUser, SessionDep
from assiduous_api.api.schemas import CompanyCreate, CompanyOut
from assiduous_api.models import Company

router = APIRouter(prefix="/companies", tags=["companies"])


@router.post("", status_code=status.HTTP_201_CREATED)
async def create_company(body: CompanyCreate, user: EditorUser, session: SessionDep) -> CompanyOut:
    company = Company(organisation_id=user.organisation_id, **body.model_dump())
    session.add(company)
    await session.commit()
    return CompanyOut.model_validate(company)


@router.get("")
async def list_companies(user: CurrentUser, session: SessionDep) -> list[CompanyOut]:
    rows = await session.scalars(
        select(Company)
        .where(Company.organisation_id == user.organisation_id)
        .order_by(Company.name)
    )
    return [CompanyOut.model_validate(c) for c in rows]


@router.get("/{company_id}")
async def get_company(company: CompanyDep) -> CompanyOut:
    return CompanyOut.model_validate(company)
