from assiduous_api.models import Base

EXPECTED_TABLES = {
    "organisations",
    "users",
    "companies",
    "documents",
    "plan_runs",
    "stage_runs",
    "agent_events",
    "assumptions",
    "assumption_sources",
    "assumption_overrides",
    "document_pages",
    "extracted_facts",
    "historical_overrides",
    "jobs",
    "forecast_overrides",
    "email_verifications",
}


def test_all_tables_registered() -> None:
    assert set(Base.metadata.tables) == EXPECTED_TABLES


def test_every_assumption_source_points_to_a_document() -> None:
    fks = {fk.column.table.name for fk in Base.metadata.tables["assumption_sources"].foreign_keys}
    assert fks == {"assumptions", "documents"}
