import httpx
import pytest
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from agents.ingestion import EXTRACTION_VERSION, IngestionConfig
from agents.ingestion.schemas import (
    CanonicalKey,
    DocumentClassification,
    DocumentType,
    ExtractedFact,
    ExtractionResult,
    FactKind,
    PageCategory,
    PageLabel,
    PageTriage,
    Statement,
)
from agents.testing import FakeLLM
from assiduous_api.core.config import Settings
from assiduous_api.models import UserRole
from assiduous_api.services.ingestion import run_ingestion
from assiduous_api.services.jobs import claim_next
from assiduous_api.services.storage import LocalStorage
from docproc import Scale

from .conftest import FIXTURES, PASSWORD, FakeQueue, auth, make_user

pytestmark = pytest.mark.integration

COMPANY = {"name": "Senus PLC", "currency": "EUR", "fiscal_year_end_month": 6}


async def test_login(
    client: httpx.AsyncClient, sessionmaker: async_sessionmaker[AsyncSession]
) -> None:
    user = await make_user(sessionmaker)
    ok = await client.post("/auth/login", json={"email": user.email.upper(), "password": PASSWORD})
    assert ok.status_code == 200
    assert ok.json()["token_type"] == "bearer"  # noqa: S105
    bad = await client.post("/auth/login", json={"email": user.email, "password": "wrong"})
    assert bad.status_code == 401
    assert (await client.get("/companies")).status_code == 401


async def test_companies_are_isolated_between_organisations(
    client: httpx.AsyncClient, sessionmaker: async_sessionmaker[AsyncSession], settings: Settings
) -> None:
    alice, bob = await make_user(sessionmaker), await make_user(sessionmaker)
    created = await client.post("/companies", json=COMPANY, headers=auth(alice, settings))
    assert created.status_code == 201
    company_id = created.json()["id"]

    assert len((await client.get("/companies", headers=auth(alice, settings))).json()) == 1
    assert (await client.get("/companies", headers=auth(bob, settings))).json() == []
    other = await client.get(f"/companies/{company_id}", headers=auth(bob, settings))
    assert other.status_code == 404


async def test_viewer_cannot_upload(
    client: httpx.AsyncClient, sessionmaker: async_sessionmaker[AsyncSession], settings: Settings
) -> None:
    viewer = await make_user(sessionmaker, UserRole.VIEWER)
    response = await client.post("/companies", json=COMPANY, headers=auth(viewer, settings))
    assert response.status_code == 403


async def test_upload_validates_dedupes_and_enqueues(
    client: httpx.AsyncClient,
    sessionmaker: async_sessionmaker[AsyncSession],
    settings: Settings,
    queue: FakeQueue,
) -> None:
    user = await make_user(sessionmaker)
    headers = auth(user, settings)
    company_id = (await client.post("/companies", json=COMPANY, headers=headers)).json()["id"]
    url = f"/companies/{company_id}/documents"

    not_pdf = await client.post(
        url, files={"file": ("x.pdf", b"hello", "application/pdf")}, headers=headers
    )
    assert not_pdf.status_code == 422

    pdf = (FIXTURES / "senus_agm_2026.pdf").read_bytes()
    first = await client.post(
        url, files={"file": ("agm.pdf", pdf, "application/pdf")}, headers=headers
    )
    assert first.status_code == 202
    body = first.json()
    assert body["status"] == "uploaded"
    assert body["page_count"] == 3
    assert queue.jobs == [("wake", (), {})]
    claim = await claim_next(sessionmaker)
    assert claim is not None
    assert str(claim.target_id) == body["id"]

    again = await client.post(
        url, files={"file": ("copy.pdf", pdf, "application/pdf")}, headers=headers
    )
    assert again.status_code == 409


async def test_original_pdf_and_page_preview_with_the_quote_marked(
    client: httpx.AsyncClient, sessionmaker: async_sessionmaker[AsyncSession], settings: Settings
) -> None:
    user = await make_user(sessionmaker)
    headers = auth(user, settings)
    company_id = (await client.post("/companies", json=COMPANY, headers=headers)).json()["id"]
    pdf = (FIXTURES / "senus_agm_2026.pdf").read_bytes()
    document_id = (
        await client.post(
            f"/companies/{company_id}/documents",
            files={"file": ("Sénus AGM.pdf", pdf, "application/pdf")},
            headers=headers,
        )
    ).json()["id"]

    original = await client.get(f"/documents/{document_id}/file", headers=headers)
    assert original.status_code == 200
    assert original.content == pdf
    assert original.headers["content-type"] == "application/pdf"
    assert original.headers["content-disposition"] == 'inline; filename="S_nus AGM.pdf"'

    preview = await client.get(
        f"/documents/{document_id}/pages/1/preview",
        params={"quote": "AGM Statement"},
        headers=headers,
    )
    assert preview.status_code == 200
    assert preview.content.startswith(b"\x89PNG")
    assert preview.headers["x-quote-found"] == "true"

    missing = await client.get(f"/documents/{document_id}/pages/9/preview", headers=headers)
    assert missing.status_code == 404

    stranger = auth(await make_user(sessionmaker), settings)
    assert (await client.get(f"/documents/{document_id}/file", headers=stranger)).status_code == 404


