from pathlib import Path

import pytest

FIXTURES = Path(__file__).parent / "fixtures"


@pytest.fixture
def senus_agm() -> bytes:
    return (FIXTURES / "senus_agm_2026.pdf").read_bytes()


@pytest.fixture
def scanned_pnl() -> bytes:
    """Page 11 of the Senus FY2026 annual report: an image-only profit and loss account."""
    return (FIXTURES / "senus_ar_2026_pnl_scanned.pdf").read_bytes()
