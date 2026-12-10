from decimal import Decimal

import pytest

from docproc import Scale, find_amount, parse_amount


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("1,234", Decimal(1234)),
        ("(1,234)", Decimal(-1234)),
        ("€837k", Decimal(837000)),
        ("£20.7m", Decimal(20700000)),
        ("2.5bn", Decimal(2500000000)),
        ("-12.5", Decimal("-12.5")),
    ],
)
def test_parse_amount(raw: str, expected: Decimal) -> None:
    assert parse_amount(raw) == expected


def test_parse_amount_rejects_text() -> None:
    with pytest.raises(ValueError, match="No amount"):
        parse_amount("n/a")


PAGE = """
                              2026        2025
                             £'000       £'000
Revenue                     41,512      20,712
Cost of sales              (38,101)    (18,934)
Revenue grew to £41.5m (FY25: £20.7m).
"""


def test_find_amount_in_thousands_table() -> None:
    assert find_amount(Decimal(41_512_000), PAGE, Scale.THOUSANDS)
    assert find_amount(Decimal(-38_101_000), PAGE, Scale.THOUSANDS)


def test_find_amount_with_suffix_and_rounding() -> None:
    assert find_amount(Decimal(20_712_000), PAGE, Scale.UNITS)  # "£20.7m" within rounding
    assert find_amount(Decimal(41_512_000), PAGE, Scale.UNITS)  # "£41.5m"


def test_find_amount_rejects_absent_value() -> None:
    assert not find_amount(Decimal(99_999_000), PAGE, Scale.THOUSANDS)
    assert not find_amount(Decimal(41_700_000), PAGE, Scale.UNITS)


def test_lenient_matches_ocr_separators() -> None:
    ocr = "Gross profit 819,647 646 450"
    assert not find_amount(Decimal(646450), ocr, Scale.UNITS)
    assert find_amount(Decimal(646450), ocr, Scale.UNITS, lenient=True)
