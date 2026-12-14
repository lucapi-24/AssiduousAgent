import shutil
from decimal import Decimal

import pytest

from docproc import Scale, add_ocr_alternatives, extract_pages, find_amount, render_page_png


def test_text_pdf_uses_text_layer(senus_agm: bytes) -> None:
    pages = extract_pages(senus_agm)
    assert [p.page_number for p in pages] == [1, 2, 3]
    assert all(p.has_text_layer and not p.ocr_used for p in pages)
    assert "AGM Statement" in pages[0].text


def test_scanned_page_without_ocr_is_flagged(scanned_pnl: bytes) -> None:
    (page,) = extract_pages(scanned_pnl, ocr=False)
    assert not page.has_text_layer
    assert page.text == ""


@pytest.mark.skipif(shutil.which("tesseract") is None, reason="tesseract not installed")
def test_scanned_page_is_ocrd_and_numbers_are_findable(scanned_pnl: bytes) -> None:
    progress: list[tuple[int, int]] = []
    (page,) = extract_pages(
        scanned_pnl, on_progress=lambda done, total: progress.append((done, total))
    )
    assert page.ocr_used
    assert "PROFIT AND LOSS" in page.text.upper()
    assert page.ocr_alternatives == ()  # extra passes only run on pages we extract from
    assert progress == [(1, 1)]
    (page,) = add_ocr_alternatives(scanned_pnl, [page], [1])
    assert len(page.ocr_alternatives) == 2
    # FY2026 turnover is read correctly; FY2026 cost of sales (178,355) is misread by the
    # first pass and only confirmed by another one.
    assert find_amount(Decimal(998002), page.text, Scale.UNITS)
    assert not find_amount(Decimal(178355), page.text, Scale.UNITS, lenient=True)
    assert find_amount(Decimal(178355), page.searchable_text, Scale.UNITS, lenient=True)


def test_render_page_png(senus_agm: bytes) -> None:
    png = render_page_png(senus_agm, 1, dpi=50)
    assert png.startswith(b"\x89PNG")


def test_ocr_alternatives_skip_pages_not_requested(scanned_pnl: bytes) -> None:
    (page,) = extract_pages(scanned_pnl, ocr=False)
    assert add_ocr_alternatives(scanned_pnl, [page], [1]) == [page]  # not OCR'd: nothing to add
