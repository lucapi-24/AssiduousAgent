from pathlib import Path

import pytest

FIXTURES = Path(__file__).parents[2] / "docproc" / "tests" / "fixtures"


@pytest.fixture
def senus_agm() -> bytes:
    return (FIXTURES / "senus_agm_2026.pdf").read_bytes()


@pytest.fixture
def scanned_pnl() -> bytes:
    return (FIXTURES / "senus_ar_2026_pnl_scanned.pdf").read_bytes()
