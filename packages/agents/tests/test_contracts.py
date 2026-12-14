from uuid import uuid4

import pytest
from pydantic import ValidationError

from agents import PIPELINE, Citation, StageName


def test_pipeline_order() -> None:
    # The brief lists drivers before historicals; drivers are computed from historicals.
    assert [s.value for s in PIPELINE] == [
        "ingestion",
        "historicals",
        "assumptions",
        "forecast",
        "scenarios",
        "report",
    ]
    assert PIPELINE[0] is StageName.INGESTION


def test_citation_requires_quote() -> None:
    with pytest.raises(ValidationError):
        Citation(document_id=uuid4(), page=1, quote="")


def test_citation_page_is_positive() -> None:
    with pytest.raises(ValidationError):
        Citation(document_id=uuid4(), page=0, quote="Revenue of €837k")