def _scanned_script() -> FakeLLM:
    classification = DocumentClassification(
        document_type=DocumentType.ANNUAL_REPORT,
        company_name="Senus PLC",
        is_relevant=True,
        relevance_reason="Audited statements",
        financial_period_end="2026-06-30",
        period_months=12,
        currency="EUR",
        scale=Scale.UNITS,
        audited=True,
        contains_financial_statements=True,
        summary="Annual report.",
    )
    triage = PageTriage(
        pages=[
            PageLabel(
                page_number=1, categories=[PageCategory.INCOME_STATEMENT], parent_company_only=False
            )
        ]
    )

    def fact(key: CanonicalKey, label: str, value: str) -> ExtractedFact:
        return ExtractedFact(
            kind=FactKind.LINE_ITEM,
            statement=Statement.INCOME_STATEMENT,
            canonical_key=key,
            label=label,
            period_end="2026-06-30",
            period_months=12,
            value=value,
            unit="EUR",
            scale=Scale.UNITS,
            page_number=1,
            quote=f"{label} {value}",
            text=None,
        )

    extraction = ExtractionResult(
        facts=[
            fact(CanonicalKey.REVENUE, "Turnover", "998002"),
            fact(CanonicalKey.COST_OF_SALES, "Cost of sales", "-178355"),
            fact(CanonicalKey.GROSS_PROFIT, "Gross profit", "819647"),
        ]
    )
    return FakeLLM().queue(classification, triage, extraction)


async def test_ingestion_persists_results_and_events(
    client: httpx.AsyncClient,
    sessionmaker: async_sessionmaker[AsyncSession],
    settings: Settings,
) -> None:
    user = await make_user(sessionmaker)
    headers = auth(user, settings)
    company_id = (await client.post("/companies", json=COMPANY, headers=headers)).json()["id"]
    pdf = (FIXTURES / "senus_ar_2026_pnl_scanned.pdf").read_bytes()
    uploaded = await client.post(
        f"/companies/{company_id}/documents",
        files={"file": ("ar.pdf", pdf, "application/pdf")},
        headers=headers,
    )
    document_id = uploaded.json()["id"]

    claim = await claim_next(sessionmaker)
    assert claim is not None
    await run_ingestion(
        claim.target_id,
        sessionmaker=sessionmaker,
        storage=LocalStorage(settings.storage_dir),
        llm=_scanned_script(),
        config=IngestionConfig(page_image_dpi=50),
        finish=claim.finish,
    )

    assert uploaded.json()["extraction_outdated"] is False  # not processed yet
    detail = (await client.get(f"/documents/{document_id}", headers=headers)).json()
    assert detail["status"] == "processed"
    assert detail["document_type"] == "annual_report"
    assert detail["extraction_version"] == EXTRACTION_VERSION
    assert detail["extraction_outdated"] is False
    assert {c["name"]: c["passed"] for c in detail["checks"]} == {"gross_profit_ties": True}

    facts = (await client.get(f"/documents/{document_id}/facts", headers=headers)).json()
    revenue = next(f for f in facts if f["canonical_key"] == "revenue")
    assert revenue["value"] == "998002.000000"
    assert revenue["verification"] == "verified_ocr"

    events = (await client.get(f"/documents/{document_id}/events", headers=headers)).json()
    kinds = [e["type"] for e in events]
    assert kinds[0] == "started"
    assert kinds[-1] == "completed"
    assert "facts_extracted" in kinds
    later = await client.get(
        f"/documents/{document_id}/events?after={events[-2]['id']}", headers=headers
    )
    assert [e["type"] for e in later.json()] == ["completed"]

    consolidated = (await client.get(f"/companies/{company_id}/facts", headers=headers)).json()
    assert {f["canonical_key"] for f in consolidated} == {
        "revenue",
        "cost_of_sales",
        "gross_profit",
    }


async def test_failed_ingestion_is_recorded(
    client: httpx.AsyncClient,
    sessionmaker: async_sessionmaker[AsyncSession],
    settings: Settings,
) -> None:
    user = await make_user(sessionmaker)
    headers = auth(user, settings)
    company_id = (await client.post("/companies", json=COMPANY, headers=headers)).json()["id"]
    pdf = (FIXTURES / "senus_agm_2026.pdf").read_bytes()
    document_id = (
        await client.post(
            f"/companies/{company_id}/documents",
            files={"file": ("agm.pdf", pdf, "application/pdf")},
            headers=headers,
        )
    ).json()["id"]

    claim = await claim_next(sessionmaker)
    assert claim is not None
    await run_ingestion(
        claim.target_id,
        sessionmaker=sessionmaker,
        storage=LocalStorage(settings.storage_dir),
        llm=FakeLLM(),  # no scripted answers: the first LLM call fails
        config=IngestionConfig(),
        finish=claim.finish,
    )

    detail = (await client.get(f"/documents/{document_id}", headers=headers)).json()
    assert detail["status"] == "failed"
    assert "No scripted response" in detail["error"]
    retry = await client.post(f"/documents/{document_id}/reprocess", json={}, headers=headers)
    assert retry.status_code == 202
